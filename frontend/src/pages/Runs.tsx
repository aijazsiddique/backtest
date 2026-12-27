import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, isoDay } from "../api";
import { useApi } from "../hooks";
import { RunsTable } from "./Home";

export default function Runs() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const strategies = useApi<any[]>("/api/strategies");
  const runs = useApi<any[]>("/api/jobs?limit=60", 4000);
  const cat = useApi<any>("/api/catalog");
  const [sid, setSid] = useState<string>(sp.get("strategy") || "");
  const [spec, setSpec] = useState<any>(null);
  const [kind, setKind] = useState("backtest");
  const [form, setForm] = useState<any>({
    start: isoDay(new Date(Date.now() - 180 * 86400000)), end: isoDay(new Date()), capital: 100000,
    method: "grid", n_trials: 100, objective: "net_pnl", min_trades: 20, train_fraction: 0.7, train_days: 60, test_days: 20,
  });
  const [space, setSpace] = useState<Record<string, any>>({});
  const [params, setParams] = useState<Record<string, number>>({});
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!sid && strategies.data?.length) setSid(String(strategies.data[0].id));
  }, [strategies.data]);
  useEffect(() => {
    if (!sid) return;
    api.get(`/api/strategies/${sid}`).then((r) => {
      setSpec(r.spec);
      const sp: any = {}, pv: any = {};
      for (const p of r.spec.params || []) {
        sp[p.name] = { on: p.min != null && p.max != null, min: p.min ?? p.default, max: p.max ?? p.default, step: p.step ?? 1 };
        pv[p.name] = p.default;
      }
      setSpace(sp); setParams(pv);
    });
  }, [sid]);
  const set = (k: string, v: any) => setForm({ ...form, [k]: v });
  const combos = Object.values(space).filter((s: any) => s.on).reduce((n: number, s: any) => n * (Math.floor((s.max - s.min) / (s.step || 1)) + 1), 1);

  const go = async () => {
    setErr(null);
    const body: any = { strategy_id: Number(sid), ...form, params };
    if (kind !== "backtest") {
      body.space = Object.fromEntries(Object.entries(space).filter(([, s]: any) => s.on).map(([k, s]: any) => [k, { min: s.min, max: s.max, step: s.step }]));
    }
    try { const r = await api.post(`/api/runs/${kind}`, body); nav(`/runs/${r.job_id}`); }
    catch (e: any) { setErr(e.message); }
  };

  return (
    <div className="stack">
      <div className="topbar"><div><h1>Backtests and optimizer</h1><p className="sub">Runs happen on your server; you can leave the page.</p></div></div>
      <div className="card stack">
        <div className="tabs">{[["backtest", "Backtest"], ["optimize", "Optimize"], ["walkforward", "Walk-forward"]].map(([k, l]) =>
          <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>)}</div>
        <div className="grid g4">
          <label>Strategy<select value={sid} onChange={(e) => setSid(e.target.value)}>
            {(strategies.data || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          <label>From<input type="date" value={form.start} onChange={(e) => set("start", e.target.value)} /></label>
          <label>To<input type="date" value={form.end} onChange={(e) => set("end", e.target.value)} /></label>
          <label>Capital (₹, for % and drawdown)<input type="number" value={form.capital} onChange={(e) => set("capital", Number(e.target.value))} /></label>
        </div>
        {kind === "backtest" && spec?.params?.length > 0 && (
          <div><h3>Parameter values</h3><div className="row">{spec.params.map((p: any) => (
            <label key={p.name}>${p.name}<input type="number" step="any" style={{ width: 90 }} value={params[p.name] ?? ""}
              onChange={(e) => setParams({ ...params, [p.name]: Number(e.target.value) })} /></label>))}</div></div>)}
        {kind !== "backtest" && (
          <>
            <div><h3>Search ranges</h3>
              {!spec?.params?.length && <div className="note">This strategy has no parameters yet. Add them in the builder's Parameters tab.</div>}
              <div className="tablescroll"><table><tbody>{Object.entries(space).map(([k, s]: any) => (
                <tr key={k}><td><label className="check"><input type="checkbox" checked={s.on} onChange={(e) => setSpace({ ...space, [k]: { ...s, on: e.target.checked } })} />${k}</label></td>
                  {["min", "max", "step"].map((f) => <td key={f}><label>{f}<input type="number" step="any" style={{ width: 90 }} value={s[f]}
                    onChange={(e) => setSpace({ ...space, [k]: { ...s, [f]: Number(e.target.value) } })} /></label></td>)}</tr>))}</tbody></table></div>
            </div>
            <div className="grid g4">
              <label>Search<select value={form.method} onChange={(e) => set("method", e.target.value)}>
                <option value="grid">Every combination (grid)</option><option value="optuna">Smart search (Optuna)</option></select></label>
              {form.method === "optuna" && <label>Runs<input type="number" value={form.n_trials} onChange={(e) => set("n_trials", Number(e.target.value))} /></label>}
              <label>Goal<select value={form.objective} onChange={(e) => set("objective", e.target.value)}>
                {Object.entries(cat.data?.objectives || {}).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
              <label>Minimum trades<input type="number" value={form.min_trades} onChange={(e) => set("min_trades", Number(e.target.value))} /></label>
              {kind === "optimize" && <label>Share of days to optimize on<select value={form.train_fraction} onChange={(e) => set("train_fraction", Number(e.target.value))}>
                {[0.5, 0.6, 0.7, 0.8, 1].map((x) => <option key={x} value={x}>{x === 1 ? "All (no out-of-sample check)" : `${x * 100}%, test on the rest`}</option>)}</select></label>}
              {kind === "walkforward" && <>
                <label>Optimize on (trading days)<input type="number" value={form.train_days} onChange={(e) => set("train_days", Number(e.target.value))} /></label>
                <label>Then test on (trading days)<input type="number" value={form.test_days} onChange={(e) => set("test_days", Number(e.target.value))} /></label></>}
            </div>
            {form.method === "grid" && <div className="muted">{combos} combinations{kind === "walkforward" ? " per window" : ""}.</div>}
          </>)}
        {err && <div className="alert">{err}</div>}
        <div><button className="primary" disabled={!sid} onClick={go}>Run {kind === "backtest" ? "backtest" : kind === "optimize" ? "optimization" : "walk-forward"}</button></div>
      </div>
      <div className="card"><h2>All runs</h2><RunsTable rows={runs.data || []} /></div>
    </div>
  );
}
