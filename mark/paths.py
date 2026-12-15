"""One project root, and a separate home for newly generated local data."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def local_file(name: str | Path, *, root: Path | None = None, create: bool = True) -> Path:
    """Keep absolute/custom paths and existing legacy files; group new default files.

    Does not move, overwrite, or delete an old installation's local data. Package
    and diagnostic imports can resolve paths without creating directories.
    """
    base = ROOT if root is None else root
    relative = Path(name)
    if relative.is_absolute() or relative.parent != Path("."):
        path = base / relative
    else:
        legacy = base / relative
        grouped = base / ".mark-data" / relative
        path = legacy if not grouped.exists() and legacy.exists() else grouped
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def diagnostic_file(name: str, *, output: bool = False, root: Path | None = None) -> Path:
    """Read older sample files from models/; put new diagnostic output in one place."""
    if Path(name).name != name or name in {"", ".", ".."}:
        raise ValueError("Укажите имя WAV без каталога")
    base = ROOT if root is None else root
    target = base / ".mark-data" / "diagnostics" / name
    if output:
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    return target if target.exists() else base / "models" / name
