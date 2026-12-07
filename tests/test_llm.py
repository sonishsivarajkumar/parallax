from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from parallax.engine import schemas as S
from parallax.llm import LLMError, OfflineLLM, get_llm, strict_json_schema
from parallax.llm.claude import ClaudeLLM


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


@pytest.mark.parametrize(
    "schema", [S.CandidateProposals, S.QueryPlan, S.Extraction, S.ScoreSheet, S.Challenge]
)
def test_strict_schema_is_closed_and_inlined(schema):
    js = strict_json_schema(schema)
    assert "$defs" not in json.dumps(js) and "$ref" not in json.dumps(js)
    for node in _walk(js):
        if node.get("type") == "object" and "properties" in node:
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])


class FakeMessages:
    def __init__(self, text: str | None, stop_reason: str = "end_turn") -> None:
        self.text, self.stop_reason, self.calls = text, stop_reason, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        content = [SimpleNamespace(type="text", text=self.text)] if self.text is not None else []
        return SimpleNamespace(stop_reason=self.stop_reason, content=content)


def _client(messages: FakeMessages):
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def test_claude_builds_structured_request_and_parses():
    payload = {"counterarguments": ["x"], "queries": ["y"]}
    msgs = FakeMessages(json.dumps(payload))
    llm = ClaudeLLM(client=_client(msgs))
    out = llm.generate("challenge", "sys", "prompt", S.Challenge)
    assert out.queries == ["y"]
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] == "high"
    assert call["fallbacks"] == "default" and call["betas"]
    assert "thinking" not in call  # adaptive by default on current models


def test_claude_omits_fallbacks_on_bedrock():
    msgs = FakeMessages(json.dumps({"counterarguments": [], "queries": []}))
    ClaudeLLM(platform="bedrock", client=_client(msgs)).generate("challenge", "s", "p", S.Challenge)
    assert "fallbacks" not in msgs.calls[0] and "betas" not in msgs.calls[0]


@pytest.mark.parametrize(
    ("text", "stop", "match"),
    [
        (None, "refusal", "declined"),
        ("{}", "max_tokens", "truncated"),
        (None, "end_turn", "no text"),
        ("not json", "end_turn", "schema"),
    ],
)
def test_claude_error_paths(text, stop, match):
    with pytest.raises(LLMError, match=match):
        ClaudeLLM(client=_client(FakeMessages(text, stop))).generate("t", "s", "p", S.Challenge)


def test_get_llm_specs(monkeypatch):
    monkeypatch.delenv("PARALLAX_LLM", raising=False)
    assert isinstance(get_llm(), OfflineLLM)
    assert isinstance(get_llm("offline"), OfflineLLM)
    with pytest.raises(LLMError):
        get_llm("nope:thing")


def test_offline_rejects_unknown_task():
    with pytest.raises(LLMError):
        OfflineLLM().generate("mystery", "s", "p", S.Challenge, {})
