import { useMemo, useState } from "react";
import { Bot, ChevronRight, CircleAlert, Gavel, Info, Workflow, Wrench } from "lucide-react";
import { clock, compact, duration } from "../lib/format";

const ICON = { llm: Bot, tool: Wrench, node: Workflow, decision: Gavel, error: CircleAlert, info: Info };
const FILTERS = [
  { key: "all", label: "Everything" },
  { key: "decision", label: "Decisions" },
  { key: "llm", label: "Model calls" },
  { key: "tool", label: "Tool calls" },
];

function describe(e) {
  if (e.kind === "node") return `${e.name.replace(/_/g, " ")} ${e.status}`;
  if (e.kind === "llm") return `${e.name.replace(/_/g, " ")}`;
  return e.name;
}

export function Timeline({ events }) {
  const [filter, setFilter] = useState("all");
  const shown = useMemo(
    () => events.filter((e) => (filter === "all" ? !(e.kind === "node" && e.status === "started") : e.kind === filter)),
    [events, filter],
  );
  return (
    <div>
      <div className="segmented" role="tablist" aria-label="Filter activity">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            role="tab"
            aria-selected={filter === f.key}
            className={filter === f.key ? "on" : ""}
            onClick={() => setFilter(f.key)}
          >
            {f.label}
          </button>
        ))}
      </div>
      <ol className="timeline">
        {shown.length === 0 && <li className="muted tl-empty">No activity yet.</li>}
        {shown.map((e) => {
          const Icon = ICON[e.kind] ?? Info;
          const bad = e.status === "error";
          return (
            <li key={e.id} className={`tl-item ${bad ? "is-bad" : ""}`}>
              <details>
                <summary>
                  <Icon size={15} className="tl-icon" aria-hidden />
                  <span className="tl-time">{clock(e.ts)}</span>
                  <span className="tl-agent">{e.agent}</span>
                  <span className="tl-name">{describe(e)}</span>
                  <span className="tl-meta">
                    {e.provider && (
                      <span>
                        {e.provider} {e.model}
                      </span>
                    )}
                    {e.input_tokens != null && (
                      <span>{compact((e.input_tokens || 0) + (e.output_tokens || 0))} tok</span>
                    )}
                    {e.latency_ms != null && <span>{duration(e.latency_ms)}</span>}
                  </span>
                  {e.payload && <ChevronRight size={14} className="tl-chev" aria-hidden />}
                </summary>
                {e.payload && <pre className="tl-payload">{JSON.stringify(e.payload, null, 2)}</pre>}
              </details>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
