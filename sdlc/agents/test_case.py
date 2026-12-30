from ..models import CaseFields, CasesResponse, Requirement, TaskCasesResponse, TestCase, UserStory
from .base import BaseAgent
from .prompts import TASK_TEST_CASE_INSTR, TEST_CASE_INSTR
from .requirements import requirement_context


class TestCaseAgent(BaseAgent):
    __test__ = False
    name = "TestCaseAgent"

    def run(self, stories: list[UserStory], context: str, start_index: int = 1) -> list[TestCase]:
        cases = []
        for story in stories:
            data = self._ask("test_cases", TEST_CASE_INSTR, context, {"stories": [story.model_dump()]},
                             CasesResponse, recall_query="test case " + story.title)
            for proposal in data.test_cases:
                case = self.build(proposal, story, start_index + len(cases))
                if case is not None:
                    cases.append(case)
        return cases

    def run_for_task(self, task: dict, requirements: list[Requirement], start_index: int = 1) -> list[TestCase]:
        context, _ = requirement_context(requirements)
        data = self._ask("task_test_cases", TASK_TEST_CASE_INSTR, context, {
            "title": task["title"], "description": task["description"],
            "requirements": [item.text for item in requirements],
        }, TaskCasesResponse, recall_query="test case " + task["title"])
        cases = []
        for proposal in data.test_cases:
            if any(i >= len(requirements) for i in proposal.covers):
                continue
            links = [requirements[i] for i in dict.fromkeys(proposal.covers)]
            cases.append(TestCase(**(proposal.model_dump() | {
                "id": f"TC-{start_index + len(cases):03d}", "task_id": task["id"], "criterion_ids": [],
                "requirement_ids": [item.id for item in links],
                "sources": list(dict.fromkeys(item.sources[0].chunk_id for item in links)),
            })))
        return cases

    @staticmethod
    def build(proposal: CaseFields | dict, story: UserStory, n: int) -> TestCase | None:
        proposal = CaseFields.model_validate(proposal)
        # Never silently reassign an unrelated/orphaned case to the current story.
        if proposal.story_id != story.id or any(i >= len(story.acceptance_criteria) for i in proposal.covers):
            return None
        requirement_ids = list(dict.fromkeys(rid for i in proposal.covers
                                              for rid in (story.criterion_requirement_ids[i]
                                                          if story.criterion_requirement_ids else [])))
        criterion_ids = [story.criterion_ids[i] for i in dict.fromkeys(proposal.covers)] if story.criterion_ids else []
        return TestCase(**(proposal.model_dump() | {"id": f"TC-{n:03d}", "sources": story.sources,
                                                  "requirement_ids": requirement_ids, "criterion_ids": criterion_ids}))
