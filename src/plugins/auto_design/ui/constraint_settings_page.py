"""Auto Design - step 4.2: Constraint settings (after the Linked frames page, step 4.1;
the GA settings page, step 4.3, follows).

Collects the constraint settings of the run:

* Material Type to Optimize: concrete, steel or both (freeze the fixed sections to
  keep initial section based on reference SAP file, default both)
* DCR Goal (positive real number, default 1),
* Beam Deflection Goal: the user types only the number n of "L / n" (positive
  integer, default 300); the page shows the meaning live ("L / 300"),
* Element Constraint Coefficient (DCR and Deflection) (positive real, default 1),
* General Constraint Coefficient (Drift) (positive real, default 1),
* Deflection Combination: one of the load combinations of the reference
  model (combo box; `SapClient.load_combination_names` is called in a
  worker thread; this page makes no SAP2000 call of its own),
* the option "Always select columns with higher width/height against beams",
* the option "Update Seismic Loads for Each Offspring" (last on the page).
  When it is checked, the area "Seismic Base Shear Calculation Based on
  ASCE7" appears: the load pattern added to the mass source (or None), the
  seismic load patterns in X and Y (taken from the model by the same worker
  thread, `SapClient.load_pattern_names`), the modal participation mass
  ratio and Rx, Ry, TL, S1, Sd1, Sds, Ie. The values are validated only
  when the option is checked and are emitted as `SeismicParams`
  (`ConstraintParams.seismic`; None = the option is off).

The page has two framed areas: "Design" (the constraints above) and "Cost" (the
price of 1 kg of concrete, steel and rebar: any money unit, only the proportion
matters; the genetic algorithm minimizes the cost). The seismic option stays
outside them, last on the page.

Values are validated when Next is pressed; on success the page emits
`next_requested` with a `ConstraintParams`. Back returns to the linked frames
page. The page is created once per reference file, so typed values survive
Back / Next.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.core.sap_client import SapClient
from src.plugins.auto_design.params import (
    DEFAULT_CONCRETE_COST,
    DEFAULT_REBAR_COST,
    DEFAULT_STEEL_COST,
    OPTIMIZE_BOTH,
    OPTIMIZE_CONCRETE,
    OPTIMIZE_STEEL,
    ConstraintParams,
    SeismicParams,
)
from src.plugins.auto_design.ui.fields import (
    FORM_STYLE,
    FancyCheckBox,
    Field,
    parse_float,
    parse_int,
)
from src.ui.theme import AMBER, CYAN, DANGER, FONT_TITLE, INK_DEEP, INK_HI, INK_RAISED, PAPER, RULE_HI, STEEL
from src.ui.widgets import arrow_icon

logger = logging.getLogger(__name__)

DEFAULT_DEFLECTION_DIVISOR = "300"

PAGE_STYLE = f"""
    QWidget#areaBlock {{
        background: {INK_DEEP};
    }}
    QGroupBox#designArea, QGroupBox#costArea {{
        background: {INK_DEEP};
        border: 1px solid {RULE_HI};
        border-radius: 10px;
        margin-top: 12px;
        padding-top: 8px;
    }}
    QGroupBox#designArea {{
        border-left: 3px solid {CYAN};
    }}
    QGroupBox#costArea {{
        border-left: 3px solid {AMBER};
    }}
    QLabel#costHint {{
        background: transparent;
        color: {STEEL};
        font-size: 9.5pt;
    }}
    QLabel#statusText {{
        background: transparent;
        color: {STEEL};
    }}
    QLabel#statusError {{
        background: transparent;
        color: {DANGER};
    }}
    QLabel#deflectionPreview {{
        background: transparent;
        color: {CYAN};
        font-weight: 600;
    }}
    QProgressBar#loadingBar {{
        background: {INK_HI};
        border: none;
        border-radius: 2px;
        max-height: 4px;
    }}
    QProgressBar#loadingBar::chunk {{
        background: {CYAN};
        border-radius: 2px;
    }}
    QGroupBox#seismicArea {{
        background: {INK_DEEP};
        border: 1px solid {RULE_HI};
        border-left: 3px solid #3DDC97;
        border-radius: 10px;
        margin-top: 12px;
        padding-top: 8px;
    }}
    QWidget#seismicPatternBlock {{
        background: {INK_DEEP};
    }}
