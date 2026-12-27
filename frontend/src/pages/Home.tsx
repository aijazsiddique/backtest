import { Link } from "react-router-dom";
import { inr, when } from "../api";
import { useApi } from "../hooks";

export default function Home() {
  const cov = useApi<any[]>("/api/data/coverage");
  const deps = useApi<any>("/api/deployments", 8000);
  const runs = useApi<any[]>("/api/jobs?limit=8", 8000);
  const health = useApi<any>("/api/health", 15000);
  const brokers = useApi<any>("/api/brokers");
  const noData = cov.data && cov.data.every((c) => !c.index);
  const noBroker = brokers.data && brokers.data.accounts.length === 0;
  const running = (deps.data?.deployments || []).filter((d: any) => d.status === "running");
  return (
    <div className="stack">
      <div className="topbar">
        <div><h1>Overview</h1><p className="sub">Build, test and run single-leg Nifty and Sensex option strategies.</p></div>
        <div className="row">
          {health.data && !health.data.worker_alive && <span className="badge red">Worker not running</span>}
          {health.data?.worker_alive && <span className="badge green">Worker running</span>}
          {deps.data?.kill_switch && <span className="badge amber">Kill switch on</span>}
        </div>
      </div>
      {(noData || noBroker) && (
        <div className="card stack">
          <h2>Getting started</h2>
          <ol style={{ margin: 0, paddingLeft: 18, lineHeight: 1.8 }}>
            <li className={noBroker ? "" : "muted"}>Add your Upstox and Angel One accounts in <Link to="/settings">Settings</Link> and log in.</li>
            <li className={noData ? "" : "muted"}>Download history on <Link to="/data">Market data</Link> (or make demo data to look around).</li>
            <li>Build a strategy in <Link to="/strategies">Strategies</Link> and run a backtest.</li>
            <li>Optimize it, check the out-of-sample numbers, then paper trade it before going live.</li>
          </ol>
        </div>
      )}
      <div className="grid g2">
        <div className="card">
          <div className="row spread"><h2>Running now</h2><Link to="/trading">All strategies</Link></div>
          {running.length === 0 ? <div className="muted">Nothing is running.</div> : (
            <div className="tablescroll"><table><thead><tr><th>Name</th><th>Mode</th><th>Today</th><th>Position</th></tr></thead><tbody>
              {running.map((d: any) => (
                <tr key={d.id}><td><Link to={`/trading/${d.id}`}>{d.name}</Link></td>
                  <td><ModeBadge mode={d.mode} armed={d.armed_today} /></td>
                  <td className={d.day_pnl >= 0 ? "pos" : "neg"}>{inr(d.day_pnl)}</td>
                  <td>{d.open_position ? d.open_position.symbol : <span className="muted">flat</span>}</td></tr>
              ))}</tbody></table></div>)}
        </div>
        <div className="card">
          <div className="row spread"><h2>Data on hand</h2><Link to="/data">Manage</Link></div>
          <div className="tablescroll"><table><thead><tr><th></th><th>Index</th><th>Futures</th><th>Option expiries</th></tr></thead><tbody>
            {(cov.data || []).map((c) => (
              <tr key={c.underlying}><td>{c.underlying}</td>
                <td>{c.index ? `${c.index.from.slice(0, 10)} → ${c.index.to.slice(0, 10)}` : <span className="muted">none</span>}</td>
                <td>{c.fut ? `${c.fut.months} months` : <span className="muted">none</span>}</td>
                <td>{c.options.expiries_with_data || <span className="muted">none</span>}</td></tr>
            ))}</tbody></table></div>
        </div>
      </div>
      <div className="card">
        <div className="row spread"><h2>Recent runs</h2><Link to="/runs">All runs</Link></div>
        <RunsTable rows={runs.data || []} />
      </div>
    </div>
  );
}

export function ModeBadge({ mode, armed }: { mode: string; armed?: boolean }) {
  const cls = mode === "live" ? (armed ? "red" : "amber") : mode === "paper" ? "blue" : "";
  return <span className={"badge " + cls}>{mode}{mode === "live" ? (armed ? ", armed" : ", not armed") : ""}</span>;
}

export function StatusBadge({ s }: { s: string }) {
  const cls = s === "done" ? "green" : s === "error" ? "red" : s === "running" || s === "queued" ? "blue" : "";
  return <span className={"badge " + cls}>{s}</span>;
}

export function RunsTable({ rows }: { rows: any[] }) {
  if (!rows.length) return <div className="muted">No runs yet.</div>;
  return (
    <div className="tablescroll"><table><thead><tr><th>#</th><th>Run</th><th>Status</th><th>Net P&amp;L</th><th>Trades</th><th>Win %</th><th>Started</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.id}><td>{r.id}</td>
          <td><Link to={`/runs/${r.id}`}>{r.title || r.kind}</Link></td>
          <td><StatusBadge s={r.status} />{r.status === "running" && r.total ? <span className="muted"> {r.progress}/{r.total}</span> : null}</td>
          <td className={(r.metrics?.net_pnl ?? 0) >= 0 ? "pos" : "neg"}>{r.metrics ? inr(r.metrics.net_pnl) : ""}</td>
          <td>{r.metrics?.trades ?? ""}</td><td>{r.metrics ? r.metrics.win_rate + "%" : ""}</td>
          <td className="muted">{when(r.created)}</td></tr>
      ))}</tbody></table></div>
  );
}
