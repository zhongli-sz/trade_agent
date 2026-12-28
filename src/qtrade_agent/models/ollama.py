"""Local model for prompt-based employees, with optional constrained JSON generation."""

import json

import httpx

from qtrade_agent.domain.models import TokenUsage
from qtrade_agent.engine.contracts import Action, Decision
from qtrade_agent.models.base import ModelError, ModelRequest, ModelResponse


class OllamaProvider:
    async def generate(self, request: ModelRequest) -> ModelResponse:
        size = (
            len(json.dumps([request.messages, request.tools], ensure_ascii=False).encode("utf-8"))
            + request.model.max_output_tokens
            + 128
        )
        if size > 32768:
            raise ModelError("输入超出本地模型的上下文预算，请精简简历、JD 或 Prompt。")
        context = next(n for n in [8192, 16384, 32768] if size <= n)
        body = {
            "model": request.model.name,
            "messages": request.messages,
            "stream": False,
            "format": request.response_schema or "json",
            "options": {
                "temperature": 0,
                "seed": 42,
                "num_ctx": context,
                "num_predict": request.model.max_output_tokens,
            },
        }
        if request.tools:
            body.pop("format")
            body["tools"] = request.tools
            # Ollama expects objects in function.arguments, including prior tool calls.
            messages = []
            for message in request.messages:
                if message["role"] == "assistant":
                    calls = [
                        {"function": {**fn, "arguments": json.loads(fn["arguments"])}}
                        for fn in (call["function"] for call in message["tool_calls"])
                    ]
                    message = {"role": "assistant", "content": "", "tool_calls": calls}
                messages.append(message)
            body["messages"] = messages
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=None) as client:
                reply = await client.post("http://127.0.0.1:11434/api/chat", json=body)
            reply.raise_for_status()
            data = reply.json()
            if not data["done"] or data.get("done_reason") == "length":
                raise ModelError("本地模型回复不完整")
            calls = data["message"].get("tool_calls") or []
            actions = [
                Action(tool=fn["name"], arguments=fn["arguments"])
                for fn in (call["function"] for call in calls)
            ]
            return ModelResponse(
                decision=Decision(actions=actions)
                if actions
                else Decision(answer=data["message"]["content"]),
                usage=TokenUsage(
                    input_tokens=data["prompt_eval_count"], output_tokens=data["eval_count"]
                ),
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ModelError("请检查本地 Ollama 服务、模型及输出格式") from exc
