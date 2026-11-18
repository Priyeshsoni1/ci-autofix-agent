import { Link } from "react-router-dom";
import { ExternalLink, GitMerge, GitPullRequest, GitPullRequestDraft } from "lucide-react";
import { api } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { incNo, timeAgo } from "../lib/format";
import { Empty, Eyebrow, Panel } from "../components/ui";
import { useShell } from "../App";

function Row({ r, kind }) {
  const Icon = kind === "open" ? GitPullRequest : kind === "pending" ? GitPullRequestDraft : GitMerge;
  return (
    <li className={`pr-row pr-${kind}`}>
      <Icon size={17} aria-hidden className="pr-icon" />
      <div className="pr-main">
        <Link to={`/incidents/${r.id}`} className="pr-title">
          {r.root_cause ? `fix: ${r.root_cause}` : r.title}
        </Link>
        <span className="inc-meta">
          <span>{incNo(r.number)}</span>
          <span>{r.repo ?? "manual upload"}</span>
          <span>{timeAgo(r.updated_at)}</span>
        </span>
      </div>
      {kind === "open" && r.pr_url && (
        <a className="btn btn-secondary btn-sm" href={r.pr_url} target="_blank" rel="noreferrer">
          #{r.pr_number} <ExternalLink size={13} />
        </a>
      )}
      {kind === "pending" && (
        <Link to={`/incidents/${r.id}`} className="btn btn-primary btn-sm">
          Review fix
        </Link>
      )}
      {kind === "local" && <span className="tag">patch approved</span>}
    </li>
  );
}

export default function PullRequests() {
  const { refreshTick } = useShell();
  const all = usePolling(() => api.list({}), 8000, [refreshTick]);
  const rows = all.data ?? [];
  const pending = rows.filter((r) => r.status === "awaiting_approval");
  const opened = rows.filter((r) => r.pr_url);
  const local = rows.filter((r) => r.status === "completed" && !r.pr_url);

  return (
    <div className="page">
      <header className="page-head">
        <Eyebrow live={false}>Pull requests</Eyebrow>
        <h1>Fixes, from proposal to pull request</h1>
        <p className="hero-sub">
          Nothing reaches GitHub without a person approving it, and nothing is ever merged automatically.
        </p>
      </header>
      <Panel
        title="Waiting for your approval"
        subtitle={`${pending.length} fix${pending.length === 1 ? "" : "es"} tested and ready for review`}
      >
        {pending.length ? (
          <ul className="pr-list">
            {pending.map((r) => (
              <Row key={r.id} r={r} kind="pending" />
            ))}
          </ul>
        ) : (
          <Empty title="Approval queue is empty">Tested fixes show up here for review.</Empty>
        )}
      </Panel>
      <Panel title="Opened on GitHub" subtitle="Branches named autofix/incident-…">
        {opened.length ? (
          <ul className="pr-list">
            {opened.map((r) => (
              <Row key={r.id} r={r} kind="open" />
            ))}
          </ul>
        ) : (
          <p className="muted small">No pull requests opened yet.</p>
        )}
      </Panel>
      {local.length > 0 && (
        <Panel
          title="Approved patches without a repository"
          subtitle="Manual uploads: download the .patch from the incident"
        >
          <ul className="pr-list">
            {local.map((r) => (
              <Row key={r.id} r={r} kind="local" />
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}
