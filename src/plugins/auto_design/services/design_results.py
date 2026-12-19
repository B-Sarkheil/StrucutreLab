"""Auto Design - results of the SAP2000 analysis and design (no Qt); used by the fitness (steps 8 and 9).

Reads what `fitness_calculator` needs AFTER the analysis and the steel /
concrete design have run:

* the weight of the structure: database table `Material List 1 - By Object
  Type`, column `TotalWeight`, summed (there is no API call for it),
* the column / beam capacity ratio and the joint shear ratio of the concrete columns, from the
  database table "Concrete Design 3 - Joint Summary Data - <code>" (see `read_column_beam_ratios`),
* the governing stress ratio of every frame, from the design API with the
  group "ALL" (so the name of the design code never matters):
    - steel frames:     SapClient.steel_summary  (Ratio),
    - concrete columns: SapClient.concrete_column_summary  (PMMRatio),
    - concrete beams:   SapClient.concrete_beam_summary  (no ratio:
      only an error message, so a failed beam gets a fixed ratio).

Every reader of an ELEMENT constraint returns `frame -> ratio` (demand /
capacity, 1.0 is the limit). Adding a new element constraint (for example
beam deflection) means writing one more reader with this same shape and
merging it in `fitness_calculator` (`fitness.py`) with the other element
readers (`governing_ratios`).

The design combinations are never touched: the design uses the combos the
user selected in the reference model.
"""
from __future__ import annotations

import logging
import math

from dataclasses import dataclass
from src.core.sap_client import SapClient, SapError
from src.plugins.auto_design.services.sap_tables import pick_field
from src.plugins.auto_design.services.section_materials import MATERIAL_TABLE

logger = logging.getLogger(__name__)

WEIGHT_TABLE = "Material List 1 - By Object Type"

ALL_GROUP = "ALL"  # the group every SAP2000 model has

# A concrete beam has no ratio, only an error message when it fails. A
# failed beam gets this fixed ratio. The same value is the least ratio of a
# steel frame or a concrete column that reports an error message.
#
# NOTE (1.5 on purpose): the directed mutation moves a unit ONE steps stronger
# when 1.0 < r_gov <= 2 (`mutation.weaker_steps`), so an element with a
# design error gets exactly one steps stronger.
# The value is a stress ratio and is divided by the DCR goal before
# r_gov is formed, so usually "one steps" will occure.
ERROR_RATIO = 1.5

_NO_MESSAGE = {"", "no message", "no messages", "none", "n/a", "-"}


def _has_message(text: object) -> bool:
    return str(text if text is not None else "").strip().lower() not in _NO_MESSAGE


def _keep_max(result: dict[str, float], frame: str, ratio: float) -> None:
    if ratio > result.get(frame, float("-inf")):
        result[frame] = ratio


# ---------------------------------------------------------------------
# Weight
# ---------------------------------------------------------------------

MATERIAL_TYPE_STEEL = "steel"
MATERIAL_TYPE_CONCRETE = "concrete"
MATERIAL_TYPE_REBAR = "rebar"
MATERIAL_TYPE_OTHER = "other"  # every other type: weighed, but it has no price

def read_weights_by_material_type(
    client: SapClient,
) -> tuple[dict[str, float], dict[str, tuple[str, float]]]:
    """Weight (kg) of the structure by Material Type, and the unpriced materials.

    Returns ({"steel": .., "concrete": .., "rebar": .., "other": ..},
    {material name: (Material Type, weight)} of the "other" materials).

    The `TotalWeight` column of `Material List 1 - By Object Type` is summed per
    `Material`. That column holds the NAME of the material, so its Material Type
    comes from `Material Properties 01 - General` (the same way as step 5). Frames
    and areas are both counted. A material that is not Steel, Concrete or Rebar
    is counted in "other": it is part of the weight but has no price
    (in the present units of the model: kgf-m-C, so kg; see SapClient.open_model)."""

    rows = client.read_table(WEIGHT_TABLE)

    if not rows:
        raise SapError(f"Table '{WEIGHT_TABLE}' is empty.")

    type_of = {
        pick_field(r, "Material", MATERIAL_TABLE): pick_field(r, "Type", MATERIAL_TABLE)
        for r in client.read_table(MATERIAL_TABLE)
    }
    priced = (MATERIAL_TYPE_STEEL, MATERIAL_TYPE_CONCRETE, MATERIAL_TYPE_REBAR)
    result = dict.fromkeys((*priced, MATERIAL_TYPE_OTHER), 0.0)
    others: dict[str, tuple[str, float]] = {}

    for row in rows:
        text = pick_field(row, "TotalWeight", WEIGHT_TABLE).replace(",", ".")

        try:
            weight = float(text)
        except ValueError:
            raise SapError(
                f"Table '{WEIGHT_TABLE}': '{text}' in field 'TotalWeight' is not a number."
            ) from None

        material = pick_field(row, "Material", WEIGHT_TABLE)
        kind = type_of.get(material, "")

        if kind.lower() in priced:
            result[kind.lower()] += weight
        elif weight != 0.0:
            result[MATERIAL_TYPE_OTHER] += weight
            previous = others.get(material, (kind, 0.0))[1]
            others[material] = (kind or "unknown", previous + weight)

    return result, others


