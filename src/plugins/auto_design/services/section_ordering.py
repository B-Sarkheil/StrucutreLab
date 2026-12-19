"""Auto Design - step 9.1.5 (directed mutation): sections ordered from strong to weak (no Qt).

The order depends on the kind of the governing ratio of a unit:

* MAJOR       (major axis flexure, MMajRatio)  -> plastic modulus about axis 3-3, field `Z33`,
* MINOR       (minor axis flexure, MMinRatio)  -> plastic modulus about axis 2-2, field `Z22`,
* AXIAL       (axial force, PRatio)            -> cross-section area, field `Area`,
* DEFLECTION  (beam drift)                     -> moment of inertia about axis 3-3, field `I33`.

MAJOR is also the kind of a concrete beam with a design error and the fallback
of a steel frame without detail results. A concrete column (CONCRETE_COLUMN) and a
concrete beam with a rebar arrangement problem (ARRANGEMENT) are moved along the
AXIAL (Area) list, see `order_list_kind`. So are the two column checks of a concrete column,
COLUMN_BEAM (column / beam capacity) and JOINT_SHEAR (joint shear).

A bigger value is a stronger section. All values are read from the SAP2000
table `Frame Section Properties 01 - General` (model open, kgf-m-C units).
A section whose value is missing or not a number counts as 0 (the weakest).

TIE-BREAK (concrete columns): two sections with the same value (for example two
column sections with the same Z33) are ordered by the area of their
longitudinal rebar As: the larger As is the stronger one. This is not always
right (many bars can make up for a smaller depth) but it is usually right. The
tie-break is part of the order, which is built ONCE in step 8.0 and used to the
end of the run. A section without rebar data (steel, concrete beam) has As = 0,
so the tie-break changes nothing for it; equal values are then ordered by name.

The orders are always built from the sections allowed for a unit (allowed for
the type of its frames and of the same Material Type), see
`gene_groups.unit_options`, so a step never leaves the allowed sections.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable

from src.core.sap_client import SapClient
from src.plugins.auto_design.services.sap_tables import pick_field
from src.plugins.auto_design.services.section_materials import SECTION_TABLE

logger = logging.getLogger(__name__)

MAJOR = "major bending"
MINOR = "minor bending"
AXIAL = "axial"
DEFLECTION = "deflection"
NOT_FOUND = "not found"
# Names of kinds that have no order list of their own: they are only log names and
# use the list of another kind (see `order_list_kind`), so `KINDS` and `ORDER_FIELD`
# do not change.
#
# ARRANGEMENT     : a concrete beam whose rebar does not fit in its width (fcc, see
#                   rebar_arrangement.py). Moved along the Area order (B and H count equally).
# CONCRETE_COLUMN : a concrete column (one PMM ratio, no detail results). Moved along the Area
#                   order; sections with the same Area are ordered by the rebar area As.
# COLUMN_BEAM     : the column / beam capacity ratio of a concrete column (strong column - weak beam) governs.
# JOINT_SHEAR     : the joint shear ratio of a concrete column governs. Both move along the Area order,
#                   like CONCRETE_COLUMN (a bigger column is the way to pass both checks).
ARRANGEMENT = "rebar arrangement"
CONCRETE_COLUMN = "concrete column"
COLUMN_BEAM = "column/beam capacity"
JOINT_SHEAR = "joint shear"

_ORDER_LIST_OF = {ARRANGEMENT: AXIAL, CONCRETE_COLUMN: AXIAL, COLUMN_BEAM: AXIAL, JOINT_SHEAR: AXIAL}


def order_list_kind(kind: str) -> str:
    """Kind of the strong -> weak list used to move a unit whose governing ratio is of `kind`."""

    return _ORDER_LIST_OF.get(kind, kind)

KINDS = (MAJOR, MINOR, AXIAL, DEFLECTION, NOT_FOUND)

# kind -> field of the section table used to sort
ORDER_FIELD = {
    MAJOR: "Z33",
    MINOR: "Z22",
    AXIAL: "Area",
    DEFLECTION: "I33",
    NOT_FOUND: "Z33",
}

# Key of the rebar area in the dict of a section (NOT a kind: it has no order
# of its own, it only breaks ties).
REBAR = "rebar area"


def read_column_rebar(
    client: SapClient, sections: Iterable[str]
) -> tuple[dict[str, float], list[str]]:
    """(section -> As, sections whose rebar is set to Design) for concrete column sections.

    `sections` are concrete sections that can be given to a column. As is the
    number of longitudinal bars times the area of one bar (m^2 in kgf-m-C).
    A section that is not a column section (no column rebar data) is skipped.
    A section with the rebar set to Design has no defined As: it is only
    reported (the PMM ratio of such a column is meaningless, step 8.0 stops)."""

    areas: dict[str, float] = {}
    design: list[str] = []
    bar_areas: dict[str, float | None] = {}

    for name in dict.fromkeys(sections):
        rebar = client.column_rebar(name)

        if rebar is None:
            continue

        if rebar.toBeDesigned:
            design.append(name)
            continue

        if rebar.barSize not in bar_areas:
            bar_areas[rebar.barSize] = client.rebar_bar_area(rebar.barSize)

        bar = bar_areas[rebar.barSize]

        if bar is None:
            logger.warning(
                "Mutation orders: section='%s', area of rebar size '%s' not available (As counts as 0)",
                name, rebar.barSize,
            )
            areas[name] = 0.0
        else:
            areas[name] = rebar.bars * bar

    return areas, design


def read_section_properties(
    client: SapClient, rebar_areas: dict[str, float] | None = None
) -> dict[str, dict[str, float]]:
    """Section name -> {kind: value of its order field} for every kind in KINDS,
    plus REBAR (As of a concrete column section, 0 when unknown)."""

    result: dict[str, dict[str, float]] = {}
    rebar_areas = rebar_areas or {}

    for row in client.read_table(SECTION_TABLE):
        name = pick_field(row, "SectionName", SECTION_TABLE)
        values: dict[str, float] = {}

        for kind, field_name in ORDER_FIELD.items():
            text = pick_field(row, field_name, SECTION_TABLE).replace(",", ".")

            try:
                values[kind] = float(text)
            except ValueError:
                values[kind] = 0.0
                logger.warning(
                    "Mutation orders: section='%s', %s='%s' is not a number (counts as 0)", name, field_name, text
                )

        values[REBAR] = rebar_areas.get(name, 0.0)
        result[name] = values

    return result


def sort_strong_to_weak(
    sections: Iterable[str], properties: dict[str, dict[str, float]], kind: str
) -> list[str]:
    """The sections (without repeats) from the strongest to the weakest by
    `kind` (MAJOR: Z33, MINOR: Z22, AXIAL: Area, DEFLECTION: I33). Equal
    values: the larger rebar area As is stronger (concrete columns), then by name."""

    if kind not in ORDER_FIELD:
        raise ValueError(f"Unknown order kind '{kind}'.")

    def value(section: str) -> float:
        return properties.get(section, {}).get(kind, 0.0)

    def rebar(section: str) -> float:
        return properties.get(section, {}).get(REBAR, 0.0)

    return sorted(dict.fromkeys(sections), key=lambda s: (-value(s), -rebar(s), s))


def step_section(ordered: list[str], current: str, weaker_steps: int) -> str | None:
    """The section `weaker_steps` places weaker than `current` in `ordered`
    (strong -> weak). Negative = stronger. Stops at the ends of the list.
    None when `current` is not in the list."""

    if current not in ordered:
        return None

    position = ordered.index(current) + weaker_steps

    return ordered[max(0, min(len(ordered) - 1, position))]