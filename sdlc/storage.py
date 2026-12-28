"""Readable workspace paths and an offline migration of the previous layout."""
import re
import json
import time
import unicodedata
from pathlib import Path, PureWindowsPath

import numpy as np

from .config import input_directory
from .ingestion.chunking import document_id
from .persistence import identifier, read_json


def label(value, fallback, limit=24):
    ascii_value = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")[:limit].rstrip("-")
    return name if name and not PureWindowsPath(name).is_reserved() else fallback


def free_folder(parent, name):
    folder = parent / name
    number = 2
    while folder.exists() or folder.is_symlink():
        folder = parent / f"{name}-{number}"
        number += 1
    return folder


def dated_name(timestamp, name, key):
    day_time = time.strftime("%Y-%m-%d_%H%M%S", time.gmtime(timestamp))
    return f"{day_time}_{name}-{identifier(key)[:8]}"


def run_directory(project, state):
    run = state["run"]
    scope = run.get("scope") or {}
    query = scope.get("query")
    source = scope.get("doc") or next((value.get("doc") for value in run.get("citations", {}).values()
                                      if value.get("doc")), "")
    name = label(query or Path(source).stem or run.get("query"), "workflow", limit=20)
    return project / "runs" / dated_name(state["created"], name, run["run_id"])


def job_filename(job):
    name = label(job.get("document") or job.get("kind") or "workflow", "job")
    return dated_name(job["created"], name, job["id"]) + ".json"


def document_folder(name):
    return f"{label(name, 'document', limit=28)}-{document_id(name)[4:20]}"


def safe_path(path):
    if path.absolute() != path.resolve():
        raise ValueError("Storage path must stay inside its workspace")
    return path


def _move(source, target):
    if not source.exists() and not source.is_symlink():
        return
    safe_path(source)
    safe_path(target)
    if target.exists():
        raise ValueError(f"Storage migration would overwrite {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)


def _remove_empty(path):
    if path.is_dir() and not any(path.iterdir()):
        safe_path(path).rmdir()


def _document_names(project):
    snapshot = project / "workspace" / "index" / "index.npz"
    if not snapshot.is_file():
        return {}
    with np.load(snapshot, allow_pickle=False) as stored:
        chunks = json.loads(str(stored["chunks"]))
        history = json.loads(str(stored["history"])) if "history" in stored else []
    names = [chunk["metadata"]["doc"] for chunk in chunks]
    names.extend(item["doc"] for item in history)
    return {document_id(name): name for name in names}


def organize_storage(output):
    """Move legacy files while the local server is stopped. Existing records keep their IDs."""
    output = Path(output).resolve()
    inputs = input_directory(output).absolute()
    projects = output / "projects"
    for path in projects.glob("*/jobs/*.json"):
        if read_json(path)["status"] in {"queued", "running"}:
            raise ValueError("Wait for active jobs before organizing storage")
    for path in projects.glob("*/activity/*.json"):
        if read_json(path)["status"] in {"queued", "running"}:
            raise ValueError("Wait for active jobs before organizing storage")

    for filename in ("users.sqlite3", "users.sqlite3-wal", "users.sqlite3-shm", "users.sqlite3-journal", "users.json"):
        _move(output / filename, inputs / filename)

    count = 0
    for metadata in sorted(projects.glob("*/project.json")):
        project = metadata.parent
        info = read_json(metadata)
        if project.name == info["id"]:
            named = free_folder(projects, label(info["name"], "project", limit=26))
            _move(project, named)
            project = named
        count += 1
        originals = project / "documents"
        if originals.is_dir():
            names = _document_names(project)
            for folder in originals.iterdir():
                name = names.get(folder.name)
                destination = document_folder(name) if name else identifier(folder.name)
                _move(folder, inputs / "uploads" / project.name / destination)
            _remove_empty(originals)
        for job in (project / "jobs").glob("*.json"):
            _move(job, project / "activity" / job_filename(read_json(job)))
        for snapshot in (project / "artifacts").glob("*.json"):
            state = read_json(snapshot)
            run = identifier(state["run"]["run_id"])
            destination = run_directory(project, state)
            _move(project / "engineering" / (run + ".json"), destination / "delivery.json")
            _move(project / "generated_code" / run, destination / "code")
            _move(project / "exports" / run, destination / "exports")
            raw = project / "workspace" / "runs" / (run + ".json")
            if raw.is_file() and read_json(raw) != state["run"]:
                _move(raw, destination / "original-generation.json")
            _move(snapshot, destination / "workflow.json")
            if raw.is_file() and read_json(raw) == state["run"]:
                safe_path(raw).unlink()
        for folder in ("artifacts", "engineering", "generated_code", "exports", "jobs", "workspace/runs"):
            _remove_empty(project / folder)

    for name in ("index", "runs", "long_term_memory.json"):
        source = output / name
        _remove_empty(source)
        _move(source, output / "standalone" / name)
    return count
