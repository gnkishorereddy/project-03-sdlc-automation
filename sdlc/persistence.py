"""Atomic UTF-8 JSON writes and safe identifier paths for the single-process workbench."""
import json
import os
import re
import tempfile
from pathlib import Path
from threading import RLock

_lock = RLock()


def identifier(value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value):
        raise ValueError("Invalid identifier")
    return value


def _write_file(path, emit, **options):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, **options) as stream:
        temporary = Path(stream.name)
        try:
            emit(stream)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_json(path, data):
    # Windows readers must close the destination before an atomic replacement.
    with _lock:
        _write_file(path, lambda stream: json.dump(data, stream, ensure_ascii=False, indent=2),
                    mode="w", encoding="utf-8")


def write_text(path, text):
    with _lock:
        _write_file(path, lambda stream: stream.write(text), mode="w", encoding="utf-8", newline="")


def write_bytes(path, content):
    with _lock:
        _write_file(path, lambda stream: stream.write(content), mode="wb")


def export_path(root, run, filename):
    root = Path(root).resolve()
    path = root / "exports" / identifier(run) / filename
    if path.resolve() != path:
        raise ValueError("Unsafe export path")
    return path


def migrate_legacy_output(root: Path) -> bool:
    """Move the default workspace as a unit while the API is stopped."""
    source, destination = root / "data", root / "output"
    if source.is_symlink() or destination.is_symlink():
        raise ValueError("Storage migration requires ordinary data and output directories")
    if not source.is_dir() or not any(path.name != ".gitkeep" for path in source.iterdir()):
        return False
    if destination.exists():
        raise ValueError("output already exists. The legacy data directory was left intact.")
    keep_placeholder = (source / ".gitkeep").is_file()
    source.rename(destination)
    if keep_placeholder:
        source.mkdir()
        (destination / ".gitkeep").rename(source / ".gitkeep")
    return True


def read_json(path):
    with _lock:
        return json.loads(Path(path).read_text(encoding="utf-8"))
