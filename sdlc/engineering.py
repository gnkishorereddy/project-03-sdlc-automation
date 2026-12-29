"""Generate and approve development artifacts in a project-local workspace."""
import ast
import difflib
import hashlib
import json
import re
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import PureWindowsPath
from typing import Literal, TypedDict
from zipfile import ZIP_DEFLATED, ZipFile

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import Field

from .agents.base import BaseAgent
from .agents.prompts import DELIVERY_PROMPTS
from .integrations.github import draft_pull_request, mock_pull_request
from .memory import ShortTermMemory
from .models import Text, ValidatedModel
from .persistence import identifier, read_json, write_bytes, write_json, write_text
from .storage import safe_path
from .technical_design import Design, DetailedDesign, mock_design, validate_coverage
from .test_runner import run_tests
from .workbench import Workbench

Stage = Literal["design", "development", "review", "tests"]
STAGES = ("design", "development", "review", "tests")


class StageRequest(ValidatedModel):
    stage: Stage
    action: Literal["generate", "edit", "approve", "reject", "execute"]
    revision: int = Field(ge=0)
    artifact: dict | None = None


class GitHubRequest(ValidatedModel):
    revision: int = Field(ge=0)
    mode: Literal["mock", "real"]


class StoryAssignment(ValidatedModel):
    revision: int = Field(ge=0)
    assignee: Text | None = Field(max_length=80)


class Development(ValidatedModel):
    files: dict[str, str] = Field(min_length=1, max_length=8)


class Review(ValidatedModel):
    findings: list[Text] = Field(max_length=20)


class Trace(ValidatedModel):
    criterion_id: Text
    scenario: Literal["positive", "negative", "edge"]
    test: Text


class TestScripts(Development):
    trace: list[Trace] = Field(min_length=1, max_length=120)


class GeneratedFile(ValidatedModel):
    path: Text
    source: str


class GeneratedSource(ValidatedModel):
    files: list[GeneratedFile] = Field(min_length=1, max_length=8)


class GeneratedTests(GeneratedSource):
    trace: list[Trace] = Field(min_length=1, max_length=120)


SCHEMAS = {"design": Design, "development": Development, "review": Review, "tests": TestScripts}
RESPONSE_SCHEMAS = SCHEMAS | {"design": DetailedDesign, "development": GeneratedSource, "tests": GeneratedTests}
ENTRY_POINT = ast.dump(ast.parse("if __name__ == '__main__':\n    raise SystemExit(main())").body[0])


def _upstream(bench, project, run):
    state = bench.state(project, run)
    approvals = {}
    for kind in ("requirements", "stories"):
        items = state["run"][kind]
        approvals[kind] = {
            item["id"]: state["approvals"][f"{kind}:{item['id']}"]["time"]
            for item in items if bench._is_approved(state, kind, item["id"])
        }
    requirements = [dict(item, ref=f"R{index}") for index, item in enumerate(state["run"]["requirements"], 1)]
    stories = state["run"]["stories"]
    facts = {"requirements": requirements, "stories": stories, "scope": state["run"].get("scope")}
    scope = facts["scope"] or {}
    complete = (scope.get("mode") == "document" and scope.get("all_selected_chunks_processed")
                and set(scope.get("filters", {})) <= {"doc", "doc_type", "doc_id", "version"})
    if complete and "extraction" in state:
        try:
            bench._saved_extraction(project, state)
        except ValueError:
            complete = False
    documents = {source["doc"] for item in requirements for source in item["sources"]}
    documents.update(source["doc"] for source in state["run"].get("citations", {}).values() if source.get("doc"))
    design_scope = {
        "documents": sorted(documents),
        "requirements": [{"ref": item["ref"], "text": item["text"]} for item in requirements],
        "warning": None if complete else "Extract requirements from complete BRD/PRD documents before generating Technical Design. Leave Query blank.",
    }
    blockers = []
    if bench.impact(project, state)["requirement_ids"]:
        blockers.append("Source documents changed. Generate a new workflow snapshot.")
    if not requirements:
        blockers.append("Extract requirements before generating Technical Design.")
    return facts, {"revision": state["revision"], "approvals": approvals}, blockers, design_scope


