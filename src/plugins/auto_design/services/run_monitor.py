"""Auto Design - live reporting of a run, cooperative cancel and pause (no Qt).

The GA code talks to a `RunMonitor`; it never knows who listens. The wizard
connects the callbacks to Qt signals of the worker thread, so the run
page can show the progress, the status lines and the numbers of every
generation while the run is going on.

Cancel is cooperative: `cancel()` only sets a flag. `status()` is a
checkpoint (it raises `RunCancelled` when the flag is set), and the GA code
may call `raise_if_cancelled()` anywhere else it can safely stop. A SAP2000
call that is already running cannot be interrupted; the run stops at the
next checkpoint.

Pause is cooperative too, but it is stricter: `pause()` only asks. The run
stops ONLY at a `pause_point()`, a place that the GA code marked as safe
(between two members, between two steps), never inside `status()`. The
thread of the run simply sleeps there, so every variable of the run stays
alive and nothing has to be rebuilt. `resume()` wakes it up; `cancel()` wakes
it up too and the run then stops with `RunCancelled`.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


class RunCancelled(Exception):
    """Raised inside the run when the user asked to stop it."""


@dataclass(frozen=True)
class GenerationStats:
    """The numbers of one generation, shown by the run page.

    Generation 1 is the initial population (the reference structure).
    """

    generation: int
    bestWeight: float  # weight of the best structure of the generation
    meanWeight: float  # mean weight of the whole population
    meanRatio: float  # mean STRESS ratio of the frames of the best structure
    maxRatio: float  # largest STRESS ratio in the best structure (limit is 1.0)
    meanDeflection: float = 0.0  # mean deflection ratio of the beams of the best structure
    maxDeflection: float = 0.0  # largest deflection ratio (limit is 1.0)
    bestName: str = ""  # name of the best member, e.g. "Gen-6-1" (shown by the DCR / Deflection chart)
    cv: float = 0.0  # constraint violation of the best member (0 = feasible)
    bestRebarWeight: float = 0.0  # rebar part of bestWeight (0 = no concrete rebar)
    bestCost: float = 0.0  # cost of the best structure (the GA objective)
    meanCost: float = 0.0  # mean cost of the whole population
    


def _ignore(*_args) -> None:
    return None


class RunMonitor:
    """Progress / status / generation reports, the cancel flag and the pause."""

    def __init__(self) -> None:
        self._cancelled = threading.Event()

        # Set = the run may go on. Cleared = a pause was asked: the run
        # sleeps on it at the next pause point.
        self._go = threading.Event()
        self._go.set()

        # Set by the listener (the wizard's worker). Called from the run's
        # thread, so a listener must be thread-safe (Qt signals are).
        self.on_status: Callable[[str], None] = _ignore
        self.on_progress: Callable[[float], None] = _ignore
        self.on_generation: Callable[[GenerationStats], None] = _ignore
        self.on_paused: Callable[[], None] = _ignore  # the run reached a pause point and sleeps

    # -- cancel -----------------------------------------------------------

    def cancel(self) -> None:
        """Ask the run to stop at its next checkpoint (any thread).
        A paused run is woken up so that it can stop."""

        self._cancelled.set()
        self._go.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def raise_if_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise RunCancelled()

    # -- pause ------------------------------------------------------------

    def pause(self) -> None:
        """Ask the run to pause at its next pause point (any thread)."""

        if not self._cancelled.is_set():
            self._go.clear()

    def resume(self) -> None:
        """Let a paused run (or a run that has not reached its pause point yet) go on."""

        self._go.set()

    @property
    def is_pause_requested(self) -> bool:
        return not self._go.is_set()

    def pause_point(self, where: str = "") -> bool:
        """A place where it is safe to stop and continue later.

        Returns False at once when no pause was asked. Otherwise it reports
        `on_paused`, sleeps until `resume()` (or `cancel()`) and returns True,
        so the caller can prepare the run again (for example SAP2000).
        Raises `RunCancelled` when the run was cancelled before or during the pause."""

        self.raise_if_cancelled()

        if self._go.is_set():
            return False

        logger.info("Run - Paused: where=%s", where or "-")
        self.on_paused()

        self._go.wait()

        self.raise_if_cancelled()
        logger.info("Run - Resumed: where=%s", where or "-")

        return True

    # -- reports ----------------------------------------------------------

    def status(self, text: str) -> None:
        """Announce what the program is doing now (also a cancel checkpoint,
        never a pause point)."""

        self.raise_if_cancelled()
        logger.info("Status: %s", text)
        self.on_status(text)

    def progress(self, fraction: float) -> None:
        """Estimated progress of the whole run, 0.0 .. 1.0."""

        self.on_progress(max(0.0, min(1.0, float(fraction))))

    def generation(self, stats: GenerationStats) -> None:
        """Numbers of a finished generation."""

        self.on_generation(stats)