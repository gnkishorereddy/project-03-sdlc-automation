from ..models import Requirement, TaskContent, Text, ValidatedModel
from .base import BaseAgent
from .prompts import TASK_DRAFT_INSTR


class TaskProposal(ValidatedModel):
    title: Text
    details: dict[Text, Text]


class TaskDraftAgent(BaseAgent):
    name = "TaskDraftAgent"

    def run(self, requirements: list[Requirement]) -> TaskContent:
        inputs = {f"R{index}": item.text for index, item in enumerate(requirements, 1)}
        if sum(map(len, inputs.values())) > self.settings.context_char_budget:
            raise ValueError("Select fewer related requirements for a single task draft.")

        def to_task(proposal: TaskProposal) -> TaskContent:
            if proposal.details.keys() != inputs.keys():
                raise ValueError("Provide one implementation detail for each selected requirement label.")
            return TaskContent(title=proposal.title,
                               description="\n\n".join(f"- {proposal.details[label]}" for label in inputs))

        def validate(proposal: TaskProposal) -> None:
            to_task(proposal)

        proposal = self._ask("task_draft", TASK_DRAFT_INSTR, "Approved requirements are listed by label in INPUT_JSON.",
                             {"requirements": inputs}, TaskProposal, validate=validate)
        return to_task(proposal)
