export const STATUS_LABEL = {
  queued: "Queued",
  running: "Investigating",
  awaiting_approval: "Awaiting approval",
  creating_pr: "Opening PR",
  completed: "Fixed",
  rejected: "Rejected",
  failed: "Failed",
};

export const STATUS_TONE = {
  queued: "grey",
  running: "blue",
  awaiting_approval: "amber",
  creating_pr: "blue",
  completed: "green",
  rejected: "grey",
  failed: "red",
};

export const CATEGORY_LABEL = {
  test_failure: "Test failure",
  build_error: "Build error",
  dependency_or_import: "Dependency / import",
  syntax_or_type_error: "Syntax / type error",
  lint: "Lint",
  runtime_error: "Runtime error",
  config: "Configuration",
  timeout_or_flaky: "Timeout / flaky",
  unknown: "Unclassified",
};

export function timeAgo(iso) {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  const s = Math.max(0, (Date.now() - d.getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function clock(iso) {
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function duration(ms) {
  if (ms == null) return "–";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${Math.round(s % 60)} s`;
}

export function compact(n) {
  if (n == null) return "–";
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

export function pct(v) {
  return v == null ? "–" : `${Math.round(v * 100)}%`;
}

export const incNo = (n) => `INC-${String(n || 0).padStart(4, "0")}`;

/** "10 passed, 2 failed" style pytest/jest summaries → counts. */
export function testCounts(out) {
  if (!out) return null;
  const tail = out.slice(-4000);
  const p = [...tail.matchAll(/(\d+) passed/g)].pop();
  const f = [...tail.matchAll(/(\d+) (?:failed|errors?)/g)].pop();
  const jp = tail.match(/Tests:\s+(?:(\d+) failed, )?(\d+) passed/);
  if (jp) return { passed: +jp[2], failed: +(jp[1] || 0) };
  if (!p && !f) return null;
  return { passed: p ? +p[1] : 0, failed: f ? +f[1] : 0 };
}
