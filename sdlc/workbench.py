"""Project-scoped workbench: JSON review versions, bounded jobs, regeneration and approved publishing.

Single server process. A project lock serializes index/artifact mutations. Remote uncertain outcomes
are never automatically retried. Approval is a workflow decision, not an authentication mechanism.
"""
import hashlib
import json
import logging
import shutil
import time
import uuid
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from threading import RLock, BoundedSemaphore

from .agents.coordinator import Coordinator
from .agents.quality import QualityReviewAgent
from .agents.task import TaskDraftAgent
from .agents.user_story import UserStoryAgent
from .agents.test_case import TestCaseAgent
from .agents.requirements import requirement_batches, requirement_context
from .config import input_directory
from .coverage import compute_coverage, compute_requirement_coverage
from .ingestion.chunking import document_id
from .integrations.factory import get_connector
from .memory import ShortTermMemory
from .models import RequirementReport, RunResult, acceptance_criterion_ids
from .persistence import identifier, write_bytes, write_json, read_json
from .storage import document_folder, free_folder, job_filename, label, run_directory, safe_path
from .telemetry import current
from .validation import GenerateRequest, RequirementRequest, metadata_filters, retrieval_options

KINDS = ("requirements", "stories", "test_cases")
ACTIVE_JOB_STATUSES = {"queued", "running"}
INGESTION_STAGES = (
    "uploading", "parsing", "chunking", "embedding_generation",
    "vector_indexing", "bm25_indexing", "completed",
)
logger = logging.getLogger(__name__)


