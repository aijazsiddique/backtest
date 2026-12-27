import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, inr, num } from "../api";
import { BarsChart, CandleChart, EquityChart } from "../components/Charts";
import { useJob } from "../hooks";
import { StatusBadge } from "./Home";

export default function RunView() {
  const { id } = useParams();
  const job = useJob(Number(id));
  const nav = useNavigate();
  if (!job) return <div className="empty">Loading…</div>;
  const running = job.status === "queued" || job.status === "running";
  return (
    <div className="stack">
      <div className="topbar">
        <div><h1>{job.title || job.kind}</h1><p className="sub"><StatusBadge s={job.status} /> {job.message}</p></div>
        <div className="row">
          {running && <button onClick={() => api.post(`/api/jobs/${id}/cancel`)}>Stop</button>}
          {!running && <button className="ghost" onClick={async () => { await api.del(`/api/jobs/${id}`); nav("/runs"); }}>Delete run</button>}
        </div>
      </div>
      {running && <div className="card"><div className="progress"><div style={{ width: `${job.total ? (100 * job.progress) / job.total : 5}%` }} /></div>
        <p className="muted">{job.total ? `${job.progress} of ${job.total}` : "Starting…"}</p></div>}
      {job.status === "error" && <div className="alert">{job.error}</div>}
      {job.result && job.kind === "backtest" && <Backtest r={job.result} job={job} />}
      {job.result && job.kind === "optimize" && <Optimize r={job.result} job={job} />}
      {job.result && job.kind === "walkforward" && <WalkForward r={job.result} />}
      {job.result && (job.kind === "download" || job.kind === "download_recent" || job.kind === "demo_data") &&
        <div className="card"><pre className="mono">{JSON.stringify(job.result, null, 2)}</pre></div>}
    </div>
  );
}

export function Metrics({ m }: { m: any }) {
  const cells: [string, string, boolean?][] = [
    ["Net P&L", inr(m.net_pnl), m.net_pnl >= 0], ["Trades", String(m.trades)], ["Win rate", `${m.win_rate}%`],
    ["Profit factor", num(m.profit_factor)], ["Expectancy", inr(m.expectancy)], ["Max drawdown", `${inr(m.max_drawdown)} (${m.max_drawdown_pct}%)`, false],
    ["Sharpe (daily)", num(m.sharpe)], ["Calmar", num(m.calmar)], ["Avg win / loss", `${inr(m.avg_win)} / ${inr(m.avg_loss)}`],
    ["Costs paid", inr(m.costs)], ["Longest losing run", String(m.max_consec_losses)], ["Avg hold", `${m.avg_hold_minutes} min`],
  ];
  return <div className="grid g6">{cells.map(([k, v, good]) => (
    <div className="stat" key={k}><div className="k">{k}</div><div className={"v " + (good === true ? "pos" : good === false && k === "Net P&L" ? "neg" : "")}>{v}</div></div>))}</div>;
}

function Backtest({ r, job }: { r: any; job: any }) {
  const [sel, setSel] = useState<any>(null);
  const nav = useNavigate();
  const m = r.metrics;
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  return (
    <div className="stack">
      {m.trades === 0 && <div className="note">No trades. {Object.keys(r.skipped || {}).length ? `Signals were skipped: ${Object.entries(r.skipped).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", ")}.` : ""} Signals found: {r.signals.long} bullish, {r.signals.short} bearish.</div>}
      {r.skipped && Object.keys(r.skipped).length > 0 && m.trades > 0 && <div className="note">Some signals had no trade: {Object.entries(r.skipped).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", ")}. Usually this means option data is missing for those days.</div>}
      <Metrics m={m} />
      <div className="row"><span className="muted">Parameters: {Object.entries(r.params || {}).map(([k, v]) => `$${k}=${v}`).join("  ") || "none"}</span>
        {job.strategy_id && <button className="small" onClick={() => nav(`/trading?strategy=${job.strategy_id}&params=${encodeURIComponent(JSON.stringify(r.params || {}))}`)}>Paper trade with these</button>}</div>
      <div className="grid g2">
        <div className="card"><h2>Equity (net of costs)</h2>{r.breakdowns?.equity?.length ? <EquityChart points={r.breakdowns.equity} /> : null}</div>
        <div className="card"><h2>By month</h2>{r.breakdowns?.monthly?.length ? <BarsChart rows={r.breakdowns.monthly.map((x: any) => ({ label: x.month, value: x.pnl }))} /> : null}</div>
      </div>
      <div className="grid g2">
        <div className="card"><h2>By weekday</h2><div className="tablescroll"><table><thead><tr><th>Day</th><th>P&amp;L</th><th>Trades</th><th>Win %</th></tr></thead><tbody>
          {(r.breakdowns?.weekday || []).map((w: any) => <tr key={w.weekday}><td>{days[w.weekday]}</td><td className={w.pnl >= 0 ? "pos" : "neg"}>{inr(w.pnl)}</td><td>{w.trades}</td><td>{w.win_rate}</td></tr>)}</tbody></table></div></div>
        <div className="card"><h2>By entry hour</h2><div className="tablescroll"><table><thead><tr><th>Hour</th><th>P&amp;L</th><th>Trades</th></tr></thead><tbody>
          {(r.breakdowns?.hour || []).map((w: any) => <tr key={w.hour}><td>{w.hour}:00</td><td className={w.pnl >= 0 ? "pos" : "neg"}>{inr(w.pnl)}</td><td>{w.trades}</td></tr>)}</tbody></table></div></div>
      </div>
      {sel && <TradeChart t={sel} spec={job.params.strategy} onClose={() => setSel(null)} />}
      <div className="card"><h2>Trades <span className="muted" style={{ fontWeight: 400 }}>(click one to see it on the chart)</span></h2>
        <TradesTable trades={r.trades} onPick={setSel} /></div>
    </div>
  );
}

