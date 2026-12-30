import csv
import io
import time

import pytest

from sdlc.llm import MockLLM
from sdlc.validation import GenerateRequest
from sdlc.workbench_api import service


def wait_for_job(client, project, job_id):
    for _ in range(500):
        jobs = client.get(f"/projects/{project}/jobs").json()
        job = next(item for item in jobs if item["id"] == job_id)
        if job["status"] in {"completed", "failed", "interrupted"}:
            return job
        time.sleep(0.01)
    raise AssertionError("Background job did not finish")


def assert_completed_steps(job, *stages):
    assert job["status"] == "completed", job
    assert [(event["stage"], event["status"]) for event in job["events"]] == [
        (stage, "completed") for stage in (*stages, "completed")
    ]


def test_selected_requirements_create_one_story_or_task_and_tests_are_separate(client, monkeypatch):
    project = client.post("/projects", json={"name": "Selected work items"}).json()["id"]
    base = f"/projects/{project}"
    document = b"""# Invoice workflow

FR-1: The system must validate the invoice number.
FR-2: The system must flag duplicate invoices.
FR-3: The system must archive invoices after approval.
"""
    assert client.post(base + "/documents", files={"file": ("invoices.md", document)}).is_success
    submitted = client.post(base + "/requirements/jobs", json={"mode": "document"}).json()
    extracted = wait_for_job(client, project, submitted["id"])
    assert_completed_steps(extracted, "selecting sources", "extracting requirements",
                           "analyzing requirements", "saving requirements")
    path = base + "/runs/" + extracted["run_id"]
    initial = client.get(path).json()
    requirements = initial["run"]["requirements"]
    selected = [item["id"] for item in requirements[:2]]
    assert len(requirements) == 3
    revision = initial["revision"]
    selection = {"revision": revision, "requirement_ids": selected}
    task_request = {**selection, "title": "Validate incoming invoices",
                    "description": "Check invoice numbers and flag duplicates."}
    for invalid in ([selected[0], selected[0]], ["unknown"]):
        assert client.post(path + "/stories/jobs", json={**selection, "requirement_ids": invalid}).status_code == 409

    def decide(requirement, decision):
        response = client.post(path + "/decisions", json={
            "revision": revision, "kind": "requirements", "artifact_id": requirement,
            "decision": decision, "actor": "Teacher",
        })
        assert response.is_success, response.text

    for approved_first in (False, True):
        if approved_first:
            decide(selected[0], "approved")
        for endpoint, body in (("/stories/jobs", selection), ("/tasks/draft", selection), ("/tasks", task_request)):
            response = client.post(path + endpoint, json=body)
            assert response.status_code == 409, response.text
            assert "Approve every selected requirement" in response.json()["detail"]

    decide(selected[1], "rejected")
    assert client.post(path + "/tasks", json=task_request).status_code == 409
    decide(selected[1], "approved")
    draft = client.post(path + "/tasks/draft", json=selection)
    assert draft.is_success, draft.text
    content = draft.json()
    for field in ("title", "description"):
        assert "invoice number" in content[field]
        assert "duplicate invoices" in content[field]
        assert "archive" not in content[field]
    assert not client.get(path).json().get("tasks")

    with monkeypatch.context() as patch:
        attempts = []

        def incomplete_draft(prompt, payload):
            attempts.append(payload["requirements"])
            return {"title": "Validate invoice numbers", "details": {"R1": "Validate the invoice number."}}

        patch.setattr(MockLLM, "_task_draft", staticmethod(incomplete_draft))
        incomplete = client.post(path + "/tasks/draft", json=selection)
        assert incomplete.status_code == 502, incomplete.text
        assert len(attempts) == 2
        assert set(attempts[0]) == {"R1", "R2"}
        assert not client.get(path).json().get("tasks")

    task = client.post(path + "/tasks", json={**selection, **content, "title": "Validate and deduplicate invoices"})
    assert task.status_code == 201, task.text
    assert task.json()["tasks"][0]["requirement_ids"] == selected
    assert task.json()["tasks"][0]["title"] == "Validate and deduplicate invoices"
    assert task.json()["run"]["stories"] == task.json()["run"]["test_cases"] == []
    exported = client.get(path + "/export/tasks")
    assert exported.is_success, exported.text
    task_row, = list(csv.DictReader(io.StringIO(exported.text)))
    assert task_row["title"] == "Validate and deduplicate invoices"
    assert task_row["description"] == content["description"]
    assert task_row["requirement_ids"].split(",") == selected

    with monkeypatch.context() as patch:
        def fail_story(*args, **kwargs):
            raise RuntimeError("Model unavailable")

        patch.setattr("sdlc.workbench.UserStoryAgent.run", fail_story)
        response = client.post(path + "/stories/jobs", json=selection)
        assert response.status_code == 202, response.text
        failed = wait_for_job(client, project, response.json()["id"])
        assert failed["status"] == "failed"
        assert [(event["stage"], event["status"]) for event in failed["events"]] == [
            ("checking selected requirements", "completed"),
            ("drafting one story from the selected requirements", "failed"),
        ]

    response = client.post(path + "/stories/jobs", json=selection)
    assert response.status_code == 202, response.text
    generated = wait_for_job(client, project, response.json()["id"])
    assert_completed_steps(generated, "checking selected requirements",
                           "drafting one story from the selected requirements", "saving story")
    state = client.get(path).json()
    story, = state["run"]["stories"]
    revision = state["revision"]
    assert set(story["requirement_ids"]) == set(selected)
    assert state["run"]["requirements"] == requirements
    assert state["run"]["test_cases"] == []
    assert state["tasks"] == task.json()["tasks"]
    test_path = path + f"/stories/{story['id']}/tests/jobs"
    assert client.post(test_path, json={"revision": revision}).status_code == 409

    approval = client.post(path + "/decisions", json={
        "revision": revision, "kind": "stories", "artifact_id": story["id"],
        "decision": "approved", "actor": "Teacher",
    })
    assert approval.is_success, approval.text
    response = client.post(test_path, json={"revision": revision})
    assert response.status_code == 202, response.text
    tested = wait_for_job(client, project, response.json()["id"])
    assert_completed_steps(tested, "checking story and criteria", "drafting tests for the approved story",
                           "saving test cases")
    complete = client.get(path).json()
    assert complete["run"]["test_cases"]
    assert {case["story_id"] for case in complete["run"]["test_cases"]} == {story["id"]}
    assert complete["approvals"] == approval.json()["approvals"]
    assert client.post(test_path, json={"revision": complete["revision"]}).status_code == 409

    events = client.get(base + "/history").json()
    titles = [event["title"] for event in events]
    assert titles[:2] == ["Test cases added", "Story approved"]
    assert titles.count("Story added") == titles.count("Document uploaded") == titles.count("Task saved") == 1
    assert {"Requirements extracted", "Requirement approved", "Requirement rejected", "CSV exported"} <= set(titles)
    assert events[0]["at"] > 0
    assert next(event for event in events if event["title"] == "Task saved")["item"] == task_row["title"]


