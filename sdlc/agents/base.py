import json
import time
from collections.abc import Callable
from math import ceil

from langchain_core.prompts import PromptTemplate
from pydantic import BaseModel

from ..config import Settings
from ..llm import LLM, OpenAILLM, extract_json, provider_limit
from ..rag.tokens import TokenCounter
from ..memory import LongTermMemory, ShortTermMemory
from ..telemetry import record

from .prompts import BASE_SYSTEM as SYSTEM

AGENT_PROMPT = PromptTemplate.from_template(
    "TASK: {task}\n{instructions}\n\n"
    "TEAM CONVENTIONS / PAST FEEDBACK:\n{conventions}\n\n"
    "RECENT AGENT ACTIVITY:\n{activity}\n\n"
    "CONTEXT:\n{context}\n\n"
    "INPUT_JSON:\n{payload}"
)


class LLMResponseError(RuntimeError):
    """The provider returned malformed or schema-invalid output after one retry."""


class LLMCapacityError(LLMResponseError):
    """The provider is temporarily limited or needs a billing change."""


MAX_RATE_RETRIES = 3
MAX_RATE_WAIT_SECONDS = 8


class BaseAgent:
    name = "agent"

    def __init__(self, llm: LLM, short: ShortTermMemory, long: LongTermMemory):
        self.llm, self.short, self.long = llm, short, long
        self.settings = getattr(long, "settings", None) or Settings()
        self.tokens = TokenCounter(self.settings.token_backend, self.settings.tokenizer_encoding)

    def _ask(self, task: str, instructions: str, context: str, payload: dict,
             schema: type[BaseModel], recall_query: str = "", *, structured: bool = False,
             validate: Callable[[BaseModel], None] | None = None) -> BaseModel:
        conventions = self.long.recall(recall_query or instructions, k=3)
        prompt = AGENT_PROMPT.format(
            task=task, instructions=instructions,
            conventions="\n".join("- " + note for note in conventions) or "(none)",
            activity=self.short.render() or "(none)", context=context or "(none)",
            payload=json.dumps(payload, ensure_ascii=False),
        )
        response_options = {"schema": schema} if structured and isinstance(self.llm, OpenAILLM) else {}
        attempts = rate_retries = 0
        while attempts < 2:
            input_tokens = self.tokens.count(SYSTEM + prompt)
            if input_tokens + self.settings.llm_output_tokens > self.settings.llm_context_tokens:
                raise LLMResponseError("Prompt exceeds the configured model token budget; source requirements were not truncated")
            started = time.perf_counter()
            try:
                raw = self.llm.complete(SYSTEM, prompt, max_tokens=self.settings.llm_output_tokens, **response_options)
                record(self.name, time.perf_counter() - started, input_tokens, self.tokens.count(raw), True)
            except Exception as error:
                record(self.name, time.perf_counter() - started, input_tokens, 0, False)
                limit = provider_limit(error)
                if limit is not None:
                    provider, kind, retry_after = limit
                    if kind == "quota":
                        raise LLMCapacityError(
                            f"{provider} API quota or billing limit reached. Check provider credits and spending limits."
                        ) from None
                    delay = max(2 ** rate_retries, retry_after)
                    if rate_retries >= MAX_RATE_RETRIES or delay > MAX_RATE_WAIT_SECONDS:
                        reason = "temporarily overloaded" if kind == "overload" else "rate limited"
                        wait = f" Retry in at least {ceil(retry_after)} seconds." if retry_after else " Retry shortly."
                        raise LLMCapacityError(f"{provider} API is {reason}.{wait}") from None
                    time.sleep(delay)
                    rate_retries += 1
                    continue
                last_error = type(error).__name__
                attempts += 1
                continue
            try:
                data = schema.model_validate(extract_json(raw))
                if validate is not None:
                    validate(data)
                self.short.add(self.name, f"{task} -> ok")
                return data
            except ValueError as err:
                last_error = err
                prompt += f"\n\nInvalid response: {err}\nReturn JSON matching the requested schema."
                attempts += 1
        raise LLMResponseError(f"{self.name}: invalid model response ({last_error})")
