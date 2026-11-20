# CI AutoFix Agent — fixes failing CI builds with tested, human-approved pull requests

CI AutoFix Agent investigates failed CI/CD runs, finds the root cause, writes a fix, proves it in an isolated sandbox and opens a GitHub pull request **only after a human approves it**.

**Stack:** Python 3.12 · FastAPI · LangGraph · MCP · Gemini (multi-key) + OpenRouter fallback · Neon PostgreSQL · Upstash Redis · Docker / GitHub Actions sandbox · React (JavaScript) · Vercel. **Cost:** ₹0, because every service runs on its free tier.

---

## What it does

| Step | What happens |
| --- | --- |
| Incident detection | A failed GitHub Actions `workflow_run` webhook, a run URL, or a pasted/uploaded log |
| Log analysis | Deterministic parser (ANSI/timestamp stripping, secret redaction, stack frames, failing tests) + Gemini Flash-Lite triage |
| Planner agent | Ranked hypotheses, investigation steps, suspected files |
| Investigator agent | Tool-calling loop over **MCP servers** (repository reader, CI logs, read-only GitHub), ends with a structured `submit_root_cause` |
| Patch generation | Minimal search/replace edits → validated → rendered as a unified diff |
| Sandbox testing | Isolated Docker containers (local/worker) or ephemeral GitHub Actions runners (Vercel) |
| Verifier agent | Reviews diff + test output; approve, retry with feedback, or reject |
| Human-in-the-loop | LangGraph `interrupt()`; the dashboard shows the patch, tests and risks |
| PR automation | Branch + commits + PR with root cause, evidence and validation. Never merged automatically |
| Audit & observability | Every node, LLM call (provider, model, key, tokens, latency) and tool call is stored and shown; optional Langfuse traces |

```mermaid
flowchart TD
  A[Incident received] --> B[Parse logs + Flash-Lite triage]
  B --> C[Planner agent]
  C --> D[Investigator agent<br/>MCP: repo · logs · GitHub]
  D --> E[Patcher: generate patch]
  E -->|invalid patch| R[Record failure]
  E --> F[Sandbox: apply patch, run tests]
  F -->|still running| F
  F -->|tests failed| R
  F -->|passed| G[Verifier agent]
  G -->|retry| R
  R -->|attempts left| D
  R -->|exhausted| Z[Finalize + audit]
  G -->|reject| Z
  G -->|approve| H{Human approval}
  H -->|reject| Z
  H -->|approve| P[Create GitHub PR] --> Z
```

### Gemini key rotation with OpenRouter fallback

You can add **one or many** Gemini API keys (for example from different Google accounts):

```env
GEMINI_API_KEYS=AIza...first,AIza...second,AIza...third
OPENROUTER_API_KEY=sk-or-v1-...
```

The provider router (`backend/app/llm/router.py`) tries them in this order:

```
gemini-3.5-flash on key 1 → key 2 → … → key N
fallback Gemini model ids on key 1 → … → key N
OpenRouter free model(s)
```

* **429 / quota:** that key+model cools down (honours `Retry-After`; daily quota → 1 h) and the next key is used immediately.
* **Timeout / 5xx:** one retry with backoff, then the next candidate.
* **401/403:** the whole key is disabled for an hour.
* **Everything down:** a controlled failure. The incident is marked retryable and resumes from its last checkpoint.

With a single key it simply uses that key, then OpenRouter. On Vercel you can also use `GEMINI_API_KEY_1`, `GEMINI_API_KEY_2`, … as separate variables. The **Model routing** page shows the live order and circuit-breaker state of every key.

---

## Running on Vercel (serverless) without losing anything

Vercel functions cannot run Docker or long background workers, so the architecture is built for it:

