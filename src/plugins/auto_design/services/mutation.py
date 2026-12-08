"""Auto Design - step 9.1.5: directed and random mutation of a child (no Qt, no SAP).

After the crossover a child gets two kinds of mutation, both on UNITS (a unit
is one frame or a group of linked frames, see `gene_groups.py`):

1. Directed mutation: only units that NEED a change are candidates. The
   largest governing ratio r_gov of the unit decides how many steps the
   section moves in the strong -> weak order of the unit's allowed sections:

       r_gov <  0.5         1 step weaker       1.0 < r_gov <= 1.2   1 step stronger
       0.5 <= r_gov <= 1.0  no change           1.2 < r_gov <= 2.0   2 steps stronger
                                                r_gov > 2.0          3 steps stronger

   A unit is a candidate exactly when this table gives a move (steps != 0),
   i.e. r_gov < 0.5 or r_gov > 1.0. The table lives ONLY in `weaker_steps`:
   changing it changes the move and the candidate rule together
   (`plan_directed_move` is the single place that uses it).
   From `directedPercent` % of ALL units (the quota) the units are taken
   among the candidates: all of them when there are no more candidates than
   the quota, otherwise a random subset of the size of the quota. A unit
   that is not a candidate is never chosen by the directed mutation.

   r_gov = max(stress ratio / DCR goal, deflection ratio) of the frame. The
   KIND of the larger one decides the order:

       deflection                       -> I33
       stress, MMajRatio is the largest -> Z33
       stress, MMinRatio is the largest -> Z22
       stress, PRatio is the largest    -> Area

   The three stress components are compared at the governing load combination
   of the frame (they come from one row of the steel design table, see
   `design_results.read_steel_flexure_ratios`). A concrete frame has no such ratios (SAP2000 gives no detail results for
   concrete) and always uses Z33, logged as "major bending". A STEEL frame
   without them is a real gap and is logged as "not found" (it also uses Z33). On a tie the order of the list above
   wins (deflection loses to stress, then Z33, Z22, Area).
   The orders only contain the sections allowed for the unit (type of the
   frames and Material Type), so a step never leaves the allowed sections.
   A unit with no ratio, or whose current section is not in its order list,
   cannot move and is not a candidate.
2. Random mutation: `randomPercent` % of the units, chosen among the units NOT
   chosen for the directed mutation, get a new random allowed section
   (unchanged by the candidate rule above).

A child has no analysis yet, so r_gov of a unit is taken from the PARENT that
gave this unit to the child (the parent's section is the one that was checked).
"""
from __future__ import annotations

import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass

