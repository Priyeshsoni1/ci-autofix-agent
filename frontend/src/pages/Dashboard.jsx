import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowUpRight,
  Bot,
  CheckCircle2,
  Clock3,
  GitBranch,
  Inbox,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Terminal as TermIcon,
} from "lucide-react";
import { api } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { CATEGORY_LABEL, incNo, timeAgo } from "../lib/format";
import { Empty, Eyebrow, Panel, Stat, StatusPill } from "../components/ui";
import { buildTrajectory, Trajectory } from "../components/Trajectory";
import { useShell } from "../App";

const FILTERS = [
  { key: "", label: "All" },
  { key: "queued,running,creating_pr", label: "Active" },
  { key: "awaiting_approval", label: "Review" },
  { key: "completed", label: "Fixed" },
  { key: "failed,rejected", label: "Failed" },
];

function HeroOrbit() {
  return (
    <div className="orbit" aria-hidden>
      <span className="orbit-ring r1" />
      <span className="orbit-ring r2" />
      <span className="orbit-core">
        <Bot size={22} />
      </span>
      <span className="orbit-chip c1">
        <span className="chip-dot" /> Agent online
      </span>
      <span className="orbit-chip c2">
        <Sparkles size={12} /> Root cause analysis
      </span>
      <span className="orbit-chip c3">
        <ShieldCheck size={12} /> Sandbox verified
      </span>
    </div>
  );
}

