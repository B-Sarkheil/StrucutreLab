"""Auto Design - weight of the reinforcing steel of concrete members (no Qt); used by the fitness.

Net weight only: splices, hooks, bends and development lengths are NOT
included. Density of the steel: `REBAR_DENSITY`.

The kind of a concrete section is decided by its definition in SAP2000
(column rebar data or beam rebar data), never by the role of the frame.

* Column section: longitudinal bars (As) + ties / spiral, all from the section
  definition. Steel volume per metre of column is a constant of the section.
* Beam section: SAP2000 divides a beam into design stations (normally three:
  end I, middle, end J); every station counts for L / n of the length.
  Area of the station = Top + Bottom + torsion longitudinal (simple sum).
  Stirrups: Av/s x leg length (shear, all legs together) plus
  At/s x loop length (torsion, one leg of a closed stirrup).
  A beam with a design error message gets 0.

Units: the model is in kgf-m-C (areas m2, lengths m, weights kg).
"""
from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

from src.core.sap_client import BeamRebar, ColumnRebar, SapClient

logger = logging.getLogger(__name__)

REBAR_DENSITY = 7850.0  # kg/m3

_STATIONS_WARNED: set[int] = set()


def rebar_note() -> str:
    """Text of the "i" next to a weight that includes rebar."""

    return (
        f"The weight includes the reinforcing steel (density {REBAR_DENSITY:.0f} kg/m³). "
        "Splices, hooks, bends and development lengths are not included."
    )


TYPIFY_NOTE = (
    "The weight increase is computed from the section areas only. The rebar weight is not "
    "included and changes with the new sections: analyze and design the model again to see it."
)


@dataclass(frozen=True)
class BeamStirrup:
    legLength: float  # m, one vertical leg of a stirrup
    loopLength: float  # m, closed stirrup (centre line)


@dataclass(frozen=True)
class RebarModel:
    """Everything the rebar weight needs that does not change during the run."""

    columns: dict[str, float] = field(default_factory=dict)  # column section -> steel volume per metre (m2)
    beams: dict[str, BeamStirrup] = field(default_factory=dict)  # beam section -> stirrup geometry
    lengths: dict[str, float] = field(default_factory=dict)  # frame -> length (m)


def frame_lengths(
    frameConnectivity: dict[str, tuple[str, str]],
    jointCoordinates: dict[str, tuple[float, float, float]],
) -> dict[str, float]:
    """Frame -> length (m); frames with a joint without coordinates are left out."""

    result: dict[str, float] = {}

    for frame, (joint_i, joint_j) in frameConnectivity.items():
        if joint_i in jointCoordinates and joint_j in jointCoordinates:
            result[frame] = math.dist(jointCoordinates[joint_i], jointCoordinates[joint_j])

    return result


# ---------------------------------------------------------------------
# Pure formulas
# ---------------------------------------------------------------------

def column_steel_per_length(
    rebar: ColumnRebar,
    bar_area: float,
    tie_area: float,
    tie_diameter: float,
    depth: float,
    width: float,
) -> float:
    """Steel volume per metre of a column (m2): longitudinal bars + ties.

    `depth` = t3, `width` = t2 (a circular section: the diameter in both).
    `rebar.cover` is the clear cover of the ties, so the centre line of a tie
    is `2 * cover + tie_diameter` smaller than the section. Rectangular: the
    outer tie plus the middle legs (`n - 2` for each direction, counting the
    two outer legs in n). Circular: a hoop, or one turn of the helix for a spiral."""

    longitudinal = rebar.bars * bar_area

    if rebar.tieSpacing <= 0.0 or tie_area <= 0.0:
        return longitudinal

    offset = 2.0 * rebar.cover + tie_diameter
    w = max(0.0, depth - offset)  # centre line, direction of axis 3
    b = max(0.0, width - offset)  # centre line, direction of axis 2

    if rebar.pattern == 2:
        ring = math.pi * w
        length = math.hypot(ring, rebar.tieSpacing) if rebar.confineType == 2 else ring
    else:
        length = 2.0 * (w + b) + max(0, rebar.ties3 - 2) * w + max(0, rebar.ties2 - 2) * b

    return longitudinal + tie_area * length / rebar.tieSpacing