from src.plugins.auto_design.services.fitness import Fitness
from src.plugins.auto_design.services.section_ordering import (
    AXIAL,
    DEFLECTION,
    MAJOR,
    MINOR,
    NOT_FOUND,
    step_section,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DirectedMove:
    """What the directed mutation would do to one unit."""

    ratio: float  # r_gov of the unit
    kind: str  # order kind (MAJOR, MINOR, AXIAL, DEFLECTION)
    steps: int  # steps toward weaker sections (negative = stronger), never 0
    section: str  # the section after the move (may equal the current one at the end of the list)


def weaker_steps(r_gov: float) -> int:
    """Steps toward weaker sections (negative = stronger) for a ratio.
    0 means no change: such a unit is not a candidate of the directed mutation."""

    if r_gov < 0.5:
        return 1  # cautious: only one step weaker
    if r_gov <= 1.0:  # 0.5 .. 1.0: no change
        return 0
    if r_gov <= 1.2:
        return -1
    if r_gov <= 2.0:
        return -2
    return -3

def stress_order_kind(fitness: Fitness, frame: str) -> str:
    """Order kind used when the MAJOR ratio of `frame` governs: the largest of
    MMajRatio (MAJOR, Z33), MMinRatio (MINOR, Z22) and PRatio (AXIAL, Area).

    A concrete frame has none of the three (SAP2000 gives no detail design
    results for concrete): it always gets MAJOR (Z33), logged as major bending.
    For a steel frame whose three ratios are unavailable, return NOT_FOUND
    (a real gap, kept visible in the log). NOT_FOUND still sorts by Z33.
    """

    if frame in fitness.concreteFrames:
        return MAJOR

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
def unit_governing(
    unit: Sequence[str], fitness: object, dcr_goal: float
) -> tuple[float, str] | None:
    """(largest r_gov of the frames of the unit, order kind of that ratio), or
    None when the parent has no ratio for these frames. On a tie stress wins
    over deflection."""

    if not isinstance(fitness, Fitness):
        return None

    best: tuple[float, str] | None = None

    for frame in unit:
        candidates = []
        stress = fitness.stressRatios.get(frame)
        deflection = fitness.deflectionRatios.get(frame)

        if stress is not None:
            candidates.append((stress / dcr_goal, stress_order_kind(fitness, frame)))

        if deflection is not None:
            candidates.append((deflection, DEFLECTION))

        for ratio, kind in candidates:
            if best is None or ratio > best[0]:
                best = (ratio, kind)

    return best


def plan_directed_move(
    index: int,
    unit: Sequence[str],
    current: str,
    fitness: object,
    dcr_goal: float,
    orders: dict[str, list[list[str]]],
) -> DirectedMove | None:
    """THE rule of the directed mutation, used for both choosing and moving.

    Returns the move of a unit, or None when the unit must not be touched:
    the parent has no ratio for it, `weaker_steps` gives no change, or the
    current section is not in the order list of the unit. A unit is a
    candidate of the directed mutation exactly when this returns a move.
    `index` is the position of the unit in `units` / `orders[kind]`."""

    found = unit_governing(unit, fitness, dcr_goal)

    if found is None:
        return None

    ratio, kind = found
    steps = weaker_steps(ratio)

    if steps == 0:
        return None

    section = step_section(orders[kind][index], current, steps)

    if section is None:
        return None

    return DirectedMove(ratio, kind, steps, section)


def _count(units: int, percent: float) -> int:
    return min(units, int(units * percent / 100.0 + 0.5))


def _unit_label(unit: Sequence[str]) -> str:
    """Short name of a unit for the log: the first three frames, then the count of the rest."""

    shown = ",".join(unit[:3])

    return shown if len(unit) <= 3 else f"{shown},+{len(unit) - 3}"


def _steps_text(steps: int) -> str:
    return f"{abs(steps)} step(s) {'weaker' if steps > 0 else 'stronger'}"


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
) -> dict[str, str]:
    """Genes of the child after the directed and the random mutation.

    choices : allowed sections of every unit (`gene_groups.unit_options`)
    orders  : kind -> for every unit its allowed sections, strong -> weak
              (needed only when directedPercent > 0)
    sources : for every unit the Fitness of the parent that gave it to the child
    label   : text shown in the log lines, for example "g=2 m=3 child=1"

    Directed mutation: the quota is directedPercent % of ALL units; the units
    are chosen among the candidates only (see `plan_directed_move`). The log
    gets one summary line (with the number of candidates), one line for every
    unit chosen for the directed mutation and one line with the units changed
    by the random mutation.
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
                i, units[i], genes[units[i][0]], sources[i], dcr_goal, orders
            )

            if plan is not None:
                plans[i] = plan

    candidates = list(plans)
    directed = candidates if len(candidates) <= quota else rng.sample(candidates, quota)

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

        directed_lines.append(
            f"Step 9.1.5 - Directed{tag}: unit={_unit_label(unit)} ({len(unit)} frames), "
            f"r_gov={plan.ratio:.3f}, kind={plan.kind}, move={_steps_text(plan.steps)}, "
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

    logger.info(
        "Step 9.1.5 - Mutation%s: directed quota=%d, candidates=%d, chosen=%d (changed=%d), random chosen=%d",
        tag, quota, len(candidates), len(directed), moved, len(randomly),
    )

    for line in directed_lines:
        logger.info(line)

    if random_changes:
        logger.info("Step 9.1.5 - Random%s: %s", tag, "; ".join(random_changes))

    return result