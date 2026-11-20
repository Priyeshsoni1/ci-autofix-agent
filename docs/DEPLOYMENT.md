# Deploying to Vercel (free tier)

The dashboard and the FastAPI backend deploy together as **one Vercel project**: the React app is served as static files and every `/api/*` request goes to the Python function `api/index.py`.

## 1. Create the free services

| Service | What to copy |
| --- | --- |
| [Neon](https://neon.tech) Postgres | The **pooled** connection string → `DATABASE_URL`, and the **direct** one → `CHECKPOINT_DATABASE_URL` |
| [Upstash](https://upstash.com) Redis | REST URL → `UPSTASH_REDIS_REST_URL`, REST token → `UPSTASH_REDIS_REST_TOKEN` |
| [Google AI Studio](https://aistudio.google.com/apikey) | One API key per Google account → `GEMINI_API_KEYS` (comma separated) |
| [OpenRouter](https://openrouter.ai/keys) | `OPENROUTER_API_KEY` |
| [Langfuse](https://cloud.langfuse.com) *(optional)* | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` |

## 2. GitHub tokens (fine-grained PATs)

1. **Read token** → `GITHUB_READ_TOKEN`: repositories to monitor; permissions *Contents: Read*, *Actions: Read*, *Metadata: Read*.
2. **Write token** → `GITHUB_WRITE_TOKEN`: same repositories; *Contents: Read and write*, *Pull requests: Read and write*. It is used only after you click **Approve**.
3. **Sandbox token** → `SANDBOX_GITHUB_TOKEN`: this repository only; *Actions: Read and write*.

## 3. Import the project in Vercel

1. Push this repository to GitHub, then in Vercel choose **Add New → Project** and import it.
2. Keep the root directory as the repository root. `vercel.json` already defines the install/build commands, the output directory and the 300 s function duration.
3. Add every variable from `.env.example`, and also:
   * `APP_API_KEY`: a long random string (you will type it once in the dashboard)
   * `WORKER_TOKEN`: another random string
   * `SANDBOX_BACKEND=github_actions`
   * `SANDBOX_GITHUB_REPO=<your-user>/<this-repo>`
   * `CORS_ORIGINS=https://<your-project>.vercel.app`
4. Deploy. Open `https://<your-project>.vercel.app/api/health`; it should report `"database": true`.

## 4. Background processing (free cron)

In this repository's **Settings → Secrets and variables → Actions**, add:

* `APP_URL` = `https://<your-project>.vercel.app`
* `WORKER_TOKEN` = the same value as in Vercel

`.github/workflows/drain-queue.yml` then advances queued incidents every 10 minutes. Incidents you open in the dashboard are advanced immediately by the page itself.

## 5. Sandbox workflow

`.github/workflows/autofix-sandbox.yml` is already in this repository. For private target repositories, add a repository secret `TARGET_REPO_TOKEN` (read access to those repositories). Public repositories need nothing else. The workflow runs on GitHub-hosted runners, which are free for public repositories.

## 6. Webhook for automatic incidents

In each monitored repository: **Settings → Webhooks → Add webhook**

* Payload URL: `https://<your-project>.vercel.app/api/webhooks/github`
* Content type: `application/json`
* Secret: the value of `GITHUB_WEBHOOK_SECRET`
* Events: **Workflow runs** only

Every failed run now becomes an incident. Runs on `autofix/*` branches (the agent's own PRs) are ignored.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `All LLM providers failed` | Check the **Model routing** page; send a test request. Free-tier quotas reset daily, and adding another key helps. |
| Model id not found | Set `GEMINI_MODEL` / `GEMINI_LITE_MODEL` to models your key can access; fallbacks are tried automatically. |
| Sandbox status `error`, "not configured" | Set `SANDBOX_GITHUB_REPO` and `SANDBOX_GITHUB_TOKEN`. |
| Incident stuck in *Queued* | Open it in the dashboard (it drives itself) or check the `drain-queue` workflow secrets. |
| `prepared statement` errors | Use Neon's direct URL for `CHECKPOINT_DATABASE_URL`. |
