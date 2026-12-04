r"""Auto Design - the database folder of a run (no Qt): check, describe, clear, copy a model.

The run starts by deleting everything inside the database folder (the
wizard asks the user first). Because a wrong folder would be a disaster,
`check_folder_usable` refuses the dangerous ones.

Layout of the folder during a run:

    <modelsFolder>\Generation-<g>\Gen-<g>-<m>\Gen-<g>-<m>.sdb   (members)
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

GENERATION_PREFIX = "Generation-"


@dataclass(frozen=True)
class FolderState:
    exists: bool
    itemCount: int  # files and folders directly inside
    generationFolders: int  # "Generation-*" folders directly inside


def generation_folder(models_folder: str | Path, generation: int) -> Path:
    """`<models folder>/Generation-<generation>`."""

    return Path(models_folder) / f"{GENERATION_PREFIX}{generation}"

SEISMIC_SUFFIX = "-T"

def seismic_model_path(model_path: str | Path) -> Path:
    """The file of the seismic update next to a member file: `Gen-i-j.sdb` -> `Gen-i-j-T.sdb`.
    Its existence means the seismic loads of that member were already updated."""

    path = Path(model_path)
    return path.with_name(f"{path.stem}{SEISMIC_SUFFIX}{path.suffix}")

def check_folder_usable(
    folder: str | Path, sap_path: str | Path, first_generation_folder: str | Path = ""
) -> str | None:
    """None when the folder may be used (and cleared), else the reason why not.
    `first_generation_folder` is the folder of an earlier generation given for
    a resume (empty = none): it must stay outside the database folder."""

    path = Path(folder).resolve()

    if path.exists() and not path.is_dir():
        return "The database path is a file, not a folder."

    if path == Path(path.anchor):
        return "The database folder cannot be the root of a drive."

    if path == Path.home().resolve():
        return "The database folder cannot be your user folder."

    if sap_path:
        reference = Path(sap_path).resolve()

        if reference == path or path in reference.parents:
            return (
                "The SAP2000 reference file is inside the database folder, "
                "and the folder is cleared at the start of every run. "
                "Choose another database folder."
            )

    if first_generation_folder:
        first = Path(first_generation_folder).resolve()

        if first == path or path in first.parents:
            return (
                "The first generation folder is inside the database folder, "
                "and the database folder is cleared at the start of every run. "
                "Choose another database folder."
            )

        if first in path.parents:
            return (
                "The database folder cannot be inside the first generation folder. "
                "Choose another database folder."
            )

    return None

def describe_folder(folder: str | Path) -> FolderState:
    path = Path(folder)

    if not path.is_dir():
        return FolderState(False, 0, 0)

    items = list(path.iterdir())
    generations = sum(
        1 for item in items if item.is_dir() and item.name.startswith(GENERATION_PREFIX)
    )

    return FolderState(True, len(items), generations)


def _make_writable_and_retry(function, path, _error) -> None:
    # Handler of shutil.rmtree: a read-only file is made writable, then retried.
    os.chmod(path, stat.S_IWRITE)
    function(path)


def clear_folder(folder: str | Path) -> None:
    """Delete everything inside `folder` (the folder itself stays; it is
    created when missing)."""

    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)

    for child in path.iterdir():
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, onexc=_make_writable_and_retry)
            else:
                try:
                    child.unlink()
                except PermissionError:
                    os.chmod(child, stat.S_IWRITE)
                    child.unlink()
        except OSError as exc:
            raise RuntimeError(
                f"Could not delete '{child}': {exc}. "
                "Close it (Explorer, SAP2000, Excel ...) and run again."
            ) from exc

    logger.info("Database folder cleared: %s", path)


def copy_member_model(source: str | Path, member_folder: str | Path, name: str) -> Path:
    """Copy the model file `source` (.sdb) to `<member_folder>/<name>.sdb`
    (the folder is created); returns the new file path. The .sdb keeps the
    analysis results; the other files SAP2000 wrote while running are not
    needed to open it. When the seismic file of the source exists
    (`Gen-i-j-T.sdb`, see `seismic_model_path`) it is copied too, as
    `<name>-T.sdb`, so the update is not repeated for this member.
    """

    folder = Path(member_folder)
    target = folder / f"{name}.sdb"
    seismic_source = seismic_model_path(source)

    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

        if seismic_source.is_file():
            shutil.copy2(seismic_source, seismic_model_path(target))
    except OSError as exc:
        raise RuntimeError(
            f"Could not copy '{source}' to '{target}': {exc}. "
            "Close it (Explorer, SAP2000, Excel ...) and run again."
        ) from exc

    return target
