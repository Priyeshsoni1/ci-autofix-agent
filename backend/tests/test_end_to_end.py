"""Full agent workflow against a real fixture repo with a scripted LLM."""

import hashlib
import hmac
import json

import httpx
import pytest

from app.agents.runtime import run_slice
from app.config import get_settings
from app.llm.router import LLMRouter, set_router
from app.main import app
from app.queue import get_queue
from fakes import FakeProvider, autofix_script

H = {"X-API-Key": "test-key"}


@pytest.fixture
def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
def fake_llm():
    provider = FakeProvider("gemini", "gemini#1", script=autofix_script)
    set_router(LLMRouter(get_settings(), gemini=[provider], openrouter=[]))
    return provider


async def test_auth_required(client):
    async with client:
        r = await client.get("/api/incidents")
        assert r.status_code == 401
        assert (await client.get("/api/health")).status_code == 200


async def test_full_autofix_flow_with_human_approval(client, fake_llm, calc_repo, calc_log):
    async with client:
        r = await client.post("/api/incidents", json={"title": "calc tests failing", "logs": calc_log}, headers=H)
        assert r.status_code == 201, r.text
        inc_id = r.json()["id"]
        assert await get_queue().dequeue() == inc_id

        result = await run_slice(inc_id, local_repo_path=str(calc_repo))
        assert result["status"] == "awaiting_approval", result

        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert inc["root_cause"]["files"] == ["calc/stats.py"]
        assert inc["test_result"]["status"] == "passed", inc["test_result"]
        assert inc["verification"]["verdict"] == "approve"
        assert "+    return sum(values) / len(values)" in inc["patch"]["diff"]
        assert inc["llm_calls"] >= 5 and inc["tool_calls"] >= 2

        events = (await client.get(f"/api/incidents/{inc_id}/events", headers=H)).json()
        kinds = {e["kind"] for e in events}
        assert {"node", "llm", "tool", "decision"} <= kinds
        assert any(e["name"].startswith("repository.repo_read_file") for e in events)

        patch = await client.get(f"/api/incidents/{inc_id}/patch", headers=H)
        assert patch.status_code == 200 and "calc/stats.py" in patch.text

        r = await client.post(f"/api/incidents/{inc_id}/approval", json={"decision": "approve", "reviewer": "priyesh"},
                              headers=H)
        assert r.json()["status"] == "completed", r.text
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert inc["approval"]["reviewer"] == "priyesh"
        assert inc["pr"]["skipped"] is True  # no GitHub repo linked

        stats = (await client.get("/api/incidents/stats", headers=H)).json()
        assert stats["by_status"]["completed"] == 1


async def test_rejection_and_retry(client, fake_llm, calc_repo, calc_log):
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()["id"]
        await get_queue().dequeue()
        await run_slice(inc_id, local_repo_path=str(calc_repo))
        r = await client.post(f"/api/incidents/{inc_id}/approval", json={"decision": "reject", "comment": "no"},
                              headers=H)
        assert r.json()["status"] == "rejected"
        r = await client.post(f"/api/incidents/{inc_id}/retry", headers=H)
        assert r.json()["status"] == "queued" and r.json()["resumed"] is False


async def test_failed_tests_trigger_retry_then_fail(client, calc_repo, calc_log):
    def bad_patch(req, model):
        if req.purpose == "generate_patch":  # a patch that does not fix the bug
            from fakes import reply
            return reply(text=json.dumps({"explanation": "wrong", "risk": "low", "edits": [
                {"path": "calc/stats.py", "search": "    return max(low, min(value, high))\n",
                 "replace": "    return min(max(value, low), high)\n"}]}))
        return autofix_script(req, model)

    set_router(LLMRouter(get_settings(), gemini=[FakeProvider("gemini", "gemini#1", script=bad_patch)], openrouter=[]))
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()["id"]
        await get_queue().dequeue()
        result = await run_slice(inc_id, local_repo_path=str(calc_repo))
        assert result["status"] == "failed"
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert inc["attempt"] == get_settings().max_attempts + 1
        assert "No validated fix" in inc["error"]


