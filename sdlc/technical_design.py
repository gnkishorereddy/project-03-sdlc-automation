"""Structured technical design and validation for the delivery workflow."""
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
    level: int = Field(ge=0, le=6)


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
        endpoints = {(edge.source, edge.target) for edge in self.edges}
        if len(nodes) != len(self.nodes) or len(endpoints) != len(self.edges):
            raise ValueError("Diagram node IDs and connections must be unique")
        if any(source not in nodes or target not in nodes or nodes[source].level >= nodes[target].level
               for source, target in endpoints):
            raise ValueError("A diagram connection must go from an existing node to a higher-numbered level")
        if any(sum(node.level == level for node in self.nodes) > 3 for level in {node.level for node in self.nodes}):
            raise ValueError("Use at most three nodes per diagram level")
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
    if any(not paths.issuperset(row.files) or len(set(row.files)) != len(row.files) for row in design.coverage):
        raise ValueError("Requirement mappings must reference distinct files from the file plan")
    kinds = {diagram.kind for diagram in design.diagrams}
    if not {"architecture", "workflow"} <= kinds or len(kinds) != len(design.diagrams):
        raise ValueError("Include one architecture diagram, one workflow diagram, and optional distinct additional views")


def mock_design(requirements):
    def diagram(kind, title, *labels):
        return {"kind": kind, "title": title,
                "nodes": [{"id": str(i), "label": label, "level": i} for i, label in enumerate(labels)],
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
