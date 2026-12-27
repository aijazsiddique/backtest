import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, inr } from "../api";
import { useApi } from "../hooks";
import { ModeBadge } from "./Home";

export const MODE_HELP: Record<string, string> = {
  paper: "Paper: fills at the live price plus slippage. Nothing is sent to a broker.",
  shadow: "Shadow: like paper, and logs the exact order live mode would send.",
  sandbox: "Upstox sandbox: sends the order to Upstox's test system with your sandbox token. No real money.",
  live: "Live: real orders on your account. Needs arming each day, a daily loss limit and a logged-in broker.",
};

export const DEFAULT_RISK = { max_lots_per_order: 1, max_open_positions: 1, max_orders_per_day: 10, daily_loss_limit: 3000,
  trade_start: "09:20", trade_end: "15:15", product: "intraday", limit_buffer_pct: 1.0, max_price_age_sec: 15, broker_stop_order: false };

export default function Trading() {
  const [sp] = useSearchParams();
  const deps = useApi<any>("/api/deployments", 5000);
  const strategies = useApi<any[]>("/api/strategies");
  const brokers = useApi<any>("/api/brokers");
  const nav = useNavigate();
  const [form, setForm] = useState<any>({ strategy_id: sp.get("strategy") || "", mode: "paper", account_id: "", name: "",
    params: sp.get("params") ? JSON.parse(sp.get("params")!) : {}, risk: { ...DEFAULT_RISK } });
  const [spec, setSpec] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(!!sp.get("strategy"));
  useEffect(() => { if (!form.strategy_id && strategies.data?.length) setForm((f: any) => ({ ...f, strategy_id: String(strategies.data![0].id) })); }, [strategies.data]);
  useEffect(() => {
    if (!form.strategy_id) return;
    api.get(`/api/strategies/${form.strategy_id}`).then((r) => {
      setSpec(r.spec);
      setForm((f: any) => {
        const p: any = {};
        for (const x of r.spec.params || []) p[x.name] = f.params[x.name] ?? x.default;
        return { ...f, params: p, name: f.name || r.name };
      });
    });
  }, [form.strategy_id]);
  const set = (k: string, v: any) => setForm({ ...form, [k]: v });
  const setRisk = (k: string, v: any) => setForm({ ...form, risk: { ...form.risk, [k]: v } });
  const create = async () => {
    setErr(null);
    try {
      const r = await api.post("/api/deployments", { ...form, strategy_id: Number(form.strategy_id), account_id: form.account_id ? Number(form.account_id) : null });
      nav(`/trading/${r.id}`);
    } catch (e: any) { setErr(e.message); }
  };
  const accts = (brokers.data?.accounts || []).filter((a: any) => form.mode !== "sandbox" || a.broker === "upstox");
  return (
    <div className="stack">
      <div className="topbar">
        <div><h1>Paper and live trading</h1><p className="sub">Runs on your server during market hours, using the same strategy code as backtests.</p></div>
        <div className="row">
          {deps.data && !deps.data.worker_alive && <span className="badge red">Worker not running</span>}
          {deps.data?.kill_switch && <span className="badge amber">Kill switch on</span>}
          <button className="primary" onClick={() => setShowNew(!showNew)}>New deployment</button>
        </div>
      </div>
      {showNew && (
        <div className="card stack">
          <h2>New deployment</h2>
          <div className="grid g4">
            <label>Strategy<select value={form.strategy_id} onChange={(e) => set("strategy_id", e.target.value)}>
              {(strategies.data || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
            <label>Name<input value={form.name} onChange={(e) => set("name", e.target.value)} /></label>
            <label>Mode<select value={form.mode} onChange={(e) => set("mode", e.target.value)}>
              <option value="paper">Paper</option><option value="shadow">Shadow (paper + order log)</option>
              <option value="sandbox">Upstox sandbox</option><option value="live">Live</option></select></label>
            <label>Broker account {form.mode === "paper" || form.mode === "shadow" ? "(for live prices)" : ""}<select value={form.account_id} onChange={(e) => set("account_id", e.target.value)}>
              <option value="">{form.mode === "paper" || form.mode === "shadow" ? "Default data account" : "Choose…"}</option>
              {accts.map((a: any) => <option key={a.id} value={a.id}>{a.broker}: {a.label}</option>)}</select></label>
          </div>
          <div className="note">{MODE_HELP[form.mode]}</div>
          {spec?.params?.length > 0 && <div><h3>Parameters</h3><div className="row">{spec.params.map((p: any) => (
            <label key={p.name}>${p.name}<input type="number" step="any" style={{ width: 90 }} value={form.params[p.name] ?? ""}
              onChange={(e) => set("params", { ...form.params, [p.name]: Number(e.target.value) })} /></label>))}</div></div>}
          <RiskForm risk={form.risk} setRisk={setRisk} />
          {err && <div className="alert">{err}</div>}
          <div><button className="primary" onClick={create}>Create (it starts stopped)</button></div>
        </div>)}
      <div className="card">
        {deps.data?.deployments?.length === 0 && <div className="empty">Nothing deployed yet. Paper trade a strategy for a few weeks before going live.</div>}
        {deps.data?.deployments?.length > 0 && (
          <div className="tablescroll"><table><thead><tr><th>Name</th><th>Mode</th><th>Status</th><th>Today</th><th>Position</th><th>Last signal check</th></tr></thead>
            <tbody>{deps.data.deployments.map((d: any) => (
              <tr key={d.id} className="click" onClick={() => nav(`/trading/${d.id}`)}>
                <td>{d.name}</td><td><ModeBadge mode={d.mode} armed={d.armed_today} /></td>
                <td><span className={"badge " + (d.status === "running" ? "green" : "")}>{d.status}</span></td>
                <td className={d.day_pnl >= 0 ? "pos" : "neg"}>{inr(d.day_pnl)}</td>
                <td>{d.open_position ? `${d.open_position.symbol} @ ${d.open_position.entry_price}` : <span className="muted">flat</span>}</td>
                <td className="muted">{d.state?.last_signal?.time?.slice(0, 16) || "–"}</td></tr>))}</tbody></table></div>)}
      </div>
      <p className="muted">Live orders need your VPS address registered as the static IP in each broker's developer settings (see <Link to="/settings">Settings</Link>).</p>
    </div>
  );
}

export function RiskForm({ risk, setRisk }: { risk: any; setRisk: (k: string, v: any) => void }) {
  const n = (k: string, label: string, step = 1) => (
    <label>{label}<input type="number" step={step} value={risk[k]} onChange={(e) => setRisk(k, Number(e.target.value))} /></label>);
  return (
    <div><h3>Safety limits</h3>
      <div className="grid g4">
        {n("max_lots_per_order", "Max lots per order")}
        {n("daily_loss_limit", "Daily loss limit (₹)", 100)}
        {n("max_orders_per_day", "Max orders a day")}
        {n("max_open_positions", "Max open positions")}
        <label>Trading from<input type="time" value={risk.trade_start} onChange={(e) => setRisk("trade_start", e.target.value)} /></label>
        <label>Trading until<input type="time" value={risk.trade_end} onChange={(e) => setRisk("trade_end", e.target.value)} /></label>
        {n("limit_buffer_pct", "Limit price buffer %", 0.1)}
        <label>Product<select value={risk.product} onChange={(e) => setRisk("product", e.target.value)}>
          <option value="intraday">Intraday</option><option value="carry">Carry forward</option></select></label>
      </div>
    </div>
  );
}
