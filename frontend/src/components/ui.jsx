import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { STATUS_LABEL, STATUS_TONE } from "../lib/format";

export function StatusPill({ status }) {
  const live = status === "running" || status === "creating_pr" || status === "queued";
  return (
    <span className={`pill tone-${STATUS_TONE[status]}`}>
      <span className={`dot ${live ? "dot-live" : ""}`} aria-hidden />
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

export function Eyebrow({ children, live = true }) {
  return (
    <p className="eyebrow">
      <span className={`eyebrow-dot ${live ? "is-live" : ""}`} aria-hidden />
      {children}
    </p>
  );
}

export function Panel({ title, subtitle, aside, children, className = "" }) {
  return (
    <section className={`panel ${className}`}>
      <header className="panel-head">
        <div>
          <h2>{title}</h2>
          {subtitle && <p className="panel-sub">{subtitle}</p>}
        </div>
        {aside && <div className="panel-aside">{aside}</div>}
      </header>
      <div className="panel-body">{children}</div>
    </section>
  );
}

export function Stat({ label, value, note, tone, icon }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${tone ? `fg-${tone}` : ""}`}>{value}</span>
      {note && (
        <span className="stat-note">
          {icon}
          {note}
        </span>
      )}
    </div>
  );
}

export function Empty({ title, children, action, icon }) {
  return (
    <div className="empty">
      {icon && <div className="empty-icon">{icon}</div>}
      <p className="empty-title">{title}</p>
      {children && <p className="empty-text">{children}</p>}
      {action}
    </div>
  );
}

export function CopyButton({ text, label = "Copy" }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="btn btn-ghost btn-sm"
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setDone(true);
        setTimeout(() => setDone(false), 1400);
      }}
    >
      {done ? <Check size={14} /> : <Copy size={14} />} {done ? "Copied" : label}
    </button>
  );
}

export function Terminal({ text, maxHeight = 360 }) {
  return (
    <pre className="terminal" style={{ maxHeight }} tabIndex={0}>
      {text || "(no output)"}
    </pre>
  );
}

function lineClass(line) {
  if (line.startsWith("@@")) return "d-hunk";
  if (line.startsWith("+")) return "d-add";
  if (line.startsWith("-")) return "d-del";
  return "d-ctx";
}

export function DiffView({ files }) {
  return (
    <div className="diff-list">
      {files.map((f) => {
        const lines = f.diff.split("\n").filter((l, i, a) => !(i === a.length - 1 && l === ""));
        return (
          <details className="diff" key={f.path} open>
            <summary>
              <span className="diff-path">{f.path}</span>
              {f.new_file && <span className="tag">new file</span>}
              <span className="diff-stat">
                <span className="fg-green">+{f.added}</span> <span className="fg-red">−{f.removed}</span>
              </span>
            </summary>
            <div className="diff-body" role="region" aria-label={`Changes to ${f.path}`} tabIndex={0}>
              {lines.slice(2).map((l, i) => (
                <div key={i} className={`d-line ${lineClass(l)}`}>
                  <span className="d-sign">{l.startsWith("@@") ? "" : l[0] === " " ? "" : l[0]}</span>
                  <span className="d-text">{l.startsWith("@@") ? l : l.slice(1)}</span>
                </div>
              ))}
            </div>
          </details>
        );
      })}
    </div>
  );
}

export function Meter({ value, label }) {
  const v = Math.max(0, Math.min(1, value));
  const tone = v >= 0.75 ? "green" : v >= 0.5 ? "amber" : "red";
  return (
    <div
      className="meter"
      role="meter"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(v * 100)}
      aria-label={label}
    >
      <div className={`meter-fill bg-${tone}`} style={{ width: `${v * 100}%` }} />
    </div>
  );
}