def beam_stirrup(rebar: BeamRebar, depth: float, width: float) -> BeamStirrup:
    """Stirrup geometry from the covers (distance to the centre of the longitudinal
    bars). The side cover is not in the API: it is taken equal to the top / bottom cover."""

    covers = rebar.coverTop + rebar.coverBottom
    h = max(0.0, depth - covers)
    b = max(0.0, width - covers)

    return BeamStirrup(legLength=h, loopLength=2.0 * (h + b))


# ---------------------------------------------------------------------
# Reading the sections (step 8.0, reference model open)
# ---------------------------------------------------------------------

def read_rebar_model(
    client: SapClient,
    sections: Iterable[str],
    dimensions: dict[str, tuple[float, float]],
    lengths: dict[str, float],
) -> RebarModel:
    """RebarModel of the given concrete sections. `dimensions` = section -> (t3, t2).

    A column section whose rebar is set to Design stops the run (ValueError)."""

    columns: dict[str, float] = {}
    beams: dict[str, BeamStirrup] = {}
    design: list[str] = []
    unknown: list[str] = []
    no_dims: list[str] = []
    bar_cache: dict[str, tuple[float, float] | None] = {}

    def bar(size: str) -> tuple[float, float]:
        if size not in bar_cache:
            bar_cache[size] = client.rebar_bar_props(size) if size else None

        props = bar_cache[size]

        if props is None:
            logger.warning("Rebar weight: rebar size='%s' not available (counts as 0)", size)
            return 0.0, 0.0

        return props

    for name in dict.fromkeys(sections):
        dims = dimensions.get(name)
        column = client.column_rebar(name)

        if column is not None:
            if column.toBeDesigned:
                design.append(name)
                continue

            bar_area, _ = bar(column.barSize)
            tie_area, tie_diameter = bar(column.tieSize)

            if dims is None:
                no_dims.append(name)
                depth = width = 0.0
            else:
                depth, width = dims

            columns[name] = column_steel_per_length(
                column, bar_area, tie_area, tie_diameter, depth, width
            )
            continue

        beam = client.beam_rebar(name)

        if beam is not None:
            if dims is None:
                no_dims.append(name)
                beams[name] = BeamStirrup(0.0, 0.0)
            else:
                beams[name] = beam_stirrup(beam, dims[0], dims[1])
            continue

        unknown.append(name)

    if design:
        shown = ", ".join(design[:10]) + (" ..." if len(design) > 10 else "")
        raise ValueError(
            f"{len(design)} concrete column section(s) have the longitudinal rebar set to Design: "
            f"{shown}. Set them to Check (reinforcement to be checked) in SAP2000 and start again."
        )

    if unknown:
        logger.warning("Rebar weight: concrete sections without column or beam rebar data (weight 0): %s", unknown)

    if no_dims:
        logger.warning("Rebar weight: sections without dimensions (ties / stirrups not counted): %s", no_dims)

    return RebarModel(columns=columns, beams=beams, lengths=dict(lengths))


# ---------------------------------------------------------------------
# Weight of a member
# ---------------------------------------------------------------------

def rebar_weights_by_frame(
    model: RebarModel,
    genes: dict[str, str],
    beam_rows: dict[str, list],
) -> dict[str, float]:
    """Frame -> weight of its rebar (kg) for the frames with a concrete section.

    `genes` = frame -> section of the member. `beam_rows` = frame -> design rows
    (`design_results.BeamRebarRow`) of the beams of the analyzed model."""

    result: dict[str, float] = {}

    for frame, section in genes.items():
        per_length = model.columns.get(section)

        if per_length is not None:
            result[frame] = per_length * model.lengths[frame] * REBAR_DENSITY
            continue

        stirrup = model.beams.get(section)

        if stirrup is None:
            continue

        rows = beam_rows.get(frame)

        if not rows or any(row.hasError for row in rows):
            result[frame] = 0.0
            continue

        if len(rows) != 3 and len(rows) not in _STATIONS_WARNED:
            _STATIONS_WARNED.add(len(rows))
            logger.warning(
                "Rebar weight: a beam has %d design stations instead of 3 "
                "(each station counts for 1/%d of the length)", len(rows), len(rows),
            )

        share = model.lengths[frame] / len(rows)
        volume = sum(
            (
                row.topArea + row.bottomArea + row.torsionLongitudinalArea
                + row.shearAreaPerLength * stirrup.legLength
                + row.torsionAreaPerLength * stirrup.loopLength
            ) * share
            for row in rows
        )
        result[frame] = volume * REBAR_DENSITY

    return result