"""Thin project routes; business rules stay in Workbench."""
import logging
import shutil
import tempfile
from pathlib import Path
from threading import RLock
from typing import Literal

from fastapi import APIRouter, Depends, File, UploadFile, Form, HTTPException
from fastapi.responses import PlainTextResponse, Response
from pydantic import Field

from .agents.base import LLMResponseError
from .auth import require_user
from . import activity, delivery, engineering
from .engineering import DeliveryTarget, GitHubRequest, StageRequest, StoryAssignment
from .integrations.factory import IntegrationConfigError
from .integrations.base import to_csv
from .models import RequirementAnalysisReport, RunResult, TaskContent, Text, ValidatedModel
from .persistence import write_json, write_text
from .storage import safe_path
from .validation import (AnalyzeRequest, GenerateFromRequirementsRequest, GenerateRequest, RequirementRequest,
                         RequirementSelection, SearchRequest, SnapshotRevision, TaskRequest, metadata_filters,
                         retrieval_options)
from .workbench import Workbench

router = APIRouter(prefix="/projects", tags=["workbench"])
_services, _lock = {}, RLock()
logger = logging.getLogger(__name__)


def service():
    from .api import coord
    key = str(coord.s.data_dir.resolve())
    with _lock:
        if key not in _services:
            _services[key] = Workbench(coord.s)
        return _services[key]


def invoke(action):
    try:
        return action()
    except FileNotFoundError as error:
        raise HTTPException(404, str(error))
    except IntegrationConfigError as error:
        raise HTTPException(400, str(error))
    except ValueError as error:
        raise HTTPException(409, str(error))
    except LLMResponseError as error:
        raise HTTPException(502, str(error))


class ProjectReq(ValidatedModel):
    name: Text


class DecisionReq(ValidatedModel):
    kind: Literal["requirements", "stories", "test_cases"]
    artifact_id: Text
    decision: Literal["approved", "rejected", "draft"]
    revision: int = Field(strict=True, ge=1)
    actor: Text
    comment: str = ""


class EditReq(ValidatedModel):
    payload: dict
    revision: int = Field(strict=True, ge=1)
    actor: Text
    comment: str = ""


class TaskEditReq(ValidatedModel):
    revision: int = Field(strict=True, ge=1)
    title: Text = Field(max_length=200)
    description: Text = Field(max_length=4000)
    comment: str = ""


class TaskDecisionReq(ValidatedModel):
    revision: int = Field(strict=True, ge=1)
    decision: Literal["approved", "rejected"]
    comment: str = ""


class RegenerateReq(ValidatedModel):
    requirement_ids: list[Text] = Field(default_factory=list)
    story_ids: list[Text] = Field(default_factory=list)
    test_case_ids: list[Text] = Field(default_factory=list)
    actor: Text


class PublishReq(ValidatedModel):
    target: Literal["jira", "testrail"]
    mode: Literal["mock", "real"] | None = None


class SettingsReq(ValidatedModel):
    integration_mode: Literal["mock", "real"]


class ReconcileReq(ValidatedModel):
    key: Text
    external_id: Text | None = None
    confirmed_absent: bool = False
    actor: Text


def _save_upload(file):
    if not file.filename or Path(file.filename).name != file.filename or "\\" in file.filename:
        raise ValueError("Use a plain filename")
    with tempfile.NamedTemporaryFile(suffix=Path(file.filename).suffix, delete=False) as stream:
        path = Path(stream.name)
        try:
            shutil.copyfileobj(file.file, stream)
        except BaseException:
            stream.close()
            path.unlink(missing_ok=True)
            raise
    return path


@router.get("")
def projects():
    return service().projects()


@router.post("")
def create(req: ProjectReq, user=Depends(require_user)):
    return invoke(lambda: service().create(req.name, user["sub"]))


@router.get("/{project}/settings")
def settings(project: str):
    return invoke(lambda: service().read(service().path(project) / "project.json"))


@router.put("/{project}/settings")
def update_settings(project: str, req: SettingsReq, user=Depends(require_user)):
    def update():
        bench = service()
        with bench.project_lock(project):
            path = bench.path(project) / "project.json"
            data = bench.read(path)
            if data["settings"] == req.model_dump():
                return data
            data["settings"] = req.model_dump()
            write_json(path, data)
            activity.record(bench, project, "Integration settings updated", actor=user["sub"], detail=req.integration_mode)
            return data
    return invoke(update)