def test_task_edit_approval_and_linked_story_test_workflow(client):
    project = client.post("/projects", json={"name": "Task review workflow"}).json()["id"]
    base = f"/projects/{project}"
    assert client.post(
        base + "/documents",
        files={"file": ("task-flow.md", b"# Account access\n\nFR-1: The system must validate account recovery requests.")},
    ).is_success
    extraction = client.post(base + "/requirements/jobs", json={"mode": "document"}).json()
    extracted = wait_for_job(client, project, extraction["id"])
    assert extracted["status"] == "completed", extracted
    path = base + "/runs/" + extracted["run_id"]
    state = client.get(path).json()
    requirement, = state["run"]["requirements"]
    response = client.post(path + "/decisions", json={
        "revision": state["revision"], "kind": "requirements", "artifact_id": requirement["id"],
        "decision": "approved", "actor": "teacher",
    })
    assert response.is_success, response.text

    state = response.json()
    response = client.post(path + "/tasks", json={
        "revision": state["revision"], "requirement_ids": [requirement["id"]],
        "title": "Initial task", "description": "Initial task detail.",
    })
    assert response.status_code == 201, response.text
    task = response.json()["tasks"][0]
    assert task["status"] == "draft" and task["version"] == 1

    state = response.json()
    edited = client.put(path + f"/tasks/{task['id']}", json={
        "revision": state["revision"], "title": "Validate recovery request",
        "description": "Validate required recovery fields and reject invalid requests.",
    })
    assert edited.is_success, edited.text
    task = edited.json()["tasks"][0]
    assert task["status"] == "draft" and task["version"] == 2
    assert task["title"] == "Validate recovery request"

    state = edited.json()
    rejected = client.post(path + f"/tasks/{task['id']}/decisions", json={
        "revision": state["revision"], "decision": "rejected", "comment": "Revise the description.",
    })
    assert rejected.is_success, rejected.text
    task = rejected.json()["tasks"][0]
    assert task["status"] == "rejected"

    state = rejected.json()
    assert client.post(path + f"/tasks/{task['id']}/story/jobs", json={
        "revision": state["revision"],
    }).status_code == 409
    approved = client.post(path + f"/tasks/{task['id']}/decisions", json={
        "revision": state["revision"], "decision": "approved", "comment": "Looks good.",
    })
    assert approved.is_success, approved.text

    state = approved.json()
    submitted = client.post(path + f"/tasks/{task['id']}/story/jobs", json={
        "revision": state["revision"],
    })
    assert submitted.status_code == 202, submitted.text
    job = wait_for_job(client, project, submitted.json()["id"])
    assert_completed_steps(job, "checking approved task", "drafting a linked story from the approved task",
                           "saving story")

    state = client.get(path).json()
    task = state["tasks"][0]
    story = next(item for item in state["run"]["stories"] if item["id"] == task["story_id"])
    assert task["status"] == "approved"
    assert story["requirement_ids"] == task["requirement_ids"]
    assert client.post(path + f"/stories/{story['id']}/tests/jobs", json={
        "revision": state["revision"],
    }).status_code == 409

    approved_story = client.post(path + "/decisions", json={
        "revision": state["revision"], "kind": "stories", "artifact_id": story["id"],
        "decision": "approved", "actor": "teacher",
    })
    assert approved_story.is_success, approved_story.text
    tests_job = client.post(path + f"/stories/{story['id']}/tests/jobs", json={
        "revision": approved_story.json()["revision"],
    })
    assert tests_job.status_code == 202, tests_job.text
    tests_result = wait_for_job(client, project, tests_job.json()["id"])
    assert tests_result["status"] == "completed", tests_result
    complete = client.get(path).json()
    assert complete["tasks"][0]["story_id"] == story["id"]
    assert complete["run"]["test_cases"]
    assert {case["story_id"] for case in complete["run"]["test_cases"]} == {story["id"]}

    edited_again = client.put(path + f"/tasks/{task['id']}", json={
        "revision": complete["revision"], "title": "Updated recovery task",
        "description": "Recheck the recovery workflow after requirements are validated.",
    })
    assert edited_again.is_success, edited_again.text
    refreshed = edited_again.json()
    assert refreshed["tasks"][0]["status"] == "draft"
    assert "story_id" not in refreshed["tasks"][0]
    assert not refreshed["run"]["test_cases"]
    assert refreshed["approvals"].get(f"stories:{story['id']}") is None

    events = client.get(base + "/history").json()
    assert any(event["title"] == "Task approved" and event["item"] == task["title"] for event in events)
    assert any(event["title"] == "Task rejected" for event in events)
    assert any(event["title"] == "Task edited" for event in events)


