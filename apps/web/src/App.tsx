import { useCallback, useEffect, useState } from "react";
import { LayoutList, Moon, Sun, UserRound, ArrowLeft } from "lucide-react";
import { api, History, Me, Monitor, State } from "./api";
import Chart from "./Chart";

// ---- tiny router (history API) -------------------------------------------------
function useRoute() {
  const [path, setPath] = useState(location.pathname + location.search);
  useEffect(() => {
    const on = () => setPath(location.pathname + location.search);
    addEventListener("popstate", on);
    return () => removeEventListener("popstate", on);
  }, []);
  const go = useCallback((to: string) => { history.pushState({}, "", to); setPath(to); scrollTo(0, 0); }, []);
  return { path, go };
}

const STATE_LABEL: Record<State, string> = {
  UP: "Up", DOWN: "Down", PAUSED: "Paused", UNKNOWN: "Waiting for first check", PENDING_REVIEW: "Being verified",
  REJECTED: "Rejected", SUSPENDED: "Suspended",
};

function ago(iso: string | null) {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return `${Math.round(s)} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

function Lamp({ state }: { state: State }) {
  return <span className={`lamp lamp-${state}`} aria-hidden="true" />;
}

function Status({ m }: { m: Monitor }) {
  return <span className={`status status-${m.state}`}><Lamp state={m.state} />{STATE_LABEL[m.state]}</span>;
}

function useTheme() {
  const [dark, setDark] = useState(() =>
    document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark"
      : !matchMedia("(prefers-color-scheme: light)").matches);
  useEffect(() => { document.documentElement.dataset.theme = dark ? "dark" : "light"; }, [dark]);
  const toggle = () => {
    setDark(!dark);
    try { localStorage.setItem("pw-theme", !dark ? "dark" : "light"); } catch { /* ignore */ }
  };
  return { dark, toggle };
}

function ThemeButton() {
  const { dark, toggle } = useTheme();
  return (
    <button className="nav-item" onClick={toggle} aria-pressed={dark} aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}>
      {dark ? <Sun size={16} strokeWidth={1.5} /> : <Moon size={16} strokeWidth={1.5} />}
      <span>{dark ? "Light theme" : "Dark theme"}</span>
    </button>
  );
}

function Brand({ go }: { go: (p: string) => void }) {
  return (
    <a href="/" className="brand" onClick={e => { e.preventDefault(); go("/"); }}>
      <span className="brand-mark" aria-hidden="true" />PulseWatch
    </a>
  );
}

function Shell({ me, path, go, children }: { me: Me | null; path: string; go: (p: string) => void; children: React.ReactNode }) {
  const on = (p: string) => (p === "/" ? path === "/" || path.startsWith("/monitors") : path.startsWith(p));
  if (!me) {
    return (
      <div className="guest">
        <header className="guest-top"><Brand go={go} /><ThemeButtonInline /></header>
        <main className="guest-main">{children}</main>
      </div>
    );
  }
  const pct = Math.min(100, Math.round((me.monitors_used / me.monitors_limit) * 100));
  return (
    <div className="app">
      <aside className="side">
        <Brand go={go} />
        <nav aria-label="Main">
          <a href="/" className="nav-item" aria-current={on("/") ? "page" : undefined} onClick={e => { e.preventDefault(); go("/"); }}>
            <LayoutList size={16} strokeWidth={1.5} /><span>Sites</span>
          </a>
          <a href="/account" className="nav-item" aria-current={on("/account") ? "page" : undefined} onClick={e => { e.preventDefault(); go("/account"); }}>
            <UserRound size={16} strokeWidth={1.5} /><span>Account</span>
          </a>
        </nav>
        <div className="side-foot">
          <div className="meter" title="Sites used">
            <div className="meter-row"><span>Sites used</span><span className="mono">{me.monitors_used} / {me.monitors_limit}</span></div>
            <div className="meter-bar"><i style={{ width: `${pct}%` }} /></div>
          </div>
          <ThemeButton />
        </div>
      </aside>
      <main className="main">{children}</main>
    </div>
  );
}

function ThemeButtonInline() {
  const { dark, toggle } = useTheme();
  return (
    <button className="icon-btn" onClick={toggle} aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}>
      {dark ? <Sun size={16} strokeWidth={1.5} /> : <Moon size={16} strokeWidth={1.5} />}
    </button>
  );
}

// ---- pages ----------------------------------------------------------------------
const SAMPLE = [
  { name: "Claude status", url: "status.anthropic.com/api/v2/status.json", state: "UP" as State, ms: "218 ms", up: "100%" },
  { name: "Docs site", url: "docs.example.com", state: "UP" as State, ms: "96 ms", up: "99.93%" },
  { name: "Checkout API", url: "api.example.com/health", state: "DOWN" as State, ms: "–", up: "97.2%" },
];

function SignIn() {
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setErr(null); setBusy(true);
    try { setMsg((await api.requestLink(email)).message); }
    catch (x) { setErr((x as Error).message); }
    finally { setBusy(false); }
  }
  return (
    <div className="split">
      <section className="split-text">
        <h1>An email the moment your site goes down</h1>
        <p className="lede">Add up to 20 web addresses. PulseWatch checks each one every minute, emails you when it stops answering,
          and emails you again when it recovers.</p>
        <form onSubmit={submit} className="stack">
          <label htmlFor="email">Gmail address</label>
          <div className="inline">
            <input id="email" type="email" autoComplete="email" required value={email} onChange={e => setEmail(e.target.value)} placeholder="you@gmail.com" />
            <button className="primary" disabled={busy}>{busy ? "Sending" : "Email me a link"}</button>
          </div>
          {err && <p role="alert" className="error">{err}</p>}
          {msg && <p role="status" className="note">{msg}</p>}
        </form>
        <p className="muted small">No password. Gmail addresses only.</p>
      </section>
      <section className="split-visual" aria-label="Example dashboard">
        <div className="board">
          <div className="board-head"><span>Sites</span><span className="mono muted">Example data</span></div>
          <ul>
            {SAMPLE.map(s => (
              <li key={s.name}>
                <Lamp state={s.state} />
                <span className="board-name"><b>{s.name}</b><span className="mono muted">{s.url}</span></span>
                <span className="mono board-num">{s.ms}</span>
                <span className="mono muted board-num">{s.up}</span>
              </li>
            ))}
          </ul>
          <div className="board-strip" aria-hidden="true">
            {Array.from({ length: 48 }, (_, i) => <i key={i} className={i === 33 || i === 34 ? "bad" : i === 12 ? "part" : "ok"} />)}
          </div>
          <div className="board-foot mono muted"><span>24 h</span><span>Alert sent 14:02</span></div>
        </div>
      </section>
    </div>
  );
}

function Confirm({ token, go, onDone }: { token: string; go: (p: string) => void; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function confirm() {
    setBusy(true); setErr(null);
    try { await api.verify(token); onDone(); go("/"); } catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  return (
    <section className="narrow">
      <h1>Finish signing in</h1>
      <p className="lede">Press the button to sign in on this device.</p>
      <button className="primary" onClick={confirm} disabled={busy}>Sign in</button>
      {err && <p role="alert" className="error">{err} <a href="/" onClick={e => { e.preventDefault(); go("/"); }}>Request a new link</a></p>}
    </section>
  );
}

function Stat({ label, value, unit }: { label: string; value: string; unit?: string }) {
  return <div className="stat"><span className="stat-label">{label}</span><span className="stat-value mono">{value}{unit && <small>{unit}</small>}</span></div>;
}

function Dashboard({ go }: { go: (p: string) => void }) {
  const [data, setData] = useState<{ monitors: Monitor[]; used: number; limit: number } | null>(null);
  const [name, setName] = useState(""); const [url, setUrl] = useState("");
  const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.monitors().then(setData).catch(() => undefined), []);
  useEffect(() => { load(); const i = setInterval(load, 15000); return () => clearInterval(i); }, [load]);
  async function add(e: React.FormEvent) {
    e.preventDefault(); setErr(null); setBusy(true);
    try { await api.add(name, url); setName(""); setUrl(""); await load(); }
    catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  if (!data) return <p className="muted">Loading</p>;
  const ms = data.monitors;
  const up = ms.filter(m => m.state === "UP").length;
  const down = ms.filter(m => m.state === "DOWN").length;
  const lat = ms.filter(m => m.state === "UP" && m.last_latency_ms != null).map(m => m.last_latency_ms as number);
  const avg = lat.length ? Math.round(lat.reduce((a, b) => a + b, 0) / lat.length) : null;
  const full = data.used >= data.limit;
  return (
    <>
      <header className="page-head"><h1>Sites</h1></header>
      <div className="stats">
        <Stat label="Up" value={String(up)} unit={` of ${ms.length}`} />
        <Stat label="Down" value={String(down)} />
        <Stat label="Average response" value={avg != null ? String(avg) : "–"} unit={avg != null ? " ms" : undefined} />
      </div>
      {ms.length === 0 ? (
        <div className="empty">
          <p><b>No sites yet.</b> Add an address below. For big services use their status API, for example
            {" "}<span className="mono">https://status.anthropic.com/api/v2/status.json</span>, because the main site may refuse automated requests.</p>
        </div>
      ) : (
        <div className="table" role="list">
          <div className="thead" aria-hidden="true"><span>Status</span><span>Site</span><span className="num">Response</span><span className="num">Uptime 24 h</span><span className="num">Last check</span></div>
          {ms.map(m => (
            <a key={m.id} role="listitem" href={`/monitors/${m.id}`} onClick={e => { e.preventDefault(); go(`/monitors/${m.id}`); }} className="row">
              <Status m={m} />
              <span className="cell-site">
                <span className="site-name">{m.name}</span>
                <span className="mono url">{m.url}</span>
                {(m.state === "DOWN" || m.state === "REJECTED" || m.state === "SUSPENDED") && m.reason &&
                  <span className="reason">{m.reason}{m.state === "DOWN" ? `, since ${new Date(m.since).toLocaleString()}` : ""}</span>}
                {(m.state === "UP" || m.state === "DOWN") && m.last_checked_at && Date.now() - new Date(m.last_checked_at).getTime() > 5 * 60000 &&
                  <span className="reason">Not checked for {ago(m.last_checked_at).replace(" ago", "")}</span>}
              </span>
              <span className="num mono" data-label="Response">{m.last_latency_ms != null && m.state === "UP" ? `${m.last_latency_ms} ms` : "–"}</span>
              <span className="num mono" data-label="Uptime 24 h">{m.uptime_24h != null ? `${m.uptime_24h}%` : "–"}</span>
              <span className="num mono muted" data-label="Last check">{ago(m.last_checked_at)}</span>
            </a>
          ))}
        </div>
      )}
      <form onSubmit={add} className="card add">
        <h2>Add a site</h2>
        <div className="fields">
          <div><label htmlFor="n">Name</label>
            <input id="n" required maxLength={60} value={name} onChange={e => setName(e.target.value)} placeholder="Claude status" /></div>
          <div><label htmlFor="u">Web address</label>
            <input id="u" required type="url" className="mono" value={url} onChange={e => setUrl(e.target.value)} placeholder="https://example.com/" /></div>
          <button className="primary" disabled={busy || full}>{full ? "Limit reached" : busy ? "Adding" : "Add site"}</button>
        </div>
        {err && <p role="alert" className="error">{err}</p>}
        <p className="muted small">New sites are checked against security block-lists first, so they show "Being verified" for a short while.
          "Not flagged" is not a guarantee a site is safe; it only means it is not known to be bad.</p>
      </form>
    </>
  );
}

function Detail({ id, go }: { id: string; go: (p: string) => void }) {
  const [range, setRange] = useState("24h");
  const [h, setH] = useState<History | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => api.history(id, range).then(setH).catch(x => setErr((x as Error).message)), [id, range]);
  useEffect(() => { load(); const i = setInterval(load, 20000); return () => clearInterval(i); }, [load]);
  if (err) return <p role="alert" className="error">{err}</p>;
  if (!h) return <p className="muted">Loading</p>;
  const m = h.monitor;
  return (
    <>
      <a href="/" className="back" onClick={e => { e.preventDefault(); go("/"); }}><ArrowLeft size={16} strokeWidth={1.5} />All sites</a>
      <header className="page-head">
        <div><h1>{m.name}</h1><p className="mono url">{m.url}</p></div>
        <Status m={m} />
      </header>
      {m.reason && <p className="reason">{m.reason}</p>}
      <div className="stats">
        <Stat label={`Uptime, ${range}`} value={h.uptime_pct != null ? `${h.uptime_pct}` : "–"} unit={h.uptime_pct != null ? "%" : undefined} />
        <Stat label="Last response" value={m.last_latency_ms != null ? String(m.last_latency_ms) : "–"} unit={m.last_latency_ms != null ? " ms" : undefined} />
        <Stat label="Last check" value={ago(m.last_checked_at)} />
      </div>
      <section className="card chart-card">
        <div className="chart-head">
          <h2>Response time</h2>
          <div className="seg" role="group" aria-label="Time range">
            {["24h", "7d", "30d"].map(r => <button key={r} aria-pressed={r === range} onClick={() => setRange(r)}>{r}</button>)}
          </div>
        </div>
        <Chart points={h.points} range={range} />
      </section>
      <h2 className="section">Incidents</h2>
      {h.incidents.length === 0 ? <p className="muted">No incidents in this range.</p> : (
        <ul className="incidents">
          {h.incidents.map((i, k) => (
            <li key={k}>
              <span className="mono">{new Date(i.started_at).toLocaleString()}</span>
              <span>{i.cause}</span>
              <span className="mono muted">{i.ended_at ? `${Math.max(1, Math.round((+new Date(i.ended_at) - +new Date(i.started_at)) / 60000))} min` : "ongoing"}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="actions">
        {(m.state === "UP" || m.state === "DOWN" || m.state === "UNKNOWN" || m.state === "PAUSED") &&
          <button onClick={async () => { await api.patch(m.id, { paused: !m.paused }); load(); }}>{m.paused ? "Resume checks" : "Pause checks"}</button>}
        <button className="danger" onClick={async () => {
          if (confirm(`Delete ${m.name} and its history?`)) { await api.remove(m.id); go("/"); }
        }}>Delete site</button>
      </div>
    </>
  );
}

function Account({ me, go, onGone }: { me: Me; go: (p: string) => void; onGone: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <section className="narrow">
      <header className="page-head"><h1>Account</h1></header>
      <div className="card">
        <dl className="kv">
          <div><dt>Signed in as</dt><dd className="mono">{me.email}</dd></div>
          <div><dt>Sites used</dt><dd className="mono">{me.monitors_used} of {me.monitors_limit}</dd></div>
        </dl>
        <div className="actions tight">
          <button onClick={async () => { await api.logout(); onGone(); go("/"); }}>Sign out</button>
        </div>
      </div>
      <h2 className="section">Delete account</h2>
      <p className="muted">Removes your account, every site and all history. This cannot be undone.</p>
      <div className="actions tight">
        <button className="danger" disabled={busy} onClick={async () => {
          if (confirm("Delete your account, all monitors and all history? This cannot be undone.")) {
            setBusy(true); await api.deleteMe(); onGone(); go("/");
          }
        }}>Delete my account and all data</button>
      </div>
    </section>
  );
}

export default function App() {
  const { path, go } = useRoute();
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const refresh = useCallback(() => api.me().then(setMe).catch(() => setMe(null)), []);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { if (me) refresh(); }, [path]); // keep the "sites used" meter current
  const url = new URL(path, location.origin);
  let body: React.ReactNode;
  if (url.pathname === "/signin") body = <Confirm token={url.searchParams.get("token") || ""} go={go} onDone={refresh} />;
  else if (me === undefined) body = <p className="muted">Loading</p>;
  else if (me === null) body = <SignIn />;
  else if (url.pathname === "/account") body = <Account me={me} go={go} onGone={() => setMe(null)} />;
  else if (url.pathname.startsWith("/monitors/")) body = <Detail id={url.pathname.split("/")[2]} go={go} />;
  else body = <Dashboard go={go} />;
  return <Shell me={url.pathname === "/signin" ? null : (me ?? null)} path={url.pathname} go={go}>{body}</Shell>;
}