def read_total_weight(client: SapClient) -> float:
    """Sum of the `TotalWeight` column of `Material List 1 - By Object Type`
    (kg in kgf-m-C). See `read_weights_by_material_type`."""

    return sum(read_weights_by_material_type(client)[0].values())

# ---------------------------------------------------------------------
# Stress ratios (element constraint)
# ---------------------------------------------------------------------

def read_steel_ratios(client: SapClient) -> dict[str, float]:
    """Frame -> governing Ratio of the steel frames."""

    rows = client.steel_summary(ALL_GROUP)

    if not rows:
        return {}

    result: dict[str, float] = {}
    worst = (float("-inf"), "", "", "")

    for frame, ratio, ratio_type, _location, combo, error in rows:
        if _has_message(error):
            ratio = max(ratio, ERROR_RATIO)

        _keep_max(result, frame, ratio)

        if ratio > worst[0]:
            worst = (ratio, frame, ratio_type, combo)

    logger.info("Design: steel frames=%d, worst ratio=%.3f (frame=%s, type=%s, combo=%s)", len(result), *worst)

    return result

def read_concrete_column_ratios(client: SapClient) -> dict[str, float]:
    """Frame -> governing PMMRatio of the concrete columns."""

    rows = client.concrete_column_summary(ALL_GROUP)

    if not rows:
        return {}

    result: dict[str, float] = {}

    for frame, ratio, error in rows:
        if _has_message(error):
            ratio = max(ratio, ERROR_RATIO)

        _keep_max(result, frame, ratio)

    logger.info("Design: concrete columns=%d, worst ratio=%.3f", len(result), max(result.values(), default=0.0))

    return result

def read_concrete_beam_ratios(client: SapClient) -> dict[str, float]:
    """Frame -> `ERROR_RATIO` when the concrete beam has an error message,
    else 0 (it passes). SAP2000 gives no real DCR for concrete beams."""

    rows = client.concrete_beam_summary(ALL_GROUP)

    if not rows:
        return {}

    result: dict[str, float] = {}

    for frame, error in rows:
        _keep_max(result, frame, ERROR_RATIO if _has_message(error) else 0.0)

    logger.info(
        "Design: concrete beams=%d, with error message=%d",
        len(result),
        sum(r >= ERROR_RATIO for r in result.values()),
    )

    return result

# ---------------------------------------------------------------------
# Column / beam capacity ratio and joint shear ratio (concrete columns)
# ---------------------------------------------------------------------

# The joint design table of a concrete code ("Concrete Design 3 - Joint Summary Data - ACI 318-19"
# for ACI 318-19). The code name at the end changes with the design code of the model, so the table
# is found by the words below, never by its full name.
JOINT_TABLE_WORDS = ("concrete design", "joint summary data")

# SAP2000 reports the column / beam capacity ratio as SUM(Mc) / SUM(Mb): the column is accepted when it
# is at least this value (6/5, strong column - weak beam). It is turned into a demand / capacity ratio
# (1.0 = the limit) by dividing this value by the reported ratio.
COLUMN_BEAM_REQUIRED = 6.0 / 5.0

_JOINT_WARNED: set[str] = set()


def _number(text: object) -> float | None:
    try:
        value = float(str(text).replace(",", "."))
    except ValueError:
        return None

    return value if math.isfinite(value) else None


def _find_joint_table(client: SapClient) -> str | None:
    """Key of the concrete joint design summary table of the model, None when there is none."""

    keys = [k for k in client.table_keys() if all(w in k.lower() for w in JOINT_TABLE_WORDS)]

    return sorted(keys)[0] if keys else None