class Workbench:
    def __init__(self, settings):
        self.settings = settings
        self.root = settings.data_dir.resolve() / "projects"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.locks, self.coordinators, self.futures = {}, {}, {}
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sdlc")
        self.capacity = BoundedSemaphore(8)
        for file in [*self.root.glob("*/jobs/*.json"), *self.root.glob("*/activity/*.json")]:
            job = self.read(file)
            if job["status"] in ACTIVE_JOB_STATUSES:
                job.update(status="interrupted", error="Server stopped; review any saved results before submitting again")
                write_json(file, job)

    @staticmethod
    def read(path):
        return read_json(path)

    def path(self, project):
        identifier(project)
        for metadata in self.root.glob("*/project.json"):
            safe_path(metadata)
            if self.read(metadata)["id"] == project:
                return metadata.parent
        raise FileNotFoundError("Project not found")

    def project_lock(self, project):
        with self.lock:
            return self.locks.setdefault(project, RLock())

    def create(self, name, actor=None):
        project = uuid.uuid4().hex
        data = dict(id=project, name=name, created=time.time(), settings={"integration_mode": "mock"})
        if actor:
            data["created_by"] = actor
        with self.lock:
            folder = free_folder(self.root, label(name, "project", limit=26))
            write_json(folder / "project.json", data)
        return data

    def projects(self):
        return [self.read(path) for path in sorted(self.root.glob("*/project.json"))]

    def coordinator(self, project):
        if project in self.coordinators:
            return self.coordinators[project]
        with self.project_lock(project):
            if project not in self.coordinators:
                self.coordinators[project] = Coordinator(replace(self.settings, data_dir=self.path(project) / "workspace"))
            return self.coordinators[project]

    def rename(self, project, name):
        with self.project_lock(project):
            file = self.path(project) / "project.json"
            data = self.read(file)
            data["name"] = name
            write_json(file, data)
            return data

    def delete(self, project):
        with self.project_lock(project):
            folder = self.path(project)
            if any(self.read(p)["status"] in ACTIVE_JOB_STATUSES for p in self.job_paths(project)):
                raise ValueError("Wait for active jobs before deleting a project")
            if folder.resolve().parent != self.root.resolve() or folder.is_symlink():
                raise ValueError("Unsafe project deletion path")
            coordinator = self.coordinators.pop(project, None)
            if coordinator is not None:
                coordinator.store.close()
            uploads = self.upload_directory(project)
            if uploads.exists():
                shutil.rmtree(uploads)
            shutil.rmtree(folder)
            return {"deleted": project}

    def state_path(self, project, run):
        folder = self.path(project)
        run = identifier(run)
        legacy = folder / "artifacts" / (run + ".json")
        if legacy.is_file():
            return safe_path(legacy)
        for path in folder.glob(f"runs/*-{run[:8]}/workflow.json"):
            if self.read(safe_path(path))["run"]["run_id"] == run:
                return path
        raise FileNotFoundError("Workflow snapshot not found")

    def snapshot_paths(self, project):
        folder = self.path(project)
        return [*folder.glob("runs/*/workflow.json"), *folder.glob("artifacts/*.json")]

    def run_artifact(self, project, run, kind):
        snapshot = self.state_path(project, run)
        if snapshot.name == "workflow.json":
            return safe_path(snapshot.parent / kind)
        folder = snapshot.parent.parent
        legacy = {
            "delivery.json": folder / "engineering" / snapshot.name,
            "code": folder / "generated_code" / snapshot.stem,
            "exports": folder / "exports" / snapshot.stem,
        }
        return safe_path(legacy[kind])

    def state(self, project, run):
        return self.read(self.state_path(project, run))

    def save(self, project, state):
        try:
            path = self.state_path(project, state["run"]["run_id"])
        except FileNotFoundError:
            path = run_directory(self.path(project), state) / "workflow.json"
            if path.exists():
                raise ValueError("Workflow folder name conflicts with an existing snapshot")
        write_json(safe_path(path), state)

    def runs(self, project):
        return sorted([dict(run_id=s["run"]["run_id"], query=s["run"]["query"], revision=s["revision"],
                     created=s["created"], requirements_only=s.get("requirements_only", False))
                     for s in (self.read(safe_path(p)) for p in self.snapshot_paths(project))], key=lambda row: row["created"])

    @staticmethod
    def _new_snapshot(run):
        return dict(run=run.model_dump(), revision=1, created=time.time(), approvals={}, versions={
            f"{kind}:{artifact.id}": 1 for kind in KINDS for artifact in getattr(run, kind)
        }, history=[], semantic_review={}, publications=[], metrics={})

    def generate(self, project, request, progress=lambda stage: None, *, existing=None):
        with self.project_lock(project):
            metrics = []
            token = current.set(metrics)
            started = time.perf_counter()
            try:
                progress("generating stories and tests from saved requirements" if existing else
                         "extracting requirements, generating and refining artifacts")
                coordinator = self.coordinator(project)
                report = None
                run_id = None
                if existing is not None:
                    saved = RunResult.model_validate(existing["run"])
                    report = RequirementReport(
                        requirements=saved.requirements, findings=saved.findings, notes=saved.notes,
                        citations=saved.citations, scope=saved.scope,
                        analysis_performed=existing["extraction"]["analysis_performed"],
                    )
                    run_id = saved.run_id
                run = coordinator.run(request.query, request.max_stories, request.k,
                    metadata_filters(request), request.max_refine_rounds, request.mode, retrieval_options(request),
                    report=report, run_id=run_id, persist=False)
                progress("quality review")
                review = QualityReviewAgent(coordinator.llm, ShortTermMemory(), coordinator.long).run(
                    run, allow_incomplete=True,
                )
                state = self._new_snapshot(run)
                if existing is not None:
                    state.update(existing, run=run.model_dump(), requirements_only=False,
                                 revision=existing["revision"] + 1)
                    for kind in ("stories", "test_cases"):
                        for artifact in state["run"][kind]:
                            state["versions"][f"{kind}:{artifact['id']}"] = 1
                    state["history"].append({"action": "generate_from_requirements", "time": time.time(),
                                             "revision": state["revision"]})
                state.update(semantic_review=review, metrics=dict(
                    calls=metrics, token_counts="estimated", provider=self.settings.llm_provider,
                    prompt_version="2", latency_seconds=round(time.perf_counter() - started, 3),
                ))
                self.save(project, state)
                progress("completed")
                return state
            finally:
                current.reset(token)

    @staticmethod
    def _source_signature(coordinator, request):
        chunks = coordinator.store.all_chunks(metadata_filters(request))
        sources = sorted((item.id, item.metadata.get("version"), item.metadata.get("content_hash")) for item in chunks)
        return hashlib.sha256(json.dumps(sources).encode()).hexdigest()

    def extraction_job(self, project, request, actor=None):
        with self.project_lock(project):
            if not self.coordinator(project).store.docs():
                raise ValueError("Upload a document before extracting requirements.")

            def extract(progress):
                with self.project_lock(project):
                    coordinator = self.coordinator(project)
                    stages = {"selecting sources": 10, "extracting requirements": 30,
                              "analyzing requirements": 70}
                    report = coordinator.extract_requirements(
                        request.query, request.k, metadata_filters(request), request.mode, request.analyze,
                        retrieval_options(request), progress=lambda stage: progress(stage, stages[stage]),
                    )
                    progress("saving requirements", 90)
                    run = RunResult(
                        run_id=uuid.uuid4().hex, query=request.query or "Complete selected documents",
                        requirements=report.requirements, findings=report.findings, citations=report.citations,
                        notes=report.notes, scope=report.scope, stories=[], test_cases=[],
                        coverage=compute_coverage([], []),
                        requirement_coverage=compute_requirement_coverage(report.requirements, [], []),
                    )
                    state = self._new_snapshot(run)
                    state.update(requirements_only=True, extraction={
                        "request": request.model_dump(),
                        "source_signature": self._source_signature(coordinator, request),
                        "analysis_performed": report.analysis_performed,
                    })
                    self.save(project, state)
                    return state

            return self._submit_background_job(
                project, "extraction", extract, lambda state, elapsed: {"run_id": state["run"]["run_id"]}, actor=actor,
            )

    def _saved_extraction(self, project, state):
        extraction = state["extraction"]
        request = RequirementRequest.model_validate(extraction["request"])
        scope = state["run"]["scope"]
        if (not scope or scope["mode"] != request.mode or scope["query"] != request.query
                or scope["filters"] != metadata_filters(request)
                or extraction["source_signature"] != self._source_signature(self.coordinator(project), request)):
            raise ValueError("Source versions or extraction scope changed. Extract requirements into a new snapshot.")
        return request

    def _requirement_snapshot(self, project, run_id, revision):
        state = self.state(project, run_id)
        if state["revision"] != revision:
            raise ValueError("Revision conflict; reload the snapshot before retrying.")
        if not state.get("requirements_only") or state["run"]["stories"] or state["run"]["test_cases"]:
            raise ValueError("This operation requires a requirement-only snapshot.")
        if not state["run"]["requirements"]:
            raise ValueError("The snapshot has no extracted requirements.")
        return state, self._saved_extraction(project, state)

    def continue_job(self, project, run_id, options, actor=None):
        with self.project_lock(project):
            self._requirement_snapshot(project, run_id, options.revision)

            def generate(progress):
                with self.project_lock(project):
                    state, extraction = self._requirement_snapshot(project, run_id, options.revision)
                    request = GenerateRequest(
                        **extraction.model_dump(exclude={"analyze"}), max_stories=options.max_stories,
                        max_refine_rounds=options.max_refine_rounds,
                    )
                    return self.generate(project, request, lambda stage: progress(
                        stage, {"quality review": 85, "completed": 100}.get(stage, 40),
                    ), existing=state)

            return self._submit_background_job(
                project, "generation", generate, lambda state, elapsed: {"run_id": state["run"]["run_id"]}, actor=actor,
            )

    def requirement_analysis_job(self, project, run_id, revision, actor=None):
        with self.project_lock(project):
            self._requirement_snapshot(project, run_id, revision)

            def analyze(progress):
                with self.project_lock(project):
                    state, _ = self._requirement_snapshot(project, run_id, revision)
                    progress("analyzing requirements", 30)
                    run = RunResult.model_validate(state["run"])
                    analysis = self.coordinator(project).analyze_requirements(run.requirements)
                    run.findings = analysis["findings"]
                    run.notes = list(dict.fromkeys([
                        *(note for note in run.notes if note != "Requirement analysis was skipped."),
                        *analysis["notes"],
                    ]))
                    state.update(run=run.model_dump(), revision=state["revision"] + 1)
                    state["extraction"]["analysis_performed"] = True
                    state["history"].append({"action": "analyze_requirements", "time": time.time()})
                    progress("saving analysis", 90)
                    self.save(project, state)
                    return state

            return self._submit_background_job(
                project, "analysis", analyze, lambda state, elapsed: {"run_id": state["run"]["run_id"]}, actor=actor,
            )

    def _selected_requirements(self, project, state, ids):
        selected = set(ids)
        if len(selected) != len(ids) or not selected:
            raise ValueError("Select one or more distinct requirements.")
        requirements = [item for item in RunResult.model_validate(state["run"]).requirements if item.id in selected]
        if len(requirements) != len(selected):
            raise ValueError("Selection contains an unknown requirement.")
        if "extraction" in state and not state.get("requirements_only"):
            self._saved_extraction(project, state)
        if selected.intersection(self.impact(project, state)["requirement_ids"]):
            raise ValueError("The selected requirements have changed sources. Extract them again first.")
        if not all(self._is_approved(state, "requirements", rid) for rid in ids):
            raise ValueError("Approve every selected requirement first.")
        return requirements

    def _checked_run(self, project, run_id, revision):
        state = self.state(project, run_id)
        if state["revision"] != revision:
            raise ValueError("Revision conflict; reload the run before retrying.")
        return state

    @staticmethod
    def _next_number(items):
        return max((int(suffix) for item in items if (suffix := item.id.rsplit("-", 1)[-1]).isdigit()),
                   default=0) + 1

    def _append_generated(self, project, state, run, kind, items, actor, *, task_id=None):
        getattr(run, kind).extend(items)
        state["versions"].update({f"{kind}:{item.id}": 1 for item in items})
        run.coverage = compute_coverage(run.stories, run.test_cases)
        run.requirement_coverage = compute_requirement_coverage(run.requirements, run.stories, run.test_cases)
        state.update(run=run.model_dump(), revision=state["revision"] + 1, requirements_only=False,
                     semantic_review={"method": "stale", "criteria": [], "verified_percent": 0})
        state["history"].append({
            "action": f"create_{kind}", "actor": actor, "time": time.time(), "items": [item.id for item in items],
            "title": items[0].title if len(items) == 1 else None,
            **({"task_id": items[0].task_id} if kind == "test_cases" and items[0].task_id else {}),
        })
        if task_id:
            task = next(item for item in state.get("tasks", []) if item["id"] == task_id)
            task["story_id"] = items[0].id
            state["history"].append({
                "action": "link_task_story", "actor": actor, "time": time.time(),
                "task_id": task_id, "story_id": items[0].id, "title": task["title"],
            })
        self.save(project, state)
        return state

    def selected_story_job(self, project, run_id, request, actor):
        def get_selection():
            state = self._checked_run(project, run_id, request.revision)
            return state, self._selected_requirements(project, state, request.requirement_ids)

        def generate(progress):
            progress("checking selected requirements", 10)
            with self.project_lock(project):
                state, requirements = get_selection()
                coordinator = self.coordinator(project)
                run = RunResult.model_validate(state["run"])
                agent = UserStoryAgent(coordinator.llm, ShortTermMemory(), coordinator.long)
                batches = list(requirement_batches(requirements, coordinator.s.context_char_budget,
                                                   agent.tokens, coordinator.s.context_token_budget))
                if len(batches) != 1:
                    raise ValueError("Select fewer related requirements for a single story.")
                context, labels = requirement_context(requirements)
                progress("drafting one story from the selected requirements", 40)
                stories = agent.run(context, labels, 1, run.query, requirements,
                                    self._next_number(run.stories), combine=True)
                if len(stories) != 1 or set(stories[0].requirement_ids) != set(request.requirement_ids):
                    raise ValueError("Could not draft one story covering the selection. Try a smaller group of related requirements.")
                progress("saving story", 90)
                return self._append_generated(project, state, run, "stories", stories, actor)

        with self.project_lock(project):
            get_selection()
            return self._submit_background_job(project, "story", generate, lambda state, elapsed: {"run_id": run_id}, actor=actor)

    def draft_task(self, project, run_id, request):
        with self.project_lock(project):
            state = self._checked_run(project, run_id, request.revision)
            requirements = self._selected_requirements(project, state, request.requirement_ids)
            coordinator = self.coordinator(project)
        draft = TaskDraftAgent(coordinator.llm, ShortTermMemory(), coordinator.long).run(requirements)
        with self.project_lock(project):
            state = self._checked_run(project, run_id, request.revision)
            self._selected_requirements(project, state, request.requirement_ids)
        return draft

    def create_task(self, project, run_id, request, actor):
        with self.project_lock(project):
            state = self._checked_run(project, run_id, request.revision)
            self._selected_requirements(project, state, request.requirement_ids)
            tasks = state.setdefault("tasks", [])
            task = {"id": f"TASK-{len(tasks) + 1:03d}", "title": request.title,
                    "description": request.description, "requirement_ids": request.requirement_ids,
                    "version": 1, "status": "draft"}
            tasks.append(task)
            state["history"].append({"action": "create_task", "actor": actor, "time": time.time(),
                                     "task_id": task["id"], "title": task["title"]})
            self.save(project, state)
            return state

    def update_task(self, project, run_id, task_id, request, revision, actor, comment=""):
        with self.project_lock(project):
            state = self._checked_run(project, run_id, revision)
            task = next((item for item in state.get("tasks", []) if item["id"] == task_id), None)
            if task is None:
                raise FileNotFoundError("Task not found.")
            previous = task.copy()
            task.update(title=request.title, description=request.description,
                        version=task.get("version", 1) + 1, status="draft")
            task.pop("decision", None)
            self._invalidate_task_artifacts(state, task)
            task.pop("story_id", None)
            state["revision"] += 1
            state["history"].append({
                "action": "edit", "artifact": f"tasks:{task_id}", "actor": actor,
                "title": task["title"], "comment": comment, "time": time.time(),
                "previous_task": previous,
            })
            self.save(project, state)
            return state

    def decide_task(self, project, run_id, task_id, decision, revision, actor, comment=""):
        with self.project_lock(project):
            state = self._checked_run(project, run_id, revision)
            task = next((item for item in state.get("tasks", []) if item["id"] == task_id), None)
            if task is None:
                raise FileNotFoundError("Task not found.")
            if decision == "approved":
                self._selected_requirements(project, state, task["requirement_ids"])
            else:
                self._invalidate_task_artifacts(state, task)
            now = time.time()
            task["status"] = decision
            task["decision"] = {
                "action": decision, "actor": actor, "comment": comment,
                "time": now, "version": task.get("version", 1),
            }
            state["revision"] += 1
            state["history"].append({
                "action": decision, "artifact": f"tasks:{task_id}", "actor": actor,
                "title": task["title"], "comment": comment, "time": now,
            })
            self.save(project, state)
            return state

    @staticmethod
    def _invalidate_task_artifacts(state, task):
        story_id = task.get("story_id")
        key = f"stories:{story_id}"
        if key in state["versions"]:
            state["approvals"].pop(key, None)
            state["versions"][key] += 1
        run = RunResult.model_validate(state["run"])
        invalid = {case.id for case in run.test_cases
                   if case.task_id == task["id"] or (story_id and case.story_id == story_id)}
        if not story_id and not invalid:
            return
        for case_id in invalid:
            state["approvals"].pop(f"test_cases:{case_id}", None)
        run.test_cases = [case for case in run.test_cases if case.id not in invalid]
        run.coverage = compute_coverage(run.stories, run.test_cases)
        run.requirement_coverage = compute_requirement_coverage(run.requirements, run.stories, run.test_cases)
        state["run"] = run.model_dump()
        state["semantic_review"] = {"method": "stale", "criteria": [], "verified_percent": 0}

    def _approved_task_requirements(self, project, state, task):
        if task.get("status") != "approved":
            raise ValueError("Approve the task before generating or approving its tests.")
        requirements = {item.id: item for item in self._selected_requirements(project, state, task["requirement_ids"])}
        return [requirements[rid] for rid in task["requirement_ids"]]

    def task_tests_job(self, project, run_id, task_id, revision, actor):
        def get_selection():
            state = self._checked_run(project, run_id, revision)
            task = next((item for item in state.get("tasks", []) if item["id"] == task_id), None)
            if task is None:
                raise FileNotFoundError("Task not found.")
            requirements = self._approved_task_requirements(project, state, task)
            run = RunResult.model_validate(state["run"])
            if any(case.task_id == task_id or (task.get("story_id") and case.story_id == task["story_id"])
                   for case in run.test_cases):
                raise ValueError("This task already has test cases.")
            return state, run, task, requirements

        def generate(progress):
            progress("checking task and requirements", 10)
            with self.project_lock(project):
                state, run, task, requirements = get_selection()
                coordinator = self.coordinator(project)
                agent = TestCaseAgent(coordinator.llm, ShortTermMemory(), coordinator.long)
                progress("drafting tests for the approved task", 40)
                cases = agent.run_for_task(task, requirements, self._next_number(run.test_cases))
                if not cases:
                    raise ValueError("No valid test cases were generated for this task.")
                progress("saving test cases", 90)
                return self._append_generated(project, state, run, "test_cases", cases, actor)

        with self.project_lock(project):
            get_selection()
            return self._submit_background_job(
                project, "task_tests", generate, lambda state, elapsed: {"run_id": run_id}, actor=actor,
            )

    def task_story_job(self, project, run_id, task_id, revision, actor):
        def get_task():
            state = self._checked_run(project, run_id, revision)
            task = next((item for item in state.get("tasks", []) if item["id"] == task_id), None)
            if task is None:
                raise FileNotFoundError("Task not found.")
            if task.get("status", "draft") != "approved":
                raise ValueError("Approve the task before creating a linked story.")
            if task.get("story_id"):
                raise ValueError("This task already has a linked story.")
            requirements = self._selected_requirements(project, state, task["requirement_ids"])
            return state, task, requirements

        def generate(progress):
            progress("checking approved task", 10)
            with self.project_lock(project):
                state, task, requirements = get_task()
                coordinator = self.coordinator(project)
                agent = UserStoryAgent(coordinator.llm, ShortTermMemory(), coordinator.long)
                batches = list(requirement_batches(
                    requirements, coordinator.s.context_char_budget,
                    agent.tokens, coordinator.s.context_token_budget,
                ))
                if len(batches) != 1:
                    raise ValueError("The task needs a smaller set of related requirements to create one story.")
                context, labels = requirement_context(requirements)
                task_context = (
                    f"Create one user story for the approved task: {task['title']}. "
                    f"Task details: {task['description']}"
                )
                progress("drafting a linked story from the approved task", 40)
                stories = agent.run(
                    context, labels, 1, task_context, requirements,
                    self._next_number(RunResult.model_validate(state["run"]).stories),
                    combine=True,
                )
                if len(stories) != 1 or set(stories[0].requirement_ids) != set(task["requirement_ids"]):
                    raise ValueError("Could not draft one linked story for this task.")
                progress("saving story", 90)
                state = self._append_generated(
                    project, state, RunResult.model_validate(state["run"]), "stories", stories, actor,
                    task_id=task_id,
                )
                return state

        with self.project_lock(project):
            get_task()
            return self._submit_background_job(
                project, "task_story", generate, lambda state, elapsed: {"run_id": run_id}, actor=actor,
            )

    def story_tests_job(self, project, run_id, story_id, revision, actor):
        def get_story():
            state = self._checked_run(project, run_id, revision)
            run = RunResult.model_validate(state["run"])
            story = next((item for item in run.stories if item.id == story_id), None)
            if story is None:
                raise FileNotFoundError("Story not found.")
            if not self._is_approved(state, "stories", story.id):
                raise ValueError("Approve the story before generating tests.")
            if any(task.get("story_id") == story_id and task.get("status") != "approved"
                   for task in state.get("tasks", [])):
                raise ValueError("Approve the linked task before generating tests.")
            requirements = self._selected_requirements(project, state, story.requirement_ids)
            if any(case.story_id == story_id for case in run.test_cases):
                raise ValueError("This story already has test cases.")
            return state, run, story, requirements

        def generate(progress):
            progress("checking story and criteria", 10)
            with self.project_lock(project):
                state, run, story, requirements = get_story()
                coordinator = self.coordinator(project)
                agent = TestCaseAgent(coordinator.llm, ShortTermMemory(), coordinator.long)
                context, _ = requirement_context(requirements)
                progress("drafting tests for the approved story", 40)
                cases = agent.run([story], context, self._next_number(run.test_cases))
                if not cases:
                    raise ValueError("No valid test cases were generated for this story.")
                progress("saving test cases", 90)
                return self._append_generated(project, state, run, "test_cases", cases, actor)

        with self.project_lock(project):
            get_story()
            return self._submit_background_job(project, "story_tests", generate,
                                               lambda state, elapsed: {"run_id": run_id}, actor=actor)

    def job(self, project, request, actor=None):
        with self.project_lock(project):
            if not self.coordinator(project).store.docs():
                raise ValueError("Upload a document to this project before generating a workflow.")
            return self._submit_job(project, request, actor)

    def _submit_job(self, project, request, actor=None):
        return self._submit_background_job(
            project,
            "generation",
            lambda progress: self.generate(
                project, request,
                lambda stage: progress(stage, 85 if stage == "quality review" else 40),
            ),
            lambda state, elapsed: {"run_id": state["run"]["run_id"]},
            actor=actor,
        )

    def upload_directory(self, project):
        return safe_path(input_directory(self.settings.data_dir).resolve() / "uploads" / self.path(project).name)

    def _originals_directory(self, project, name):
        return safe_path(self.upload_directory(project) / document_folder(name))

    def ingest_document(self, project, path, doc_type, name, ocr=None, progress=None):
        if (not name or PureWindowsPath(name).name != name or PureWindowsPath(name).is_reserved()
                or name.endswith((".", " ")) or any(char in name for char in '<>:"/\\|?*')):
            raise ValueError("Use a plain filename")
        with self.project_lock(project):
            coordinator = self.coordinator(project)
            previous = coordinator.store.docs().get(name, {})
            version = previous.get("version", 0) + 1
            original = self._originals_directory(project, name) / f"v{version}{Path(name).suffix}"
            if original.resolve() != original:
                raise ValueError("Unsafe original document path")
            write_bytes(original, Path(path).read_bytes())
            try:
                return coordinator.ingest_file(original, doc_type, name, ocr, progress=progress)
            except BaseException:
                indexed = coordinator.store.docs().get(name, {})
                if indexed.get("version") != version:
                    original.unlink(missing_ok=True)
                raise

    def delete_document(self, project, name):
        with self.project_lock(project):
            folder = self._originals_directory(project, name)
            removed = self.coordinator(project).store.delete_doc(name)
            if folder.exists():
                shutil.rmtree(folder)
            legacy = safe_path(self.path(project) / "documents" / document_id(name))
            if legacy.exists():
                shutil.rmtree(legacy)
            return removed

    def ingest_job(self, project, path, doc_type, name, ocr=None, actor=None):
        self.path(project)
        path = Path(path)

        def ingest(progress):
            with self.project_lock(project):
                coordinator = self.coordinator(project)
                chunks = self.ingest_document(
                    project, path, doc_type, name, ocr,
                    progress=lambda stage: progress(stage, self._ingestion_progress(stage)),
                )
                details = coordinator.store.docs().get(name)
                indexing = coordinator.store.indexing_status(name)
                if not details or any(status != "ready" for status in indexing.values()):
                    raise RuntimeError("Document ingestion finished without a complete retrieval index")
                signature = coordinator.embedder.signature
                return {
                    "document": name,
                    "doc_type": doc_type,
                    "version": details["version"],
                    "chunks": chunks,
                    "embedding_model": signature.get("model", signature.get("backend", "unknown")),
                    "embedding_dimensions": signature["dimensions"],
                    "indexing": indexing,
                    "metadata": details,
                }

        return self._submit_background_job(
            project,
            "ingestion",
            ingest,
            lambda result, elapsed: {
                "result": result | {"processing_time_seconds": elapsed},
            },
            cleanup=lambda: path.unlink(missing_ok=True),
            document=name,
            doc_type=doc_type,
            actor=actor,
        )

    @staticmethod
    def _ingestion_progress(stage):
        return round(100 * INGESTION_STAGES.index(stage) / (len(INGESTION_STAGES) - 1))

    def job_paths(self, project):
        folder = self.path(project)
        return [*folder.glob("activity/*.json"), *folder.glob("jobs/*.json")]

    def _submit_background_job(self, project, kind, work, completion, cleanup=None,
                               document=None, doc_type=None, actor=None):
        self.path(project)
        if not self.capacity.acquire(blocking=False):
            raise ValueError("Job queue is full; retry later")
        job_id = uuid.uuid4().hex
        now = time.time()
        data = dict(id=job_id, kind=kind, status="queued", stage="queued", progress=0, created=now, events=[])
        if actor:
            data["actor"] = actor
        if kind == "ingestion":
            data.update(
                document=document,
                doc_type=doc_type,
                events=[dict(stage="uploading", status="completed", at=now, elapsed_seconds=0)],
            )
            logger.info("Document ingestion stage uploading: %s", document)
        path = safe_path(self.path(project) / "activity" / job_filename(data))
        try:
            write_json(path, data)
        except BaseException:
            self.capacity.release()
            raise

        def execute():
            started = time.perf_counter()
            try:
                data.update(status="running", started_at=time.time())
                if kind == "generation":
                    data.update(stage="starting", progress=10)
                write_json(path, data)

                def record_stage(stage, value):
                    now = time.time()
                    elapsed = round(time.perf_counter() - started, 3)
                    events = data["events"]
                    if not events or events[-1]["stage"] != stage:
                        if events and events[-1]["status"] == "running":
                            events[-1].update(status="completed", completed_at=now)
                        event_status = "completed" if stage == "completed" else "running"
                        events.append(dict(stage=stage, status=event_status, at=now, elapsed_seconds=elapsed))
                    data.update(
                        stage=stage,
                        progress=value,
                        updated=now,
                        elapsed_seconds=elapsed,
                    )

                def progress(stage, value):
                    record_stage(stage, value)
                    write_json(path, data)

                result = work(progress)
                elapsed = round(time.perf_counter() - started, 3)
                data.update(completion(result, elapsed))
                record_stage("completed", 100)
                data.update(status="completed", elapsed_seconds=elapsed)
            except Exception as error:
                elapsed = round(time.perf_counter() - started, 3)
                failed_stage = data.get("stage", "starting")
                now = time.time()
                events = data["events"]
                if events and events[-1]["stage"] == failed_stage:
                    events[-1].update(status="failed", completed_at=now)
                else:
                    events.append(dict(stage=failed_stage, status="failed", at=now))
                if kind == "ingestion":
                    logger.exception("Document ingestion failed during %s: %s", failed_stage, document)
                data.update(
                    status="failed",
                    stage="failed",
                    failed_stage=failed_stage,
                    error=type(error).__name__ + ": " + str(error)[:500],
                    elapsed_seconds=elapsed,
                )
            finally:
                try:
                    data["finished_at"] = time.time()
                    write_json(path, data)
                finally:
                    try:
                        if cleanup:
                            cleanup()
                    except OSError:
                        logger.exception("Could not remove temporary ingestion upload: %s", document)
                    finally:
                        self.capacity.release()

        try:
            self.futures[job_id] = self.executor.submit(execute)
        except BaseException:
            try:
                if cleanup:
                    cleanup()
            finally:
                self.capacity.release()
            raise
        return deepcopy(data)

    def impact(self, project, state):
        docs = self.coordinator(project).store.docs()
        changed = []
        for req in state["run"]["requirements"]:
            if any(s["doc"] not in docs or s.get("version") != docs[s["doc"]]["version"] for s in req["sources"]):
                changed.append(req["id"])
        stale = False
        if state.get("requirements_only"):
            try:
                self._saved_extraction(project, state)
            except ValueError:
                stale = True
                changed = [req["id"] for req in state["run"]["requirements"]]
        stories = [s["id"] for s in state["run"]["stories"] if set(s["requirement_ids"]).intersection(changed)]
        tasks = {task["id"] for task in state.get("tasks", []) if set(task["requirement_ids"]).intersection(changed)}
        cases = [c["id"] for c in state["run"]["test_cases"]
                 if c.get("story_id") in stories or c.get("task_id") in tasks]
        return dict(requirement_ids=changed, story_ids=stories, test_case_ids=cases, extraction_stale=stale,
                    note="Changed or deleted source versions invalidate downstream approval; re-extract changed requirements in a new run")

    def update(self, project, run_id, kind, artifact_id, payload, expected_revision, actor, comment):
        if kind not in KINDS:
            raise ValueError("Unsupported artifact kind")
        with self.project_lock(project):
            state = self.state(project, run_id)
            if state["revision"] != expected_revision:
                raise ValueError("Revision conflict; reload before editing")
            old_run = state["run"]
            candidate = deepcopy(old_run)
            artifact = next((a for a in candidate[kind] if a["id"] == artifact_id), None)
            if artifact is None:
                raise FileNotFoundError("Artifact not found")
            if payload.get("id", artifact_id) != artifact_id:
                raise ValueError("Artifact identity cannot change")
            # Sources/identities remain server-controlled; original text stays in history.
            if "sources" in payload and payload["sources"] != artifact["sources"]:
                raise ValueError("Source citations cannot be edited")
            if kind == "test_cases" and any(payload.get(key, artifact.get(key)) != artifact.get(key)
                                            for key in ("task_id", "story_id")):
                raise ValueError("Test case ownership cannot change")
            artifact.update(payload)
            if kind == "stories":
                previous = next(a for a in old_run[kind] if a["id"] == artifact_id)
                if len(artifact["acceptance_criteria"]) != len(artifact.get("criterion_ids", [])):
                    artifact["criterion_ids"] = acceptance_criterion_ids(artifact_id, len(artifact["acceptance_criteria"]))
                    artifact["criterion_requirement_ids"] = [artifact["requirement_ids"][:] for _ in artifact["acceptance_criteria"]]
                if artifact["acceptance_criteria"] != previous["acceptance_criteria"] or artifact.get("criterion_requirement_ids") != previous.get("criterion_requirement_ids"):
                    candidate["test_cases"] = [c for c in candidate["test_cases"] if c.get("story_id") != artifact_id]
            if kind == "requirements":
                task_ids = {task["id"] for task in state.get("tasks", []) if artifact_id in task["requirement_ids"]}
                candidate["test_cases"] = [c for c in candidate["test_cases"] if c.get("task_id") not in task_ids]
            checked = RunResult.model_validate(candidate)
            requirements = {r.id for r in checked.requirements}
            stories = {s.id: s for s in checked.stories}
            if any(not s.requirement_ids or not set(s.requirement_ids).issubset(requirements) for s in checked.stories):
                raise ValueError("Unknown requirement reference")
            tasks = {task["id"]: task for task in state.get("tasks", [])}
            for case in checked.test_cases:
                if case.task_id:
                    task = tasks.get(case.task_id)
                    ids = task["requirement_ids"] if task else []
                    if (any(i >= len(ids) for i in case.covers) or case.criterion_ids
                            or set(case.requirement_ids) != {ids[i] for i in case.covers}):
                        raise ValueError("Test traceability must match its task requirements")
                    continue
                owner = stories.get(case.story_id)
                if owner is None or any(i >= len(owner.acceptance_criteria) for i in case.covers):
                    raise ValueError("Invalid test/story mapping")
                expected = {rid for i in case.covers for rid in owner.criterion_requirement_ids[i]}
                if set(case.requirement_ids) != expected or set(case.criterion_ids) != {owner.criterion_ids[i] for i in case.covers}:
                    raise ValueError("Test traceability must match its acceptance criteria")
            state["history"].append(dict(action="edit", artifact=f"{kind}:{artifact_id}", actor=actor,
                                          title=artifact.get("title") or artifact.get("text"), comment=comment, time=time.time(),
                                          revision=state["revision"], previous_run=old_run))
            state["run"] = checked.model_dump()
            if state.get("requirements_only"):
                key = f"{kind}:{artifact_id}"
                state["revision"] += 1
                state["versions"][key] += 1
                state["approvals"].pop(key, None)
                state["extraction"]["analysis_performed"] = False
                state["run"]["findings"] = []
            else:
                self.invalidate(state)
            self.save(project, state)
            return state

    @staticmethod
    def invalidate(state):
        state["revision"] += 1
        state["approvals"] = {}
        state["semantic_review"] = {"method": "stale", "criteria": [], "verified_percent": 0}
        run = RunResult.model_validate(state["run"])
        run.coverage = compute_coverage(run.stories, run.test_cases)
        run.requirement_coverage = compute_requirement_coverage(run.requirements, run.stories, run.test_cases)
        state["run"] = run.model_dump()
        for kind in KINDS:
            for artifact in state["run"][kind]:
                key = kind + ":" + artifact["id"]
                state["versions"][key] = state["versions"].get(key, 0) + 1

    def decide(self, project, run_id, kind, artifact_id, decision, revision, actor, comment):
        with self.project_lock(project):
            state = self.state(project, run_id)
            if state["revision"] != revision:
                raise ValueError("Revision conflict")
            key = kind + ":" + artifact_id
            artifact = next((item for item in state["run"].get(kind, []) if item["id"] == artifact_id), None)
            if artifact is None or key not in state["versions"]:
                raise FileNotFoundError("Artifact not found")
            impact = self.impact(project, state)
            if decision == "approved":
                if any(artifact_id in ids for ids in (impact["requirement_ids"], impact["story_ids"], impact["test_case_ids"])):
                    raise ValueError("Source changed; regenerate before approving")
                if kind == "stories":
                    if any(task.get("story_id") == artifact_id and task.get("status") != "approved"
                           for task in state.get("tasks", [])):
                        raise ValueError("Approve the linked task before approving its story")
                    linked = artifact["requirement_ids"]
                    if not linked or not all(self._is_approved(state, "requirements", rid) for rid in linked):
                        raise ValueError("Approve the linked requirements before approving stories")
                if kind == "test_cases" and artifact.get("task_id"):
                    task = next((item for item in state.get("tasks", []) if item["id"] == artifact["task_id"]), None)
                    if task is None:
                        raise ValueError("The test case has no matching task.")
                    self._approved_task_requirements(project, state, task)
            event = dict(action=decision, artifact=key, title=artifact.get("title") or artifact.get("text"),
                         actor=actor, comment=comment, revision=revision,
                         version=state["versions"][key], time=time.time())
            state["approvals"][key] = event
            state["history"].append(event)
            self.save(project, state)
            return state

    def review(self, project, run_id):
        with self.project_lock(project):
            state = self.state(project, run_id)
            coord = self.coordinator(project)
            state["semantic_review"] = QualityReviewAgent(coord.llm, ShortTermMemory(), coord.long).run(
                RunResult(**state["run"]), allow_incomplete=True,
            )
            self.save(project, state)
            return state

    def regenerate(self, project, run_id, requirement_ids, story_ids, actor, test_case_ids=None):
        with self.project_lock(project):
            state = self.state(project, run_id)
            if state.get("requirements_only"):
                raise ValueError("Extract into a new snapshot or generate stories and tests from these saved requirements.")
            run = RunResult(**state["run"])
            requirement_ids, story_ids, test_case_ids = set(requirement_ids), set(story_ids), set(test_case_ids or ())
            if not requirement_ids and not story_ids and not test_case_ids:
                raise ValueError("Select regeneration targets")
            if test_case_ids - {c.id for c in run.test_cases}:
                raise ValueError("Unknown test case target")
            if requirement_ids - {r.id for r in run.requirements} or story_ids - {s.id for s in run.stories}:
                raise ValueError("Unknown regeneration target")
            coord = self.coordinator(project)
            before = run.model_dump()
            # Missing stories only: preserve all existing narrative/criteria and ids.
            covered = {rid for s in run.stories for rid in s.requirement_ids}
            for req in run.requirements:
                if req.id in requirement_ids and req.id not in covered:
                    context, labels = requirement_context([req])
                    start = max([int(s.id.split("-")[-1]) for s in run.stories if s.id.split("-")[-1].isdigit()] or [0]) + 1
                    run.stories.extend(UserStoryAgent(coord.llm, ShortTermMemory(), coord.long).run(
                        context, labels, 1, run.query, [req], start))
            case_stories = {c.story_id for c in run.test_cases if c.id in test_case_ids}
            requirement_stories = {s.id for s in run.stories if requirement_ids.intersection(s.requirement_ids)}
            targets = case_stories | story_ids | requirement_stories
            by_req = {r.id: r for r in run.requirements}
            for story in run.stories:
                if story.id not in targets:
                    continue
                story_requirements = [by_req[rid] for rid in story.requirement_ids]
                context, labels = requirement_context(story_requirements)
                if story.id in story_ids:
                    replacements = UserStoryAgent(coord.llm, ShortTermMemory(), coord.long).run(context, labels, 1, run.query,
                        story_requirements)
                    if not replacements or set(replacements[0].requirement_ids) != set(story.requirement_ids):
                        raise ValueError("Regenerated story must preserve its original requirement associations")
                    replacement = replacements[0]
                    replacement.id = story.id
                    replacement.criterion_ids = acceptance_criterion_ids(story.id, len(replacement.acceptance_criteria))
                    run.stories = [replacement if s.id == story.id else s for s in run.stories]
                    story = replacement
                generated = TestCaseAgent(coord.llm, ShortTermMemory(), coord.long).run([story], context)
                if story.id not in story_ids and story.id not in requirement_stories:
                    indexes = {i for c in run.test_cases if c.id in test_case_ids and c.story_id == story.id
                               for i in c.covers}
                    generated = [c for c in generated if set(c.covers).issubset(indexes)]
                    run.test_cases = [c for c in run.test_cases if not (c.id in test_case_ids and c.story_id == story.id)]
                else:
                    run.test_cases = [c for c in run.test_cases if c.story_id != story.id]
                used = {c.id for c in run.test_cases}
                n = 1
                for case in generated:
                    while f"TC-{n:03d}" in used:
                        n += 1
                    case.id = f"TC-{n:03d}"
                    n += 1
                    run.test_cases.append(case)
            for task in state.get("tasks", []):
                selected = [case for case in run.test_cases if case.id in test_case_ids and case.task_id == task["id"]]
                if not selected:
                    continue
                requirements = self._approved_task_requirements(project, state, task)
                indexes = {i for case in selected for i in case.covers}
                generated = TestCaseAgent(coord.llm, ShortTermMemory(), coord.long).run_for_task(
                    task, requirements, self._next_number(run.test_cases),
                )
                replacements = [case for case in generated if set(case.covers).issubset(indexes)]
                if not replacements:
                    raise ValueError("No valid replacements for the selected task test cases.")
                selected_ids = {case.id for case in selected}
                run.test_cases = [case for case in run.test_cases if case.id not in selected_ids] + replacements
            state["history"].append(dict(action="regenerate", actor=actor, time=time.time(), previous_run=before,
                                         items=sorted(requirement_ids | story_ids | test_case_ids)))
            state["run"] = run.model_dump()
            self.invalidate(state)
            self.save(project, state)
            return state

    def publish(self, project, run_id, target, mode):
        if target not in {"jira", "testrail"} or mode not in {"mock", "real"}:
            raise ValueError("Unsupported integration target or mode")
        with self.project_lock(project):
            state = self.state(project, run_id)
            run = RunResult(**state["run"])
            if self.impact(project, state)["requirement_ids"]:
                raise ValueError("Source changes require a new reviewed run before publishing")
            kind = "stories" if target == "jira" else "test_cases"
            selected = self._approved_artifacts(state, run, kind)
            if not selected:
                raise ValueError("No approved artifacts to publish")
            mock_kind = "mock_jira" if target == "jira" else "mock_testrail"
            connector = get_connector(mock_kind if mode == "mock" else target, self.coordinator(project).s)
            destination = f"mock:{target}"
            if mode == "real":
                # Use the same destination snapshot as the outgoing request, never credentials.
                scope = connector.project if target == "jira" else connector.section
                destination = json.dumps([connector.base, scope])
            ledger = list(state["publications"])
            current_path = self.state_path(project, run_id)
            for path in self.snapshot_paths(project):
                if path != current_path:
                    ledger.extend(self.read(safe_path(path))["publications"])
            latest = {p["key"]: p for p in ledger if p["status"] != "failed"}
            unresolved = {p["key"] for p in ledger if p["status"] in {"pending", "uncertain"}}
            results = []
            for artifact in selected:
                key = self._publication_key(target, mode, kind, artifact, destination)
                if mode == "real":
                    legacy = self._publication_key(target, mode, kind, artifact, f"real:{target}")
                    if legacy in unresolved:
                        raise ValueError("Reconcile the earlier publication with unknown destination first")
                old = latest.get(key)
                if old:
                    if old["status"] != "published":
                        raise ValueError("Uncertain publication requires reconciliation; automatic retry is blocked")
                    results.append(old)
                    continue
                record = dict(key=key, artifact_id=artifact.id, target=target, mode=mode, status="pending", time=time.time())
                state["publications"].append(record)
                latest[key] = record
                self.save(project, state)  # intent is durable BEFORE the remote call
                try:
                    subset = run.model_copy(update={kind: [artifact]})
                    response = connector.push_stories(subset) if kind == "stories" else connector.push_test_cases(subset)
                    record.update(status="published", external_id=response[0]["key"])
                except Exception as error:
                    if mode == "mock":
                        record.update(status="failed", error=type(error).__name__)
                        self.save(project, state)
                        raise ValueError("Local mock publication failed; inspect the local export directory") from error
                    record.update(status="uncertain", error=type(error).__name__)
                    self.save(project, state)
                    raise ValueError("Publication outcome uncertain; inspect remote system and reconcile") from error
                self.save(project, state)
                results.append(record)
            return results

    @staticmethod
    def _is_approved(state, kind, artifact_id):
        key = f"{kind}:{artifact_id}"
        record = state["approvals"].get(key, {})
        return record.get("action") == "approved" and record.get("version") == state["versions"].get(key)

    def _approved_artifacts(self, state, run, kind):
        selected = []
        for artifact in getattr(run, kind):
            if not self._is_approved(state, kind, artifact.id):
                continue
            dependencies = [("requirements", rid) for rid in artifact.requirement_ids]
            if kind == "test_cases":
                if artifact.task_id:
                    task = next((item for item in state.get("tasks", []) if item["id"] == artifact.task_id), None)
                    if not task or task.get("status") != "approved":
                        raise ValueError("Approve the upstream task first")
                    dependencies = [("requirements", rid) for rid in task["requirement_ids"]]
                else:
                    dependencies.append(("stories", artifact.story_id))
            if not all(self._is_approved(state, dep_kind, dep_id) for dep_kind, dep_id in dependencies):
                raise ValueError("Approve upstream requirements and work items first")
            selected.append(artifact)
        return selected

    @staticmethod
    def _publication_key(target, mode, kind, artifact, destination):
        fingerprint = hashlib.sha256(json.dumps(artifact.model_dump(), sort_keys=True).encode()).hexdigest()
        suffix = hashlib.sha256(destination.encode()).hexdigest()[:12]
        return f"{mode}:{target}:{kind}:{artifact.id}:{fingerprint}:{suffix}"

    def reconcile(self, project, run_id, key, external_id, actor, confirmed_absent=False):
        with self.project_lock(project):
            state = self.state(project, run_id)
            record = next((p for p in reversed(state["publications"])
                           if p["key"] == key and p["status"] in {"pending", "uncertain"}), None)
            if record is None:
                raise ValueError("No pending/uncertain publication")
            if not external_id and not confirmed_absent:
                raise ValueError("Provide the verified external id or explicitly confirm remote absence")
            record.update(status="published" if external_id else "failed", external_id=external_id, reconciled_by=actor)
            state["history"].append(dict(action="reconcile", actor=actor, publication=key, external_id=external_id, time=time.time()))
            self.save(project, state)
            return state
