"""Local, non-generative System One decisions with lostargon/Tiny-Jev."""

import json
import math
from dataclasses import dataclass
from typing import Annotated, Literal, Self

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from qtrade_agent.domain.models import TokenUsage
from qtrade_agent.engine.contracts import Decision
from qtrade_agent.models.base import ModelError, ModelRequest, ModelResponse

MODEL = "lostargon/Tiny-Jev"
URL = "http://127.0.0.1:18661"


class JevQuestion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["choice", "score", "noul"] = "choice"
    instructions: str = Field(min_length=1, max_length=4096)
    options: tuple[Annotated[str, Field(min_length=1, max_length=512)], ...] = Field(
        default=(), max_length=32
    )

    @model_validator(mode="after")
    def validate_options(self) -> Self:
        if self.kind == "noul":
            if self.options:
                raise ValueError("Noul uses a fixed no/yes scale")
        elif len(self.options) < 2 or len(set(self.options)) != len(self.options):
            raise ValueError("Provide at least two distinct options")
        if not self.instructions.strip() or any(not opt.strip() for opt in self.options):
            raise ValueError("Empty instructions or option")
        return self

    @property
    def labels(self):
        return self.options or ("no", "yes")


@dataclass(frozen=True)
class JevAnswer:
    value: str | float
    confidence: float
    probabilities: dict[str, float]


class _Reply(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    model: str
    probabilities: list[list[Annotated[float, Field(ge=0, le=1)]]]
    input_tokens: int = Field(gt=0)


class JevProvider:
    """A fixed loopback endpoint. Never forward a failed decision to another model."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    async def decide(
        self, state: str | dict, questions: list[JevQuestion]
    ) -> tuple[list[JevAnswer], TokenUsage]:
        if not 1 <= len(questions) <= 8:
            raise ValueError("Expected 1 to 8 questions per batch")
        payload = {
            "state": state if isinstance(state, str) else json.dumps(state, ensure_ascii=False),
            "questions": [{"instructions": q.instructions, "options": q.labels} for q in questions],
        }
        try:
            async with httpx.AsyncClient(
                transport=self.transport, trust_env=False, timeout=10
            ) as client:
                reply = await client.post(URL + "/probabilities", json=payload)
            if reply.status_code == 422:
                raise ModelError("Tiny-Jev 输入超过限制，请精简材料或减少问题数")
            reply.raise_for_status()
        except httpx.HTTPError:
            raise ModelError("Tiny-Jev 本地服务不可用，请检查 Docker 容器") from None
        try:
            data = _Reply.model_validate_json(reply.content)
            if data.model != MODEL:
                raise ValueError
            answers = []
            for q, row in zip(questions, data.probabilities, strict=True):
                if not math.isclose(sum(row), 1, abs_tol=1e-5):
                    raise ValueError
                distribution = dict(zip(q.labels, row, strict=True))
                value = max(distribution, key=distribution.__getitem__)
                if q.kind == "noul":
                    value = distribution["yes"]
                elif q.kind == "score":
                    value = sum(i * p for i, p in enumerate(row))
                answers.append(JevAnswer(value, max(row), distribution))
        except ValueError:
            raise ModelError("Tiny-Jev 返回的模型或概率分布无效") from None
        return answers, TokenUsage(input_tokens=data.input_tokens, output_tokens=0)

    async def generate(self, request: ModelRequest) -> ModelResponse:
        if (
            request.model.name != MODEL
            or request.tools
            or [m["role"] for m in request.messages] != ["system", "user"]
        ):
            raise ModelError("Tiny-Jev 只支持单轮判断，请移除工具和历史消息并检查模型名")
        system, user = (m["content"] for m in request.messages)
        schema = request.response_schema
        try:
            if schema is None:
                questions = [JevQuestion(instructions=system, options=request.model.choices)]
            else:
                fields = schema["properties"]
                questions = [
                    JevQuestion(
                        instructions=(
                            (f"{name}：" if len(fields) > 1 else "")
                            + field["description"]
                            + "\n"
                            + system
                        ),
                        options=field["enum"],
                    )
                    for name, field in fields.items()
                ]
            answers, usage = await self.decide(user, questions)
        except (KeyError, ValueError):
            raise ModelError("Tiny-Jev 需要 1–8 个简短判断，每个判断需提供 2–32 个选项") from None
        minimum = min(a.confidence for a in answers)
        if minimum < request.model.min_confidence:
            raise ModelError(
                f"Tiny-Jev 置信度不足（{minimum:.1%}，要求 {request.model.min_confidence:.1%}），请人工复核"
            )
        answer = (
            answers[0].value
            if schema is None
            else json.dumps(
                {k: a.value for k, a in zip(fields, answers, strict=True)}, ensure_ascii=False
            )
        )
        return ModelResponse(decision=Decision(answer=answer), usage=usage)
