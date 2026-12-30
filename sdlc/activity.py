"""Readable project activity built from saved jobs, decisions and project actions."""
import time

from .persistence import write_json
from .storage import safe_path


JOB_LABELS = {
    "ingestion": ("Document uploaded", "Document upload"),
    "extraction": ("Requirements extracted", "Requirement extraction"),
    "analysis": ("Requirements analyzed", "Requirement analysis"),
    "story": ("Story added", "Story generation"),
    "story_tests": ("Test cases added", "Test generation"),
    "task_tests": ("Test cases added", "Task test generation"),
    "task_story": ("Story added for task", "Task story generation"),
    "generation": ("Workflow generated", "Workflow generation"),
}
ARTIFACT_LABELS = {"requirements": "Requirement", "stories": "Story", "test_cases": "Test case", "tasks": "Task"}
RUN_LABELS = {
    "create_stories": "Story added", "create_test_cases": "Test cases added", "create_task": "Task saved",
    "link_task_story": "Task linked to story",
    "regenerate": "Artifacts regenerated", "reconcile": "Publication reconciled",
}


def record(bench, project, title, *, item=None, actor=None, detail=None):
    with bench.project_lock(project):
        path = safe_path(bench.path(project) / "project-activity.json")
        events = bench.read(path) if path.exists() else []
        events.append(dict(id=f"project:{len(events)}", title=title, at=time.time(), item=item,
                           actor=actor, detail=detail))
        write_json(path, events)


def _run_events(snapshot):
    run = snapshot["run"]
    titles = {artifact["id"]: artifact.get("title") or artifact.get("text")
              for kind in ARTIFACT_LABELS for artifact in run.get(kind, [])}
    titles.update({task["id"]: task["title"] for task in snapshot.get("tasks", [])})
    for index, action in enumerate(snapshot.get("history", [])):
        name = action.get("action", "")
        if name in {"analyze_requirements", "generate_from_requirements"}:
            continue  # Recorded by the background job.
        kind, _, artifact_id = (action.get("artifact") or "").partition(":")
        items = action.get("items", [])
        first_id = artifact_id or action.get("task_id") or (items[0] if len(items) == 1 else None)
        item = action.get("title") or titles.get(first_id) or first_id
        if name in {"approved", "rejected", "draft", "edit"}:
            verb = {"draft": "returned to draft", "edit": "edited"}.get(name, name)
            title = f"{ARTIFACT_LABELS.get(kind, 'Artifact')} {verb}"
        else:
            title = RUN_LABELS.get(name, name.replace("_", " ").capitalize())
        if not item and len(items) > 1:
            item = f"{len(items)} {'test cases' if name == 'create_test_cases' else 'items'}"
        yield dict(id=f"{run['run_id']}:event:{index}", title=title, at=action.get("time"),
                   item=item, actor=action.get("actor"), note=action.get("comment"))


def timeline(bench, project):
    folder = bench.path(project)
    project_data = bench.read(safe_path(folder / "project.json"))
    path = safe_path(folder / "project-activity.json")
    entries = bench.read(path) if path.exists() else []
    entries.append(dict(id="created", title="Project created", at=project_data.get("created"),
                        item=project_data["name"], actor=project_data.get("created_by")))
    snapshots = {snapshot["run"]["run_id"]: snapshot for snapshot in
                 (bench.read(safe_path(file)) for file in bench.snapshot_paths(project))}
    initial_runs = set()
    for file in bench.job_paths(project):
        job = bench.read(safe_path(file))
        kind = job.get("kind", "generation")
        status = job.get("status")
        if status not in {"completed", "failed", "interrupted"}:
            continue
        if status == "completed" and kind in {"story", "story_tests", "task_story", "task_tests"}:
            continue  # The snapshot records the generated items and their titles.
        completed, operation = JOB_LABELS.get(kind, JOB_LABELS["generation"])
        data = job.get("result") or {}
        run_id = job.get("run_id")
        snapshot = snapshots.get(run_id, {})
        scope = snapshot.get("run", {}).get("scope") or {}
        item = job.get("document") or (scope.get("filters") or {}).get("doc")
        details = job.get("doc_type")
        if data.get("version") is not None:
            details = f"{details or 'Document'} · Version {data['version']}"
        if scope.get("query"):
            details = f"Query: {scope['query']}"
        if status == "completed" and kind in {"extraction", "generation"}:
            initial_runs.add(run_id)
            if kind == "extraction" and not item:
                item = "All project documents"
        if status != "completed" and job.get("failed_stage"):
            details = job["failed_stage"]
        entries.append(dict(id=job["id"], title=completed if status == "completed" else f"{operation} {status}",
                            at=job.get("finished_at") or job.get("updated") or job.get("created"),
                            item=item, detail=details, actor=job.get("actor"), status=status))

    for run_id, snapshot in snapshots.items():
        if run_id not in initial_runs:
            entries.append(dict(id=run_id, title="Requirements extracted" if snapshot.get("extraction") else "Workflow generated",
                                at=snapshot.get("created"), item=snapshot["run"].get("query")))
        entries.extend(_run_events(snapshot))
        for index, publication in enumerate(snapshot.get("publications", [])):
            status = publication.get("status")
            target = {"jira": "Jira", "testrail": "TestRail"}.get(publication.get("target"), "Integration")
            entries.append(dict(id=f"{run_id}:publication:{index}", title=f"{target} publication",
                                at=publication.get("time"), item=publication.get("external_id") or publication.get("artifact_id"),
                                detail=publication.get("mode"), status=status))
        delivery = bench.run_artifact(project, run_id, "delivery.json")
        for path in (delivery, *delivery.with_suffix(".stories").glob("*.json"),
                     *delivery.with_suffix(".tasks").glob("*.json")):
            if not path.exists():
                continue
            workflow = bench.read(safe_path(path))
            for index, event in enumerate(workflow.get("history", [])):
                name = event["action"].replace("_", " ")
                stage = event.get("stage", "").replace("_", " ")
                title = "GitHub draft PR created" if name == "publish" else f"Delivery: {name}"
                item = " · ".join(filter(None, (workflow.get("story_title") or workflow.get("task_title"), stage)))
                detail = (event.get("assignee") or "Assignee cleared") if name == "assign" else None
                item_id = workflow.get("story_id") or workflow.get("task_id") or "project"
                entries.append(dict(id=f"{run_id}:delivery:{item_id}:{index}",
                                    title=title, at=event.get("at"), item=item, actor=event.get("actor"), detail=detail))
    return sorted(entries, key=lambda entry: entry.get("at") or 0, reverse=True)
