import json
import sys
from pathlib import Path

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import ssh_runner  # noqa: E402
from routes import run_task  # noqa: E402


def _run_with_exit_code(monkeypatch, returncode):
    monkeypatch.setattr(
        ssh_runner, "run_remote_preflight",
        lambda repo: {"schema_version": 1, "overall": "OK", "checks": {}},
    )

    class Process:
        stdout = iter(['{"type":"result","result":"partial"}\n'])

        def wait(self):
            return returncode

    process = Process()
    process.returncode = returncode
    monkeypatch.setattr(ssh_runner.subprocess, "Popen", lambda cmd, **kwargs: process)
    return [json.loads(line) for line in ssh_runner.run_remote_agent("work")]


def test_exit_255_is_reported_as_ssh_connection_failure(monkeypatch):
    error = _run_with_exit_code(monkeypatch, 255)[-1]
    assert error["type"] == "gateway_error"
    assert error["reason"] == "ssh_connection"
    assert error["exit_code"] == 255
    assert "SSH接続の失敗" in error["message"]


@pytest.mark.parametrize("returncode", [1, 2, 130])
def test_other_non_zero_exit_is_reported_as_agent_failure(monkeypatch, returncode):
    error = _run_with_exit_code(monkeypatch, returncode)[-1]
    assert error["type"] == "gateway_error"
    assert error["reason"] == "agent_exit"
    assert error["exit_code"] == returncode
    assert f"終了コード{returncode}" in error["message"]
    assert "SSH接続の失敗" not in error["message"]


def test_exit_0_emits_no_gateway_error(monkeypatch):
    events = _run_with_exit_code(monkeypatch, 0)
    assert all(event.get("type") != "gateway_error" for event in events)


def _health_body(monkeypatch, events):
    app = Flask(__name__)
    app.register_blueprint(run_task.run_task_blueprint)
    calls = []

    def fake_board(*parts, **kwargs):
        calls.append(parts)
        if "start" in parts:
            return 0, json.dumps({"run_id": "run-1"})
        return 0, "{}"

    monkeypatch.setattr(run_task, "_board_command", fake_board)
    monkeypatch.setattr(
        run_task, "run_remote_agent",
        lambda *args, **kwargs: iter([json.dumps(event, ensure_ascii=False) for event in events]),
    )
    app.test_client().post(
        "/api/run", json={"source": "kobito", "prompt": "execute one pass"},
    ).get_data()
    adds = [call for call in calls if call[0] == "add" and "kobito-health" in call]
    assert len(adds) == 1
    return adds[0][adds[0].index("--body") + 1]


def test_board_body_for_ssh_failure_keeps_connection_steps(monkeypatch):
    body = _health_body(monkeypatch, [ssh_runner.remote_exit_error(255)])
    assert "原因: SSH接続の失敗" in body
    assert "Macの起動、Tailscale、SSH接続" in body


def test_board_body_for_agent_failure_points_to_agent_output(monkeypatch):
    body = _health_body(monkeypatch, [ssh_runner.remote_exit_error(1)])
    assert "原因: エージェントが終了コード1で失敗" in body
    assert "Macへの接続はできています" in body
    assert "Macの起動、Tailscale" not in body


def test_codex_turn_failure_is_treated_as_agent_failure(monkeypatch):
    body = _health_body(monkeypatch, [{"type": "turn.failed", "error": {"message": "usage limit"}}])
    assert "codex turn failed: usage limit" in body
    assert "Macへの接続はできています" in body
