"""Auto Design - the run of the genetic algorithm, step by step (no Qt).

`GAContext` holds everything the steps share. Every step is a function
that reads and updates the context; `run_ga` calls them in order. It runs
in a worker thread (see `ui/wizard.py`).

Reporting: every step announces what it is doing with
`ctx.monitor.status(...)` (shown on the run page, and a point where the
user's Cancel takes effect). The progress is real and counted in members
(`ctx.totalMembers`, `ctx.doneMembers`, `_member_done`).

Steps 1-4 are the wizard pages (1 reference file, 2 allowed sections, 3 frame
types, 4.1 linked frames, 4.2 constraint settings, 4.3 GA settings + the
Simulate Evolution button); the run starts at step 5.

Linked frames (step 4.1): frames of one group share ONE gene. The DNA is a
list of units (`ctx.units`, see `gene_groups.py`): random members and the
crossover work on units, and the reference model (member 1) is repaired so
that it respects the links.
"""
from __future__ import annotations

import logging
import random
import shutil
from pathlib import Path
from collections import Counter
from dataclasses import dataclass, field, replace

from src.core.sap_client import SapClient
from src.plugins.auto_design.params import (
    OPTIMIZE_BOTH, AutoDesignParams, ConstraintParams, SectionPermission,
)
from src.plugins.auto_design.services.run_monitor import GenerationStats, RunMonitor
from src.plugins.auto_design.services.section_materials import read_material_types
from src.plugins.auto_design.services.section_areas import read_section_areas
from src.plugins.auto_design.services.frame_assignments import read_frame_sections
from src.plugins.auto_design.services.model_geometry import (
    read_frame_connectivity,
    read_joint_coordinates,
    read_restrained_joints,
)
from src.plugins.auto_design.services.fitness import (
    CostPrices, CvWeights, fitness_calculator, ranking_key, selection_key,
)

from src.plugins.auto_design.services.gene_groups import (
    build_units,
    random_unit_genes,
    repair_genes,
    unit_options,
)
from src.plugins.auto_design.services.genetic_operators import (
    random_cut_points,
    select_survivors,
    three_point_crossover,
    tournament_parents,
)
from src.plugins.auto_design.services.database_folder import (
    check_folder_usable,
    clear_folder,
    copy_member_model,
    seismic_model_path,
)
from src.plugins.auto_design.services.deflection import DeflectionSettings
from src.plugins.auto_design.services.experience_sharing import (
    ExperienceSharing, build_experience_sharing,
)
from src.plugins.auto_design.services.population import (
    BEAM,
    CANTILEVER,
    COLUMN,
    Individual,
    build_gene_options,
    free_ends,
    member_name,
    frozen_frames,
)
from src.plugins.auto_design.services.genetic_operators import crossover_swaps
from src.plugins.auto_design.services.mutation import mutate_child
from src.plugins.auto_design.services.seismic_update import update_seismic_loads
from src.plugins.auto_design.services.section_ordering import (
    KINDS, read_column_rebar, read_section_properties, sort_strong_to_weak,
)
from src.plugins.auto_design.services.first_generation import list_member_models
from src.plugins.auto_design.services.column_width_rule import (
    ColumnRule, build_column_links, count_violations, prune_beam_options,
    read_section_dimensions, repair_columns,
)
from src.plugins.auto_design.services.rebar_weight import RebarModel, frame_lengths, read_rebar_model
from src.plugins.auto_design.services.section_data_check import check_section_data


logger = logging.getLogger(__name__)

# Left over from the old progress estimate (not used any more).
TOTAL_STEPS = 20
FIRST_RUN_STEP = 5


@dataclass
class GAContext:
    sap: SapClient
    params: AutoDesignParams
    sections: list[SectionPermission]
    sapPath: str  # the reference .sdb chosen in step 1
    frameRoles: dict[str, str] = field(default_factory=dict)  # frame -> role (wizard, "Frame types" page)
    frameLinks: list[tuple[str, ...]] = field(default_factory=list)  # linked frames (wizard, step 4.1)
    constraints: ConstraintParams | None = None  # constraint settings (wizard, step 4.2)
    firstGenerationFolder: str = ""  # resume: folder of an existing first generation ("" = random initial population)
    frameSections: dict[str, str] = field(default_factory=dict)  # frame -> section (step 6)
    jointCoordinates: dict[str, tuple[float, float, float]] = field(default_factory=dict)  # (step 7)
    frameConnectivity: dict[str, tuple[str, str]] = field(default_factory=dict)  # (step 7)
    units: list[tuple[str, ...]] = field(default_factory=list)  # the DNA: frames that share a gene (step 8)
    population: list[Individual] = field(default_factory=list)  # generation 1 (step 8)
    referenceFitness: object | None = None  # fitness of member 1 of generation 1 (step 8; not used by the pages)
    firstBestFitness: object | None = None  # fitness of the best member of generation 1 (end of step 8), for the % change
    deflection: DeflectionSettings | None = None  # beam deflection constraint (step 8), None = off
    dcrGoal: float = 1.0  # DCR Goal of step 4.2 (stress ratios are divided by it)
    cvWeights: CvWeights = field(default_factory=CvWeights)  # w_e, w_d of step 4.2
    prices: CostPrices = field(default_factory=CostPrices)  # price per kg of concrete, steel, rebar (step 4.2)
    offspring: list[Individual] = field(default_factory=list)  # children of the current iteration (9.1)
    generation: int = 1  # number of the generation in `population`
    rng: random.Random = field(default_factory=random.Random)
    monitor: RunMonitor = field(default_factory=RunMonitor)
    totalMembers: int = 0  # members to evaluate in the whole run (step 8 + step 9)
    doneMembers: int = 0  # members evaluated so far (progress)
    unitChoices: list[list[str]] = field(default_factory=list)  # allowed sections of every unit (step 8)
    unitOrders: dict[str, list[list[str]]] = field(default_factory=dict)  # kind -> strong->weak list per unit (step 8)
    columnRule: ColumnRule | None = None  # column width / height rule (step 8.0), None = off
    frozenFrames: frozenset[str] = frozenset()  # frames that keep their reference section (step 8.0)
    rebar: RebarModel | None = None  # rebar weight data (step 8.0), None = no concrete section
    experience: ExperienceSharing | None = None  # experience sharing record (step 8.0), None = off
    warnedMaterials: set[str] = field(default_factory=set)  # materials without a price, already logged in this run


