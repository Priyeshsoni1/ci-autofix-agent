import { useState } from "react";
import { api } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { Eyebrow, Panel } from "../components/ui";
import { timeAgo } from "../lib/format";

const STATE_LABEL = { closed: "Healthy", half_open: "Recovering", open: "Cooling down" };

export default function Providers() {
  const llm = usePolling(api.llm, 6000);
  const [ping, setPing] = useState(null);
  const [busy, setBusy] = useState(false);
  const rows = (llm.data?.candidates ?? []).filter((c) => c.tier === "primary");

  return (
    <div className="page">
      <header className="page-head">
        <Eyebrow live={false}>LLM provider router</Eyebrow>
        <h1>Model routing</h1>
        <p className="hero-sub">
          Each request tries your Gemini keys in order, then OpenRouter. A key that hits a rate limit or quota cools
          down and the next one takes over automatically.
        </p>
      </header>

      <Panel
        title="Fallback order"
        aside={
          <button
            className="btn btn-sm"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setPing(await api.ping("primary"));
              setBusy(false);
              llm.reload();
            }}
          >
            {busy ? "Sending…" : "Send a test request"}
          </button>
        }
      >
        {ping && (
          <p className={`callout ${ping.ok ? "callout-green" : "callout-red"}`}>
            {ping.ok
              ? `Answered by ${ping.key} (${ping.model}) in ${ping.latency_ms} ms${ping.fallback_hops ? ` after ${ping.fallback_hops} fallback step(s)` : ""}.`
              : `No provider answered: ${ping.error}`}
          </p>
        )}
        {llm.data && llm.data.gemini_keys + llm.data.openrouter_keys === 0 ? (
          <p className="callout callout-amber">
            No model keys are configured. Add <code>GEMINI_API_KEYS</code> (one or more, comma separated) and optionally{" "}
            <code>OPENROUTER_API_KEY</code> to the server environment.
          </p>
        ) : (
          <ol className="route-list">
            {rows.map((c, i) => (
              <li key={`${c.key}-${c.model}`} className={`route route-${c.state}`}>
                <span className="route-n">{i + 1}</span>
                <span className="route-key">
                  {c.key.replace("gemini#", "Gemini key ").replace("openrouter#", "OpenRouter key ")}
                </span>
                <code className="route-model">{c.model}</code>
                <span className={`route-state st-${c.state}`}>
                  {STATE_LABEL[c.state] ?? c.state}
                  {c.open_for_seconds ? `, ${c.open_for_seconds}s left` : ""}
                </span>
                <span className="route-stats">
                  {c.successes} ok, {c.total_failures} failed
                  {c.last_success_at ? `, last ok ${timeAgo(new Date(c.last_success_at * 1000).toISOString())}` : ""}
                </span>
                {c.last_error && <span className="route-err">{c.last_error}</span>}
              </li>
            ))}
          </ol>
        )}
        <p className="hint">
          Lightweight tasks such as log triage use the Flash-Lite tier with the same key order. Breaker state is kept
          per server instance.
        </p>
      </Panel>
    </div>
  );
}