def test_approved_task_generates_direct_test_cases(client, monkeypatch):
    project = client.post("/projects", json={"name": "Direct task tests"}).json()["id"]
    base = f"/projects/{project}"
    document = b"# Invoices\n\nFR-1: The system must reject duplicate invoices."
    assert client.post(base + "/documents", files={"file": ("billing.md", document)}).is_success
    submitted = client.post(base + "/requirements/jobs", json={"mode": "document"}).json()
    path = base + "/runs/" + wait_for_job(client, project, submitted["id"])["run_id"]
    state = client.get(path).json()
    requirement, = state["run"]["requirements"]

    def approve(kind, artifact_id, revision):
        return client.post(path + "/decisions", json={
            "revision": revision, "kind": kind, "artifact_id": artifact_id,
            "decision": "approved", "actor": "teacher",
        })

    assert approve("requirements", requirement["id"], state["revision"]).is_success
    task_content = {"title": "Detect duplicate invoices", "description": "Reject a repeated invoice number."}
    created = client.post(path + "/tasks", json={
        **task_content, "revision": state["revision"], "requirement_ids": [requirement["id"]],
    })
    assert created.status_code == 201, created.text
    state = created.json()
    task, = state["tasks"]
    task_path = path + f"/tasks/{task['id']}"
    endpoint = task_path + "/tests/jobs"
    assert client.post(endpoint, json={"revision": state["revision"]}).status_code == 409
    approved = client.post(task_path + "/decisions", json={"decision": "approved", "revision": state["revision"]})
    assert approved.is_success, approved.text
    revision = approved.json()["revision"]
    assert client.post(endpoint, json={"revision": state["revision"]}).status_code == 409

    with monkeypatch.context() as patch:
        patch.setattr(MockLLM, "_task_tests", staticmethod(lambda prompt, payload: {"test_cases": [{
            "title": "Outside the task", "steps": ["Check the result"], "expected": "Success", "covers": [99],
        }]}))
        response = client.post(endpoint, json={"revision": revision})
        assert response.status_code == 202, response.text
        failed = wait_for_job(client, project, response.json()["id"])
        assert failed["status"] == "failed" and failed["failed_stage"] == "drafting tests for the approved task"
        assert client.get(path).json()["run"]["test_cases"] == []

    response = client.post(endpoint, json={"revision": revision})
    assert response.status_code == 202, response.text
    assert_completed_steps(wait_for_job(client, project, response.json()["id"]),
                           "checking task and requirements", "drafting tests for the approved task", "saving test cases")
    state = client.get(path).json()
    assert state["run"]["stories"] == []
    case, = state["run"]["test_cases"]
    assert case["task_id"] == task["id"] and "story_id" not in case
    assert case["requirement_ids"] == [requirement["id"]]
    assert case["sources"] == [requirement["sources"][0]["chunk_id"]]
    assert state["run"]["requirement_coverage"]["traceability"][0]["test_case_ids"] == [case["id"]]
    assert client.post(endpoint, json={"revision": state["revision"]}).status_code == 409
    exported, = csv.DictReader(io.StringIO(client.get(path + "/export/test_cases").text))
    assert exported["task_id"] == task["id"]
    assert approve("test_cases", case["id"], state["revision"]).is_success
    published = client.post(path + "/publish", json={"target": "testrail", "mode": "mock"})
    assert published.is_success and published.json()[0]["status"] == "published"

    regenerated = client.post(path + "/regenerate", json={"test_case_ids": [case["id"]], "actor": "teacher"})
    assert regenerated.is_success, regenerated.text
    state = regenerated.json()
    replacement, = state["run"]["test_cases"]
    assert replacement["task_id"] == task["id"] and replacement["id"] != case["id"]
    assert state["approvals"].get(f"test_cases:{case['id']}") is None

    edited = client.put(task_path, json={**task_content, "description": "Compare invoice identifiers.",
                                        "revision": state["revision"]})
    assert edited.is_success, edited.text
    assert edited.json()["run"]["test_cases"] == []
    assert edited.json()["tasks"][0]["status"] == "draft"


