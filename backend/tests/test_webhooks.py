from __future__ import annotations

import dataclasses
import json

import httpx

from app import demo
from app.agents.action_agent import sign, verify
from app.core.settings import Settings
from app.services.engine import DecisionCycleEngine


def make_engine(tmp_path, handler, secret="whsec_test"):
    settings = dataclasses.replace(
        Settings.from_env(),
        db_path=tmp_path / "hooks.db",
        webhook_url="https://hooks.example.test/ops",
        webhook_secret=secret,
    )
    return DecisionCycleEngine(settings, transport=httpx.MockTransport(handler))


def test_signature_round_trip():
    body = b'{"a":1}'
    import time

    header = sign("s3cret", str(int(time.time())), body)
    assert verify("s3cret", header, body)
    assert not verify("other", header, body)
    assert not verify("s3cret", header, body + b" ")
    assert not verify("s3cret", "garbage", body)


def test_actions_are_signed_and_idempotent(tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    engine = make_engine(tmp_path, handler)
    result = engine.scan("t", demo.history(), autonomous_mode=True)
    executed = [i for i in result["items"] if i["status"] == "executed" and i["action"] != "hold"]
    actions = [r for r in seen if json.loads(r.content)["event"] == "ops.action"]
    assert len(actions) == len(executed)
    req = actions[0]
    assert verify("whsec_test", req.headers["X-Ops-Signature"], req.content)
    payload = json.loads(req.content)
    assert req.headers["Idempotency-Key"] == f"{payload['decision_id']}:ops.action"
    engine.store.close()


def test_server_errors_are_retried_then_fail(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503)

    engine = make_engine(tmp_path, handler)
    result = engine.scan("t", demo.history(), autonomous_mode=True)
    failed = [i for i in result["items"] if i["status"] == "failed"]
    assert failed, "an undeliverable action must not be reported as executed"
    deliveries = engine.store.deliveries()
    assert all(not d["ok"] and d["status_code"] == 503 for d in deliveries)
    assert calls["n"] == 3 * len(deliveries)
    engine.store.close()


def test_client_errors_are_not_retried(tmp_path):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400)

    engine = make_engine(tmp_path, handler)
    engine.scan("t", demo.history(), autonomous_mode=True)
    assert calls["n"] == len(engine.store.deliveries())
    engine.store.close()
