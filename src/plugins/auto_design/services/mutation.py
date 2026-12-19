"""Auto Design - step 9.1.5: directed and random mutation of a child (no Qt, no SAP).

After the crossover a child gets two kinds of mutation, both on UNITS (a unit
is one frame or a group of linked frames, see `gene_groups.py`):

1. Directed mutation: only units that NEED a change are candidates. The
   largest governing ratio r_gov of the unit decides how many steps the
   section moves in the strong -> weak order of the unit's allowed sections:

       r_gov <= 1.0         no step              1.2 < r_gov <= 2.0   2 steps stronger
       1.0 < r_gov <= 1.2   1 step stronger      r_gov > 2.0          3 steps stronger

    for concrete beams (also using fcc, see rebar_arrangement.py) in concrete_beam_steps:

       r_gov <= 1.0         no step              r_gov > 2.0          2 steps stronger
       1.0 < r_gov <= 2.0   1 step stronger

   The table lives in two functions: `weaker_steps` for steel frames and concrete columns
   and `concrete_beam_steps` for concrete beams. The function is chosen by the frame that gives
   the governing ratio. No step ever makes a section weaker: below 1.0 the cost is lowered by
   experience sharing and probes (see below). `plan_directed_move` is the single place of the rule.
   From `directedPercent` % of ALL units (the quota) the units are taken among the candidates: all
   of them when there are no more candidates than the quota, otherwise a random subset of the size
   of the quota. A unit that is not a candidate is never chosen by the directed mutation.

   Ratios of a frame (the largest one is r_gov, the kind of that ratio decides the order):

       steel frame     stress / DCR goal   MMajRatio largest -> "major bending", Z33
                                           MMinRatio largest -> "minor bending", Z22
                                           PRatio largest    -> "axial", Area
                                           none available    -> "not found", Z33 (a real gap)
       concrete column PMMRatio / DCR goal "concrete column", Area (equal Area: rebar area As)
       concrete beam   design error (fixed ERROR_RATIO / DCR goal, 0 without error)
                                           "major bending", Z33
       beam            deflection ratio    "deflection", I33   (steel and concrete beams)
       concrete beam   fcc (rebar arrangement, rebar_arrangement.py; NOT divided by the
                       DCR goal, it only measures constructibility)
                                           "rebar arrangement", Area
       concrete column column / beam r = 1.2 / (column / beam capacity ratio of SAP2000) and
                       joint shear r (both NOT divided by the DCR goal; 1.0 = the limit)
                                           "column/beam capacity" / "joint shear", Area

   The three steel stress components are compared at the governing load combination
   of the frame (one row of the steel design table, see
   `design_results.read_steel_flexure_ratios`). On a tie the order of the
   table above wins from the top (stress, then deflection, then rebar arrangement;
   Z33, Z22, Area among the three steel components).
   The orders only contain the sections allowed for the unit (type of the
   frames and Material Type), so a step never leaves the allowed sections.
   A unit with no ratio, or whose current section is not in its order list,
   cannot move and is not a candidate.

   EXPERIENCE SHARING (`experience_sharing.py`): a unit with r_gov <= 1.0 is a candidate with the goal of lowering
   the COST: it gets (a) the cheapest section of the experience of its unit that is cheaper than the unit is now, else
   (b) only when r_gov is below `EXPERIENCE_UPPER` (0.85), a PROBE (kavesh, one step weaker in its strong -> weak
   order, unless that section is blocked), else it is not a candidate.

   TIERS of the quota: the units with r_gov above 1.0 (steps stronger, tier 1 = feasibility) are taken first; only the
   quota that is left goes to the other candidates (tier 2 = cost: experience sharing, probe). Inside a tier the
   choice is random. So the feasibility of a member is never slowed down by the cost candidates.
2. Random mutation: `randomPercent` % of the units, chosen among the units NOT
   chosen for the directed mutation, get a new random allowed section
   (different from the current one when possible).

A child has no analysis yet, so r_gov of a unit is taken from the PARENT that
gave this unit to the child (the parent's section is the one that was checked).
"""
from __future__ import annotations

import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass

