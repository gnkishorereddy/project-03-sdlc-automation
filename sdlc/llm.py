"""LangChain chat models and an offline heuristic model for demos."""
import json
import math
import re
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from textwrap import shorten

from langchain.chat_models import init_chat_model
from langchain_core.prompts import ChatPromptTemplate

from .config import LLM_TIMEOUT_SECONDS, Settings

CHAT_PROMPT = ChatPromptTemplate.from_messages([("system", "{system}"), ("human", "{prompt}")])

OPENAI_QUOTA_CODES = {
    "insufficient_quota", "billing_hard_limit_reached", "credit_balance_exhausted",
    "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
}


def _retry_after(headers) -> float:
    delays = [0.0]
    for key, denominator in (("retry-after-ms", 1000), ("retry-after", 1)):
        value = headers.get(key)
        if not value:
            continue
        try:
            delay = float(value) / denominator
        except ValueError:
            if key != "retry-after":
                continue
            try:
                until = parsedate_to_datetime(value)
                if until.tzinfo is None:
                    until = until.replace(tzinfo=timezone.utc)
                delay = (until - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                continue
        if math.isfinite(delay):
            delays.append(delay)
    return max(delays)


def provider_limit(error: Exception) -> tuple[str, str, float] | None:
    """Recognize SDK capacity errors without exposing raw provider response text."""
    from anthropic import APIStatusError as AnthropicError
    from openai import APIStatusError as OpenAIError

    if isinstance(error, OpenAIError):
        provider = "OpenAI"
    elif isinstance(error, AnthropicError):
        provider = "Anthropic"
    else:
        return None

    body = error.body if isinstance(error.body, dict) else {}
    details = body.get("error", body)
    details = details if isinstance(details, dict) else {}
    status = error.status_code
    if status == 402 or (provider == "OpenAI" and any(
        details.get(key) in OPENAI_QUOTA_CODES for key in ("code", "type") if isinstance(details.get(key), str)
    )):
        return provider, "quota", 0
    if provider == "Anthropic" and status in {400, 429}:
        metadata = details.get("details")
        if isinstance(metadata, dict) and metadata.get("error_code") == "enforced_spend_limit_reached":
            return provider, "quota", 0
        message = str(details.get("message", "")).lower()
        if ("credit balance" in message and ("too low" in message or "insufficient" in message)
                or "monthly spend limit" in message):
            return provider, "quota", 0
    if status == 429 or (provider == "Anthropic" and status == 529):
        return provider, "overload" if status == 529 else "rate", _retry_after(error.response.headers)
    return None


class LLM(ABC):
    @abstractmethod
    def complete(self, system: str, prompt: str, max_tokens: int = 4000) -> str: ...


class AnthropicLLM(LLM):
    def __init__(self, model: str):
        self.model = init_chat_model(
            model, model_provider="anthropic", timeout=LLM_TIMEOUT_SECONDS, max_retries=0,
        )

    def complete(self, system, prompt, max_tokens=4000):
        chain = CHAT_PROMPT | self.model.bind(max_tokens=max_tokens)
        return str(chain.invoke({"system": system, "prompt": prompt}).text)


class OpenAILLM(LLM):
    def __init__(self, model: str):
        self.model = init_chat_model(
            model, model_provider="openai", timeout=LLM_TIMEOUT_SECONDS, max_retries=0,
            use_responses_api=False,
        )

    def complete(self, system, prompt, max_tokens=4000, *, schema=None):
        options = {"max_tokens": max_tokens}
        if schema is not None:
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "strict": True, "schema": schema.model_json_schema()},
            }
        chain = CHAT_PROMPT | self.model.bind(**options)
        return str(chain.invoke({"system": system, "prompt": prompt}).text)


def extract_json(text: str):
    """Robustly pull the first JSON object/array out of an LLM reply (handles ``` fences and chatter)."""
    text = re.sub(r"```(?:json)?", "", text)
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return dec.raw_decode(text[i:])[0]
            except json.JSONDecodeError:
                continue
    raise ValueError("No valid JSON found in LLM output")


