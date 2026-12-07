"""Provider-agnostic LLM interface.

The engine never talks to a vendor SDK directly. It calls :meth:`LLM.generate` with a
*task name*, a system prompt, a user prompt and a pydantic schema, and gets back a
validated instance of that schema. The task name lets non-LLM providers (the offline
heuristic provider, test fakes, a cached replay provider) dispatch without parsing
prompts.
"""

from __future__ import annotations

from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


@runtime_checkable
class LLM(Protocol):
    name: str

    def generate(
        self,
        task: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: dict[str, Any] | None = None,
    ) -> T:
        """Return a validated ``schema`` instance.

        ``context`` carries the structured inputs the prompt was rendered from. LLM
        providers ignore it; heuristic providers use it instead of the prompt text.
        """
        ...


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema adapted for constrained decoding.

    Structured-output engines want every object closed (``additionalProperties:
    false``) and every property listed in ``required``; ``$defs`` are inlined.
    """

    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return resolve(dict(defs[name]))
            out = {k: resolve(v) for k, v in node.items() if k not in ("title", "default")}
            if out.get("type") == "object" and "properties" in out:
                out["additionalProperties"] = False
                out["required"] = list(out["properties"].keys())
            return out
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)
