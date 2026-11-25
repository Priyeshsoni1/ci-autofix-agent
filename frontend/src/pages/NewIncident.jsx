import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { FileUp } from "lucide-react";
import { api } from "../lib/api";
import { Eyebrow } from "../components/ui";

export default function NewIncident() {
  const nav = useNavigate();
  const [mode, setMode] = useState("logs");
  const [form, setForm] = useState({ title: "", logs: "", repo: "", ref: "", workflow_run_id: "", test_command: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  async function readFile(file) {
    const text = await file.text();
    setForm((f) => ({ ...f, logs: text, title: f.title || file.name }));
  }

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      const body = { title: form.title, test_command: form.test_command || null };
      if (form.repo) body.repo = form.repo;
      if (form.ref) body.ref = form.ref;
      if (mode === "logs") body.logs = form.logs;
      else body.workflow_run_id = form.workflow_run_id;
      const inc = await api.create(body);
      nav(`/incidents/${inc.id}`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const canSubmit = mode === "logs" ? form.logs.trim().length > 0 : !!(form.repo && form.workflow_run_id);

  return (
    <div className="page narrow">
      <header className="page-head">
        <Eyebrow>New incident</Eyebrow>
        <h1>Investigate a CI failure</h1>
        <p className="hero-sub">
          The agent reads the failure, finds the cause, writes a fix and tests it. You approve before anything reaches
          GitHub.
        </p>
      </header>

      <form onSubmit={submit} className="form panel panel-pad">
        <div className="segmented" role="tablist" aria-label="Failure source">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "logs"}
            className={mode === "logs" ? "on" : ""}
            onClick={() => setMode("logs")}
          >
            Paste a log
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "run"}
            className={mode === "run" ? "on" : ""}
            onClick={() => setMode("run")}
          >
            GitHub Actions run
          </button>
        </div>

        <label className="field">
          <span>
            Title <em>optional</em>
          </span>
          <input
            value={form.title}
            onChange={set("title")}
            placeholder="Checkout tests failing on main"
            maxLength={300}
          />
        </label>

        {mode === "logs" ? (
          <label className="field">
            <span>CI log or stack trace</span>
            <textarea
              className="mono"
              rows={14}
              value={form.logs}
              onChange={set("logs")}
              placeholder={"FAILED tests/test_cart.py::test_total - assert 90 == 100\n…"}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const f = e.dataTransfer.files[0];
                if (f) readFile(f);
              }}
            />
            <span className="hint">
              <label className="file-pick">
                <FileUp size={14} aria-hidden /> Choose a .log or .txt file
                <input
                  type="file"
                  accept=".log,.txt,text/plain"
                  onChange={(e) => e.target.files?.[0] && readFile(e.target.files[0])}
                />
              </label>
              or drop one onto the box. Paste the full output of the failing test or build step; a one-line status message is not enough. Secrets are redacted before any model sees the log.
            </span>
          </label>
        ) : (
          <label className="field">
            <span>Run URL or id</span>
            <input
              value={form.workflow_run_id}
              onChange={set("workflow_run_id")}
              placeholder="https://github.com/acme/shop/actions/runs/123456789"
            />
            <span className="hint">The agent downloads the failed job logs with the read-only token.</span>
          </label>
        )}

        <div className="field-row">
          <label className="field">
            <span>Repository {mode === "logs" && <em>optional</em>}</span>
            <input value={form.repo} onChange={set("repo")} placeholder="owner/name" required={mode === "run"} />
          </label>
          <label className="field">
            <span>
              Branch or commit <em>optional</em>
            </span>
            <input value={form.ref} onChange={set("ref")} placeholder="main" />
          </label>
        </div>
        {mode === "logs" && !form.repo && (
          <p className="hint">
            Without a repository the agent can explain the failure but cannot read code, test a fix or open a pull
            request.
          </p>
        )}

        <label className="field">
          <span>
            Test command <em>optional</em>
          </span>
          <input
            className="mono"
            value={form.test_command}
            onChange={set("test_command")}
            placeholder="python -m pytest -q"
          />
          <span className="hint">Leave empty to detect it from the repository.</span>
        </label>

        {err && (
          <p className="form-error" role="alert">
            {err}
          </p>
        )}
        <div className="form-actions">
          <button className="btn btn-primary" disabled={!canSubmit || busy}>
            {busy ? "Starting…" : "Start investigation"}
          </button>
        </div>
      </form>
    </div>
  );
}
