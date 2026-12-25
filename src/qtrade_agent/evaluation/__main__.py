"""Run a dataset on a service and return a CI-friendly exit code."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

from qtrade_agent.evaluation.models import DatasetSpec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--workspace", default="default")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--baseline")
    parser.add_argument("--min-pass-rate", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not (key := os.environ.get("QTRADE_API_KEY")):
        parser.error("Set QTRADE_API_KEY")
    if not 0 <= args.min_pass_rate <= 1 or not 0 < args.timeout < float("inf"):
        parser.error("Expected pass rate between 0 and 1 and positive timeout")
    try:
        spec = DatasetSpec.model_validate_json(args.file.read_bytes())
        with httpx.Client(
            base_url=args.url.rstrip("/") + "/v1/",
            headers={"Authorization": "Bearer " + key},
            timeout=30,
        ) as c:
            dataset = (
                c.post(
                    "datasets",
                    params={"workspace_id": args.workspace},
                    json=spec.model_dump(mode="json"),
                )
                .raise_for_status()
                .json()
            )
            job = (
                c.post(
                    "evaluations",
                    json={
                        "dataset_id": dataset["id"],
                        "agent": args.agent,
                        "baseline_id": args.baseline,
                        "min_pass_rate": args.min_pass_rate,
                    },
                )
                .raise_for_status()
                .json()
            )
            path = "evaluations/" + job["id"]
            print(f"Evaluation {job['id']}", file=sys.stderr)
            deadline = time.monotonic() + args.timeout
            while True:
                report = c.get(path).raise_for_status().json()
                if report["evaluation"]["status"] != "running":
                    break
                if time.monotonic() >= deadline:
                    c.post(path + "/cancel").raise_for_status()
                    raise TimeoutError("Evaluation timed out, cancellation requested")
                time.sleep(0.4)
        data = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            args.output.write_text(data + "\n", encoding="utf-8")
        print(data)
        if report["evaluation"]["status"] != "completed":
            return 2
        return 0 if report["summary"]["gate_passed"] else 1
    except (httpx.HTTPError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