def prepare_database_folder(ctx: GAContext) -> None:
    """Start of the run: clear the database folder (the user has confirmed it
    in the wizard). It belongs to step 4.3 (the Simulate Evolution button asks the user to confirm it) and does not count in the progress."""

    ctx.monitor.status("Clearing the database folder")

    problem = check_folder_usable(
        ctx.params.modelsFolder, ctx.sapPath, ctx.firstGenerationFolder
    )

    if problem:
        raise ValueError(problem)

    # SAP2000 may still have a model of the previous run open (its files are
    # locked): open the reference model first, which is outside the folder.
    ctx.sap.open_model(ctx.sapPath, reuse_open=False)

    clear_folder(ctx.params.modelsFolder)


def step5_material_types(ctx: GAContext) -> None:
    """Step 5: store the SAP Material Type of every section of the model."""

    ctx.monitor.status("Reading the material type of every section")

    types = read_material_types(ctx.sap, [s.name for s in ctx.sections])
    ctx.sections = [replace(s, materialType=types[s.name]) for s in ctx.sections]

    counts = Counter(s.materialType or "(none)" for s in ctx.sections)
    logger.info("Step 5 - Material types: %s", dict(counts))


def step6_frame_sections(ctx: GAContext) -> None:
    """Step 6: store the section assigned to every frame of the model."""

    ctx.monitor.status("Reading the section assigned to every frame")

    ctx.frameSections = read_frame_sections(ctx.sap)

    known = {s.name for s in ctx.sections}
    unknown = sorted({sec for sec in ctx.frameSections.values() if sec not in known})

    if unknown:
        logger.warning(
            "Step 6 - Unknown sections (used by frames, not in the section list): %s", unknown
        )

    logger.info(
        "Step 6 - Frame sections: frames=%d, different sections=%d",
        len(ctx.frameSections),
        len(set(ctx.frameSections.values())),
    )


def step7_geometry(ctx: GAContext) -> None:
    """Step 7: store joint coordinates and the joints of every frame."""

    ctx.monitor.status("Reading joint coordinates and frame connectivity")

    ctx.jointCoordinates = read_joint_coordinates(ctx.sap)
    ctx.frameConnectivity = read_frame_connectivity(ctx.sap)

    # Consistency with step 6 and inside the geometry itself (warnings only).
    only_assigned = set(ctx.frameSections) - set(ctx.frameConnectivity)
    only_connected = set(ctx.frameConnectivity) - set(ctx.frameSections)

    if only_assigned or only_connected:
        logger.warning(
            "Step 7 - Frame mismatch: with section but no connectivity=%s, "
            "with connectivity but no section=%s",
            sorted(only_assigned),
            sorted(only_connected),
        )

    missing_joints = sorted(
        {
            joint
            for pair in ctx.frameConnectivity.values()
            for joint in pair
            if joint not in ctx.jointCoordinates
        }
    )

    if missing_joints:
        logger.warning("Step 7 - Missing joints (used by frames, no coordinates): %s", missing_joints)

    logger.info(
        "Step 7 - Geometry: joints=%d, frames=%d",
        len(ctx.jointCoordinates),
        len(ctx.frameConnectivity),
    )


def _deflection_settings(ctx: GAContext) -> DeflectionSettings | None:
    """Beam deflection constraint from the constraint settings (None = off).

    The frames checked are the ones of role Beam and Cantilever (decided in
    step 3). For every Cantilever the free end is found here (the reference
    model is open); a frame that the user made a Cantilever but that does not
    have exactly one free end stops the run with a clear message."""

    constraints = ctx.constraints

    if constraints is None or not constraints.deflectionCombo:
        return None

    beams = tuple(
        f for f in ctx.frameSections if ctx.frameRoles.get(f) in (BEAM, CANTILEVER)
    )

    if not beams:
        logger.warning("Step 8.0 - Deflection constraint: the model has no frame of type Beam, constraint is off")
        return None

    cantilever_frames = [f for f in beams if ctx.frameRoles.get(f) == CANTILEVER]
    cantilevers: dict[str, str] = {}

    if cantilever_frames:
        cantilevers = free_ends(
            cantilever_frames, ctx.frameConnectivity, read_restrained_joints(ctx.sap)
        )
        bad = [f for f in cantilever_frames if f not in cantilevers]

        if bad:
            shown = ", ".join(bad[:10]) + (" ..." if len(bad) > 10 else "")
            raise ValueError(
                f"{len(bad)} frame(s) of type Cantilever do not have exactly one free end: "
                f"{shown}. Change their type on the Frame types page."
            )

    logger.info(
        "Step 8.0 - Deflection constraint: combination='%s', L/n=L/%d, beams=%d, cantilever beams=%d (limit doubled)",
        constraints.deflectionCombo, constraints.deflectionDivisor,
        len(beams), len(cantilevers),
    )

    return DeflectionSettings(
        combo=constraints.deflectionCombo,
        divisor=constraints.deflectionDivisor,
        beams=beams,
        cantilevers=cantilevers,
    )

