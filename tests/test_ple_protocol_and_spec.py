"""Tests for official PLE submission spec, protocol v1 wire framing, and verify_truth."""

import base64
import json
import pathlib

import pytest
import websockets
import yaml

import taskbridge
from scripts.verify_truth import run_verify_truth

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_submission_yaml_meets_official_ple_rules():
    spec = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert set(spec.keys()) <= {"name", "model_api", "model_base_url", "install", "serve", "env"}
    assert spec["model_api"].startswith("google-cloud/")
    assert "{src}/serve.py" in spec["serve"]
    for k, v in (spec.get("env") or {}).items():
        assert isinstance(v, str), f"env.{k} must be quoted string"


def test_verify_truth_passes_cleanly():
    errors = run_verify_truth(REPO_ROOT)
    assert errors == [], f"verify_truth failed: {errors}"


@pytest.mark.asyncio
async def test_taskbridge_serve_protocol_v1_roundtrip():
    """Verifies WebSocket serve protocol v1 handshake, exec/read/write, and done frame."""
    seen_commands: list[str] = []

    async def mini_solve(session: taskbridge.Session) -> str:
        res = await session.exec("echo ok")
        seen_commands.append(res["output"])
        await session.write_file("out/check.txt", "verified")
        raw = await session.read_file("out/check.txt")
        return f"Done: {raw.decode()}"

    server = await websockets.serve(
        lambda ws: taskbridge._session(ws, mini_solve),
        "127.0.0.1",
        0,
        max_size=16 * 2**20,
        ping_interval=None,
    )
    port = server.sockets[0].getsockname()[1]
    stored: dict[str, bytes] = {}
    final_msg = ""

    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "task",
                        "protocol": 1,
                        "session": "test-session-1",
                        "instruction": "Test protocol v1",
                        "workdir": "/app",
                        "limits": {"agent_timeout_sec": 60, "exec_timeout_sec": 30},
                        "mcp_servers": [],
                    }
                )
            )
            while True:
                msg = json.loads(await ws.recv())
                mtype = msg.get("type")
                if mtype == "exec":
                    await ws.send(
                        json.dumps(
                            {
                                "type": "result",
                                "id": msg["id"],
                                "ok": True,
                                "exit_code": 0,
                                "output": "ok\n",
                                "truncated": False,
                                "timed_out": False,
                            }
                        )
                    )
                elif mtype == "write_file":
                    raw = base64.b64decode(msg["content_b64"])
                    stored[msg["path"]] = raw
                    await ws.send(
                        json.dumps({"type": "result", "id": msg["id"], "ok": True, "size": len(raw)})
                    )
                elif mtype == "read_file":
                    data = stored[msg["path"]]
                    await ws.send(
                        json.dumps(
                            {
                                "type": "result",
                                "id": msg["id"],
                                "ok": True,
                                "content_b64": base64.b64encode(data).decode(),
                                "size": len(data),
                                "truncated": False,
                            }
                        )
                    )
                elif mtype == "done":
                    final_msg = msg["final_message"]
                    break
    finally:
        server.close()
        await server.wait_closed()

    assert seen_commands == ["ok\n"]
    assert stored["out/check.txt"] == b"verified"
    assert final_msg == "Done: verified"