def test_project_history_records_document_jobs_and_deletion(client):
    project = client.post("/projects", json={"name": "Project activity"}).json()["id"]
    other = client.post("/projects", json={"name": "Other project"}).json()["id"]
    base = f"/projects/{project}"
    response = client.post(base + "/documents/jobs", files={"file": ("library.md", b"# Library\n\nThe system must record returns.")})
    assert response.is_success, response.text
    job = wait_for_job(client, project, response.json()["id"])
    assert job["status"] == "completed", job
    assert client.delete(base + "/documents/library.md").is_success

    events = client.get(base + "/history").json()
    assert [event["title"] for event in events] == ["Document deleted", "Document uploaded", "Project created"]
    assert events[0]["item"] == events[1]["item"] == "library.md"
    assert events[1]["detail"] == "BRD · Version 1"
    assert events[0]["actor"] == events[1]["actor"] == "teacher"
    assert [event["title"] for event in client.get(f"/projects/{other}/history").json()] == ["Project created"]
    assert client.get(base + "/history", headers={"Authorization": ""}).status_code == 401


def test_saved_requirements_survive_restart_and_promote_without_extracting(client, monkeypatch):
    from pathlib import Path

    from sdlc import workbench_api
    from sdlc.agents.coordinator import Coordinator
    from sdlc.workbench import Workbench

    project = client.post("/projects", json={"name": "Requirements review"}).json()["id"]
    other = client.post("/projects", json={"name": "Separate classroom"}).json()["id"]
    base = f"/projects/{project}"
    with Path("sample_docs/sample_brd.md").open("rb") as source:
        assert client.post(base + "/documents", files={"file": ("brd.md", source)}).is_success
    response = client.post(base + "/requirements/jobs", json={"mode": "document", "analyze": False})
    assert response.is_success, response.text
    extraction = wait_for_job(client, project, response.json()["id"])
    assert extraction["status"] == "completed", extraction
    run_id = extraction["run_id"]
    path = base + f"/runs/{run_id}"
    initial = client.get(path).json()
    assert initial["requirements_only"] and not initial["run"]["stories"]
    assert initial["run"]["scope"]["mode"] == "document"
    assert initial["run"]["citations"] and not initial["extraction"]["analysis_performed"]
    assert client.get(f"/projects/{other}/runs/{run_id}").status_code == 404
    assert client.post(f"/projects/{other}/runs/{run_id}/generate/jobs", json={"revision": 1}).status_code == 404

    original = service()
    original.executor.shutdown(wait=True)
    original.coordinator(project).store.close()
    restarted = Workbench(original.settings)
    monkeypatch.setitem(workbench_api._services, str(restarted.settings.data_dir.resolve()), restarted)
    assert client.get(path).json() == initial
    assert client.get(base + "/runs").json()[0]["requirements_only"] is True

    first, second = initial["run"]["requirements"][:2]
    for requirement in (first, second):
        assert client.post(path + "/decisions", json={
            "kind": "requirements", "artifact_id": requirement["id"], "decision": "approved",
            "revision": 1, "actor": "Teacher", "comment": "",
        }).is_success
    edited = client.put(path + f"/artifacts/requirements/{first['id']}", json={
        "payload": {"text": first["text"] + " Confirmed by reviewer."}, "revision": 1, "actor": "Teacher",
    }).json()
    approval_key = f"requirements:{second['id']}"
    assert set(edited["approvals"]) == {approval_key}
    assert edited["run"]["requirements"][0]["sources"] == first["sources"]

    def must_not_extract(*args, **kwargs):
        pytest.fail("Continuing a saved snapshot must not invoke requirement extraction")

    monkeypatch.setattr(Coordinator, "extract_requirements", must_not_extract)
    analysis = client.post(path + "/requirements/analysis/jobs", json={"revision": edited["revision"]})
    assert analysis.is_success, analysis.text
    assert_completed_steps(wait_for_job(client, project, analysis.json()["id"]),
                           "analyzing requirements", "saving analysis")
    reviewed = client.get(path).json()
    assert reviewed["extraction"]["analysis_performed"]
    assert reviewed["approvals"] == edited["approvals"]
    assert reviewed["run"]["requirements"] == edited["run"]["requirements"]

    response = client.post(path + "/generate/jobs", json={"revision": reviewed["revision"], "max_stories": 2})
    assert response.is_success, response.text
    generated = wait_for_job(client, project, response.json()["id"])
    assert generated["status"] == "completed", generated
    assert generated["run_id"] == run_id
    complete = client.get(path).json()
    assert not complete["requirements_only"]
    assert complete["run"]["stories"] and complete["run"]["test_cases"]
    for key in ("requirements", "citations", "scope"):
        assert complete["run"][key] == reviewed["run"][key]
    assert complete["approvals"] == reviewed["approvals"]
    assert complete["versions"][approval_key] == reviewed["versions"][approval_key]
    assert client.post(path + "/generate/jobs", json={"revision": complete["revision"]}).status_code == 409
    assert client.get(path).json() == complete
    restarted.executor.shutdown(wait=True)
    restarted.coordinator(project).store.close()