def _apply_constraint_settings(ctx: GAContext) -> None:
    """DCR goal and the CV weights from the constraint settings (step 4.2):
    Element Constraint Coefficient = w_e, General Constraint Coefficient = w_d."""

    constraints = ctx.constraints

    if constraints is None:
        return

    ctx.dcrGoal = constraints.dcrGoal
    ctx.cvWeights = CvWeights(
        element=constraints.elementCoefficient,
        globalWeights={"drift": constraints.generalCoefficient},
    )
    ctx.prices = CostPrices(
        concrete=constraints.concreteCost,
        steel=constraints.steelCost,
        rebar=constraints.rebarCost,
    )

    logger.info(
        "Step 8.0 - Constraint settings: DCR goal=%.4g, w_e=%.4g, w_d(drift)=%.4g",
        ctx.dcrGoal, ctx.cvWeights.element, constraints.generalCoefficient,
    )
    logger.info(
        "Step 8.0 - Cost prices: concrete=%.4g, steel=%.4g, rebar=%.4g",
        ctx.prices.concrete, ctx.prices.steel, ctx.prices.rebar,
    )

def _warn_other_materials(ctx: GAContext, fitness) -> None:
    """One warning per run for every material that has no price."""

    for name, (kind, weight) in fitness.otherMaterials.items():
        if name not in ctx.warnedMaterials:
            ctx.warnedMaterials.add(name)
            logger.warning(
                "Cost: material without a price, its cost is taken as 0: material=%s, type=%s, weight=%.6g",
                name, kind, weight,
            )

def _evaluate(ctx: GAContext, path: Path, genes: dict[str, str]):
    """Seismic update of the member (when it is on), then fitness_calculator
    with all the settings of the run. `genes` is frame -> section of the member."""

    constraints = ctx.constraints

    if constraints is not None and constraints.updateSeismicLoads and constraints.seismic is not None:
        if seismic_model_path(path).is_file():
            logger.info("Seismic: member=%s, T file exists, update skipped", Path(path).stem)
        else:
            ctx.monitor.status(f"Updating the seismic loads of {Path(path).stem}")
            concrete = frozenset(
                s.name for s in ctx.sections if s.materialType.lower() == "concrete"
            )
            update_seismic_loads(ctx.sap, path, genes, constraints.seismic, concrete)
    
    fitness = fitness_calculator(
        ctx.sap,
        path,
        weights=ctx.cvWeights,
        deflection=ctx.deflection,
        dcr_goal=ctx.dcrGoal,
        flexure_ratios=ctx.params.directedMutationPercent > 0,
        rebar=ctx.rebar,
        genes=genes,
        prices=ctx.prices,
    )
    _warn_other_materials(ctx, fitness)

    if ctx.experience is not None:
        # cost of every frame, for experience sharing (the saved model is not affected)
        fitness = replace(fitness, frameCosts=ctx.experience.frame_costs(genes, fitness.rebarWeights))

    return fitness


def _record_experience(ctx: GAContext, individual: Individual) -> None:
    """Experience sharing: learn from an evaluated member (after its fitness is set)."""

    if ctx.experience is not None:
        ctx.experience.record(
            individual.genes, individual.fitness, individual.experienceAttempts, ctx.dcrGoal
        )


def _member_done(ctx: GAContext) -> None:
    """One member has been evaluated: report the real progress of the run."""

    ctx.doneMembers += 1
    ctx.monitor.progress(ctx.doneMembers / max(1, ctx.totalMembers))

def _pause_point(ctx: GAContext, where: str) -> None:
    """A safe place to pause the run: nothing is half done here (no model is
    being edited, saved or analyzed). The thread sleeps inside the monitor, so
    `ctx` and every local variable of the caller stay as they are.

    After a pause SAP2000 is prepared again: the connection is checked
    (and made again when SAP2000 was closed) and the reference model is
    reopened, which is the same clean start that `_make_member` makes."""

    if not ctx.monitor.pause_point(where):
        return

    ctx.monitor.status("Resuming: checking the SAP2000 connection")

    if not ctx.sap.is_alive():
        ctx.monitor.status("Resuming: SAP2000 does not answer, connecting again")
        ctx.sap.reconnect()

    ctx.monitor.status("Resuming: opening the reference model again")
    ctx.sap.open_model(ctx.sapPath, reuse_open=False)

def _make_member(
    ctx: GAContext, generation: int, member: int, total: int, genes: dict[str, str],
    attempts: dict[int, str] | None = None,
) -> Individual:
    """Build one member of a generation and evaluate it (used by steps 8 and 9).

    The reference model is opened (clean start, no old results), every frame
    whose gene differs from the reference gets its section, the model is
    saved as `<modelsFolder>/Generation-<generation>/<name>/<name>.sdb`, and
    `fitness_calculator` is called on it.
    """

    name = member_name(generation, member)
    folder = Path(ctx.params.modelsFolder) / f"Generation-{generation}" / name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.sdb"

    ctx.sap.open_model(ctx.sapPath)
    ctx.sap.unlock_model()

    for frame, section in genes.items():
        if section != ctx.frameSections[frame]:  # same as the reference: nothing to do
            ctx.sap.assign_frame_section(frame, section)

    ctx.sap.save_model_as(path)

    ctx.monitor.status(f"Generation {generation}: evaluating member {member} of {total}")
    individual = Individual(name, path, genes)
    individual.ruleViolations = _rule_violations(ctx, genes)
    individual.experienceAttempts = dict(attempts or {})
    individual.fitness = _evaluate(ctx, path, genes)
    _record_experience(ctx, individual)
    _member_done(ctx)

    return individual