async def test_llm_outage_is_a_controlled_failure(client, calc_repo, calc_log):
    from app.llm.types import LLMError
    down = FakeProvider("gemini", "gemini#1", fail_with=LLMError("503", status=503, kind="server"))
    set_router(LLMRouter(get_settings(), gemini=[down], openrouter=[], retry_backoff=0))
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()["id"]
        result = await run_slice(inc_id, local_repo_path=str(calc_repo))
        assert result["status"] == "failed" and result["retryable"]
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert "LLM providers unavailable" in inc["error"]


async def test_github_webhook_creates_incident(client):
    payload = {"action": "completed", "repository": {"full_name": "acme/shop"},
               "workflow_run": {"id": 123, "name": "CI", "conclusion": "failure", "head_branch": "main",
                                "head_sha": "abc123"}}
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    async with client:
        bad = await client.post("/api/webhooks/github", content=body,
                                headers={"X-GitHub-Event": "workflow_run", "X-Hub-Signature-256": "sha256=0"})
        assert bad.status_code == 401
        h = {"X-GitHub-Event": "workflow_run", "X-Hub-Signature-256": sig, "content-type": "application/json"}
        r = await client.post("/api/webhooks/github", content=body, headers=h)
        inc_id = r.json()["incident_id"]
        dup = await client.post("/api/webhooks/github", content=body, headers=h)
        assert dup.json()["duplicate"] == inc_id
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert inc["source"] == "github_webhook" and inc["workflow_run_id"] == "123"


async def test_validation_errors(client):
    async with client:
        r = await client.post("/api/incidents", json={"logs": ""}, headers=H)
        assert r.status_code == 422
        r = await client.post("/api/incidents", json={"logs": "x", "repo": "not a repo"}, headers=H)
        assert r.status_code == 422


async def test_incident_numbers_and_activity(client, fake_llm, calc_repo, calc_log):
    async with client:
        a = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()
        b = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()
        assert (a["number"], b["number"]) == (1, 2)
        await run_slice(a["id"], local_repo_path=str(calc_repo))
        feed = (await client.get("/api/incidents/activity?kind=llm", headers=H)).json()
        assert feed and all(e["kind"] == "llm" and e["incident_number"] == 1 for e in feed)


async def test_sandbox_failure_does_not_crash_the_run(client, fake_llm, calc_repo, calc_log, monkeypatch):
    import app.agents.nodes as nodes

    async def broken(**_):
        raise NotImplementedError("subprocesses unsupported on this event loop")

    monkeypatch.setattr(nodes, "select_sandbox", broken)
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()["id"]
        result = await run_slice(inc_id, local_repo_path=str(calc_repo))
        assert result["status"] == "awaiting_approval", result
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert inc["test_result"]["status"] == "skipped"
        assert "NOT executed" in inc["test_result"]["output_tail"]
        assert any("NOT executed" in r for r in inc["verification"]["risks"])


async def test_repeated_tool_calls_are_not_executed_twice(client, calc_repo, calc_log):
    from app.llm.types import ToolCall
    from fakes import reply

    def loopy(req, model):
        if req.purpose == "investigate":
            tools_done = [m for m in req.messages if m.role == "tool"]
            if len(tools_done) < 3:
                return reply(tool_calls=[ToolCall(f"c{len(tools_done)}", "repo_list_files", {"pattern": "*"})])
        return autofix_script(req, model)

    from fakes import autofix_script
    set_router(LLMRouter(get_settings(), gemini=[FakeProvider("gemini", "gemini#1", script=loopy)], openrouter=[]))
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": calc_log}, headers=H)).json()["id"]
        await run_slice(inc_id, local_repo_path=str(calc_repo))
        events = (await client.get(f"/api/incidents/{inc_id}/events", headers=H)).json()
        assert sum(e["name"] == "repository.repo_list_files" for e in events) == 1


async def test_link_only_deployment_log_stops_without_guessing(client, fake_llm, calc_repo):
    vercel_log = ("All checks have failed\n1 failing check\nVercel - Deployment has failed - run this Vercel CLI "
                  "command: npx vercel inspect dpl_abc123 --logs")
    async with client:
        inc_id = (await client.post("/api/incidents", json={"logs": vercel_log}, headers=H)).json()["id"]
        result = await run_slice(inc_id, local_repo_path=str(calc_repo))
        assert result["status"] == "failed"
        inc = (await client.get(f"/api/incidents/{inc_id}", headers=H)).json()
        assert "Vercel" in inc["error"] and inc["root_cause"] is None and inc["patch"] is None
        assert inc["llm_calls"] == 0  # no tokens spent guessing
