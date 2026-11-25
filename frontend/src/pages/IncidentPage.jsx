import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { AlertTriangle, Download, ExternalLink, GitPullRequest, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { api, authUrl } from "../lib/api";
import { CATEGORY_LABEL, compact, duration, incNo, STATUS_LABEL, testCounts, timeAgo } from "../lib/format";
import { CopyButton, DiffView, Eyebrow, Meter, Panel, Stat, Terminal } from "../components/ui";
import { buildTrajectory, Trajectory } from "../components/Trajectory";
import { Timeline } from "../components/Timeline";
import { useShell } from "../App";

const ACTIVE = new Set(["queued", "running", "creating_pr"]);

const STATUS_NOTE = {
  queued: "Waiting for an agent slot",
  running: "Agents are working",
  awaiting_approval: "Paused by the human-in-the-loop gate",
  creating_pr: "Writing the branch and pull request",
  completed: "Closed by an approved fix",
  rejected: "Fix rejected by a reviewer",
  failed: "Stopped without a validated fix",
};

function subtitle(inc) {
  const failing = inc.log_summary?.key_errors?.length;
  const parts = [];
  parts.push(inc.log_summary?.summary ? inc.log_summary.summary.replace(/\.$/, "") + "." : "CI failure received.");
  if (inc.root_cause) parts.push("Root cause found");
  if (inc.test_result?.passed) parts.push("fix verified in an isolated sandbox");
  if (inc.status === "awaiting_approval") parts.push("waiting for your review");
  if (inc.status === "completed") parts.push(inc.pr?.url ? "pull request opened" : "patch approved");
  void failing;
  return parts.length > 1 ? `${parts[0]} ${parts.slice(1).join(", ")}.` : parts[0];
}

function failover(events) {
  const keys = [];
  let limited = 0;
  for (const e of events) {
    if (e.kind !== "llm") continue;
    const p = e.payload ?? {};
    if (e.status === "error" && (p.kind === "rate_limit" || p.kind === "quota")) limited++;
    const k = String(p.key ?? "");
    if (k && keys[keys.length - 1] !== k) keys.push(k);
  }
  const label = (k) => (k.startsWith("gemini#") ? k.slice(7) : k.startsWith("openrouter") ? "OR" : k);
  const uniq = keys.filter((k, i) => keys.indexOf(k) === i);
  return { value: uniq.length ? `Key ${uniq.map(label).join(" → ")}` : "–", limited, used: uniq.length };
}

export default function IncidentPage() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  const { setCrumb, refreshTick } = useShell();
  const [inc, setInc] = useState(null);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState("");
  const pumping = useRef(false);
  const lastEvent = useRef(0);

  async function refresh() {
    try {
      const [d, ev] = await Promise.all([api.get(id), api.events(id, lastEvent.current)]);
      setInc(d);
      setCrumb(incNo(d.number));
      if (ev.length) {
        lastEvent.current = ev[ev.length - 1].id;
        setEvents((old) => {
          const seen = new Set(old.map((e) => e.id));
          return [...old, ...ev.filter((e) => !seen.has(e.id))];
        });
      }
      setError("");
      return d;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return null;
    }
  }

  // While the incident is active this page drives the agent in time-boxed slices.
  async function pump() {
    if (pumping.current) return;
    pumping.current = true;
    try {
      while (true) {
        const d = await refresh();
        if (!d || !ACTIVE.has(d.status)) break;
        const r = await api.run(id).catch(() => ({ status: "error" }));
        if (r.status === "busy") await new Promise((res) => setTimeout(res, 4000));
        if (r.status === "error") await new Promise((res) => setTimeout(res, 6000));
      }
    } finally {
      pumping.current = false;
    }
  }

  useEffect(() => {
    lastEvent.current = 0;
    setEvents([]);
    setInc(null);
    refresh().then((d) => {
      if (d && ACTIVE.has(d.status)) pump();
    });
    const t = setInterval(() => document.visibilityState === "visible" && refresh(), 2500);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, refreshTick]);

  const steps = useMemo(() => (inc ? buildTrajectory(inc, events) : []), [inc, events]);
  const fo = useMemo(() => failover(events), [events]);

  if (error && !inc)
    return (
      <div className="page">
        <p className="form-error">{error}</p>
      </div>
    );
  if (!inc)
    return (
      <div className="page">
        <p className="muted">Loading incident…</p>
      </div>
    );

  const rc = inc.root_cause;
  const tr = inc.test_result;
  const ver = inc.verification;
  const counts = testCounts(tr?.output_tail);
  const statusTone =
    inc.status === "awaiting_approval"
      ? "amber"
      : inc.status === "completed"
        ? "green"
        : inc.status === "failed"
          ? "red"
          : "blue";
  const testTone = tr ? (tr.passed ? "green" : tr.status === "skipped" ? "amber" : "red") : undefined;
  const sandboxNote =
    tr?.backend === "docker"
      ? "No network · read-only · non-root"
      : tr?.backend === "github_actions"
        ? "Ephemeral GitHub runner"
        : tr?.backend === "local_trusted"
          ? "Trusted fixture runner"
          : tr
            ? "Not executed"
            : "Not run yet";
  const title =
    inc.ref && inc.title.endsWith(` ${inc.ref}`) ? (
      <>
        {inc.title.slice(0, -inc.ref.length)}
        <span className="grad">{inc.ref}</span>
      </>
    ) : (
      inc.title
    );

  return (
    <div className="page">
      <header className="inc-head">
        <div>
          <Eyebrow live={ACTIVE.has(inc.status)}>
            Incident {incNo(inc.number)}
            {inc.repo ? ` · ${inc.repo}` : ""}
            {inc.ref ? ` @ ${inc.ref}` : ""}
            {inc.commit_sha ? ` · ${inc.commit_sha.slice(0, 7)}` : ""}
          </Eyebrow>
          <h1>{title}</h1>
          <p className="hero-sub">{subtitle(inc)}</p>
        </div>
        <div className="head-actions">
          {(inc.status === "failed" || inc.status === "rejected") && (
            <button
              className="btn btn-secondary btn-sm"
              onClick={async () => {
                await api.retry(id);
                pump();
              }}
            >
              <RefreshCw size={14} /> Try again
            </button>
          )}
          {!ACTIVE.has(inc.status) && (
            <button
              className="btn btn-ghost btn-sm danger"
              onClick={async () => {
                if (confirm("Delete this incident and its audit trail?")) {
                  await api.remove(id);
                  nav("/");
                }
              }}
            >
              <Trash2 size={14} /> Delete
            </button>
          )}
        </div>
      </header>

      <div className="stats">
        <Stat label="Status" value={STATUS_LABEL[inc.status]} note={STATUS_NOTE[inc.status]} tone={statusTone} />
        <Stat
          label="Root-cause confidence"
          value={rc?.confidence != null ? `${Math.round(rc.confidence * 100)}%` : "–"}
          note={
            rc
              ? `${rc.files?.length ?? 0} culprit file${(rc.files?.length ?? 0) === 1 ? "" : "s"} · ${rc.evidence?.length ?? 0} evidence line${(rc.evidence?.length ?? 0) === 1 ? "" : "s"}`
              : "Investigating"
          }
        />
        <Stat
          label="Sandbox tests"
          tone={testTone}
          value={counts ? `${counts.passed} / ${counts.passed + counts.failed}` : (tr?.status ?? "–")}
          note={sandboxNote}
        />
        <Stat
          label="LLM failover"
          value={fo.value}
          tone={fo.used > 1 ? "amber" : undefined}
          note={
            fo.limited
              ? `${fo.limited} rate-limited call${fo.limited > 1 ? "s" : ""}, recovered`
              : fo.used
                ? "No provider errors"
                : "No model calls yet"
          }
        />
      </div>

      {inc.error && inc.status === "failed" && (
        <div className="callout callout-red" role="alert">
          <AlertTriangle size={17} aria-hidden />
          <div>
            <strong>The agent stopped.</strong>
            <p>{inc.error}</p>
          </div>
        </div>
      )}
      {inc.pr?.url && (
        <div className="callout callout-green">
          <GitPullRequest size={17} aria-hidden />
          <div>
            <strong>Pull request #{inc.pr.number} is open</strong>
            <p>
              Branch <code>{inc.pr.branch}</code>. Review and merge it on GitHub.
            </p>
          </div>
          <a className="btn btn-secondary btn-sm" href={inc.pr.url} target="_blank" rel="noreferrer">
            Open on GitHub <ExternalLink size={13} />
          </a>
        </div>
      )}
      {inc.pr?.skipped && (
        <div className="callout callout-blue">
          <ShieldCheck size={17} aria-hidden />
          <div>
            <strong>Patch approved</strong>
            <p>{inc.pr.reason}</p>
          </div>
          <a className="btn btn-secondary btn-sm" href={authUrl(`/api/incidents/${id}/patch`)} download>
            Download patch <Download size={13} />
          </a>
        </div>
      )}

      <div className="split split-wide">
        <Panel
          title="Proposed fix"
          subtitle={
            inc.patch?.files?.length
              ? `${inc.patch.files.map((f) => f.path).join(", ")} · ${inc.patch.files.length} file changed · policy checks passed`
              : "No patch yet"
          }
          aside={
            inc.patch?.diff && (
              <div className="inline-actions">
                <CopyButton text={inc.patch.diff} label="Copy" />
                <a className="btn btn-ghost btn-sm" href={authUrl(`/api/incidents/${id}/patch`)} download>
                  <Download size={13} /> .patch
                </a>
              </div>
            )
          }
        >
          {inc.patch?.files?.length ? (
            <>
              <DiffView files={inc.patch.files} />
              {inc.patch.explanation && <p className="body-text">{inc.patch.explanation}</p>}
              {inc.status === "awaiting_approval" ? (
                <ApprovalBar inc={inc} onDone={pump} />
              ) : (
                <div className="approval-done">
                  {inc.approval ? (
                    <span>
                      {inc.approval.decision === "approve" ? "Approved" : "Rejected"} by {inc.approval.reviewer}
                      {inc.approval.comment ? `: "${inc.approval.comment}"` : ""}
                    </span>
                  ) : (
                    <span className="muted">Review opens once the verifier approves.</span>
                  )}
                  <span className="mono-meta">Never auto-merged</span>
                </div>
              )}
            </>
          ) : (
            <p className="muted small">The patcher has not produced a fix yet.</p>
          )}
        </Panel>

        <Panel title="Agent trajectory" subtitle="Planner → Investigator → Patcher → Sandbox → Verifier">
          <Trajectory steps={steps} />
        </Panel>
      </div>

      <div className="split">
        <Panel
          title="Root cause"
          subtitle={
            rc?.category
              ? (CATEGORY_LABEL[rc.category] ?? rc.category)
              : CATEGORY_LABEL[inc.log_summary?.category ?? ""]
          }
        >
          {rc ? (
            <>
              <p className="lead-text">{rc.summary}</p>
              <div className="confidence">
                <span>Confidence</span>
                <Meter value={rc.confidence ?? 0} label="Root cause confidence" />
                <strong>{Math.round((rc.confidence ?? 0) * 100)}%</strong>
              </div>
              {rc.fix_strategy && (
                <p className="body-text">
                  <strong>Fix strategy.</strong> {rc.fix_strategy}
                </p>
              )}
              {!!rc.evidence?.length && (
                <ul className="evidence">
                  {rc.evidence.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              )}
              {!!rc.files?.length && (
                <p className="files">
                  {rc.files.map((f) => (
                    <code key={f}>{f}</code>
                  ))}
                </p>
              )}
            </>
          ) : inc.log_summary ? (
            <>
              <p className="body-text">{inc.log_summary.summary}</p>
              {!!inc.log_summary.key_errors?.length && (
                <ul className="evidence">
                  {inc.log_summary.key_errors.slice(0, 4).map((e, i) => (
                    <li key={i}>
                      <code>{e}</code>
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p className="muted small">The agent is reading the log.</p>
          )}
        </Panel>

        <Panel
          title="Verifier review"
          subtitle={
            ver
              ? `Verdict: ${ver.verdict} · ${Math.round((ver.confidence ?? 0) * 100)}% confidence`
              : "Waits for a tested patch"
          }
        >
          {ver ? (
            <>
              <p className="body-text">{ver.reasoning}</p>
              {!!ver.risks?.length && (
                <ul className="risks">
                  {ver.risks.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p className="muted small">No review yet.</p>
          )}
          {inc.plan?.hypotheses?.length ? (
            <>
              <h3 className="mini-h">Planner hypotheses</h3>
              <ol className="hypotheses">
                {inc.plan.hypotheses.map((h, i) => (
                  <li key={i}>
                    <span className={`tag ${h.likelihood === "high" ? "tag-blue" : ""}`}>{h.likelihood}</span>{" "}
                    {h.hypothesis}
                  </li>
                ))}
              </ol>
            </>
          ) : null}
        </Panel>
      </div>

      <Panel
        title="Sandbox output"
        subtitle={tr ? `${tr.backend} · ${tr.command} · ${tr.duration_s ?? "–"} s` : "Tests have not run yet"}
        aside={
          typeof tr?.details?.run_url === "string" && (
            <a className="btn btn-ghost btn-sm" href={tr.details.run_url} target="_blank" rel="noreferrer">
              GitHub run <ExternalLink size={13} />
            </a>
          )
        }
      >
        <Terminal text={tr?.output_tail ?? "Waiting for the sandbox…"} />
      </Panel>

      <div className="split">
        <Panel
          title="Event log"
          subtitle={`${inc.llm_calls} model calls · ${inc.tool_calls} tool calls · ${compact(inc.input_tokens + inc.output_tokens)} tokens · ${inc.agent_time_ms ? duration(inc.agent_time_ms) : ACTIVE.has(inc.status) ? "in progress" : "stopped"}`}
        >
          <Timeline events={events} />
        </Panel>
        <Panel title="CI log" subtitle={`${compact(inc.logs_length)} characters · reported ${timeAgo(inc.created_at)}`}>
          <Terminal text={inc.logs_preview} maxHeight={520} />
        </Panel>
      </div>
    </div>
  );
}

function ApprovalBar({ inc, onDone }) {
  const [comment, setComment] = useState("");
  const [reviewer, setReviewer] = useState(() => localStorage.getItem("autofix.reviewer") || "");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function decide(decision) {
    setBusy(decision);
    setErr("");
    try {
      localStorage.setItem("autofix.reviewer", reviewer);
      await api.approve(inc.id, { decision, comment, reviewer: reviewer || "reviewer" });
      onDone();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }
  return (
    <div className="approval">
      {inc.test_result?.status === "skipped" && (
        <p className="warn-line">
          <AlertTriangle size={14} /> This patch was not executed in a sandbox. Read the diff carefully.
        </p>
      )}
      <div className="approval-fields">
        <input
          aria-label="Your name"
          placeholder="Your name"
          value={reviewer}
          onChange={(e) => setReviewer(e.target.value)}
        />
        <input
          aria-label="Comment"
          placeholder="Comment (optional)"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
        />
      </div>
      {err && (
        <p className="form-error" role="alert">
          {err}
        </p>
      )}
      <div className="approval-actions">
        <button className="btn btn-approve" disabled={!!busy} onClick={() => decide("approve")}>
          {busy === "approve" ? "Working…" : inc.repo ? "Approve & open pull request" : "Approve patch"}
        </button>
        <button className="btn btn-reject" disabled={!!busy} onClick={() => decide("reject")}>
          {busy === "reject" ? "Rejecting…" : "Reject"}
        </button>
        <span className="mono-meta push">Never auto-merged</span>
      </div>
    </div>
  );
}
