import { api } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { Empty, Eyebrow, Panel } from "../components/ui";
import { pct } from "../lib/format";

export default function Evaluations() {
  const ev = usePolling(api.evals, null);
  const d = ev.data;

  return (
    <div className="page">
      <header className="page-head">
        <Eyebrow live={false}>Benchmark</Eyebrow>
        <h1>Evaluations</h1>
        <p className="hero-sub">
          50 reproducible failures across 10 bug classes, used to measure how often the agent finds and fixes the real
          cause.
        </p>
      </header>
      {!d ? (
        <p className="muted">Loading…</p>
      ) : !d.available ? (
        <Empty title="No evaluation report yet">
          Run <code>python -m evals.run</code> from the <code>backend</code> folder with your model keys configured,
          then commit <code>backend/evals/reports/latest.json</code> and redeploy.
        </Empty>
      ) : (
        <>
          <Panel
            title="Summary"
            aside={<span className="muted">Generated {new Date(d.generated_at).toLocaleString()}</span>}
          >
            <dl className="figures">
              <div>
                <dt>Scenarios</dt>
                <dd>{d.summary.scenarios}</dd>
              </div>
              <div>
                <dt>Fixed end to end</dt>
                <dd>{pct(d.summary.fix_rate)}</dd>
              </div>
              <div>
                <dt>Root cause found</dt>
                <dd>{pct(d.summary.root_cause_accuracy)}</dd>
              </div>
              <div>
                <dt>Fixed on first attempt</dt>
                <dd>{pct(d.summary.first_attempt_fix_rate)}</dd>
              </div>
              <div>
                <dt>Average attempts</dt>
                <dd>{d.summary.avg_attempts}</dd>
              </div>
              <div>
                <dt>Average time</dt>
                <dd>{d.summary.avg_seconds} s</dd>
              </div>
            </dl>
          </Panel>
          <Panel title="By bug class">
            <div className="bars">
              {Object.entries(d.summary.by_class).map(([k, v]) => (
                <div className="bar-row" key={k}>
                  <span className="bar-label">{k.replace(/_/g, " ")}</span>
                  <span className="bar-track">
                    <span className="bar-fill" style={{ width: `${(v.fixed / v.total) * 100}%` }} />
                  </span>
                  <span className="bar-value">
                    {v.fixed}/{v.total}
                  </span>
                </div>
              ))}
            </div>
          </Panel>
          <Panel title="Scenarios">
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Scenario</th>
                    <th>Fixed</th>
                    <th>Root cause</th>
                    <th>Attempts</th>
                    <th className="hide-sm">Model calls</th>
                    <th className="hide-sm">Seconds</th>
                  </tr>
                </thead>
                <tbody>
                  {d.results.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <code>{r.id}</code>
                      </td>
                      <td className={r.fixed ? "ok" : "bad"}>{r.fixed ? "Yes" : "No"}</td>
                      <td className={r.root_cause_correct ? "ok" : "bad"}>
                        {r.root_cause_correct ? "Correct" : "Missed"}
                      </td>
                      <td>{r.attempts}</td>
                      <td className="hide-sm">{r.llm_calls}</td>
                      <td className="hide-sm">{r.seconds}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </>
      )}
    </div>
  );
}