# ---------------------------------------------------------------- offline mock
_REQ = re.compile(r"\b(shall|must|should|will be able to|can|may|only|required)\b", re.I)
_ROLES = ["customer", "admin", "administrator", "manager", "agent", "user", "tester", "developer"]


class MockLLM(LLM):
    """Deterministic heuristic 'LLM' for demos/tests. Real quality needs a real model."""

    def complete(self, system, prompt, max_tokens=4000):
        task = re.search(r"TASK:\s*(\w+)", prompt).group(1)
        payload = {}
        if "INPUT_JSON:" in prompt:
            payload = json.JSONDecoder().raw_decode(prompt.split("INPUT_JSON:", 1)[1].lstrip())[0]
        fn = {"requirements": self._requirements, "analyze_requirements": self._analysis,
              "user_stories": self._stories, "task_draft": self._task_draft,
              "test_cases": self._tests, "task_test_cases": self._task_tests, "refine": self._refine}[task]
        return json.dumps(fn(prompt, payload))

    @staticmethod
    def _task_draft(prompt, payload):
        details = {}
        for label, text in payload["requirements"].items():
            statement = re.sub(r"^(?:FR|NFR|BR|CON|REQ|C)-[\w-]+[:.]?\s*", "", text, flags=re.I)
            action = re.sub(r"^(?:the|this)\s+[^.!?]{1,60}?\s+(?:must|shall|should)\s+", "", statement, flags=re.I)
            details[label] = action[:1].upper() + action[1:]
        actions = [detail.rstrip(".") for detail in details.values()]
        separator = " + "
        title = separator.join(actions)
        if len(title) > 200:
            width = (200 - len(separator) * (len(actions) - 1)) // len(actions)
            if width < 1:
                raise ValueError("Select fewer related requirements for a single task draft.")
            title = separator.join(shorten(action, width=width, placeholder="…") for action in actions)
        return {"title": title, "details": details}

    def _requirements(self, prompt, payload):
        context = prompt.split("CONTEXT:", 1)[1].split("INPUT_JSON:", 1)[0].strip()
        text = context.split("\n", 1)[1].strip()
        statements = []
        for line in text.splitlines():
            if line.strip().count("|") >= 2:
                statements.append(line.strip())
            else:
                statements.extend(re.split(r"(?<=[.!?])\s+|(?=\b(?:FR|NFR|BR|CON|REQ|C)-\d+:)", line))
        requirements = []
        section = payload.get("section", "").lower()
        for statement in statements:
            statement = statement.strip()
            if not statement or not (_REQ.search(statement) or re.match(r"(?:FR|NFR|BR|CON|REQ|C)-\d+:", statement)):
                continue
            upper, lower = statement.upper(), statement.lower()
            if re.search(r"\bNFR-", upper):
                category = "non_functional"
            elif re.search(r"\bBR-", upper):
                category = "business_rule"
            elif re.search(r"\b(?:CON|C)-", upper):
                category = "constraint"
            elif re.search(r"\bFR-", upper):
                category = "functional"
            elif "business rule" in section or lower.startswith("only "):
                category = "business_rule"
            elif "constraint" in section or re.search(r"\b(python|postgresql|technology stack)\b", lower):
                category = "constraint"
            elif "non-functional" in section or re.search(r"\b(latency|availability|encrypt|seconds)\b", lower):
                category = "non_functional"
            else:
                category = "functional"
            requirements.append({"text": statement, "category": category, "evidence": statement})
        return {"requirements": requirements}

    @staticmethod
    def _analysis(prompt, payload):
        requirements, findings = payload["requirements"], []
        def body(text):
            text = re.sub(r"^(?:FR|NFR|BR|CON|REQ|C)-[\w-]+[:.]?\s*", "", text, flags=re.I)
            return " ".join(text.lower().split()).rstrip(".!?")
        for req in requirements:
            if re.search(r"\b(fast|quickly|user-friendly|appropriate|sufficient|soon|secure)\b|normal load|as needed", req["text"], re.I):
                findings.append({"kind": "ambiguous", "requirement_ids": [req["id"]],
                                 "description": "Wording lacks a measurable definition; request a precise acceptance threshold."})
            if re.search(r"\b(TBD|TBC|TODO)\b|to be decided|\b(shall|must|should|when|if)\s*[.!?]?$", req["text"], re.I):
                findings.append({"kind": "incomplete", "requirement_ids": [req["id"]],
                                 "description": "A behavior, condition or decision is missing; clarify it without changing the source."})
        for i, left in enumerate(requirements):
            for right in requirements[i + 1:]:
                a, b = body(left["text"]), body(right["text"])
                ids = [left["id"], right["id"]]
                if a == b:
                    findings.append({"kind": "duplicate", "requirement_ids": ids,
                                     "description": "Statements repeat the same original obligation."})
                else:
                    numbers = lambda text: re.sub(r"\d+(?:[.,]\d+)*", "#", text)
                    positive = lambda text: " ".join(re.sub(r"\bnot\b", "", text).split())
                    if numbers(a) == numbers(b) or (positive(a) == positive(b) and ("not" in a.split()) != ("not" in b.split())):
                        findings.append({"kind": "conflicting", "requirement_ids": ids,
                                         "description": "Potential conflict: matching statements have different limits or opposite obligations. Review together."})
        return {"findings": findings}

    @staticmethod
    def _requirement_stories(payload):
        stories = []
        combine = payload.get("combine_requirements", False)
        for req in payload["requirements"]:
            sentence = re.sub(r"^(?:FR|NFR|BR|CON|REQ|C)-[\w-]+[:.]?\s*", "", req["text"], flags=re.I)
            role = next((r for r in _ROLES if re.search(rf"\b{r}s?\b", sentence, re.I)), "user")
            goal = re.sub(r"^(the\s+)?(system|application|platform|portal)\s+(shall|must|should|will)\s+", "",
                          sentence, flags=re.I).rstrip(".")
            goal = re.sub(r"^(allow|enable)\s+\w+\s+to\s+", "", goal, flags=re.I)
            if not goal:
                continue
            goal = goal[0].lower() + goal[1:]
            stories.append({"title": " ".join(goal.split()[:8]).capitalize(), "as_a": role,
                            "i_want": goal, "so_that": "the original requirement is fulfilled and traceable",
                            "acceptance_criteria": [
                                f"Given a valid {role}, when they {goal}, then the system completes the action successfully",
                                f"Given invalid or missing input, when the {role} attempts to {goal}, then a clear error is shown and no data is changed"],
                            "priority": "Must" if re.search(r"shall|must", sentence, re.I) else "Should",
                            "sources": req["sources"], "requirement_ids": [req["id"]],
                            "criterion_requirement_ids": [[req["id"]], [req["id"]]]})
            if not combine and len(stories) >= payload.get("max_items", 8):
                break
        if combine and stories:
            combined = stories[0].copy()
            criteria = {}
            for story in stories:
                for criterion, links in zip(story["acceptance_criteria"], story["criterion_requirement_ids"]):
                    ids = criteria.setdefault(criterion, [])
                    ids.extend(rid for rid in links if rid not in ids)
            combined.update(
                acceptance_criteria=list(criteria), criterion_requirement_ids=list(criteria.values()),
                requirement_ids=[rid for story in stories for rid in story["requirement_ids"]],
                sources=list(dict.fromkeys(source for story in stories for source in story["sources"])),
            )
            return {"stories": [combined]}
        return {"stories": stories}

    def _stories(self, prompt, payload):
        if "requirements" in payload:
            return self._requirement_stories(payload)
        ctx = prompt.split("CONTEXT:", 1)[1].split("INPUT_JSON:", 1)[0]
        blocks = re.finditer(r"\[(S\d+)\] \(([^)]*)\)\n(.*?)(?=\n\[S\d+\] \(|\Z)", ctx, re.S)
        limit, stories, seen = payload.get("max_items", 8), [], set()
        for m in blocks:
            label, text = m.group(1), m.group(3)
            for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
                sent = re.sub(r"^(\W*|[A-Z]{2,}-\d+:?\s*)", "", sent.strip())
                if len(sent.split()) < 5 or not _REQ.search(sent) or sent.lower() in seen:
                    continue
                seen.add(sent.lower())
                role = next((r for r in _ROLES if re.search(rf"\b{r}s?\b", sent, re.I)), "user")
                goal = re.sub(r"^(the\s+)?(system|application|platform|portal)\s+(shall|must|should|will)\s+", "",
                              sent, flags=re.I).rstrip(".")
                goal = re.sub(r"^(allow|enable)\s+\w+\s+to\s+", "", goal, flags=re.I)
                stories.append({
                    "title": " ".join(goal.split()[:8]).capitalize(),
                    "as_a": role, "i_want": goal[0].lower() + goal[1:],
                    "so_that": "the business requirement is fulfilled and traceable",
                    "acceptance_criteria": [
                        f"Given a valid {role}, when they {goal[0].lower() + goal[1:]}, then the system completes the action successfully",
                        f"Given invalid or missing input, when the {role} attempts to {goal[0].lower() + goal[1:]}, then a clear error is shown and no data is changed",
                    ],
                    "priority": "Must" if re.search(r"shall|must", sent, re.I) else "Should",
                    "sources": [label],
                })
                if len(stories) >= limit:
                    return {"stories": stories}
        return {"stories": stories}

    @staticmethod
    def _case(story, idx, kind):
        crit = story["acceptance_criteria"][idx]
        return {
            "story_id": story["id"],
            "title": f"{kind}: {story['title']}",
            "type": "Positive" if kind == "Verify" else "Negative",
            "preconditions": f"{story['as_a'].capitalize()} account exists and is authenticated",
            "steps": [f"Set up the scenario: {crit.split(', when')[0]}",
                      f"Perform the action: {crit.split(', when ', 1)[-1].split(', then ', 1)[0]}", "Observe the system response"],
            "expected": crit.split("then ", 1)[-1],
            "covers": [idx], "sources": story.get("sources", []),
        }

    def _tests(self, prompt, payload):
        cases = []
        for s in payload["stories"]:
            for i in range(len(s["acceptance_criteria"])):
                cases.append(self._case(s, i, "Verify" if i == 0 else "Reject"))
        return {"test_cases": cases}

    @staticmethod
    def _task_tests(prompt, payload):
        return {"test_cases": [
            {"title": f"Verify {payload['title']} ({i + 1})", "steps": [
                f"Set up a scenario for: {requirement}", f"Perform the task: {payload['description']}",
            ], "expected": f"The behavior satisfies: {requirement}", "covers": [i]}
            for i, requirement in enumerate(payload["requirements"])
        ]}

    def _refine(self, prompt, payload):
        stories = {s["id"]: s for s in payload["stories"]}
        added = [self._case(stories[u["story_id"]], u["criterion_index"], "Verify")
                 for u in payload["uncovered"] if u["story_id"] in stories]
        return {"stories": payload["stories"], "added_test_cases": added,
                "notes": [f"Added {len(added)} test case(s) to close coverage gaps."] if added else ["No gaps found."]}


def get_llm(s: Settings) -> LLM:
    p = s.llm_provider.lower()
    if p == "anthropic":
        return AnthropicLLM(s.anthropic_model)
    if p == "openai":
        return OpenAILLM(s.openai_model)
    if p == "mock":
        return MockLLM()
    raise ValueError(f"Unsupported LLM provider: {s.llm_provider!r}. Choose mock, anthropic or openai.")
