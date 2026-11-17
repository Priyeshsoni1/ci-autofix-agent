import { createContext, useContext, useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import {
  Bot,
  ChevronDown,
  ChevronRight,
  FlaskConical,
  GitPullRequest,
  KeyRound,
  LayoutGrid,
  Menu,
  Plus,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Waypoints,
  X,
} from "lucide-react";
import { api, getApiKey, setApiKey } from "./lib/api";
import { usePolling } from "./lib/hooks";
import Dashboard from "./pages/Dashboard";
import NewIncident from "./pages/NewIncident";
import IncidentPage from "./pages/IncidentPage";
import AgentRuns from "./pages/AgentRuns";
import PullRequests from "./pages/PullRequests";
import Providers from "./pages/Providers";
import Evaluations from "./pages/Evaluations";
import Settings from "./pages/Settings";
const Ctx = createContext({ setCrumb: () => {}, refreshTick: 0 });
export const useShell = () => useContext(Ctx);

const SECTION = {
  "": "Incidents",
  incidents: "Incidents",
  new: "New incident",
  runs: "Agent runs",
  pulls: "Pull requests",
  evaluations: "Evaluations",
  providers: "Model routing",
  settings: "Settings",
};

export function BrandMark({ size = 34 }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }} aria-hidden>
      <svg viewBox="0 0 24 24" width={size * 0.5} height={size * 0.5}>
        <path
          d="M5 12.5l4.5 4.5L19 7.5"
          fill="none"
          stroke="#fff"
          strokeWidth="2.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

function Unlock({ onDone }) {
  const [key, setKey] = useState("");
  const [err, setErr] = useState("");
  return (
    <div className="unlock">
      <form
        className="unlock-box"
        onSubmit={async (e) => {
          e.preventDefault();
          setApiKey(key.trim());
          try {
            await api.stats();
            onDone();
          } catch {
            setErr("That key was not accepted. Check APP_API_KEY in your deployment settings.");
          }
        }}
      >
        <BrandMark size={44} />
        <h1>Sign in to CI AutoFix Agent</h1>
        <p className="muted">
          Enter the API key configured as <code>APP_API_KEY</code> on the server. It is stored in this browser only.
        </p>
        <label className="field">
          <span>
            <KeyRound size={13} /> API key
          </span>
          <input
            type="password"
            autoFocus
            value={key}
            onChange={(e) => setKey(e.target.value)}
            autoComplete="current-password"
          />
        </label>
        {err && (
          <p className="form-error" role="alert">
            {err}
          </p>
        )}
        <button className="btn btn-primary" disabled={!key.trim()}>
          Unlock workspace
        </button>
      </form>
    </div>
  );
}

