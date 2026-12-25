"""Non-streaming Chat Completions transport. LangGraph owns retry policy."""

import json

import httpx
from pydantic import SecretStr

from qtrade_agent.domain.models import TokenUsage
from qtrade_agent.engine.contracts import Action, Decision
from qtrade_agent.models.base import ModelError, ModelRequest, ModelResponse


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key.strip():
            raise ValueError("A non-empty API key is required")
        self._key = SecretStr(api_key)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._transport = transport

    async def generate(self, request: ModelRequest) -> ModelResponse:
        payload = {
            "model": request.model.name,
            "messages": request.messages,
            "max_completion_tokens": request.model.max_output_tokens,
        }
        if request.tools:
            payload["tools"] = request.tools
        if request.model.temperature is not None:
            payload["temperature"] = request.model.temperature

        headers = {"Authorization": f"Bearer {self._key.get_secret_value()}"}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=None) as client:
                response = await client.post(self._url, json=payload, headers=headers)
        except httpx.TimeoutException:
            raise TimeoutError("Model request timed out") from None
        except httpx.TransportError:
            raise ConnectionError("Model transport unavailable") from None
        code = response.status_code
        if code in (408, 429) or code >= 500:
            raise ConnectionError(f"Transient model HTTP {code}")
        if not response.is_success:
            raise ModelError(f"Model HTTP {code}")
        try:
            return self._parse(response.json())
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            raise ModelError("Invalid Chat Completions response") from None

    @staticmethod
    def _parse(body: dict) -> ModelResponse:
        choice = body["choices"][0]
        message = choice["message"]
        if message.get("refusal") or choice["finish_reason"] not in ("stop", "tool_calls"):
            raise ModelError("Refused or incomplete model response")
        calls = message.get("tool_calls") or []
        if bool(calls) != (choice["finish_reason"] == "tool_calls"):
            raise ModelError("Inconsistent tool call response")
        actions = []
        for call in calls:
            if call["type"] != "function" or not call["id"]:
                raise ModelError("Invalid function call")
            fn = call["function"]
            actions.append(
                Action(tool=fn["name"], arguments=json.loads(fn["arguments"]), call_id=call["id"])
            )
        decision = Decision(actions=actions) if actions else Decision(answer=message["content"])
        usage = body.get("usage")
        return ModelResponse(
            decision=decision,
            usage=TokenUsage(
                input_tokens=usage["prompt_tokens"], output_tokens=usage["completion_tokens"]
            )
            if usage
            else None,
        )
