"""Claude provider (Anthropic API, Amazon Bedrock or Google Vertex AI).

Uses structured outputs (``output_config.format``) so every response is schema-valid
JSON, adaptive thinking, and - on the first-party API - server-side refusal fallbacks.
Enterprise deployments that must keep traffic inside their own cloud account can pick
``platform="bedrock"`` or ``platform="vertex"``; the engine code is unchanged.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from pydantic import ValidationError

from parallax.llm.base import LLMError, T, strict_json_schema

log = logging.getLogger(__name__)

Platform = Literal["anthropic", "bedrock", "vertex"]
DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeLLM:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        platform: Platform = "anthropic",
        effort: str = "high",
        max_tokens: int = 16000,
        region: str | None = None,
        project_id: str | None = None,
        client: Any = None,
    ) -> None:
        self.model = model
        self.platform = platform
        self.effort = effort
        self.max_tokens = max_tokens
        self.name = f"claude:{platform}:{model}"
        self._client = client or self._make_client(platform, region, project_id)

    @staticmethod
    def _make_client(platform: Platform, region: str | None, project_id: str | None) -> Any:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - exercised only without extra
            raise LLMError(
                "The Claude provider needs the 'anthropic' package: "
                "pip install 'parallax-reasoning[anthropic]'"
            ) from exc
        if platform == "bedrock":
            if not region:
                raise LLMError("Bedrock needs a region (PARALLAX_REGION / --region)")
            return anthropic.AnthropicBedrockMantle(aws_region=region)
        if platform == "vertex":
            if not (region and project_id):
                raise LLMError("Vertex needs region and project_id")
            return anthropic.AnthropicVertex(project_id=project_id, region=region)
        return anthropic.Anthropic()

    def generate(
        self,
        task: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: dict[str, Any] | None = None,
    ) -> T:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": strict_json_schema(schema)},
            },
        }
        if self.platform == "anthropic":
            # Server-side fallback re-runs a policy decline on a suitable model inside
            # the same call. Not available on Bedrock / Vertex.
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        response = self._client.beta.messages.create(**kwargs)

        if response.stop_reason == "refusal":
            raise LLMError(f"[{task}] model declined the request")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"[{task}] response truncated at max_tokens={self.max_tokens}")
        text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), None)
        if text is None:
            raise LLMError(f"[{task}] response contained no text block")
        try:
            return schema.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise LLMError(f"[{task}] response did not match schema: {exc}") from exc