def read_column_beam_ratios(
    client: SapClient, columns: frozenset[str] | set[str] | None = None
) -> tuple[dict[str, float], dict[str, float]]:
    """(frame -> column / beam r, frame -> joint shear r) of the concrete columns, both as
    demand / capacity ratios (1.0 = the limit, above 1.0 = the check fails).

    Source: the concrete joint design summary table (one row per column frame):

    * `CBMajRatio`, `CBMinRatio` = column / beam capacity ratio of the two directions. It is a CAPACITY ratio
      (bigger is better, required: at least `COLUMN_BEAM_REQUIRED` = 1.2), so r = 1.2 / smaller of the two.
      A value that is not a positive number (no beam at the joint, empty) counts as not available.
    * `JSMajRatio`, `JSMinRatio` = joint shear ratio (a normal demand / capacity ratio): r = larger of the two.

    A row with an error message and no usable ratio of a kind gets `ERROR_RATIO` for that kind; a frame with
    nothing available is left out. `columns` limits the result to these frames (the concrete frames).

    A model without this table (another design code, or no joint design results), or a table without
    these fields, gives two empty dicts and one warning in the log: the two checks are then not part of
    the governing ratio."""

    try:
        table = _find_joint_table(client)

        if table is None:
            raise SapError("no concrete joint design summary table in the model")

        rows = client.read_table(table)
        parsed = []

        for row in rows:
            frame = pick_field(row, "Frame", table)

            if columns is not None and frame not in columns:
                continue

            parsed.append((
                frame,
                [_number(pick_field(row, f, table)) for f in ("CBMajRatio", "CBMinRatio")],
                [_number(pick_field(row, f, table)) for f in ("JSMajRatio", "JSMinRatio")],
                _has_message(pick_field(row, "ErrMsg", table)),
            ))
    except SapError as exc:
        if str(exc) not in _JOINT_WARNED:
            _JOINT_WARNED.add(str(exc))
            logger.warning("Column / beam and joint shear ratios: not available (%s)", exc)

        return {}, {}

    column_beam: dict[str, float] = {}
    joint_shear: dict[str, float] = {}

    for frame, cb_values, js_values, has_error in parsed:
        capacities = [v for v in cb_values if v is not None and v > 0.0]
        shears = [v for v in js_values if v is not None and v >= 0.0]

        if capacities:
            _keep_max(column_beam, frame, COLUMN_BEAM_REQUIRED / min(capacities))
        elif has_error:
            _keep_max(column_beam, frame, ERROR_RATIO)

        if shears:
            _keep_max(joint_shear, frame, max(shears))
        elif has_error:
            _keep_max(joint_shear, frame, ERROR_RATIO)

    worst_cb = max(column_beam.items(), key=lambda item: item[1], default=("", 0.0))
    worst_js = max(joint_shear.items(), key=lambda item: item[1], default=("", 0.0))

    logger.info(
        "Design: column / beam and joint shear, columns=%d, worst column / beam r=%.3f (frame=%s), "
        "worst joint shear r=%.3f (frame=%s), above 1=%d",
        len(parsed), worst_cb[1], worst_cb[0], worst_js[1], worst_js[0],
        sum(r > 1.0 for r in column_beam.values()) + sum(r > 1.0 for r in joint_shear.values()),
    )

    return column_beam, joint_shear


@dataclass(frozen=True)
class BeamRebarRow:
    """One design station of a concrete beam (areas in m2, per-length areas in m2/m)."""

    location: float  # distance from the I end (m)
    topArea: float
    bottomArea: float
    shearAreaPerLength: float  # Av/s, all legs together
    torsionLongitudinalArea: float  # Al
    torsionAreaPerLength: float  # At/s
    hasError: bool


def read_concrete_beam_rebar(client: SapClient) -> dict[str, list[BeamRebarRow]]:
    """Frame -> design stations (rebar areas) of the concrete beams, for the rebar weight."""

    result: dict[str, list[BeamRebarRow]] = {}

    for frame, location, top, bottom, shear, tl, tt, error in client.concrete_beam_rebar_areas(ALL_GROUP):
        result.setdefault(frame, []).append(
            BeamRebarRow(location, top, bottom, shear, tl, tt, _has_message(error))
        )

    return result

def read_design_ratios(client: SapClient) -> tuple[dict[str, float], frozenset[str]]:
    """(frame -> stress ratio of every designed frame, frames designed as concrete).

    A frame is in only one of the three readers; if it is in more than one the
    largest ratio is kept. The concrete frames are returned because SAP2000 gives
    no detail design results for them (no major / minor / axial ratios), which the
    directed mutation needs to know (`mutation.stress_order_kind`)."""

    steel = read_steel_ratios(client)
    columns = read_concrete_column_ratios(client)
    beams = read_concrete_beam_ratios(client)

    result: dict[str, float] = {}

    for part in (steel, columns, beams):
        for frame, ratio in part.items():
            _keep_max(result, frame, ratio)

    if not result:
        raise SapError(
            "No design results were found (no steel or concrete frame was designed). "
            "Check the design code and the design settings of the reference model."
        )

    concrete = (set(columns) | set(beams)) - set(steel)

    return result, frozenset(concrete)


