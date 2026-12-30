"""Shared domain models and strict schemas for model-generated JSON."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_serializer, model_validator

Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Index = Annotated[int, Field(strict=True, ge=0)]


def acceptance_criterion_ids(story_id: str, count: int) -> list[str]:
    return [f"{story_id}-AC-{index:03d}" for index in range(1, count + 1)]


class ValidatedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", revalidate_instances="always")


class TaskContent(ValidatedModel):
    title: Annotated[Text, Field(max_length=200)]
    description: Annotated[Text, Field(max_length=4000)]


class StoryFields(ValidatedModel):
    title: Text
    as_a: Text
    i_want: Text
    so_that: Text
    acceptance_criteria: list[Text] = Field(min_length=1)
    priority: Literal["Must", "Should", "Could"] = "Should"
    sources: list[Text] = Field(min_length=1)
    requirement_ids: list[Text] = Field(default_factory=list)
    criterion_requirement_ids: list[list[Text]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_requirement_links(self):
        if self.requirement_ids or self.criterion_requirement_ids:
            if len(set(self.requirement_ids)) != len(self.requirement_ids):
                raise ValueError("Requirement ids must be unique")
            if len(self.criterion_requirement_ids) != len(self.acceptance_criteria):
                raise ValueError("Every acceptance criterion needs requirement links")
            linked = set()
            for ids in self.criterion_requirement_ids:
                if not ids or len(set(ids)) != len(ids) or not set(ids).issubset(self.requirement_ids):
                    raise ValueError("Criterion requirement ids must be nonempty, unique and belong to the story")
                linked.update(ids)
            if linked != set(self.requirement_ids):
                raise ValueError("Every story requirement must be linked to a criterion")
        return self

    @field_validator("acceptance_criteria")
    @classmethod
    def unique_criteria(cls, values):
        if len({v.casefold() for v in values}) != len(values):
            raise ValueError("Acceptance criteria must be unique")
        return values


class UserStory(StoryFields):
    id: Text
    criterion_ids: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_criterion_ids(self):
        if self.criterion_ids and (len(self.criterion_ids) != len(self.acceptance_criteria)
                                   or len(set(self.criterion_ids)) != len(self.criterion_ids)):
            raise ValueError("Criterion ids must be unique and match the criterion count")
        if self.requirement_ids and not self.criterion_ids:
            raise ValueError("Requirement-linked stories need explicit criterion ids")
        return self


class CaseContent(ValidatedModel):
    title: Text
    type: Literal["Positive", "Negative", "Boundary", "Security"] = "Positive"
    preconditions: str = ""
    steps: list[Text] = Field(min_length=1)
    expected: Text
    covers: list[Index] = Field(min_length=1)
    sources: list[Text] = Field(default_factory=list)
    requirement_ids: list[Text] = Field(default_factory=list)
    criterion_ids: list[Text] = Field(default_factory=list)


class CaseFields(CaseContent):
    story_id: Text


class TestCase(CaseContent):
    __test__ = False
    id: Text
    story_id: Text | None = None
    task_id: Text | None = None

    @model_validator(mode="after")
    def validate_owner(self):
        if bool(self.story_id) == bool(self.task_id):
            raise ValueError("A test case must belong to exactly one story or task")
        return self

    @model_serializer(mode="wrap")
    def serialize_owner(self, handler):
        data = handler(self)
        data.pop("task_id" if self.story_id else "story_id", None)
        return data


class StoriesResponse(ValidatedModel):
    stories: list[StoryFields]


class RequirementStoryFields(StoryFields):
    requirement_ids: list[Text] = Field(min_length=1)
    criterion_requirement_ids: list[list[Text]] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def drop_unlinked_requirements_from_proposal(cls, data):
        # Only repair the model's redundant story-level list. Criterion links stay authoritative.
        if not isinstance(data, dict):
            return data
        declared = data.get("requirement_ids")
        links = data.get("criterion_requirement_ids")
        if not isinstance(declared, list) or not all(isinstance(item, str) and item.strip() for item in declared):
            return data
        if not isinstance(links, list) or not all(
            isinstance(row, list) and row and all(isinstance(item, str) and item.strip() for item in row)
            for row in links
        ):
            return data
        mapped = {item.strip() for row in links for item in row}
        declared_ids = {item.strip() for item in declared}
        if len(declared_ids) != len(declared) or not mapped or not mapped.issubset(declared_ids):
            return data
        return {**data, "requirement_ids": [item for item in declared if item.strip() in mapped]}


class RequirementStoriesResponse(ValidatedModel):
    stories: list[RequirementStoryFields]


class TaskCasesResponse(ValidatedModel):
    test_cases: list[CaseContent]

    @model_validator(mode="before")
    @classmethod
    def discard_unmapped_proposals(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("test_cases"), list):
            return data
        return {**data, "test_cases": [
            case for case in data["test_cases"]
            if not (isinstance(case, dict) and case.get("covers") == [])
        ]}


class CasesResponse(TaskCasesResponse):
    test_cases: list[CaseFields]


class RefinementResponse(ValidatedModel):
    # Omitted stories are preserved by the agent; criteria are immutable during refinement.
    stories: list[UserStory] = Field(default_factory=list)
    added_test_cases: list[CaseFields]
    notes: list[Text] = Field(default_factory=list)


RequirementCategory = Literal["functional", "non_functional", "business_rule", "constraint"]
FindingKind = Literal["ambiguous", "incomplete", "conflicting", "duplicate"]


class RequirementCandidate(ValidatedModel):
    text: Text
    category: RequirementCategory
    evidence: Text


class RequirementsResponse(ValidatedModel):
    requirements: list[RequirementCandidate]


class RequirementSource(ValidatedModel):
    doc_id: Text
    doc: Text
    doc_type: str
    section: str
    page: Annotated[int, Field(strict=True, ge=1)] | None = None
    chunk_id: Text
    evidence: Text
    version: Annotated[int, Field(strict=True, ge=1)] | None = None
    content_hash: str | None = None
    parsed_hash: str | None = None
    heading_path: list[str] = Field(default_factory=list)
    sheet: str | None = None
    cell_range: str | None = None
    table_id: str | None = None
    row_start: Index | None = None
    row_end: Index | None = None
    line_start: Index | None = None
    line_end: Index | None = None
    bbox: list[float] | None = None
    format: str | None = None
    paragraph_index: Index | None = None
    source_part: str | None = None
    ocr_language: str | None = None
    parse_method: str | None = None
    ocr: bool = False
    source_requirement_ids: list[str] = Field(default_factory=list)
    section_index: Index | None = None
    start_word: Index | None = None


class Requirement(ValidatedModel):
    id: Text
    text: Text
    category: RequirementCategory
    sources: list[RequirementSource] = Field(min_length=1)


class FindingFields(ValidatedModel):
    kind: FindingKind
    requirement_ids: list[Text] = Field(min_length=1)
    description: Text

    @field_validator("requirement_ids")
    @classmethod
    def distinct_ids(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Finding requirement ids must be unique")
        return values


class AnalysisResponse(ValidatedModel):
    findings: list[FindingFields]


class RequirementFinding(FindingFields):
    id: Text
    status: Literal["needs_review"] = "needs_review"
    detector: Literal["llm", "rule"] = "llm"


class RequirementAnalysisReport(ValidatedModel):
    requirements: list[Requirement]
    findings: list[RequirementFinding]
    notes: list[str] = Field(default_factory=list)


class ProcessingScope(ValidatedModel):
    mode: Literal["query", "document"]
    query: str | None = None
    doc: str | None = None
    doc_type: str | None = None
    filters: dict = Field(default_factory=dict)
    chunks_processed: Index
    selected_document_chunks: Index
    all_selected_chunks_processed: bool


class RequirementReport(ValidatedModel):
    analysis_performed: bool = True
    requirements: list[Requirement]
    findings: list[RequirementFinding]
    scope: ProcessingScope
    citations: dict[str, dict]
    notes: list[str] = Field(default_factory=list)


class RunResult(BaseModel):
    run_id: str
    query: str
    stories: list[UserStory]
    test_cases: list[TestCase]
    coverage: dict
    notes: list[str]
    citations: dict[str, dict]
    # Defaults keep saved Step 1 runs readable.
    requirements: list[Requirement] = Field(default_factory=list)
    findings: list[RequirementFinding] = Field(default_factory=list)
    requirement_coverage: dict = Field(default_factory=dict)
    scope: ProcessingScope | None = None