def test_query_snapshot_checks_source_scope_and_reextraction_keeps_prior_approval(client):
    project = client.post("/projects", json={"name": "Source scope"}).json()["id"]
    base = f"/projects/{project}"
    source = b"# Library\n\nFR-1: The library system must record each returned book."
    assert client.post(base + "/documents", files={"file": ("library.md", source)}).is_success
    request = {"mode": "query", "query": "returned book", "doc": "library.md", "analyze": True}
    response = client.post(base + "/requirements/jobs", json=request)
    assert response.is_success, response.text
    job = wait_for_job(client, project, response.json()["id"])
    assert job["status"] == "completed", job
    path = base + "/runs/" + job["run_id"]
    state = client.get(path).json()
    assert state["run"]["scope"]["mode"] == "query"
    assert state["run"]["scope"]["query"] == request["query"]
    requirement = state["run"]["requirements"][0]
    assert {citation["doc"] for citation in requirement["sources"]} == {"library.md"}
    approve = {"kind": "requirements", "artifact_id": requirement["id"], "decision": "approved",
               "revision": 1, "actor": "Teacher", "comment": ""}
    before = client.post(path + "/decisions", json=approve).json()

    assert client.post(base + "/documents", files={"file": ("unrelated.md", source)}).is_success
    assert client.get(path + "/impact").json()["extraction_stale"] is False
    assert client.post(path + "/generate/jobs", json={"revision": 1, "query": "different scope"}).status_code == 422

    assert client.post(base + "/documents", files={"file": (
        "library.md", source.replace(b"each returned book", b"each returned book by its ID"),
    )}).is_success
    impact = client.get(path + "/impact").json()
    assert impact["extraction_stale"] and impact["requirement_ids"] == [requirement["id"]]
    assert client.post(path + "/generate/jobs", json={"revision": 1}).status_code == 409
    assert client.post(path + "/decisions", json=approve).status_code == 409
    archived = client.get(base + "/sources/" + requirement["sources"][0]["chunk_id"]).json()
    assert archived["metadata"]["version"] == 1

    fresh = client.post(base + "/requirements/jobs", json=request)
    assert wait_for_job(client, project, fresh.json()["id"])["run_id"] != job["run_id"]
    assert client.get(path).json() == before

    invalid = client.post(base + "/requirements/jobs", json={"mode": "document", "doc": "missing.md"})
    failed = wait_for_job(client, project, invalid.json()["id"])
    assert failed["status"] == "failed" and failed["failed_stage"] == "selecting sources"
    assert len(client.get(base + "/runs").json()) == 2


