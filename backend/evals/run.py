"""Run the agent against the 50 evaluation scenarios and write a report.

Usage (from backend/)::

    python -m evals.run                    # all 50 scenarios, real LLMs from .env
    python -m evals.run --limit 5          # quick smoke run
    python -m evals.run --only pagination  # one bug class

The fixtures are trusted, bundled code, so they may run with the
``local_trusted`` sandbox; Docker is used automatically when available.
Results go to ``evals/reports/latest.json`` (shown on the dashboard's
Evaluations page) and ``evals/reports/latest.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("ALLOW_LOCAL_TRUSTED_SANDBOX", "true")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./evals/reports/eval.db")

from app.agents.runtime import run_slice  # noqa: E402
from app.db import Incident, session_scope  # noqa: E402
from app.db.base import init_db  # noqa: E402
from app.schemas import IncidentCreate  # noqa: E402
from app.services.incidents import create_incident  # noqa: E402
from evals.scenarios import all_scenarios, materialize  # noqa: E402

REPORTS = Path(__file__).parent / "reports"


def failing_log(repo: Path) -> str:
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=repo,
                          capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(repo)})
    return proc.stdout + proc.stderr


async def run_one(sc, workdir: Path) -> dict:
    repo = materialize(sc, workdir / sc.id)
    log = failing_log(repo)
    inc = await create_incident(IncidentCreate(title=f"[eval] {sc.id}", logs=log, auto_start=False), source="local")
    started = time.perf_counter()
    status = "queued"
    for _ in range(12):  # several slices if needed
        res = await run_slice(inc.id, local_repo_path=str(repo), auto_approve=True, budget=600)
        status = res["status"]
        if status not in ("queued", "running", "busy"):
            break
    elapsed = time.perf_counter() - started
    async with session_scope() as s:
        row = await s.get(Incident, inc.id)
        rc_files = (row.root_cause or {}).get("files") or []
        patch_files = [f["path"] for f in (row.patch or {}).get("files", [])]
        return {
            "id": sc.id, "bug_class": sc.bug_class, "status": row.status,
            "root_cause_correct": sc.root_cause_file in rc_files,
            "patched_correct_file": sc.root_cause_file in patch_files,
            "tests_passed": bool((row.test_result or {}).get("passed")),
            "fixed": row.status == "completed" and bool((row.test_result or {}).get("passed")),
            "attempts": min(row.attempt or 1, 99), "llm_calls": row.llm_calls, "tool_calls": row.tool_calls,
            "tokens": (row.input_tokens or 0) + (row.output_tokens or 0), "seconds": round(elapsed, 1),
            "error": row.error,
        }


def summarise(results: list[dict]) -> dict:
    n = len(results) or 1
    by_class: dict[str, dict] = {}
    for r in results:
        c = by_class.setdefault(r["bug_class"], {"total": 0, "fixed": 0})
        c["total"] += 1
        c["fixed"] += int(r["fixed"])
    return {
        "scenarios": len(results),
        "fix_rate": round(sum(r["fixed"] for r in results) / n, 3),
        "root_cause_accuracy": round(sum(r["root_cause_correct"] for r in results) / n, 3),
        "first_attempt_fix_rate": round(sum(r["fixed"] and r["attempts"] == 1 for r in results) / n, 3),
        "avg_attempts": round(sum(r["attempts"] for r in results) / n, 2),
        "avg_seconds": round(sum(r["seconds"] for r in results) / n, 1),
        "avg_llm_calls": round(sum(r["llm_calls"] for r in results) / n, 1),
        "avg_tokens": int(sum(r["tokens"] for r in results) / n),
        "by_class": by_class,
    }


def write_reports(results: list[dict], summary: dict) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "summary": summary, "results": results}
    (REPORTS / "latest.json").write_text(json.dumps(report, indent=2))
    lines = ["# Evaluation report", "", f"Generated: {report['generated_at']}", "",
             "| Metric | Value |", "|---|---|"]
    for k, v in summary.items():
        if k != "by_class":
            lines.append(f"| {k} | {v} |")
    lines += ["", "| Scenario | Fixed | Root cause | Attempts | LLM calls | Seconds |", "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['id']} | {'✅' if r['fixed'] else '❌'} | {'✅' if r['root_cause_correct'] else '❌'} | "
                     f"{r['attempts']} | {r['llm_calls']} | {r['seconds']} |")
    (REPORTS / "latest.md").write_text("\n".join(lines) + "\n")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--delay", type=float, default=4.0, help="seconds between scenarios (free-tier rate limits)")
    args = ap.parse_args()
    await init_db()
    scenarios = [s for s in all_scenarios() if not args.only or args.only in s.id]
    if args.limit:
        scenarios = scenarios[: args.limit]
    workdir = Path(tempfile.mkdtemp(prefix="evals-"))
    results = []
    try:
        for i, sc in enumerate(scenarios, 1):
            print(f"[{i}/{len(scenarios)}] {sc.id} … ", end="", flush=True)
            r = await run_one(sc, workdir)
            results.append(r)
            print("FIXED" if r["fixed"] else f"not fixed ({r['status']}: {(r['error'] or '')[:80]})")
            await asyncio.sleep(args.delay)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    summary = summarise(results)
    write_reports(results, summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