export function TradesTable({ trades, onPick }: { trades: any[]; onPick?: (t: any) => void }) {
  return (
    <div className="tablewrap"><table><thead><tr><th>#</th><th>Signal</th><th>Contract</th><th>Entry</th><th>Price</th><th>Exit</th><th>Price</th>
      <th>Qty</th><th>Why out</th><th>Gross</th><th>Costs</th><th>Net</th></tr></thead>
      <tbody>{trades.map((t) => (
        <tr key={t.n} className={onPick ? "click" : ""} onClick={() => onPick?.(t)}>
          <td>{t.n}</td><td className={t.direction === "long" ? "pos" : "neg"}>{t.direction === "long" ? "Bull" : "Bear"}</td>
          <td>{t.side === "sell" ? "Sell " : ""}{t.symbol}</td><td>{t.entry_time.slice(0, 16)}</td><td>{num(t.entry_price)}</td>
          <td>{t.exit_time.slice(11, 16)}</td><td>{num(t.exit_price)}</td><td>{t.qty}</td><td className="muted">{t.exit_reason.replaceAll("_", " ")}</td>
          <td>{inr(t.gross_pnl)}</td><td className="muted">{inr(t.costs)}</td><td className={t.net_pnl >= 0 ? "pos" : "neg"}>{inr(t.net_pnl)}</td></tr>))}</tbody></table></div>
  );
}

function TradeChart({ t, spec, onClose }: { t: any; spec: any; onClose: () => void }) {
  const [idx, setIdx] = useState<any[] | null>(null);
  const [opt, setOpt] = useState<any[] | null>(null);
  const day = t.entry_time.slice(0, 10);
  useEffect(() => {
    api.get(`/api/data/candles?underlying=${spec.underlying}&start=${day}&end=${day}&tf=${spec.timeframe}`).then(setIdx);
    api.get(`/api/data/option?underlying=${spec.underlying}&expiry=${t.expiry}&strike=${t.strike}&opt_type=${t.opt_type}&day=${day}`).then(setOpt);
  }, [t]);
  const markers = useMemo(() => [
    { time: t.entry_time, position: "belowBar", color: "#1B1F1D", shape: "arrowUp", text: `in ${t.entry_price}` },
    { time: t.exit_time, position: "aboveBar", color: t.net_pnl >= 0 ? "#1B7046" : "#B3362C", shape: "arrowDown", text: `out ${t.exit_price}` },
  ] as any, [t]);
  const sig = useMemo(() => [{ time: t.signal_time, position: t.direction === "long" ? "belowBar" : "aboveBar", color: "#C07F0C", shape: "circle", text: "signal" }] as any, [t]);
  return (
    <div className="card stack">
      <div className="row spread"><h2>Trade {t.n}: {t.symbol} on {day}</h2><button className="small" onClick={onClose}>Close</button></div>
      <div className="grid g2">
        <div><h3>{spec.underlying} {spec.timeframe} min</h3>{idx && <CandleChart candles={idx} markers={sig} small />}</div>
        <div><h3>{t.symbol} 1 min</h3>{opt && <CandleChart candles={opt} markers={markers} small />}</div>
      </div>
    </div>
  );
}

