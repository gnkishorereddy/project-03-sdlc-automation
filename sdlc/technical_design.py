"""Structured technical design and validation for the delivery workflow."""
import re
from typing import Literal

from pydantic import Field, model_validator

from .models import Text, ValidatedModel


class PlannedFile(ValidatedModel):
    path: Text
    purpose: Text = Field(max_length=400)


class Design(ValidatedModel):
    architecture: Text = Field(max_length=6000)
    file_plan: list[PlannedFile] = Field(min_length=1, max_length=8)


class DesignDetails(ValidatedModel):
    interfaces: Text = Field(max_length=1800)
    data: Text = Field(max_length=1800)
    rules: Text = Field(max_length=1800)
    reliability: Text = Field(max_length=1800)
    verification: Text = Field(max_length=1800)


class RequirementDesign(ValidatedModel):
    requirement: Text
    approach: Text = Field(max_length=400)
    files: list[Text] = Field(min_length=1, max_length=8)


class DiagramNode(ValidatedModel):
    id: Text = Field(max_length=24)
    label: Text = Field(max_length=72)

    @model_validator(mode="before")
    @classmethod
    def accept_saved_layout(cls, value):
        if isinstance(value, dict) and "level" in value:
            return {key: field for key, field in value.items() if key != "level"}
        return value


class DiagramEdge(ValidatedModel):
    source: Text
    target: Text
    label: str = Field(max_length=32)


class DesignDiagram(ValidatedModel):
    kind: Literal["architecture", "workflow", "data", "exceptions", "deployment"]
    title: Text = Field(max_length=72)
    nodes: list[DiagramNode] = Field(min_length=2, max_length=10)
    edges: list[DiagramEdge] = Field(min_length=1, max_length=14)

    @model_validator(mode="after")
    def validate_connections(self):
        nodes = {node.id: node for node in self.nodes}
        if len(nodes) != len(self.nodes):
            raise ValueError("Diagram node IDs must be unique")

        def normalized(name):
            return re.sub(r"[\W_]+", " ", name.casefold()).strip()

        references: dict[str, set[str]] = {}
        for node in self.nodes:
            for name in (node.id, node.label):
                references.setdefault(normalized(name), set()).add(node.id)

        def resolve(reference):
            if reference in nodes:
                return reference
            matches = references.get(normalized(reference), set())
            if len(matches) != 1:
                raise ValueError(f"Diagram connection {reference!r} must identify one existing node by its ID")
            return next(iter(matches))

        for edge in self.edges:
            edge.source = resolve(edge.source)
            edge.target = resolve(edge.target)
        endpoints = {(edge.source, edge.target) for edge in self.edges}
        if len(endpoints) != len(self.edges):
            raise ValueError("Diagram connections must be unique")
        reached = {self.nodes[0].id}
        for _ in range(len(nodes) - 1):
            reached |= {node for edge in endpoints if reached.intersection(edge) for node in edge}
        if reached != nodes.keys():
            raise ValueError("Diagram nodes must belong to one connected graph")
        return self


class DetailedDesign(Design):
    details: DesignDetails
    coverage: list[RequirementDesign] = Field(min_length=1)
    diagrams: list[DesignDiagram] = Field(min_length=2, max_length=5)


def validate_coverage(design: DetailedDesign, requirements):
    expected = {item["ref"] for item in requirements}
    linked = {row.requirement for row in design.coverage}
    if linked != expected or len(linked) != len(design.coverage):
        raise ValueError(f"Map every extracted requirement exactly once. Missing: {sorted(expected - linked)}. "
                         f"Unknown: {sorted(linked - expected)}.")
    paths = {file.path for file in design.file_plan}
    modules = {path.removesuffix(".py"): path for path in paths}
    invalid = []
    for row in design.coverage:
        resolved = []
        for reference in row.files:
            name = reference.strip("`").strip().removeprefix("./").lower()
            path = name if name in paths else modules.get(name)
            if path is None:
                invalid.append(f"{row.requirement} references {reference[:80]!r}")
            else:
                resolved.append(path)
        row.files = list(dict.fromkeys(resolved))
    if invalid:
        detail = ", ".join(invalid[:6])
        if len(invalid) > 6:
            detail += f" and {len(invalid) - 6} more"
        raise ValueError(f"Unplanned files in requirement mappings ({detail}). "
                         f"Use only the exact filenames in the file plan ({', '.join(sorted(paths))}).")
    kinds = {diagram.kind for diagram in design.diagrams}
    if not {"architecture", "workflow"} <= kinds or len(kinds) != len(design.diagrams):
        raise ValueError("Include one architecture diagram, one workflow diagram, and optional distinct additional views")


def mock_design(requirements):
    def diagram(kind, title, *labels):
        return {"kind": kind, "title": title,
                "nodes": [{"id": str(i), "label": label} for i, label in enumerate(labels)],
                "edges": [{"source": str(i), "target": str(i + 1), "label": ""} for i in range(len(labels) - 1)]}

    return {
        "architecture": "Classroom simulation. A Python CLI reads extracted requirement records and displays the whole "
                        "list or looks one up by ID. A configured live LLM is needed to design the domain behavior.",
        "file_plan": [{"path": "app.py", "purpose": "Runnable classroom simulation and requirement lookup."}],
        "details": {
            "interfaces": "The CLI supports listing requirements and looking up a requirement by ID.",
            "data": "The simulation reads requirement IDs and text from an in-memory lookup table.",
            "rules": "List requirements in the current increment or find the record for the requested ID.",
            "reliability": "Unknown IDs are reported by the CLI. The simulation uses the Python standard library.",
            "verification": "Check listing, successful lookup and unknown IDs. Domain tests need a live design.",
        },
        "coverage": [{"requirement": item["ref"], "approach": "Include this requirement in the simulated lookup table.",
                      "files": ["app.py"]} for item in requirements],
        "diagrams": [
            diagram("architecture", "Simulated application architecture", "CLI user", "app.py", "Requirement records"),
            diagram("workflow", "Simulated command flow", "List or lookup request", "Resolve the request", "Display result"),
            diagram("data", "Simulated requirement data flow", "Requirement ID and text", "In-memory lookup", "CLI output"),
        ],
    }