export default function App() {
  const [locked, setLocked] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [crumb, setCrumb] = useState(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const loc = useLocation();
  const navigate = useNavigate();
  const health = usePolling(api.health, 30000);
  const counts = usePolling(api.stats, 10000);
  const prs = counts.data?.awaiting_approval ?? 0;

  useEffect(() => {
    setNavOpen(false);
    setCrumb(null);
  }, [loc.pathname]);
  useEffect(() => {
    const onUnauth = () => setLocked(true);
    window.addEventListener("autofix:unauthorized", onUnauth);
    api
      .health()
      .then((h) => {
        if (h.auth_required && !getApiKey()) setLocked(true);
      })
      .catch(() => {});
    return () => window.removeEventListener("autofix:unauthorized", onUnauth);
  }, []);

  if (locked)
    return (
      <Unlock
        onDone={() => {
          setLocked(false);
          window.location.reload();
        }}
      />
    );

  const section = SECTION[loc.pathname.split("/")[1] ?? ""] ?? "Incidents";
  const operational = health.data?.status === "ok";
  const open = counts.data?.active ?? 0;

  const nav = [
    { to: "/", label: "Incidents", icon: LayoutGrid, end: true, badge: open || undefined, alsoActive: "/incidents" },
    { to: "/runs", label: "Agent runs", icon: Bot },
    { to: "/pulls", label: "Pull requests", icon: GitPullRequest, badge: prs || undefined },
    { to: "/evaluations", label: "Evaluations", icon: FlaskConical },
  ];
  const navSecondary = [
    { to: "/providers", label: "Model routing", icon: Waypoints },
    { to: "/settings", label: "Settings", icon: Settings2 },
  ];

  return (
    <Ctx.Provider value={{ setCrumb, refreshTick }}>
      <div className="shell">
        <aside className={`sidebar ${navOpen ? "open" : ""}`}>
          <div className="brand">
            <BrandMark />
            <div>
              <strong>ci-autofix</strong>
              <span>Failure autofix agent</span>
            </div>
            <button className="nav-close" onClick={() => setNavOpen(false)} aria-label="Close menu">
              <X size={18} />
            </button>
          </div>

          <div className="workspace-chip">
            <span className="ws-dot" aria-hidden />
            <span>Workspace</span>
            <ChevronDown size={14} aria-hidden />
          </div>

          <nav aria-label="Main" className="nav">
            {nav.map(({ to, label, icon: Icon, end, badge, alsoActive }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `nav-link ${isActive || (alsoActive && loc.pathname.startsWith(alsoActive)) ? "active" : ""}`
                }
              >
                <Icon size={16} aria-hidden /> <span>{label}</span>
                {badge !== undefined && <span className="nav-badge">{badge}</span>}
              </NavLink>
            ))}
            <span className="nav-sep" />
            {navSecondary.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
                <Icon size={16} aria-hidden /> <span>{label}</span>
              </NavLink>
            ))}
          </nav>

          <div className="safety-card">
            <ShieldCheck size={16} aria-hidden />
            <div>
              <strong>Human approval enabled</strong>
              <span>No automatic merges</span>
            </div>
          </div>
        </aside>

        <div className="main">
          <header className="topbar">
            <button className="btn btn-icon menu-btn" onClick={() => setNavOpen(true)} aria-label="Open menu">
              <Menu size={18} />
            </button>
            <nav className="crumbs" aria-label="Breadcrumb">
              <Link to="/">Workspace</Link>
              <ChevronRight size={13} aria-hidden />
              {crumb ? (
                <Link to={loc.pathname.startsWith("/incidents") ? "/" : loc.pathname}>{section}</Link>
              ) : (
                <span className="crumb-current">{section}</span>
              )}
              {crumb && (
                <>
                  <ChevronRight size={13} aria-hidden />
                  <span className="crumb-current">{crumb}</span>
                </>
              )}
            </nav>
            <div className="topbar-right">
              <span className={`sys ${operational ? "ok" : "warn"}`}>
                <span className="sys-dot" aria-hidden />
                {operational ? "System operational" : health.data ? "Degraded" : "Connecting"}
              </span>
              <button
                className="btn btn-icon"
                aria-label="Refresh"
                onClick={() => {
                  setRefreshTick((t) => t + 1);
                  counts.reload();
                  health.reload();
                }}
              >
                <RefreshCw size={15} />
              </button>
              <button className="btn btn-primary btn-sm" onClick={() => navigate("/new")}>
                <Plus size={15} /> New incident
              </button>
            </div>
          </header>
          <main id="content">
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/incidents" element={<Dashboard />} />
              <Route path="/incidents/:id" element={<IncidentPage />} />
              <Route path="/new" element={<NewIncident />} />
              <Route path="/runs" element={<AgentRuns />} />
              <Route path="/pulls" element={<PullRequests />} />
              <Route path="/providers" element={<Providers />} />
              <Route path="/evaluations" element={<Evaluations />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="*" element={<p className="muted">Page not found.</p>} />
            </Routes>
          </main>
        </div>
      </div>
    </Ctx.Provider>
  );
}