def test_project_knowledge_workflow(client):
    project = client.post("/projects", json={"name": "Knowledge classroom"}).json()["id"]
    other = client.post("/projects", json={"name": "Separate project"}).json()["id"]
    base = f"/projects/{project}"
    name = "Intake notes.md"
    old = b"# Intake\n\nFR-1: The portal must accept a password reset request."
    assert client.post(f"{base}/documents", files={"file": (name, old)}, data={"doc_type": "PRD"}).is_success

    for mode in ("vector", "keyword", "hybrid"):
        response = client.post(f"{base}/search", json={
            "query": "password reset", "mode": mode, "k": 1, "doc": name,
            "doc_type": "PRD", "section": "Intake", "version": 1, "requirement_ref": "FR-1",
            "min_score": 0, "rerank": False, "include_neighbors": True, "token_budget": 1024,
        })
        assert response.is_success, response.text
        hit, = response.json()
        assert "password reset" in hit["text"] and hit["version"] == 1
        assert hit["scores"]["relevance"] > 0
        assert hit["is_neighbor"] is False
    chunk_id = hit["chunk_id"]

    extract = client.post(f"{base}/requirements/extract", json={
        "mode": "document", "doc": name, "analyze": False,
    })
    assert extract.is_success, extract.text
    report = extract.json()
    assert not report["analysis_performed"] and len(report["requirements"]) == 1
    analysis = client.post(f"{base}/requirements/analyze", json={"requirements": report["requirements"]})
    assert analysis.is_success, analysis.text
    assert analysis.json()["requirements"] == report["requirements"]
    assert "findings" in analysis.json()
    assert client.get(f"/projects/{other}/sources/{chunk_id}").status_code == 404

    replacement = old.replace(b"accept", b"validate")
    assert client.post(f"{base}/documents", files={"file": (name, replacement)}).is_success
    versions = client.get(f"{base}/documents/Intake%20notes.md/versions").json()
    assert [(row["version"], row["active"]) for row in versions] == [(1, False), (2, True)]
    citation = client.get(f"{base}/sources/{chunk_id}").json()
    assert citation["metadata"]["version"] == 1
    assert "accept a password" in citation["text"]
    originals = service()._originals_directory(project, name)
    assert (originals / "v1.md").read_bytes() == old
    assert (originals / "v2.md").read_bytes() == replacement
    assert not service().upload_directory(other).exists()

    evaluation = client.post("/retrieval/evaluate", json={"mode": "all", "k": 2})
    assert evaluation.is_success
    assert set(evaluation.json()["results"]) == {"hybrid", "vector", "keyword"}
    for result in evaluation.json()["results"].values():
        assert result["k"] == 2
        assert result["metrics"].keys() == {"precision_at_k", "recall_at_k", "mrr"}

    feedback = "Use audit-friendly titles"
    assert client.post(f"{base}/feedback", json={"text": feedback}).json() == {"stored": True}
    assert any(note["text"] == feedback for note in service().coordinator(project).long.notes)
    assert not service().coordinator(other).long.notes
    assert client.delete(f"{base}/documents/Intake%20notes.md").is_success
    assert not originals.exists()


