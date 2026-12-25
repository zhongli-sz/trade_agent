"""Interactive client for the offline server in examples/service.py."""

import json
import os
import time

import httpx


def main():
    key = os.environ["QTRADE_API_KEY"]
    port = int(os.environ.get("QTRADE_PORT", "8000"))
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}/v1/",
        headers={"Authorization": f"Bearer {key}"},
        timeout=35,
        trust_env=False,
    ) as client:
        task = (
            client.post("tasks", json={"agent": "lead", "input": "复核模拟样本"})
            .raise_for_status()
            .json()
        )
        run = client.post(f"tasks/{task['id']}/runs").raise_for_status().json()
        path = f"runs/{run['id']}"
        print(f"根 Run  {run['id']}")
        with client.stream("GET", f"{path}/stream?tree=true") as stream:
            stream.raise_for_status()
            for line in stream.iter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    print(event["sequence"], event["run_id"], event["event_type"])

        for item in client.get(f"{path}/pending").raise_for_status().json():
            if item["waiting_reason"] != "approval":
                print("需要人工核对写入回执", item["id"])
                return
            payload = item["waiting_payload"]
            print(item["id"], payload["actions"])
            approved = input("批准这批动作？输入 y 批准，其他输入拒绝 ").strip().lower() == "y"
            client.post(
                f"runs/{item['id']}/resume",
                json={"interrupt_id": payload["interrupt_id"], "approved": approved},
            ).raise_for_status()

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            root = client.get(path).raise_for_status().json()
            if root["finished_at"] is not None:
                print(root["status"], root["output"] or root["error"])
                print(client.get(f"{path}/usage").raise_for_status().json())
                return
            time.sleep(0.1)
        print("任务仍未结束，可查询", path)


if __name__ == "__main__":
    main()