def _report_generation(ctx: GAContext, generation: int) -> None:
    """Send the numbers of the current population to the run page
    (generation 1 = the initial population) and write one summary line to the log."""

    best = min(ctx.population, key=selection_key)

    weights = [m.fitness.weight for m in ctx.population]
    mean_weight = sum(weights) / len(weights)
    costs = [m.fitness.cost for m in ctx.population]
    mean_cost = sum(costs) / len(costs)
    designs = len({tuple(sorted(m.genes.items())) for m in ctx.population})

    logger.info(
        "Generation %d - Summary: members=%d, different designs=%d, best=%s, "
        "weight min=%.1f, mean=%.1f, max=%.1f, cost min=%.1f, mean=%.1f, max=%.1f",
        generation, len(weights), designs, best.name,
        min(weights), mean_weight, max(weights),
        min(costs), mean_cost, max(costs),
    )

    ctx.monitor.generation(
        GenerationStats(
            generation=generation,
            bestWeight=best.fitness.weight,
            meanWeight=mean_weight,
            meanRatio=best.fitness.meanRatio,
            maxRatio=best.fitness.maxRatio,
            meanDeflection=best.fitness.meanDeflection,
            maxDeflection=best.fitness.maxDeflection,
            bestName=best.name,
            cv=best.fitness.cv,
            bestRebarWeight=best.fitness.rebarWeight,
            bestCost=best.fitness.cost,
            meanCost=mean_cost,
        )
    )

    if ctx.experience is not None:
        logger.info(ctx.experience.summary_line(generation))

def _apply_column_rule(ctx: GAContext, options: dict[str, list[str]]) -> dict[str, list[str]]:
    """Step 8.0: prune the beam options and build the column rule data.
    The reference model must be open."""

    dims = read_section_dimensions(ctx.sap)
    column_sections = [s.name for s in ctx.sections if s.allowedForColumn]
    no_dims = [name for name in column_sections if name not in dims]
    options, removed = prune_beam_options(options, ctx.frameRoles, dims, column_sections)

    # frozen columns are outside the rule (their section cannot change)
    roles = {
        f: r for f, r in ctx.frameRoles.items()
        if not (r == COLUMN and f in ctx.frozenFrames)
    }
    links = build_column_links(
        roles, ctx.frameConnectivity, ctx.jointCoordinates, ctx.sap.frame_local_axes
    )
    ctx.columnRule = ColumnRule(
        columns=frozenset(f for f, role in roles.items() if role == COLUMN),
        links=links,
        dims=dims,
        areas=read_section_areas(ctx.sap),
    )

    logger.info(
        "Step 8.0 - Column width rule: columns with beams=%d, linked beams=%d, "
        "beam options removed=%d, column sections without dimensions=%d",
        len(links), sum(len(v) for v in links.values()), removed, len(no_dims),
    )

    if no_dims:
        shown = ", ".join(no_dims[:10]) + (" ..." if len(no_dims) > 10 else "")
        logger.warning(
            "Step 8.0 - Column sections without t2 / t3 are ignored by the column width rule: %s", shown
        )

    return options

def _complete_genes(ctx: GAContext, genes: dict[str, str]) -> dict[str, str]:
    """Genes of every frame, in the order of the reference model: the units give
    the section of the free frames, the frozen frames keep their reference section."""

    if not ctx.frozenFrames:
        return genes

    return {
        frame: ctx.frameSections[frame] if frame in ctx.frozenFrames else genes[frame]
        for frame in ctx.frameSections
    }


def _rule_violations(ctx: GAContext, genes: dict[str, str]) -> int:
    return count_violations(genes, ctx.columnRule) if ctx.columnRule is not None else 0


def _mark_rule_violations(ctx: GAContext) -> None:
    for member in ctx.population:
        member.ruleViolations = _rule_violations(ctx, member.genes)

def _read_column_rebar(ctx: GAContext) -> dict[str, float]:
    """Step 8.0: longitudinal rebar of the concrete column sections.

    Looks at every concrete section that can be given to a column (the
    allowed sections of the units that contain a column, plus the reference
    sections of the columns). A column section whose rebar is set to Design
    stops the run: SAP2000 then gives no meaningful PMM ratio. All such
    sections are listed together. Returns section -> As (tie-break of the
    strong -> weak orders). The reference model must be open."""

    column_frames = {f for f, role in ctx.frameRoles.items() if role == COLUMN}
    candidates = {ctx.frameSections[f] for f in column_frames if f in ctx.frameSections}

    for unit, choices in zip(ctx.units, ctx.unitChoices):
        if column_frames.intersection(unit):
            candidates.update(choices)

    concrete = sorted(
        s.name for s in ctx.sections
        if s.materialType.lower() == "concrete" and s.name in candidates
    )

    if not concrete:
        return {}

    areas, design = read_column_rebar(ctx.sap, concrete)

    if design:
        shown = ", ".join(design[:10]) + (" ..." if len(design) > 10 else "")
        raise ValueError(
            f"{len(design)} concrete column section(s) have the longitudinal rebar set to Design: "
            f"{shown}. Set them to Check (reinforcement to be checked) in SAP2000 and start again."
        )

    logger.info(
        "Step 8.0 - Column rebar: concrete column sections=%d, with rebar area=%d",
        len(concrete), len(areas),
    )

    return areas

