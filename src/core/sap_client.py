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
        """I33 property modifier assigned to one frame (1.0 when it cannot be read).
        FrameObj.GetModifiers gives 8 values: Area, As2, As3, Torsion, I22, I33, Mass, Weight."""

        try:
            result = self.model.FrameObj.GetModifiers(frame, None, self.api.eItemType.Objects)

            if isinstance(result, tuple) and result[0] == 0:
                values = list(result[1] or [])

                if len(values) >= 6 and float(values[5]) > 0.0:
                    return float(values[5])
        except Exception:
            logger.debug("GetModifiers failed for '%s'", frame, exc_info=True)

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