def test_project_exports_use_the_current_reviewed_snapshot(client):
    project = client.post("/projects", json={"name": "Export classroom"}).json()["id"]
    other = client.post("/projects", json={"name": "Separate project"}).json()["id"]
    bench = service()
    bench.coordinator(project).ingest_file("sample_docs/sample_brd.md")
    snapshot = bench.generate(project, GenerateRequest(mode="document", max_stories=1))
    run = snapshot["run"]["run_id"]
    story = snapshot["run"]["stories"][0]["id"]
    path = f"/projects/{project}/runs/{run}"
    edit = client.put(f"{path}/artifacts/stories/{story}", json={
        "payload": {"title": "Human-reviewed title"}, "revision": snapshot["revision"], "actor": "Teacher",
    })
    assert edit.is_success, edit.text
    for kind in ("stories", "test_cases", "requirements", "findings", "traceability"):
        response = client.get(f"{path}/export/{kind}")
        assert response.is_success and response.headers["content-type"].startswith("text/plain")
        saved = bench.run_artifact(project, run, "exports") / f"{kind}.csv"
        assert saved.read_bytes() == response.content
        if kind == "stories":
            assert next(csv.DictReader(io.StringIO(response.text)))["title"] == "Human-reviewed title"
    assert client.get(f"{path}/export/unknown").status_code == 400
    assert client.get(f"/projects/{other}/runs/{run}/export/stories").status_code == 404


