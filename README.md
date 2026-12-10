# Structure Lab

Integrated engineering desktop software for Windows (Python + PySide6) for about 30 users. It gradually replaces scattered MATLAB and Excel-VBA tools. Each tool is a plugin.

* **Auto Design** (first real tool, enabled: `AUTO_DESIGN_ENABLED = True` in `plugins/registry.py`): automatic structural section optimization (Genetic Algorithm + SAP2000 OAPI). Wizard of six input pages, a live run page and the typing page of the final member (step 10). Constraints: stress ratio (DCR goal), beam deflection (cantilever beams get a doubled limit), optional column width / height rule, optional seismic update of every member. Features: linked frames (one gene per group), freezing of the steel or the concrete sections (optimize one Material Type only, see "Frozen sections"), directed and random mutation, resume from a first generation folder, Pause / Resume, Excel import / export of sections, frame types and linked frames. See "Auto Design".
* **SLD to SAP** (second tool): loads the SAP2000 model from piping SLD files exported from AutoCAD.
* Auto CPS and PDMS to SAP are planned (shown as "Under development").

Design context (all in `docs/`):

* `docs/engineering platform decisions.md`: bootstrap / runtime / app layers, auto-update from the server, IT constraints.
* `docs/contract.md`: the frozen contract between the launcher and the app.
* `docs/project plan structural optimization.md`: Auto Design plan (Phase 1 GA, Phase 2 ML surrogate lab, Phase 3 general model), in Persian. Key rules: the GA only calls `evaluate(x)`; save every evaluation from day one (training data for the ML phase); the final answer is always confirmed with the real engine; ML never becomes a dependency of the GA.
* `docs/sld_to_sap_algorithm.md`: the detailed SLD to SAP algorithm guide. The code is the reference; if they disagree, fix the guide (or, after a decision, the code).
* `docs/build and publish.txt`, `docs/git commands.txt`: the user's own notes (not reviewed by Claude).
* A complete document of the implemented Auto Design algorithm will be written at the end of the work (not created yet). Until then the algorithm sections below are the only description; do not shorten them before that document exists.

### MATLAB references (project knowledge)

The user's tested MATLAB code is the reference for SAP2000 API calls; its method signatures can be trusted (the user can extract exact signatures from the DLL on request). It belongs to the planned **Auto CPS** tool, but the API patterns apply:

* `connectToSAP.m`, `openSapModel.m` (ported in `core/sap_client.py`).
* `runAll.m`, `modelingOneLine.m`, `designOneLine.m`: open model, change sections, `File.Save(path)`, `Analyze.RunAnalysis()`, read results.
* `modifyProfilesType1.m`: `SetModelIsLocked(false)` then `FrameObj.SetSection`.
* `modifySapModelType1.m`: geometry / loads / mass source / seismic coefficients through the API.
* `getDesignResultsType1.m`: `DesignSteel.StartDesign()`, `DesignSteel.GetSummaryResults`, `Setup.SetComboSelectedForOutput` (analysis OUTPUT selection, not the design combos), `RespCombo.GetNameList` / `GetCaseList`, `AnalysisResults.JointDispl` / `JointReact`.
* `SLD2SAP.m` (v1.4) with `SLD2SAP.lsp`: reference of SLD to SAP.

## Layout

Only files and folders that matter for the structure are listed (generated `dist/`, `__pycache__`, `desktop.ini` and `tests/auto_design/Sample Test/` are left out). Files written in chat after the last `StructureLab_Tree.txt`: `services/column_width_rule.py`, `services/roles_excel.py`, `services/seismic_update.py`, `services/rebar_weight.py` (regenerate the tree file when convenient).

```text
StructureLab/
├── .vscode/            launch.json (the "Structure Lab" debug config, module `src`), settings.json
├── bootstrap/          launcher.py (1.1.0), installer.iss (kept stable; contract in docs/contract.md), app.ico, assets/
├── docs/               engineering platform decisions.md, contract.md, project plan structural optimization.md,
│                       sld_to_sap_algorithm.md, build and publish.txt, git commands.txt
├── runtime/            embedded Python 3.12.10 x64 (runtime/python/) + requirements.txt
├── src/
│   ├── __main__.py     entry point: main(), ask_update() (update window, called by the launcher), ping_app()
│   ├── version.py      THE single place to change the version (now 1.2.1)
│   ├── release_notes.json   hand-written release notes of every version
│   ├── core/
│   │   ├── paths.py, config.py, logging_setup.py, storage.py   (small helpers / stubs)
│   │   ├── release_notes.py    which notes the user has not seen (no Qt)
│   │   ├── sap_client.py       SAP2000 connection (pythonnet), shared by all SAP plugins; is_alive / reconnect
│   │   └── vendor/sap2000_v23/SAP2000v1.dll    bundled OAPI assembly (user must place it)
│   ├── ui/             shell only: main_window, navigation, home_page, about_page, widgets, theme, loading_overlay,
│   │   │               sheet_dialog (base of small modal windows), release_notes_dialog, update_dialogs
│   │   └── assets/icons/   about, app.ico, logo4, home, sap, auto_design, auto_cps, sld2sap, pdms2sap,
│   │                       under_development, Run-Genetic.png, typify.png
│   └── plugins/        __init__.py, base.py, registry.py, placeholder.py, <plugin>/
│       ├── auto_design/
│       │   ├── plugin.py       create_widget() returns AutoDesignWizard
│       │   ├── params.py       ConstraintParams, SeismicParams, AutoDesignParams, SectionPermission
│       │   ├── services/       pure logic, no Qt
│       │   │   ├── sections_excel.py, roles_excel.py, links_excel.py   Excel import / export (steps 2, 3, 4.1)
│       │   │   ├── sap_tables.py         pick_field(): case-insensitive field of a SAP table row
│       │   │   ├── run_monitor.py        RunMonitor (status, progress, generation reports, cancel, pause), RunCancelled, GenerationStats
│       │   │   ├── ga_run.py             GAContext, prepare_database_folder, step5..step9, step8_resume_population, _prepare_dna, _evaluate, run_ga
│       │   │   ├── first_generation.py   resume: list_member_models, MIN_MODELS
│       │   │   ├── section_materials.py  step 5: Material Type of every section
│       │   │   ├── frame_assignments.py  step 6: section of every frame
│       │   │   ├── model_geometry.py     step 7: joints, connectivity, read_restrained_joints
│       │   │   ├── population.py         frame roles (classify_frame, free_ends, classify_frames), Individual, build_gene_options, frozen_frames
│       │   │   ├── gene_groups.py        linked frames = one gene (normalize_links, build_units, unit_options, random_unit_genes, repair_genes)
│       │   │   ├── column_width_rule.py  steps 8.0 / 9.1.6: column width / height rule
│       │   │   ├── genetic_operators.py  tournament_parents, random_cut_points, three_point_crossover, crossover_swaps, select_survivors
│       │   │   ├── section_ordering.py   step 9.1.5: sections strong -> weak (MAJOR Z33, MINOR Z22, AXIAL Area, DEFLECTION I33; tie-break: larger rebar area As)
│       │   │   ├── mutation.py           step 9.1.5: weaker_steps, stress_order_kind, plan_directed_move, mutate_child
│       │   │   ├── fitness.py            fitness_calculator (W and CV), Fitness, CvWeights, ranking_key, selection_key
│       │   │   ├── design_results.py     weight, stress ratios, major / minor / axial ratios, concrete beam rebar rows
│       │   │   ├── rebar_weight.py       step 8.0 / fitness: weight of the reinforcing steel of concrete columns and beams (RebarModel, read_rebar_model, rebar_weights_by_frame, rebar_note)
│       │   │   ├── deflection.py         beam deflection ratio (relative_deflection, cantilever_deflection, Envelope expansion)
│       │   │   ├── database_folder.py    check / describe / clear the database folder, generation_folder, seismic_model_path, copy_member_model
│       │   │   ├── seismic_update.py     update_seismic_loads, seismic_coefficient (ASCE 7), first_period_above
│       │   │   ├── typing_summary.py     step 10: best_individual, sections_by_role, weight_change, TYPING_ORDER
│       │   │   ├── typify_sections.py    step 10: typify (user's DP algorithm + material), typify_member
│       │   │   └── section_areas.py      read_section_areas
│       │   └── ui/
│       │       ├── wizard.py                  QStackedWidget, collected data, run worker thread, typing page
│       │       ├── page.py                    step 1: SAP2000 file + optional first generation folder
│       │       ├── sections_page.py           step 2
│       │       ├── roles_page.py              step 3 (also ROLE_COLORS, DONE_COLOR, _FlashFrame)
│       │       ├── links_page.py              step 4.1
│       │       ├── constraint_settings_page.py step 4.2
│       │       ├── ga_settings_page.py        step 4.3 + Simulate Evolution
│       │       ├── run_page.py                live run view (no GA logic)
│       │       ├── typing_page.py             step 10
│       │       ├── fields.py                  shared form widgets (Field, FancyCheckBox, parse_int, parse_float, FORM_STYLE)
│       │       └── icons.py                   vector icons in code (evolution_run, cancel, pause, resume)
│       └── sld_to_sap/
│           ├── plugin.py, params.py (SldParams)
│           ├── assets/         SLD2SAP.lsp, "Rules of SLD2SAP.pdf"
│           ├── templates/      "SAP2000 Joint Coordinates.xlsx", "SAP2000 Distributed Loads.xlsx"
│           ├── services/       issues, geometry, sld_reader, connectivity, matcher, load_rules, pipeline, exporter
│           └── ui/             page.py, icons.py
├── tools/              build.py, publish.py, release_config.json
├── dist/               generated by build.py (never edit)
├── tests/
│   ├── test_plugins.py
│   ├── auto_design/    test_genetic_operators.py (needs `rank` key), test_database_folder.py, test_classify_frame.py, test_fitness.py (last two not reviewed), preview_run_page.py
│   ├── bootstrap/test_launcher.py
│   ├── core/test_release_notes.py
│   └── sld_to_sap/test_sld_to_sap.py
├── pyproject.toml, .gitignore, .python-version, get-pip.py
├── StructureLab_Tree.txt   list of all files and folders
└── README.md
```

Every package folder needs an `__init__.py`.

## How the app works

* `__main__.main()`: `setup_logging()` -> QApplication -> `apply_theme` -> `register_builtin_plugins()` -> `MainWindow` -> 300 ms later `show_release_notes_if_needed()` -> `app.exec()`.
* **Plugin contract** (`plugins/base.py`): `name`, `title`, `icon`, `description`, `available` (False = planned), `create_widget() -> QWidget`.
* **Registry** (`plugins/registry.py`): explicit list in navigation order (Auto Design, SLD to SAP, PDMS to SAP, Auto CPS). `AUTO_DESIGN_ENABLED = False` registers Auto Design as a `PlaceholderPlugin` ("Under development").
* **Shell** (`ui/`): `MainWindow` passes plugins to `Navigation` and `HomePage`. Plugin pages are created lazily on first open in a `FadeStackedWidget`. If `create_widget()` fails the error is logged and the current page stays. The About page is a shell page.
* **Home caveat:** `home_page.py` has a fixed `plugin_order` list; a new plugin must be added there until it follows the registry.
* **Visual language** ("structural drawing sheet"): color tokens at the top of `ui/theme.py` (blueprint-ink surfaces, cyan linework, amber as the single signal color); titles Bahnschrift, body Segoe UI; widgets styled by `objectName`. The hero banner fades its logo once over 5 s (the only unprompted motion). `ui/loading_overlay.py` is the shared overlay (delay 200 ms, minimum visible 450 ms). New pages follow the same look (see `run_page.py`, `links_page.py`).
* **Small modal windows** (`ui/sheet_dialog.py`): "What's new" and "Update available" are frameless dialogs on the drawing-sheet look; `SheetDialog` is the base.

## Release notes

* **Source:** `src/release_notes.json`, written by hand for every release: `{"releases": [{"version", "date", "title", "items": [{"tag": "new|improved|fixed", "text"}]}]}` (an item may be a plain string = `improved`). Write what a *user* needs to know; code changes go to the change log below.
* **After an update** (`core/release_notes.py`): the last seen version is stored in `<data dir>\user_state.json` (`last_seen_version`). If `__version__` is higher, the notes of every version in between open in `ReleaseNotesDialog` (**Got it** stores the version). A fresh install shows nothing; the stored version never goes backwards; any error shows nothing.
* `build.py` copies the newest 10 entries into `latest.json`; the update window ignores them for now.

## Release and update system (done; first release 1.1.5 installed on the user's PC; update question added in launcher 1.1.0)