def _prepare_rebar_weight(ctx: GAContext) -> RebarModel | None:
    """Step 8.0: data for the rebar weight of the concrete sections the run can use
    (reference sections + allowed sections of every unit). The kind of a section
    (column / beam) comes from its definition in SAP2000. The reference model must be open."""

    concrete = {s.name for s in ctx.sections if s.materialType.lower() == "concrete"}
    used = set(ctx.frameSections.values())

    for choices in ctx.unitChoices:
        used.update(choices)

    names = sorted(used & concrete)

    if not names:
        logger.info("Step 8.0 - Rebar weight: no concrete section, rebar weight is off")
        return None

    lengths = frame_lengths(ctx.frameConnectivity, ctx.jointCoordinates)
    missing = sorted(f for f in ctx.frameSections if f not in lengths)

    if missing:
        shown = ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
        raise ValueError(f"{len(missing)} frame(s) have no length (joint without coordinates): {shown}.")

    model = read_rebar_model(ctx.sap, names, read_section_dimensions(ctx.sap), lengths)

    logger.info(
        "Step 8.0 - Rebar weight: concrete sections=%d, column type=%d, beam type=%d",
        len(names), len(model.columns), len(model.beams),
    )

    return model

def _prepare_dna(ctx: GAContext) -> int:
    """Part of step 8 shared by the random start and the resume: check the
    frame roles, build the deflection settings and the constraint settings, the
    DNA (units), the allowed sections of every unit and, with directed
    mutation, the strong -> weak orders. The reference model must be open.
    Returns the number of linked frames."""

    # The role of every frame (column, beam, ...) was decided once, on the
    # "Frame types" page (step 3), from the reference model. Every frame read in
    # step 6 must have one.
    missing_roles = sorted(set(ctx.frameSections) - set(ctx.frameRoles))

    if missing_roles:
        shown = ", ".join(missing_roles[:10])
        more = f" (and {len(missing_roles) - 10} more)" if len(missing_roles) > 10 else ""
        raise ValueError(
            f"{len(missing_roles)} frame(s) have no type from the Frame types page: "
            f"{shown}{more}. Go back and classify the frames again."
        )

    ctx.deflection = _deflection_settings(ctx)
    _apply_constraint_settings(ctx)

    # Frozen frames: the Material Type that is not optimized (step 4.2). They get no
    # gene, so they keep their reference section in every member.
    optimize = ctx.constraints.optimizeMaterial if ctx.constraints is not None else OPTIMIZE_BOTH
    ctx.frozenFrames = frozen_frames(ctx.frameSections, ctx.sections, optimize)
    free_frames = [f for f in ctx.frameSections if f not in ctx.frozenFrames]

    ctx.monitor.status("Preparing the allowed sections of every frame")

    options = build_gene_options(
        {f: ctx.frameSections[f] for f in free_frames}, ctx.frameRoles, ctx.sections
    )

    ctx.columnRule = None

    if ctx.constraints is not None and ctx.constraints.columnWidthRule:
        ctx.monitor.status("Step 8.0: preparing the column width / height rule")
        options = _apply_column_rule(ctx, options)

    # The DNA: one unit per group of linked free frames, one per other free frame.
    # `normalize_links` drops the frozen frames from the groups.
    ctx.units = build_units(free_frames, ctx.frameLinks)

    if not ctx.units:
        raise ValueError("Nothing to optimize: every frame is frozen.")

    # Fail early: step 9 (three-point crossover) needs at least 3 genes
    if ctx.params.genSize > 1 and len(ctx.units) < 3:
        raise ValueError(
            f"Three-point crossover needs at least 3 genes, but only {len(ctx.units)} are free "
            f"({len(ctx.frozenFrames)} frozen frame(s) are not counted; linked frames count as one gene)."
        )

    ctx.unitChoices = unit_options(ctx.units, options)

    if ctx.frozenFrames:
        in_groups = [g for g in ctx.frameLinks if any(f in ctx.frozenFrames for f in g)]

        if in_groups:
            logger.warning(
                "Step 8.0 - Frozen frames removed from linked groups: groups affected=%d, frames removed=%d",
                len(in_groups),
                sum(f in ctx.frozenFrames for g in in_groups for f in g),
            )

        logger.info(
            "Step 8.0 - Frozen sections: optimize=%s, frozen frames=%d, free frames=%d",
            optimize, len(ctx.frozenFrames), len(free_frames),
        )
        ctx.monitor.status(
            f"Frozen sections: {len(ctx.frozenFrames)} of {len(ctx.frameSections)} "
            "frames keep their reference section"
        )
    ctx.monitor.status("Step 8.0: checking the data of every section")
    check_section_data(  # stops the run with all problems listed together
        ctx.sap,
        ctx.frameSections,
        ctx.units,
        ctx.unitChoices,
        ctx.frameRoles,
        {s.name: s.materialType for s in ctx.sections},
        directed=ctx.params.directedMutationPercent > 0,
        deflection=ctx.deflection is not None,
        columnRule=ctx.columnRule is not None,
    )
    rebar_areas = _read_column_rebar(ctx)
    
    ctx.rebar = _prepare_rebar_weight(ctx)

    if ctx.params.directedMutationPercent > 0:
        ctx.monitor.status("Reading Z33, Z22, I33 and Area of the sections for the directed mutation")
        properties = read_section_properties(ctx.sap, rebar_areas)
        ctx.unitOrders = {
            kind: [sort_strong_to_weak(c, properties, kind) for c in ctx.unitChoices]
            for kind in KINDS
        }

    # Experience sharing belongs to the directed mutation: without it nobody reads the record.
    ctx.experience = None

    if ctx.params.directedMutationPercent > 0:
        ctx.experience = build_experience_sharing(
            ctx.sap,
            ctx.units,
            ctx.unitChoices,
            ctx.frameRoles,
            ctx.frameSections,
            {s.name: s.materialType for s in ctx.sections},
            ctx.prices,
            frame_lengths(ctx.frameConnectivity, ctx.jointCoordinates),
        )

    linked_frames = sum(len(unit) for unit in ctx.units if len(unit) > 1)

    logger.info(
        "Step 8 - DNA: frames=%d, genes=%d, linked groups=%d, linked frames=%d",
        len(ctx.frameSections),
        len(ctx.units),
        sum(len(unit) > 1 for unit in ctx.units),
        linked_frames,
    )

    return linked_frames


