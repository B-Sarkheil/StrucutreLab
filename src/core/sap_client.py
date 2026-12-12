"""Connection to the SAP2000 OAPI through its .NET assembly (SAP2000v1.dll).

This mirrors the MATLAB reference (connectToSAP.m / openSapModel.m):
the assembly is loaded directly, an already running SAP2000 instance is
used when there is one, otherwise a new instance is started.

The assembly is NOT taken from the user's SAP2000 installation: a copy
of the supported version ships with the application (BUNDLED_DLL), so
the method signatures we code against never change under us. Only
SUPPORTED_VERSION is supported; the version of the SAP2000 program that
answers is checked right after connecting.

Requires `pythonnet` (the .NET Framework runtime, "netfx", because
SAP2000v1.dll is a .NET Framework assembly). It is imported lazily so
the rest of the application starts without it.

NOTE: the Python binding of `ref` / `out` parameters (see
`frame_section_names`, `load_combination_names` and `_check_version`) is
the part most worth verifying against a real SAP2000 installation.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

SUPPORTED_VERSION = 23

# src/core/vendor/sap2000_v23/SAP2000v1.dll
BUNDLED_DLL = (
    Path(__file__).parent / "vendor" / f"sap2000_v{SUPPORTED_VERSION}" / "SAP2000v1.dll"
)

_PROG_ID = "CSI.SAP2000.API.SapObject"


class SapError(RuntimeError):
    """Any failure while talking to SAP2000."""


def _load_api(dll_path: Path):
    """Load SAP2000v1.dll and return the `SAP2000v1` .NET namespace."""

    if not dll_path.is_file():
        raise SapError(
            f"The bundled SAP2000 v{SUPPORTED_VERSION} assembly is missing: {dll_path}"
        )

    try:
        import pythonnet
    except ImportError as exc:
        raise SapError("The 'pythonnet' package is required to talk to SAP2000.") from exc

    try:
        pythonnet.load("netfx")
    except Exception:  # already loaded in this process
        logger.debug("pythonnet runtime was already loaded", exc_info=True)

    import clr  # noqa: F401  (registers the .NET import hook)

    clr.AddReference(str(dll_path))

    import SAP2000v1  # type: ignore[import-not-found]

    return SAP2000v1


def _return_code(result) -> int:
    """Return code of a call whose ref parameters pythonnet may give back as a tuple."""

    return int(result[0]) if isinstance(result, tuple) else int(result)

@dataclass(frozen=True)
class ColumnRebar:
    """Longitudinal rebar and ties of a concrete column section."""

    bars: int  # number of longitudinal bars
    barSize: str  # name of the rebar size (PropRebar)
    toBeDesigned: bool  # True = rebar set to Design, False = Check
    pattern: int = 0  # 1 = rectangular, 2 = circular
    confineType: int = 1  # 1 = ties, 2 = spiral
    cover: float = 0.0  # clear cover of the ties (m)
    tieSize: str = ""  # name of the tie rebar size
    tieSpacing: float = 0.0  # spacing along the column (m)
    ties2: int = 0  # confinement bars in the 2-direction
    ties3: int = 0  # confinement bars in the 3-direction


@dataclass(frozen=True)
class BeamRebar:
    """Covers of a concrete beam section (to the centre of the longitudinal bars)."""

    coverTop: float
    coverBottom: float

class SapClient:
    """A live connection to one SAP2000 instance."""

    def __init__(self, api, sap_object, sap_model, started_new: bool):
        self.api = api
        self.sap_object = sap_object
        self.model = sap_model
        self.started_new = started_new

    @classmethod
    def connect(cls, dll_path: str | Path | None = None) -> SapClient:
        """Attach to the running SAP2000, or start one if none is open."""

        api = _load_api(Path(dll_path) if dll_path else BUNDLED_DLL)

        helper = api.cHelper(api.Helper())

        try:
            sap_object = helper.GetObject(_PROG_ID)
        except Exception:  # no running instance
            sap_object = None

        if sap_object is None:
            sap_object = helper.CreateObjectProgID(_PROG_ID)
            sap_object.ApplicationStart()
            started_new = True
        else:
            started_new = False

        logger.info(
            "SAP2000: %s",
            "started new instance" if started_new else "using existing instance",
        )

        client = cls(api, sap_object, sap_object.SapModel, started_new)
        client._check_version()

        return client

    def _check_version(self) -> None:
        """Refuse to work with a SAP2000 other than SUPPORTED_VERSION."""

        try:
            result = self.model.GetVersion("", 0.0)
            version_text = str(result[1])
            major = int(float(result[2]))
        except Exception:
            # Could not read the version: do not block, but leave a trace.
            logger.warning("SAP2000: could not read the version", exc_info=True)
            return

        logger.info("SAP2000: version=%s", version_text)

        if major != SUPPORTED_VERSION:
            raise SapError(
                f"SAP2000 v{version_text} is running, but only "
                f"v{SUPPORTED_VERSION} is supported."
            )

    def is_alive(self) -> bool:
        """True when SAP2000 still answers (False when it was closed)."""

        try:
            self.model.GetVersion("", 0.0)
            return True
        except Exception:
            logger.warning("SAP2000: the connection does not answer", exc_info=True)
            return False

    def reconnect(self) -> None:
        """Attach again to the running SAP2000, or start a new one, and replace
        the connection of THIS object (the other holders of it see the new one)."""

        helper = self.api.cHelper(self.api.Helper())

        try:
            sap_object = helper.GetObject(_PROG_ID)
        except Exception:  # no running instance
            sap_object = None

        if sap_object is None:
            sap_object = helper.CreateObjectProgID(_PROG_ID)
            sap_object.ApplicationStart()
            started_new = True
        else:
            started_new = False

        self.sap_object = sap_object
        self.model = sap_object.SapModel
        self.started_new = started_new

        logger.info("SAP2000: reconnected, started new instance=%s", started_new)

        self._check_version()

    def current_model_path(self) -> str:
        """Full path of the model open in SAP2000 right now ("" when none
        is open or the model has never been saved)."""

        try:
            return str(self.model.GetModelFilename(True) or "")
        except Exception:
            logger.debug("GetModelFilename failed", exc_info=True)
            return ""

    def is_model_open(self, sdb_path: str | Path) -> bool:
        """True when `sdb_path` is the model that SAP2000 has open now."""

        current = self.current_model_path()

        if not current:
            return False

        def normal(path: str | Path) -> str:
            return os.path.normcase(os.path.abspath(str(path)))

        return normal(current) == normal(sdb_path)

    def open_model(self, sdb_path: str | Path, reuse_open: bool = True) -> None:
        """Make `sdb_path` the open model and switch to kgf-m-C units.

        With `reuse_open` (default) a model that is already open in SAP2000
        under the same path is NOT opened again (opening is slow); only the
        units are set. Use `reuse_open=False` to force a fresh open.
        """

        if reuse_open and self.is_model_open(sdb_path):
            logger.info("SAP2000: model already open, not reopened: file=%s", sdb_path)
        else:
            ret = self.model.File.OpenFile(str(sdb_path))

            if ret != 0:
                raise SapError(f"SAP2000 could not open the file: {sdb_path}")

        ret = self.model.SetPresentUnits(self.api.eUnits.kgf_m_C)

        if ret != 0:
            raise SapError("Could not set SAP2000 units to kgf_m_C.")

    def frame_section_names(self) -> list[str]:
        """Names of all frame sections defined in the open model."""

        result = self.model.PropFrame.GetNameList(0, None)

        # pythonnet returns (ret, NumberNames, MyName) for ref parameters.
        if not isinstance(result, tuple) or len(result) < 3:
            raise SapError(f"Unexpected result of PropFrame.GetNameList: {result!r}")

        ret, count, names = result[0], result[1], result[2]

        if ret != 0:
            raise SapError("PropFrame.GetNameList failed.")

        return [str(name) for name in list(names or [])[: int(count)]]

    def load_pattern_names(self) -> list[str]:
        """Names of all load patterns defined in the open model
        (`LoadPatterns.GetNameList`), in the order SAP2000 gives them."""

        result = self.model.LoadPatterns.GetNameList(0, None)

        # pythonnet returns (ret, NumberNames, MyName) for ref parameters.
        if not isinstance(result, tuple) or len(result) < 3:
            raise SapError(f"Unexpected result of LoadPatterns.GetNameList: {result!r}")

        ret, count, names = result[0], result[1], result[2]

        if ret != 0:
            raise SapError("LoadPatterns.GetNameList failed.")

        return [str(name) for name in list(names or [])[: int(count)]]

    def load_combination_names(self) -> list[str]:
        """Names of all load combinations defined in the open model
        (`RespCombo.GetNameList`), in the order SAP2000 gives them."""

        result = self.model.RespCombo.GetNameList(0, None)

        # pythonnet returns (ret, NumberNames, MyName) for ref parameters.
        if not isinstance(result, tuple) or len(result) < 3:
            raise SapError(f"Unexpected result of RespCombo.GetNameList: {result!r}")

        ret, count, names = result[0], result[1], result[2]

        if ret != 0:
            raise SapError("RespCombo.GetNameList failed.")

        return [str(name) for name in list(names or [])[: int(count)]]

    def mass_source_names(self) -> list[str]:
        """Names of all mass sources defined in the open model
        (`SourceMass.GetNameList`), in the order SAP2000 gives them."""

        result = self.model.SourceMass.GetNameList(0, None)

        # pythonnet returns (ret, NumberNames, MyName) for ref parameters.
        if not isinstance(result, tuple) or len(result) < 3:
            raise SapError(f"Unexpected result of SourceMass.GetNameList: {result!r}")

        ret, count, names = result[0], result[1], result[2]

        if ret != 0:
            raise SapError("SourceMass.GetNameList failed.")

        return [str(name) for name in list(names or [])[: int(count)]]

    def unlock_model(self) -> None:
        """Unlock the model so that it can be edited (as in the MATLAB code)."""

        ret = self.model.SetModelIsLocked(False)

        if ret != 0:
            raise SapError("Could not unlock the SAP2000 model.")

    def assign_frame_section(self, frame: str, section: str) -> None:
        """Assign a frame section to one frame object."""

        ret = self.model.FrameObj.SetSection(frame, section, self.api.eItemType.Objects)

        if ret != 0:
            raise SapError(f"Could not assign section '{section}' to frame '{frame}'.")

    def save_model_as(self, sdb_path: str | Path) -> None:
        """Save the open model under a new path (File.Save, as in runAll.m)."""

        ret = self.model.File.Save(str(sdb_path))

        if ret != 0:
            raise SapError(f"SAP2000 could not save the model: {sdb_path}")

    def read_table(self, table_key: str) -> list[dict[str, str]]:
        """Rows of a SAP2000 database table as displayed: one dict per row,
        field key -> text. Table definitions need no analysis."""

        # pythonnet returns (ret, FieldKeyList, TableVersion,
        # FieldsKeysIncluded, NumberRecords, TableData) for the ref parameters.
        result = self.model.DatabaseTables.GetTableForDisplayArray(
            table_key, None, "All", 0, None, 0, None
        )

        if not isinstance(result, tuple) or len(result) != 6:
            raise SapError(
                f"Unexpected result of GetTableForDisplayArray: {result!r}"
            )

        ret, _keys, _version, fields, count, data = result

        if ret != 0:
            raise SapError(f"SAP2000 could not give the table '{table_key}'.")

        fields = [str(f) for f in list(fields or [])]
        data = [str(v) for v in list(data or [])]
        width = len(fields)

        return [
            dict(zip(fields, data[i * width : (i + 1) * width]))
            for i in range(int(count))
        ]

    def run_analysis(self) -> None:
        if self.model.Analyze.RunAnalysis() != 0:
            raise SapError("SAP2000 analysis failed.")

    def run_steel_design(self) -> bool:
        return self.model.DesignSteel.StartDesign() == 0

    def run_concrete_design(self) -> bool:
        return self.model.DesignConcrete.StartDesign() == 0

        # -----------------------------------------------------------------
    
    # -----------------------------------------------------------------
    # Output selection and frame forces (beam deflection constraint)
    # -----------------------------------------------------------------

    def deselect_all_for_output(self) -> None:
        if self.model.Results.Setup.DeselectAllCasesAndCombosForOutput() != 0:
            raise SapError("Could not clear the output selection of SAP2000.")

    def select_combo_for_output(self, name: str) -> None:
        if self.model.Results.Setup.SetComboSelectedForOutput(name) != 0:
            raise SapError(f"Could not select the combination '{name}' for output.")

    def select_case_for_output(self, name: str) -> None:
        if self.model.Results.Setup.SetCaseSelectedForOutput(name) != 0:
            raise SapError(f"Could not select the load case '{name}' for output.")

    def combo_members(self, name: str) -> list[tuple[bool, str]]:
        """Members of a combination: (is_combination, name) pairs."""

        result = self.model.RespCombo.GetCaseList(name, 0, None, None, None)

        # (ret, NumberItems, CNameType, CName, SF)
        if not isinstance(result, tuple) or len(result) < 5:
            raise SapError(f"Unexpected result of RespCombo.GetCaseList: {result!r}")

        ret, count, kinds, names = result[0], int(result[1]), result[2], result[3]

        if ret != 0:
            raise SapError(f"RespCombo.GetCaseList failed for '{name}'.")

        combo_value = int(self.api.eCNameType.LoadCombo)

        return [
            (int(kind) == combo_value, str(member))
            for kind, member in zip(list(kinds or [])[:count], list(names or [])[:count])
        ]

    def set_output_stations(self, frame: str, min_segments: int) -> None:
        """At least `min_segments` output segments on one frame (needs an
        unlocked model; it is kept in the file)."""

        ret = self.model.FrameObj.SetOutputStations(
            frame, 2, 0.0, int(min_segments), False, False, self.api.eItemType.Objects
        )

        if ret != 0:
            raise SapError(f"Could not set the output stations of frame '{frame}'.")

    def frame_moments(self, frame: str) -> list[tuple[str, str, float, float]]:
        """(load case / combination, step type, station, M3) of every output
        station of one frame, for the cases selected for output."""

        result = self.model.Results.FrameForce(
            frame, self.api.eItemTypeElm.ObjectElm, 0,
            None, None, None, None, None, None, None, None, None, None, None, None, None,
        )

        # (ret, NumberResults, Obj, ObjSta, Elm, ElmSta, LoadCase, StepType,
        #  StepNum, P, V2, V3, T, M2, M3)
        if not isinstance(result, tuple) or len(result) != 15:
            raise SapError(f"Unexpected result of Results.FrameForce: {result!r}")

        if result[0] != 0:
            raise SapError(f"Results.FrameForce failed for frame '{frame}'.")

        count = int(result[1])
        stations, cases, steps, moments = (
            list(result[index] or [])[:count] for index in (3, 6, 7, 14)
        )

        return [
            (str(case), str(step), float(sta), float(m))
            for case, step, sta, m in zip(cases, steps, stations, moments)
        ]

    def frame_local_axes(self, frame: str) -> tuple[float, bool]:
        """(Ang in degrees, Advanced flag) of the local axes of one frame."""

        result = self.model.FrameObj.GetLocalAxes(frame, 0.0, False)

        # pythonnet returns (ret, Ang, Advanced) for the ref parameters.
        if not isinstance(result, tuple) or len(result) != 3:
            raise SapError(f"Unexpected result of FrameObj.GetLocalAxes: {result!r}")

        if result[0] != 0:
            raise SapError(f"FrameObj.GetLocalAxes failed for frame '{frame}'.")

        return float(result[1]), bool(result[2])

    def frame_i33_modifier(self, frame: str) -> float:
        """... (docstring unchanged)"""

        try:
            result = self.model.FrameObj.GetModifiers(frame, None)

            if isinstance(result, tuple) and result[0] == 0:
                values = list(result[1] or [])

                if len(values) >= 6 and float(values[5]) > 0.0:
                    return float(values[5])
        except Exception:
            if not self._frame_modifiers_warned:
                self._frame_modifiers_warned = True
                logger.warning("FrameObj.GetModifiers failed (frame modifiers are taken as 1.0)", exc_info=True)

        return 1.0

    def section_i33_modifier(self, section: str) -> float:
        """I33 property modifier defined in the frame SECTION (1.0 when it cannot be read).
        PropFrame.GetModifiers gives 8 values: Area, As2, As3, Torsion, I22, I33, Mass, Weight."""

        try:
            result = self.model.PropFrame.GetModifiers(section, None)

            if isinstance(result, tuple) and result[0] == 0:
                values = list(result[1] or [])

                if len(values) >= 6 and float(values[5]) > 0.0:
                    return float(values[5])
        except Exception:
            logger.warning("PropFrame.GetModifiers failed for section '%s'", section, exc_info=True)

        return 1.0

    def rebar_section_type(self, section: str) -> int | None:
            """Reinforcing type of a concrete frame section: 1 = column, 2 = beam.
            None when it cannot be read (for example a steel section)."""

            result = self.model.PropFrame.GetTypeRebar(section, 0)

            # (ret, MyType)
            if not isinstance(result, tuple) or len(result) != 2:
                raise SapError(f"Unexpected result of PropFrame.GetTypeRebar: {result!r}")

            if result[0] != 0:
                return None

            kind = int(result[1])

            return kind if kind in (1, 2) else None


    def column_rebar(self, section: str) -> ColumnRebar | None:
        """Longitudinal rebar of a concrete column section, or None when the
        section has no column rebar data (not a concrete column section)."""

        if self.rebar_section_type(section) != 1:
            return None

        result = self.model.PropFrame.GetRebarColumn(
            section, "", "", 0, 0, 0.0, 0, 0, 0, "", "", 0.0, 0, 0, False
        )

        # (ret, MatPropLong, MatPropConfine, Pattern, ConfineType, Cover, NumberCBars,
        #  NumberR3Bars, NumberR2Bars, RebarSize, TieSize, TieSpacingLongit,
        #  Number2DirTieBars, Number3DirTieBars, ToBeDesigned)
        if not isinstance(result, tuple) or len(result) != 15:
            raise SapError(f"Unexpected result of PropFrame.GetRebarColumn: {result!r}")

        if result[0] != 0:
            return None

        pattern, circular_bars, r3_bars, r2_bars = (int(result[i]) for i in (3, 6, 7, 8))

        if pattern == 1:  # rectangular: bars along the four faces, corners counted once
            bars = max(0, 2 * (r3_bars + r2_bars) - 4)
        elif pattern == 2:  # circular
            bars = max(0, circular_bars)
        else:
            bars = 0

        return ColumnRebar(
            bars=bars,
            barSize=str(result[9]),
            toBeDesigned=bool(result[14]),
            pattern=pattern,
            confineType=int(result[4]),
            cover=float(result[5]),
            tieSize=str(result[10]),
            tieSpacing=float(result[11]),
            ties2=int(result[12]),
            ties3=int(result[13]),
        )


    def rebar_bar_props(self, size: str) -> tuple[float, float] | None:
        """(area, diameter) of one bar of a rebar size (present units), or None when it cannot be read."""

        result = self.model.PropRebar.GetProp(size, 0.0, 0.0)

        # (ret, Area, Diameter)
        if not isinstance(result, tuple) or len(result) != 3:
            raise SapError(f"Unexpected result of PropRebar.GetProp: {result!r}")

        if result[0] != 0:
            return None

        return float(result[1]), float(result[2])

    def rebar_bar_area(self, size: str) -> float | None:
        """Area of one bar of a rebar size (present units), or None when it cannot be read."""

        props = self.rebar_bar_props(size)

        return None if props is None else props[0]

    def beam_rebar(self, section: str) -> BeamRebar | None:
        """Covers of a concrete beam section, or None when the section has no
        beam rebar data (it is not a concrete beam section)."""

        if self.rebar_section_type(section) != 2:
            return None
        
        result = self.model.PropFrame.GetRebarBeam(section, "", "", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        # (ret, MatPropLong, MatPropConfine, CoverTop, CoverBot,
        #  TopLeftArea, TopRightArea, BotLeftArea, BotRightArea)
        if not isinstance(result, tuple) or len(result) != 9:
            raise SapError(f"Unexpected result of PropFrame.GetRebarBeam: {result!r}")

        if result[0] != 0:
            return None

        return BeamRebar(float(result[3]), float(result[4]))


    def table_keys(self) -> list[str]:
        """Keys of all database tables available in the open model."""

        result = self.model.DatabaseTables.GetAvailableTables(0, None, None, None)

        # pythonnet returns (ret, NumberTables, TableKey, TableName, ImportType).
        if not isinstance(result, tuple) or len(result) != 5:
            raise SapError(f"Unexpected result of GetAvailableTables: {result!r}")

        ret, count, keys = result[0], int(result[1]), result[2]

        if ret != 0:
            raise SapError("DatabaseTables.GetAvailableTables failed.")

        return [str(key) for key in list(keys or [])[:count]]

    def design_steel_detail_values(
        self, group: str, table: int, field: str
    ) -> list[tuple[str, float]]:
        """(frame, value) rows of a numeric field of a steel design detail
        table (DesignSteel.GetDetailResultsValue, item type Group)."""

        result = self.model.DesignSteel.GetDetailResultsValue(
            group, self.api.eItemType.Group, int(table), field, 0, None, None
        )

        # pythonnet returns (ret, NumberItems, FrameName, Value).
        if not isinstance(result, tuple) or len(result) != 4:
            raise SapError(f"Unexpected result of GetDetailResultsValue: {result!r}")

        ret, count, frames, values = result[0], int(result[1]), result[2], result[3]

        if ret != 0:
            raise SapError(
                f"DesignSteel.GetDetailResultsValue failed (table {table}, field '{field}')."
            )

        return [
            (str(frame), float(value))
            for frame, value in zip(list(frames or [])[:count], list(values or [])[:count])
        ]

    def design_steel_detail_texts(
        self, group: str, table: int, field: str
    ) -> list[tuple[str, str]]:
        """(frame, text) rows of a text field of a steel design detail
        table (DesignSteel.GetDetailResultsText, item type Group)."""

        result = self.model.DesignSteel.GetDetailResultsText(
            group, self.api.eItemType.Group, int(table), field, 0, None, None
        )

        # pythonnet returns (ret, NumberItems, FrameName, Text).
        if not isinstance(result, tuple) or len(result) != 4:
            raise SapError(f"Unexpected result of GetDetailResultsText: {result!r}")

        ret, count, frames, texts = result[0], int(result[1]), result[2], result[3]

        if ret != 0:
            raise SapError(
                f"DesignSteel.GetDetailResultsText failed (table {table}, field '{field}')."
            )

        return [
            (str(frame), str(text))
            for frame, text in zip(list(frames or [])[:count], list(texts or [])[:count])
        ]

    def steel_summary(self, group: str) -> list[tuple[str, float, str, float, str, str]]:
        """(frame, ratio, ratio type, location, combination, error message) rows of
        the steel design summary (DesignSteel.GetSummaryResults, item type Group).
        A frame may have several rows.

        A non-zero return code (for example no steel frame in the model) gives an
        empty list and one warning in the log."""

        result = self.model.DesignSteel.GetSummaryResults(
            group, 0, *([None] * 7), self.api.eItemType.Group
        )

        # pythonnet returns (ret, NumberItems, 7 arrays): 0 = FrameName, 1 = Ratio,
        # 2 = RatioType, 3 = Location, 4 = ComboName, 5 = ErrorSummary, 6 = WarningSummary.
        if not isinstance(result, tuple) or len(result) != 9:
            raise SapError(f"Unexpected result of DesignSteel.GetSummaryResults: {result!r}")

        ret, count = result[0], int(result[1])

        if ret != 0:
            logger.warning(
                "Design: DesignSteel.GetSummaryResults returned the error code %s, "
                "nothing of this kind is used", ret,
            )
            return []

        frames, ratios, types, locations, combos, errors = (
            list(result[index] or [])[:count] for index in range(2, 8)
        )

        return [
            (
                str(frame), float(ratio), str(ratio_type), float(location),
                str(combo), "" if error is None else str(error),
            )
            for frame, ratio, ratio_type, location, combo, error
            in zip(frames, ratios, types, locations, combos, errors)
        ]

    # -----------------------------------------------------------------
    # Concrete design summary results
    # -----------------------------------------------------------------

    def concrete_column_summary(self, group: str) -> list[tuple[str, float, str]]:
        """(frame, PMMRatio, error message) rows of the concrete column design
        summary (DesignConcrete.GetSummaryResultsColumn, item type Group).

        A non-zero return code (for example no concrete column in the model)
        gives an empty list and one warning in the log."""

        result = self.model.DesignConcrete.GetSummaryResultsColumn(
            group, 0, *([None] * 12), self.api.eItemType.Group
        )

        # pythonnet returns (ret, NumberItems, 12 arrays); the arrays used are
        # 0 = FrameName, 5 = PMMRatio, 10 = ErrMsg.
        if not isinstance(result, tuple) or len(result) != 14:
            raise SapError(f"Unexpected result of DesignConcrete.GetSummaryResultsColumn: {result!r}")

        ret, count = result[0], int(result[1])

        if ret != 0:
            logger.warning(
                "Design: DesignConcrete.GetSummaryResultsColumn returned the error code %s, "
                "nothing of this kind is used", ret,
            )
            return []

        frames, ratios, errors = (list(result[index] or [])[:count] for index in (2, 7, 12))

        return [
            (str(frame), float(ratio), "" if error is None else str(error))
            for frame, ratio, error in zip(frames, ratios, errors)
        ]

    def concrete_beam_summary(self, group: str) -> list[tuple[str, str]]:
        """(frame, error message) rows of the concrete beam design summary
        (DesignConcrete.GetSummaryResultsBeam, item type Group). SAP2000 gives
        no ratio for concrete beams, only the message.

        A non-zero return code gives an empty list and one warning in the log."""

        result = self.model.DesignConcrete.GetSummaryResultsBeam(
            group, 0, *([None] * 14), self.api.eItemType.Group
        )

        # pythonnet returns (ret, NumberItems, 14 arrays); the arrays used are
        # 0 = FrameName, 12 = ErrMsg.
        if not isinstance(result, tuple) or len(result) != 16:
            raise SapError(f"Unexpected result of DesignConcrete.GetSummaryResultsBeam: {result!r}")

        ret, count = result[0], int(result[1])

        if ret != 0:
            logger.warning(
                "Design: DesignConcrete.GetSummaryResultsBeam returned the error code %s, "
                "nothing of this kind is used", ret,
            )
            return []

        frames, errors = (list(result[index] or [])[:count] for index in (2, 14))

        return [
            (str(frame), "" if error is None else str(error))
            for frame, error in zip(frames, errors)
        ]

    def concrete_beam_rebar_areas(
        self, group: str
    ) -> list[tuple[str, float, float, float, float, float, float, str]]:
        """(frame, location, TopArea, BotArea, VMajorArea, TLArea, TTArea, error message)
        rows of the concrete beam design summary (DesignConcrete.GetSummaryResultsBeam,
        item type Group): one row per design station. VMajorArea (Av/s) and TTArea (At/s)
        are areas per unit length. A non-zero return code gives an empty list and one warning."""

        result = self.model.DesignConcrete.GetSummaryResultsBeam(
            group, 0, *([None] * 14), self.api.eItemType.Group
        )

        # (ret, NumberItems, 14 arrays): 0 FrameName, 1 Location, 3 TopArea, 5 BotArea,
        # 7 VMajorArea, 9 TLArea, 11 TTArea, 12 ErrMsg (index + 2 in the tuple).
        if not isinstance(result, tuple) or len(result) != 16:
            raise SapError(f"Unexpected result of DesignConcrete.GetSummaryResultsBeam: {result!r}")

        ret, count = result[0], int(result[1])

        if ret != 0:
            logger.warning(
                "Design: DesignConcrete.GetSummaryResultsBeam returned the error code %s, "
                "no beam rebar weight is counted", ret,
            )
            return []

        frames, locations, tops, bots, shears, tls, tts, errors = (
            list(result[index] or [])[:count] for index in (2, 3, 5, 7, 9, 11, 13, 14)
        )

        return [
            (str(f), float(loc), float(top), float(bot), float(shear), float(tl), float(tt),
             "" if error is None else str(error))
            for f, loc, top, bot, shear, tl, tt, error
            in zip(frames, locations, tops, bots, shears, tls, tts, errors)
        ]

    # -----------------------------------------------------------------
    # Seismic update
    # -----------------------------------------------------------------

    def modal_case_names(self) -> list[str]:
        """Names of the modal load cases (`LoadCases.GetNameList`, type Modal)."""

        result = self.model.LoadCases.GetNameList(0, None, self.api.eLoadCaseType.Modal)

        if not isinstance(result, tuple) or len(result) < 3:
            raise SapError(f"Unexpected result of LoadCases.GetNameList: {result!r}")

        if result[0] != 0:
            raise SapError("LoadCases.GetNameList failed.")

        return [str(name) for name in list(result[2] or [])[: int(result[1])]]

    def mass_source(self, name: str) -> tuple[bool, bool, bool, bool, list[str], list[float]]:
        """(from elements, from masses, from loads, is default, load patterns, factors)."""

        result = self.model.SourceMass.GetMassSource(name, False, False, False, False, 0, None, None)

        # (ret, MassFromElements, MassFromMasses, MassFromLoads, IsDefault, NumberLoads, LoadPat, SF)
        if not isinstance(result, tuple) or len(result) != 8:
            raise SapError(f"Unexpected result of SourceMass.GetMassSource: {result!r}")

        if result[0] != 0:
            raise SapError(f"SourceMass.GetMassSource failed for '{name}'.")

        count = int(result[5])

        return (
            bool(result[1]), bool(result[2]), bool(result[3]), bool(result[4]),
            [str(p) for p in list(result[6] or [])[:count]],
            [float(f) for f in list(result[7] or [])[:count]],
        )

    def set_mass_source(
        self, name: str, from_elements: bool, from_masses: bool, from_loads: bool,
        is_default: bool, patterns: list[str], factors: list[float],
    ) -> None:
        from System import Array, Double, String  # type: ignore[import-not-found]

        result = self.model.SourceMass.SetMassSource(
            name, from_elements, from_masses, from_loads, is_default, len(patterns),
            Array[String](list(patterns)), Array[Double](list(factors)),
        )

        if _return_code(result) != 0:
            raise SapError(f"SourceMass.SetMassSource failed for '{name}'.")

    def set_section_modifiers_unity(self, section: str) -> None:
        """All 8 property modifiers of a frame section = 1."""

        from System import Array, Double  # type: ignore[import-not-found]

        result = self.model.PropFrame.SetModifiers(section, Array[Double]([1.0] * 8))

        if _return_code(result) != 0:
            raise SapError(f"PropFrame.SetModifiers failed for section '{section}'.")

    def set_frame_modifiers_unity(self, frame: str) -> None:
        """All 8 property modifiers assigned directly to one frame = 1."""

        from System import Array, Double  # type: ignore[import-not-found]

        result = self.model.FrameObj.SetModifiers(
            frame, Array[Double]([1.0] * 8), self.api.eItemType.Objects
        )

        if _return_code(result) != 0:
            raise SapError(f"FrameObj.SetModifiers failed for frame '{frame}'.")

    def steel_design_code(self) -> str:
        """Name of the steel design code of the model ("" when there is none)."""

        result = self.model.DesignSteel.GetCode("")

        if not isinstance(result, tuple) or len(result) != 2 or result[0] != 0:
            return ""

        return str(result[1] or "")

    def set_aisc360_16_preference(self, item: int, value: float) -> None:
        if _return_code(self.model.DesignSteel.AISC360_16.SetPreference(int(item), float(value))) != 0:
            raise SapError(f"DesignSteel.AISC360_16.SetPreference failed (item {item}).")

    def steel_design_strength_combos(self) -> list[str]:
        """Names of the load combinations selected for the steel frame strength design."""

        result = self.model.DesignSteel.GetComboStrength(0, None)

        # (ret, NumberItems, ComboName)
        if not isinstance(result, tuple) or len(result) != 3:
            raise SapError(f"Unexpected result of DesignSteel.GetComboStrength: {result!r}")

        if result[0] != 0:
            raise SapError("DesignSteel.GetComboStrength failed.")

        return [str(name) for name in list(result[2] or [])[: int(result[1])]]

    def set_steel_design_combo_auto_generate(self, auto_generate: bool) -> None:
        if _return_code(self.model.DesignSteel.SetComboAutoGenerate(bool(auto_generate))) != 0:
            raise SapError("DesignSteel.SetComboAutoGenerate failed.")

    def set_steel_design_combo_strength(self, name: str, selected: bool) -> None:
        if _return_code(self.model.DesignSteel.SetComboStrength(name, bool(selected))) != 0:
            raise SapError(f"DesignSteel.SetComboStrength failed for '{name}'.")

    def run_only_case(self, case: str) -> None:
        """Mark only `case` to be run by the next analysis."""

        if _return_code(self.model.Analyze.SetRunCaseFlag("", False, True)) != 0:
            raise SapError("Could not clear the run flags of the load cases.")

        if _return_code(self.model.Analyze.SetRunCaseFlag(case, True, False)) != 0:
            raise SapError(f"Could not set the run flag of the load case '{case}'.")

    def modal_participation(self, case: str) -> list[tuple[float, float, float]]:
        """(period, Ux, Uy) of every mode of `case`, ordered by mode number.
        The case must be selected for output (`select_case_for_output`)."""

        result = self.model.Results.ModalParticipatingMassRatios(0, *([None] * 16))

        # (ret, NumberResults, LoadCase, StepType, StepNum, Period, Ux, Uy, Uz,
        #  SumUx, SumUy, SumUz, Rx, Ry, Rz, SumRx, SumRy, SumRz)
        if not isinstance(result, tuple) or len(result) != 18:
            raise SapError(f"Unexpected result of Results.ModalParticipatingMassRatios: {result!r}")

        if result[0] != 0:
            raise SapError("Results.ModalParticipatingMassRatios failed.")

        count = int(result[1])
        cases, numbers, periods, ux, uy = (
            list(result[i] or [])[:count] for i in (2, 4, 5, 6, 7)
        )

        rows = [
            (float(n), float(t), float(x), float(y))
            for c, n, t, x, y in zip(cases, numbers, periods, ux, uy)
            if str(c) == case
        ]
        rows.sort(key=lambda row: row[0])

        return [(t, x, y) for _n, t, x, y in rows]

    def auto_seismic_user_coefficient(self, pattern: str):
        """(Dir, Ecc, UserZ, TopZ, BottomZ, C, K) of a user coefficient seismic
        pattern, or None when the pattern is not of that kind."""

        result = self.model.LoadPatterns.AutoSeismic.GetUserCoefficient(
            pattern, 0, 0.0, False, 0.0, 0.0, 0.0, 0.0
        )

        # (ret, Dir, Ecc, UserZ, TopZ, BottomZ, C, K)
        if not isinstance(result, tuple) or len(result) != 8:
            raise SapError(f"Unexpected result of AutoSeismic.GetUserCoefficient: {result!r}")

        if result[0] != 0:
            return None

        return tuple(result[1:])

    def set_user_seismic_coefficient(self, pattern: str, axis: str, c: float, k: float) -> None:
        """C and K of a seismic pattern. The direction, eccentricity and height
        range of the pattern are kept; a pattern that is not of the user
        coefficient kind becomes one (direction `axis`, "X" or "Y")."""

        current = self.auto_seismic_user_coefficient(pattern)

        if current is None:
            logger.warning("Seismic: pattern '%s' was not a user coefficient pattern, it is set to one", pattern)
            direction, eccentricity, user_z, top_z, bottom_z = (1 if axis == "X" else 2), 0.05, False, 0.0, 0.0
        else:
            direction, eccentricity, user_z, top_z, bottom_z = current[:5]

        ret = self.model.LoadPatterns.AutoSeismic.SetUserCoefficient(
            pattern, int(direction), float(eccentricity), bool(user_z),
            float(top_z), float(bottom_z), float(c), float(k),
        )

        if _return_code(ret) != 0:
            raise SapError(f"AutoSeismic.SetUserCoefficient failed for pattern '{pattern}'.")
    