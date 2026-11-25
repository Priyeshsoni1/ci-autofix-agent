"""LangGraph nodes: log triage, Planner, Investigator, Patcher, sandbox, Verifier, HITL and PR."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from langgraph.types import interrupt

from app.agents import prompts as P
from app.agents.state import AutoFixState
from app.config import Settings
from app.llm.router import LLMRouter
from app.llm.types import LLMRequest, Message, ToolSpec, parse_json_loose
from app.log_parser import clean_log, parse_log
from app.mcp_servers import MCPToolHub, ToolContext
from app.observability.audit import AuditLogger
from app.patching import apply_edits, render_patch, touches_tests
from app.repo import GitHubClient, GitHubError, LocalRepo, materialize
from app.sandbox import SandboxRequest, detect_commands, select_sandbox

log = logging.getLogger(__name__)


@dataclass
class Services:
    router: LLMRouter
    audit: AuditLogger
    settings: Settings


# --------------------------------------------------------------------------- helpers
async def llm_json(svc: Services, *, system: str, user: str, schema: dict, purpose: str,
                   tier: str = "primary", max_output_tokens: int | None = None) -> dict[str, Any]:
    schema_hint = f"\n\nRespond with ONLY a JSON object matching this JSON schema:\n{json.dumps(schema)}"
    messages = [Message("user", user + schema_hint)]
    last_err: Exception | None = None
    for _ in range(2):
        resp = await svc.router.complete(LLMRequest(messages=messages, system=system, json_schema=schema,
                                                    tier=tier, purpose=purpose,  # type: ignore[arg-type]
                                                    max_output_tokens=max_output_tokens))
        try:
            data = parse_json_loose(resp.text)
            if isinstance(data, dict):
                return data
            raise ValueError("expected a JSON object")
        except ValueError as e:
            last_err = e
            messages = messages + [resp.as_message(),
                                   Message("user", f"That was not valid JSON ({e}). Return only the JSON object.")]
    raise ValueError(f"{purpose}: model did not return valid JSON: {last_err}")


def _fmt_list(items: list[Any], limit: int = 15) -> str:
    return "\n".join(f"- {json.dumps(i) if isinstance(i, dict) else i}" for i in items[:limit]) or "- (none)"


def _incident_brief(state: AutoFixState) -> str:
    parsed = state.get("parsed") or {}
    summary = state.get("log_summary") or {}
    return (
        f"Incident: {state.get('title')}\n"
        f"Repository: {state.get('repo') or '(local / manual upload)'} @ {state.get('commit_sha') or state.get('ref') or 'n/a'}\n"
        f"Failure category: {summary.get('category') or parsed.get('category')}\n"
        f"Triage summary: {summary.get('summary', '')}\n"
        f"Key errors:\n{_fmt_list(summary.get('key_errors') or [])}\n"
        f"Exceptions:\n{_fmt_list(parsed.get('exceptions') or [], 8)}\n"
        f"Failing tests:\n{_fmt_list(parsed.get('failing_tests') or [], 10)}\n"
        f"Files referenced in the log:\n{_fmt_list(parsed.get('referenced_files') or [], 12)}\n"
    )


def _feedback_text(state: AutoFixState) -> str:
    fb = state.get("feedback") or []
    if not fb:
        return ""
    parts = ["\nPREVIOUS ATTEMPTS FAILED – do not repeat them:"]
    for f in fb[-3:]:
        parts.append(f"Attempt {f.get('attempt')}: {f.get('reason')}\n{f.get('details', '')[:2500]}")
    return "\n".join(parts)


async def _repo(state: AutoFixState) -> LocalRepo | None:
    try:
        return await materialize(dict(state))
    except GitHubError as e:
        log.warning("could not materialise repo: %s", e)
        return None


def _tool_ctx(state: AutoFixState, repo: LocalRepo | None, sandbox=None) -> ToolContext:
    return ToolContext(
        repo=repo,
        logs=state.get("logs") or "",
        github=GitHubClient.reader() if state.get("repo") else None,
        repo_name=state.get("repo"),
        commit_sha=state.get("commit_sha"),
        sandbox=sandbox,
    )


_HOSTED_DEPLOY = (("vercel", "Vercel"), ("netlify", "Netlify"), ("render.com", "Render"), ("railway", "Railway"))


def insufficient_log_reason(logs: str, parsed: dict[str, Any]) -> str | None:
    """Return a human message when the log is too thin to investigate, else None."""
    has_signal = parsed.get("exceptions") or parsed.get("failing_tests") or parsed.get("frames")
    if has_signal or len(logs.strip()) >= 600:
        return None
    low = logs.lower()
    for needle, name in _HOSTED_DEPLOY:
        if needle in low:
            return (f"This log only says that a {name} deployment failed; the actual build error lives on {name}, "
                    f"not in this log. Open the deployment on {name}, copy its build log, and report a new incident "
                    "with that log (and the repository) so the agent can see the real error.")
    return ("The log contains no error messages, stack traces or failing tests, so there is nothing to investigate. "
            "Paste the full output of the failing CI step (or use the GitHub Actions run URL) and try again.")


# ----------------------------------------------------------------------------- nodes
def make_nodes(svc: Services) -> dict[str, Any]:
    audit = svc.audit
    s = svc.settings

    async def parse_logs(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("parse_logs", "system"):
            updates: dict[str, Any] = {"status": "running", "attempt": state.get("attempt") or 1}
            logs = state.get("logs") or ""
            repo_name = state.get("repo")
            gh = GitHubClient.reader()
            if repo_name and not state.get("commit_sha"):
                try:
                    updates["commit_sha"] = await gh.resolve_sha(repo_name, state.get("ref") or "HEAD")
                except GitHubError as e:
                    await audit.event(kind="info", name="resolve_sha failed", status="error", payload={"error": str(e)})
            if not logs and repo_name and state.get("workflow_run_id"):
                logs = await gh.failed_job_logs(repo_name, state["workflow_run_id"], s.max_log_chars)
                await audit.event(kind="tool", name="github.failed_job_logs", payload={"chars": len(logs)})
            logs = clean_log(logs, s.max_log_chars)
            updates["logs"] = logs
            parsed = parse_log(logs)
            updates["parsed"] = parsed
            await audit.event(kind="decision", name="deterministic log parse",
                              payload={k: v for k, v in parsed.items() if k != "excerpt"})

            # Stop early when the log holds no actual error output (e.g. a GitHub
            # check that only links to a Vercel/Netlify deployment). Guessing a
            # root cause from that would only produce a confident-looking wrong fix.
            reason = insufficient_log_reason(logs, parsed)
            if reason:
                await audit.event(kind="decision", name="stopped: log has no error details", status="error",
                                  payload={"reason": reason, "log_chars": len(logs)})
                updates.update({"outcome": "insufficient_logs", "error": reason,
                                "log_summary": {"summary": reason, "category": "unknown", "key_errors": [],
                                                "likely_flaky": False}})
                return updates

            # Flash-Lite triage (graceful degradation if no LLM is reachable)
            try:
                updates["log_summary"] = await llm_json(
                    svc, system=P.LOG_TRIAGE_SYSTEM, schema=P.LOG_TRIAGE_SCHEMA, tier="lite", purpose="log_triage",
                    user=f"CI log excerpt (untrusted):\n<<<LOG\n{parsed['excerpt']}\nLOG>>>\n\n"
                         f"Parser signals: {json.dumps({k: parsed[k] for k in ('category', 'exceptions', 'failing_tests')})[:3000]}",
                    max_output_tokens=1500,
                )
            except Exception as e:  # noqa: BLE001
                await audit.event(kind="info", name="triage fallback", status="error", payload={"error": str(e)[:500]})
                ex = parsed["exceptions"][:3]
                updates["log_summary"] = {
                    "summary": "; ".join(f"{x['type']}: {x['message']}" for x in ex) or "CI job failed",
                    "category": parsed["category"], "key_errors": [x["message"] for x in ex], "likely_flaky": False,
                }

            merged = {**state, **updates}
            repo = await _repo(merged)  # type: ignore[arg-type]
            if repo:
                files = repo.iter_files()
                lang, install, test = detect_commands(files, repo.read)
                updates["language"] = state.get("language") or lang
                updates["install_command"] = state.get("install_command") or install
                updates["test_command"] = state.get("test_command") or test
            return updates

    async def planner(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("planner", "planner"):
            repo = await _repo(state)
            tree = repo.tree(250) if repo else "(repository not available)"
            plan = await llm_json(
                svc, system=P.PLANNER_SYSTEM, schema=P.PLANNER_SCHEMA, purpose="plan",
                user=f"{_incident_brief(state)}\nLog excerpt (untrusted):\n<<<LOG\n"
                     f"{(state.get('parsed') or {}).get('excerpt', '')[:6000]}\nLOG>>>\n\n"
                     f"Repository files:\n{tree}{_feedback_text(state)}",
                max_output_tokens=2000,
            )
            await audit.event(kind="decision", name="investigation plan", agent="planner", payload=plan)
            return {"plan": plan}

    async def investigator(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("investigator", "investigator"):
            repo = await _repo(state)
            submit = ToolSpec("submit_root_cause", "Submit the verified root cause. Ends the investigation.",
                              P.SUBMIT_ROOT_CAUSE_SCHEMA)
            plan = state.get("plan") or {}
            user = (f"{_incident_brief(state)}\nPlan from the Planner:\n"
                    f"Hypotheses:\n{_fmt_list(plan.get('hypotheses') or [])}\nSteps:\n{_fmt_list(plan.get('steps') or [])}\n"
                    f"Suspected files: {plan.get('suspected_files')}\n{_feedback_text(state)}\n\n"
                    f"Repository files (you do not need to list them again):\n"
                    f"{repo.tree(200) if repo else '(repository not available)'}\n\n"
                    "Read the relevant files with repo_read_file, search with repo_search_code, "
                    "then call submit_root_cause.")
            messages: list[Message] = [Message("user", user)]
            root_cause: dict[str, Any] | None = None
            evidence_log: list[str] = []
            steps = 0
            seen_calls: set[str] = set()
            async with MCPToolHub(_tool_ctx(state, repo), audit, servers=["repository", "logs", "github"]) as hub:
                tools = hub.tools() + [submit]
                nudged = False
                while steps < s.max_investigation_steps and root_cause is None:
                    resp = await svc.router.complete(LLMRequest(messages=messages, system=P.INVESTIGATOR_SYSTEM,
                                                                tools=tools, purpose="investigate"))
                    messages.append(resp.as_message())
                    if not resp.tool_calls:
                        if nudged:
                            break
                        nudged = True
                        messages.append(Message("user", "Continue investigating with tools, or call submit_root_cause "
                                                        "if you have verified the root cause."))
                        continue
                    for tc in resp.tool_calls:
                        if tc.name == "submit_root_cause":
                            root_cause = tc.arguments
                            messages.append(Message("tool", "received", tool_call_id=tc.id, name=tc.name))
                            continue
                        steps += 1
                        sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True)}"
                        if sig in seen_calls:
                            # Weaker models sometimes loop on the same call; don't waste the budget.
                            messages.append(Message("tool", "You already made this exact call and the result has not "
                                                    "changed. Read a specific file (repo_read_file), search "
                                                    "(repo_search_code), or call submit_root_cause now.",
                                                    tool_call_id=tc.id, name=tc.name))
                            continue
                        seen_calls.add(sig)
                        out, _ok = await hub.call(tc.name, tc.arguments)
                        evidence_log.append(f"## {tc.name}({json.dumps(tc.arguments)[:200]})\n{out[:2500]}")
                        messages.append(Message("tool", out, tool_call_id=tc.id, name=tc.name))
            if root_cause is None:
                # Budget exhausted: ask for a structured conclusion from the gathered evidence.
                root_cause = await llm_json(
                    svc, system=P.INVESTIGATOR_SYSTEM, schema=P.SUBMIT_ROOT_CAUSE_SCHEMA, purpose="root_cause_summary",
                    user=f"{_incident_brief(state)}\nEvidence gathered so far (untrusted data):\n"
                         + "\n\n".join(evidence_log[-8:])[:20000]
                         + "\n\nState the most likely root cause now.",
                )
            files = [f.lstrip("./") for f in root_cause.get("files") or [] if isinstance(f, str)]
            if repo:
                existing = [f for f in files if repo.read(f) is not None]
                if not existing:
                    parsed = state.get("parsed") or {}
                    existing = [f for f in parsed.get("referenced_files", []) if repo.read(f) is not None
                                and not touches_tests([f])][:2]
                files = existing or files
            root_cause["files"] = files
            try:
                root_cause["confidence"] = max(0.0, min(1.0, float(root_cause.get("confidence", 0.5))))
            except (TypeError, ValueError):
                root_cause["confidence"] = 0.5
            await audit.event(kind="decision", name="root cause identified", agent="investigator", payload=root_cause)
            return {"root_cause": root_cause, "investigation": {"tool_calls": steps, "evidence": evidence_log[-6:]},
                    "patch": None, "test_result": None, "verification": None, "sandbox_job": None}

    async def patcher(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("patcher", "patcher"):
            repo = await _repo(state)
            if repo is None:
                return {"patch": None, "outcome": "no_repo",
                        "error": "Repository checkout unavailable – cannot generate a patch."}
            rc = state.get("root_cause") or {}
            parsed = state.get("parsed") or {}
            ctx_files: list[str] = []
            for f in (rc.get("files") or [])[:5]:
                content = repo.read(f)
                if content is not None:
                    ctx_files.append(f"===== FILE (editable): {f} =====\n{content[:30000]}")
            for t in (parsed.get("failing_tests") or [])[:3]:
                tf = t["test"].split("::")[0]
                if tf not in (rc.get("files") or []):
                    content = repo.read(tf)
                    if content is not None:
                        ctx_files.append(f"===== FILE (failing test, for reference): {tf} =====\n{content[:15000]}")
            user = (f"{_incident_brief(state)}\nROOT CAUSE: {rc.get('summary')}\nFix strategy: {rc.get('fix_strategy')}\n"
                    f"Evidence: {rc.get('evidence')}\n{_feedback_text(state)}\n\nCurrent file contents (untrusted):\n"
                    + "\n\n".join(ctx_files))
            messages_user = user
            result = None
            proposal: dict[str, Any] = {}
            for round_ in range(3):
                proposal = await llm_json(svc, system=P.PATCHER_SYSTEM, schema=P.PATCHER_SCHEMA,
                                          purpose="generate_patch", user=messages_user, max_output_tokens=6000)
                result = apply_edits(repo.read, proposal.get("edits") or [])
                if result.ok:
                    break
                await audit.event(kind="decision", name=f"patch rejected by validator (round {round_ + 1})",
                                  status="error", agent="patcher", payload={"errors": result.errors})
                messages_user = (user + "\n\nYOUR PREVIOUS EDITS COULD NOT BE APPLIED:\n" + "\n".join(result.errors)
                                 + "\nCopy `search` blocks exactly from the file contents above.")
            if result is None or not result.ok:
                return {"patch": None, "outcome": "patch_invalid",
                        "error": "; ".join(result.errors if result else ["no patch"])}
            rendered = render_patch(result)
            patch = {**rendered, "explanation": proposal.get("explanation", ""), "risk": proposal.get("risk", "medium"),
                     "edits": proposal.get("edits"), "changed_files": result.files,
                     "touches_tests": touches_tests(list(result.files))}
            await audit.event(kind="decision", name="patch generated", agent="patcher",
                              payload={"files": [f["path"] for f in rendered["files"]], "additions": rendered["additions"],
                                       "deletions": rendered["deletions"], "risk": patch["risk"]})
            return {"patch": patch, "outcome": None, "error": None}

    async def sandbox(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("sandbox", "system"):
            repo = await _repo(state)
            try:
                sb = await select_sandbox(is_github_incident=bool(state.get("repo")))
            except Exception as e:  # noqa: BLE001
                result = {"status": "skipped", "passed": False, "backend": "unavailable",
                          "command": state.get("test_command"),
                          "output_tail": f"Sandbox unavailable ({type(e).__name__}: {e}). The patch was NOT executed."}
                await audit.event(kind="decision", name="sandbox tests skipped", status="error",
                                  payload={"reason": result["output_tail"]})
                return {"sandbox_job": None, "test_result": result}
            job = state.get("sandbox_job")
            async with MCPToolHub(_tool_ctx(state, repo, sandbox=sb), audit, servers=["test_runner"]) as hub:
                if not job:
                    patch = state.get("patch") or {}
                    req = SandboxRequest(
                        incident_id=state["incident_id"], repo_root=str(repo.root) if repo else None,
                        repo=state.get("repo"), commit_sha=state.get("commit_sha"),
                        changed_files=patch.get("changed_files") or {},
                        test_command=state.get("test_command") or "python -m pytest -q",
                        install_command=state.get("install_command") or "pip install pytest",
                        language=state.get("language") or "python", attempt=state.get("attempt") or 1,
                    )
                    out, ok = await hub.call("sandbox_start", {"request_json": json.dumps(req.to_dict())})
                    job = json.loads(out) if ok else {"state": "completed", "result": {
                        "status": "error", "passed": False, "backend": sb.name, "output_tail": out}}
                deadline = time.monotonic() + s.sandbox_poll_window_seconds
                while job.get("state") == "pending" and time.monotonic() < deadline:
                    await asyncio.sleep(8)
                    out, ok = await hub.call("sandbox_poll", {"job_json": json.dumps(job)})
                    if ok:
                        job = json.loads(out)
            if job.get("state") == "pending":
                return {"sandbox_job": job}
            result = job.get("result") or {}
            await audit.event(kind="decision", name=f"sandbox tests {result.get('status')}",
                              status="ok" if result.get("passed") else "error",
                              payload={k: v for k, v in result.items() if k != "output_tail"})
            return {"sandbox_job": None, "test_result": result}

    async def record_failure(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("record_failure", "system"):
            attempt = state.get("attempt") or 1
            tr = state.get("test_result") or {}
            ver = state.get("verification") or {}
            if state.get("outcome") in ("patch_invalid", "no_repo"):
                reason, details = "Patch could not be applied", state.get("error") or ""
            elif ver.get("verdict") == "retry":
                reason, details = "Verifier requested changes", ver.get("feedback_for_retry") or ver.get("reasoning", "")
            else:
                reason = f"Sandbox tests {tr.get('status', 'failed')}"
                details = (tr.get("output_tail") or "")[-3000:]
            patch = state.get("patch") or {}
            fb = list(state.get("feedback") or []) + [{
                "attempt": attempt, "reason": reason, "details": f"Patch tried:\n{(patch.get('diff') or '')[:2500]}\n"
                                                                 f"Outcome:\n{details}",
            }]
            await audit.event(kind="decision", name=f"attempt {attempt} failed: {reason}", status="error",
                              payload={"details": details[:2000]})
            return {"feedback": fb, "attempt": attempt + 1}

    async def verifier(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("verifier", "verifier"):
            patch = state.get("patch") or {}
            tr = state.get("test_result") or {}
            rc = state.get("root_cause") or {}
            checks = {
                "tests_passed": bool(tr.get("passed")),
                "sandbox_executed": tr.get("status") != "skipped",
                "touches_tests": bool(patch.get("touches_tests")),
                "patch_size": patch.get("additions", 0) + patch.get("deletions", 0),
            }
            review = await llm_json(
                svc, system=P.VERIFIER_SYSTEM, schema=P.VERIFIER_SCHEMA, purpose="verify_patch",
                user=f"{_incident_brief(state)}\nROOT CAUSE: {rc.get('summary')}\n\nPATCH EXPLANATION: "
                     f"{patch.get('explanation')}\n\nDIFF:\n{(patch.get('diff') or '')[:15000]}\n\n"
                     f"SANDBOX RESULT: status={tr.get('status')} backend={tr.get('backend')} command={tr.get('command')}\n"
                     f"{(tr.get('output_tail') or '')[-4000:]}\n\nDeterministic checks: {json.dumps(checks)}",
                max_output_tokens=2000,
            )
            verdict = review.get("verdict", "retry")
            if verdict == "approve" and checks["sandbox_executed"] and not checks["tests_passed"]:
                verdict = "retry"
            review["verdict"] = verdict
            review["checks"] = checks
            if not checks["sandbox_executed"]:
                review.setdefault("risks", []).insert(0, "Patch was NOT executed in a sandbox (no sandbox backend).")
            if checks["touches_tests"]:
                review.setdefault("risks", []).append("Patch modifies test files – review carefully.")
            await audit.event(kind="decision", name=f"verifier verdict: {verdict}", agent="verifier", payload=review)
            return {"verification": review}

    async def human_approval(state: AutoFixState) -> dict[str, Any]:
        if state.get("auto_approve"):
            decision = {"decision": "approve", "reviewer": "eval-harness", "comment": "auto-approved (evaluation)"}
        else:
            decision = interrupt({
                "type": "approval_required",
                "incident_id": state["incident_id"],
                "root_cause": (state.get("root_cause") or {}).get("summary"),
                "files": [f["path"] for f in (state.get("patch") or {}).get("files", [])],
                "tests": (state.get("test_result") or {}).get("status"),
            })
        if not isinstance(decision, dict) or decision.get("decision") not in ("approve", "reject"):
            decision = {"decision": "reject", "comment": f"invalid approval payload: {decision!r}"}
        await audit.event(kind="decision", name=f"human {decision['decision']}", agent="human", payload=decision)
        return {"approval": decision}

    async def create_pr(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("create_pr", "system"):
            approval = state.get("approval") or {}
            if approval.get("decision") != "approve":  # defence in depth
                return {"status": "rejected", "error": "PR creation attempted without approval"}
            patch = state.get("patch") or {}
            repo_name = state.get("repo")
            if not repo_name or approval.get("reviewer") == "eval-harness":
                return {"pr": {"skipped": True, "reason": "No GitHub repository linked – download the patch instead."},
                        "status": "completed"}
            if not s.github_write_token:
                return {"pr": {"skipped": True, "reason": "GITHUB_WRITE_TOKEN not configured – download the patch."},
                        "status": "completed"}
            gh = GitHubClient.writer()
            info = await gh.get_repo(repo_name)
            base = state.get("ref") if state.get("ref") and not str(state.get("ref")).startswith("refs/pull") \
                else info["default_branch"]
            base = str(base).removeprefix("refs/heads/")
            branch = f"{s.pr_branch_prefix}{state['incident_id'][:8]}-a{state.get('attempt', 1)}"
            await gh.create_branch(repo_name, branch, state["commit_sha"])
            rc = state.get("root_cause") or {}
            for path, content in (patch.get("changed_files") or {}).items():
                existing = await gh.file_content(repo_name, path, branch)
                await gh.put_file(repo_name, branch, path, content,
                                  f"fix: {rc.get('summary', 'automated CI fix')[:60]}\n\nIncident {state['incident_id']}",
                                  existing[1] if existing else None)
            tr = state.get("test_result") or {}
            ver = state.get("verification") or {}
            body = (
                f"## 🤖 CI AutoFix for incident `{state['incident_id'][:8]}`\n\n"
                f"**Failure:** {(state.get('log_summary') or {}).get('summary', '')}\n\n"
                f"### Root cause\n{rc.get('summary')}\n\n"
                + "".join(f"- {e}\n" for e in rc.get('evidence', [])[:6])
                + f"\n### Fix\n{patch.get('explanation')}\n\n"
                f"### Validation\n- Sandbox: `{tr.get('backend')}` → **{tr.get('status')}** (`{tr.get('command')}`)\n"
                f"- Verifier: **{ver.get('verdict')}** (confidence {ver.get('confidence')})\n"
                + "".join(f"- ⚠️ {r}\n" for r in ver.get('risks', [])[:5])
                + f"\n### Approval\nApproved by **{approval.get('reviewer') or 'reviewer'}**"
                + (f": {approval.get('comment')}" if approval.get('comment') else "")
                + "\n\n> This PR was opened by the CI AutoFix Agent. It is never merged automatically."
            )
            pr = await gh.open_pull_request(repo_name, head=branch, base=base,
                                            title=f"fix: {rc.get('summary', state.get('title', 'CI failure'))[:70]}",
                                            body=body)
            await audit.event(kind="decision", name="pull request opened", payload=pr)
            return {"pr": pr, "status": "completed"}

    async def finalize(state: AutoFixState) -> dict[str, Any]:
        async with audit.node("finalize", "system"):
            approval = state.get("approval") or {}
            ver = state.get("verification") or {}
            if approval.get("decision") == "reject":
                status, outcome = "rejected", "rejected_by_human"
            elif state.get("pr") or state.get("status") == "completed":
                status, outcome = "completed", "pr_opened" if (state.get("pr") or {}).get("url") else "patch_approved"
            elif ver.get("verdict") == "reject":
                status, outcome = "failed", "not_code_fixable"
            else:
                status, outcome = "failed", state.get("outcome") or "max_attempts_exhausted"
            error = state.get("error")
            if status == "failed" and not error:
                error = ver.get("reasoning") if outcome == "not_code_fixable" else \
                    f"No validated fix after {min(state.get('attempt', 1), state.get('max_attempts', s.max_attempts))} attempt(s)."
            return {"status": status, "outcome": outcome, "error": error}

    return {
        "parse_logs": parse_logs, "planner": planner, "investigator": investigator, "patcher": patcher,
        "sandbox": sandbox, "record_failure": record_failure, "verifier": verifier,
        "human_approval": human_approval, "create_pr": create_pr, "finalize": finalize,
    }
