"""Auto Design - experience sharing: directed mutation of the units whose ratios are already acceptable
(steps 8.0, 8, 9.1.5 and 9.1.7; no Qt; SAP2000 is only used to read two tables once, in step 8.0).

WHY
Directed mutation (`mutation.py`) repairs the units whose r_gov is above 1 (feasibility). A unit with r_gov <= 1
gets no step, so its COST is pushed down by experience sharing. The members of a run design the same frames again
and again; a frame that was designed well in one member is a good hint for the same frame in the others. The
"experience" is kept per UNIT (one frame or a group of linked frames, the DNA unit of `gene_groups.py`).

WHEN A UNIT IS A CANDIDATE (decided in `mutation.plan_directed_move`, the single place of the rule)
    r_gov above 1.0            steps stronger                  tier 1 (feasibility)
    r_gov below 0.85           experience, else a probe        tier 2 (cost)     <- this module
    0.85 <= r_gov <= 1.0       experience only, never a probe  tier 2 (cost)     <- this module
The directed quota is filled with tier 1 first; what is left goes to tier 2 (see `mutation.mutate_child`).

EXPERIENCE SHARING OF ONE UNIT (r_gov <= 1.0)
  a) the cheapest section of the unit's record that passed, is not blocked, differs from the current one and costs
     less than the unit costs now (cost in the parent that gave the unit) is given to the unit;
  b) otherwise, only when r_gov < `EXPERIENCE_UPPER`, PROBE (Persian: kavesh): one step weaker in the strong -> weak
     order of the unit. It is a plain exploration step, with no cost check: a weaker section is usually cheaper.
     A blocked section is not probed;
  c) otherwise the unit is not a candidate.

THE RECORD (one per unit, `ExperienceSharing`)
* passed : section -> lowest cost of the unit seen with that section in an accepted observation,
* failed : section -> (number of failures, generation of the last one).
An observation is ACCEPTED (a pass) only when the member is feasible (CV <= CV_EPSILON) and the unit passes (every
ratio of every frame <= 1, no design error, see `unit_status`), at any r_gov. Every qualified unit of a feasible
member is recorded, not only the mutated ones. The pass of an infeasible member says little (a weak neighbour changes
the load of the unit), so it is never recorded. A pass records the cost and removes the failures of that section
(also a permanent flag).
A FAILURE is recorded only for a section that an attempt (experience sharing or probe) gave to the unit in this very
member, and in any member: a feasible member cannot contain a failing unit, so failures can only be seen in
infeasible members. Several failures of a section in one generation count once.
BLOCKING: a section that failed in generation g is blocked for the rest of g and for the next
`FAILURE_BLOCK_GENERATIONS` generations (the loads of the unit change with its neighbours, so it gets a new chance).
After `MAX_FAILURES` failures the block is permanent. `start_generation` tells the record the current generation.
The record is updated after every evaluation, so the children of the same generation already profit from it.

COST OF A FRAME
    cost = kg per metre of the section x length x price per kg of its Material Type (step 4.2)
           + rebar weight of the frame (rebar_weight.py) x rebar price
The kg per metre comes from the section Area and the UnitWeight of the material (read once in step 8.0).
NOTE: the weight modifier of the section / frame (property modifier 8, `PropFrame.SetModifiers`) is NOT considered,
so the cost can differ a little from the weight SAP2000 reports for the model. Only the ORDER of the costs matters here.

SWITCHES (constants of this module, not user inputs for now)
    EXPERIENCE_SHARING_ENABLED, DISABLED_ROLES, DISABLED_MATERIAL_TYPES (lower case, as the Material Type of step 5).
A unit takes part when none of its frames has a disabled role or material and the cost of the reference section of
every frame and of every allowed section of the unit is known. Frozen frames are in no unit, so with every unit frozen
there is nothing to record.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from src.core.sap_client import SapClient, SapError
from src.plugins.auto_design.services.fitness import CostPrices, Fitness, is_feasible
from src.plugins.auto_design.services.sap_tables import pick_field
from src.plugins.auto_design.services.section_materials import SECTION_TABLE

logger = logging.getLogger(__name__)

# names of the moves (log text and `DirectedMove.action`)
EXPERIENCE_SHARING = "experience sharing"
PROBE = "probe"

# switches
EXPERIENCE_SHARING_ENABLED = True
DISABLED_ROLES: frozenset[str] = frozenset()  # for example frozenset({"horizontalBrace"})
DISABLED_MATERIAL_TYPES: frozenset[str] = frozenset()  # for example frozenset({"concrete"})

# experience sharing and probe
EXPERIENCE_UPPER = 0.85  # no probe for a unit at or above this r_gov (the record is still used up to r_gov = 1)
FAILURE_BLOCK_GENERATIONS = 3  # generations a failed section stays blocked (after the one in which it failed)
MAX_FAILURES = 3  # failures after which a section is blocked for good

MATERIAL_MECHANICAL_TABLE = "Material Properties 02 - Basic Mechanical Properties"
UNIT_WEIGHT_FIELD = "UnitWeight"  # kgf/m3 in kgf-m-C (to be checked on a real model)

_RATIO_EPS = 1e-9


def _to_float(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


# ---------------------------------------------------------------------
# Cost of a frame
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class CostModel:
    """Everything the cost of a frame needs, built once in step 8.0."""

    kgPerMetre: dict[str, float]  # section -> kg per metre (Area x UnitWeight, no rebar)
    pricePerKg: dict[str, float]  # section -> price of 1 kg of the Material Type of the section
    lengths: dict[str, float]  # frame -> length (m)
    rebarPrice: float

    def frame_costs(
        self, genes: Mapping[str, str], rebarWeights: Mapping[str, float]
    ) -> dict[str, float]:
        """Frame -> cost, for the frames whose section and length are known."""

        result: dict[str, float] = {}

        for frame, section in genes.items():
            per_metre = self.kgPerMetre.get(section)
            length = self.lengths.get(frame)

            if per_metre is None or length is None:
                continue

            result[frame] = (
                per_metre * length * self.pricePerKg[section]
                + rebarWeights.get(frame, 0.0) * self.rebarPrice
            )

        return result


def read_cost_model(
    client: SapClient,
    sections: Iterable[str],
    materialTypes: Mapping[str, str],
    prices: CostPrices,
    lengths: dict[str, float],
) -> CostModel:
    """CostModel of the given sections (the reference model must be open).

    `materialTypes` = section -> Material Type of step 5. A section with no Area, no UnitWeight or a Material Type
    that is neither Steel nor Concrete is left out (the units that can use it do not take part) and one warning
    lists them. SapError when a table has no field with the expected name."""

    wanted = set(sections)
    price_of_type = {"steel": prices.steel, "concrete": prices.concrete}

    unit_weight: dict[str, float] = {}

    for row in client.read_table(MATERIAL_MECHANICAL_TABLE):
        value = _to_float(pick_field(row, UNIT_WEIGHT_FIELD, MATERIAL_MECHANICAL_TABLE))

        if value is not None:
            unit_weight[pick_field(row, "Material", MATERIAL_MECHANICAL_TABLE)] = value

    kg_per_metre: dict[str, float] = {}
    price_per_kg: dict[str, float] = {}
    skipped: list[str] = []

    for row in client.read_table(SECTION_TABLE):
        name = pick_field(row, "SectionName", SECTION_TABLE)

        if name not in wanted:
            continue

        area = _to_float(pick_field(row, "Area", SECTION_TABLE))
        weight = unit_weight.get(pick_field(row, "Material", SECTION_TABLE))
        kind = materialTypes.get(name, "").lower()

        if area is None or area <= 0.0 or weight is None or kind not in price_of_type:
            skipped.append(name)
            continue

        kg_per_metre[name] = area * weight
        price_per_kg[name] = price_of_type[kind]

    missing = sorted(wanted - set(kg_per_metre) - set(skipped))
    skipped.extend(missing)

    if skipped:
        shown = ", ".join(sorted(skipped)[:10]) + (" ..." if len(skipped) > 10 else "")
        logger.warning(
            "Experience sharing: sections without a cost (no Area, no UnitWeight or not Steel / Concrete)=%d (%s)",
            len(skipped), shown,
        )

    return CostModel(kg_per_metre, price_per_kg, dict(lengths), prices.rebar)


# ---------------------------------------------------------------------
# Is a unit accepted in a member?
# ---------------------------------------------------------------------


def unit_status(unit: Sequence[str], fitness: Fitness, dcrGoal: float) -> tuple[bool, float] | None:
    """(passes, r_gov) of a unit in an analyzed member, or None when it cannot be told.

    r_gov = max over the frames of max(stress / DCR goal, deflection, fcc, column / beam, joint shear): the same formula as
    `mutation.unit_governing`. A unit passes when r_gov <= 1 and no frame is a concrete beam without fcc (a concrete
    beam with a design error, or without section data, has no fcc; its stress ratio alone could hide the error
    when the DCR goal is large). A frame with no ratio at all makes the answer unknown, unless another frame
    already fails."""

    worst = float("-inf")
    failed = False
    unknown = False

    for frame in unit:
        values = []
        stress = fitness.stressRatios.get(frame)
        deflection = fitness.deflectionRatios.get(frame)
        arrangement = fitness.arrangementRatios.get(frame)

        if stress is not None:
            values.append(stress / dcrGoal)

        for extra in (fitness.columnBeamRatios.get(frame), fitness.jointShearRatios.get(frame)):
            if extra is not None:
                values.append(extra)

        if deflection is not None:
            values.append(deflection)

        if arrangement is not None:
            values.append(arrangement)

        if frame in fitness.concreteBeams and arrangement is None:
            failed = True

        if not values:
            unknown = True
            continue

        worst = max(worst, *values)

    if failed:
        return False, float("inf")

    if unknown or worst == float("-inf"):
        return None

    return worst <= 1.0 + _RATIO_EPS, worst


# ---------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------


class ExperienceSharing:
    """The experience of a run: for every unit, the sections that passed (with their cost) and the sections whose
    attempt failed. `index` is the position of the unit in `units` (the same index as `ctx.unitChoices`)."""

    def __init__(
        self,
        units: Sequence[tuple[str, ...]],
        choices: Sequence[Sequence[str]],
        qualified: Iterable[int],
        model: CostModel,
    ) -> None:
        self.units = list(units)
        self.choices = [set(c) for c in choices]
        self.qualified = frozenset(qualified)
        self.model = model
        self.generation = 1
        self._passed: dict[int, dict[str, float]] = {}
        self._failed: dict[int, dict[str, tuple[int, int]]] = {}  # section -> (failures, last generation)
        self.passesRecorded = 0
        self.failuresRecorded = 0

    def start_generation(self, generation: int) -> None:
        self.generation = generation

    # -- reading ----------------------------------------------------------

    def is_qualified(self, index: int) -> bool:
        return index in self.qualified

    def is_blocked(self, index: int, section: str, generation: int | None = None) -> bool:
        """True when the section must not be tried for the unit (in `generation`, default the current one)."""

        entry = self._failed.get(index, {}).get(section)

        if entry is None:
            return False

        failures, last = entry
        now = self.generation if generation is None else generation

        return failures >= MAX_FAILURES or now - last <= FAILURE_BLOCK_GENERATIONS

    def frame_costs(self, genes: Mapping[str, str], rebarWeights: Mapping[str, float]) -> dict[str, float]:
        return self.model.frame_costs(genes, rebarWeights)

    @staticmethod
    def unit_cost(unit: Sequence[str], frameCosts: Mapping[str, float]) -> float | None:
        """Total cost of the frames of a unit, None when the cost of one frame is not known."""

        total = 0.0

        for frame in unit:
            cost = frameCosts.get(frame)

            if cost is None:
                return None

            total += cost

        return total

    def best_section(self, index: int, current: str, currentCost: float | None) -> str | None:
        """Cheapest passed section of the unit that is not blocked, differs from `current` and costs less than
        `currentCost`. None when there is none (or the current cost is not known)."""

        passed = self._passed.get(index)

        if not passed or currentCost is None:
            return None

        best: tuple[str, float] | None = None

        for section, cost in passed.items():
            if section == current or cost >= currentCost or self.is_blocked(index, section):
                continue

            if best is None or cost < best[1]:
                best = (section, cost)

        return None if best is None else best[0]

    # -- writing ----------------------------------------------------------

    def record(
        self,
        genes: Mapping[str, str],
        fitness: object,
        attempts: Mapping[int, str],
        dcrGoal: float,
    ) -> None:
        """Learn from one evaluated member. `attempts` = unit index -> the section that experience sharing or a
        probe gave to the unit of this member (a unit whose section was changed afterwards is ignored)."""

        if not isinstance(fitness, Fitness):
            return

        feasible = is_feasible(fitness)

        for index in self.qualified:
            unit = self.units[index]
            section = genes[unit[0]]

            if section not in self.choices[index] or any(genes[f] != section for f in unit[1:]):
                continue

            status = unit_status(unit, fitness, dcrGoal)

            if status is None:
                continue

            passes, _ratio = status

            if passes:
                if not feasible:
                    continue

                cost = self.unit_cost(unit, fitness.frameCosts)

                if cost is None:
                    continue

                passed = self._passed.setdefault(index, {})

                if section not in passed or cost < passed[section]:
                    passed[section] = cost

                self._failed.get(index, {}).pop(section, None)
                self.passesRecorded += 1
            elif attempts.get(index) == section:
                self._record_failure(index, section)

    def _record_failure(self, index: int, section: str) -> None:
        entries = self._failed.setdefault(index, {})
        failures, last = entries.get(section, (0, None))

        if last == self.generation:  # counted once per generation
            return

        entries[section] = (failures + 1, self.generation)
        self.failuresRecorded += 1

    # -- report -----------------------------------------------------------

    def summary_line(self, generation: int) -> str:
        """`blocked` and `permanent` are counted for an attempt made in `generation`."""

        entries = sum(len(v) for v in self._passed.values())
        blocked = sum(self.is_blocked(i, s, generation) for i, v in self._failed.items() for s in v)
        permanent = sum(n >= MAX_FAILURES for v in self._failed.values() for n, _last in v.values())

        return (
            f"Generation {generation} - Experience sharing: qualified units={len(self.qualified)}, "
            f"units with entries={len(self._passed)}, entries={entries}, blocked sections={blocked}, permanent={permanent}, "
            f"passes recorded={self.passesRecorded}, failures recorded={self.failuresRecorded}"
        )


# ---------------------------------------------------------------------
# Step 8.0
# ---------------------------------------------------------------------


def qualified_units(
    units: Sequence[tuple[str, ...]],
    choices: Sequence[Sequence[str]],
    roles: Mapping[str, str],
    frameSections: Mapping[str, str],
    materialTypes: Mapping[str, str],
    model: CostModel,
) -> frozenset[int]:
    """Indexes of the units that take part (see the switches in the module docstring)."""

    result: set[int] = set()
    no_cost = 0

    for index, (unit, allowed) in enumerate(zip(units, choices)):
        if any(roles.get(f) in DISABLED_ROLES for f in unit):
            continue

        if any(materialTypes.get(frameSections[f], "").lower() in DISABLED_MATERIAL_TYPES for f in unit):
            continue

        known = (
            all(frameSections[f] in model.kgPerMetre and f in model.lengths for f in unit)
            and all(s in model.kgPerMetre for s in allowed)
        )

        if not known:
            no_cost += 1
            continue

        result.add(index)

    if no_cost:
        logger.warning("Experience sharing: units left out because the cost of a section or a frame is unknown=%d", no_cost)

    return frozenset(result)


def build_experience_sharing(
    client: SapClient,
    units: Sequence[tuple[str, ...]],
    choices: Sequence[Sequence[str]],
    roles: Mapping[str, str],
    frameSections: Mapping[str, str],
    materialTypes: Mapping[str, str],
    prices: CostPrices,
    lengths: dict[str, float],
) -> ExperienceSharing | None:
    """Step 8.0: the experience record of the run (the reference model must be open). None when experience sharing
    is switched off, a table cannot be read (one warning in the log) or no unit takes part."""

    if not EXPERIENCE_SHARING_ENABLED:
        logger.info("Step 8.0 - Experience sharing: switched off in experience_sharing.py")
        return None

    sections = set(frameSections.values())

    for allowed in choices:
        sections.update(allowed)

    try:
        model = read_cost_model(client, sections, materialTypes, prices, lengths)
    except SapError as exc:
        logger.warning("Experience sharing: off, the cost tables could not be read (%s)", exc)
        return None

    qualified = qualified_units(units, choices, roles, frameSections, materialTypes, model)

    logger.info(
        "Step 8.0 - Experience sharing: units=%d, qualified units=%d, sections with a cost=%d, probe below=%.2f",
        len(units), len(qualified), len(model.kgPerMetre), EXPERIENCE_UPPER,
    )

    if not qualified:
        return None

    return ExperienceSharing(units, choices, qualified, model)