def step8_initial_population(ctx: GAContext) -> None:
    """Step 8: build the first generation (reference model + random members).

    Member 1 is the reference model; when frames are linked (step 4.1) and
    the reference gives them different sections, member 1 is the REPAIRED
    reference (the largest section of every group is given to the whole
    group). The other members get one random section per unit.
    """

    # Final size is always even (members are paired later).
    total = ctx.params.popSize + ctx.params.popSize % 2

    # Whole run: N members of generation 1 + N children in each of the
    # genSize - 1 iterations of step 9.
    ctx.totalMembers = total * (1 + (ctx.params.genSize - 1))
    ctx.doneMembers = 0

    linked_frames = _prepare_dna(ctx)
    unit_choices = ctx.unitChoices

    # Member 1: the reference model, repaired when the links ask for it.
    reference_genes = dict(ctx.frameSections)

    if linked_frames:
        ctx.monitor.status("Linked frames: giving the same section to every group of the reference model")
        areas = read_section_areas(ctx.sap)
        reference_genes = repair_genes(reference_genes, ctx.units, unit_choices, areas)

    repaired = reference_genes != ctx.frameSections

    # 8.1  Generation-1 / Gen-1-1 with a copy of the reference file
    generation_dir = Path(ctx.params.modelsFolder) / "Generation-1"
    ctx.population = []
    ctx.generation = 1

    if repaired:
        changed = sum(reference_genes[f] != ctx.frameSections[f] for f in reference_genes)
        logger.info("Step 8 - Reference model repaired: frames changed=%d", changed)
        ctx.monitor.status(f"Generation 1: building the repaired reference model (member 1 of {total})")
        reference = _make_member(ctx, 1, 1, total, reference_genes)
    else:
        ctx.monitor.status(f"Generation 1: copying the reference model (member 1 of {total})")

        name = member_name(1, 1)
        folder = generation_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.sdb"
        shutil.copy2(ctx.sapPath, path)

        reference = Individual(name, path, dict(ctx.frameSections))

        # fitness of the reference member, on its own copy (the original file is never touched)
        ctx.monitor.status(f"Generation 1: evaluating member 1 of {total}")
        ctx.sap.open_model(path)
        reference.fitness = _evaluate(ctx, path, reference.genes)
        _record_experience(ctx, reference)
        _member_done(ctx)

    ctx.population.append(reference)
    ctx.referenceFitness = reference.fitness

    # 8.2  the other members
    for i in range(1, total):
        member = 1 + i
        _pause_point(ctx, f"Generation 1, before member {member} of {total}")
        ctx.monitor.status(f"Generation 1: building member {member} of {total}")

        # 8.2.1  a random allowed section for every unit, 8.2.2 Save As,
        # 8.2.3  fitness of the new model
        genes = _complete_genes(ctx, random_unit_genes(ctx.units, unit_choices, ctx.rng))
        ctx.population.append(_make_member(ctx, 1, member, total, genes))

    logger.info(
        "Step 8 - Initial population: members=%d, folder=%s", len(ctx.population), generation_dir
    )

    # best member of generation 1 by the GA ranking (same member the run page uses as its base)
    _mark_rule_violations(ctx)  # generation 1 is not repaired: only marked
    ctx.firstBestFitness = min(ctx.population, key=selection_key).fitness

    _report_generation(ctx, 1)


def _check_resumed_sections(ctx: GAContext, model: str, genes: dict[str, str]) -> None:
    """A resumed model may hold a concrete section that step 8.0 did not read
    (not allowed any more): its rebar weight would silently be 0, so stop."""

    concrete = {s.name for s in ctx.sections if s.materialType.lower() == "concrete"}
    known = set() if ctx.rebar is None else set(ctx.rebar.columns) | set(ctx.rebar.beams)
    missing = sorted((set(genes.values()) & concrete) - known)

    if missing:
        raise ValueError(
            f"Model '{model}' uses concrete section(s) that are neither in the reference model "
            f"nor in the allowed sections: {', '.join(missing)}. Allow them on the sections page."
        )


