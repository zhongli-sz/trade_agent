"""Loopback Docker service for lostargon/Tiny-Jev. No text generation."""

from threading import Lock
from typing import Annotated

import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from transformers import AutoModel, Qwen2Tokenizer

app = FastAPI(title="QTrade Tiny-Jev")
tokenizer = Qwen2Tokenizer.from_pretrained("/model", local_files_only=True)
model = AutoModel.from_pretrained(
    "/model", local_files_only=True, trust_remote_code=True, dtype=torch.float32
).eval()
model.config.use_cache = False
lock = Lock()
Option = Annotated[str, Field(min_length=1, max_length=512)]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: str = Field(min_length=1, max_length=4096)
    options: list[Option] = Field(min_length=2, max_length=32)


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str = Field(min_length=1, max_length=16384)
    questions: list[Question] = Field(min_length=1, max_length=8)


@app.get("/health")
def health():
    return {"model": "lostargon/Tiny-Jev"}


@app.post("/probabilities")
@torch.inference_mode()
def probabilities(batch: Batch):
    questions = [(q.instructions, q.options) for q in batch.questions]
    # Upstream silently truncates state at 4096. Reject oversized inputs before inference.
    lengths = [
        len(model.encode(tokenizer, batch.state, q, options, max_len=1_000_000)[0])
        for q, options in questions
    ]
    if max(lengths) * len(lengths) > 4096:
        raise HTTPException(422, "Decision batch exceeds the local token budget")
    with lock:
        rows = model.probabilities(tokenizer, batch.state, questions)
    return {**health(), "probabilities": rows, "input_tokens": sum(lengths)}
