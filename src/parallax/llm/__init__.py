"""LLM providers. Use :func:`get_llm` to build one from a short spec string.

Specs::

    offline                         deterministic heuristics, no network
    claude                          Anthropic API, default model
    claude:<model>                  Anthropic API, explicit model
    bedrock:<model>                 Claude on Amazon Bedrock (needs PARALLAX_REGION)
    vertex:<model>                  Claude on Vertex AI (needs PARALLAX_REGION, PARALLAX_GCP_PROJECT)
"""

from __future__ import annotations

import os

from parallax.llm.base import LLM, LLMError, strict_json_schema
from parallax.llm.offline import OfflineLLM

__all__ = ["LLM", "LLMError", "OfflineLLM", "get_llm", "strict_json_schema"]


def get_llm(spec: str | None = None) -> LLM:
    spec = spec or os.environ.get("PARALLAX_LLM", "offline")
    kind, _, model = spec.partition(":")
    if kind == "offline":
        return OfflineLLM()
    from parallax.llm.claude import DEFAULT_MODEL, ClaudeLLM

    effort = os.environ.get("PARALLAX_EFFORT", "high")
    if kind in ("claude", "anthropic"):
        return ClaudeLLM(model=model or DEFAULT_MODEL, effort=effort)
    if kind == "bedrock":
        return ClaudeLLM(
            model=model or f"anthropic.{DEFAULT_MODEL}",
            platform="bedrock",
            effort=effort,
            region=os.environ.get("PARALLAX_REGION"),
        )
    if kind == "vertex":
        return ClaudeLLM(
            model=model or DEFAULT_MODEL,
            platform="vertex",
            effort=effort,
            region=os.environ.get("PARALLAX_REGION", "global"),
            project_id=os.environ.get("PARALLAX_GCP_PROJECT"),
        )
    raise LLMError(f"unknown LLM spec {spec!r}")