def step8_resume_population(ctx: GAContext) -> None:
    """Step 8 of a resume: the random initial population is NOT built. The
    models of the first generation folder (one sub folder per model, natural
    order of the names) are copied to Generation-1 as Gen-1-1 ... Gen-1-P and
    every copy is evaluated (the genes are read from the model, and the
    fitness is needed for the ranking and the directed mutation). The first
    model is the reference model of the run (`ctx.sapPath`). The run goes on
    with step 9."""

    models = list_member_models(ctx.firstGenerationFolder)
    count = len(models)

    if count != ctx.params.popSize:
        raise ValueError(
            f"The first generation folder holds {count} models but the population size is "
            f"{ctx.params.popSize}. The folder changed after the settings were made: "
            "go back and check the settings again."
        )

    pairs_size = count + count % 2  # N used by step 9 (even)

    # Whole run: the P models of generation 1 + N children in each of the
    # genSize - 1 iterations of step 9.
    ctx.totalMembers = count + (ctx.params.genSize - 1) * pairs_size
    ctx.doneMembers = 0

    _prepare_dna(ctx)  # the reference model is still open here

    generation_dir = Path(ctx.params.modelsFolder) / "Generation-1"
    reference_frames = set(ctx.frameSections)

    ctx.population = []
    ctx.generation = 1

    frozen_differs: list[str] = []
    for position, (source_name, source) in enumerate(models, start=1):
        _pause_point(ctx, f"Generation 1, before model {position} of {count}")
        name = member_name(1, position)

        ctx.monitor.status(
            f"Generation 1: copying and evaluating model {position} of {count} ({source_name})"
        )

        path = copy_member_model(source, generation_dir / name, name)

        ctx.sap.open_model(path)
        found = read_frame_sections(ctx.sap)

        if set(found) != reference_frames:
            missing = sorted(reference_frames - set(found))[:5]
            extra = sorted(set(found) - reference_frames)[:5]
            raise ValueError(
                f"The model of '{source_name}' does not have the same frames as the reference "
                f"model (missing: {missing}, extra: {extra}). All models of the first "
                "generation must have the same structure."
            )

        genes = {frame: found[frame] for frame in ctx.frameSections}  # reference frame order
        _check_resumed_sections(ctx, source_name, genes)
        if any(genes[f] != ctx.frameSections[f] for f in ctx.frozenFrames):
            frozen_differs.append(name)

        broken = sum(len({genes[f] for f in unit}) > 1 for unit in ctx.units if len(unit) > 1)

        if broken:
            logger.warning(
                "Step 8 - Resume warning: member=%s, groups of linked frames without one section=%d", name, broken
            )

        individual = Individual(name, path, genes)
        individual.fitness = _evaluate(ctx, path, genes)
        individual.ruleViolations = _rule_violations(ctx, genes)
        _record_experience(ctx, individual)
        _member_done(ctx)
        ctx.population.append(individual)

    ctx.referenceFitness = ctx.population[0].fitness
    ctx.firstBestFitness = min(ctx.population, key=selection_key).fitness

    if frozen_differs:
        logger.warning(
            "Step 8 - Resume warning: models whose frozen frames differ from the reference model=%d (%s)",
            len(frozen_differs), ", ".join(frozen_differs[:10]),
        )

    logger.info(
        "Step 8 - Resume: models=%d, source=%s, folder=%s (random initial population skipped)",
        count, ctx.firstGenerationFolder, generation_dir,
    )

    _report_generation(ctx, 1)


def step9_generations(ctx: GAContext) -> None:
    """Step 9: loop g = 1 .. genSize-1.

    9.1  Pair m = 1 .. N/2 (N = even population size) gives two children.
         The children are built INSIDE Generation-g, next to their parents,
         as members N+1 .. 2N (Gen-g-(N+1) ... Gen-g-2N): Generation-g then
         holds 2N members. All the operators work on the units of the DNA
         (`ctx.units`): the number of genes is the number of units, and the
         frames of a unit always come from the same parent.
         9.1.1 / 9.1.2  tournament selection of the two parents,
         9.1.3          three random cut points,
         9.1.4          three-point crossover,
         9.1.5          directed and random mutation of each child,
         9.1.6          column width / height rule: the columns of each child
                        are repaired (only when the rule is switched on in
                        the constraint settings, see `column_width_rule.py`),
         9.1.7          model and fitness of both children.
    9.2  The N best members of those 2N (`selection_key`: a member that
         breaks the column width / height rule is behind every member that
         does not, then the feasible / infeasible ranking) are copied to
         Generation-(g+1) (renamed Gen-(g+1)-1 ... Gen-(g+1)-N, best first)
         and become the population of the next iteration.

    Generation 1 is not repaired (it is only marked); the rule is applied to
    every child, so from generation 2 on the members that break it are
    ranked last and normally disappear at step 9.2.

    9.3 and later are not written.
    """

    total = ctx.params.popSize + ctx.params.popSize % 2  # N
    pairs = total // 2  # 0.5 * (popSize + mod(popSize, 2))
    units = ctx.units  # the DNA: genes in SAP table order (linked frames = one gene)

    if len(units) < 3:
        raise ValueError(
            f"Three-point crossover needs at least 3 genes, but only {len(units)} are free "
            f"({len(ctx.frozenFrames)} frozen frame(s) are not counted; linked frames count as one gene)."
        )

    def rank(individual):
        return ranking_key(individual.fitness)

    for g in range(1, ctx.params.genSize):
        ctx.generation = g
        ctx.offspring = []

        if ctx.experience is not None:
            ctx.experience.start_generation(g)  # failed sections are blocked by generation

        for m in range(1, pairs + 1):
            ctx.monitor.status(
                f"Generation {g}: pair {m} of {pairs} - selecting the parents"
            )

            # 9.1.1 / 9.1.2  tournament: the two best of tournamentSize random members
            parent_a, parent_b = tournament_parents(
                ctx.population, ctx.params.tournamentSize, ctx.rng, rank
            )

            # 9.1.3  three different random cut points (1 .. number of genes = units)
            cuts = random_cut_points(len(units), ctx.rng)

            logger.info(
                "Step 9.1 - Parents and cuts: g=%d m=%d, parents=%s x %s, cuts=%s",
                g, m, parent_a.name, parent_b.name, cuts,
            )

            # 9.1.4  three-point crossover
            children = three_point_crossover(units, parent_a.genes, parent_b.genes, cuts)
            children = tuple(_complete_genes(ctx, child) for child in children)
            directed = ctx.params.directedMutationPercent
            randomly = ctx.params.randomMutationPercent
            attempts: tuple[dict[int, str], dict[int, str]] = ({}, {})  # experience sharing / probe, per child

            # 9.1.5  directed and random mutation
            if directed > 0 or randomly > 0:
                swaps = crossover_swaps(len(units), cuts)
                sources = (
                    [(parent_b if s else parent_a).fitness for s in swaps],
                    [(parent_a if s else parent_b).fitness for s in swaps],
                )
                children = tuple(
                    mutate_child(
                        child, units, ctx.unitChoices, ctx.unitOrders, src,
                        ctx.dcrGoal, directed, randomly, ctx.rng,
                        label=f"g={g} m={m} child={k}",
                        experience=ctx.experience,
                        attempts=attempts[k - 1],
                    )
                    for k, (child, src) in enumerate(zip(children, sources), start=1)
                )

            # 9.1.6  column width / height rule: repair the columns of both children
            if ctx.columnRule is not None:
                repaired = [
                    repair_columns(child, units, ctx.unitChoices, ctx.columnRule)
                    for child in children
                ]
                children = tuple(genes for genes, _count in repaired)
                logger.info(
                    "Step 9.1.6 - Column repair: g=%d m=%d, units changed child1=%d, child2=%d",
                    g, m, repaired[0][1], repaired[1][1],
                )

            # 9.1.7  model and fitness of both children (members N+1 .. 2N)
            for offset, genes in enumerate(children):
                member = total + 2 * (m - 1) + 1 + offset
                _pause_point(ctx, f"Generation {g}, before member {member} of {2 * total}")
                ctx.monitor.status(
                    f"Generation {g}: building member {member} of {2 * total}"
                )
                ctx.offspring.append(_make_member(ctx, g, member, 2 * total, genes, attempts[offset]))

        logger.info(
            "Step 9.1 - Children: g=%d, count=%d, folder=Generation-%d", g, len(ctx.offspring), g
        )

        _pause_point(ctx, f"Generation {g}, before selecting the survivors")
        _step9_2_next_generation(ctx, g, total, selection_key)
        _report_generation(ctx, g + 1)