def _path(bench, project, run):
    return bench.run_artifact(project, run, "delivery.json")


def story_delivery_path(bench, project, run):
    return safe_path(_path(bench, project, run).with_suffix(".stories"))


def _workflow_path(bench, project, run, story_id):
    if story_id is None:
        return _path(bench, project, run)
    return safe_path(story_delivery_path(bench, project, run) / (identifier(story_id) + ".json"))


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def get(bench, project, run, story_id=None):
    with bench.project_lock(project):
        workflow, _ = _load(bench, project, run, story_id)
        return _with_code_export(bench, project, run, workflow, story_id)


def _load(bench, project, run, story_id=None, *, include_story_summaries=True):
    facts, upstream, blockers, design_scope = _upstream(bench, project, run)
    basis = _fingerprint([facts["requirements"], facts["scope"]])
    path = _path(bench, project, run)
    workflow = read_json(path) if path.exists() else {
        "revision": 0, "stages": {}, "upstream": upstream, "history": [], "publications": [],
        "design_basis": basis,
    }
    record_basis = "design_basis" not in workflow
    old_design = workflow["stages"].get("design")
    updated = False
    if old_design and "file_plan" not in old_design["artifact"]:
        workflow["history"].append({"action": "archive_legacy_delivery", "at": time.time(),
                                    "stages": workflow["stages"]})
        workflow["stages"] = {}
        updated = True
    elif workflow.get("design_basis", basis) != basis or (blockers and workflow["stages"]):
        workflow["stages"] = {}
        updated = True
    elif workflow["upstream"] != upstream and any(stage in workflow["stages"] for stage in STAGES[1:]):
        for stage in STAGES[1:]:
            workflow["stages"].pop(stage, None)
        updated = True
    if updated:
        workflow["revision"] += 1
        workflow["history"].append({"action": "upstream_changed", "at": time.time()})
    workflow.update(upstream=upstream, design_basis=basis)
    if updated or record_basis:
        write_json(path, workflow)
    if updated:
        _with_code_export(bench, project, run, workflow)
    workflow = {**workflow, "blockers": blockers, "design_scope": design_scope}
    if story_id is not None:
        return _load_story(bench, project, run, story_id, workflow, facts)
    if include_story_summaries:
        workflow["approved_stories"] = _approved_stories(bench, project, run, workflow, facts["stories"])
    return workflow, facts


def _story_blockers(workflow, story):
    blockers = list(workflow["blockers"])
    linked = set(story["requirement_ids"])
    if not linked or not linked <= workflow["upstream"]["approvals"]["requirements"].keys():
        blockers.append("Reapprove the requirements linked to this story before continuing.")
    return blockers


def _story_basis(workflow, story):
    approval = workflow["upstream"]["approvals"]["stories"][story["id"]]
    return _fingerprint([workflow["design_basis"], workflow.get("design_revision", 0),
                         "design" in workflow["stages"], story, approval])


def _current_story_delivery(folder, workflow, story):
    path = safe_path(folder / (identifier(story["id"]) + ".json"))
    if path.is_file():
        saved = read_json(path)
        if saved["basis"] == _story_basis(workflow, story):
            return saved
    return None


def _approved_stories(bench, project, run, workflow, stories):
    approved = workflow["upstream"]["approvals"]["stories"]
    folder = story_delivery_path(bench, project, run)
    summaries = []
    for story in stories:
        if story["id"] not in approved:
            continue
        status = "not_started"
        saved = _current_story_delivery(folder, workflow, story)
        if saved:
            status = saved["stages"].get("development", {}).get("status", status)
            if status != "not_started" and _story_blockers(workflow, story):
                status = "blocked"
        summaries.append({"id": story["id"], "title": story["title"], "acceptance_criteria": story["acceptance_criteria"],
                          "development_status": status})
    return summaries


