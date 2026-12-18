"""Auto Design - step 8.0: check that all section data of the run can be read (no Qt).

A value that cannot be read would later count as 0 (weakest section, no weight,
no cost) and silently bias the ranking. So every section a member of the run can
get (reference sections + allowed sections of every unit, frozen frames
included) is checked before any member is built. All problems are collected and
raised together in one ValueError.

What is required of a section depends on what the run will use it for:

* every section               : Area
* steel, directed mutation    : Z33, Z22, I33, material unit weight
* concrete                    : column or beam rebar data, t3 / t2
* concrete column             : bars, bar size, tie size, tie spacing, rebar set to Check
* concrete beam, directed     : Z33
* beams with deflection on    : I33, E1 of the material
* column width / height rule  : t3 / t2 of column and beam sections

The pure part is `section_problems`; `check_section_data` reads SAP2000.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence

from src.core.sap_client import SapClient
from src.plugins.auto_design.services.column_width_rule import read_section_dimensions
from src.plugins.auto_design.services.population import BEAM, CANTILEVER, COLUMN
from src.plugins.auto_design.services.sap_tables import pick_field
from src.plugins.auto_design.services.section_materials import SECTION_TABLE

logger = logging.getLogger(__name__)

MECHANICAL_TABLE = "Material Properties 02 - Basic Mechanical Properties"

_BEAM_ROLES = (BEAM, CANTILEVER)


def _positive(row: dict[str, str], name: str) -> bool:
    """True when the field exists in the row and holds a number above 0."""

    for key, text in row.items():
        if key.lower() == name.lower():
            try:
                return float(str(text).replace(",", ".")) > 0.0
            except ValueError:
                return False

    return False


def section_roles(
    frameSections: dict[str, str],
    units: Sequence[tuple[str, ...]],
    choices: Sequence[Sequence[str]],
    frameRoles: dict[str, str],
) -> dict[str, set[str]]:
    """Section -> roles of the frames that have it or can get it."""

    result: dict[str, set[str]] = {}

    for frame, section in frameSections.items():
        result.setdefault(section, set()).add(frameRoles[frame])

    for unit, allowed in zip(units, choices):
        roles = {frameRoles[frame] for frame in unit}

        for section in allowed:
            result.setdefault(section, set()).update(roles)

    return result


def _concrete_problems(client: SapClient, section: str, has_dims: bool, bars: dict) -> tuple[str, list[str]]:
    """(kind of the section: "column", "beam" or "", problems of its rebar data)."""

    def bar_ok(size: str) -> bool:
        if size not in bars:
            props = client.rebar_bar_props(size) if size else None
            bars[size] = props is not None and props[0] > 0.0 and props[1] > 0.0

        return bars[size]

    problems: list[str] = [] if has_dims else ["dimensions t3 / t2"]
    column = client.column_rebar(section)

    if column is not None:
        if column.toBeDesigned:
            problems.append("rebar is set to Design (set it to Check)")
        if column.bars <= 0:
            problems.append("number of longitudinal bars")
        if not bar_ok(column.barSize):
            problems.append(f"longitudinal bar size '{column.barSize}'")
        if not bar_ok(column.tieSize):
            problems.append(f"tie bar size '{column.tieSize}'")
        if column.tieSpacing <= 0.0:
            problems.append("tie spacing")

        return "column", problems

    if client.beam_rebar(section) is not None:
        return "beam", problems

    problems.append("column / beam rebar data (for example a Section Designer section)")

    return "", problems


def check_section_data(
    client: SapClient,
    frameSections: dict[str, str],
    units: Sequence[tuple[str, ...]],
    choices: Sequence[Sequence[str]],
    frameRoles: dict[str, str],
    materialTypes: dict[str, str],
    directed: bool,
    deflection: bool,
    columnRule: bool,
) -> None:
    """Raise ValueError listing every section whose needed data cannot be read.
    The reference model must be open."""

    rows = {
        pick_field(row, "SectionName", SECTION_TABLE): row
        for row in client.read_table(SECTION_TABLE)
    }
    mechanical = {
        pick_field(row, "Material", MECHANICAL_TABLE): row
        for row in client.read_table(MECHANICAL_TABLE)
    }
    dims = read_section_dimensions(client)
    bars: dict[str, bool] = {}
    found: dict[str, list[str]] = {}
    used = section_roles(frameSections, units, choices, frameRoles)

    for section, roles in sorted(used.items()):
        row = rows.get(section)

        if row is None:
            found[section] = ["not in the section properties table"]
            continue

        material_type = materialTypes.get(section, "").lower()
        problems: list[str] = []
        needed = {"Area"}
        beam_like = bool(roles.intersection(_BEAM_ROLES))
        kind = ""

        if material_type == "concrete":
            kind, problems = _concrete_problems(client, section, section in dims, bars)

            if directed and kind == "beam":
                needed.add("Z33")
        elif material_type == "steel" and directed:
            needed.update(("Z33", "Z22", "I33"))

        if deflection and beam_like:
            needed.add("I33")

        problems += [name for name in sorted(needed) if not _positive(row, name)]

        if (
            columnRule
            and section not in dims
            and (COLUMN in roles or beam_like)
            and "dimensions t3 / t2" not in problems
        ):
            problems.append("dimensions t3 / t2")

        material_needed = []

        if directed and material_type in ("steel", "concrete"):
            material_needed.append("UnitWeight")
        if deflection and beam_like:
            material_needed.append("E1")

        if material_needed:
            material = pick_field(row, "Material", SECTION_TABLE)

            for name in material_needed:
                if not _positive(mechanical.get(material, {}), name):
                    problems.append(f"{name} of material '{material}'")

        if problems:
            found[section] = problems

    if found:
        lines = [f"{section}: {', '.join(problems)}" for section, problems in found.items()]

        for line in lines:
            logger.error("Step 8.0 - Section data: %s", line)

        raise ValueError(
            f"{len(found)} section(s) have data that cannot be used. Correct them in SAP2000 "
            "or remove them from the allowed sections:\n" + "\n".join(lines)
        )

    logger.info("Step 8.0 - Section data: sections checked=%d, problems=0", len(used))
