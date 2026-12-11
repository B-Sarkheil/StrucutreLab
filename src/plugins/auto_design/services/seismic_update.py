"""Auto Design - update of the seismic loads of one member (no Qt).

Called by `ga_run._evaluate` right before the analysis of a member when
"Update Seismic Loads for Each Offspring" is on (step 4.2).

1. The member file `Gen-i-j.sdb` is saved as `Gen-i-j-T.sdb` (same folder).
2. In the T file: the chosen mass source gets the load pattern with factor 1
   (and becomes the default mass source, the one the modal case uses), all
   modifiers of the concrete sections and of the concrete frames are set to 1,
   the stiffness reduction of the AISC 360-16 design preference is set to No
   modification (skipped for another design code), the file is saved,
   only the modal case is analyzed and Tx, Ty are read. With the AISC 360-16 
   preference applied, the factors left in the T file are cleared by one modal 
   analysis and one steel design with a single design combination (_clear_stiffness_reduction). 
3. Cx, Kx, Cy, Ky are calculated from Tx, Ty (`seismic_coefficient`).
4. The member file is opened again and the two seismic patterns get them.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from src.core.sap_client import SapClient, SapError
from src.plugins.auto_design.params import SeismicParams
from src.plugins.auto_design.services.database_folder import seismic_model_path

logger = logging.getLogger(__name__)

MODAL_CASE = "Modal"

# DesignSteel.AISC360_16.SetPreference(Item, Value) (given by the user):
# Item 29 = "Stiffness Reduction Method"; its values are
# 1 = Tau-b Variable, 2 = Tau-b Fixed, 3 = No Modification.
STIFFNESS_REDUCTION_ITEM: int | None = 29
NO_MODIFICATION_VALUE = 3.0
STEEL_CODE_MARK = "360-16"

_stiffness_logged = False  # the result of the stiffness reduction step is logged once per run of the program


@dataclass(frozen=True)
class SeismicUpdate:
    tx: float
    ty: float
    cx: float
    kx: float
    cy: float
    ky: float


def seismic_coefficient(period: float, axis: str, seismic: SeismicParams) -> tuple[float, float]:
    """(C, K) of the ASCE7 equivalent lateral force for the period `period`
    (axis "X" uses Rx, "Y" uses Ry). Pure: no SAP.

    C follows ASCE 7-16 12.8.1.1 (the minimum with 0.5*S1*Ie/R applies for
    S1 >= 0.6); K follows 12.8.3 (1 up to T = 0.5 s, 2 from T = 2.5 s, linear between).
    """

    if not period > 0.0:
        raise SapError(f"The period in {axis} is not positive (T={period}).")

    r = seismic.rx if axis == "X" else seismic.ry
    ie, sds, sd1, s1, tl = seismic.ie, seismic.sds, seismic.sd1, seismic.s1, seismic.tl

    c_min = max(0.044 * sds * ie, 0.01)

    if s1 >= 0.6:
        c_min = max(c_min, 0.5 * s1 * ie / r)

    if period <= tl:
        c_max = sd1 * ie / (period * r)
    else:
        c_max = sd1 * tl * ie / (r * period ** 2)

    c_cal = sds * ie / r
    c = max(min(c_max, c_cal), c_min)

    if period <= 0.5:
        k = 1.0
    elif period >= 2.5:
        k = 2.0
    else:
        k = 0.75 + 0.5 * period

    return c, k

def first_period_above(rows: list[tuple[float, float, float]], ratio: float, axis: str) -> float:
    """Period of the first mode (top of the table) whose participating mass
    ratio in `axis` is above `ratio`."""

    index = 1 if axis == "X" else 2

    for row in rows:
        if row[index] > ratio:
            return row[0]

    best = max((row[index] for row in rows), default=0.0)

    raise SapError(
        f"No mode has a modal participation mass ratio in {axis} above {ratio:g} "
        f"(the largest is {best:.4g}). Lower the ratio or check the model."
    )


def _add_mass_pattern(sap: SapClient, seismic: SeismicParams) -> None:
    from_elements, from_masses, _from_loads, _default, patterns, factors = sap.mass_source(
        seismic.massSourceName
    )
    from_loads = _from_loads

    if seismic.massSourcePattern:
        from_loads = True

        if seismic.massSourcePattern in patterns:
            factors[patterns.index(seismic.massSourcePattern)] = 1.0
        else:
            patterns.append(seismic.massSourcePattern)
            factors.append(1.0)

    sap.set_mass_source(
        seismic.massSourceName, from_elements, from_masses, from_loads, True, patterns, factors
    )


def _no_stiffness_reduction(sap: SapClient) -> bool:
    """Stiffness reduction method of the AISC 360-16 design preference = No Modification.
    Skipped for another design code. The result is logged once (applied or skipped, with the code name).
    Returns True when the preference was applied."""

    global _stiffness_logged

    code = sap.steel_design_code()

    if STEEL_CODE_MARK not in code:
        if not _stiffness_logged:
            logger.info(
                "Seismic: stiffness reduction skipped, steel design code=%s",
                code or "(none)",
            )
            _stiffness_logged = True
        return False  # another design code (or none): the item does not exist

    if STIFFNESS_REDUCTION_ITEM is None:
        if not _stiffness_logged:
            logger.warning("Seismic: stiffness reduction item is not configured, preference NOT applied")
            _stiffness_logged = True
        return False

    sap.set_aisc360_16_preference(STIFFNESS_REDUCTION_ITEM, NO_MODIFICATION_VALUE)

    if not _stiffness_logged:
        logger.info(
            "Seismic: stiffness reduction applied, steel design code=%s, item=%d, value=No Modification",
            code, STIFFNESS_REDUCTION_ITEM,
        )
        _stiffness_logged = True

    return True

def _clear_stiffness_reduction(sap: SapClient, modal_case: str) -> None:
    """Remove the EA / EI reduction factors that SAP2000 left in the T file.

    The factors are written by the steel design, and the tables that hold them are
    read only. Changing the preference alone does not remove them: a steel design run
    after the change does. So, in the T file only: (1) analyze the modal case, (2) keep
    ONE design combination (the design is then much faster), (3) run the steel design,
    (4) unlock the model. The caller analyzes the modal case again afterwards.
    The design combinations of the member file and of the reference file are never touched."""

    sap.run_analysis()  # modal case only: the caller has set the run flags

    all_combos = sap.load_combination_names()
    selected = sap.steel_design_strength_combos()
    keep = next((name for name in selected if name in all_combos), all_combos[0] if all_combos else "")

    if not keep:
        raise SapError("The model has no load combination: the stiffness reduction cannot be cleared.")

    sap.set_steel_design_combo_auto_generate(False)

    for name in all_combos:
        sap.set_steel_design_combo_strength(name, name == keep)

    if not sap.run_steel_design():
        logger.warning(
            "Seismic: steel design returned an error code while clearing the stiffness reduction "
            "(modal case=%s, kept combination=%s)", modal_case, keep,
        )

    sap.unlock_model()

    logger.info(
        "Seismic: stiffness reduction cleared, kept design combination=%s, combinations removed=%d",
        keep, len(all_combos) - 1,
    )

def update_seismic_loads(
    sap: SapClient,
    member_path: str | Path,
    genes: dict[str, str],
    seismic: SeismicParams,
    concrete_sections: frozenset[str],
) -> SeismicUpdate:
    """Steps above. `genes` is frame -> section of the member. The T file
    is the mark of a finished update, so a half-made one is removed on error."""

    member = Path(member_path)
    t_path = seismic_model_path(member)

    try:
        return _update_seismic_loads(sap, member, t_path, genes, seismic, concrete_sections)
    except Exception:
        try:
            sap.open_model(member, reuse_open=False)  # SAP2000 must not hold the T file
            t_path.unlink(missing_ok=True)
        except Exception:
            logger.warning("Seismic: could not remove the unfinished file %s", t_path, exc_info=True)
        raise

def _update_seismic_loads(
    sap: SapClient,
    member: Path,
    t_path: Path,
    genes: dict[str, str],
    seismic: SeismicParams,
    concrete_sections: frozenset[str],
) -> SeismicUpdate:

    # --- the T file ---
    sap.open_model(member)
    sap.unlock_model()
    sap.save_model_as(t_path)

    _add_mass_pattern(sap, seismic)

    for section in sorted(concrete_sections):
        sap.set_section_modifiers_unity(section)

    concrete_frames = [f for f, s in genes.items() if s in concrete_sections]

    for frame in concrete_frames:
        sap.set_frame_modifiers_unity(frame)

    stiffness_changed = _no_stiffness_reduction(sap)
    sap.save_model_as(t_path)

    available_cases = sap.modal_case_names()

    modal_case = next(
        (name for name in available_cases
        if name.casefold() == MODAL_CASE.casefold()),
        None,
    )

    if modal_case is None:
        raise SapError(
            f"The model has no modal load case named '{MODAL_CASE}'. "
            f"Available modal cases: {available_cases}"
        )

    sap.run_only_case(modal_case)

    if stiffness_changed:
        _clear_stiffness_reduction(sap, modal_case)

    sap.run_analysis()
    sap.deselect_all_for_output()
    sap.select_case_for_output(modal_case)

    rows = sap.modal_participation(modal_case)
    tx = first_period_above(rows, seismic.modalMassRatio, "X")
    ty = first_period_above(rows, seismic.modalMassRatio, "Y")

    cx, kx = seismic_coefficient(tx, "X", seismic)
    cy, ky = seismic_coefficient(ty, "Y", seismic)

    # --- the member file ---
    sap.open_model(member, reuse_open=False)
    sap.unlock_model()
    sap.set_user_seismic_coefficient(seismic.seismicPatternX, "X", cx, kx)
    sap.set_user_seismic_coefficient(seismic.seismicPatternY, "Y", cy, ky)
    sap.save_model_as(member)

    logger.info(
        "Seismic: member=%s, Tx=%.4f, Ty=%.4f, Cx=%.5f, Kx=%.3f, Cy=%.5f, Ky=%.3f, "
        "concrete sections=%d, concrete frames=%d",
        member.stem, tx, ty, cx, kx, cy, ky, len(concrete_sections), len(concrete_frames),
    )

    return SeismicUpdate(tx, ty, cx, kx, cy, ky)