@router.get("/{project}/documents")
def documents(project: str):
    return invoke(lambda: service().coordinator(project).store.docs())


@router.post("/{project}/documents")
def upload(project: str, file: UploadFile = File(...), doc_type: str = Form("BRD"),
           ocr: bool | None = Form(None), user=Depends(require_user)):
    def ingest():
        if doc_type not in {"BRD", "PRD", "Test", "Other"}:
            raise ValueError("Invalid document type")
        bench = service()
        with bench.project_lock(project):
            path = _save_upload(file)
            try:
                count = bench.ingest_document(project, path, doc_type, file.filename, ocr=ocr)
                indexed = bench.coordinator(project).store.docs()
                activity.record(bench, project, "Document uploaded", item=file.filename, actor=user["sub"],
                                detail=f"{doc_type} · Version {indexed[file.filename]['version']}")
                return {"chunks": count, "documents": indexed}
            finally:
                path.unlink(missing_ok=True)
    return invoke(ingest)


@router.post("/{project}/documents/jobs", status_code=202)
def upload_job(project: str, file: UploadFile = File(...), doc_type: str = Form("BRD"),
               ocr: bool | None = Form(None), user=Depends(require_user)):
    def submit():
        if doc_type not in {"BRD", "PRD", "Test", "Other"}:
            raise ValueError("Invalid document type")
        path = _save_upload(file)
        try:
            logger.info("Document upload received: %s", file.filename)
            return service().ingest_job(project, path, doc_type, file.filename, ocr, user["sub"])
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return invoke(submit)


@router.delete("/{project}/documents/{name}")
def delete_document(project: str, name: str, user=Depends(require_user)):
    def remove():
        bench = service()
        with bench.project_lock(project):
            removed = bench.delete_document(project, name)
            if removed:
                activity.record(bench, project, "Document deleted", item=name, actor=user["sub"])
            return {"removed_chunks": removed}
    return invoke(remove)


@router.post("/{project}/jobs")
def submit(project: str, req: GenerateRequest, user=Depends(require_user)):
    return invoke(lambda: service().job(project, req, user["sub"]))


@router.get("/{project}/jobs")
def jobs(project: str):
    return invoke(lambda: [service().read(safe_path(p)) for p in service().job_paths(project)])


@router.get("/{project}/history")
def history(project: str):
    return invoke(lambda: activity.timeline(service(), project))


@router.post("/{project}/requirements/jobs")
def extract_job(project: str, req: RequirementRequest, user=Depends(require_user)):
    return invoke(lambda: service().extraction_job(project, req, user["sub"]))


@router.post("/{project}/runs/{run}/requirements/analysis/jobs")
def analysis_job(project: str, run: str, req: SnapshotRevision, user=Depends(require_user)):
    return invoke(lambda: service().requirement_analysis_job(project, run, req.revision, user["sub"]))


@router.post("/{project}/runs/{run}/generate/jobs")
def continue_job(project: str, run: str, req: GenerateFromRequirementsRequest, user=Depends(require_user)):
    return invoke(lambda: service().continue_job(project, run, req, user["sub"]))


@router.post("/{project}/runs/{run}/stories/jobs", status_code=202)
def draft_selected_story(project: str, run: str, req: RequirementSelection, user=Depends(require_user)):
    return invoke(lambda: service().selected_story_job(project, run, req, user["sub"]))


@router.post("/{project}/runs/{run}/tasks/draft")
def draft_task(project: str, run: str, req: RequirementSelection, user=Depends(require_user)) -> TaskContent:
    def draft():
        bench = service()
        result = bench.draft_task(project, run, req)
        activity.record(bench, project, "Task drafted", item=result.title, actor=user["sub"])
        return result
    return invoke(draft)


@router.post("/{project}/runs/{run}/tasks", status_code=201)
def create_task(project: str, run: str, req: TaskRequest, user=Depends(require_user)):
    return invoke(lambda: service().create_task(project, run, req, user["sub"]))


@router.put("/{project}/runs/{run}/tasks/{task}")
def edit_task(project: str, run: str, task: str, req: TaskEditReq, user=Depends(require_user)):
    return invoke(lambda: service().update_task(
        project, run, task, TaskContent(title=req.title, description=req.description),
        req.revision, user["sub"], req.comment,
    ))