def read_stress_ratios(client: SapClient) -> dict[str, float]:
    """Frame -> stress ratio of every designed frame (see `read_design_ratios`)."""

    return read_design_ratios(client)[0]

# ---------------------------------------------------------------------
# Major flexure / minor flexure / axial ratios at the governing point (directed mutation)
# ---------------------------------------------------------------------

# Table number of the PMM details in DesignSteel.GetDetailResultsValue
# (found by test on 2026-11-23 with the user's model; check it with another design code).
PMM_DETAIL_TABLE = 2

_FLEXURE_WARNED: set[str] = set()

def _read_steel_governing_points(client: SapClient) -> dict[str, tuple[str, float]]:
    """Frame -> (load combination, location) of the row with the governing
    (largest) ratio, from the same summary call that gives the DCR."""

    best: dict[str, float] = {}
    result: dict[str, tuple[str, float]] = {}

    for frame, ratio, _type, location, combo, _error in client.steel_summary(ALL_GROUP):
        if ratio > best.get(frame, float("-inf")):
            best[frame] = ratio
            result[frame] = (combo.strip(), location)

    return result

def read_steel_flexure_ratios(
    client: SapClient,
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """(frame -> MMajRatio, frame -> MMinRatio, frame -> PRatio) of the steel
    frames, read with DesignSteel.GetDetailResultsValue (no database table, so
    the name of the design code does not matter).

    A frame may have several rows. The row taken is the one of the governing
    load combination (the one that gives the DCR) whose location is closest to
    the governing location; the three ratios always come from ONE row. When
    the combination texts are not available, only the location decides.

    Any problem (a failed call, rows of different lengths) gives three empty
    dicts and one warning in the log: the directed mutation then uses Z33."""

    try:
        governing = _read_steel_governing_points(client)

        major = client.design_steel_detail_values(ALL_GROUP, PMM_DETAIL_TABLE, "MMajRatio")
        minor = client.design_steel_detail_values(ALL_GROUP, PMM_DETAIL_TABLE, "MMinRatio")
        axial = client.design_steel_detail_values(ALL_GROUP, PMM_DETAIL_TABLE, "PRatio")
        location = client.design_steel_detail_values(ALL_GROUP, PMM_DETAIL_TABLE, "Location")

        try:
            combos: list[tuple[str, str]] | None = client.design_steel_detail_texts(
                ALL_GROUP, PMM_DETAIL_TABLE, "Combo"
            )
        except SapError:
            combos = None

        rows = len(major)
        sizes = {len(minor), len(axial), len(location)}

        if sizes != {rows} or (combos is not None and len(combos) != rows):
            raise SapError("The detail result fields have different numbers of rows.")

        # frame -> (tier, distance, -largest ratio, major, minor, axial)
        # tier 0: row of the governing combination (closest location wins),
        # tier 1: no row has that combination, the row with the largest ratio is used.
        chosen: dict[str, tuple[int, float, float, float, float, float]] = {}
        same_combo_frames: set[str] = set()

        for index in range(rows):
            frame = major[index][0]
            values = (major[index][1], minor[index][1], axial[index][1])
            point = governing.get(frame)

            same_combo = (
                point is not None
                and (combos is None or combos[index][1].strip().lower() == point[0].lower())
            )

            if same_combo:
                same_combo_frames.add(frame)
                key = (0, abs(location[index][1] - point[1]), -max(values), *values)
            else:
                key = (1, 0.0, -max(values), *values)

            if frame not in chosen or key[:3] < chosen[frame][:3]:
                chosen[frame] = key
    except SapError as exc:
        if str(exc) not in _FLEXURE_WARNED:
            _FLEXURE_WARNED.add(str(exc))
            logger.warning("Flexure ratios: not available, Z33 is used (%s)", exc)

        return {}, {}, {}

    logger.info(
        "Flexure ratios: rows=%d, frames in the detail table=%d, frames of the steel summary=%d, with the governing combination=%d",
        rows, len(chosen), len(governing), len(same_combo_frames),
    )

    return (
        {frame: values[3] for frame, values in chosen.items()},
        {frame: values[4] for frame, values in chosen.items()},
        {frame: values[5] for frame, values in chosen.items()},
    )