def _step9_2_next_generation(ctx: GAContext, g: int, size: int, rank) -> None:
    """Step 9.2: the `size` best of parents + children (2N members in
    Generation-g) are copied to Generation-(g+1) and become the population.

    Only the model file (.sdb, which keeps the analysis results) is copied,
    into `Generation-(g+1)/Gen-(g+1)-k/Gen-(g+1)-k.sdb`; the originals stay
    in Generation-g.
    """

    pool = ctx.population + ctx.offspring  # parents first: they win equal scores

    ctx.monitor.status(
        f"Generation {g + 1}: copying the best {size} of {len(pool)} members"
    )

    survivors = select_survivors(pool, rank, size)

    # The last evaluated model is still open in SAP2000 (its file may be
    # locked): open the reference model, which is outside the database folder.
    ctx.sap.open_model(ctx.sapPath)

    generation_dir = Path(ctx.params.modelsFolder) / f"Generation-{g + 1}"
    next_population: list[Individual] = []

    for position, individual in enumerate(survivors, start=1):
        ctx.monitor.raise_if_cancelled()

        name = member_name(g + 1, position)
        path = copy_member_model(individual.path, generation_dir / name, name)
        next_population.append(
            Individual(name, path, dict(individual.genes), individual.fitness, individual.ruleViolations)
        )

    ctx.population = next_population
    ctx.offspring = []
    ctx.generation = g + 1

    logger.info(
        "Step 9.2 - Survivors: g=%d, members=%d, folder=%s", g, len(next_population), generation_dir
    )


RUN_BANNER_WIDTH = 78


def _log_run_banner(ctx: GAContext) -> None:
    """Make the start of a new run easy to find in the log (gap + framed block)."""

    mode = (
        f"resume from {ctx.firstGenerationFolder}"
        if ctx.firstGenerationFolder
        else "random initial population"
    )

    logger.info("")
    logger.info("=" * RUN_BANNER_WIDTH)
    logger.info("NEW RUN: Auto Design genetic algorithm")
    logger.info("Mode=%s", mode)
    logger.info("Reference=%s", ctx.sapPath)
    logger.info(
        "Population=%d, tournament=%d, generations=%d, models folder=%s",
        ctx.params.popSize, ctx.params.tournamentSize, ctx.params.genSize,
        ctx.params.modelsFolder,
    )
    logger.info("=" * RUN_BANNER_WIDTH)


def run_ga(ctx: GAContext) -> None:
    # Steps in order; the first one is step FIRST_RUN_STEP.
    steps = (
        step5_material_types,
        step6_frame_sections,
        step7_geometry,
        step8_resume_population if ctx.firstGenerationFolder else step8_initial_population,
        step9_generations,
    )

    _log_run_banner(ctx)

    ctx.monitor.progress(0.0)
    prepare_database_folder(ctx)

    for step in steps:
        _pause_point(ctx, f"before {step.__name__}")
        step(ctx)

    best = min(ctx.population, key=selection_key)
    logger.info(
        "Run - Finished: best member=%s, cost=%.6g, W=%.6g, CV=%.6g, file=%s",
        best.name, best.fitness.cost, best.fitness.weight, best.fitness.cv, best.path,
    )
    logger.info("=" * RUN_BANNER_WIDTH)