function Optimize({ r, job }: { r: any; job: any }) {
  const nav = useNavigate();
  const names: string[] = r.param_names;
  const [px, setPx] = useState(names[0]);
  const [py, setPy] = useState(names[1] || names[0]);
  const heat = useMemo(() => {
    const xs = [...new Set(r.all.map((a: any) => a.params[px]))].sort((a: any, b: any) => a - b) as number[];
    const ys = [...new Set(r.all.map((a: any) => a.params[py]))].sort((a: any, b: any) => a - b) as number[];
    const cell: Record<string, number> = {};
    for (const a of r.all) {
      const k = `${a.params[px]}|${a.params[py]}`;
      if (a.score !== null) cell[k] = Math.max(cell[k] ?? -Infinity, a.score);
    }
    const vals = Object.values(cell);
    return { xs, ys, cell, lo: Math.min(...vals), hi: Math.max(...vals) };
  }, [r, px, py]);
  const color = (v?: number) => {
    if (v === undefined || !Number.isFinite(v)) return "transparent";
    const m = Math.max(Math.abs(heat.lo), Math.abs(heat.hi)) || 1;
    const a = 0.08 + 0.45 * Math.min(1, Math.abs(v) / m);
    return v >= 0 ? `rgba(27, 112, 70, ${a})` : `rgba(179, 54, 44, ${a})`;
  };
  return (
    <div className="stack">
      <div className="note">Optimized on {r.periods.train[0]} to {r.periods.train[1]}{r.periods.test ? `; checked on ${r.periods.test[0]} to ${r.periods.test[1]}, days the search never saw` : ""}. {r.evaluated} runs. Prefer results that hold up out of sample and sit in a broad green area of the map, not a single bright cell.</div>
      <div className="card"><h2>Best results</h2><div className="tablewrap"><table>
        <thead><tr><th>Parameters</th><th>Trades</th><th>Net P&amp;L</th><th>PF</th><th>Win %</th><th>Max DD</th>
          {r.periods.test && <><th>Test trades</th><th>Test net</th><th>Test PF</th><th>Test DD</th></>}<th></th></tr></thead>
        <tbody>{r.top.map((t: any, i: number) => (
          <tr key={i}><td className="mono">{Object.entries(t.params).map(([k, v]) => `${k}=${v}`).join(" ")}</td>
            <td>{t.train.trades}</td><td className={t.train.net_pnl >= 0 ? "pos" : "neg"}>{inr(t.train.net_pnl)}</td><td>{num(t.train.profit_factor)}</td><td>{t.train.win_rate}</td><td>{inr(t.train.max_drawdown)}</td>
            {t.test && <><td>{t.test.trades}</td><td className={t.test.net_pnl >= 0 ? "pos" : "neg"}>{inr(t.test.net_pnl)}</td><td>{num(t.test.profit_factor)}</td><td>{inr(t.test.max_drawdown)}</td></>}
            <td className="row">
              <button className="small" onClick={async () => {
                const p = job.params;
                const res = await api.post("/api/runs/backtest", { strategy_id: job.strategy_id, spec: p.strategy, start: p.start, end: p.end, params: t.params, capital: p.capital });
                nav(`/runs/${res.job_id}`);
              }}>Full backtest</button>
              {job.strategy_id && <button className="small" onClick={() => nav(`/trading?strategy=${job.strategy_id}&params=${encodeURIComponent(JSON.stringify(t.params))}`)}>Paper trade</button>}
            </td></tr>))}</tbody></table></div></div>
      {names.length >= 1 && (
        <div className="card stack"><div className="row spread"><h2>Parameter map ({(job.params.objective || "net_pnl").replaceAll("_", " ")}, best per cell)</h2>
          <div className="row"><select value={px} onChange={(e) => setPx(e.target.value)}>{names.map((n) => <option key={n}>{n}</option>)}</select>
            <span className="muted">×</span><select value={py} onChange={(e) => setPy(e.target.value)}>{names.map((n) => <option key={n}>{n}</option>)}</select></div></div>
          <div className="tablewrap"><table className="heat"><thead><tr><th>{py} \ {px}</th>{heat.xs.map((x) => <th key={x}>{x}</th>)}</tr></thead>
            <tbody>{heat.ys.map((y) => <tr key={y}><th>{y}</th>{heat.xs.map((x) => {
              const v = heat.cell[`${x}|${y}`];
              return <td key={x} style={{ background: color(v) }}>{v === undefined ? "" : Math.abs(v) > 1000 ? Math.round(v / 1000) + "k" : num(v, 1)}</td>;
            })}</tr>)}</tbody></table></div></div>)}
    </div>
  );
}

function WalkForward({ r }: { r: any }) {
  return (
    <div className="stack">
      <div className="note">Each window optimizes on its training days, then trades the next days with those parameters. The combined result below uses only those unseen test days.</div>
      <Metrics m={r.metrics} />
      <div className="card"><h2>Equity across test windows</h2>{r.breakdowns?.equity?.length ? <EquityChart points={r.breakdowns.equity} /> : <div className="muted">No trades.</div>}</div>
      <div className="card"><h2>Windows</h2><div className="tablescroll"><table><thead><tr><th>#</th><th>Optimized on</th><th>Tested on</th><th>Chosen parameters</th><th>Train net</th><th>Test trades</th><th>Test net</th></tr></thead>
        <tbody>{r.windows.map((w: any) => <tr key={w.window}><td>{w.window}</td><td>{w.train.join(" → ")}</td><td>{w.test.join(" → ")}</td>
          <td className="mono">{Object.entries(w.params).map(([k, v]) => `${k}=${v}`).join(" ")}</td>
          <td>{w.train_metrics ? inr(w.train_metrics.net_pnl) : "–"}</td><td>{w.test_metrics.trades}</td>
          <td className={w.test_metrics.net_pnl >= 0 ? "pos" : "neg"}>{inr(w.test_metrics.net_pnl)}</td></tr>)}</tbody></table></div></div>
      <div className="card"><h2>Test-window trades</h2><TradesTable trades={r.trades} /></div>
    </div>
  );
}