from src.plugins.auto_design.services.experience_sharing import (
    EXPERIENCE_SHARING,
    EXPERIENCE_UPPER,
    PROBE,
    ExperienceSharing,
)
from src.plugins.auto_design.services.fitness import Fitness
from src.plugins.auto_design.services.section_ordering import (
    ARRANGEMENT,
    AXIAL,
    COLUMN_BEAM,
    CONCRETE_COLUMN,
    DEFLECTION,
    JOINT_SHEAR,
    MAJOR,
    MINOR,
    NOT_FOUND,
    order_list_kind,
    step_section,
)

logger = logging.getLogger(__name__)

TIER_FEASIBILITY = 1  # r_gov above 1: the unit gets a stronger section
TIER_COST = 2  # r_gov up to 1: the aim is a lower cost
STEPS = "steps"  # action: a step of the strong -> weak order (weaker_steps / concrete_beam_steps)


@dataclass(frozen=True)
class DirectedMove:
    """What the directed mutation would do to one unit."""

    ratio: float  # r_gov of the unit
    kind: str  # order kind (MAJOR, MINOR, AXIAL, DEFLECTION); EXPERIENCE_SHARING for a move taken from the experience
    steps: int  # steps toward weaker sections (negative = stronger); 0 for a move taken from the experience
    section: str  # the section after the move (may equal the current one at the end of the list)
    tier: int = TIER_COST  # TIER_FEASIBILITY or TIER_COST (priority in the quota)
    action: str = STEPS  # STEPS, EXPERIENCE_SHARING or PROBE


def weaker_steps(r_gov: float) -> int:
    """Steps toward weaker sections (negative = stronger) for a ratio; never positive.
    0 means no step: such a unit is left to experience sharing.
    This method is used for steel sections and concret columns."""

    if r_gov <= 1.0:
        return 0
    if r_gov <= 1.2:
        return -1
    if r_gov <= 2.0:
        return -2
    return -3

def concrete_beam_steps(ratio: float) -> int:
    """Same meaning as `weaker_steps`, for the governing ratio of a CONCRETE BEAM
    (design error 1.5, deflection, rebar arrangement fcc). It is a separate function
    on purpose so the steps of the concrete beams can change without touching the
    steel ones."""

    if ratio <= 1.0:
        return 0
    if ratio <= 2.0:
        return -1
    return -2

def stress_order_kind(fitness: Fitness, frame: str) -> str:
    """Order kind used when the STRESS ratio of `frame` governs.

    Steel: the largest of MMajRatio (MAJOR, Z33), MMinRatio (MINOR, Z22) and
    PRatio (AXIAL, Area). If the three ratios are unavailable the result is
    NOT_FOUND (a real gap, kept visible in the log; it still sorts by Z33).

    Concrete column: CONCRETE_COLUMN (Area, then rebar area As).

    Concrete beam (its stress ratio is only the fixed design-error ratio): MAJOR (Z33).
    """

    if frame in fitness.concreteFrames:
        # SAP2000 gives no detail results for concrete: one PMM ratio per column,
        # only an error message per beam.
        return MAJOR if frame in fitness.concreteBeams else CONCRETE_COLUMN

    candidates = (
        (fitness.majorRatios.get(frame), MAJOR),
        (fitness.minorRatios.get(frame), MINOR),
        (fitness.axialRatios.get(frame), AXIAL),
    )

    best: tuple[float, str] | None = None

    for value, kind in candidates:
        if value is None:
            continue

        if best is None or value > best[0]:
            best = (value, kind)

    return best[1] if best is not None else NOT_FOUND

def _governing_with_frame(
    unit: Sequence[str], fitness: object, dcr_goal: float
) -> tuple[float, str, str] | None:
    """(largest r_gov of the frames of the unit, order kind of that ratio, the frame
    that gave it), or None when the parent has no ratio for these frames. On a tie
    stress wins over deflection, deflection over the rebar arrangement (fcc), fcc over the
    column / beam ratio and that over the joint shear ratio. fcc, the column / beam ratio
    and the joint shear ratio are NOT divided by the DCR goal."""

    if not isinstance(fitness, Fitness):
        return None

    best: tuple[float, str, str] | None = None

    for frame in unit:
        candidates = []
        stress = fitness.stressRatios.get(frame)
        deflection = fitness.deflectionRatios.get(frame)
        arrangement = fitness.arrangementRatios.get(frame)

        if stress is not None:
            candidates.append((stress / dcr_goal, stress_order_kind(fitness, frame)))

        if deflection is not None:
            candidates.append((deflection, DEFLECTION))

        if arrangement is not None:
            candidates.append((arrangement, ARRANGEMENT))

        column_beam = fitness.columnBeamRatios.get(frame)
        joint_shear = fitness.jointShearRatios.get(frame)

        if column_beam is not None:
            candidates.append((column_beam, COLUMN_BEAM))

        if joint_shear is not None:
            candidates.append((joint_shear, JOINT_SHEAR))

        for ratio, kind in candidates:
            if best is None or ratio > best[0]:
                best = (ratio, kind, frame)

    return best