"""


class _ComboLoader(QThread):
    """Opens the reference model and reads its load combinations and load
    patterns (off the UI thread)."""

    loaded = Signal(list, list, list)  # load combinations, load patterns, mass sources
    failed = Signal(str)

    def __init__(self, client: SapClient, sap_path: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._client = client
        self._sap_path = sap_path

    def run(self) -> None:
        try:
            self._client.open_model(self._sap_path)
            names = self._client.load_combination_names()
            patterns = self._client.load_pattern_names()
            sources = self._client.mass_source_names()
        except Exception as exc:
            logger.exception("Could not read the load combinations / patterns / mass sources from SAP2000")
            self.failed.emit(str(exc) or exc.__class__.__name__)
            return

        self.loaded.emit(names, patterns, sources)


class ConstraintSettingsPage(QWidget):
    """Constraint settings form (see the module docstring)."""

    back_requested = Signal()
    next_requested = Signal(object)  # ConstraintParams

    def __init__(self, sap_path: str, client: SapClient, parent: QWidget | None = None):
        super().__init__(parent)

        self.sap_path = sap_path
        self.client = client

        self._loader: _ComboLoader | None = None
        self._loading = False
        self._loaded = False  # the model has load combinations
        self._patterns_loaded = False  # the model has load patterns
        self._sources_loaded = False  # the model has mass sources

        self.setObjectName("page")
        self.setStyleSheet(FORM_STYLE + PAGE_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setObjectName("homeScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        inner = QWidget()
        inner.setObjectName("page")
        scroll.setWidget(inner)

        layout = QVBoxLayout(inner)
        layout.setContentsMargins(34, 28, 34, 28)
        layout.setSpacing(0)

        title = QLabel("Auto Design")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Constraint settings")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)

        layout.addWidget(title)
        layout.addSpacing(4)
        layout.addWidget(subtitle)
        layout.addSpacing(14)

        # Status line + progress + error (loading of the load combinations / patterns)
        self.status = QLabel("")
        self.status.setObjectName("statusText")
        self.status.setWordWrap(True)

        self.progress = QProgressBar()
        self.progress.setObjectName("loadingBar")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)

        self.message = QLabel("")
        self.message.setObjectName("statusError")
        self.message.setWordWrap(True)
        self.message.setVisible(False)

        layout.addWidget(self.status)
        layout.addSpacing(6)
        layout.addWidget(self.progress)
        layout.addWidget(self.message)
        layout.addSpacing(10)

        # -------------------------------------------------------------
        # Form card
        # -------------------------------------------------------------

        card = QFrame()
        card.setObjectName("formCard")

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 20, 24, 22)
        card_layout.setSpacing(0)

        # Sections to optimize: the other Material Type is frozen (step 8.0).
        # First field of the page; the grid below has the same two columns, so
        # the combo box has the width of one field.
        optimize_block = QWidget()
        optimize_block.setObjectName("areaBlock")
        optimize_block.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        optimize_layout = QVBoxLayout(optimize_block)
        optimize_layout.setContentsMargins(0, 0, 0, 0)
        optimize_layout.setSpacing(4)

        optimize_label = QLabel("Sections to Optimize")
        optimize_label.setObjectName("fieldLabel")

        self.optimizeCombo = self._make_combo()
        self.optimizeCombo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.optimizeCombo.addItem("Optimize both steel and concrete sections", OPTIMIZE_BOTH)
        self.optimizeCombo.addItem("Optimize steel sections only", OPTIMIZE_STEEL)
        self.optimizeCombo.addItem("Optimize concrete sections only", OPTIMIZE_CONCRETE)
        self.optimizeCombo.setToolTip(
            "Frames of the other material keep their section in every model. "
            "Their weight and ratios are still calculated."
        )

        optimize_layout.addWidget(optimize_label)
        optimize_layout.addWidget(self.optimizeCombo)

        optimize_row = QGridLayout()
        optimize_row.setHorizontalSpacing(24)
        optimize_row.setColumnStretch(0, 1)
        optimize_row.setColumnStretch(1, 1)
        optimize_row.addWidget(optimize_block, 0, 0)

        # "Design" area: every constraint of the model (the seismic option stays outside)
        self.designArea = QGroupBox("Design")
        self.designArea.setObjectName("designArea")

        design_layout = QVBoxLayout(self.designArea)
        design_layout.setContentsMargins(18, 14, 18, 8)
        design_layout.setSpacing(0)

        design_layout.addLayout(optimize_row)
        design_layout.addSpacing(16)

        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.dcrGoal = Field("DCR Goal", "Positive number")
        self.deflectionDivisor = Field(
            "Beam Deflection Goal (L / n): enter n", "Positive integer"
        )
        self.elementCoefficient = Field(
            "Element Constraint Coefficient (DCR and Deflection)", "Positive number"
        )
        self.generalCoefficient = Field(
            "General Constraint Coefficient (Drift)", "Positive number"
        )

        self.dcrGoal.edit.setText("1")
        self.deflectionDivisor.edit.setText(DEFAULT_DEFLECTION_DIVISOR)
        self.elementCoefficient.edit.setText("1")
        self.generalCoefficient.edit.setText("1")

        # live meaning of the number typed for the beam deflection goal
        self.deflection_preview = QLabel("")
        self.deflection_preview.setObjectName("deflectionPreview")
        self.deflection_preview.setMinimumWidth(80)
        self.deflectionDivisor.add_side_widget(self.deflection_preview)
        self.deflectionDivisor.edit.textChanged.connect(self._update_deflection_preview)
        self._update_deflection_preview()

        grid.addWidget(self.dcrGoal, 0, 0)
        grid.addWidget(self.deflectionDivisor, 0, 1)
        grid.addWidget(self.elementCoefficient, 1, 0)
        grid.addWidget(self.generalCoefficient, 1, 1)

        design_layout.addLayout(grid)
        design_layout.addSpacing(8)

        # Deflection combination: keep this block within the first grid column.
        combo_block = QWidget()
        combo_block.setObjectName("areaBlock")
        combo_block_layout = QVBoxLayout(combo_block)
        combo_block_layout.setContentsMargins(0, 0, 0, 0)
        combo_block_layout.setSpacing(4)

        combo_label = QLabel("Deflection Combination")
        combo_label.setObjectName("fieldLabel")

        self.combo = self._make_combo()
        self.combo_error = self._make_error_label()
        self.combo.currentIndexChanged.connect(lambda *_: self.combo_error.setText(""))

        self.retry_button = QPushButton("Reload")
        self.retry_button.setToolTip(
            "Read the load combinations and load patterns of the model again"
        )
        self.retry_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_button.setMinimumHeight(34)
        self.retry_button.clicked.connect(self.start_loading)

        combo_row = QHBoxLayout()
        combo_row.setSpacing(8)
        combo_row.addWidget(self.combo, 1)
        combo_row.addWidget(self.retry_button)

        combo_block_layout.addWidget(combo_label)
        combo_block_layout.addLayout(combo_row)
        combo_block_layout.addWidget(self.combo_error)

        grid.addWidget(combo_block, 2, 0)

        design_layout.addSpacing(16)
        # Column width / height rule (above the seismic option, so the seismic
        # area always has room below the last check box)
        self.columnWidthRule = FancyCheckBox("Always select columns with higher width/height against beams")
        self.columnWidthRule.setChecked(False)
        self.columnWidthRule.setToolTip(
            "Column flange width (or depth, for beams that meet the web) must be at least the "
            "flange width of the connected beams. Beam options wider than every allowed "
            "column section are removed, and the columns of every child are repaired."
        )
        design_layout.addWidget(self.columnWidthRule, 0, Qt.AlignmentFlag.AlignLeft)
        design_layout.addSpacing(8)

        card_layout.addWidget(self.designArea)
        card_layout.addSpacing(14)
        card_layout.addWidget(self._build_cost_area())
        card_layout.addSpacing(16)

        self.updateSeismicLoads = FancyCheckBox("Update Seismic Loads for Each Offspring")
        self.updateSeismicLoads.setChecked(False)
        card_layout.addWidget(self.updateSeismicLoads, 0, Qt.AlignmentFlag.AlignLeft)

        # -------------------------------------------------------------
        # Seismic area (visible only while "Update Seismic Loads" is checked)
        # -------------------------------------------------------------

        self.seismicArea = QGroupBox("Seismic Base Shear Calculation Based on ASCE7")
        self.seismicArea.setObjectName("seismicArea")

        area_layout = QVBoxLayout(self.seismicArea)
        area_layout.setContentsMargins(18, 14, 18, 8)
        area_layout.setSpacing(0)

        self.massSourceCombo = self._make_combo()
        self.massSourceError = self._make_error_label()
        self.seismicXCombo = self._make_combo()
        self.seismicXError = self._make_error_label()
        self.seismicYCombo = self._make_combo()
        self.seismicYError = self._make_error_label()
        self.massSourceNameCombo = self._make_combo()
        self.massSourceNameError = self._make_error_label()

        for combo, error in (
            (self.massSourceCombo, self.massSourceError),
            (self.seismicXCombo, self.seismicXError),
            (self.seismicYCombo, self.seismicYError),
            (self.massSourceNameCombo, self.massSourceNameError),
        ):
            combo.currentIndexChanged.connect(
                lambda *_args, label=error: label.setText("")
            )

        # Field captions are the symbols; the placeholders give the ASCE 7 names.
        self.seismicModalRatio = Field(
            "Modal participation mass ratio",
            "First period above this ratio (0 to 1)",
        )
        self.seismicRx = Field("Rx", "Response modification coefficient, R (X)")
        self.seismicRy = Field("Ry", "Response modification coefficient, R (Y)")
        self.seismicTL = Field("TL", "Long-period transition period, TL (s)")
        self.seismicS1 = Field("S1", "Mapped MCER spectral acceleration, 1 s")
        self.seismicSd1 = Field("Sd1", "Design spectral acceleration, 1 s (SD1)")
        self.seismicSds = Field("Sds", "Design spectral acceleration, short period (SDS)")
        self.seismicIe = Field("Ie", "Seismic importance factor, Ie")

        seismic_grid = QGridLayout()
        seismic_grid.setHorizontalSpacing(20)
        seismic_grid.setVerticalSpacing(0)
        seismic_grid.setColumnStretch(0, 1)
        seismic_grid.setColumnStretch(1, 1)

        # row 0-1: load patterns / mass source (two per row)
        seismic_grid.addWidget(
            self._pattern_block("Seismic load pattern in X direction",
                                self.seismicXCombo, self.seismicXError), 0, 0)
        seismic_grid.addWidget(
            self._pattern_block("Seismic load pattern in Y direction",
                                self.seismicYCombo, self.seismicYError), 0, 1)
        seismic_grid.addWidget(
            self._pattern_block("Mass source",
                                self.massSourceNameCombo, self.massSourceNameError), 1, 0)
        seismic_grid.addWidget(
            self._pattern_block("Load pattern to add to mass source (if any)",
                                self.massSourceCombo, self.massSourceError), 1, 1)

        # row 2-5: related parameters side by side
        seismic_grid.addWidget(self.seismicRx, 2, 0)
        seismic_grid.addWidget(self.seismicRy, 2, 1)
        seismic_grid.addWidget(self.seismicSds, 3, 0)
        seismic_grid.addWidget(self.seismicSd1, 3, 1)
        seismic_grid.addWidget(self.seismicS1, 4, 0)
        seismic_grid.addWidget(self.seismicTL, 4, 1)
        seismic_grid.addWidget(self.seismicIe, 5, 0)
        seismic_grid.addWidget(self.seismicModalRatio, 5, 1)

        area_layout.addLayout(seismic_grid)

        self.seismicArea.setVisible(False)
        self.updateSeismicLoads.toggled.connect(self.seismicArea.setVisible)

        card_layout.addSpacing(14)
        card_layout.addWidget(self.seismicArea)

        layout.addWidget(card)
        layout.addSpacing(28)

        # -------------------------------------------------------------
        # Footer
        # -------------------------------------------------------------

        self.back_button = QPushButton("Back")
        self.back_button.setIcon(arrow_icon("left", color=PAPER))
        self.back_button.setIconSize(QSize(32, 24))
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setMinimumSize(110, 42)
        self.back_button.clicked.connect(self.back_requested.emit)

        self.next_button = QPushButton("Next")
        self.next_button.setIcon(arrow_icon("right"))
        self.next_button.setIconSize(QSize(32, 24))
        # Right-to-left layout puts the icon after the text.
        self.next_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.next_button.setObjectName("primaryButton")
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.setMinimumSize(150, 42)
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self._on_next)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addWidget(self.back_button)
        footer.addStretch(1)
        footer.addWidget(self.next_button)
        layout.addLayout(footer)
        layout.addStretch()

        for field in (
            self.dcrGoal,
            self.deflectionDivisor,
            self.elementCoefficient,
            self.generalCoefficient,
            self.concreteCost,
            self.steelCost,
            self.rebarCost,
            self.seismicModalRatio,
            self.seismicRx,
            self.seismicRy,
            self.seismicTL,
            self.seismicS1,
            self.seismicSd1,
            self.seismicSds,
            self.seismicIe,
        ):
            field.edit.returnPressed.connect(self._on_next)

        self._set_loading(False)

    # -----------------------------------------------------------------
    # Small builders
    # -----------------------------------------------------------------

    def _build_cost_area(self) -> QGroupBox:
        """"Cost" area: the three prices that turn the weights into the cost
        that the genetic algorithm minimizes."""

        area = QGroupBox("Cost")
        area.setObjectName("costArea")

        layout = QVBoxLayout(area)
        layout.setContentsMargins(18, 14, 18, 8)
        layout.setSpacing(0)

        hint = QLabel(
            "Any money unit, just proportion is important. "
            "Cost of a model = concrete weight × concrete price + steel weight × steel price "
            "+ rebar weight × rebar price. The genetic algorithm minimizes this cost."
        )
        hint.setObjectName("costHint")
        hint.setWordWrap(True)

        self.concreteCost = Field(
            "Concrete: material, construction and execution cost of 1 kg", "Price per kg"
        )
        self.steelCost = Field(
            "Steel: material, fabrication and erection cost of 1 kg", "Price per kg"
        )
        self.rebarCost = Field(
            "Rebar: material, bar bending and placing cost of 1 kg", "Price per kg"
        )

        self.concreteCost.edit.setText(f"{DEFAULT_CONCRETE_COST:g}")
        self.steelCost.edit.setText(f"{DEFAULT_STEEL_COST:g}")
        self.rebarCost.edit.setText(f"{DEFAULT_REBAR_COST:g}")

        row = QGridLayout()
        row.setHorizontalSpacing(20)
        row.setVerticalSpacing(0)

        for column, field in enumerate((self.concreteCost, self.steelCost, self.rebarCost)):
            row.setColumnStretch(column, 1)
            row.addWidget(field, 0, column)

        layout.addWidget(hint)
        layout.addSpacing(10)
        layout.addLayout(row)

        return area

    @staticmethod
    def _make_combo() -> QComboBox:
        combo = QComboBox()
        combo.setMinimumHeight(34)
        combo.setMaxVisibleItems(15)
        return combo

    @staticmethod
    def _make_error_label() -> QLabel:
        label = QLabel("")
        label.setObjectName("fieldError")
        label.setFixedHeight(Field.ERROR_HEIGHT)
        return label

    @staticmethod
    def _pattern_block(caption: str, combo: QComboBox, error: QLabel) -> QWidget:
        """Caption + combo box + error line as one widget, for grid placement."""

        block = QWidget()
        block.setObjectName("seismicPatternBlock")
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 0, 0, 0)
        block_layout.setSpacing(0)

        label = QLabel(caption)
        label.setObjectName("fieldLabel")
        label.setWordWrap(True)

        block_layout.addWidget(label)
        block_layout.addSpacing(4)
        block_layout.addWidget(combo)
        block_layout.addWidget(error)

        return block

    @staticmethod
    def _fill_combo(combo: QComboBox, names: list, first_text: str) -> None:
        """Replace the items; item 0 (data None) is `first_text`. The old
        choice is kept when it still exists."""

        previous = combo.currentData()

        combo.blockSignals(True)
        combo.clear()
        combo.addItem(first_text, None)

        for name in names:
            combo.addItem(name, name)

        position = combo.findData(previous) if previous else -1
        combo.setCurrentIndex(max(0, position))
        combo.blockSignals(False)

    # -----------------------------------------------------------------
    # Deflection preview
    # -----------------------------------------------------------------

    def _update_deflection_preview(self, *_args) -> None:
        text = self.deflectionDivisor.text()
        shown = text if text.isdigit() and int(text) > 0 else "n"
        self.deflection_preview.setText(f"= L / {shown}")

    # -----------------------------------------------------------------
    # Loading of the load combinations and load patterns
    # -----------------------------------------------------------------

    def start_loading(self) -> None:
        """Open the reference model and read its load combinations and load patterns."""

        if self._loader is not None and self._loader.isRunning():
            return

        self._set_loading(True)

        self._loader = _ComboLoader(self.client, self.sap_path, self)
        self._loader.loaded.connect(self._on_loaded)
        self._loader.failed.connect(self._on_failed)
        self._loader.finished.connect(self._loader.deleteLater)
        self._loader.start()

    def _set_loading(self, loading: bool) -> None:
        self._loading = loading
        self.progress.setVisible(loading)
        self.message.setVisible(False)

        if loading:
            self.status.setText("Reading the load combinations and load patterns of the model…")

        self._sync_controls()

    def _on_loaded(self, names: list, patterns: list, sources: list) -> None:
        self._fill_combo(self.combo, names, "Select a combination…")
        self._fill_combo(self.massSourceCombo, patterns, "None")
        self._fill_combo(self.seismicXCombo, patterns, "Select a load pattern…")
        self._fill_combo(self.seismicYCombo, patterns, "Select a load pattern…")
        self._fill_combo(self.massSourceNameCombo, sources, "Select a mass source…")

        # a model with one mass source needs no choice
        if len(sources) == 1 and self.massSourceNameCombo.currentData() is None:
            self.massSourceNameCombo.setCurrentIndex(1)

        self._loaded = bool(names)
        self._patterns_loaded = bool(patterns)
        self._sources_loaded = bool(sources)
        self._set_loading(False)

        if names:
            self.status.setText(
                f"{len(names)} load combinations, {len(patterns)} load patterns and "
                f"{len(sources)} mass sources found in the model."
            )
        else:
            self.status.setText("")
            self.message.setText("The model has no load combinations.")
            self.message.setVisible(True)

    def _on_failed(self, error: str) -> None:
        self._loaded = False
        self._patterns_loaded = False
        self._sources_loaded = False
        self._set_loading(False)
        self.status.setText("")
        self.message.setText(
            f"Could not read the load combinations / patterns / mass sources from SAP2000: {error}"
        )
        self.message.setVisible(True)

    def _sync_controls(self) -> None:
        self.combo.setEnabled(not self._loading and self._loaded)
        self.massSourceCombo.setEnabled(not self._loading)
        self.seismicXCombo.setEnabled(not self._loading and self._patterns_loaded)
        self.seismicYCombo.setEnabled(not self._loading and self._patterns_loaded)
        self.massSourceNameCombo.setEnabled(not self._loading and self._sources_loaded)
        self.retry_button.setEnabled(not self._loading)
        self.back_button.setEnabled(not self._loading)
        self.next_button.setEnabled(not self._loading)

    # -----------------------------------------------------------------
    # Seismic area
    # -----------------------------------------------------------------

    def _read_seismic(self) -> SeismicParams | None:
        """Validate the seismic area. All errors are shown together; returns
        None when anything is wrong."""

        mass = self.massSourceCombo.currentData()
        pattern_x = self.seismicXCombo.currentData()
        pattern_y = self.seismicYCombo.currentData()
        source = self.massSourceNameCombo.currentData()

        missing = (
            "Choose the load pattern."
            if self._patterns_loaded
            else "The model has no load patterns."
        )

        if pattern_x is None:
            self.seismicXError.setText(missing)

        if pattern_y is None:
            self.seismicYError.setText(missing)

        same = pattern_x is not None and pattern_x == pattern_y

        if same:
            self.seismicYError.setText("X and Y must use different load patterns.")

        if source is None:
            self.massSourceNameError.setText(
                "Choose the mass source."
                if self._sources_loaded
                else "The model has no mass source."
            )

        ratio = parse_float(self.seismicModalRatio, maximum=1.0)
        rx = parse_float(self.seismicRx)
        ry = parse_float(self.seismicRy)
        tl = parse_float(self.seismicTL, allow_zero=True)
        s1 = parse_float(self.seismicS1, allow_zero=True)
        sd1 = parse_float(self.seismicSd1, allow_zero=True)
        sds = parse_float(self.seismicSds, allow_zero=True)
        ie = parse_float(self.seismicIe)

        if (
            pattern_x is None
            or pattern_y is None
            or source is None
            or same
            or None in (ratio, rx, ry, tl, s1, sd1, sds, ie)
        ):
            return None

        return SeismicParams(
            massSourcePattern=str(mass) if mass is not None else "",
            seismicPatternX=str(pattern_x),
            seismicPatternY=str(pattern_y),
            massSourceName=str(source),
            modalMassRatio=ratio,
            rx=rx,
            ry=ry,
            tl=tl,
            s1=s1,
            sd1=sd1,
            sds=sds,
            ie=ie,
        )

    # -----------------------------------------------------------------
    # Next
    # -----------------------------------------------------------------

    def _on_next(self) -> None:
        if self._loading:
            return

        # all fields are parsed (not only the first wrong one) so every error shows
        dcr_goal = parse_float(self.dcrGoal)
        divisor = parse_int(self.deflectionDivisor)
        element = parse_float(self.elementCoefficient)
        general = parse_float(self.generalCoefficient)
        concrete_cost = parse_float(self.concreteCost)
        steel_cost = parse_float(self.steelCost)
        rebar_cost = parse_float(self.rebarCost)
        combo = self.combo.currentData()

        if combo is None:
            self.combo_error.setText("Choose the deflection combination.")

        seismic = None
        seismic_ok = True

        if self.updateSeismicLoads.isChecked():
            seismic = self._read_seismic()
            seismic_ok = seismic is not None

        if (
            None in (dcr_goal, divisor, element, general, concrete_cost, steel_cost, rebar_cost, combo)
            or not seismic_ok
        ):
            return

        self.next_requested.emit(
            ConstraintParams(
                dcrGoal=dcr_goal,
                deflectionDivisor=divisor,
                elementCoefficient=element,
                generalCoefficient=general,
                deflectionCombo=str(combo),
                updateSeismicLoads=self.updateSeismicLoads.isChecked(),
                columnWidthRule=self.columnWidthRule.isChecked(),
                optimizeMaterial=str(self.optimizeCombo.currentData()),
                concreteCost=concrete_cost,
                steelCost=steel_cost,
                rebarCost=rebar_cost,
                seismic=seismic,
            )
        )