"""Auto Design - fitness of one model (no Qt); used by steps 8 and 9.

`fitness_calculator` runs the analysis and the design of the open SAP2000
model and returns a `Fitness`: the weight W and the constraint violation CV.

CV:

    r_i_gov = max(r_i_stress / DCR_goal, r_i_deflection, fcc_i, r_i_column_beam, r_i_joint_shear)   governing ratio of element i

    v_e = mean_i  max(0, r_i_gov - 1)          element constraints
    v_d = mean_j  max(0, r_j_drift - 1)        global constraints (later drift)

    CV  = w_e * v_e + w_d * v_d (+ ...)        w_e = Element Constraint Coefficient, w_d = General Constraint Coefficient (step 4.2)
                                               

The numbers shown to the user are NOT the governing ones: `meanRatio` /
`maxRatio` are the stress ratios only, `meanDeflection` / `maxDeflection` the
beam deflection ratios only.

To add a constraint:

* element constraint (one ratio per frame): write a reader `f(sap) -> {frame: ratio}`
  and merge it in `fitness_calculator` with the others (`governing_ratios`);
* global constraint (one ratio per story, ...): write a reader
  `f(sap) -> [ratio, ...]`, add it to `GLOBAL_CONSTRAINTS` under a name and
  give that name a weight in `CvWeights.globalWeights`.

Cost (the objective of the GA): from the weight by Material Type and the
prices of step 4.2,

    cost = W_steel * price_steel + W_concrete * price_concrete + W_rebar * price_rebar

W_steel and W_concrete come from the SAP2000 material list (frames and areas,
by the Material Type of each material), W_rebar from `rebar_weight.py`. A Rebar material
of the material list is priced as rebar. A material of any other type is part of W but costs 0.

Ranking (`ranking_key`): members with CV <= CV_EPSILON are feasible and come
first, ordered by cost (cheaper is better); the others come after them, ordered
by CV (smaller is better). A smaller key is a better member.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from src.core.sap_client import SapClient, SapError
from src.plugins.auto_design.params import (
    DEFAULT_CONCRETE_COST,
    DEFAULT_REBAR_COST,
    DEFAULT_STEEL_COST,
)
from src.plugins.auto_design.services.deflection import (
    DeflectionSettings,
    read_deflection_ratios,
)
from src.plugins.auto_design.services.design_results import (
    read_column_beam_ratios,
    read_concrete_beam_rebar,
    read_design_ratios,
    read_steel_flexure_ratios,
    read_weights_by_material_type,
    MATERIAL_TYPE_CONCRETE,
    MATERIAL_TYPE_STEEL,
    MATERIAL_TYPE_REBAR,
)
from src.plugins.auto_design.services.rebar_weight import RebarModel, rebar_weights_by_frame
from src.plugins.auto_design.services.rebar_arrangement import arrangement_ratios_by_frame

logger = logging.getLogger(__name__)

# A member with CV not larger than this is feasible.
CV_EPSILON = 1e-6

# list of ratios (one per story, joint, ...)
GlobalReader = Callable[[SapClient], list[float]]

GLOBAL_CONSTRAINTS: dict[str, GlobalReader] = {}  # for example {"drift": read_drift_ratios}


@dataclass(frozen=True)
class CvWeights:
    """Weights of the terms of CV (w_e, w_d, ...). A global constraint
    without an entry in `globalWeights` gets weight 1."""

    element: float = 1.0
    globalWeights: dict[str, float] = field(default_factory=lambda: {"drift": 1.0})


@dataclass(frozen=True)
class CostPrices:
    """Prices of 1 kg (any money unit: only the proportion matters), step 4.2."""

    concrete: float = DEFAULT_CONCRETE_COST
    steel: float = DEFAULT_STEEL_COST
    rebar: float = DEFAULT_REBAR_COST


@dataclass(frozen=True)
class Fitness:
    """Result of `fitness_calculator`."""

    weight: float  # W = SAP2000 weight + rebar weight (kg: the model is in kgf-m-C)
    cv: float  # constraint violation, 0 = no violation
    elementViolation: float  # v_e
    globalViolations: dict[str, float]  # name -> v of every global constraint
    meanRatio: float  # mean STRESS ratio of the frames
    maxRatio: float  # largest STRESS ratio
    elementCount: int  # number of frames with a stress ratio
    meanDeflection: float = 0.0  # mean deflection ratio of the beams (0 = not used)
    maxDeflection: float = 0.0  # largest deflection ratio of the beams
    deflectionCount: int = 0  # number of beams with a deflection ratio
    stressRatios: dict[str, float] = field(default_factory=dict)      # frame -> stress ratio (not divided by the goal)
    deflectionRatios: dict[str, float] = field(default_factory=dict)  # frame -> deflection ratio
    majorRatios: dict[str, float] = field(default_factory=dict)  # frame -> MMajRatio
    minorRatios: dict[str, float] = field(default_factory=dict)  # frame -> MMinRatio
    axialRatios: dict[str, float] = field(default_factory=dict)  # frame -> PRatio
    concreteFrames: frozenset[str] = field(default_factory=frozenset)  # frames designed as concrete (no detail ratios)
    sapWeight: float = 0.0  # weight from SAP2000 (Material List); no rebar
    rebarWeight: float = 0.0  # weight of the reinforcing steel (rebar_weight.py)
    rebarWeights: dict[str, float] = field(default_factory=dict)  # frame -> rebar weight
    steelWeight: float = 0.0  # weight of the steel materials (SAP2000 material list)
    concreteWeight: float = 0.0  # weight of the concrete materials (SAP2000 material list; no rebar)
    cost: float = 0.0  # steelWeight * steel price + concreteWeight * concrete price + rebarWeight * rebar price
    arrangementRatios: dict[str, float] = field(default_factory=dict)  # concrete beam -> fcc (rebar_arrangement.py)
    concreteBeams: frozenset[str] = field(default_factory=frozenset)  # frames designed as concrete beams
    frameCosts: dict[str, float] = field(default_factory=dict)  # frame -> cost of the frame (experience_sharing.py; empty when it is off)
    otherMaterials: dict[str, tuple[str, float]] = field(default_factory=dict)  # material without a price -> (type, weight)
    columnBeamRatios: dict[str, float] = field(default_factory=dict)  # concrete column -> column / beam r (1.2 / capacity ratio)
    jointShearRatios: dict[str, float] = field(default_factory=dict)  # concrete column -> joint shear ratio


# ---------------------------------------------------------------------
# CV (pure functions: no SAP)
# ---------------------------------------------------------------------

def governing_ratios(parts: Iterable[dict[str, float]]) -> dict[str, float]:
    """r_i_gov: the largest ratio of every element over all element constraints."""

    result: dict[str, float] = {}

    for part in parts:
        for element, ratio in part.items():
            if ratio > result.get(element, float("-inf")):
                result[element] = ratio

    return result


def mean_violation(ratios: Iterable[float]) -> float:
    """mean of max(0, r - 1); 0 for an empty list."""

    values = list(ratios)

    if not values:
        return 0.0

    return sum(max(0.0, r - 1.0) for r in values) / len(values)


def compute_cv(
    elementRatios: dict[str, float],
    globalRatios: dict[str, list[float]],
    weights: CvWeights,
) -> tuple[float, float, dict[str, float]]:
    """(CV, v_e, {name: v}) from the governing element ratios and the
    global ratios of every global constraint."""

    element_violation = mean_violation(elementRatios.values())
    global_violations = {name: mean_violation(r) for name, r in globalRatios.items()}

    cv = weights.element * element_violation + sum(
        weights.globalWeights.get(name, 1.0) * v for name, v in global_violations.items()
    )

    return cv, element_violation, global_violations


# ---------------------------------------------------------------------
# Fitness of a SAP2000 model
# ---------------------------------------------------------------------


def fitness_calculator(
    sap: SapClient,
    sap_path: Path,
    weights: CvWeights | None = None,
    deflection: DeflectionSettings | None = None,
    dcr_goal: float = 1.0,
    flexure_ratios: bool = False,
    rebar: RebarModel | None = None,
    genes: dict[str, str] | None = None,
    prices: CostPrices | None = None,
) -> Fitness:
    """Evaluate the SAP2000 model at `sap_path` (it is the open model, already saved).

    Runs the analysis and the steel and concrete design, reads W and CV,
    and saves the model again so the file keeps the results. With
    `deflection` the beams also get a deflection ratio (the output stations
    of the beams are set first; this needs the model unlocked). With
    `flexure_ratios` the major flexure, minor flexure and axial ratios of the
    steel frames are read too (needed by the directed mutation). With `prices`
    the cost of the model is calculated from the weights (default prices when None).
    """

    weights = weights or CvWeights()
    if not dcr_goal > 0.0:
        raise ValueError(f"DCR goal must be positive (got {dcr_goal}).")
    use_deflection = deflection is not None and bool(deflection.beams)

    if use_deflection:
        sap.unlock_model()

        for beam in deflection.beams:
            sap.set_output_stations(beam, deflection.segments)

    sap.run_analysis()  # raises SapError when it fails

    steel_design_ok = sap.run_steel_design()
    concrete_design_ok = sap.run_concrete_design()

    weights_by_type, other_materials = read_weights_by_material_type(sap)
    sap_weight = sum(weights_by_type.values())

    steel_weight = weights_by_type.get(MATERIAL_TYPE_STEEL, 0.0)
    concrete_weight = weights_by_type.get(MATERIAL_TYPE_CONCRETE, 0.0)

    # A design error code is expected when the model has no material of that kind
    # (nothing to design): only a model that HAS it makes the code a real warning.
    # Frozen frames are still part of the model, so they count here.
    for kind, design_ok, kind_weight in (
        ("steel", steel_design_ok, steel_weight),
        ("concrete", concrete_design_ok, concrete_weight),
    ):
        if design_ok:
            continue

        if kind_weight > 0.0:
            logger.warning("Fitness: %s design returned an error code (file=%s)", kind, sap_path)
        else:
            logger.debug("Fitness: %s design returned an error code, the model has no %s (file=%s)", kind, kind, sap_path)
    rebar_weights: dict[str, float] = {}
    arrangement_ratios: dict[str, float] = {}
    concrete_beams: frozenset[str] = frozenset()

    if rebar is not None:
        if genes is None:
            raise ValueError("`genes` is needed to compute the rebar weight.")

        beam_rows = read_concrete_beam_rebar(sap) if rebar.beams else {}
        rebar_weights = rebar_weights_by_frame(rebar, genes, beam_rows, label=Path(sap_path).stem)

        # fcc: do the bars of the concrete beams fit in their width (not divided by the DCR goal).
        concrete_beams = frozenset(beam_rows)
        arrangement_ratios = arrangement_ratios_by_frame(rebar, genes, beam_rows, label=Path(sap_path).stem)

    rebar_weight = sum(rebar_weights.values())
    weight = sap_weight + rebar_weight

    prices = prices or CostPrices()
    # a Rebar material of the SAP2000 list (not the calculated frame rebar) has the rebar price;
    # "other" materials cost 0
    cost = (
        steel_weight * prices.steel
        + concrete_weight * prices.concrete
        + (rebar_weight + weights_by_type.get(MATERIAL_TYPE_REBAR, 0.0)) * prices.rebar
    )

    stress_ratios, concrete_frames = read_design_ratios(sap)
    # Concrete columns only: column / beam capacity (strong column - weak beam) and joint shear.
    # Both are code checks with their limit at 1.0, so they are NOT divided by the DCR goal.
    column_beam_ratios, joint_shear_ratios = read_column_beam_ratios(sap, concrete_frames)
    deflection_ratios = read_deflection_ratios(sap, deflection) if use_deflection else {}
    major_ratios, minor_ratios, axial_ratios = (
        read_steel_flexure_ratios(sap) if flexure_ratios else ({}, {}, {})
    )


    # The stress ratio is divided by the DCR goal BEFORE it is compared with the
    # deflection ratio (whose goal is already L / n, so its limit is 1.0).
    scaled_stress = {frame: ratio / dcr_goal for frame, ratio in stress_ratios.items()}
    element_ratios = governing_ratios(
        [scaled_stress, deflection_ratios, arrangement_ratios, column_beam_ratios, joint_shear_ratios]
    )
    
    global_ratios = {name: reader(sap) for name, reader in GLOBAL_CONSTRAINTS.items()}

    cv, element_violation, global_violations = compute_cv(element_ratios, global_ratios, weights)

    if not (math.isfinite(weight) and math.isfinite(cv) and math.isfinite(cost)):
        raise SapError(f"Weight, cost or CV is not a finite number (W={weight}, cost={cost}, CV={cv}).")

    stress = list(stress_ratios.values())
    bending = list(deflection_ratios.values())

    fitness = Fitness(
        weight=weight,
        cv=cv,
        elementViolation=element_violation,
        globalViolations=global_violations,
        meanRatio=sum(stress) / len(stress) if stress else 0.0,
        maxRatio=max(stress, default=0.0),
        elementCount=len(stress),
        meanDeflection=sum(bending) / len(bending) if bending else 0.0,
        maxDeflection=max(bending, default=0.0),
        deflectionCount=len(bending),
        stressRatios=dict(stress_ratios),
        deflectionRatios=dict(deflection_ratios),
        majorRatios=major_ratios,
        minorRatios=minor_ratios,
        axialRatios=axial_ratios,
        concreteFrames=concrete_frames,
        sapWeight=sap_weight,
        rebarWeight=rebar_weight,
        rebarWeights=rebar_weights,
        steelWeight=steel_weight,
        concreteWeight=concrete_weight,
        cost=cost,
        arrangementRatios=dict(arrangement_ratios),
        concreteBeams=concrete_beams,
        otherMaterials=other_materials,
        columnBeamRatios=dict(column_beam_ratios),
        jointShearRatios=dict(joint_shear_ratios),
    )

    sap.save_model_as(sap_path)  # keep the analysis and design results in the file

    logger.info(
            "Fitness: file=%s, cost=%.6g, W=%.6g (SAP=%.6g, rebar=%.6g), CV=%.6g, max stress=%.3f, max deflection=%.3f, max arrangement=%.3f, max column/beam=%.3f, max joint shear=%.3f",
            Path(sap_path).name, fitness.cost, fitness.weight, sap_weight, rebar_weight,
            fitness.cv, fitness.maxRatio, fitness.maxDeflection,
            max(arrangement_ratios.values(), default=0.0),
            max(column_beam_ratios.values(), default=0.0),
            max(joint_shear_ratios.values(), default=0.0),
        )

    return fitness


# ---------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------


def is_feasible(fitness: Fitness, epsilon: float = CV_EPSILON) -> bool:
    return fitness.cv <= epsilon


def ranking_key(fitness: object | None, epsilon: float = CV_EPSILON) -> tuple[int, float]:
    """Sort key: a SMALLER key is a BETTER member.

    (0, cost) for a feasible member (CV <= epsilon), (1, CV) for the others,
    so every feasible member is ahead of every infeasible one.
    """

    if not isinstance(fitness, Fitness):
        raise ValueError(
            f"The fitness of a member is not a Fitness object (got {fitness!r})."
        )

    if is_feasible(fitness, epsilon):
        return (0, fitness.cost)

    return (1, fitness.cv)

def selection_key(member: object) -> tuple[int, tuple[int, float]]:
    """Sort key of the selection of survivors and of the final member: a member
    that breaks the column width / height rule is behind every member that does
    not (like CV = infinity), then `ranking_key`. Smaller is better."""

    return (1 if getattr(member, "ruleViolations", 0) else 0, ranking_key(member.fitness))