def unit_governing(
    unit: Sequence[str], fitness: object, dcr_goal: float
) -> tuple[float, str] | None:
    """(largest r_gov of the frames of the unit, order kind of that ratio), or
    None when the parent has no ratio for these frames."""

    found = _governing_with_frame(unit, fitness, dcr_goal)

    return None if found is None else found[:2]

def plan_directed_move(
    index: int,
    unit: Sequence[str],
    current: str,
    fitness: object,
    dcr_goal: float,
    orders: dict[str, list[list[str]]],
    experience: ExperienceSharing | None = None,
) -> DirectedMove | None:
    """THE rule of the directed mutation, used for both choosing and moving.

    Returns the move of a unit, or None when the unit must not be touched:
    the parent has no ratio for it, the current section is not in the order list of the unit, or (r_gov <= 1.0)
    experience sharing has nothing to offer.
    A unit is a candidate of the directed mutation exactly when this returns a move.

    * r_gov above 1.0: steps stronger along the order list (`weaker_steps`, or `concrete_beam_steps` when the
      frame that gives the governing ratio is a concrete beam); tier 1.
    * r_gov <= 1.0 and the unit takes part in experience sharing: the cheapest section of the experience of the
      unit; else, below EXPERIENCE_UPPER, a probe (one step weaker); tier 2.
    * otherwise None.

    `index` is the position of the unit in `units` / `orders[kind]`."""

    found = _governing_with_frame(unit, fitness, dcr_goal)

    if found is None:
        return None

    ratio, kind, frame = found
    steps = concrete_beam_steps(ratio) if frame in fitness.concreteBeams else weaker_steps(ratio)

    if steps != 0:
        section = step_section(orders[order_list_kind(kind)][index], current, steps)

        if section is None:
            return None

        return DirectedMove(ratio, kind, steps, section, TIER_FEASIBILITY)

    # Here r_gov <= 1.0: only experience sharing can move the unit.
    if experience is None or not experience.is_qualified(index):
        return None

    current_cost = experience.unit_cost(unit, fitness.frameCosts)
    shared = experience.best_section(index, current, current_cost)

    if shared is not None:
        return DirectedMove(ratio, EXPERIENCE_SHARING, 0, shared, TIER_COST, EXPERIENCE_SHARING)

    if ratio >= EXPERIENCE_UPPER:
        return None

    # Probe: one step weaker in the order of the kind that governs.
    section = step_section(orders[order_list_kind(kind)][index], current, 1)

    if section is None or section == current or experience.is_blocked(index, section):
        return None

    return DirectedMove(ratio, kind, 1, section, TIER_COST, PROBE)


def _count(units: int, percent: float) -> int:
    return min(units, int(units * percent / 100.0 + 0.5))


def _unit_label(unit: Sequence[str]) -> str:
    """Short name of a unit for the log: the first three frames, then the count of the rest."""

    shown = ",".join(unit[:3])

    return shown if len(unit) <= 3 else f"{shown},+{len(unit) - 3}"


def _steps_text(steps: int) -> str:
    return f"{abs(steps)} step(s) {'weaker' if steps > 0 else 'stronger'}"


def _move_text(plan: DirectedMove) -> str:
    if plan.action == EXPERIENCE_SHARING:
        return EXPERIENCE_SHARING

    if plan.action == PROBE:
        return f"{PROBE} ({_steps_text(plan.steps)})"

    return _steps_text(plan.steps)