def test_async_document_ingestion_persists_real_stages_and_index_result(client):
    project = client.post("/projects", json={"name": "Ingestion progress"}).json()["id"]
    name = "progress.md"
    content = b"# Login\n\nFR-1: The system must validate a password reset request."
    response = client.post(
        f"/projects/{project}/documents/jobs",
        files={"file": (name, content)},
        data={"doc_type": "PRD"},
    )
    assert response.status_code == 202, response.text
    submitted = response.json()
    assert submitted["kind"] == "ingestion"
    job = wait_for_job(client, project, submitted["id"])
    assert job["status"] == "completed", job
    assert [event["stage"] for event in job["events"]] == [
        "uploading", "parsing", "chunking", "embedding_generation",
        "vector_indexing", "bm25_indexing", "completed",
    ]
    result = job["result"]
    assert result["document"] == name and result["doc_type"] == "PRD"
    assert result["version"] == 1 and result["chunks"] > 0
    assert result["embedding_model"] == "offline-fixture"
    assert result["embedding_dimensions"] == 4096
    assert result["indexing"] == {"vector": "ready", "bm25": "ready"}
    assert result["processing_time_seconds"] >= 0
    coordinator = service().coordinator(project)
    assert coordinator.store.indexing_status(name) == result["indexing"]
    assert name in coordinator.store.docs()
    archive = service()._originals_directory(project, name) / "v1.md"
    assert archive.read_bytes() == content


def test_failed_async_ingestion_keeps_previous_document_ready(client, monkeypatch):
    project = client.post("/projects", json={"name": "Failed ingestion"}).json()["id"]
    base = f"/projects/{project}"
    name = "stable.md"
    original = b"# Login\n\nFR-1: The system must validate a password reset request."
    assert client.post(f"{base}/documents", files={"file": (name, original)}).is_success
    coordinator = service().coordinator(project)

    def fail_parse(*args, **kwargs):
        raise ValueError("Unsupported document content")

    monkeypatch.setattr("sdlc.ingestion.parsers.parse_document", fail_parse)
    response = client.post(
        f"{base}/documents/jobs",
        files={"file": (name, b"invalid replacement")},
    )
    assert response.status_code == 202, response.text
    job = wait_for_job(client, project, response.json()["id"])
    assert job["status"] == "failed"
    assert job["stage"] == "failed" and job["failed_stage"] == "parsing"
    assert "Unsupported document content" in job["error"]
    assert job["events"][-1]["status"] == "failed"
    assert coordinator.store.docs()[name]["version"] == 1
    assert coordinator.store.indexing_status(name) == {"vector": "ready", "bm25": "ready"}
    archives = service().upload_directory(project).rglob("*.md")
    assert [path.read_bytes() for path in archives] == [original]


@pytest.mark.parametrize("override", [None, "true", "false"])
def test_project_upload_forwards_ocr_setting(client, monkeypatch, override):
    from sdlc.ingestion import parsers

    original = parsers.parse_document
    settings_seen = []

    def fake_pdf(path, settings):
        assert path.suffix == ".pdf"
        settings_seen.append(settings.ocr_enabled)
        return original("sample_docs/sample_brd.md", settings)

    monkeypatch.setattr(parsers, "parse_document", fake_pdf)
    project = client.post("/projects", json={"name": "OCR classroom"}).json()["id"]
    coordinator = service().coordinator(project)
    monkeypatch.setattr(coordinator.s, "ocr_enabled", True)
    data = {"doc_type": "PRD"}
    if override is not None:
        data["ocr"] = override
    response = client.post(f"/projects/{project}/documents", files={"file": ("scan.pdf", b"PDF fixture")}, data=data)
    assert response.is_success, response.text
    assert settings_seen == [override != "false"]
    assert coordinator.s.ocr_enabled is True
