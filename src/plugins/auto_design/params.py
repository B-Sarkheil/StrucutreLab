"""Parameters collected by the Auto Design wizard.

Field names follow the project's naming (camelCase) on purpose, so the
same names are used from the form down to the GA code.

The SAP2000 reference file is chosen in step 1 and is kept by the
wizard (`AutoDesignWizard.sap_path`); it is not part of the GA settings.
The tolerance used to detect beams / columns / braces belongs to the
"Frame types" page, not to the GA settings; the result of that
page (frame -> role) is kept by the wizard (`AutoDesignWizard.frame_roles`).
The values of the "Constraint settings" page (step 4.2, before the GA settings,
step 4.3) are kept by the wizard as `AutoDesignWizard.constraints`
(`ConstraintParams`).
"""
from __future__ import annotations
from dataclasses import dataclass

OPTIMIZE_BOTH = "both"  # steel and concrete sections are optimized
OPTIMIZE_STEEL = "steel"  # only steel sections; concrete frames keep their reference section
OPTIMIZE_CONCRETE = "concrete"  # only concrete sections; steel frames keep their reference section

# Default prices per kg (any money unit: only the proportion between them matters).
DEFAULT_CONCRETE_COST = 1.0
DEFAULT_STEEL_COST = 15.0
DEFAULT_REBAR_COST = 12.0


@dataclass(frozen=True)
class SeismicParams:
    """Validated values of the seismic area of the Constraint settings page
    (Seismic Base Shear Calculation Based on ASCE7). Only stored for now;
    the analysis step will use them."""

    massSourcePattern: str  # load pattern added to the mass source ("" = None)
    seismicPatternX: str  # seismic load pattern in the X direction
    seismicPatternY: str  # seismic load pattern in the Y direction
    massSourceName: str  # mass source of the model that gets the pattern above (and is used by the modal analysis)
    modalMassRatio: float  # first period above this modal participation mass ratio, 0..1
    rx: float  # response modification coefficient R, X direction, > 0
    ry: float  # response modification coefficient R, Y direction, > 0
    tl: float  # long-period transition period, >= 0
    s1: float  # >= 0
    sd1: float  # >= 0
    sds: float  # >= 0
    ie: float  # importance factor, > 0


@dataclass(frozen=True)
class ConstraintParams:
    """Validated values of the Constraint settings page (step 4.2)."""

    dcrGoal: float = 1.0  # DCR Goal, > 0 (the stress ratio limit)
    deflectionDivisor: int = 300  # n of the beam deflection goal L / n, > 0
    elementCoefficient: float = 1.0  # Element Constraint Coefficient (DCR and Deflection), > 0
    generalCoefficient: float = 1.0  # General Constraint Coefficient (Drift), > 0
    deflectionCombo: str = ""  # load combination of the deflection check
    updateSeismicLoads: bool = False  # update the seismic loads of every offspring model
    columnWidthRule: bool = False  # columns at least as wide as the flange of their beams (step 8.0 / 9.1.6)
    optimizeMaterial: str = OPTIMIZE_BOTH  # which Material Type is optimized (the other one is frozen)
    concreteCost: float = DEFAULT_CONCRETE_COST  # cost of 1 kg of concrete (material, construction, execution), > 0
    steelCost: float = DEFAULT_STEEL_COST  # cost of 1 kg of steel (material, fabrication, erection), > 0
    rebarCost: float = DEFAULT_REBAR_COST  # cost of 1 kg of rebar (material, bending, placing), > 0
    seismic: SeismicParams | None = None  # values of the seismic area; None = "Update Seismic Loads" is off


@dataclass(frozen=True)
class AutoDesignParams:
    """Validated values of the GA settings form (step 4.3)."""

    popSize: int  # population size, > 0
    tournamentSize: int  # tournament selection size, 2..popSize
    genSize: int  # number of generations, > 0
    randomMutationPercent: float  # random mutation percent, 0..(100 - directed)
    directedMutationPercent: float  # directed mutation percent, 0..100
    modelsFolder: str = ""  # database folder where the models of every generation are saved


@dataclass(frozen=True)
class SectionPermission:
    """One row of the sections table (step 2)."""

    name: str  # section name in the SAP2000 model
    allowedForColumn: bool = False
    allowedForBeam: bool = False  # it means allowed for beam/cantilever
    allowedForHorizontalBrace: bool = False
    allowedForVerticalBrace: bool = False
    allowedForCustom: bool = False
    # SAP2000 Material Type of the section's material, as SAP names it
    # (Steel, Concrete, Other, ...). Filled at the start of the run
    # (step 5); not shown in the table and not part of the Excel file.
    materialType: str = ""