def _pick(items: list[int], count: int, rng: random.Random) -> list[int]:
    """All the items when there are at most `count`, else a random subset of that size."""

    if count <= 0:
        return []

    return items if len(items) <= count else rng.sample(items, count)


def mutate_child(
    genes: dict[str, str],
    units: Sequence[tuple[str, ...]],
    choices: Sequence[Sequence[str]],
    orders: dict[str, list[list[str]]],
    sources: Sequence[object],
    dcr_goal: float,
    directedPercent: float,
    randomPercent: float,
    rng: random.Random,
    label: str = "",
    experience: ExperienceSharing | None = None,
    attempts: dict[int, str] | None = None,
) -> dict[str, str]:
    """Genes of the child after the directed and the random mutation.

    choices    : allowed sections of every unit (`gene_groups.unit_options`)
    orders     : kind -> for every unit its allowed sections, strong -> weak
                 (needed only when directedPercent > 0)
    sources    : for every unit the Fitness of the parent that gave it to the child
    label      : text shown in the log lines, for example "g=2 m=3 child=1"
    experience : the experience sharing record of the run (None = off)
    attempts   : filled with unit index -> section for every unit that experience sharing or a probe changed
                 (the member that is built from this child gives it to `ExperienceSharing.record`)

    Directed mutation: the quota is directedPercent % of ALL units; the units are chosen among the candidates only
    (see `plan_directed_move`): first the tier 1 candidates (feasibility), then, with the quota that is left, the tier 2
    candidates (cost). The log gets one summary line (with the number of candidates), one line for every unit
    chosen for the directed mutation and one line with the units changed by the random mutation.
    """

    result = dict(genes)
    ids = list(range(len(units)))
    tag = f" [{label}]" if label else ""

    # Directed mutation: candidates = units for which the rule gives a move.
    quota = _count(len(ids), directedPercent)
    plans: dict[int, DirectedMove] = {}

    if quota > 0:
        for i in ids:
            plan = plan_directed_move(
                i, units[i], genes[units[i][0]], sources[i], dcr_goal, orders, experience
            )

            if plan is not None:
                plans[i] = plan

    candidates = list(plans)
    feasibility = [i for i in candidates if plans[i].tier == TIER_FEASIBILITY]
    cost = [i for i in candidates if plans[i].tier != TIER_FEASIBILITY]
    directed = _pick(feasibility, quota, rng)
    directed = directed + _pick(cost, quota - len(directed), rng)

    taken = set(directed)
    free = [i for i in ids if i not in taken]
    randomly = rng.sample(free, min(len(free), _count(len(ids), randomPercent)))

    moved = 0
    directed_lines: list[str] = []

    for i in directed:
        unit = units[i]
        plan = plans[i]
        current = result[unit[0]]

        if plan.section == current:
            outcome = "unchanged (end of the order list)"
        else:
            for frame in unit:
                result[frame] = plan.section

            moved += 1
            outcome = plan.section

            if attempts is not None and plan.action != STEPS:
                attempts[i] = plan.section

        directed_lines.append(
            f"Step 9.1.5 - Directed{tag}: unit={_unit_label(unit)} ({len(unit)} frames), "
            f"r_gov={plan.ratio:.3f}, kind={plan.kind}, move={_move_text(plan)}, tier={plan.tier}, "
            f"section={current}, result={outcome}"
        )

    random_changes: list[str] = []

    for i in randomly:
        current = result[units[i][0]]
        options = [s for s in choices[i] if s != current] or list(choices[i])
        new = rng.choice(options)

        for frame in units[i]:
            result[frame] = new

        random_changes.append(f"{_unit_label(units[i])}: {current} -> {new}")

    shared = sum(plans[i].action == EXPERIENCE_SHARING for i in directed)
    probes = sum(plans[i].action == PROBE for i in directed)

    logger.info(
        "Step 9.1.5 - Mutation%s: directed quota=%d, candidates=%d (feasibility=%d, cost=%d), chosen=%d (changed=%d, "
        "experience sharing=%d, probe=%d), random chosen=%d",
        tag, quota, len(candidates), len(feasibility), len(cost), len(directed), moved, shared, probes, len(randomly),
    )

    for line in directed_lines:
        logger.info(line)

    if random_changes:
        logger.info("Step 9.1.5 - Random%s: %s", tag, "; ".join(random_changes))

    return result
