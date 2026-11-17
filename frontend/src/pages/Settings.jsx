import { api, getApiKey, setApiKey } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { Eyebrow, Panel } from "../components/ui";

function Yes({ on, children }) {
  return (
    <li className={on ? "cfg-on" : "cfg-off"}>
      <span aria-hidden>{on ? "●" : "○"}</span> {children}
    </li>
  );
}

export default function Settings() {
  const cfg = usePolling(api.config, null);
  const health = usePolling(api.health, null);
  const c = cfg.data;
  const sandboxNote = {
    auto: "Docker when a daemon is reachable, otherwise GitHub Actions runners",
    docker: "Isolated Docker containers on the worker",
    github_actions: "GitHub-hosted runners via the autofix-sandbox workflow",
    local_trusted: "Local subprocess, for the bundled evaluation fixtures only",
    disabled: "Off: patches are never executed",
  };

  return (
    <div className="page narrow">
      <header className="page-head">
        <Eyebrow live={false}>Configuration</Eyebrow>
        <h1>Settings</h1>
        <p className="hero-sub">
          Configuration is read from server environment variables. Nothing secret is shown here.
        </p>
      </header>

      <Panel title="Connection">
        <ul className="cfg">
          <Yes on={!!health.data?.database}>Database {c ? `(${c.database})` : ""}</Yes>
          <Yes on={!!health.data}>Queue: {health.data?.queue ?? "…"}</Yes>
          <Yes on={!!getApiKey() || !health.data?.auth_required}>
            API key {health.data?.auth_required ? "required" : "not required (development)"}
          </Yes>
        </ul>
        {getApiKey() && (
          <button
            className="btn btn-sm"
            onClick={() => {
              setApiKey("");
              location.reload();
            }}
          >
            Forget the API key in this browser
          </button>
        )}
      </Panel>

      {c && (
        <>
          <Panel title="Models">
            <ul className="cfg">
              <Yes on={c.llm.gemini_keys > 0}>
                {c.llm.gemini_keys} Gemini key{c.llm.gemini_keys === 1 ? "" : "s"}, primary{" "}
                <code>{c.llm.gemini_model}</code>, light <code>{c.llm.gemini_lite_model}</code>
              </Yes>
              <Yes on={c.llm.openrouter_keys > 0}>
                OpenRouter fallback <code>{c.llm.openrouter_models}</code>
              </Yes>
            </ul>
          </Panel>
          <Panel title="GitHub">
            <ul className="cfg">
              <Yes on={c.github.read_token}>Read-only token for investigation</Yes>
              <Yes on={c.github.write_token}>Write token for approved pull requests</Yes>
              <Yes on={c.github.webhook_secret}>
                Webhook for failed workflow runs (<code>/api/webhooks/github</code>)
              </Yes>
            </ul>
          </Panel>
          <Panel title="Sandbox">
            <ul className="cfg">
              <Yes on={c.sandbox.backend !== "disabled"}>{sandboxNote[c.sandbox.backend] ?? c.sandbox.backend}</Yes>
              {c.sandbox.github_repo && (
                <Yes on>
                  Sandbox workflow repository <code>{c.sandbox.github_repo}</code>
                </Yes>
              )}
            </ul>
          </Panel>
          <Panel title="Agent limits">
            <ul className="cfg">
              <Yes on>
                Up to {c.agent.max_attempts} fix attempts and {c.agent.max_investigation_steps} tool calls per
                investigation
              </Yes>
              <Yes on>{c.agent.run_budget_seconds} s of work per server invocation, resumed from checkpoints</Yes>
              <Yes on={c.langfuse}>Langfuse tracing</Yes>
            </ul>
          </Panel>
        </>
      )}
    </div>
  );
}
