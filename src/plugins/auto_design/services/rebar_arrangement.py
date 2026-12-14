"""Auto Design - rebar arrangement criterion of concrete beams, "fcc" (no Qt, no SAP); used by the fitness.

WHAT IT MEASURES
A concrete beam can pass the code checks and still be impossible to build: the
longitudinal bars required by the design may simply not fit in the width of the
beam. `fcc` (f_compaction_criteria) measures how full the width of the beam is
when the required bars are placed with the minimum clear spacing:

    fcc = occupied width of the widest layer / available width

    fcc <= 1   the bars fit
    fcc  > 1   the beam is not constructible (even if the code checks pass)

fcc is NOT a stress ratio. It is never divided by the DCR goal. It enters the
governing ratio of a concrete beam (CV and the directed mutation) as it is.

THE ARRANGEMENT (one face of the beam, top or bottom)
* The bars of one face have ONE diameter, in at most two layers.
* n = bars of the first layer, m = bars of the second layer:
  n >= MIN_BARS_FIRST_LAYER, n >= m, m >= 0. The most balanced split is used
  (half and half; an odd extra bar goes to the first layer).
* Occupied width   W   = n * db + (n - 1) * s       (s = MIN_BAR_SPACING_MM)
* Available width  B_e = B - 2 * c + db             (c = cover to the CENTRE of
  the longitudinal bar, db = diameter of the longitudinal bar). The distance from
  the face of the beam to the edge of the outer bar is c - db / 2, so the stirrup
  diameter is not needed: the cover of SAP2000 already contains it.
* The vertical distance between the two layers is ignored.
* Every diameter allowed for the width of the beam (BAR_DIAMETERS_BY_WIDTH_MM) is tried
  and the arrangement with the smallest fcc is taken (ties: the smaller provided area).
  Because the number of bars of every diameter never decreases when the required 
  area grows, the   result never decreases when the required area grows
  (it is a step function). `MAX_EXCESS_RATIO` can limit how much more area than 
  required may be provided.

REQUIRED AREA OF A FACE
For every design station SAP2000 gives the required top and bottom area and the
required longitudinal area of torsion (TLArea, the total for the whole section).
The torsion area is spread equally along the perimeter of the centre line of the
longitudinal bars, so the top and the bottom face each get the share
`b' / P` (b' = B - 2 * side cover, P = 2 * (b' + h'), h' = H - top cover - bottom
cover). The share is added to the flexural area of the face at the SAME station,
then the maximum over all stations of the beam is taken for each face (the
section is constant along the beam). fcc of the beam = the larger of the two faces.

ASSUMPTIONS
* The side cover is not available in the API: the larger of the top and the bottom
  cover is used.
* SAP2000 always reports at least the minimum reinforcement of the code, so
  fcc has a floor and says nothing about a beam that is bigger than needed.
* A beam with a design error message (or without design rows) gets no fcc: it
  already has the fixed `ERROR_RATIO` as its stress ratio.

Units: the model is in kgf-m-C (areas m2, lengths m). The constants below are in
mm for readability and are converted inside the functions.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from src.plugins.auto_design.services.rebar_weight import BeamGeometry, RebarModel

logger = logging.getLogger(__name__)

_MM = 0.001  # metres per millimetre

# Longitudinal bar diameters (mm) that may be used, by the width of the beam.
# Every row is (largest width in m of the row, diameters). A beam belongs to the
# first row whose limit is not smaller than its width, so
# B <= 30 cm: 12, 16, 20;
# 30 < B <= 40: up to 25;
# 40 < B <= 50: up to 28;
# 50 < B <= 70: up to 32;
# B > 70: up to 36.
BAR_DIAMETERS_BY_WIDTH_MM = (
    (0.30, (12, 16, 20)),
    (0.40, (12, 16, 20, 25)),
    (0.50, (12, 16, 20, 25, 28)),
    (0.70, (12, 16, 20, 25, 28, 32)),
    (math.inf, (12, 16, 20, 25, 28, 32, 36)),
)

# Tolerance of the width comparison (a width of 0.3000000001 m is 30 cm).
_WIDTH_TOLERANCE = 1e-6


def bar_diameters_for_width(width: float) -> tuple[int, ...]:
    """Diameters (mm) allowed for a beam of this width (m)."""

    for limit, diameters in BAR_DIAMETERS_BY_WIDTH_MM:
        if width <= limit + _WIDTH_TOLERANCE:
            return diameters

    return BAR_DIAMETERS_BY_WIDTH_MM[-1][1]

# Minimum CLEAR spacing between bars of a layer (mm). A constant of the project.
MIN_BAR_SPACING_MM = 70.0

# Least number of bars in the first layer of a face.
MIN_BARS_FIRST_LAYER = 2

# Limit of the extra area, as a fraction of the required area, that an arrangement
# may provide (for example 0.25 = at most 25 % more than required). None = no limit.
# The arrangement with the smallest excess is always allowed, so there is always a
# candidate (two bars of the smallest diameter can exceed any limit).
MAX_EXCESS_RATIO: float | None = 0.25

# fcc of a face whose width cannot take any bar (B_e <= 0 for every diameter).
INVALID_FCC = 10.0

# Tolerance of the bar count (a ratio of 3.0000000001 bars must stay 3 bars).
_COUNT_TOLERANCE = 1e-9


@dataclass(frozen=True)
class RebarArrangement:
    """Best arrangement of the bars of one face (lengths in m, area in m2)."""

    diameter: float
    firstLayer: int  # n
    secondLayer: int  # m
    providedArea: float
    occupiedWidth: float  # W
    availableWidth: float  # B_e
    fcc: float


def f_compaction_criteria(required_area: float, width: float, cover: float) -> RebarArrangement:
    """Best arrangement (smallest fcc) of the required area on ONE face of a beam.

    required_area : required longitudinal area of the face (m2); zero or negative
                    means only the minimum number of bars
    width         : width B of the beam (m)
    cover         : cover to the centre of the longitudinal bar (m), measured from
                    the side face of the beam
    """

    spacing = MIN_BAR_SPACING_MM * _MM
    required = max(required_area, 0.0)
    candidates: list[RebarArrangement] = []

    for diameter_mm in bar_diameters_for_width(width):
        diameter = diameter_mm * _MM
        bar_area = math.pi * diameter**2 / 4.0

        # Available width: edge of the outer bar to edge of the outer bar.
        available = width - 2.0 * cover + diameter

        if available <= 0.0:
            continue

        total = max(MIN_BARS_FIRST_LAYER, math.ceil(required / bar_area - _COUNT_TOLERANCE))
        first = max(MIN_BARS_FIRST_LAYER, math.ceil(total / 2))
        second = total - first  # never larger than `first`
        occupied = first * diameter + (first - 1) * spacing

        candidates.append(
            RebarArrangement(
                diameter=diameter,
                firstLayer=first,
                secondLayer=second,
                providedArea=total * bar_area,
                occupiedWidth=occupied,
                availableWidth=available,
                fcc=occupied / available,
            )
        )

    if not candidates:
        return RebarArrangement(0.0, 0, 0, 0.0, 0.0, 0.0, INVALID_FCC)

    if MAX_EXCESS_RATIO is not None:
        smallest_excess = min(c.providedArea - required for c in candidates)
        allowed_excess = max(smallest_excess, MAX_EXCESS_RATIO * required)
        candidates = [c for c in candidates if c.providedArea - required <= allowed_excess]

    return min(candidates, key=lambda c: (c.fcc, c.providedArea))


def face_areas(rows: list, geometry: BeamGeometry) -> tuple[float, float]:
    """(top, bottom) required longitudinal area of a beam (m2): flexural area plus
    the share of the torsion longitudinal area, maximum over the design stations.

    `rows` are the `design_results.BeamRebarRow` of the beam."""

    side_cover = max(geometry.coverTop, geometry.coverBottom)
    inner_width = max(0.0, geometry.width - 2.0 * side_cover)
    inner_depth = max(0.0, geometry.depth - geometry.coverTop - geometry.coverBottom)
    perimeter = 2.0 * (inner_width + inner_depth)

    # The torsion bars are spread equally along the perimeter: the top face (and,
    # in the same way, the bottom face) gets the part of the perimeter it covers.
    face_share = inner_width / perimeter if perimeter > 0.0 else 0.0

    top = 0.0
    bottom = 0.0

    for row in rows:
        torsion = row.torsionLongitudinalArea * face_share
        top = max(top, row.topArea + torsion)
        bottom = max(bottom, row.bottomArea + torsion)

    return top, bottom


def arrangement_ratios_by_frame(
    model: RebarModel,
    genes: dict[str, str],
    beam_rows: dict[str, list],
    label: str = "",
) -> dict[str, float]:
    """Frame -> fcc for the concrete beams of the analyzed model.

    `genes` = frame -> section of the member, `beam_rows` = frame -> design
    stations. A beam with a design error (or no row) is left out (it keeps the
    fixed stress ratio); a beam whose section has no geometry in `model` is left
    out with one warning."""

    result: dict[str, float] = {}
    without_data: list[str] = []
    worst_frame = ""
    worst: RebarArrangement | None = None

    for frame, rows in beam_rows.items():
        geometry = model.geometry.get(genes.get(frame, ""))

        if geometry is None:
            without_data.append(frame)
            continue

        if not rows or any(row.hasError for row in rows):
            continue

        side_cover = max(geometry.coverTop, geometry.coverBottom)
        top, bottom = face_areas(rows, geometry)
        faces = [f_compaction_criteria(area, geometry.width, side_cover) for area in (top, bottom)]
        arrangement = max(faces, key=lambda a: a.fcc)

        result[frame] = arrangement.fcc

        if worst is None or arrangement.fcc > worst.fcc:
            worst, worst_frame = arrangement, frame

    if without_data:
        shown = ", ".join(without_data[:5]) + (" ..." if len(without_data) > 5 else "")
        logger.warning(
            "Rebar arrangement: member=%s, concrete beams without section data (no fcc)=%d (%s)",
            label or "-", len(without_data), shown,
        )

    if worst is not None:
        logger.info(
            "Rebar arrangement: member=%s, beams=%d, max fcc=%.3f (frame=%s, db=%.0f mm, bars=%d+%d), above 1=%d",
            label or "-", len(result), worst.fcc, worst_frame, worst.diameter / _MM,
            worst.firstLayer, worst.secondLayer, sum(v > 1.0 for v in result.values()),
        )

    return result