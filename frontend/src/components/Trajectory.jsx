import { Check, Clock, Loader2, X } from "lucide-react";
import { CATEGORY_LABEL, duration } from "../lib/format";

const NEXT_LABEL = {
  received: "Reading CI logs",
  parse_logs: "Planner is forming hypotheses",
  planner: "Investigator is reading the code",
  investigator: "Patcher is writing a fix",
  patcher: "Running tests in the sandbox",
  sandbox: "Verifier is reviewing the patch",
  record_failure: "Re-investigating with feedback",
  verifier: "Preparing for review",
  human_approval: "Opening pull request",
  create_pr: "Finishing up",
};

function shortArgs(args) {
  if (!args || typeof args !== "object") return "";
  const a = args;
  const v = a.path ?? a.query ?? a.pattern ?? a.sha ?? Object.values(a)[0];
  return v === undefined ? "" : `"${String(v).slice(0, 48)}"`;
}

export function buildTrajectory(inc, events) {
  const steps = [];
  for (const e of events) {
    const p = e.payload ?? {};
    if (e.kind === "node" && e.name === "planner" && e.status === "completed") {
      const cat = inc.log_summary?.category;
      steps.push({
        key: e.id,
        state: "done",
        text: `Planner: classified as ${cat ? (CATEGORY_LABEL[cat] ?? cat).toLowerCase() : "CI failure"}`,
        tag: duration(e.latency_ms),
      });
    } else if (e.kind === "tool" && !e.name.startsWith("test_runner")) {
      const fn = e.name.split(".").pop() ?? e.name;
      steps.push({
        key: e.id,
        state: e.status === "error" ? "failed" : "done",
        text: `Tool · ${fn}(${shortArgs(p.args)})`,
        tag: "MCP",
      });
    } else if (e.kind === "decision") {
      if (e.name === "root cause identified")
        steps.push({
          key: e.id,
          state: "done",
          text: `Root cause: ${p.summary ?? ""}`,
          tag: p.confidence != null ? `${Math.round(p.confidence * 100)}%` : undefined,
        });
      else if (e.name === "patch generated")
        steps.push({
          key: e.id,
          state: "done",
          text: `Patcher: ${(p.files ?? []).length} file(s), +${p.additions} −${p.deletions}`,
          tag: `risk ${p.risk}`,
        });
      else if (e.name.startsWith("sandbox tests"))
        steps.push({
          key: e.id,
          state: e.status === "error" ? "failed" : "done",
          text: `Sandbox run: ${p.status}`,
          tag: p.backend,
        });
      else if (e.name.startsWith("attempt"))
        steps.push({ key: e.id, state: "failed", text: e.name.replace(/^attempt/, "Attempt"), tag: "retry" });
      else if (e.name.startsWith("verifier verdict"))
        steps.push({
          key: e.id,
          state: p.verdict === "approve" ? "done" : "failed",
          text: `Verifier: ${p.verdict}${p.risks?.length ? ` · ${p.risks.length} risk note(s)` : ""}`,
          tag: "policy",
        });
      else if (e.name.startsWith("human"))
        steps.push({
          key: e.id,
          state: p.decision === "approve" ? "done" : "failed",
          text: `${p.decision === "approve" ? "Approved" : "Rejected"} by ${p.reviewer ?? "reviewer"}`,
          tag: "human",
        });
      else if (e.name === "pull request opened")
        steps.push({ key: e.id, state: "done", text: `Pull request #${p.number} opened`, tag: "GitHub" });
    } else if (e.kind === "error") {
      steps.push({ key: e.id, state: "failed", text: e.name, tag: "error" });
    }
  }
  if (inc.status === "awaiting_approval")
    steps.push({ key: "wait", state: "waiting", text: "Waiting for human approval", tag: "interrupt" });
  else if (inc.status === "running" || inc.status === "queued" || inc.status === "creating_pr")
    steps.push({
      key: "live",
      state: "live",
      text: inc.status === "queued" ? "Queued for the agent" : (NEXT_LABEL[inc.stage] ?? "Working"),
      tag: "live",
    });
  return steps;
}

export function Trajectory({ steps }) {
  if (!steps.length) return <p className="muted small">The agent has not started yet.</p>;
  return (
    <ol className="traj">
      {steps.map((s) => (
        <li key={s.key} className={`traj-step is-${s.state}`}>
          <span className="traj-icon" aria-hidden>
            {s.state === "done" && <Check size={14} />}
            {s.state === "failed" && <X size={14} />}
            {s.state === "live" && <Loader2 size={14} className="spin" />}
            {s.state === "waiting" && <Clock size={14} />}
          </span>
          <span className="traj-text">{s.text}</span>
          {s.tag && <span className="traj-tag">{s.tag}</span>}
        </li>
      ))}
    </ol>
  );
}