def _load_story(bench, project, run, story_id, project_workflow, facts):
    path = _workflow_path(bench, project, run, story_id)
    approvals = project_workflow["upstream"]["approvals"]
    story = next((item for item in facts["stories"] if item["id"] == story_id), None)
    if not story or story_id not in approvals["stories"]:
        raise ValueError("Select an approved story for delivery.")
    linked = set(story["requirement_ids"])
    requirements = [item for item in facts["requirements"] if item["id"] in linked]
    blockers = _story_blockers(project_workflow, story)
    design = project_workflow["stages"].get("design")
    basis = _story_basis(project_workflow, story)
    # A new lane's revision also identifies the design and story the user first saw.
    saved = read_json(path) if path.exists() else {"revision": int(basis[:12], 16), "basis": basis, "stages": {},
                                                   "history": [], "publications": [], "assignee": None}
    if saved["basis"] != basis:
        saved.update(basis=basis, stages={}, revision=saved["revision"] + 1)
        saved["history"].append({"action": "upstream_changed", "at": time.time()})
        write_json(path, saved)
        _with_code_export(bench, project, run, saved, story_id)
    stages = {**saved["stages"], **({"design": design} if design else {})}
    return {**saved, "stages": stages, "story_id": story_id, "story_title": story["title"], "blockers": blockers}, {
        **facts, "requirements": requirements, "stories": [story], "story_scoped": True,
    }


def _ready(workflow, expected, preceding):
    if workflow["revision"] != expected:
        raise ValueError("Delivery changed. Refresh before retrying.")
    if workflow["blockers"]:
        raise ValueError(" ".join(workflow["blockers"]))
    for stage in preceding:
        if workflow["stages"].get(stage, {}).get("status") != "approved":
            raise ValueError(f"Approve the {stage} stage first")


def _criteria(facts):
    return {
        criterion: {"requirement_ids": links, "story_id": story["id"]}
        for story in facts["stories"]
        for criterion, links in zip(story["criterion_ids"], story["criterion_requirement_ids"])
    }


def _working_stages(stages, facts):
    if not facts.get("story_scoped") or "design" not in stages:
        return stages
    design = stages["design"]
    artifact = design["artifact"]
    if "coverage" not in artifact:
        return stages
    refs = {item["ref"] for item in facts["requirements"]}
    coverage = [row for row in artifact["coverage"] if row["requirement"] in refs]
    paths = {"app.py"} | {path for row in coverage for path in row["files"]}
    plan = [item for item in artifact["file_plan"] if item["path"] in paths]
    return {**stages, "design": {**design, "artifact": {**artifact, "coverage": coverage, "file_plan": plan}}}


