"""Local service for running the example regression suite without model credentials."""

import os
from pathlib import Path

import uvicorn

from qtrade_agent import ModelPrice
from qtrade_agent.service import create_app

if __package__:
    from .console_demo import roles
else:
    from console_demo import roles

if __name__ == "__main__":
    if not (key := os.environ.get("QTRADE_API_KEY")):
        raise SystemExit("请先设置 QTRADE_API_KEY")
    agents = roles()
    app = create_app(
        Path(os.environ.get("QTRADE_DATA_DIR", ".qtrade/evaluations")),
        {name: agents[name] for name in ("Researcher", "Analyst")},
        api_key=key,
        prices={("offline", "demo"): ModelPrice(input_per_million=5, output_per_million=15)},
        console_dir=os.environ.get("QTRADE_CONSOLE_DIR"),
    )
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("QTRADE_PORT", "8000")))
