import { Link } from "react-router-dom";
import { Bot, CircleAlert, Gavel, Wrench } from "lucide-react";
import { api } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { clock, compact, duration, incNo } from "../lib/format";
import { Empty, Eyebrow, Panel, StatusPill } from "../components/ui";
import { useShell } from "../App";

const ICON = { llm: Bot, tool: Wrench, decision: Gavel, error: CircleAlert };

export default function AgentRuns() {
  const { refreshTick } = useShell();
  const runs = usePolling(() => api.list({}), 6000, [refreshTick]);
  const feed = usePolling(() => api.activity("llm,tool,decision,error"), 4000, [refreshTick]);

  return (
    <div className="page">
      <header className="page-head">
        <Eyebrow>Agent runs</Eyebrow>
        <h1>Every investigation, step by step</h1>
        <p className="hero-sub">
          Attempts, model and tool usage per incident, with a live feed of what the agents are doing.
        </p>
      </header>

      <Panel title="Runs" subtitle="One LangGraph thread per incident, checkpointed after every step">
        {runs.data && runs.data.length === 0 ? (
          <Empty title="No runs yet">Runs appear here once an incident is created.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Incident</th>
                  <th>Status</th>
                  <th>Stage</th>
                  <th className="num">Attempt</th>
                  <th className="num hide-sm">Model calls</th>
                  <th className="num hide-sm">Tool calls</th>
                  <th className="num hide-sm">Tokens</th>
                  <th className="num">Duration</th>
                </tr>
              </thead>
              <tbody>
                {(runs.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link to={`/incidents/${r.id}`} className="row-title">
                        <span className="mono-meta">{incNo(r.number)}</span> {r.title}
                      </Link>
                    </td>
                    <td>
                      <StatusPill status={r.status} />
                    </td>
                    <td className="mono-cell">{r.stage.replace(/_/g, " ")}</td>
                    <td className="num">{Math.max(1, r.attempt)}</td>
                    <td className="num hide-sm">{r.llm_calls}</td>
                    <td className="num hide-sm">{r.tool_calls}</td>
                    <td className="num hide-sm">{compact(r.tokens)}</td>
                    <td className="num">{r.agent_time_ms ? duration(r.agent_time_ms) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel title="Live activity" subtitle="Model calls, MCP tool calls and decisions across all incidents">
        {feed.data && feed.data.length === 0 ? (
          <p className="muted small">Nothing yet.</p>
        ) : (
          <ol className="feed">
            {(feed.data ?? []).map((e) => {
              const Icon = ICON[e.kind] ?? Bot;
              return (
                <li key={e.id} className={e.status === "error" ? "is-bad" : ""}>
                  <Icon size={14} className="feed-icon" aria-hidden />
                  <span className="mono-meta">{clock(e.ts)}</span>
                  <Link to={`/incidents/${e.incident_id ?? ""}`} className="mono-meta feed-inc">
                    {incNo(e.incident_number)}
                  </Link>
                  <span className="feed-agent">{e.agent}</span>
                  <span className="feed-name">{e.name.replace(/_/g, " ")}</span>
                  <span className="feed-meta">
                    {[e.provider && `${e.provider} · ${e.model}`, e.latency_ms != null && duration(e.latency_ms)]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </Panel>
    </div>
  );
}