@router.post("/{project}/runs/{run}/tasks/{task}/decisions")
def decide_task(project: str, run: str, task: str, req: TaskDecisionReq, user=Depends(require_user)):
    return invoke(lambda: service().decide_task(
        project, run, task, req.decision, req.revision, user["sub"], req.comment,
    ))


@router.post("/{project}/runs/{run}/tasks/{task}/story/jobs", status_code=202)
def create_task_story(project: str, run: str, task: str, req: SnapshotRevision, user=Depends(require_user)):
    return invoke(lambda: service().task_story_job(project, run, task, req.revision, user["sub"]))


@router.post("/{project}/runs/{run}/stories/{story}/tests/jobs", status_code=202)
def draft_story_tests(project: str, run: str, story: str, req: SnapshotRevision, user=Depends(require_user)):
    return invoke(lambda: service().story_tests_job(project, run, story, req.revision, user["sub"]))


@router.post("/{project}/runs/{run}/tasks/{task}/tests/jobs", status_code=202)
def draft_task_tests(project: str, run: str, task: str, req: SnapshotRevision, user=Depends(require_user)):
    return invoke(lambda: service().task_tests_job(project, run, task, req.revision, user["sub"]))


@router.get("/{project}/runs")
def runs(project: str):
    return invoke(lambda: service().runs(project))


@router.get("/{project}/runs/{run}")
def state(project: str, run: str):
    return invoke(lambda: service().state(project, run))


@router.get("/{project}/runs/{run}/impact")
def impact(project: str, run: str):
    return invoke(lambda: service().impact(project, service().state(project, run)))


@router.get("/{project}/runs/{run}/export/{kind}", response_class=PlainTextResponse)
def export(project: str, run: str, kind: str, user=Depends(require_user)):
    from .api import format_artifact_csv

    def save_export():
        bench = service()
        with bench.project_lock(project):
            state = bench.state(project, run)
            if kind == "tasks":
                csv = to_csv([{"id": task["id"], "title": task["title"], "description": task["description"],
                               "requirement_ids": ",".join(task["requirement_ids"])} for task in state.get("tasks", [])])
            else:
                csv = format_artifact_csv(RunResult.model_validate(state["run"]), kind)
            write_text(safe_path(bench.run_artifact(project, run, "exports") / f"{kind}.csv"), csv)
            activity.record(bench, project, "CSV exported", actor=user["sub"], item=kind.replace("_", " ").capitalize())
            return csv

    return invoke(save_export)


@router.post("/{project}/runs/{run}/decisions")
def decision(project: str, run: str, req: DecisionReq):
    return invoke(lambda: service().decide(project, run, req.kind, req.artifact_id, req.decision, req.revision, req.actor, req.comment))


@router.put("/{project}/runs/{run}/artifacts/{kind}/{artifact}")
def edit(project: str, run: str, kind: str, artifact: str, req: EditReq):
    return invoke(lambda: service().update(project, run, kind, artifact, req.payload, req.revision, req.actor, req.comment))


@router.post("/{project}/runs/{run}/review")
def review(project: str, run: str):
    return invoke(lambda: service().review(project, run))


@router.post("/{project}/runs/{run}/regenerate")
def regenerate(project: str, run: str, req: RegenerateReq):
    return invoke(lambda: service().regenerate(project, run, req.requirement_ids, req.story_ids, req.actor, req.test_case_ids))


@router.post("/{project}/runs/{run}/publish")
def publish(project: str, run: str, req: PublishReq):
    def perform():
        bench = service()
        config = bench.read(bench.path(project) / "project.json")
        return bench.publish(project, run, req.target, req.mode or config["settings"]["integration_mode"])
    return invoke(perform)


@router.post("/{project}/runs/{run}/publications/reconcile")
def reconcile(project: str, run: str, req: ReconcileReq):
    return invoke(lambda: service().reconcile(project, run, req.key, req.external_id, req.actor, req.confirmed_absent))


@router.patch("/{project}")
def rename_project(project: str, req: ProjectReq, user=Depends(require_user)):
    def rename():
        bench = service()
        result = bench.rename(project, req.name)
        activity.record(bench, project, "Project renamed", actor=user["sub"], item=req.name)
        return result
    return invoke(rename)


@router.delete("/{project}")
def delete_project(project: str):
    return invoke(lambda: service().delete(project))


@router.get("/{project}/documents/{name}/versions")
def versions(project: str, name: str):
    return invoke(lambda: service().coordinator(project).store.versions(name))


