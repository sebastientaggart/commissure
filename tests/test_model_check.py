"""Tests for read-only `commissure model check` (#30)."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from commissure.cli import EXIT_FAILED, EXIT_OK, EXIT_USAGE
from commissure.llm import (
    LLMTransportError,
    TransportRequest,
    TransportResponse,
    use_transport,
)


class _RecordingTransport:
    """In-memory transport that returns scripted responses or raises scripted errors."""

    def __init__(self, script: list[TransportResponse | BaseException]) -> None:
        self._script = list(script)
        self.requests: list[TransportRequest] = []

    @property
    def hits(self) -> int:
        return len(self.requests)

    def request(self, req: TransportRequest) -> TransportResponse:
        self.requests.append(req)
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _dead_local_url() -> str:
    """A localhost base_url with nothing listening (bound, then closed)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}/v1"


@contextmanager
def _fake_openai_server(
    *,
    models: list[dict[str, Any]],
    completion_content: str,
    prompt_tokens: int = 42,
    completion_tokens: int = 18,
) -> Iterator[tuple[str, list[str]]]:
    """Spin up a minimal loopback OpenAI-compatible HTTP server on an ephemeral port."""
    paths_seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            paths_seen.append(f"GET {self.path}")
            if self.path == "/v1/models":
                body = json.dumps({"object": "list", "data": models}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            paths_seen.append(f"POST {self.path}")
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if self.path == "/v1/chat/completions":
                payload = {
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 1_700_000_000,
                    "model": models[0]["id"] if models else "test-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": completion_content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                    },
                }
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/v1", paths_seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_config_and_usage_errors_exit_2_without_calling_transport(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-oa-test-key")
    monkeypatch.chdir(tmp_path)

    transport = _RecordingTransport([])

    # Invalid model specifications.
    for bad_spec in ("invalid-no-colon", "ollama:", "bogus:model", ""):
        with use_transport(transport):
            res = cli("model", "check", bad_spec, "--json")
        assert res.exit_code == EXIT_USAGE, (bad_spec, res.output)
        assert transport.hits == 0

    # Remote endpoints refused without --allow-remote.
    for args in (
        ("openrouter:anthropic/claude-sonnet-4",),
        ("anthropic:claude-sonnet-4-5",),
        ("openai:gpt-4o-mini",),
        ("llamacpp:qwen2.5", "--base-url", "http://10.0.0.5:8080/v1"),
        ("ollama:qwen2.5:7b", "--base-url", "http://10.0.0.5:11434"),
    ):
        with use_transport(transport):
            res = cli("model", "check", *args, "--json")
        assert res.exit_code == EXIT_USAGE, (args, res.output)
        assert "--allow-remote" in res.stderr
        assert transport.hits == 0

    # Non-positive or non-finite timeout, and blank base_url.
    for bad_timeout in ("0", "-1", "nan", "inf"):
        with use_transport(transport):
            res = cli("model", "check", "ollama:qwen2.5:7b", "--timeout", bad_timeout)
        assert res.exit_code == EXIT_USAGE, (bad_timeout, res.output)
        assert transport.hits == 0

    for bad_url in ("", "   "):
        with use_transport(transport):
            res = cli("model", "check", "ollama:qwen2.5:7b", "--base-url", bad_url)
        assert res.exit_code == EXIT_USAGE, (bad_url, res.output)
        assert transport.hits == 0

    assert list(tmp_path.iterdir()) == []


