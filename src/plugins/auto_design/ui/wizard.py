"""Auto Design wizard: the container that moves between the plugin's pages."""
from __future__ import annotations

import logging

from PySide6.QtWidgets import QMessageBox, QStackedWidget, QWidget
from PySide6.QtCore import QThread, Signal

from src.plugins.auto_design.params import (
    AutoDesignParams,
    ConstraintParams,
    SectionPermission,
)
from src.plugins.auto_design.ui.constraint_settings_page import ConstraintSettingsPage
from src.plugins.auto_design.ui.ga_settings_page import GASettingsPage
from src.plugins.auto_design.ui.links_page import FrameLinksPage
from src.plugins.auto_design.ui.page import AutoDesignPage
from src.plugins.auto_design.ui.roles_page import FrameRolesPage
from src.plugins.auto_design.ui.run_page import (
    CANCELLED,
    FAILED,
    FINISHED,
    RunPage,
)
from src.plugins.auto_design.ui.sections_page import SectionsPage
from src.plugins.auto_design.services.fitness import is_feasible
from src.plugins.auto_design.services.typing_summary import best_individual
from src.plugins.auto_design.ui.typing_page import TypingPage

from src.plugins.auto_design.services.ga_run import GAContext, run_ga
from src.plugins.auto_design.services.population import ROLE_LABELS, ROLES
from src.plugins.auto_design.services.run_monitor import RunCancelled
from src.plugins.auto_design.services.first_generation import list_member_models
from src.plugins.auto_design.services.database_folder import (
    check_folder_usable,
    describe_folder,
)

logger = logging.getLogger(__name__)

class _RunWorker(QThread):
    """Runs the GA steps off the UI thread and forwards what the run
    reports (status lines, progress, generation numbers) as signals."""

    status = Signal(str)
    progress = Signal(float)
    generation = Signal(object)  # GenerationStats
    succeeded = Signal(object)  # GAContext
    failed = Signal(str)
    cancelled = Signal()
    paused = Signal()  # the run reached a safe point and sleeps

    def __init__(self, context: GAContext, parent: QWidget | None = None):
        super().__init__(parent)
        self._context = context

        monitor = context.monitor
        monitor.on_status = self.status.emit
        monitor.on_progress = self.progress.emit
        monitor.on_generation = self.generation.emit
        monitor.on_paused = self.paused.emit

    def run(self) -> None:
        try:
            run_ga(self._context)
        except RunCancelled:
            logger.info("The GA run was cancelled by the user")
            self.cancelled.emit()
            return
        except Exception as exc:
            logger.exception("The GA run failed")
            self.failed.emit(str(exc) or exc.__class__.__name__)
            return

        self.succeeded.emit(self._context)