1. **Time-boxed, resumable runs.** Every LangGraph super-step is checkpointed to Postgres (`durability="sync"`). Each invocation of `POST /api/incidents/{id}/run` works for at most `RUN_BUDGET_SECONDS` (default 240 s, under Hobby's 300 s limit), then stops between steps. The next invocation resumes from the checkpoint.
2. **Who drives the runs.** The dashboard drives runs while an incident is open. A free GitHub Actions cron (`drain-queue.yml`, every 10 min) calls `/api/worker/drain` for incidents that arrive by webhook while nobody is watching.
3. **Sandbox on GitHub's runners.** The backend dispatches `autofix-sandbox.yml` with the patched files and polls the run in short slices. Untrusted code never runs on your infrastructure.
4. **Queue/locks over HTTP.** Upstash Redis is used through its REST API (no TCP connections to keep alive).

Locally, `docker compose up` gives you the same code paths plus a real worker and Docker-in-Docker sandbox.

---

## Quick start (local)

```bash
cp .env.example .env        # add at least one GEMINI key
docker compose up --build   # postgres, redis (+REST), dind sandbox, api, worker, dashboard
```

* Dashboard: http://localhost:5173
* API docs: http://localhost:8000/api/docs

Without Docker:

```bash
cd backend && pip install -r requirements-dev.txt
DATABASE_URL=sqlite+aiosqlite:///./dev.db uvicorn app.main:app --reload
cd ../frontend && npm install && npm run dev
```

## Deploy to Vercel

See **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** for the step-by-step guide (Neon, Upstash, GitHub tokens, webhook, sandbox workflow). In short:

1. Push this repository to GitHub.
2. Import it in Vercel. The root `vercel.json` builds the React app and deploys `api/index.py` (FastAPI) as one project on one domain.
3. Add the environment variables from `.env.example`.
4. Set `SANDBOX_BACKEND=github_actions` and `SANDBOX_GITHUB_REPO=<you>/<this-repo>`.

---

## Safety rules (enforced in code)

| Rule | Where |
| --- | --- |
| Never execute untrusted code on the host | `sandbox/docker_sandbox.py` (containers), `sandbox/github_actions.py` (remote runners); `local_trusted` refuses anything but bundled eval fixtures |
| Resource-limited, isolated containers | `--network none` for tests, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, memory/CPU/PID limits, non-root |
| No Docker socket for the agent | Worker talks to a separate DinD daemon over TCP; the LLM never gets a shell |
| Read-only GitHub during investigation | Separate `GITHUB_READ_TOKEN`; the read client refuses non-GET requests |
| Write access only after approval | `create_pr` node re-checks the approval; `GITHUB_WRITE_TOKEN` is used nowhere else |
| Never auto-merge | No merge API call exists in the codebase |
| Protect credentials | Secrets redacted from logs before any LLM call; CI config, `.env` and secret files cannot be edited by patches |
| Bounded execution | `MAX_ATTEMPTS`, `MAX_INVESTIGATION_STEPS`, LangGraph recursion limit, per-slice time budget, sandbox timeouts |
| Untrusted input | Logs and files are fenced and labelled as untrusted in every prompt; webhook HMAC verification; repo allow-list |

---

## Evaluation suite

`backend/evals` contains **50 reproducible failure scenarios** (10 bug classes × 5 code bases: off-by-one, boundary comparison, wrong divisor, missing None guard, misspelled key, format precision, mutable default, wrong sentinel, import typo, pagination rounding). Every scenario is verified to fail as shipped and pass with its reference fix (`tests/test_eval_scenarios.py`).

```bash
cd backend
python -m evals.run              # all 50 with your configured models
python -m evals.run --limit 5    # quick smoke run
```

The report (`evals/reports/latest.json` / `.md`) records fix rate, root-cause accuracy, first-attempt fix rate, attempts, tokens and latency. It appears on the dashboard's **Evaluations** page once committed.

## Tests

```bash
cd backend && pytest        # 45 tests: router fallback, providers, parser, patching, webhook, full graph E2E
cd frontend && npm run build
```

The dashboard has five views: an incidents workspace (live stats, filterable incident list, investigation preview), an incident page (status, root-cause confidence, sandbox results, LLM key failover, proposed diff with approve/reject, agent trajectory, event log and CI log), agent runs (per-incident usage plus a live activity feed), pull requests (approval queue and opened PRs), and model routing.

The end-to-end test runs the real LangGraph workflow, real MCP servers and a real pytest sandbox against a fixture repo, with a scripted LLM, through human approval.

## Project layout

```
api/index.py                 Vercel function → FastAPI
backend/app/
  agents/                    LangGraph state, nodes (planner, investigator, patcher, verifier), runtime
  llm/                       Gemini + OpenRouter providers, multi-key router, circuit breakers
  mcp_servers/               MCP servers (repository, logs, github, test_runner) + client hub
  sandbox/                   Docker, GitHub Actions, trusted-local and disabled backends
  repo/                      GitHub REST client (read/write split), safe tarball checkout
  routes/                    incidents, webhooks, system/worker endpoints
  observability/             audit trail + Langfuse ingestion client
backend/evals/               50-scenario evaluation suite
frontend/                    React (JavaScript) dashboard
.github/workflows/           CI, AutoFix sandbox, queue drain cron
```

## Resume summary (only after you have run the evaluation)

**CI AutoFix Agent | Python, LangGraph, MCP, FastAPI, Gemini, PostgreSQL, Docker**
- Engineered a multi-agent LangGraph + MCP system that investigates CI/CD failures, identifies root causes and generates validated code patches.
- Built a multi-key Gemini router with circuit breakers and OpenRouter fallback, Docker/GitHub-Actions sandboxed test execution, Postgres-checkpointed serverless execution and human-in-the-loop approval.
- Automated GitHub pull-request creation with full execution auditing; evaluated on 50 failure scenarios (*add your measured fix rate here*).

## License

MIT