def _check(stage, payload, criteria, stages, requirements=()):
    if stage == "design":
        detailed = any(key in payload for key in ("details", "coverage", "diagrams"))
        design = (DetailedDesign if detailed else Design).model_validate(payload)
        artifact = design.model_dump()
        paths = [file["path"] for file in artifact["file_plan"]]
        if (len(paths) != len(set(paths)) or "app.py" not in paths
                or any(not _python_filename(name) or name.startswith("test_") for name in paths)):
            raise ValueError("Plan unique flat Python modules including app.py. Test filenames belong to Test automation.")
        if isinstance(design, DetailedDesign):
            validate_coverage(design, requirements)
            order = {item["ref"]: index for index, item in enumerate(requirements)}
            artifact["coverage"].sort(key=lambda row: order[row["requirement"]])
        return artifact
    artifact = SCHEMAS[stage].model_validate(payload).model_dump()
    if stage not in {"development", "tests"}:
        return artifact
    methods = set()
    for name, source in artifact["files"].items():
        if (not _python_filename(name)
                or name.startswith("test_") != (stage == "tests")
                or not 0 < len(source) <= 16000):
            raise ValueError("Use bounded, flat Python source filenames and test_*.py for tests")
        try:
            syntax = ast.parse(source)
        except (SyntaxError, ValueError) as error:
            raise ValueError(f"Invalid Python source in {name}") from error
        if stage == "development" and name == "app.py":
            has_main = any(isinstance(node, ast.FunctionDef) and node.name == "main" for node in syntax.body)
            if not has_main or not any(ast.dump(node) == ENTRY_POINT for node in syntax.body if isinstance(node, ast.If)):
                raise ValueError("app.py must define main() and use raise SystemExit(main()) in its __main__ guard")
        methods.update(node.name for node in ast.walk(syntax)
                       if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"))
    if stage == "development":
        planned = {file["path"] for file in stages["design"]["artifact"]["file_plan"]}
        if artifact["files"].keys() != planned:
            raise ValueError("Development files must match the approved architecture file plan")
    else:
        trace = artifact["trace"]
        returned = {row["criterion_id"] for row in trace}
        if returned != criteria.keys():
            raise ValueError("Traceability must cover every approved acceptance criterion. "
                             f"Missing IDs: {sorted(criteria.keys() - returned)}. "
                             f"Unknown IDs: {sorted(returned - criteria.keys())}.")
        if ({row["scenario"] for row in trace} != {"positive", "negative", "edge"}
                or any(row["test"] not in methods for row in trace)):
            raise ValueError("Link existing test methods and include positive, negative and edge scenarios")
    return artifact


def _mock(stage, facts, criteria, stages):
    if stage == "design":
        return mock_design(facts["requirements"])
    if stage == "development":
        requirements = {item["id"]: item["text"][:200] for item in facts["requirements"]}
        files = {item["path"]: repr("Simulated greenfield module: " + item["purpose"]) + "\n"
                 for item in stages["design"]["artifact"]["file_plan"]}
        files["app.py"] = (
            '"""Classroom simulation. Displays approved requirements; domain behavior is not implemented."""\n'
            "import argparse\n\n"
            f"REQUIREMENTS = {requirements!r}\n\n"
            "def requirement_for(requirement_id):\n"
            "    return REQUIREMENTS.get(requirement_id)\n\n"
            "def main():\n"
            "    parser = argparse.ArgumentParser(description=__doc__)\n"
            "    parser.add_argument('requirement_id', nargs='?')\n"
            "    args = parser.parse_args()\n"
            "    if args.requirement_id is None:\n"
            "        for key, statement in REQUIREMENTS.items():\n"
            "            print(f'{key}: {statement}')\n"
            "        return 0\n"
            "    statement = requirement_for(args.requirement_id)\n"
            "    print(statement if statement is not None else 'Unknown requirement')\n"
            "    return 0 if statement is not None else 1\n\n"
            "if __name__ == '__main__':\n"
            "    raise SystemExit(main())\n"
        )
        return {"files": files}
    if stage == "review":
        return {"findings": ["Simulated review. Verify the application against the approved criteria with a live provider."]}
    first_requirement = facts["requirements"][0]
    cases = {
        "positive": ("test_known_requirement", first_requirement["id"], first_requirement["text"][:200]),
        "negative": ("test_unknown_requirement", "__unknown_requirement__", None),
        "edge": ("test_empty_identifier", "", None),
    }
    source = '"""Simulation smoke tests; criterion links demonstrate traceability only."""\n'
    source += "import unittest\nfrom app import requirement_for\n\n\nclass SimulationTests(unittest.TestCase):\n"
    for method, expression, expected in cases.values():
        source += f"    def {method}(self):\n        self.assertEqual(requirement_for({expression!r}), {expected!r})\n\n"
    criterion_ids = list(criteria)
    trace = [{"criterion_id": criterion_ids[0], "scenario": scenario, "test": case[0]}
             for scenario, case in cases.items()] if criterion_ids else []
    trace.extend({"criterion_id": criterion, "scenario": "positive", "test": cases["positive"][0]}
                 for criterion in criterion_ids[1:])
    return {"files": {"test_app.py": source}, "trace": trace}


def _generate(coordinator, stage, stages, preceding, facts, criteria):
    mock = coordinator.s.llm_provider.lower() == "mock"
    if mock:
        artifact = _check(stage, _mock(stage, facts, criteria, stages), criteria, stages, facts["requirements"])
    else:
        agent = BaseAgent(coordinator.llm, ShortTermMemory(), coordinator.long)
        agent.name = "delivery_" + stage
        context = {**facts, "upstream_artifacts": {
            key: {field: value for field, value in stages[key]["artifact"].items() if field != "diagrams"}
            for key in preceding
        }}
        if stage == "design":
            context["requirements"] = [{key: item[key] for key in ("ref", "id", "text", "category")}
                                       for item in facts["requirements"]]
            context["stories"] = []
        if stage == "tests":
            context["required_criteria"] = {
                criterion_id: text for story in facts["stories"]
                for criterion_id, text in zip(story["criterion_ids"], story["acceptance_criteria"])
            }
            previous = stages.get("tests", {}).get("result")
            if previous and not previous["passed"]:
                context["previous_test_failure"] = {
                    "status": previous["status"], "output": previous["output"][-3000:],
                }
        artifact = {}

        def validate(response):
            nonlocal artifact
            payload = response.model_dump()
            if stage in {"development", "tests"}:
                files = {file["path"]: file["source"] for file in payload["files"]}
                if len(files) != len(payload["files"]):
                    raise ValueError("Use distinct filenames for generated files")
                payload["files"] = files
            artifact = _check(stage, payload, criteria, stages, facts["requirements"])

        instruction = DELIVERY_PROMPTS[stage]
        if facts.get("story_scoped"):
            instruction += (" This is a story increment. Implement, review or test only the selected story and its linked "
                            "requirements and acceptance criteria. Use the shared architecture as a constraint. "
                            "Never implement unrelated capabilities mentioned in the architecture summary.")
        agent._ask(
            stage, instruction, "", context,
            RESPONSE_SCHEMAS[stage], structured=True, validate=validate,
        )
    mode = "mock" if mock else "LLM"
    return {"artifact": artifact, "mode": mode, "origin": mode, "status": "draft"}


def _execute(stages, artifact):
    result = run_tests({**_source(stages), **artifact["files"]})
    outcomes = dict(re.findall(r"^(test_\w+) \([^\n]+\) \.\.\. (ok|FAIL|ERROR)$",
                               result["output"], flags=re.MULTILINE))
    missing = sorted({row["test"] for row in artifact["trace"] if outcomes.get(row["test"]) != "ok"})
    result.update(outcomes=outcomes, unreported_tests=missing)
    if result["passed"] and missing:
        result.update(passed=False, status="missing_tests")
    return result


@dataclass(frozen=True)
class DeliveryContext:
    bench: Workbench
    project: str
    run: str
    actor: str
    story_id: str | None = None


def _save_workflow(context, workflow):
    path = _workflow_path(context.bench, context.project, context.run, context.story_id)
    if context.story_id:
        keep = ("revision", "basis", "history", "publications", "assignee", "story_id", "story_title")
        data = {key: workflow[key] for key in keep}
        data["stages"] = {stage: entry for stage, entry in workflow["stages"].items() if stage != "design"}
    else:
        data = {key: value for key, value in workflow.items() if key not in {"blockers", "design_scope", "approved_stories"}}
    write_json(path, data)


def assign(bench, project, run, story_id, request, actor):
    with bench.project_lock(project):
        workflow, _ = _load(bench, project, run, story_id)
        _ready(workflow, request.revision, ())
        if request.assignee != workflow["assignee"]:
            workflow["assignee"] = request.assignee
            workflow["revision"] += 1
            workflow["history"].append({"action": "assign", "actor": actor, "at": time.time(),
                                        "assignee": request.assignee})
            _save_workflow(DeliveryContext(bench, project, run, actor, story_id), workflow)
        return workflow


class DeliveryState(TypedDict, total=False):
    action: Literal["generate", "edit", "execute", "approve", "reject", "publish"]
    request: StageRequest | GitHubRequest
    workflow: dict
    facts: dict
    preceding: tuple[str, ...]
    criteria: dict
    entry: dict
    result: dict


def _approval_gate(state: DeliveryState, runtime: Runtime[DeliveryContext]):
    context = runtime.context
    request, action = state["request"], state["action"]
    workflow, facts = _load(context.bench, context.project, context.run, context.story_id)
    if context.story_id and action != "publish" and request.stage == "design":
        raise ValueError("Technical Design belongs to the project workflow.")
    if context.story_id is None and (action == "publish" or request.stage != "design"):
        # Keep the original contract for clients working with whole-run delivery.
        approvals = workflow["upstream"]["approvals"]
        for kind, label in (("requirements", "requirement"), ("stories", "user story")):
            if not approvals[kind] or len(approvals[kind]) != len(facts[kind]):
                raise ValueError(f"Approve every {label} for whole-run delivery, or select an approved story.")
    if action == "publish":
        _ready(workflow, request.revision, STAGES)
        if not workflow["stages"]["tests"].get("result", {}).get("passed"):
            raise ValueError("Passing isolated test results are required")
        return {"workflow": workflow}
    stage = request.stage
    preceding = STAGES[:STAGES.index(stage)]
    _ready(workflow, request.revision, preceding)
    if stage == "design" and action == "generate" and workflow["design_scope"]["warning"]:
        raise ValueError(workflow["design_scope"]["warning"])
    entry = workflow["stages"].get(stage)
    if action != "generate" and not entry:
        raise ValueError("Generate this stage first")
    return {
        "workflow": workflow, "facts": facts, "preceding": preceding,
        "criteria": _criteria(facts) if stage == "tests" else {}, "entry": entry,
    }


def _generate_stage(state: DeliveryState, runtime: Runtime[DeliveryContext]):
    context = runtime.context
    entry = _generate(
        context.bench.coordinator(context.project), state["request"].stage,
        _working_stages(state["workflow"]["stages"], state["facts"]), state["preceding"], state["facts"], state["criteria"],
    )
    return {"entry": entry}


def _edit_stage(state: DeliveryState):
    request = state["request"]
    payload = request.artifact
    if request.stage == "design":
        previous = state["entry"]["artifact"]
        payload = {**{key: previous[key] for key in ("details", "coverage", "diagrams") if key in previous}, **(payload or {})}
    artifact = _check(request.stage, payload, state["criteria"],
                      _working_stages(state["workflow"]["stages"], state["facts"]), state["facts"]["requirements"])
    entry = dict(state["entry"], artifact=artifact, status="draft", mode="edited")
    entry.pop("result", None)
    return {"entry": entry}


def _execute_stage(state: DeliveryState):
    if state["request"].stage != "tests":
        raise ValueError("Only test scripts can be executed")
    entry = state["entry"]
    result = _execute(state["workflow"]["stages"], entry["artifact"])
    return {"entry": dict(entry, result=result, status="draft")}


def _decide_stage(state: DeliveryState):
    entry = state["entry"]
    approve = state["action"] == "approve"
    if approve and state["request"].stage == "tests" and not entry.get("result", {}).get("passed"):
        raise ValueError("Run the current test scripts successfully before approving")
    return {"entry": dict(entry, status="approved" if approve else "rejected")}


def _save_stage(state: DeliveryState, runtime: Runtime[DeliveryContext]):
    context = runtime.context
    stage, action = state["request"].stage, state["action"]
    workflow, entry = state["workflow"], state["entry"]
    stages = workflow["stages"]
    if stage == "development":
        entry["diffs"] = {
            filename: "".join(difflib.unified_diff(
                [], source.splitlines(keepends=True),
                fromfile="/dev/null", tofile="new/" + filename,
            )) for filename, source in entry["artifact"]["files"].items()
        }
    for downstream in STAGES[STAGES.index(stage) + 1:]:
        stages.pop(downstream, None)
    if stage == "tests":
        criteria = state["criteria"]
        entry["traceability"] = [{**row, **criteria[row["criterion_id"]]}
                                 for row in entry["artifact"]["trace"]]
    stages[stage] = entry
    workflow["revision"] += 1
    if stage == "design":
        workflow["design_revision"] = workflow["revision"]
        workflow["approved_stories"] = _approved_stories(context.bench, context.project, context.run, workflow,
                                                        state["facts"]["stories"])
    workflow["history"].append({"stage": stage, "action": action, "actor": context.actor, "at": time.time()})
    _save_workflow(context, workflow)
    return {"result": _with_code_export(context.bench, context.project, context.run, workflow, context.story_id)}


def operate(bench, project, run, request, actor, story_id=None):
    return _run_delivery(bench, project, run, request, actor, request.action, story_id)


def _source(stages):
    return stages["development"]["artifact"]["files"].copy()


def _python_filename(name):
    return re.fullmatch(r"[a-z][a-z0-9_]{0,49}\.py", name) and not PureWindowsPath(name).is_reserved()


def _generated_files(stages):
    if "development" not in stages:
        return {}
    files = _source(stages)
    if "tests" in stages:
        files.update(stages["tests"]["artifact"]["files"])
    if not all(_python_filename(name) for name in files):
        raise ValueError("Generated files contain an unsafe Python filename")
    return files


def _artifact_folder(bench, project, run, kind, story_id):
    folder = bench.run_artifact(project, run, kind)
    if story_id is not None:
        folder = folder / "stories" / identifier(story_id)
    return safe_path(folder)


def _with_code_export(bench, project, run, workflow, story_id=None):
    """Maintain readable copies without making export I/O part of workflow state."""
    try:
        files = _generated_files(workflow["stages"])
        folder = _artifact_folder(bench, project, run, "code", story_id)
        manifest = folder / ".generated-files.json"
        if folder.resolve() != folder or manifest.resolve() != manifest:
            raise ValueError("Unsafe generated code directory")
        previous = set(read_json(manifest)) if manifest.exists() else set()
        if not files and not previous:
            return workflow
        for name in previous | files.keys():
            if not _python_filename(name) or (folder / name).resolve() != folder / name:
                raise ValueError("Unsafe generated code path")
        if previous != files.keys():
            # Record the union first so interrupted writes are safe to reconcile.
            write_json(manifest, sorted(previous | files.keys()))
        for name, text in files.items():
            path = folder / name
            if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
                write_text(path, text)
        for name in previous - files.keys():
            (folder / name).unlink(missing_ok=True)
        if previous - files.keys():
            write_json(manifest, sorted(files))
    except (OSError, ValueError):
        return {**workflow, "export_warning": "Could not update local Python files. ZIP download uses the saved workflow."}
    return workflow


def code_zip(bench, project, run, story_id=None):
    with bench.project_lock(project):
        workflow, _ = _load(bench, project, run, story_id)
        if story_id is not None:
            _ready(workflow, workflow["revision"], ("design",))
        files = _generated_files(workflow["stages"])
        if not files:
            raise FileNotFoundError("Generate development code before downloading a ZIP")
        buffer = BytesIO()
        with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
            for name, text in sorted(files.items()):
                archive.writestr(name, text)
        content = buffer.getvalue()
        write_bytes(safe_path(_artifact_folder(bench, project, run, "exports", story_id) / "generated-code.zip"), content)
        return content


def project_code(bench, project, run):
    """Read current bundles by story without merging or rewriting their files."""
    with bench.project_lock(project):
        workflow, facts = _load(bench, project, run, include_story_summaries=False)
        if workflow["blockers"] or workflow["stages"].get("design", {}).get("status") != "approved":
            return []
        approved = workflow["upstream"]["approvals"]["stories"]
        folder = story_delivery_path(bench, project, run)
        bundles = []
        for story in facts["stories"]:
            if story["id"] not in approved or _story_blockers(workflow, story):
                continue
            saved = _current_story_delivery(folder, workflow, story)
            files = _generated_files(saved["stages"]) if saved else {}
            if files:
                bundles.append({"id": story["id"], "title": story["title"], "files": files,
                                "development_status": saved["stages"]["development"]["status"]})
        return bundles


def _publish_stage(state: DeliveryState, runtime: Runtime[DeliveryContext]):
    context = runtime.context
    bench, project, run = context.bench, context.project, context.run
    workflow, mode = state["workflow"], state["request"].mode
    stages = workflow["stages"]
    files = {**_source(stages), **stages["tests"]["artifact"]["files"]}
    digest = _fingerprint([project, run, context.story_id, files] if context.story_id else [project, files])[:32]
    simulated = any(entry.get("origin", entry["mode"]) == "mock" for entry in stages.values())
    bundle = {"id": digest, "files": files, "simulated": simulated}
    if context.story_id:
        bundle["story_title"] = workflow["story_title"]
    result = mock_pull_request(bench.path(project), bundle) if mode == "mock" else draft_pull_request(bundle)
    publication = {**result, "bundle_id": digest, "mode": mode}
    existing = next((entry for entry in workflow["publications"]
                     if all(entry[key] == publication[key] for key in ("mode", "repository", "branch"))), None)
    if existing is None:
        workflow["publications"].append(publication)
        workflow["history"].append({"action": "publish", "actor": context.actor, "at": time.time(),
                                    "mode": mode, "bundle_id": digest})
    elif existing != publication:
        existing.update(publication)
    _save_workflow(context, workflow)
    return {"result": workflow}


def _build_delivery_graph():
    graph = StateGraph(DeliveryState, context_schema=DeliveryContext)
    graph.add_node("check_approvals", _approval_gate)
    graph.add_node("generate_artifact", _generate_stage)
    graph.add_node("edit_artifact", _edit_stage)
    graph.add_node("execute_tests", _execute_stage)
    graph.add_node("record_decision", _decide_stage)
    graph.add_node("save_stage", _save_stage)
    graph.add_node("publish_draft_pr", _publish_stage)
    graph.add_edge(START, "check_approvals")
    graph.add_conditional_edges("check_approvals", lambda state: state["action"], {
        "generate": "generate_artifact",
        "edit": "edit_artifact",
        "execute": "execute_tests",
        "approve": "record_decision",
        "reject": "record_decision",
        "publish": "publish_draft_pr",
    })
    for node in ("generate_artifact", "edit_artifact", "execute_tests", "record_decision"):
        graph.add_edge(node, "save_stage")
    graph.add_edge("save_stage", END)
    graph.add_edge("publish_draft_pr", END)
    return graph.compile()


delivery_graph = _build_delivery_graph()


def _run_delivery(bench, project, run, request, actor, action, story_id=None):
    with bench.project_lock(project):
        return delivery_graph.invoke(
            {"request": request, "action": action},
            context=DeliveryContext(bench=bench, project=project, run=run, actor=actor, story_id=story_id),
        )["result"]


def publish(bench, project, run, request, actor, story_id=None):
    return _run_delivery(bench, project, run, request, actor, "publish", story_id)
