"""LLM abstraction for moment detection. Provider-neutral interface; one Anthropic adapter (official SDK).

The model reads the whole conversation (numbered sentences with topic/thought markers) and proposes moments with
10 scores, rationales, evidence sentence ids and hooks. Nothing it returns is trusted as-is: app.intelligence.detect
re-checks ids, refines boundaries and verifies every quote (app.intelligence.verify).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Protocol

from app.intelligence.presets import CATEGORIES, DIMENSIONS
from app.intelligence.select import STYLES
from app.intelligence.structure import Structure


class LLMError(Exception):
    pass


@dataclass
class Usage:
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    status: str = "ok"
    extra: dict = field(default_factory=dict)


class Provider(Protocol):
    name: str
    model: str

    def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> tuple[dict, Usage]: ...


# ------------------------------------------------------------------ schema + prompt
def _dim_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["score", "rationale", "evidence"],
            "properties": {"score": {"type": "number"}, "rationale": {"type": "string"},
                           "evidence": {"type": "array", "items": {"type": "integer"}}}}


HOOK_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["style", "text", "is_quote", "source_sentences"],
               "properties": {"style": {"type": "string", "enum": list(STYLES)}, "text": {"type": "string"},
                              "is_quote": {"type": "boolean"},
                              "source_sentences": {"type": "array", "items": {"type": "integer"}}}}

MOMENTS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["moments"],
    "properties": {"moments": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["start_sentence", "end_sentence", "category", "title", "title_is_quote", "why", "scores",
                     "hooks"],
        "properties": {
            "start_sentence": {"type": "integer"}, "end_sentence": {"type": "integer"},
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "title": {"type": "string"}, "title_is_quote": {"type": "boolean"},
            "why": {"type": "string"},
            "scores": {"type": "object", "additionalProperties": False, "required": list(DIMENSIONS),
                       "properties": {d: _dim_schema() for d in DIMENSIONS}},
            "hooks": {"type": "array", "items": HOOK_SCHEMA},
        }}}},
}

SYSTEM = """You are the senior editor at a short-form video studio. You read full transcripts of long videos \
(podcasts, interviews, lectures, business talks, gaming streams) and find the moments that work as standalone \
vertical clips.

How to judge a moment:
- Understand the whole conversation first. A moment is a complete thought: it opens with something that makes a \
viewer stay (a claim, a question, a surprise, the start of a story), delivers a payoff, and ends naturally.
- It must make sense to someone who never saw the rest of the video. If it depends on an earlier setup, start at \
the setup. If it ends on a question, include the answer.
- Skip greetings, sponsor reads, housekeeping, rambling and filler. Do not pick moments just because someone is \
loud or uses dramatic words; pick them because of what is actually said.
- Prefer different topics over several takes on the same topic.

Scores: give each of the 10 dimensions a 0-10 score, a one-sentence rationale grounded in what is said, and the \
sentence ids that justify it. Be calibrated: 5 is an ordinary clip, 8+ is rare. These are editorial estimates, \
not predictions of views.

Hooks and titles: never put words in the speaker's mouth. A hook or title marked is_quote=true must be the \
speaker's exact words from the cited sentence ids (you may cut a sentence short, never change words). Paraphrased \
hooks (is_quote=false) must stay faithful to what was said, add no facts or numbers, and will be shown as editor \
text, not as a quote. Write hooks and titles in the language the speaker uses (Hinglish stays Hinglish)."""


def format_transcript(st: Structure, a: int = 0, b: int | None = None) -> str:
    b = len(st.sentences) - 1 if b is None else b
    lines = []
    for s in st.sentences[a:b + 1]:
        if s.idx in st.topic_starts and s.idx:
            lines.append("--- topic change ---")
        elif s.idx in st.unit_starts and s.idx:
            lines.append("")
        m, sec = divmod(int(s.start), 60)
        lines.append(f"S{s.idx} [{m:02d}:{sec:02d}] {s.text}")
    return "\n".join(lines)


def user_prompt(st: Structure, preset: dict, count: int, a: int = 0, b: int | None = None) -> str:
    return (f"Preset: {preset['label']}. Clip length {preset['min_s']}-{preset['max_s']} s "
            f"(about {preset['target_s']} s is ideal). Favour these kinds of moments: {', '.join(preset['prefer'])}.\n"
            f"Return up to {count} moments, best first. Use sentence ids from the transcript for "
            f"start_sentence/end_sentence (inclusive). Give 3 to 5 hooks per moment in different styles.\n\n"
            f"<transcript>\n{format_transcript(st, a, b)}\n</transcript>")


# ------------------------------------------------------------------ Anthropic adapter
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}


class AnthropicProvider:
    """Claude via the official `anthropic` SDK: streaming (long inputs), structured JSON output, prompt caching,
    server-side refusal fallback. Credentials come from the environment (ANTHROPIC_API_KEY) - never from code."""
    name = "anthropic"

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "high"):
        import anthropic
        self.model, self.effort = model, effort
        self.client = anthropic.Anthropic(max_retries=3, timeout=600.0)

    def complete_json(self, system: str, user: str, schema: dict, max_tokens: int = 32000) -> tuple[dict, Usage]:
        import anthropic
        t0 = time.monotonic()
        usage = Usage(self.name, self.model)
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",            # a policy decline is retried on a fallback model server-side
                cache_control={"type": "ephemeral"},
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
                system=system,
                messages=[{"role": "user", "content": user}],
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise LLMError("Claude API key missing or invalid") from e
        except anthropic.RateLimitError as e:
            raise LLMError("Claude API rate limit") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude API error {e.status_code}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Claude API unreachable") from e
        usage.latency_ms = int((time.monotonic() - t0) * 1000)
        u = msg.usage
        usage.tokens_in = (u.input_tokens or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0)
        usage.cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        usage.tokens_out = u.output_tokens or 0
        pin, pout = PRICES.get(self.model, (4.0, 20.0))
        usage.cost_usd = round((usage.tokens_in * pin + usage.cache_read * pin * 0.1 + usage.tokens_out * pout) / 1e6, 6)
        usage.extra = {"served_by": msg.model, "stop_reason": msg.stop_reason}
        if msg.stop_reason == "refusal":
            usage.status = "refusal"
            raise LLMError("the model declined this transcript")
        if msg.stop_reason == "max_tokens":
            usage.status = "truncated"
            raise LLMError("model output was cut off (max_tokens)")
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            return json.loads(text), usage
        except json.JSONDecodeError as e:
            usage.status = "bad_json"
            raise LLMError("model returned invalid JSON") from e


def default_provider() -> Provider | None:
    """The configured provider, or None (heuristic only). Never raises."""
    from app.core.config import get_settings
    s = get_settings()
    if s.llm_provider == "none":
        return None
    if s.llm_provider == "anthropic" and (os.environ.get("ANTHROPIC_API_KEY") or s.anthropic_api_key.get_secret_value()):
        if s.anthropic_api_key.get_secret_value() and not os.environ.get("ANTHROPIC_API_KEY"):
            os.environ["ANTHROPIC_API_KEY"] = s.anthropic_api_key.get_secret_value()
        try:
            return AnthropicProvider(model=s.llm_model, effort=s.llm_effort)
        except Exception:  # noqa: BLE001 - SDK missing etc: fall back to heuristic
            return None
    return None