function Preview({ id }) {
  const [inc, setInc] = useState(null);
  const [events, setEvents] = useState([]);
  useEffect(() => {
    let alive = true;
    const load = () =>
      Promise.all([api.get(id), api.events(id)])
        .then(([d, e]) => {
          if (alive) {
            setInc(d);
            setEvents(e);
          }
        })
        .catch(() => {});
    load();
    const t = setInterval(load, 4000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [id]);
  const steps = useMemo(() => (inc ? buildTrajectory(inc, events).slice(-7) : []), [inc, events]);
  if (!inc) return <p className="muted small">Loading…</p>;
  return (
    <div className="preview">
      <p className="mono-meta">
        {incNo(inc.number)}
        {inc.repo ? ` · ${inc.repo}` : ""}
        {inc.ref ? ` @ ${inc.ref}` : ""}
      </p>
      <h3>{inc.title}</h3>
      <div className="preview-row">
        <StatusPill status={inc.status} />
        {inc.root_cause?.confidence != null && (
          <span className="tag">{Math.round(inc.root_cause.confidence * 100)}% confidence</span>
        )}
        {inc.test_result?.status && (
          <span className={`tag ${inc.test_result.passed ? "tag-green" : ""}`}>tests {inc.test_result.status}</span>
        )}
      </div>
      {inc.root_cause?.summary && <p className="preview-cause">{inc.root_cause.summary}</p>}
      <Trajectory steps={steps} />
      <Link to={`/incidents/${inc.id}`} className="btn btn-secondary btn-block">
        Open investigation <ArrowUpRight size={14} />
      </Link>
    </div>
  );
}

export default function Dashboard() {
  const nav = useNavigate();
  const { refreshTick } = useShell();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState(null);
  const stats = usePolling(api.stats, 6000, [refreshTick]);
  const list = usePolling(() => api.list({ status, q }), 5000, [status, q, refreshTick]);
  const s = stats.data;
  const rows = list.data ?? [];
  const sel = selected && rows.some((r) => r.id === selected) ? selected : (rows[0]?.id ?? null);
  const running = (s?.by_status.running ?? 0) + (s?.by_status.queued ?? 0) + (s?.by_status.creating_pr ?? 0);
  const pad = (n) => String(n ?? 0).padStart(2, "0");

  return (
    <div className="page">
      <section className="hero">
        <div className="hero-copy">
          <Eyebrow>Autonomous incident response</Eyebrow>
          <h1>
            Resolve incidents.
            <br />
            <span className="grad">Ship with confidence.</span>
          </h1>
          <p className="hero-sub">
            Investigate CI failures, understand root causes, and review AI-proposed fixes, all in one engineering
            workspace.
          </p>
          <div className="hero-actions">
            <button className="btn btn-primary" onClick={() => nav("/new")}>
              <TermIcon size={15} /> Investigate a failure
            </button>
            <Link to="/runs" className="btn btn-secondary">
              View agent runs
            </Link>
          </div>
        </div>
        <HeroOrbit />
      </section>

      <div className="stats">
        <Stat label="Open incidents" value={pad(s?.active)} note="Awaiting resolution" icon={<Clock3 size={12} />} />
        <Stat
          label="Investigations"
          value={pad(running)}
          note={`${s?.llm_calls ?? 0} model calls so far`}
          icon={<Bot size={12} />}
          tone={running ? "blue" : undefined}
        />
        <Stat
          label="Approval queue"
          value={pad(s?.awaiting_approval)}
          note="Human review"
          icon={<GitBranch size={12} />}
          tone={s?.awaiting_approval ? "amber" : undefined}
        />
        <Stat label="Safety mode" value="ON" note="No auto-merge" icon={<ShieldCheck size={12} />} tone="green" />
      </div>

      <div className="split">
        <Panel
          title="Recent incidents"
          subtitle="Monitor and investigate your CI/CD failures"
          aside={
            <button className="btn btn-secondary btn-sm" onClick={() => list.reload()}>
              <RefreshCw size={13} /> Refresh
            </button>
          }
        >
          <div className="list-tools">
            <div className="chips" role="tablist" aria-label="Filter incidents">
              {FILTERS.map((f) => (
                <button
                  key={f.key}
                  role="tab"
                  aria-selected={status === f.key}
                  className={`chip ${status === f.key ? "on" : ""}`}
                  onClick={() => setStatus(f.key)}
                >
                  {f.label}
                </button>
              ))}
            </div>
            <label className="search">
              <Search size={14} aria-hidden />
              <input
                placeholder="Search"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="Search incidents"
              />
            </label>
          </div>
          {rows.length === 0 && !list.loading ? (
            <Empty
              icon={<TermIcon size={18} />}
              title={status || q ? "No incidents match" : "No incidents yet"}
              action={
                !status &&
                !q && (
                  <button className="btn btn-primary btn-sm" onClick={() => nav("/new")}>
                    + Create first incident
                  </button>
                )
              }
            >
              {status || q
                ? "Try another filter or search."
                : "Submit a failed workflow log to start an investigation."}
            </Empty>
          ) : (
            <ul className="inc-list">
              {rows.map((r) => (
                <li key={r.id}>
                  <button
                    className={`inc-row ${sel === r.id ? "is-selected" : ""}`}
                    onClick={() => setSelected(r.id)}
                    onDoubleClick={() => nav(`/incidents/${r.id}`)}
                  >
                    <span className="inc-top">
                      <span className="mono-meta">{incNo(r.number)}</span>
                      <StatusPill status={r.status} />
                    </span>
                    <span className="inc-title">{r.title}</span>
                    <span className="inc-meta">
                      <span>
                        {r.repo ?? "manual upload"}
                        {r.ref ? ` @ ${r.ref}` : ""}
                      </span>
                      {r.category && <span>{CATEGORY_LABEL[r.category] ?? r.category}</span>}
                      <span>{timeAgo(r.created_at)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel
          title="Incident overview"
          subtitle="Investigation timeline and proposed fix"
          aside={
            sel && (
              <Link to={`/incidents/${sel}`} className="btn btn-ghost btn-sm">
                Open <ArrowUpRight size={13} />
              </Link>
            )
          }
        >
          {sel ? (
            <Preview id={sel} />
          ) : (
            <Empty icon={<Inbox size={18} />} title="Select an incident">
              Choose an incident to inspect its investigation timeline.
            </Empty>
          )}
        </Panel>
      </div>

      {!!s && s.total > 0 && (
        <div className="stats stats-quiet">
          <Stat
            label="Fix success rate"
            value={s.success_rate != null ? `${Math.round(s.success_rate * 100)}%` : "–"}
            note="Completed vs finished"
            icon={<CheckCircle2 size={12} />}
          />
          <Stat
            label="Pull requests opened"
            value={pad(s.prs_opened)}
            note="Never auto-merged"
            icon={<GitBranch size={12} />}
          />
          <Stat label="Tool calls" value={s.tool_calls} note="Through MCP servers" icon={<TermIcon size={12} />} />
          <Stat
            label="Tokens used"
            value={(s.input_tokens + s.output_tokens).toLocaleString()}
            note="Free-tier models"
            icon={<Sparkles size={12} />}
          />
        </div>
      )}
    </div>
  );
}