class AutoDesignWizard(QStackedWidget):
    """Step 1: SAP2000 file  ->  Step 2: allowed sections  ->  Step 3: frame types
    ->  Step 4.1: linked frames  ->  Step 4.2: constraint settings  ->  Step 4.3: GA settings
    ->  run page (live progress; Cancel, then Back to the settings)  ->  step 10: typing page."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)

        self.setObjectName("page")

        # Collected data
        self.sap_path: str | None = None
        self.first_generation_folder: str = ""  # resume: folder of an existing first generation ("" = none)
        self.sections: list[SectionPermission] | None = None
        self.frame_roles: dict[str, str] | None = None  # frame -> role, from the Frame types page
        self.frame_links: list[tuple[str, ...]] | None = None  # groups of linked frames (step 4.1), [] = none
        self.constraints: ConstraintParams | None = None  # from the Constraint settings page (4.2)
        self.params: AutoDesignParams | None = None  # from the GA settings page (4.3)
        self.sap = None  # SapClient, set once step 2 has loaded the model

        self.context: GAContext | None = None  # result of the last finished run
        self._run_context: GAContext | None = None  # the run in progress
        self._run_worker: _RunWorker | None = None

        self._sections_page: SectionsPage | None = None
        self._roles_page: FrameRolesPage | None = None
        self._links_page: FrameLinksPage | None = None
        self._constraints_page: ConstraintSettingsPage | None = None
        self._ga_page: GASettingsPage | None = None
        self._run_page: RunPage | None = None
        self._typing_page: TypingPage | None = None

        self.file_page = AutoDesignPage()
        self.file_page.next_requested.connect(self._show_sections)
        self.addWidget(self.file_page)

    # -----------------------------------------------------------------
    # Step 1 -> 2
    # -----------------------------------------------------------------

    def _show_sections(self, sap_path: str, first_generation_folder: str = "") -> None:
        # A different reference file or first generation folder makes the
        # result of the last run invalid (Next on the GA settings page).
        if (
            sap_path != self.sap_path
            or first_generation_folder != self.first_generation_folder
        ):
            self._discard_result()
        self.sap_path = sap_path
        self.first_generation_folder = first_generation_folder
        logger.info(
            "Step 1 - Reference model: file=%s, first generation folder=%s",
            sap_path, first_generation_folder or "(none)",
        )
        page = self._sections_page

        # Going back and forth with the same file keeps the loaded model
        # and the user's choices; a different file starts over.
        if page is None or page.sap_path != sap_path:
            if page is not None:
                self.removeWidget(page)
                page.deleteLater()

            self.sections = None
            self.sap = None
            self._drop_roles_page()  # the frame types belong to the old file
            self._drop_links_page()  # so do the linked frames
            self._drop_constraints_page()  # so do the load combinations

            page = SectionsPage(sap_path)
            page.back_requested.connect(lambda: self.setCurrentWidget(self.file_page))
            page.next_requested.connect(self._on_sections_accepted)

            self._sections_page = page
            self.addWidget(page)
            self.setCurrentWidget(page)
            page.start_loading()
            return

        self.setCurrentWidget(page)

    def _drop_roles_page(self) -> None:
        if self._roles_page is not None:
            self.removeWidget(self._roles_page)
            self._roles_page.deleteLater()
            self._roles_page = None

        self.frame_roles = None

    def _drop_links_page(self) -> None:
        if self._links_page is not None:
            self.removeWidget(self._links_page)
            self._links_page.deleteLater()
            self._links_page = None

        self.frame_links = None

    def _drop_constraints_page(self) -> None:
        if self._constraints_page is not None:
            self.removeWidget(self._constraints_page)
            self._constraints_page.deleteLater()
            self._constraints_page = None

        self.constraints = None

    # -----------------------------------------------------------------
    # Step 2 -> 3 (frame types)
    # -----------------------------------------------------------------

    def _on_sections_accepted(self, sections: list[SectionPermission]) -> None:
        self.sections = sections
        self.sap = self._sections_page.client if self._sections_page else None

        logger.info(
            "Step 2 - Allowed sections: total=%d, column=%d, beam=%d, "
            "horizontal brace=%d, vertical brace=%d, custom=%d",
            len(sections),
            sum(s.allowedForColumn for s in sections),
            sum(s.allowedForBeam for s in sections),
            sum(s.allowedForHorizontalBrace for s in sections),
            sum(s.allowedForVerticalBrace for s in sections),
            sum(s.allowedForCustom for s in sections),
        )

        self._show_roles()

    def _show_roles(self) -> None:
        # Created once per reference file, so the types the user edited
        # survive Back / Next. The frame types do not depend on the sections.
        if self._roles_page is None:
            if self.sap is None or not self.sap_path:
                logger.error("Cannot show the Frame types page: no SAP2000 connection")
                return

            page = FrameRolesPage(self.sap_path, self.sap)
            page.back_requested.connect(self._back_to_sections)
            page.next_requested.connect(self._on_roles_accepted)

            self._roles_page = page
            self.addWidget(page)
            self.setCurrentWidget(page)
            page.start_loading()
            return

        self.setCurrentWidget(self._roles_page)

    def _back_to_sections(self) -> None:
        if self._sections_page is not None:
            self.setCurrentWidget(self._sections_page)

    # -----------------------------------------------------------------
    # Step 3 -> 4.1 (linked frames)
    # -----------------------------------------------------------------

    def _on_roles_accepted(self, roles: dict[str, str]) -> None:
        self.frame_roles = dict(roles)

        logger.info(
            "Step 3 - Frame types: frames=%d, %s",
            len(roles),
            ", ".join(
                f"{ROLE_LABELS[role].lower()}={sum(r == role for r in roles.values())}"
                for role in ROLES
            ),
        )

        self._show_links()

    def _show_links(self) -> None:
        # Created once per reference file, so the groups made by the user
        # survive Back / Next. The types shown in its table are refreshed
        # every time (the user may have edited them on the previous page).
        if self.frame_roles is None:
            logger.error("Cannot show the Linked frames page: no frame types")
            return

        if self._links_page is None:
            if self.sap is None or not self.sap_path:
                logger.error("Cannot show the Linked frames page: no SAP2000 connection")
                return

            page = FrameLinksPage(self.sap_path, self.sap)
            page.set_roles(self.frame_roles)
            page.back_requested.connect(self._back_to_roles)
            page.next_requested.connect(self._on_links_accepted)

            self._links_page = page
            self.addWidget(page)
            self.setCurrentWidget(page)
            page.start_loading()
            return

        self._links_page.set_roles(self.frame_roles)
        self.setCurrentWidget(self._links_page)

    def _back_to_roles(self) -> None:
        if self._roles_page is not None:
            self.setCurrentWidget(self._roles_page)

    # -----------------------------------------------------------------
    # Step 4.1 -> 4.2 (constraint settings)
    # -----------------------------------------------------------------

    def _on_links_accepted(self, links: list) -> None:
        self.frame_links = [tuple(group) for group in links]

        logger.info(
            "Step 4.1 - Linked frames: groups=%d, linked frames=%d",
            len(self.frame_links),
            sum(len(group) for group in self.frame_links),
        )

        self._show_constraints()

    def _show_constraints(self) -> None:
        # Created once per reference file (the load combinations belong to
        # it), so the values typed by the user survive Back / Next.
        if self._constraints_page is None:
            if self.sap is None or not self.sap_path:
                logger.error("Cannot show the Constraint settings page: no SAP2000 connection")
                return

            page = ConstraintSettingsPage(self.sap_path, self.sap)
            page.back_requested.connect(self._back_to_links)
            page.next_requested.connect(self._on_constraints_accepted)

            self._constraints_page = page
            self.addWidget(page)
            self.setCurrentWidget(page)
            page.start_loading()
            return

        self.setCurrentWidget(self._constraints_page)

    def _back_to_links(self) -> None:
        if self._links_page is not None:
            self.setCurrentWidget(self._links_page)

    # -----------------------------------------------------------------
    # Step 4.2 -> 4.3 (GA settings)
    # -----------------------------------------------------------------

    def _on_constraints_accepted(self, constraints: ConstraintParams) -> None:
        self.constraints = constraints

        logger.info(
            "Step 4.2 - Constraint settings: DCR goal=%.4g, beam deflection goal=L/%d, "
            "element coefficient=%.4g, general coefficient=%.4g, "
            "deflection combination=%s, update seismic loads=%s, "
            "column width rule=%s, optimize=%s, concrete cost=%.4g, steel cost=%.4g, rebar cost=%.4g",
            constraints.dcrGoal,
            constraints.deflectionDivisor,
            constraints.elementCoefficient,
            constraints.generalCoefficient,
            constraints.deflectionCombo,
            constraints.updateSeismicLoads,
            constraints.columnWidthRule,
            constraints.optimizeMaterial,
            constraints.concreteCost,
            constraints.steelCost,
            constraints.rebarCost,
        )

        seismic = constraints.seismic

        if seismic is not None:
            logger.info(
                "Step 4.2 - Seismic base shear (ASCE7): mass source pattern=%s, "
                "X pattern=%s, Y pattern=%s, mass source=%s, modal mass ratio=%.4g, Rx=%.4g, Ry=%.4g, "
                "TL=%.4g, S1=%.4g, Sd1=%.4g, Sds=%.4g, Ie=%.4g",
                seismic.massSourcePattern or "(none)",
                seismic.seismicPatternX,
                seismic.seismicPatternY,
                seismic.massSourceName,
                seismic.modalMassRatio,
                seismic.rx,
                seismic.ry,
                seismic.tl,
                seismic.s1,
                seismic.sd1,
                seismic.sds,
                seismic.ie,
            )

        self._show_ga_settings()

    def _first_generation_count(self) -> int | None:
        """Number of models of the first generation folder (None = no resume)."""

        if not self.first_generation_folder:
            return None

        try:
            return len(list_member_models(self.first_generation_folder))
        except ValueError as exc:
            QMessageBox.warning(self, "First generation folder", str(exc))
            return None

    def _show_ga_settings(self) -> None:
        # Created once, so the values typed by the user survive Back / Next.
        if self._ga_page is None:
            page = GASettingsPage(self.sap_path or "")
            page.back_requested.connect(self._back_to_constraints)
            page.run_requested.connect(self._on_params_accepted)
            page.next_request.connect(self._show_run_results)

            self._ga_page = page
            self.addWidget(page)

        # A different SAP2000 file changes the default database folder
        # (unless the user has already chosen one).
        self._ga_page.set_sap_path(self.sap_path or "")

        # Resume: the population size is the number of models and cannot be edited.
        self._ga_page.set_first_generation(
            self.first_generation_folder, self._first_generation_count()
        )

        self._sync_ga_next()
        self.setCurrentWidget(self._ga_page)
    

    def _back_to_constraints(self) -> None:
        if self._constraints_page is not None:
            self.setCurrentWidget(self._constraints_page)

    # -----------------------------------------------------------------
    # Step 4.3 -> run (steps 5 and on)
    # -----------------------------------------------------------------

    def _on_params_accepted(self, params: AutoDesignParams) -> None:
        self.params = params

        logger.info(
            "Step 4.3 - GA settings: population=%d, tournament=%d, generations=%d, "
            "random mutation=%.2f%%, directed mutation=%.2f%%, models folder=%s",
            params.popSize,
            params.tournamentSize,
            params.genSize,
            params.randomMutationPercent,
            params.directedMutationPercent,
            params.modelsFolder,
        )

        if not self._confirm_database_folder(params):
            return

        self._start_run()

    def _confirm_database_folder(self, params: AutoDesignParams) -> bool:
        """Warn that the database folder is cleared at the start of the run."""

        problem = check_folder_usable(
            params.modelsFolder, self.sap_path or "", self.first_generation_folder
        )

        if problem:
            QMessageBox.warning(self, "Database folder", problem)
            return False

        state = describe_folder(params.modelsFolder)

        if state.itemCount == 0:
            return True

        text = (
            f"The database folder is not empty:\n\n{params.modelsFolder}\n\n"
            f"It contains {state.itemCount} item(s)"
        )

        if state.generationFolders:
            text += (
                f", including {state.generationFolders} Generation folder(s) "
                "of a previous run"
            )

        text += (
            ".\n\nEverything inside it will be permanently deleted when the run "
            "starts. Continue?"
        )

        answer = QMessageBox.warning(
            self,
            "Database folder",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        return answer == QMessageBox.StandardButton.Yes

    def _ensure_run_page(self) -> RunPage:
        # Created once and reset for every run.
        if self._run_page is None:
            page = RunPage()
            page.cancel_requested.connect(self._on_cancel_requested)
            page.back_requested.connect(self._back_to_ga_settings)
            page.next_requested.connect(self._show_typing)
            page.pause_requested.connect(self._on_pause_requested)
            page.resume_requested.connect(self._on_resume_requested)

            self._run_page = page
            self.addWidget(page)

        return self._run_page

    def _start_run(self) -> None:
        if self._run_worker is not None:
            return

        self._drop_typing_page()

        if (
            self.sap is None
            or self.sections is None
            or self.frame_roles is None
            or self.frame_links is None
            or self.constraints is None
            or self.params is None
            or not self.sap_path
        ):
            logger.error("Cannot start the run: input data is missing")
            return

        self._discard_result() # the new run replaces the result of the old one

        context = GAContext(
            sap=self.sap,
            params=self.params,
            sections=list(self.sections),
            sapPath=self.sap_path,
            frameRoles=dict(self.frame_roles),
            frameLinks=[tuple(group) for group in self.frame_links],
            constraints=self.constraints,
            firstGenerationFolder=self.first_generation_folder,
        )
        worker = _RunWorker(context, self)

        page = self._ensure_run_page()
        page.start(self.params.genSize, self.constraints.dcrGoal)

        worker.status.connect(page.add_status)
        worker.progress.connect(page.set_progress)
        worker.generation.connect(page.add_generation)
        worker.paused.connect(page.on_paused)
        worker.succeeded.connect(self._on_run_succeeded)
        worker.failed.connect(self._on_run_failed)
        worker.cancelled.connect(self._on_run_cancelled)
        worker.finished.connect(worker.deleteLater)

        self._run_context = context
        self._run_worker = worker

        self.setCurrentWidget(page)
        worker.start()

    def _on_cancel_requested(self) -> None:
        if self._run_context is not None:
            self._run_context.monitor.cancel()

    def _on_pause_requested(self) -> None:
        if self._run_context is not None:
            self._run_context.monitor.pause()

    def _on_resume_requested(self) -> None:
        if self._run_context is not None:
            self._run_context.monitor.resume()
    
    def _back_to_ga_settings(self) -> None:
        # The run page only allows Back once the run has stopped.
        if self._run_worker is None and self._ga_page is not None:
            self._sync_ga_next()
            self.setCurrentWidget(self._ga_page)

    def _on_run_succeeded(self, context: GAContext) -> None:
        self._run_worker = None
        self._run_context = None
        self.context = context
        self.sections = context.sections  # now with materialType filled

        if self._run_page is not None:
            best = best_individual(context.population)
            fit = best.fitness
            self._run_page.set_final(
                best.name, str(best.path), fit.weight, fit.maxRatio, is_feasible(fit), fit.cv,
                fit.maxDeflection, fit.deflectionCount > 0,
                dcr_goal=context.dcrGoal, cost=fit.cost,
            )
            self._run_page.set_state(FINISHED)

    def _on_run_failed(self, error: str) -> None:
        self._run_worker = None
        self._run_context = None

        if self._run_page is not None:
            self._run_page.set_state(FAILED, error)

    def _on_run_cancelled(self) -> None:
        self._run_worker = None
        self._run_context = None

        if self._run_page is not None:
            self._run_page.set_state(CANCELLED)

    def _drop_typing_page(self) -> None:
        if self._typing_page is not None:
            self.removeWidget(self._typing_page)
            self._typing_page.deleteLater()
            self._typing_page = None

    def _discard_result(self) -> None:
        """Forget the finished run (and its typing page)."""

        self.context = None
        self._drop_typing_page()
        self._sync_ga_next()

    def _has_result(self) -> bool:
        return self.context is not None and self._run_worker is None

    def _sync_ga_next(self) -> None:
        if self._ga_page is not None:
            self._ga_page.set_result_available(self._has_result())

    def _show_run_results(self) -> None:
        """Next of the GA settings page: the run page of the last finished run."""

        if self._has_result() and self._run_page is not None:
            self.setCurrentWidget(self._run_page)

    def _show_typing(self) -> None:
        ctx = self.context
        if ctx is None or not ctx.population:
            return
        self._drop_typing_page()
        page = TypingPage(ctx, best_individual(ctx.population))
        page.back_requested.connect(self._back_to_run_page)
        self._typing_page = page
        self.addWidget(page)
        self.setCurrentWidget(page)

    def _back_to_run_page(self) -> None:
        if self._run_page is not None:
            self.setCurrentWidget(self._run_page)