Three layers (details and frozen rules in `docs/contract.md`). Installed copy: `%LocalAppData%\Structure Lab\` (with a space; `core/paths.py` has `APP_NAME = "Structure Lab"` and uses `STRUCTURELAB_ROOT` when the launcher sets it).

* **Installer** (`bootstrap/installer.iss`, Inno Setup 6 or 7): per-user, no admin rights, silent mode `/VERYSILENT`, no entry in Programs and Features (`Uninstallable=no`). Copies bootstrap (small Python + `launcher.py` + `initial.json`), the first runtime and the first app version, plus `settings.json` (server path; never overwritten by a re-install). Start Menu shortcut (and optional desktop) runs `bootstrap\python\pythonw.exe bootstrap\launcher.py`, with `AppUserModelID` `StructureLab.App` and the icon `app.ico`. The Setup.exe is given to users once; it is **not** part of the server folder.
* **Launcher** (`bootstrap/launcher.py`, `BOOTSTRAP_VERSION = "1.1.0"`, standard library only): on every start reads `latest.json` from the server share with a 5 s timeout (unreachable server: skip, start the installed version). If the server app version is higher (and not rejected before) it **asks the user**: it starts the installed app with `ask_update()` (`python.exe`, no console window), which shows the "Update available" window (installed version in the warm color -> new version in cyan, the question, **Update now** / **Later**; for a mandatory update **Update now** / **Exit** and Esc is ignored) and prints `UPDATE`, `LATER` or `EXIT` on stdout. `LATER` starts the installed version (asked again next start); `EXIT` ends without starting; `UPDATE` switches the same window to "Updating…" while the launcher downloads the needed zips to `tmp\`, checks sha256, extracts beside the target, renames atomically, runs the self-check (`ping_app()` with the new runtime and the new app), switches `state.json` and then terminates the window. A failed self-check deletes the new folders and records the version in `rejected`; if any update step fails the installed version starts (even when mandatory). If the window cannot run (an old app without `ask_update`, a crash, no display) a plain Windows message box asks instead (Yes/No; mandatory: information, then update). No question is asked when the installed version is missing or damaged (repaired directly) or with `--update-only` / `--yes` (IT scripts). Keeps only the current and the previous app/runtime. A lock file prevents two instances updating at once. The app runs as a child process with the runtime's `pythonw.exe`; if it exits within 6 s a message box is shown. The update never restarts a running app: the new version starts at the next launch.
* **Logs** are local only: `%LocalAppData%\Structure Lab\logs\` (`launcher.log` for updates, `app.log` for the app, `app_stderr.log` and `update_prompt_stderr.log` for startup errors). `core/logging_setup.append_server_log` is an unused stub; `core/config.Settings` only has `server_dir` and `channel`.
* **Server share:** `\\be-sarkheil\Share\Structure Lab` (read access for users). Holds `latest.json`, `app-<version>.zip`, `runtime-<id>.zip`. Old zips stay there (publish.py never deletes); only the ones in `latest.json` are needed.
* **`tools/build.py`:** reads the version from `src/version.py` (stops if `pyproject.toml` shows another one), zips all files under `src/`, builds the runtime zip from `runtime/python` only when the runtime id changes (id = hash of `runtime/requirements.txt` + Python DLL name; dev packages, `Scripts/` and `__pycache__` are left out; the dev `python312._pth` with `..\..` is replaced by a clean one), writes `latest.json` last. `latest.json` also carries `release_notes` (newest 10 entries of `src/release_notes.json`; a warning is printed when there is no entry for the version being built) and, with `--mandatory`, `"mandatory": true`. With `--installer` it also builds `dist\stage` and `dist\StructureLab-Setup.exe` (ISCC is found in the usual Inno Setup 6/7 folders or with `--iscc`).
* **`tools/publish.py`:** copies the zips from `dist\publish` to the server (skips files already there), `latest.json` last.
* **`min_bootstrap_version`** in `release_config.json` is the version of the *launcher* (`BOOTSTRAP_VERSION`), not of the app. It is now `1.1.0`. Change it only when `launcher.py` changes and a new Setup is required (users with an older launcher are then told once to ask IT).

How to release a new version (e.g. 1.2.1), no new Setup needed:

1. Change the code and test. 2. Set the new version in `src/version.py` (and `pyproject.toml` unless it reads the version from `version.py`); set `__release_date__` too. 3. Add the entry of the new version to `src/release_notes.json`. 4. `.\runtime\python\python.exe tools\build.py` (add `--mandatory` when users must not postpone it) 5. `.\runtime\python\python.exe tools\publish.py`. Users are asked at their next launch. A rejected version is not retried: publish a higher version to fix it. Going back means re-publishing the old code with a higher number. A mandatory flag applies to the newest version on the server only: a user who is several versions behind is forced only if the newest one is mandatory.

First release / new Setup: `.\runtime\python\python.exe tools\build.py --installer [--iscc "<path>\ISCC.exe"]`, then `publish.py`, then hand `dist\StructureLab-Setup.exe` to the users. If you add a library, install it into `runtime\python` first (`pip install -r runtime\requirements.txt`); the runtime id changes and users download the new runtime once. **Launcher 1.1.0 (the update question) reaches a PC only through a new Setup**; until then that PC still updates silently (launcher 1.0.0 stops updating once `min_bootstrap_version` is 1.1.0 and tells the user to ask IT).

## Auto Design

A wizard inside the plugin (`ui/wizard.py`, a `QStackedWidget`); the shell knows nothing about its steps. Field names are camelCase on purpose (`popSize`, `frameSections`, `materialType` ...), the same name from the form down to the GA code.

### Steps

The "20 steps" the user mentioned (`TOTAL_STEPS = 20` in `ga_run.py`, left over from the old progress estimate) count sub-steps too. Steps 1 to 10 are written. **Another step comes after step 10; it is not described yet. Do not invent steps the user has not described.**

* Steps **1 to 4** are the wizard pages: 1 reference file (+ optional first generation folder), 2 allowed sections, 3 frame types, **4.1 linked frames, 4.2 constraint settings, 4.3 GA settings**. The **Simulate Evolution** button belongs to 4.3 (validates, confirms the database folder, starts the run).
* Steps **5 to 9** are the run (`step5_...` to `step9_...` in `ga_run.py`). **Step 8.0** is the preparation of the DNA inside step 8 (`_prepare_dna`). Step 9.1 has seven sub-steps: 9.1.1 / 9.1.2 tournament, 9.1.3 cut points, 9.1.4 crossover, **9.1.5 directed and random mutation, 9.1.6 column width / height rule (repair of the columns), 9.1.7 model and fitness of both children**.
* **Step 10** (typing page) works on the finished run (`wizard.context`); it is not part of `run_ga`.
* Every module and function that belongs to a step names it in its docstring; keep the numbers in docstrings, log lines (`Step 5 - ...`) and this table the same.
* **Generation numbering:** `genSize` = number of generations. Generation 1 is the initial population (step 8); step 9 builds generations 2 .. `genSize` (`genSize - 1` iterations). Run page, chart and folders use the same numbers (chart point `k` = folder `Generation-k`).

| Step | What | Where |
|---|---|---|
| 1 | SAP2000 reference file; optional first generation folder (resume, replaces the file) | `ui/page.py`, `services/first_generation.py` |
| 2 | Allowed sections table (five Is Allowed columns) | `ui/sections_page.py`, `services/sections_excel.py` |
| 3 | Frame types (column / beam / horizontal brace / vertical brace / cantilever / custom) -> `frameRoles`; Excel import / export | `ui/roles_page.py`, `services/population.py`, `services/roles_excel.py` |
| 4.1 | Linked frames -> `frameLinks`; Excel import / export | `ui/links_page.py`, `services/gene_groups.py`, `services/links_excel.py` |
| 4.2 | Constraint settings -> `ConstraintParams` | `ui/constraint_settings_page.py`, `params.py` |
| 4.3 | GA settings + Simulate Evolution | `ui/ga_settings_page.py`, `wizard.py` |
| 5 | Material Type of every section | `services/section_materials.py` |
| 6 | Section assigned to every frame | `services/frame_assignments.py` |
| 7 | Joint coordinates and frame connectivity | `services/model_geometry.py` |
| 8 | DNA (units), allowed sections per unit, strong -> weak orders, initial population with fitness. 8.0 preparation (frozen frames, column rule pruning, deflection settings, rebar weight data). Resume variant: `step8_resume_population` | `ga_run.py`, `gene_groups.py`, `population.py`, `section_ordering.py`, `column_width_rule.py`, `deflection.py`, `rebar_weight.py` |
| 9 | Loop of `genSize - 1` iterations: 9.1 children, 9.2 best N of 2N to the next generation | `genetic_operators.py`, `mutation.py`, `column_width_rule.py`, `ga_run.step9_generations` |
| 10 | Typing of the selected member | `ui/typing_page.py`, `typify_sections.py`, `typing_summary.py`, `section_areas.py` |
| 11 | **Not described yet** | |

### Wizard pages (steps 1 to 4)

1. **Step 1 - reference file** (`ui/page.py`, `AutoDesignPage`). "Algorithm assumptions" card (seven statements, `AutoDesignPage.ASSUMPTIONS`: the structure is loaded correctly; design parameters and codes come from the file; only sections already defined in the file are used; the geometry follows the reference model; the material of an element is decided by its section in the file; all designs use the design combinations selected in the file; **columns are divided where beams are connected: every beam meets a column at a joint of that column**, the basis of the column rule). Then a drop area for a `.sdb` file (empty state: dashed gray; selected state: green frame, tick badge, `✓ FILE SELECTED`, file name / path / size in `ElidedLabel`, `Change file…`). A second card holds the optional **"Database Folder for the First Generation"** (resume; text field, Browse, hint). When a folder is given it wins over the file; `list_member_models` checks it (error under the card). It emits `next_requested(str, str)`: reference path (first model of the folder when resuming) and folder (`""` = no resume). The reference path is not part of `AutoDesignParams`; the wizard keeps it as `sap_path`.
2. **Step 2 - allowed sections** (`ui/sections_page.py`). Worker thread: connect to SAP2000 (attach to a running instance, else start one) -> open file -> `PropFrame.GetNameList`. Columns: Section, Is Allowed for Column, **Beam/Cantilever** (used by roles Beam AND Cantilever), Horizontal Brace, Vertical Brace, **Custom** (own flag). `SectionPermission` fields: `allowedForColumn`, `allowedForBeam`, `allowedForHorizontalBrace`, `allowedForVerticalBrace`, `allowedForCustom`; `ROLES` in `sections_page.py`, `HEADERS` in `sections_excel.py` and `ROLE_FIELDS` in `population.py` must keep the same columns. Cells toggle No/Yes (click, Space, Enter); default No. Next needs at least one Yes. Tools (all on table data, never on SAP): **name filter** (plain text matches anywhere; `*` / `?` must match the whole name; comma / `;` separates patterns; reused by steps 3 and 4.1 via `compile_name_filter`), **Set Yes / No for the shown rows per role**, **Undo / Redo** (every click, bulk action and import is one step), live counters, **Excel export / import** (`sections_excel.py`, `openpyxl` lazy): import matches by section name; all headers must exist except `Is Allowed for Custom` (optional); old header `Is Allowed for Beam` still accepted (`LEGACY_HEADERS`); Yes/No also accepts y/n/true/false/1/0/x, empty = No; a bad value applies nothing; sections not in the model are ignored, sections not in the file stay unchanged.
3. **Step 3 - frame types** (`ui/roles_page.py`, `FrameRolesPage`). The role of every frame is decided ONCE here; the whole run uses it. Worker thread reads frame sections, connectivity, joint coordinates and restrained joints (`read_restrained_joints`; a problem with that table only gives a red message, no cantilever is looked for). `classify_frames` with the tolerance typed here (cm, default 1; Z vertical): all differences small -> error (zero length); dx and dy small -> column; dz small and dx or dy small -> beam; dz small and dx, dy big -> horizontal brace; otherwise vertical brace. Then, only among beams, a frame with **exactly one free end** (`population.free_ends`: no other frame at the joint and no translational restraint) becomes **cantilever**. **Custom** is never given by `classify_frames`; only the user sets it (Type combo box or Excel). Cantilever and Custom are last in every list with their own colors (`ROLE_COLORS`: pink `#FF4FB8`, lime `#D9E24A`). Table: Frame, ΔX, ΔY, ΔZ, Type (combo box; changed rows marked "edited"). Filters by name and type, counters, **Classify** (applies a new tolerance; asks first when edited types would be lost). Next is refused while the tolerance was changed and not applied. The page is created once per reference file, so edits survive Back / Next. **Excel Import… / Export…** (`roles_excel.py`): export writes sheet `Frame types` (`Frame | ΔX (m) | ΔY (m) | ΔZ (m) | Type`, drop-down on Type); import reads only `Frame` and `Type` (type text ignores case, spaces, `_`, `-`; internal names accepted); **any unrecognised Type cell stops the import and changes nothing**; empty Type and frames missing from the file stay unchanged; imported types count as hand edits; no undo.
4. **Step 4.1 - linked frames** (`ui/links_page.py`, `FrameLinksPage`). Optional: frames that must **always get the same section**; each group is ONE gene (see "Linked frames"). Table: Frame, Type, Section, X / Y / Z (middle of the frame), Link group (colored chip); sortable; filters by name, type, link state. **Link selected** (Ctrl+L; Merge groups / Move frames dialog when some frames already belong to groups), **Unlink selected** (Ctrl+U); changing a filter re-evaluates the buttons. Groups `G1`, `G2` ... Side panel "GENE LINKS": `GeneBar`, group list, Rename… (24 chars), Dissolve. **Import… / Export…** (`links_excel.py`): sheet `Links` (`Frame | Type | Section | X (m) | Y (m) | Z (m) | Link group`); import reads only `Frame` and `Link group`, **replaces ALL groups** (Yes / No question, default No), single-frame groups and unknown frames ignored, no undo. Next emits `list[tuple[str, ...]]`. Page created once per reference file. The page does not check that a group has a common allowed section: that is checked at step 8 (`unit_options`).
5. **Step 4.2 - constraint settings** (`ui/constraint_settings_page.py`). Fields (defaults): **DCR Goal** (1); **Deflection Goal** `L / n` (n integer, default 300; cantilever beams automatically get twice this deflection); **Element Constraint Coefficient** (1, = `CvWeights.element`); **General Constraint Coefficient (Drift)** (1, = `globalWeights["drift"]`, no effect yet: no drift constraint); **Deflection Combination** (combo of the model's load combinations, Reload button; a worker `_ComboLoader` reads combinations, load patterns and mass sources); combo box **Sections to Optimize** (the FIRST field of the page, above DCR Goal: Optimize both steel and concrete sections = default / Optimize steel sections / Optimize concrete sections; frames of the other Material Type are frozen, see "Frozen sections"); check box **Always select columns with higher width/height against beams** (off by default; column rule); last, check box **Update Seismic Loads for Each Offspring** (off). While it is checked a framed `QGroupBox` **Seismic Base Shear Calculation Based on ASCE7** is visible: X / Y seismic load pattern combos (must differ), Mass Source combo, load pattern to add to the mass source (default `None`), modal participation mass ratio (0..1), Rx, Ry, Ie (> 0), TL, S1, Sd1, Sds (>= 0). Next validates all fields together and emits `ConstraintParams` (`dcrGoal, deflectionDivisor, elementCoefficient, generalCoefficient, deflectionCombo, updateSeismicLoads, columnWidthRule, optimizeMaterial, seismic`). `SeismicParams`: `massSourcePattern` ("" = None), `seismicPatternX`, `seismicPatternY`, `massSourceName`, `modalMassRatio`, `rx`, `ry`, `tl`, `s1`, `sd1`, `sds`, `ie`. Page created once per reference file.
6. **Step 4.3 - GA settings** (`ui/ga_settings_page.py`). `popSize` (100), `tournamentSize` (4), `genSize` (10), `directedMutationPercent` (0..100), `randomMutationPercent` (0 to 100 minus Directed; live check `_check_mutation_sum` plus a final check), `modelsFolder` (default `<reference folder>\SAP Models`; in a resume `<parent of the first generation folder>\SAP Models (Resumed)`). Rule `2 <= tournamentSize <= popSize`. In a resume `popSize` is read-only and shows the number of models. Emits `run_requested(AutoDesignParams)` (`popSize, tournamentSize, genSize, randomMutationPercent, directedMutationPercent, modelsFolder`).

### Wizard state and run lifecycle (`ui/wizard.py`)

* State: `sap_path`, `first_generation_folder`, `sections`, `frame_roles`, `frame_links` (`[]` = none, `None` = page not passed), `constraints`, `params`, `sap` (live `SapClient` from the sections page), `context` (last finished run), `_run_context`, `_run_worker`, `_typing_page`. The same `sap_path` reuses the loaded pages 2, 3, 4.1, 4.2; a different one rebuilds step 2 and drops the others.
* Every Back goes to the previous page. Steps 1 to 4.3 are logged when each page is accepted.
* **Simulate Evolution** -> `_on_params_accepted` -> `_confirm_database_folder`: `check_folder_usable` (refuses a drive root, the home folder, a file, a folder that contains the reference file or the first generation folder, or lies inside the latter) and, when not empty, a Yes/No warning (default No) that everything inside will be permanently deleted -> `_start_run` (drops an old typing page, creates `GAContext` and a `_RunWorker` QThread, shows `RunPage`).
* The worker calls `run_ga`. `RunCancelled` -> `cancelled`; other exception -> `failed`; else `succeeded(ctx)`: the wizard keeps `context`, picks `best_individual`, calls `RunPage.set_final(...)` and sets FINISHED (enables Next). **Next** -> `_show_typing` creates a new `TypingPage`.
* **Cancel** is cooperative (`run_monitor.py`): `monitor.status(...)` is a checkpoint that raises `RunCancelled`; a SAP2000 call already running cannot be interrupted. Back is allowed only after the run stopped.
* **Pause / Resume** (cooperative; stops ONLY at pause points: before every step of `run_ga`, before every member of step 8, before every child of step 9.1.7 and before step 9.2; everything started finishes first). The run thread sleeps on a `threading.Event`, so nothing is rebuilt. Run page states: Running -> Pause -> **Pausing** (indigo `#7D8BFF`) -> **Paused** (button becomes green Resume) -> Running. Cancel works in Running, Pausing and Paused. Back stays disabled. Elapsed time excludes paused time. **After Resume** (`ga_run._pause_point`): `SapClient.is_alive()`; if SAP2000 does not answer, `reconnect()` attaches to a running instance or starts a new one (same `SapClient` object updated in place), then the reference model is reopened (`open_model(sapPath, reuse_open=False)`). If that fails the run ends as Failed and finished generations stay on disk.
* **Progress** is counted in members: `ctx.totalMembers = N * genSize` (resume: P models + N per iteration), `ctx.doneMembers`; `_member_done` is called after every `fitness_calculator` call. The bar stays near 99 % until FINISHED sets 100 %.
* **Run page** (`ui/run_page.py`, display only): state chip, elapsed time, progress bar, **"Final selected member" card** (name, weight, max DCR with goal, max Deflection, "All constraints satisfied" / "Violates constraints (CV = ...)", path of the `.sdb`), five tiles (generation, best weight, change in weight with two decimals, Mean DCR, Mean Deflection), evolution chart with buttons **Weight / DCR / Deflection** (`METRICS`; add a `MetricSpec` and a `GenerationStats` field for a new objective), status log, footer Back / Pause-Resume / Cancel / Next. The chart y-range pads 14 % and never shows a span below 2 % of the largest value. **DCR always means the stress ratio (not divided by the goal), never the governing ratio** (the governing ratio is used only for CV and the directed mutation). The DCR chart limit line is the DCR goal. `GenerationStats`: `generation`, `bestWeight`, `meanWeight` (mean of the whole population), `meanRatio`, `maxRatio`, `meanDeflection`, `maxDeflection` (of the best structure), `bestName`, `cv`, `bestRebarWeight` (rebar part of `bestWeight`). A small **info badge** (`InfoBadge` in `run_page.py`: a round "i", the explanation opens in a small opaque window while the mouse is over it) sits next to the best weight tile (`StatTile.set_value(..., info=...)`) and next to the weight of the final member; it says that the weight includes the reinforcing steel (in kg, density 7850 kg/m3; splices, hooks, bends and development lengths are not included) and is hidden when there is no rebar weight (`rebar_weight.rebar_note`).

### Run data (`GAContext`, `services/ga_run.py`)

`sap`, `params`, `sections`, `sapPath` (reference file, never modified; in a resume the first model of the folder), `frameRoles`, `frameLinks`, `constraints`, `firstGenerationFolder`, `frameSections`, `jointCoordinates` (m), `frameConnectivity` (frame -> (jointI, jointJ)), `units` (DNA, free frames only), `unitChoices` (allowed sections per unit), `unitOrders` (kind -> per unit sections strong -> weak; only with directed mutation), `columnRule` (`None` = rule off), `frozenFrames` (frames that keep their reference section; empty = nothing frozen), `rebar` (`RebarModel`, `None` = no concrete section), `population`, `referenceFitness` (not used by pages), `firstBestFitness` (best of generation 1 by `selection_key`; used by the typing page), `deflection` (`DeflectionSettings` or None), `dcrGoal`, `cvWeights`, `offspring`, `generation`, `rng` (unseeded), `monitor`, `totalMembers`, `doneMembers`. `Individual`: `name` (`Gen-1-3`), `path`, `genes` (frame -> section of ALL frames; frozen frames hold their reference section), `fitness`, `ruleViolations`. After the run `population` is the final generation; use `typing_summary.best_individual` rather than the order.

`SapClient.read_table(key)` returns rows of a SAP database table as dicts. Tables used: `Frame Section Properties 01 - General` (`Area`, `I33`, `Z33`, `Z22`, `t3`, `t2`), `Material Properties 01 - General`, `Material Properties 02 - Basic Mechanical Properties` (`E1`), `Frame Section Assignments` (`AnalSect`), `Joint Coordinates`, `Connectivity - Frame`, `Joint Restraint Assignments` (`Joint`, `U1`, `U2`, `U3`), `Material List 1 - By Object Type` (`TotalWeight`). The model is read in **kgf-m-C** (`open_model` sets it), so weights are in kg, lengths in m.

### Run start: database folder

At the start of `run_ga` the folder is re-checked, the **reference model is opened first** (so SAP2000 holds no file of a previous run), then everything inside `modelsFolder` is deleted. A cancelled or failed run leaves partial files until the next run.

### Step 8: DNA and initial population

* Population size is always **even**: `N = popSize + popSize % 2`. The reference model is member 1.
* Folder layout:

  ```text
  <modelsFolder>\Generation-1\Gen-1-1\Gen-1-1.sdb       reference copy (or repaired reference)
  <modelsFolder>\Generation-1\Gen-1-2 ... Gen-1-N       the parents
  <modelsFolder>\Generation-1\Gen-1-(N+1) ... Gen-1-2N  children of iteration 1 (step 9.1)
  <modelsFolder>\Generation-2\Gen-2-1 ... Gen-2-N       best N of the 2N (step 9.2)
  ...
  <modelsFolder>\Generation-<genSize>\                  final population
  ```
* **Gene = one unit** (one frame, or the frames of a linked group). A unit's random section comes from the sections with the same Material Type as the reference section of its frames and allowed for the role of every frame (`build_gene_options`, `unit_options`; Cantilever uses the Beam/Cantilever column, Custom its own). Computed once before any folder is made (frozen frames are not part of it); a frame with no material, role or allowed section, or a group with no common section, stops the run with all problems listed together.
* **Step 8.0** (`_prepare_dna`, shared by random start and resume; the reference model must be open): checks every frame has a role, builds `ctx.deflection`, applies the constraint settings (`dcrGoal`, `cvWeights`), **finds the frozen frames (`ctx.frozenFrames`)**, builds frame options (free frames only), **with the column rule on prunes the beam options and builds `ctx.columnRule`** (before the units and orders), builds units and `unitChoices`, checks the rebar of the concrete column sections (`_read_column_rebar`: a section set to Design stops the run), builds the rebar weight data (`_prepare_rebar_weight`: `ctx.rebar`, see "Rebar weight") and, with directed mutation, reads `Z33`, `Z22`, `Area`, `I33` (and As for the tie-break) and builds `unitOrders`. Returns the number of linked frames.
* **Member 1:** a copy of the reference when no frames are linked or the reference already respects the links; otherwise the **repaired reference** (`repair_genes`) built by `_make_member`. Its fitness goes to `ctx.referenceFitness`. **Generation 1 is never repaired by the column rule** (only marked).
* Other members: `random_unit_genes`. `_make_member` (shared with step 9): open the reference, `unlock_model`, assign the new section only to frames that differ, `save_model_as`, then `_evaluate` (optional seismic update, then `fitness_calculator(..., flexure_ratios=directedMutationPercent > 0)`) and `ruleViolations`. The reference is reopened for every member (clean start).
* At the end of step 8: `_mark_rule_violations`, `firstBestFitness`, `_report_generation(ctx, 1)`.

### Resume from a first generation folder

* **Meaning:** instead of a random initial population the run starts from the models of an existing generation (for example the last generation of an earlier run). Population Size = number of models.
* **Input (step 1):** a folder with one sub folder per model (any names), each with one `.sdb` (several: exactly one must be named like the folder). `list_member_models` returns `(name, path)` in natural order (`Gen-13-2` before `Gen-13-10`), ignores sub folders without `.sdb`, raises all problems together; at least `MIN_MODELS = 2`. For folders of this program the first sub folder is the best member. The first model is the **reference model** (`sap_path`) for steps 2 to 4.
* **Material Types and allowed sections come only from the reference model** (the first model). The other models only give their genes (section per frame) in `step8_resume_population`.
* **Run:** `step8_resume_population` checks the number of models equals `popSize`, sets `totalMembers`, calls `_prepare_dna`, then for every model: copies it (`copy_member_model`) to `Generation-1\Gen-1-k`, opens the copy, reads its frame sections (the model must have exactly the frames of the reference), takes them as genes, warns when a linked group has several sections, and evaluates it (every model is analyzed and designed again). Models are **not** repaired by the column rule, only marked. Every ranking of generation 1 (including `firstBestFitness`) uses `selection_key`, as in a normal run.
* **Not checked:** the genes of the loaded models are not compared with the allowed sections or Material Types (a disallowed section stays until crossover or random mutation replaces it; the directed mutation does not move a unit whose section is not in its list); with an odd number of models the pairs are made for N = P + 1.
* **Converged folder:** if the folder holds copies of one design, with both mutation percents at 0 the children only recombine identical parents and the chart is flat. Use a mutation percent above 0. The log line `Generation g - Summary: ...` shows how many different designs a generation has.

### Frozen sections (optimize only steel or only concrete; `population.frozen_frames`, `ga_run._prepare_dna`, `ga_run._complete_genes`)

* **Meaning:** many models mix steel and concrete (a concrete pedestal under a steel structure, a concrete ground floor under steel floors). The combo box **Sections to Optimize** of step 4.2 (`ConstraintParams.optimizeMaterial`: `both` = default, `steel`, `concrete`; constants `OPTIMIZE_*` in `params.py`) lets the user optimize one Material Type only. `steel` freezes the concrete frames, `concrete` freezes the steel frames. The Material Type of a frame is the one of its reference section (step 5, compared in lower case); a frame with another Material Type (Aluminum, Other ...) or none is never frozen. Steps 2, 3 and 4.1 are not changed. **Is Allowed cannot do this:** the options of a unit come from the role and the Material Type, so a reference section marked Yes can still be given to other frames and replace the section of the frame.
* **Found once** in step 8.0 (`frozen_frames` -> `ctx.frozenFrames`). With `both` the set is empty and the run is exactly as before.
* **No gene:** frozen frames are not in `ctx.units`, `unitChoices` or the orders; `build_gene_options` gets the free frames only (a frozen frame needs no Yes in step 2). The genes of a member always hold ALL frames, frozen ones with their reference section, in the order of the reference model (`_complete_genes`): applied to random members (step 8) and to both children right after the crossover (step 9.1.4, before the mutation, because the column repair reads the sections of frozen beams). Children get the frozen sections from the reference model; resumed models keep what they have, and models whose frozen sections differ from the reference give one warning in `app.log`.
* **Everything else sees the whole model:** analysis, design, W (steel + concrete + rebar weight), stress and deflection ratios, **CV (frozen frames count in CV; decided)**, rebar weight, `_read_column_rebar` (the reference sections of frozen columns are still checked, a Design column still stops the run) and the deflection settings.
* **Mutation and crossover:** units hold free frames only, so the quota of the directed and the random mutation is a percent of the free units. The minimum of 3 units of step 9 counts free units (the message gives the number of frozen frames). With no free unit step 8.0 stops the run ("Nothing to optimize").
* **Linked frames:** frozen frames are dropped from the groups (`build_units` gets the free frames, `normalize_links` drops the rest). A group with at least one frozen frame gives a warning in `app.log` (groups affected, frames removed); the free frames of the group stay linked (a group left with one free frame disappears).
* **Column rule:** frozen columns are outside the rule (not in `ColumnRule.columns` / `links`, never repaired, never counted in `ruleViolations`, no advanced-axes error for them). A frozen beam keeps its reference section in the genes, so free columns still obey its flange width. A frozen column may be narrower than its beams (accepted). The beam pruning of step 8.0 is not affected (it uses every section marked Yes for columns).
* **Typify (step 10):** frozen frames are not listed (`sections_by_role(genes, roles, frozen)`), never changed and left out of the weight increase (`typify_member(..., frozen)`); `typify` is unchanged (materials are still never mixed).
* **Messages:** one progress line on the run page (`Frozen sections: k of n frames keep their reference section`) and the log line `Step 8.0 - Frozen sections: optimize=.., frozen frames=.., free frames=..`. **Warnings go only to `app.log`.**
* **Planned, not built:** a per-frame **Frozen** flag on the Frame types page (with an Excel column), kept SEPARATE from the role (a role also decides the deflection check, the column rule, the allowed sections and the typify group, so a frozen role would lose the meaning of the frame); the final set would be the union of the two sources.

### Linked frames (`services/gene_groups.py`)

* All frames of a group always get THE SAME section; a group is **one gene**. The DNA is a list of **units** (`Unit = tuple[str, ...]`); cut points count units, not frames.
* `normalize_links` cleans groups (unknown frames dropped, one-frame groups dropped, overlapping groups merged by union-find). `build_units` keeps the SAP table order (a group sits at the place of its first frame). `unit_options` = sections allowed for EVERY frame of the unit (empty -> `ValueError` listing all problems). `random_unit_genes` gives one section to all frames of a unit.
* `repair_genes(genes, units, choices, areas)` makes the **reference model** respect the links: a group that already has one section is left; otherwise the section with the largest area among those the group has now (and allowed for the whole group); if none is allowed, the smallest allowed section not smaller than the largest current one (or the largest allowed one). Areas from `read_section_areas`.
* Crossover and mutation work on units, so links stay valid. Frozen frames (see "Frozen sections") are removed from the groups before the units are built. Step 10 does not know about links: typify maps old section -> new section per role, so frames with the same section keep sharing it; linked frames with different roles are typified per role (not checked).

### Fitness: weight W and constraint violation CV (`fitness.py`, `design_results.py`, `deflection.py`)

`fitness_calculator(sap, sap_path, weights=None, deflection=None, dcr_goal=1.0, flexure_ratios=False, rebar=None, genes=None)` works on the open, saved model and returns a `Fitness` (`weight` = `sapWeight` + `rebarWeight`, `cv`, `elementViolation`, `globalViolations`, `meanRatio`, `maxRatio`, `elementCount`, `meanDeflection`, `maxDeflection`, `deflectionCount`, and for the directed mutation `stressRatios`, `deflectionRatios`, `majorRatios`, `minorRatios`, `axialRatios`, all frame -> ratio; the last three empty unless `flexure_ratios`; plus `concreteFrames`, the set of frames designed as concrete, from `design_results.read_design_ratios`; and `sapWeight`, `rebarWeight`, `rebarWeights` (frame -> rebar weight in kg, kept for the cost), see "Rebar weight"). A non-positive `dcr_goal` raises `ValueError`.

1. With `deflection` set: `unlock_model()` and `set_output_stations(beam, 20)` for every beam.
2. `run_analysis()` (an error stops the run), `run_steel_design()`, `run_concrete_design()` (a non-zero code only logs a warning; "Concrete design returned an error code" in a model without concrete is normal). **The design combinations of the file are never touched.**
3. **W** = `sapWeight` + `rebarWeight`. `sapWeight` = sum of `TotalWeight` of `Material List 1 - By Object Type` (kg; no total row; SAP2000 gives no rebar). `rebarWeight` = weight of the reinforcing steel of the concrete members (section "Rebar weight"; 0 without `rebar`).
4. **Stress ratio of every frame** (item type Group, name `ALL`; read through `SapClient.steel_summary`, `concrete_column_summary`, `concrete_beam_summary`): steel `DesignSteel.GetSummaryResults` (`Ratio`); concrete columns `DesignConcrete.GetSummaryResultsColumn` (`PMMRatio`); concrete beams `GetSummaryResultsBeam` (no DCR: a beam with an error message gets the fixed `ERROR_RATIO = 1.2`, otherwise 0; 1.5 on purpose: the directed mutation moves a unit exactly TWO steps stronger for 1.2 < r_gov <= 2, so a design error gives two steps; The value is a stress ratio and is divided by the DCR goal before
r_gov is formed, so usually "two steps" will occure.; `ERROR_RATIO` is one constant in `design_results.py` used by all three readers). A steel frame or concrete column with an error message gets at least `ERROR_RATIO` (1.2). If no frame was designed the run stops. A non-zero return code counts as nothing of that kind.
5. **Deflection ratio of every beam** (`read_deflection_ratios`); for a cantilever it is already divided by 2.
6. **Major / minor / axial ratios** (only with `flexure_ratios`): `read_steel_flexure_ratios` takes, for each steel frame, the governing point (row of `GetSummaryResults` with the largest ratio) and reads `MMajRatio`, `MMinRatio`, `PRatio` from this ONE row (never mixed between combinations). The code reads them with `DesignSteel.GetDetailResultsValue` / `GetDetailResultsText` (`SapClient.design_steel_detail_values` / `design_steel_detail_texts`, `PMM_DETAIL_TABLE = 2`). A frame not found (a concrete frame, or a steel frame with no governing point) is left out; the directed mutation uses Z33 for it (a concrete frame is logged as `major bending`, a steel frame as `not found`).
7. **The stress ratio is divided by the DCR goal** and merged with the deflection ratio by the max per frame (`governing_ratios`); the deflection ratio is not divided (its limit is 1.0).
8. The model is saved again at the end so the `.sdb` keeps its results.

```text
r_i_gov = max(r_i_stress / DCR_goal, r_i_deflection)   (a beam has both, other frames only stress)
v_e     = mean_i max(0, r_i_gov - 1)                   over ALL frames with a ratio
v_d     = mean_j max(0, r_j_drift - 1)                 global constraints (none now)
CV      = w_e * v_e + w_d * v_d (+ ...)                w_e, w_d = coefficients of step 4.2
```

One violating frame makes CV > 0 (second ranking group); the small weight of one frame in the mean does not matter (user's remark, accepted: do not change the denominator). `meanRatio`, `maxRatio`, `elementCount` shown to the user are the stress ratios; `meanDeflection`, `maxDeflection`, `deflectionCount` the beam deflection ratios (0 when off).

To add a constraint: an element constraint is a reader `f(sap) -> {frame: ratio}` added to the list given to `governing_ratios`; a global constraint is a reader `f(sap) -> [ratio, ...]` added to `GLOBAL_CONSTRAINTS` with its weight in `CvWeights.globalWeights`. Drift needs `Setup.SetComboSelectedForOutput` and must be discussed first (it touches the output selection). **The column rule is NOT a CV term.**

**Ranking:** `ranking_key` = `(0, W)` for feasible (CV <= `CV_EPSILON` 1e-6) or `(1, CV)`; smaller is better. The **tournament** uses `ranking_key` of the fitness only. **Step 9.2, `best_individual`, the generation report and `firstBestFitness` use `selection_key`** = `(1 if ruleViolations else 0, ranking_key)`, so a member that breaks the column rule is behind every member that does not (like CV = infinity); with the rule off it orders exactly like `ranking_key`.

### Rebar weight (`services/rebar_weight.py`, `design_results.read_concrete_beam_rebar`)

* **Meaning:** the weight of the reinforcing steel of the concrete members is added to W (`weight = sapWeight + rebarWeight`; SAP2000 gives no rebar weight). **Net weight only: splices, hooks (stirrup extensions), bends and development lengths are NOT included.** Density fixed, `REBAR_DENSITY = 7850` kg/m3. Weights are not scaled by price yet; `Fitness.rebarWeights` (frame -> kg) is kept so the cost can be built later. Ranking, `weight_change`, the charts and the percent / color rules are unchanged (they use `weight`).
* **Kind of a concrete section:** decided by its definition in SAP2000, never by the frame role: `PropFrame.GetRebarColumn` succeeds -> column section; else `PropFrame.GetRebarBeam` -> beam section; neither -> weight 0 and a warning in the log. Only concrete sections (Material Type) that the run can use are read (reference sections + allowed sections of every unit). Built ONCE in step 8.0 (`ga_run._prepare_rebar_weight`, `rebar_weight.read_rebar_model`; reference model open; `ctx.rebar`, `None` when there is no concrete section). A column-type section with the rebar set to Design stops the run (same message as `_read_column_rebar`, but for every column-type section whatever the role of its frames). Frame lengths come from the joint coordinates (`frame_lengths`); a frame without length stops the run.
* **Column section:** steel volume per metre = longitudinal bars (`bars x area of one bar`, as in the As of the mutation orders) + ties from the section definition (`ColumnRebar`: pattern, confinement type, clear cover of the ties, tie size, spacing, number of confinement bars). Rectangular: the outer tie plus the middle legs (`Number3DirTieBars - 2` legs along local axis 3 and `Number2DirTieBars - 2` along axis 2, the two outer legs counted in the numbers; ASSUMPTION, to check). Centre-line size = section size - (2 x cover + tie diameter). Circular: a hoop, or for a spiral one turn of the helix (`hypot(pi D', pitch)`). Spacing is uniform over the whole length (no end zones). Weight = volume per metre x frame length x density.
* **Beam section:** from `DesignConcrete.GetSummaryResultsBeam` read after the design (a second call per member: `SapClient.concrete_beam_rebar_areas` -> `design_results.read_concrete_beam_rebar`, rows `BeamRebarRow`: location, `TopArea`, `BotArea`, `VMajorArea` = Av/s, `TLArea`, `TTArea` = At/s). SAP2000 gives different values at many locations: the beam is divided into three equal parts from end I and in each part the MAXIMUM of every quantity is taken (like the required rebar SAP2000 shows on the model); a station on a border counts for both parts, a part without a station takes the nearest one (`_thirds`). Volume = sum over the three parts of `(maxTop + maxBot + maxTL + max(Av/s) x h' + max(At/s) x TORSION_STIRRUP_FACTOR x 2(b' + h')) x L / 3` (simple sum of the longitudinal areas). `h' = t3 - (CoverTop + CoverBottom)` and `b' = t2 - (CoverTop + CoverBottom)`: the covers of `PropFrame.GetRebarBeam` are to the centre of the longitudinal bars; the side cover is not in the API, so it is taken equal (ASSUMPTION). Av/s is the area of all legs together (vertical legs of length h'); At/s is the area of ONE leg of the closed torsion stirrup (ACI), so the loop is counted with its whole perimeter. `TORSION_STIRRUP_FACTOR = 1.0` (use 0.5 if SAP2000 gives both legs: to be checked in the design details of SAP2000). A beam with an error message in any row, or with no row, gets 0: the ranking of such a member is decided by CV (only with a DCR goal >= `ERROR_RATIO` could an error beam be feasible).
* **Fitness and run page:** `fitness_calculator(..., rebar=ctx.rebar, genes=genes)` (`_evaluate` gives the genes of the member); `Fitness.sapWeight`, `rebarWeight`, `rebarWeights`; `GenerationStats.bestRebarWeight`; the info badge of the run and typing pages. Log lines: `Step 8.0 - Rebar weight: concrete sections=.., column type=.., beam type=..` and `Fitness: ... W=.. (SAP=.., rebar=..)`.
* **Typify does not use the rebar weight** (it stays area x length); the typing page says so (see step 10).

### Beam deflection constraint (`services/deflection.py`)

* **Input:** combination and `L / n` of step 4.2, one limit for all beams, **cantilever beams allowed twice that (`2L / n`)**. Only roles **Beam** and **Cantilever** are checked.
* **Ratio:** `ratio = (max |w| / L) * n`, divided by `CANTILEVER_LIMIT_FACTOR = 2` for a cantilever. 1.0 = exactly the allowed deflection. Computed from the moment diagram alone (no joint displacements). `w` is relative to the chord for a beam with two supported ends, relative to the fixed end for a cantilever.
* **Beam with two supported ends** (`relative_deflection`): moments at the output stations (`FrameForce`, `M3`) are piecewise linear; `M/EI` is integrated twice (trapezoids) with `w(0) = 0` and the chord is removed (`w(L) = 0`).
* **Cantilever** (`cantilever_deflection`): fixed end `w = 0`, `w' = 0`; `M/EI` integrated twice from the fixed end, **chord NOT removed** (removing it would make the tip deflection 0). When the free end is joint I the stations are mirrored and the moments reversed. Test: uniform load `w` gives `w L^4 / (8 EI)`.
* **What a cantilever is:** a frame type of its own, found ONCE in step 3 (see step 3), never both Beam and Cantilever. In step 8.0 `_deflection_settings` re-checks every Cantilever with `free_ends` and stores the free end (`"I"` / `"J"`) in `DeflectionSettings.cantilevers`; a Cantilever without exactly one free end stops the run (the type must be corrected in step 3). A problem with the restraint table raises `SapError` in step 8.0 on purpose (a wrong answer would silently double the limit of ordinary beams). A beam hanging from another beam counts as a cantilever (the user can set it back to Beam).
* **EI:** `E · I33 · (I33 modifier of the section) · (I33 modifier of the frame)`, constant along the beam, shear deformation ignored. `E` from `Material Properties 02 - Basic Mechanical Properties`, `I33` from `Frame Section Properties 01 - General`, modifiers from `PropFrame.GetModifiers` / `FrameObj.GetModifiers` (index 5; a failed call gives 1.0). The section is the one of the **current** model.
* **Output stations:** `FrameObj.SetOutputStations(frame, 2, 0.0, 20, False, False, Objects)` before the analysis (`MyType = 2` = minimum number of segments, so at least 20); needs the model unlocked and is saved in every member file.
* **Combination expansion** (`expand_combination`): the API has no call for the type of a combination, so an Envelope is found from the results (selected alone for output, `FrameForce` of the first beam; StepType Max / Min -> opened with `RespCombo.GetCaseList`, recursively). Every non-envelope combination and load case found is selected for output, the deflection is computed for each and the **largest ratio** is kept. Rows that still have Max / Min (response spectrum, moving load, unopenable envelope) are skipped with a warning (logged once per run) and the run goes on. If **no** beam gets a usable result the run stops with `SapError("No usable deflection result ...")`. The combination should be a service (unfactored) combination (the user's responsibility).
* **Side effect:** the output selection of the model is changed (`DeselectAllCasesAndCombosForOutput`, then only the deflection combinations / cases) and kept in every member file. Design Combos are never touched.
* **Known limits:** a beam rotated about its own axis (local axis 2 not vertical) is not handled; the fixed end is taken as rigid (no moment release at the root); joint springs and constraints are not considered when testing a joint for "free"; `section_i33_modifier` is not cached; warnings are only in `app.log`.

### Step 9: generation loop

Loop `g = 1 .. genSize - 1` (iteration g builds generation g + 1). Operators in `genetic_operators.py`, mutation in `mutation.py`, column rule in `column_width_rule.py`, loop in `ga_run.step9_generations`. Stops at the start with an error when there are fewer than 3 units (free units: frozen frames are not counted).

* **9.1** loop `m = 1 .. N/2` pairs:
    * 9.1.1 / 9.1.2 **Tournament** (`tournament_parents`): `tournamentSize` different members drawn at random; the two best by `ranking_key` are the parents (ties: first drawn). A member that breaks the column rule is not penalized here.
    * 9.1.3 **Cut points** (`random_cut_points`): three different random numbers between 1 and the number of units, sorted (`c3` equal to the number of genes makes it effectively two-point; allowed).
    * 9.1.4 **Three-point crossover**: four parts, parts 2 and 4 exchanged: child 1 = `A1 B2 A3 B4`, child 2 = `B1 A2 B3 A4`; all frames of a unit come from the same parent.
    * 9.1.5 **Directed and random mutation** of each child (skipped when both percents are 0).
    * 9.1.6 **Column width / height rule**: repair of the columns of each child (only when `ctx.columnRule` is not None); after the mutations, so the repair has the last word.
    * 9.1.7 Both children are built and evaluated with `_make_member` **inside Generation-g** as members `N+1 .. 2N`.
* **9.2** (`_step9_2_next_generation`): the N best of the 2N (by `selection_key`, parents first so a parent wins a tie) are **copied** to `Generation-(g+1)` as `Gen-(g+1)-1 ... Gen-(g+1)-N`, best first; genes, fitness and `ruleViolations` carried over, nothing re-evaluated. Only the `.sdb` is copied (`copy_member_model`; the `-T` file too when it exists). Different designs are preferred (`select_survivors` with `_design_key` = sorted genes; duplicates only to fill the places). The reference model is reopened before copying (file lock). No Dominated folder. Then `_report_generation(ctx, g + 1)`.
* After the last iteration `Generation-<genSize>` holds the final population. With `genSize = 1` the loop does not run and generation 1 is only ranked by `selection_key`.
* Disk use grows with `genSize * popSize`.

### Mutation (step 9.1.5; `services/mutation.py`, `services/section_ordering.py`)

Applied to **each child** right after the crossover, on UNITS (all frames of a unit get the new section). Percents from the GA settings page (sum at most 100).

* **Strong -> weak orders** (`ctx.unitOrders`, built in step 8.0 from the sections allowed for the unit, so every step stays inside the allowed sections and the Material Type; a missing or non-numeric value counts as 0; ties: the larger longitudinal rebar area As is stronger (concrete columns), then by name). Four kinds (code constants `MAJOR`, `MINOR`, `AXIAL`, `DEFLECTION`; plus `NOT_FOUND`, a log label for a STEEL frame without detail ratios that sorts like `MAJOR`):

  | kind | meaning | sorted by |
  |---|---|---|
  | `major` | stress governs and `MMajRatio` is the largest; also every concrete frame | `Z33` |
  | `minor` | stress governs and `MMinRatio` is the largest | `Z22` |
  | `axial` | stress governs and `PRatio` is the largest | `Area` |
  | `deflection` | beam deflection governs | `I33` |
  | `not found` | all three stress ratios (`MMajRatio`, `MMinRatio`, `PRatio`) are unavailable | `Z33` |

  `not found` is a reporting value, not a new ordering criterion: it preserves the previous `Z33` fallback. If only some stress ratios are unavailable, the largest available ratio determines the kind as before.

  `step_section(ordered, current, weaker_steps)` moves along the list and stops at its ends.
* **Directed mutation, priority selection:** the quota is `round(n_units * directedMutationPercent / 100)` counted on ALL units (a unit holds free frames only, so frozen frames are not counted). The units that can be chosen are the **candidates**: those for which `plan_directed_move` gives a move (`weaker_steps(r_gov) != 0`, i.e. `r_gov < 0.5` or `> 1.0`), with a ratio and with the current section in the order list. When there are no more candidates than the quota ALL are chosen; otherwise `quota` of them at random (new choice for every child). A non-candidate is NEVER chosen by the directed mutation (it stays available to the random mutation). **One place for the rule:** `plan_directed_move` returns a `DirectedMove` (ratio, order kind, steps, new section) or `None`; both the candidate choice and the change use it and the step table is only in `weaker_steps`; never copy the condition elsewhere. `r_gov` = largest governing ratio of the unit's frames = `max(stress / DCR goal, deflection)`. The kind of the larger one at the worst frame decides the order: deflection -> `I33`; stress -> `stress_order_kind` = the largest of `MMajRatio` (Z33), `MMinRatio` (Z22), `PRatio` (Area) at the governing combination of that frame. Ties: stress over deflection; among the three Z33, then Z22, then Area.

  | r_gov | change of the whole unit |
  |---|---|
  | below 0.5 | 1 step weaker |
  | 0.5 to 1.0 | no change |
  | 1.0 to 1.2 | 1 step stronger |
  | 1.2 to 2.0 | 2 steps stronger |
  | above 2.0 | 3 steps stronger |

  Boundaries: `< 0.5` weaker, `<= 1.0` no change, `<= 1.2`, `<= 2.0`, else (the code, `weaker_steps`, is the reference). The step count depends only on `r_gov`; the kind only chooses the list. A candidate that already has the end section of its list still counts as chosen and stays unchanged (logged `unchanged (end of the order list)`); to exclude it add `if section == current: return None` to `plan_directed_move` (open decision). The deflection ratio of a cantilever has the doubled limit already applied.
* **Concrete frames:** SAP2000 gives a concrete frame only ONE `PMMRatio` and no detail design results, so it has no major / minor / axial entry. It always uses kind `major` (`Z33`), logged as `major bending` (`stress_order_kind` checks `Fitness.concreteFrames`); `not found` in the log now means a STEEL frame whose detail ratios are missing (a real gap). **Tie-break:** two sections with equal `Z33` are ordered by the area of the longitudinal rebar As (`REBAR` key of `section_ordering`): larger As = stronger. This is not always right (many bars can make up for a smaller depth) but usually is. The tie-break is part of the order, built ONCE in step 8.0 and used to the end; for steel and concrete beams As = 0 so it changes nothing. As = number of bars x area of one bar; rectangular pattern bars = `2 * (n3 + n2) - 4` (corners once), circular = number of bars (`SapClient.column_rebar`, `rebar_bar_area`).
* **Concrete column rebar set to Design (step 8.0, `ga_run._read_column_rebar`):** the run STOPS with all such sections listed together (the PMM ratio of a Design column is meaningless: no fixed As). Checked sections: concrete sections allowed for units that contain a column, plus the reference sections of the columns; concrete beams are not checked (they are always Design). The check runs even with directed mutation 0 and in a resume. The database folder is already cleared when the error appears.
* **Where `r_gov` comes from (assumption, confirmed by use):** a child has no analysis yet, so the ratios of a unit come from the **parent that gave the unit** (`crossover_swaps`).
* **Random mutation:** `round(n_units * randomMutationPercent / 100)` units chosen among those NOT chosen for the directed mutation; each gets a new random allowed section (different from the current one when possible).
* Counts are rounded half up and never exceed the number of units. The log has one summary line per child (`Step 9.1.5 - Mutation [...]: directed quota=.., candidates=.., chosen=.. (changed=..), random chosen=..`), one line per directed unit and one line with the random units.

### Column width / height rule (`services/column_width_rule.py`)

**Meaning.** A column must be at least as wide as the flange of the beams connected to it. Applied to the **COLUMN**, never to the beam; Beam and Cantilever both count as beams. Not a CV term (needs no analysis): applied by pruning (step 8.0) and repair of the children (step 9.1.6), and members that still break it are ranked last (`selection_key`). Switched by the check box of step 4.2 (default off). Custom frames are outside the rule. The connection is found from the shared joint in `frameConnectivity` (no geometric tolerance), by assumption 7 of step 1.

**Data.** `ColumnRule` (frozen): `columns`, `links` (column -> `((beam, SIDE), ...)`), `dims` (section -> `(t3, t2)`), `areas`. `read_section_dimensions` reads `t3` (depth) and `t2` (flange width); a section with a missing or non-positive value is left out and **ignored** by the rule. Concrete sections are included.

**Side of the column a beam meets** (`beam_side`, from the local axes; `SapClient.frame_local_axes` = `FrameObj.GetLocalAxes`): axis 1 goes from joint I to J of the column; with `Ang = 0` axis 2 is +X and axis 3 = axis 1 × axis 2; `Ang` rotates axes 2 and 3 about axis 1 (right-hand rule). The beam direction is the vector from the shared joint to its other end. A beam mostly along local axis 2 meets the **flange**, along axis 3 the **web**; for an oblique beam the larger component decides. A column with `Advanced = True` is not supported (`ValueError`; switch the rule off or change the axes). Links are built once in step 8.0.

**Requirement of a column** (`column_requirement`): `need_flange` = largest `t2` of its beams meeting the flange, `need_web` = largest `t2` of its beams meeting the web. A column section passes when `t2 >= need_flange` and `t3 >= need_web` (equality allowed). A beam or column section with no dimensions is ignored.

**Step 8.0, pruning** (`prune_beam_options`): a beam option whose `t2` is larger than the largest `max(t2, t3)` over ALL sections allowed for columns is removed from every beam. `max(t2, t3)` is used because a beam may meet the web (assumption; use only `t2` if the user wants it). Column options are never reduced and beam options are not reduced by anything else. With frozen frames (see "Frozen sections") the frozen columns are outside the rule: they are not in `ColumnRule.columns` / `links`, are never repaired and never count in `ruleViolations`; a frozen beam keeps its reference section in the genes, so free columns still obey its flange width; a frozen column may be narrower than its beams. The pruning list itself is not affected by frozen frames (it uses every section marked Yes for columns). A beam left with no section stops the run. The pruning comes BEFORE units, `unitChoices` and orders are built. Log: `Step 8.0 - Column width rule: ...`.

**Step 9.1.6, repair** (`repair_columns(genes, units, choices, rule)`): every unit made of columns only is checked (requirement = largest of its frames). A passing unit is untouched. A failing unit gets, among its allowed sections that pass, the first by ascending **Area** with a larger Area than the current one; if none is larger, the smallest passing one; with no passing section it stays. One pass is enough. A unit that mixes columns with other frames is not repaired. Log: `Step 9.1.6 - Column repair: g=.. m=.., units changed child1=.., child2=..`.

**Generation 1 and the resume are not repaired** (the first generation is random or comes from files; the rule holds from generation 2 on). They are only **marked** (`Individual.ruleViolations` = number of violating column frames, `count_violations`, `_mark_rule_violations`); no warning. The marks count in every ranking through `selection_key`. A member that cannot be repaired keeps its violations and is ranked behind the others.

### Seismic update (`services/seismic_update.py`)

**When.** Only with the check box **Update Seismic Loads for Each Offspring** and a `SeismicParams`. Done in `ga_run._evaluate` for EVERY evaluated member (random generation 1, resume models, children after crossover / mutation / column repair), right before the analysis. The member file `Gen-i-j.sdb` is already saved at that point.

**Steps (`update_seismic_loads`):**

1. The member is opened, unlocked and saved as `Gen-i-j-T.sdb` in the same folder (`database_folder.seismic_model_path`).
2. In the T file: the chosen **mass source** gets the load pattern `massSourcePattern` with factor 1 (existing entry -> factor 1; other patterns keep their factors; `MassFromLoads` True; **the mass source is made the default one**, an addition of Claude because the modal case uses the default mass source); **all 8 property modifiers of every concrete section and of every concrete frame with its own modifiers are set to 1** (`PropFrame.SetModifiers`, `FrameObj.SetModifiers`; concrete = `materialType` Concrete of `ctx.sections`); the **Stiffness Reduction Method** of the AISC 360-16 steel design preference is set to **No Modification** (`DesignSteel.AISC360_16.SetPreference(29, 3)`; item 29 and the values 1 = Tau-b Variable, 2 = Tau-b Fixed, 3 = No Modification were given by the user). Done only when `DesignSteel.GetCode` contains `360-16`; for another code or none it is skipped without an error (result logged once per start of the program). The T file is saved.
3. Only the modal load case, which must be named **`Modal`**, is analyzed (`Analyze.SetRunCaseFlag`), then only it is selected for output.
4. `Results.ModalParticipatingMassRatios`: **Tx** = period of the first mode whose Ux is above `modalMassRatio`; **Ty** the same with Uy. No such mode gives an error naming the largest ratio found.
5. `seismic_coefficient(T, axis, seismic)` (pure) gives C and K, with `R` = Rx or Ry:

```text
C_min = max(0.044 * Sds * Ie, 0.01)                         (ASCE 7-16 eq. 12.8-5)
        and, when S1 >= 0.6:  max(C_min, 0.5 * S1 * Ie / R)  (eq. 12.8-6)
C_max = Sd1 * Ie / (T * R)             for T <= TL           (eq. 12.8-3)
        Sd1 * TL * Ie / (R * T^2)      for T >  TL           (eq. 12.8-4)
C_cal = Sds * Ie / R                                          (eq. 12.8-2)
C     = max(min(C_max, C_cal), C_min)
K     = 1 for T <= 0.5 s,  2 for T >= 2.5 s,  0.75 + 0.5*T between   (ASCE 7-16 12.8.3; K given by Claude)
```

   The user's Excel formulas differ from the standard only at S1 = 0.6 exactly (code uses `S1 >= 0.6` for the extra minimum). The `Cu * Ta` upper limit of the period (12.8.2) is NOT applied: the modal period is used directly (as in the user's algorithm).
6. The member file is opened again (`reuse_open=False`); the patterns `seismicPatternX` and `seismicPatternY` get C and K with `AutoSeismic.SetUserCoefficient` (direction, eccentricity and height range of an existing user coefficient pattern are kept; a pattern of another kind is converted IN PLACE with a warning; **no new pattern or name is ever made**) and the member is saved. The fitness calculation then goes on.

**The T file is the mark of a finished update:** `_evaluate` skips the update when `Gen-i-j-T.sdb` exists (log `Seismic: member=..., T file exists, update skipped`). A new child has no T file. If the update fails the half-made T file is deleted before re-raising (a crash or power cut can still leave one). `copy_member_model` (step 9.2) copies the T file with the `.sdb` of a survivor. The real saving is in a **resume** (models with T files skip the update). `Generation-g` keeps the T files of all 2N members (disk use grows). `Gen-i-j-T.sdb` is not named like its folder, so `list_member_models` ignores it (not checked in `first_generation.py`).

**Decided, not built:** the T file does not record its seismic parameters; in a resume the user must give the same seismic inputs as the run that made the folder (a parameter hash was offered and declined).

**Log lines:** `Seismic: member=..., Tx=..., Ty=..., Cx=..., Kx=..., Cy=..., Ky=..., concrete sections=..., concrete frames=...`, the stiffness-reduction line (once per start) and the `T file exists` line.

### Step 10: typing of the final member

**Flow.** After the run reaches 100 % (FINISHED) Next opens the typing page (`TypingPage(ctx, best)`; Back returns to the run page).

**Page.** Four tiles (`StatTile`): *Weight*, *Mean DCR* (max with goal; green up to the goal), *Mean Deflection* ("– not used" when off), ***Weight vs generation 1*** (`weight_change` against `ctx.firstBestFitness`; the Weight tile has the same info badge as the run page when the member has rebar weight). A red line when the member still violates constraints. Then one framed group per type in the order Column, Beam, Vertical Brace, Horizontal Brace, Cantilever, Custom (`TYPING_ORDER`, colors `ROLE_COLORS`): Type, Section (only the sections used, natural order), No. of frames, **Number of types** (`TypeCountEdit`: whole number from 1 to the number of different sections of the group, arrows / Up / Down). A type with no frames shows "not used".

**Typify Sections button** (`typify.png`; press any number of times). Each press: (1) first press only: worker `_AreaLoader` opens the final member and reads the section areas (cached); (2) `typify_member` runs `typify` per type with frame lengths, areas and Material Types; the result card shows the weight increase of all frames (%) with an info badge (only when the model has concrete rebar data; `rebar_weight.TYPIFY_NOTE`: the increase is computed from the section areas only, the rebar weight is not included and changes with the new sections, analyze and design again to see it), frames changed and one tile per type; (3) Save dialog (default `<reference name>_Typified.sdb`; the reference file and the final member's file cannot be chosen); (4) worker `_ModelWriter` assigns the changed sections to the already open model and `save_model_as`; later presses assign only differences from the previous typified model; a failed save makes the next press reopen the final member. **The saved model is not analyzed again** (the page says so).

**Algorithm** (`typify`, the user's DP code, reviewed and correct): sections of a group are merged by name (lengths added), sorted by area, split by dynamic programming (O(K·n²)) into at most K contiguous ranges; every section of a range is replaced by the largest one of the range (least extra weight). Assumptions: a bigger area is an allowed replacement (not guaranteed for capacity or `I33`, hence the need for a new analysis) and weight ∝ area × length (the rebar weight is not part of it; a cost based typify is planned). **Extension by Claude:** items are sorted by (material, area) and a range may not mix materials; K smaller than the number of materials is an error. **Typify does not know the column rule** (a typified column may be narrower than the beams need; not checked). **Frozen frames** (`ctx.frozenFrames`) are not listed in the groups (`sections_by_role(..., frozen)`), are never changed and are left out of the weight figures (`typify_member(..., frozen)`); `typify` itself is unchanged, so materials are still never mixed.

### SAP2000 connection decisions (`core/sap_client.py`)

* `pythonnet` with the .NET Framework runtime (`pythonnet.load("netfx")`), loads `SAP2000v1.dll` directly (like `NET.addAssembly`). **Only SAP2000 v23 is supported** (company rule); the DLL is bundled in `src/core/vendor/sap2000_v23/` and ships in the app zip (`.gitignore` must not exclude it); the version is checked after connecting. SAP2000 itself must be installed.
* `openSapModel.m` also deletes non-`.sdb` files in the model folder; this was **deliberately not ported**. Imports are lazy, so the app starts without `pythonnet`.
* **Rule (user): all SAP2000 API calls live inside `SapClient`**, not in services or pages (`design_results.py` reads the design results only through `SapClient` methods).
* Methods: `connect`, `open_model` (+ kgf-m-C), `frame_section_names`, `load_combination_names`, `load_pattern_names`, `mass_source_names`, `read_table`, `table_keys`, `unlock_model`, `assign_frame_section`, `save_model_as`, `run_analysis`, `run_steel_design`, `run_concrete_design`, deflection (`deselect_all_for_output`, `select_combo_for_output`, `select_case_for_output`, `combo_members`, `set_output_stations`, `frame_moments`, `frame_i33_modifier`, `section_i33_modifier`), `frame_local_axes`, concrete rebar (`column_rebar` returning `ColumnRebar` with pattern, ties, cover and spacing; `rebar_bar_props` / `rebar_bar_area`; `beam_rebar` returning `BeamRebar`), `is_alive`, `reconnect`, design summary results (`steel_summary`, `concrete_column_summary`, `concrete_beam_summary`, `concrete_beam_rebar_areas`), detail design results (`design_steel_detail_values` / `_texts`), seismic (`modal_case_names`, `mass_source`, `set_mass_source`, `set_section_modifiers_unity`, `set_frame_modifiers_unity`, `steel_design_code`, `set_aisc360_16_preference`, `run_only_case`, `modal_participation`, `auto_seismic_user_coefficient`, `set_user_seismic_coefficient`; module helper `_return_code`). pythonnet returns `ref` / `out` parameters as tuples. Array arguments are built with `System.Array[...]` imported inside the methods.
* Verified on a real SAP2000 v23: connecting, opening, `PropFrame.GetNameList`, version check, full runs from the app (QThread), the steel and concrete summary reads, Envelope deflection, Pause / Resume with SAP2000 closed during a pause, seismic update, cantilever, Custom, column rule, mutation, resume.

### Open items (Auto Design)

* **Seismic update:** one open point about the "No Modification" design setting (user will do it later). Other known limits: the `Cu * Ta` period limit is not applied; `_stiffness_logged` is module state (a second run in the same session is not logged again); `STEEL_CODE_MARK = "360-16"` is a text test; the T file does not record its parameters; the modal case must be named `Modal`; `parse_float` has two optional range arguments (`maximum`, `allow_zero`) that exclude each other; no tests of `seismic_update.py`.
* **Directed mutation:** decide whether a candidate at the end of its order list should be excluded (see Mutation).
* **Frozen sections (written 2026-12-10, NOT run):** test `both` (must behave as before), `steel` and `concrete` on a mixed model (the frozen sections of the `Gen-2-*` files equal the reference; the `Step 8.0 - Frozen sections` line), a linked group with a frozen frame (warning in `app.log`), fewer than 3 free units (error), a resume whose models differ in the frozen sections (warning), typify with a frozen material (not listed, not changed). Open: frozen frames count in CV (a frozen frame above the DCR goal makes every member infeasible, and no message shows it); the weight tiles show the whole model (a tile for the free part only is possible); the per-frame Frozen flag (see "Frozen sections"); a hint about `app.log` in the release notes; the `typing_page.py` change needs a check on a real Typify press.
* **Concrete directed mutation (written 2026-12-09, NOT run):** the signatures of `PropFrame.GetRebarColumn` (15 outputs, `ToBeDesigned` at index 14) and `PropRebar.GetProp` were written from memory: extract them from the DLL; a bar-area failure only logs a warning (As = 0), a wrong `GetRebarColumn` signature breaks the Design check. Test with a column section set to Design (the run must stop) and check the bar count of a real rectangular and circular section. The `ERROR_RATIO` of 1.5 gives two steps (usually in a rational DCR goal).
* **Rebar weight (written, first run without warnings in `app.log`):** the signatures of `PropFrame.GetRebarBeam` (9 values) and of the 14 arrays of `GetSummaryResultsBeam` (`Location` index 3, `TTArea` 13) were written from memory; a wrong shape would raise `Unexpected result`, but a wrong index would still pass, so the VALUES must be checked: hand calculation of one column and one beam against `Fitness: ... (SAP=.., rebar=..)`; `Location` must be the distance from end I in m; the meaning of `Av/s` (all legs) and `At/s` (one leg, `TORSION_STIRRUP_FACTOR`) in the design details of SAP2000; the direction of `Number2DirTieBars` / `Number3DirTieBars`; the side cover of beams taken equal to the top / bottom cover. Next: cost (price per kg of every material and of the rebar, SAP2000 weight by material, a cost based typify). The weight of the concrete is not scaled yet.
* **Step 10:** the step after the typing page is not described yet. Ideas: analyze and design the typified model again and report new ratios and weight; show the new section of every old section; make typify respect the column rule.
* **Drift constraint** (global; needs the drift joint and the output combos; `generalCoefficient` is its weight) is the next constraint in the user's plan.
* **Possible follow-ups, only if the user asks:** show deflection warnings on the run page; cache of section modifiers; show CV on the run page; setting for the cantilever factor; moment release at the root; undo for the types / links pages; an earlier check of the common section of a linked group; show the number of rule violators on the run page; repair mixed units; check genes of resumed models against allowed sections; inline error for the database folder on the GA settings page.
* **Declined, do not build unless asked again:** smart grouping of sections, remembering the last choice per section name, saved templates, a warning when a role has no section, a "new version is ready" notice while the app is open, a `Dominated` folder, repair of generation 1 / resume, limiting beam options beyond the step 8.0 pruning, a hash of the seismic parameters.
* **Unrun numbers:** review `app.log` of real runs (`Steel:`, `Deflection:`, `Fitness Gen-...`); a model with no selected design combos and a concrete model with deflection were not tried.

## SLD to SAP (current state)

Converts the piping SLD (CSV files written by `SLD2SAP.lsp` from the AutoCAD layer `TAGGED_LOADS`) into two SAP2000 import tables: joints (point loads, circles) and distributed frame loads (rectangles). Port of the user's MATLAB tool `SLD2SAP.m` (v1.4). The full algorithm, file formats, token table, error codes and verified differences from MATLAB are in `docs/sld_to_sap_algorithm.md`; this section only describes the code.

* **Inputs** (`ui/page.py`): `z0` (m, default 0), tolerance (mm, 10), end tolerance (mm, 5), EQ.Z coefficient (**default 1**, also `SldParams.eqz_coef`), friction coefficient (0.15); CSV files or folders; the SAP2000 Excel export (sheets `Connectivity - Frame` and `Joint Coordinates`). The output folder is asked when **Convert** is pressed; existing output files are overwritten without asking. `LISP` is not changed.
* **Downloads:** "Download LISP" saves `assets/SLD2SAP.lsp`; "Open Rules" opens `assets/Rules of SLD2SAP.pdf` from a temp copy (so a PDF viewer never locks a file in the app folder).
* **All problems are shown together, automatically.** Any input change re-runs the whole check in a background worker (debounced 350 ms; a version counter drops old results; loading overlay only if slow). Without a valid Excel file only `check_structure` (CSV files, S codes) runs; with it `convert` adds the M codes. The Excel file is cached by (path, mtime, size).
* **All or nothing:** `Convert` is enabled only without errors; `write_outputs` refuses to write when there are errors. Warnings (W01: two points with the same coordinates) do not block.
* **Issue table:** sorted by file, errors before warnings, then `Index`. Double-click copies the CAD coordinates (mm).
* **Outputs:** `SAP2000 Joint Coordinates.xlsx` (sheet `Joint Coordinates`) and `SAP2000 Distributed Loads.xlsx` (sheet `Frame Loads - Distributed`), written from row 4 into the workbooks in `templates/`. Headers are fixed SAP strings. `relDist` / `absDist` are not rounded (bit-for-bit comparison with MATLAB is the goal). Frame names are numbers only when canonical integers (`9`, not `007`).
* **Differences from MATLAB (on purpose, all in the guide):** correct "load inside the frame" test for reversed frames, `endTolerance` at the beam ends with distances clamped to `[0, Length]`, point names unique over all files (S10, case-insensitive), `LS` / `LT` duplicates checked in plans, non-numeric value after `=` (S14), text that is only a number (S15), negative load (S18), `V=` / `FV=` twice (S11), non-numeric `Index` (S17), CSV with no data rows (S01), non-positive `Length` (M06), non-numeric joint coordinates (M07), halves rounded away from zero (`round_mm`). With an unusable Connectivity file (M03/M04) no frame matching runs (no flood of M01). `check_structure` takes `z0`.
* **Not implemented:** warning W02, non-axis-aligned plan rectangles, graphical preview (declined), direct import into SAP2000 (later phase).

### Open items (SLD to SAP)

* The UI was run only at the 1.1.5 start-up; the issue table and conversion on real data were not reviewed with the user.
* Tests use the guide's worked examples; the comparison with the real MATLAB run (second sample set, guide section 9.14: 5 joints, 116 load records) is not done: sample files and the two MATLAB outputs are needed. A small complete sample set for the missing cases (reversed frame, `HT` / `LT`, point load in a plan with a height value, `FV=`) is needed (guide section 14).
* Run `tests/sld_to_sap/test_sld_to_sap.py` with real pytest (installed in the dev runtime) and update expectations changed by the S17 / S18 / M06 / M07 checks and `eqz_coef = 1` (give `eqz_coef` explicitly in tests).

### Open items (release system)

* The launcher's update flow (1.0.0) was tested with a fake server on Linux; on the user's PC only installation and first start were seen. A real update (1.1.5 -> next) and a runtime update (new library) are not tried yet.
* Not run: the update question of launcher 1.1.0 (`ask_user` / `ask_update` / `UpdatePromptDialog`, stdout protocol, closing the "Updating…" window, message-box fallback) and the mandatory mode; `tests/bootstrap/test_launcher.py` passed with a minimal stand-in runner. Check the look of both windows, `Later` / `Exit` / `Update now`, the busy bar, the window really closing when the new app starts, no Python icon in the taskbar.
* The "What's new" window was never seen on a display (rounded corners, notes height, dragging).
* The shortcut icon needs a new Setup build to be checked.

## Rules

* The shell (`src/ui/`) never contains plugin-specific logic; a plugin never controls the shell. Plugin UI lives in `plugins/<name>/ui/`, business logic in `plugins/<name>/services/` (no Qt). Shared code (like the SAP connection) lives in `src/core/`.
* Do not remove or rename `main()`, `ping_app()` and `ask_update()` without updating the launcher contract (`ping_app()` is the post-update self-check and must work without a display). Changes to `docs/contract.md` or `launcher.py` break installed copies and need a new Setup (and a higher `BOOTSTRAP_VERSION` / `min_bootstrap_version`).
* The version number lives in `src/version.py` only (plus `pyproject.toml`, checked by `build.py`). It is always the value in the project files unless the user says otherwise. Every release gets an entry in `src/release_notes.json` (users) and in the change log below (developers). Dates already written in the change log are never changed.
* Create planned files only when implemented. Always use the project runtime (`python` / `py` may not exist globally).
* Tests of a plugin live in `tests/<plugin name>/`, shell services in `tests/core/`, launcher in `tests/bootstrap/`. The user prefers to test Auto Design in the app himself: do not write new tests unless he asks.
* **Working with Claude:** after changing code, state which file changed and its exact folder. If a needed project file is not among the references (for example `home_page.py`, `main_window.py`, `widgets.py`, `registry.py`), say so before guessing. Say clearly what was written but not run. When the user asks for the README to be updated, deliver the updated `README.md` itself under its own name. Never use Persian in code comments or docstrings. Do not update the README until the user says so. Project files in the references may be older than the chat (changes are given as patches the user applies); the README describes the code AFTER the patches.
* **Log format (user):** `Step <n> - <Topic>: key=value, ...` (`:` + space, `, ` between items, `=` between key and value, no final period). Other lines use `<Scope>: key=value, ...`. A new run starts with the framed `NEW RUN` block and ends with `Run - Finished`.
* **Warnings (user):** every `logger.warning` goes only to `app.log`; the run page status log shows progress lines and the final error, never warnings. Do not add warnings to the status log; the user is told to read the logs (a hint in the release notes is planned).
* **DCR means the stress ratio** everywhere it is shown; the governing ratio is only used inside `fitness_calculator` for CV and in the directed mutation.
* **Auto Design rules:** the GA only talks to the SAP model through small functions (`fitness_calculator`, `SapClient` methods) so the engine can be replaced later; every evaluation should end up stored (`core/storage.py` is a stub); the reference file is never modified or saved; the Design Combos of the user's file are never changed; the directed mutation always stays inside the sections allowed for the unit; **the column rule only changes COLUMN sections** (never beam options beyond the step 8.0 pruning); **the database folder is cleared at the start of every run, so the first generation folder and the reference file must never be inside it**; **a cantilever's deflection is measured from its fixed end with a doubled limit**; **a cantilever is a frame type of its own, decided once in step 3, using the Beam/Cantilever column**; **generation 1 is never repaired by the column rule but its `ruleViolations` count in every ranking through `selection_key`**; **directed mutation candidates are only units that `weaker_steps` would move, the rule exists only in `mutation.plan_directed_move`, the quota stays a percent of ALL units**; **Custom is role `custom`, last in every list, only set by the user, own column `allowedForCustom`, not in the deflection constraint or the column rule, typified like any other role**; **seismic update: only the `Gen-i-j-T.sdb` gets the changed mass source, modifiers and design preference; the member file only gets C and K; seismic patterns are never created or renamed; the T file marks a finished update (a failed update deletes it); the update runs before the fitness calculation, never after**; **rebar weight (W = SAP2000 weight + rebar weight): net weight only, fixed density 7850 kg/m3, the kind of a concrete section (column / beam) comes from its definition in SAP2000 and never from the frame role, typify stays area based and does not use it**; **frozen sections: frozen frames (the Material Type that is not optimized) have no gene, their genes are always the reference sections (`_complete_genes`), they are still analyzed, designed and weighed, and a freeze is never expressed through the frame role or Is Allowed**.

## Development

* Windows, VSCode, project Python: `D:\Python Library\StructureLab\runtime\python\python.exe`.
* Run (or F5 with the "Structure Lab" launch config, module `src`): `.\runtime\python\python.exe -m src` (works because the dev `python312._pth` contains `..\..`; do not copy it into a release). F5 with debugpy once crashed the run page (`QBackingStore::endPaint() called with active painter`); solved by the debug settings: in `.vscode/launch.json` use `"justMyCode": true` and `"subProcess": false`, untick "Raised Exceptions" and "Uncaught Exceptions" in the Breakpoints panel and remove forgotten breakpoints. `Ctrl+F5` avoids the problem. Native crash stack: `.\runtime\python\python.exe -X faulthandler -m src`.
* Install deps: `.\runtime\python\python.exe -m pip install -r .\runtime\requirements.txt`
* Dev tools (dev runtime only; in `DEV_ONLY` of `build.py`, never in `runtime/requirements.txt`): `.\runtime\python\python.exe -m pip install pytest pytest-qt ruff` (behind the company proxy add `--proxy http://kerio:3128`).
* Tests / lint: `.\runtime\python\python.exe -m pytest` (or one folder, e.g. `tests\sld_to_sap`) and `.\runtime\python\python.exe -m ruff check .`
* "What's new" window without a release: write `{"last_seen_version": "1.1.5"}` into `user_state.json` in the data folder and start the app.
* Update window alone: call `ask_update(<request.json>)` from `src.__main__` with `{"current": "1.1.5", "new": "1.2.1", "mandatory": false, "notes": [...]}`.
* Auto Design logs go to `app.log` (format in Rules; a failed run also shows its message on the run page). The directed mutation logs every unit it chose, the random mutation the units it changed. The code is the reference for exact texts.
* Release: see "Release and update system" (`tools\build.py`, `tools\publish.py`; Inno Setup 6/7 only on the build PC, e.g. `C:\Users\b.sarkheil\AppData\Local\Programs\Inno Setup 7\ISCC.exe`).

## Status

* **Done:** project structure, embedded runtime, VSCode debugging, shell, plugin registry, release system, About page, loading overlay; **Auto Design** wizard steps 1 to 4.3 and GA steps 5 to 10 with everything listed under "Auto Design" (all confirmed working by the user on real SAP2000 runs, including Pause / Resume, seismic update, Cantilever, Custom, column rule, mutation with three orders and priority, resume, Excel import / export of sections, frame types and linked frames); SLD to SAP (complete algorithm, tested on the guide's examples; single-page UI with automatic checks).
* **Versions:** 1.1.5 was the first release; 1.1.6 is published (release notes window, update question with mandatory mode needing a new Setup, SLD to SAP check changes); `version.py` shows 1.2.1 (Auto Design development, not released yet).
* **Open:** see "Open items" of each tool, "Known technical issues" and "Next steps".

## Known technical issues

* `ui/ga_settings_page.py`: `set_fixed_population` ends with a stray `return str(Path(...))` (left over from `_default_folder`); `QColor, QIcon, QPixmap` are imported twice from `PySide6.QtGui` (merge with the `QRegion` import).
* Duplicated code: `ElidedLabel` (`ui/page.py`, `ui/run_page.py`, different behaviour), `GREEN` (`page.py`, `run_page.py`, `roles_page.py`) and `_trimmed_pixmap` (`ga_settings_page.py`, `typing_page.py`); move to `src/ui/widgets.py` or `src/ui/theme.py`. The three Excel services repeat the same helpers (`_openpyxl`, text conversion, header search, export styling); a shared module could hold them.
* `links_page.py`: the status line is rich text and the file name is not HTML-escaped (`roles_page.py` does it); the `pathlib` and `links_excel` imports sit after the `src.ui.widgets` import.
* `services/column_width_rule.py` imports `BEAM, CANTILEVER, COLUMN` from `population` twice.
* `ga_run.py`: `TOTAL_STEPS`, `FIRST_RUN_STEP` and the variables `total` / `done` in `run_ga` are unused; remove. `referenceFitness` is read by no page; `population.random_genes` is unused; commented `penalizeLevel` lines in `ga_settings_page.py` can go.
* `TitleBar`: `self.window` shadows `QWidget.window()`; dragging should use `startSystemMove()`; no edge resizing.
* `HomePage` has a fixed `plugin_order` list (plugin-specific knowledge in the shell); it should follow the registry order.
* Dead QSS rules in `ui/theme.py`: `QLabel#aboutName`, `QFrame#aboutCard:pressed`.
* `plugins/` uses absolute `src.` imports while `ui/` uses relative ones (both work); unify.
* `auto_design/ui/ga_settings_page.py` and `page.py` import `folder_icon` from `plugins/sld_to_sap/ui/icons.py` (plugin importing a plugin); move the icon to `src/ui/`.
* Dependencies are listed in both `pyproject.toml` and `runtime/requirements.txt`; a separate dev requirements file would be cleaner. Check `pythonnet` in `pyproject.toml`.
* The sidebar and Home use PNG icons; the only text-glyph fallback left is `◈` in `TitleBar` when `logo4.ico` is missing.
* Closing the app does not stop the loader threads of steps 2, 3, 4.1, 4.2, the run worker (a paused run sleeps on its event; `closeEvent` could call `monitor.cancel()`) or the step 10 workers.
* Tests: `test_genetic_operators.py` must be updated to the `rank` key (and the units signature if changed); `test_fitness.py` and `test_classify_frame.py` must be reviewed against the current code. No tests yet for `mutation.py`, `section_ordering.py`, `crossover_swaps`, `first_generation.py`, `links_excel.py`, `roles_excel.py`, `column_width_rule.py`, `seismic_update.py`, `deflection.py` (pure and easy: simply supported uniform load `5 w L^4 / (384 EI)`, cantilever `w L^4 / (8 EI)`), `gene_groups.py`, steps 5 to 8 and step 10.
* Stale docstrings: `params.py` says `AutoDesignParams` is "step 4.2" (it is 4.3); `fitness.py` does not mention `selection_key`; `genetic_operators.py` does not mention `crossover_swaps` and names the mutation 9.1.4 in places; `ga_run.py` does not mention the resume or the column rule; `deflection.py` still says the deflection is always relative to the chord; `design_results.py` mentions `ELEMENT_CONSTRAINTS` (removed); `links_page.py`, `roles_page.py`, `roles_excel.py` and `typing_page.py` (groups) should mention the Excel buttons / Cantilever / Custom as appropriate; `core/sap_client.py` docstring's list of bindings worth verifying is out of date.
* `GAContext.units` is built in step 8; the typing page does not use it (not needed).
* Chart x-axis labels start at 1 and add `step` (1, 6, 11 ...), not round numbers.
* Linked frames: the common-section check happens only when the run starts. Column rule: a mixed unit is never repaired; `_apply_column_rule` reads section areas a second time when frames are linked; the rule is not checked on the sections or linked frames pages.
* Resume: genes of loaded models are not checked against allowed sections; the field error of step 1 is short on purpose (the reason is in the error line under the card); the database-folder check is only a message box.
* Cantilever: the typing page shows it as its own group, a Cantilever is not shown separately in the run page deflection chart (it is a Beam with the doubled limit); a Cantilever set by hand cannot be checked on step 3 (checked at step 8.0); `CANTILEVER_LIMIT_FACTOR` is a constant, not a setting.
* SLD to SAP runs its checks in a background worker; re-check on a large model.
* A mandatory update is decided by the newest version on the server only.

## Next steps

1. **Auto Design:** test the frozen sections (see Open items); the user explains the step after the typing page; the "No Modification" design setting of the seismic update; then the drift constraint. Also: check the rebar weight against a hand calculation (Open items), then the cost.
2. Clean up the small issues of "Known technical issues" (stray `return`, duplicate imports, duplicated helpers, stale docstrings).
3. Update `tests/auto_design/test_genetic_operators.py` to the `rank` key and review `test_fitness.py` / `test_classify_frame.py` when the user sends the files.
4. Look at the two new windows (What's new, Update available; both modes) and fix whatever the display shows.
5. Build a new Setup (launcher 1.1.0, `min_bootstrap_version` 1.1.0) with `build.py --installer`, install it on the user's PC, then release the next version with `build.py` + `publish.py` (entry in `src/release_notes.json` first) and check on a user PC that the question appears and the update works (`logs\launcher.log`). Try a mandatory release (`--mandatory`) and a runtime change (new library). The duplicate `openpyxl` line of `runtime/requirements.txt` was removed, so the next `build.py` makes a new runtime zip and users download it once.
6. Check the Start Menu / taskbar icon of the new Setup.
7. SLD to SAP: run the tests with real pytest; supply the second sample set and the small complete sample set (see Open items).
8. At the end of the Auto Design work: write the complete document of the implemented algorithm (`docs/`), then shorten the algorithm sections of this README.

## Change log
* [1.2.1] - (2026-11-??):
    - Auto Design development resumed: `AUTO_DESIGN_ENABLED = True`; wizard steps 1 to 2 and GA settings (`ui/page.py`, `ui/sections_page.py`, `ui/ga_settings_page.py`, `ui/fields.py`); SAP2000 connection confirmed on real v23
    - (2026-10-28) `updateSeismicLoads` and `modelsFolder` in GA settings; Simulate Evolution button; run page, `run_monitor.py`, worker thread in `wizard.py`; GA steps 5 to 7 (`ga_run.py`, `section_materials.py`, `frame_assignments.py`, `model_geometry.py`, `sap_tables.py`)
    - (2026-11-01) GA step 8 (`population.py`, `fitness.py` stub); database folder cleared at the start of every run (`database_folder.py`, warning dialog); `SapClient.unlock_model`, `assign_frame_section`, `save_model_as`
    - (2026-11-02) GA step 9 (`genetic_operators.py`, `step9_generations`, `_make_member`); `tournamentSize` rule; no Dominated folder
    - (2026-11-03) frame types page (step 3) and `classify_frames`; fitness with W and CV (`fitness.py`, `design_results.py`); feasibility ranking (`rank` key); `SapClient` analysis / design calls, kgf-m-C; generation reports for the run page; first full run on real SAP2000
    - (2026-11-04) real member-based progress; generation numbering (`genSize` = number of generations); `penalizeLevel` removed; run button and Cancel button icons; step 1 look (assumptions card, green selected state); step 10 typing page, `typify_sections.py`, `typing_summary.py`, `section_areas.py`, final-member card
    - (2026-11-09) constraint settings page (user's work) and `ConstraintParams`; beam deflection constraint (`deflection.py`, Envelope expansion, GetModifiers instead of a table); DCR / Deflection chart, tiles and chips on the run and typing pages
    - (2026-11-10) linked frames (`links_page.py`, `gene_groups.py`, units in steps 8 and 9) and applied DCR goal / coefficients (user's work, found in the code); README brought in line
    - (2026-11-11) directed and random mutation (`mutation.py`, `section_ordering.py`, `crossover_swaps`, per-frame ratios in `Fitness`, two mutation fields)
    - (2026-11-15) Excel import / export of linked frames (`links_excel.py`); fix: buttons re-evaluated after a filter change
    - (2026-11-16) major / minor flexure ratios (user's work); mutation with three orders Z33 / Z22 / Area (`PRatio` added); resume from a first generation folder (`first_generation.py`, step 1 second card, `step8_resume_population`, `check_folder_usable` with the folder)
    - (2026-11-17) column width / height rule (`column_width_rule.py`, step 8.0 pruning, step 9.1.6 repair, `selection_key`, `ruleViolations`, `frame_local_axes`, check box in step 4.2); sub-steps of 9.1 renumbered; README layout compared with `StructureLab_Tree.txt`
    - (2026-11-18) README brought in line with the column rule and the resume (written in chat, applied by the user)
    - (2026-11-21) Excel import / export of frame types (`roles_excel.py`); resume chart diagnostics, minimum chart span, two-decimal change tile
    - (2026-11-22) cantilever beams in the deflection constraint (fixed-end integration, doubled limit)
    - (2026-11-25) resume: `firstBestFitness` by `selection_key`
    - (2026-12-03) Cantilever as a frame type of its own (found in step 3, own color, Beam/Cantilever column renamed in step 2 with old files still accepted); `runtime/requirements.txt` duplicate `openpyxl` removed; logs unified (`NEW RUN` block, `Run - Finished`); Pause / Resume (`run_monitor.py`, `is_alive`, `reconnect`, pause points, run page states)
    - (2026-12-04) seismic update of every member (`seismic_update.py`, seismic area in step 4.2, `SeismicParams`, `-T` file, new `SapClient` methods, `_evaluate`, T file copied in step 9.2)
    - (2026-12-05) Custom as a sixth frame type (own Is Allowed column, optional in old Excel files); seismic area look (`QGroupBox`, two fields per row); fix: `SapClient.load_combination_names` restored, duplicate `load_pattern_names` removed
    - (2026-12-06) directed mutation with priority (`plan_directed_move`, candidates only; quota stays a percent of all units)
    - (2026-12-09) concrete elements in the directed mutation: `ERROR_RATIO` 1.5 -> 1.2 (one step stronger); order kind `STRESS` renamed `MAJOR` (value `major bending` unchanged); concrete frames use `major` and are logged as `major bending` (`not found` only for steel; `Fitness.concreteFrames`, `read_design_ratios`); tie-break of equal Z33 by rebar area As (`section_ordering.read_column_rebar`, `REBAR`); step 8.0 stops when a concrete column section has its rebar set to Design (`ga_run._read_column_rebar`); `SapClient.column_rebar` / `rebar_bar_area`, `ColumnRebar`
    - (2026-12-09) design result calls moved into `SapClient` (`steel_summary`, `concrete_column_summary`, `concrete_beam_summary`); `design_results.py` no longer touches `client.model` / `client.api` and its `_unpack` helper is removed
    - (2026-12-09) rebar weight added to W (`rebar_weight.py`, `Fitness.sapWeight` / `rebarWeight` / `rebarWeights`, beam rebar from `GetSummaryResultsBeam` with the maximum in each third, column rebar and ties from the section definition, new `SapClient` rebar methods, `InfoBadge` on the run and typing pages)
    - (2026-12-10) frozen sections: combo box **Sections to Optimize** in step 4.2 (`ConstraintParams.optimizeMaterial`, `OPTIMIZE_*` in `params.py`, `ui/constraint_settings_page.py`, log line in `ui/wizard.py`); `population.frozen_frames`; `GAContext.frozenFrames`, `_complete_genes`, units / options / column rule built from the free frames only (`ga_run.py`: `_prepare_dna`, `_apply_column_rule`, steps 8, 8 resume and 9); typify and the typing page skip frozen frames (`typify_sections.py`, `typing_summary.py`, `ui/typing_page.py`)

* [1.1.6] - (2026-10-27):
    - version 1.1.6; `docs/sld_to_sap_algorithm.md` carries the app version; SLD to SAP: `eqz_coef` default 1.0, new checks (S17, S18, case-insensitive S10, M06, M07, M01 suppression, canonical frame names, `check_structure(z0)`), guide updated to match the code
    - release notes window (`core/release_notes.py`, `ui/sheet_dialog.py`, `ui/release_notes_dialog.py`, `show_release_notes_if_needed`)
    - update question (`ui/update_dialogs.py`, `ask_update()`, launcher 1.1.0 with stdout protocol and message-box fallback, `--mandatory` in `build.py`, `release_notes` in `latest.json`, `min_bootstrap_version` 1.1.0, `docs/contract.md` updated; needs a new Setup); window polish
    - tests: `tests/core/test_release_notes.py`, `tests/bootstrap/test_launcher.py`

* [1.1.5] - (2026-10-24):
    - SLD to SAP plugin: services, single-page UI with automatic collected checks, background worker, loading overlay, tests; version number refers to `SLD2SAP.m` v1.4
    - About page
    - release system: installer, launcher with auto-update from the server share (fail-open, sha256, self-check with rollback, lock file, local logs), `tools/build.py`, `tools/publish.py`, `docs/contract.md`; `core/paths.py` `APP_NAME = "Structure Lab"`; `setup_logging()` at the start of `main()`; `server_sim/` removed

* [1.0.0] - (2026-10-20):
    - initial shell (PySide6, embedded Python 3.12.10, dark theme, title bar, sidebar), plugin architecture and registry, lazy page switching, `PlaceholderPlugin`, theme tokens, hero banner, tool cards
    - Auto Design steps 1 and 2: GA form, allowed-sections table with SAP2000 loaded in a worker thread (`core/sap_client.py`, bundled v23 DLL, version check), `AutoDesignWizard`, filter / Set Yes-No / Undo-Redo, Excel import / export of sections (`openpyxl`), brace split in two (horizontal / vertical)