@router.get("/{project}/sources/{chunk_id}")
def source(project: str, chunk_id: str):
    def get():
        chunk = service().coordinator(project).store.get_chunk(chunk_id)
        if chunk is None:
            raise FileNotFoundError("Source not found")
        return {"chunk_id": chunk.id, "text": chunk.text, "metadata": chunk.metadata}
    return invoke(get)


@router.post("/{project}/search")
def search(project: str, req: SearchRequest):
    return invoke(lambda: [{"text": h.chunk.text, "score": h.score, "scores": h.scores,
                           "is_neighbor": h.is_neighbor, **h.ref}
                           for h in service().coordinator(project).retriever.retrieve(
                               req.query, req.k, metadata_filters(req), **retrieval_options(req))])


@router.post("/{project}/requirements/extract")
def extract(project: str, req: RequirementRequest):
    return invoke(lambda: service().coordinator(project).extract_requirements(
        req.query, req.k, metadata_filters(req), req.mode, req.analyze, retrieval_options(req)))


@router.post("/{project}/requirements/analyze", response_model=RequirementAnalysisReport)
def analyze(project: str, req: AnalyzeRequest):
    return invoke(lambda: service().coordinator(project).analyze_requirements(req.requirements))


class FeedbackReq(ValidatedModel):
    text: Text


@router.post("/{project}/feedback")
def feedback(project: str, req: FeedbackReq, user=Depends(require_user)):
    def remember():
        with service().project_lock(project):
            service().coordinator(project).long.remember(req.text, kind="review_feedback")
            activity.record(service(), project, "Reviewer feedback saved", actor=user["sub"])
            return {"stored": True}
    return invoke(remember)


def delivery_target(story_id: str | None = None, task_id: str | None = None) -> DeliveryTarget | None:
    if story_id is not None and task_id is not None:
        raise HTTPException(422, "Select one story or task for delivery.")
    if task_id is not None:
        return DeliveryTarget("task", task_id)
    if story_id is not None:
        return DeliveryTarget("story", story_id)
    return None


@router.get("/{project}/runs/{run}/delivery")
def get_delivery(project: str, run: str, target: DeliveryTarget | None = Depends(delivery_target)):
    return invoke(lambda: engineering.get(service(), project, run, target))


@router.get("/{project}/runs/{run}/delivery/code.zip", response_class=Response)
def download_delivery_code(project: str, run: str, target: DeliveryTarget | None = Depends(delivery_target)):
    content = invoke(lambda: engineering.code_zip(service(), project, run, target))
    return Response(content, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="generated-code-{target.id if target else run}.zip"',
        "Cache-Control": "no-store",
    })


@router.get("/{project}/runs/{run}/delivery/code")
def get_project_code(project: str, run: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return invoke(lambda: engineering.project_code(service(), project, run))


@router.post("/{project}/runs/{run}/delivery")
def update_delivery(project: str, run: str, req: StageRequest,
                    target: DeliveryTarget | None = Depends(delivery_target), user=Depends(require_user)):
    return invoke(lambda: engineering.operate(service(), project, run, req, user["sub"], target))


@router.put("/{project}/runs/{run}/delivery/assignment")
def assign_story(project: str, run: str, req: StoryAssignment,
                 target: DeliveryTarget | None = Depends(delivery_target), user=Depends(require_user)):
    if target is None:
        raise HTTPException(422, "Select a story or task before assigning it.")
    return invoke(lambda: engineering.assign(service(), project, run, target, req, user["sub"]))


@router.post("/{project}/runs/{run}/delivery/pull-request")
def publish_delivery(project: str, run: str, req: GitHubRequest,
                     target: DeliveryTarget | None = Depends(delivery_target), user=Depends(require_user)):
    return invoke(lambda: engineering.publish(service(), project, run, req, user["sub"], target))


@router.get("/{project}/incidents")
def list_incidents(project: str):
    return invoke(lambda: delivery.incidents(service(), project))


@router.post("/{project}/incidents", status_code=201)
def create_incident(project: str, req: delivery.Incident, user=Depends(require_user)):
    return invoke(lambda: delivery.incidents(service(), project, user["sub"], req))


@router.patch("/{project}/incidents/{incident_id}")
def update_incident(project: str, incident_id: str, req: delivery.IncidentUpdate, user=Depends(require_user)):
    return invoke(lambda: delivery.incidents(service(), project, user["sub"], req, incident_id))