def test_missing_api_key_exits_2_and_ignores_dotenv(cli, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    # Core never reads .env files.
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=sk-from-dotenv\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    transport = _RecordingTransport([])
    for spec, env_var in (
        ("openrouter:anthropic/claude-sonnet-4", "OPENROUTER_API_KEY"),
        ("anthropic:claude-sonnet-4-5", "ANTHROPIC_API_KEY"),
        ("openai:gpt-4o-mini", "OPENAI_API_KEY"),
    ):
        with use_transport(transport):
            res = cli("model", "check", spec, "--allow-remote", "--json")
        assert res.exit_code == EXIT_USAGE, (spec, res.output)
        assert env_var in res.stderr
        assert transport.hits == 0


def test_dead_local_server_fails_fast_with_exit_1_and_writes_nothing(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    base_url = _dead_local_url()
    started = time.monotonic()
    res = cli("model", "check", "llamacpp:some-model", "--base-url", base_url, "--json")
    elapsed = time.monotonic() - started

    assert elapsed < 10
    assert res.exit_code == EXIT_FAILED, res.output
    report = json.loads(res.stdout)
    assert report["ok"] is False
    assert report["validated"] is False
    assert report["failed_at"] == "probe"
    assert report["spec"] == "llamacpp:some-model"
    assert report["base_url"] == base_url
    assert report["is_local"] is True
    assert report["latency_ms"] is None
    assert f"{base_url}/models" in (report["error"] or "")
    assert "some-model" in (report["error"] or "")
    assert list(tmp_path.iterdir()) == []


def test_local_server_unlisted_model_fails_at_probe_with_exit_1(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with _fake_openai_server(
        models=[{"id": "other-a"}, {"id": "other-b"}],
        completion_content='{"record_id": 7, "tags": ["alpha", "beta"], "ready": true}',
    ) as (base_url, paths_seen):
        res = cli("model", "check", "llamacpp:some-model", "--base-url", base_url, "--json")

    assert res.exit_code == EXIT_FAILED, res.output
    report = json.loads(res.stdout)
    assert report["ok"] is False
    assert report["validated"] is False
    assert report["failed_at"] == "probe"
    assert "some-model" in (report["error"] or "")
    assert "'other-a'" in (report["error"] or "")
    assert "'other-b'" in (report["error"] or "")
    assert paths_seen == ["GET /v1/models"]
    assert list(tmp_path.iterdir()) == []


def test_end_to_end_local_http_server_valid_and_invalid_responses(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    valid_json = '{"record_id": 7, "tags": ["alpha", "beta"], "ready": true}'
    with _fake_openai_server(
        models=[{"id": "some-model"}],
        completion_content=valid_json,
        prompt_tokens=51,
        completion_tokens=19,
    ) as (base_url, paths_seen):
        # Omit /v1 to also verify OpenAI base_url normalization works end-to-end.
        res = cli(
            "model",
            "check",
            "llamacpp:some-model",
            "--base-url",
            base_url.removesuffix("/v1"),
            "--json",
        )

    assert res.exit_code == EXIT_OK, res.output
    report = json.loads(res.stdout)
    assert report["ok"] is True
    assert report["validated"] is True
    assert report["failed_at"] is None
    assert report["spec"] == "llamacpp:some-model"
    assert report["provider"] == "llamacpp"
    assert report["model"] == "some-model"
    assert report["base_url"] == base_url
    assert report["is_local"] is True
    assert isinstance(report["latency_ms"], int) and report["latency_ms"] >= 0
    assert isinstance(report["latency_s"], float) and report["latency_s"] >= 0.0
    assert report["input_tokens"] == 51
    assert report["output_tokens"] == 19
    assert report["repairs"] == []
    assert report["error"] is None
    assert "GET /v1/models" in paths_seen
    assert "POST /v1/chat/completions" in paths_seen
    assert list(tmp_path.iterdir()) == []

    # Same server returning an object with a forbidden extra field fails strict validation.
    bad_json = '{"record_id": 7, "tags": ["alpha"], "ready": true, "unexpected": 1}'
    with _fake_openai_server(
        models=[{"id": "some-model"}],
        completion_content=bad_json,
        prompt_tokens=51,
        completion_tokens=22,
    ) as (base_url, _):
        res_bad = cli("model", "check", "llamacpp:some-model", "--base-url", base_url, "--json")

    assert res_bad.exit_code == EXIT_FAILED, res_bad.output
    bad_report = json.loads(res_bad.stdout)
    assert bad_report["ok"] is False
    assert bad_report["validated"] is False
    assert bad_report["failed_at"] == "validation"
    assert bad_report["input_tokens"] == 51
    assert bad_report["output_tokens"] == 22
    assert "unexpected" in (bad_report["error"] or "")
    assert list(tmp_path.iterdir()) == []


def test_coercion_repairs_strict_failures_reasoning_exhaustion_and_no_retries(cli, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value-12345")

    # 1. Coerced formatting quirks succeed and report repairs.
    repaired_raw = (
        'Here is the JSON:\n```json\n{"record_id": "7", "tags": ["alpha",], "ready": true,}\n```'
    )
    t_repaired = _RecordingTransport(
        [
            TransportResponse(
                raw_text=repaired_raw, input_tokens=30, output_tokens=15, cost_usd=0.0004
            )
        ]
    )
    with use_transport(t_repaired):
        res = cli("model", "check", "anthropic:claude-sonnet-4-5", "--allow-remote", "--json")
    assert res.exit_code == EXIT_OK, res.output
    rep = json.loads(res.stdout)
    assert rep["ok"] is True
    assert rep["validated"] is True
    assert rep["is_local"] is False
    assert rep["cost_usd"] == pytest.approx(0.0004)
    assert set(rep["repairs"]) >= {
        "fenced_json",
        "trailing_prose",
        "trailing_commas",
        "string_numbers",
    }
    assert t_repaired.hits == 1

    # 2. Strict type violation (1 for bool) fails validation.
    t_strict = _RecordingTransport(
        [
            TransportResponse(
                raw_text='{"record_id": 7, "tags": ["alpha"], "ready": 1}',
                input_tokens=30,
                output_tokens=12,
            )
        ]
    )
    with use_transport(t_strict):
        res_strict = cli("model", "check", "ollama:qwen2.5:7b", "--json")
    assert res_strict.exit_code == EXIT_FAILED
    rep_strict = json.loads(res_strict.stdout)
    assert rep_strict["ok"] is False
    assert rep_strict["failed_at"] == "validation"
    assert rep_strict["validated"] is False

    # 3. Reasoning exhaustion (empty final text after generating output tokens) fails clearly.
    t_reason = _RecordingTransport(
        [TransportResponse(raw_text="   ", input_tokens=30, output_tokens=512)]
    )
    with use_transport(t_reason):
        res_reason = cli("model", "check", "ollama:qwen2.5:7b", "--json")
    assert res_reason.exit_code == EXIT_FAILED
    rep_reason = json.loads(res_reason.stdout)
    assert rep_reason["failed_at"] == "validation"
    assert "reasoning/thinking tokens" in (rep_reason["error"] or "")

    # 4. Transient transport error makes exactly one attempt (no retry loop) and scrubs secrets.
    t_err = _RecordingTransport(
        [
            LLMTransportError(
                "HTTP 503 with key sk-ant-secret-value-12345",
                status_code=503,
                transient=True,
            )
        ]
    )
    with use_transport(t_err):
        res_err = cli("model", "check", "anthropic:claude-sonnet-4-5", "--allow-remote", "--json")
    assert res_err.exit_code == EXIT_FAILED
    assert t_err.hits == 1
    rep_err = json.loads(res_err.stdout)
    assert rep_err["ok"] is False
    assert rep_err["failed_at"] == "transport"
    assert "sk-ant-secret-value-12345" not in res_err.output
    assert "[REDACTED]" in (rep_err["error"] or "")


def test_read_only_inside_solution_dir_and_human_output(cli, tmp_path, monkeypatch):
    sol = tmp_path / "demo-x"
    assert cli("new", str(sol)).exit_code == EXIT_OK
    monkeypatch.chdir(sol)
    before = sorted(p.relative_to(sol).as_posix() for p in sol.rglob("*"))

    ok_transport = _RecordingTransport(
        [
            TransportResponse(
                raw_text='```json\n{"record_id": 7, "tags": ["alpha", "beta"], "ready": true}\n```',
                input_tokens=40,
                output_tokens=16,
            )
        ]
    )
    with use_transport(ok_transport):
        res_ok = cli("model", "check", "llamacpp:some-model", "--base-url", "http://127.0.0.1:9000")
    assert res_ok.exit_code == EXIT_OK, res_ok.output
    assert "llamacpp:some-model" in res_ok.stdout
    assert "http://127.0.0.1:9000/v1" in res_ok.stdout
    assert "status: ok" in res_ok.stdout.replace(" ", "").replace("status:", "status: ")
    assert "40 in / 16 out" in res_ok.stdout
    assert "fenced_json" in res_ok.stdout

    fail_transport = _RecordingTransport([TransportResponse(raw_text="not json at all")])
    with use_transport(fail_transport):
        res_fail = cli("model", "check", "llamacpp:some-model")
    assert res_fail.exit_code == EXIT_FAILED
    assert "failed (validation)" in res_fail.stdout
    assert "error" in res_fail.stdout

    after = sorted(p.relative_to(sol).as_posix() for p in sol.rglob("*"))
    assert after == before
    assert not (sol / "workspace").exists()


def test_check_model_caps_local_probe_timeout_to_request_timeout(monkeypatch):
    import commissure.llm as llm

    seen_timeouts: list[float] = []

    def fake_probe(target, *, timeout_s=llm.LOCAL_MODEL_PROBE_TIMEOUT_S, urlopen=None):
        seen_timeouts.append(timeout_s)
        raise LLMTransportError("dead", transient=False)

    monkeypatch.setattr(llm, "probe_local_model", fake_probe)
    result = llm.check_model("llamacpp:m", base_url="http://127.0.0.1:9000/v1", timeout_s=0.5)
    assert result.ok is False and result.failed_at == "probe"
    assert seen_timeouts == [0.5]


def test_investigate_skill_and_guide_document_model_check():
    kit = Path(__file__).resolve().parents[1] / "commissure" / "kit"
    skill = (kit / "skills" / "investigate-solution" / "SKILL.md").read_text(encoding="utf-8")
    guide = (kit / "docs" / "guide.md").read_text(encoding="utf-8")

    assert "commissure model check" in skill
    assert "latency_s" in skill
    assert "commissure model check" in guide
