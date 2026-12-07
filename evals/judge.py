"""LLM calls with pinned, hashed prompts and schema-constrained JSON output.

Prompts live in evals/prompts/<name>.md. The first line is a version tag; the
sha256 of the whole file goes into every report so a prompt edit is visible.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import requests

from evals import config

PROMPTS = Path(__file__).resolve().parent / "prompts"


def load_prompt(name: str) -> tuple[str, str]:
    text = (PROMPTS / f"{name}.md").read_text()
    return text, hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    failures: int = 0


@dataclass
class LLM:
    backend: str
    model: str
    usage: Usage = field(default_factory=Usage)

    def describe(self) -> dict:
        return {"backend": self.backend, "model": self.model}

    def json(self, system: str, user: str, schema: dict, max_tokens: int = 2000) -> dict | None:
        """One structured call. Returns None (and counts a failure) instead of raising."""
        self.usage.calls += 1
        try:
            if self.backend == "anthropic":
                return self._anthropic(system, user, schema, max_tokens)
            if self.backend == "ollama":
                return self._ollama(system, user, schema)
            raise ValueError(f"unknown backend {self.backend}")
        except Exception as exc:  # one bad call must not sink a run
            self.usage.failures += 1
            print(f"  llm call failed ({self.model}): {type(exc).__name__}: {exc}")
            return None

    def text(self, system: str, user: str, max_tokens: int = 1500) -> str | None:
        self.usage.calls += 1
        try:
            if self.backend != "anthropic":
                raise ValueError("free-text generation is only wired for the anthropic backend")
            resp = _client().messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": "low"},
            )
            self._count(resp)
            if resp.stop_reason == "refusal":
                raise RuntimeError("refusal")
            return next((b.text for b in resp.content if b.type == "text"), "").strip()
        except Exception as exc:
            self.usage.failures += 1
            print(f"  llm call failed ({self.model}): {type(exc).__name__}: {exc}")
            return None

    def _count(self, resp) -> None:
        self.usage.input_tokens += getattr(resp.usage, "input_tokens", 0) or 0
        self.usage.output_tokens += getattr(resp.usage, "output_tokens", 0) or 0

    def _anthropic(self, system, user, schema, max_tokens):
        resp = _client().messages.create(
            model=self.model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        )
        self._count(resp)
        if resp.stop_reason == "refusal":
            raise RuntimeError("refusal")
        return json.loads(next(b.text for b in resp.content if b.type == "text"))

    def _ollama(self, system, user, schema):
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", timeout=300, json={
            "model": self.model, "stream": False, "think": False, "format": schema,
            "options": {"temperature": 0},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        r.raise_for_status()
        data = r.json()
        self.usage.input_tokens += data.get("prompt_eval_count", 0)
        self.usage.output_tokens += data.get("eval_count", 0)
        return json.loads(data["message"]["content"])


_anthropic_client = None


def _client():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic

        _anthropic_client = anthropic.Anthropic()
    return _anthropic_client


def judge_for(eval_name: str, override: str | None = None) -> LLM:
    """`override` is 'ollama' or 'anthropic:<model>'; default is the pinned judge."""
    if override == "ollama":
        return LLM("ollama", config.OLLAMA_MODEL)
    if override and override.startswith("anthropic:"):
        return LLM("anthropic", override.split(":", 1)[1])
    j = config.JUDGES[eval_name]
    return LLM(j["backend"], j["model"])
