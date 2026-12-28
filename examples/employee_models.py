"""Optional server-side model bindings shared by the example services."""

import os
import shutil
from pathlib import Path

from qtrade_agent import CodexCLIProvider, ModelSpec, OpenAICompatibleProvider
from qtrade_agent.employees.agent import Models
from qtrade_agent.models.jev import MODEL as TINY_JEV
from qtrade_agent.models.jev import JevProvider
from qtrade_agent.models.ollama import OllamaProvider


def employee_models() -> Models:
    models: Models = {}
    # Explicit empty values opt out, including for the offline console test fixture.
    if name := os.environ.get(
        "QTRADE_EMPLOYEE_CODEX_MODEL", "default" if shutil.which("codex") else ""
    ):
        models["codex"] = (
            ModelSpec(provider="codex", name=name),
            CodexCLIProvider(single_attempt=True),
        )
    if name := os.environ.get(
        "QTRADE_EMPLOYEE_OLLAMA_MODEL", "mistral" if shutil.which("ollama") else ""
    ):
        models["ollama"] = (ModelSpec(provider="ollama", name=name), OllamaProvider())
    if name := os.environ.get("QTRADE_EMPLOYEE_CHAT_MODEL"):
        models["chat"] = (
            ModelSpec(provider="chat", name=name),
            OpenAICompatibleProvider(
                api_key=os.environ["OPENAI_API_KEY"],
                base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            ),
        )
    installed = Path(__file__).resolve().parents[1] / ".qtrade/tiny-jev/model.safetensors"
    if name := os.getenv("QTRADE_EMPLOYEE_JEV_MODEL", TINY_JEV if installed.is_file() else ""):
        models["jev"] = (
            ModelSpec(provider="jev", name=name, min_confidence=0.8, max_output_tokens=1),
            JevProvider(),
        )
    return models
