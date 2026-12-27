import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, inr, num, when } from "../api";
import { useApi } from "../hooks";
import { ModeBadge } from "./Home";
import { MODE_HELP, RiskForm } from "./Trading";

export default function DeploymentView() {
  const { id } = useParams();
  const nav = useNavigate();
  const det = useApi<any>(`/api/deployments/${id}/detail`, 4000);
  const brokers = useApi<any>("/api/brokers");
  const [err, setErr] = useState<string | null>(null);
  const [armName, setArmName] = useState("");
  const [edit, setEdit] = useState<any>(null);
  if (!det.data) return <div className="empty">Loading…</div>;
  const d = det.data.deployment;
  const open = det.data.positions.find((p: any) => p.status === "open");
  const closed = det.data.positions.filter((p: any) => p.status === "closed");
  const act = async (path: string, body?: any) => {
    setErr(null);
    try { await api.post(`/api/deployments/${id}/${path}`, body); det.reload(); } catch (e: any) { setErr(e.message); }
  };
  const armedToday = d.armed && d.armed_day === new Date(Date.now() + 19800000).toISOString().slice(0, 10);
  return (
    <div className="stack">
      <div className="topbar">
        <div><h1>{d.name}</h1><p className="sub"><ModeBadge mode={d.mode} armed={armedToday} /> <span className={"badge " + (d.status === "running" ? "green" : "")}>{d.status}</span> {MODE_HELP[d.mode]}</p></div>
        <div className="row">
          {d.status !== "running" ? <button className="primary" onClick={() => act("start")}>Start</button> : <button onClick={() => act("stop")}>Stop</button>}
          {open && <button className="danger" onClick={() => confirm(`Close ${open.symbol} now?`) && act("close")}>Close position</button>}
          {d.status !== "running" && <button onClick={() => setEdit({ mode: d.mode, account_id: d.account_id || "", params: d.params, risk: d.risk, name: d.name })}>Edit</button>}
          {d.status !== "running" && !open && <button className="ghost" onClick={async () => { if (confirm("Delete this deployment and its history?")) { await api.del(`/api/deployments/${id}`); nav("/trading"); } }}>Delete</button>}
        </div>
      </div>
      {err && <div className="alert">{err}</div>}
      {d.mode === "live" && (
        <div className={armedToday ? "alert" : "card"}>
          {armedToday ? (
            <div className="row spread"><b>ARMED: this strategy can send real orders today.</b><button onClick={() => act("disarm")}>Disarm</button></div>
          ) : (
            <div className="stack"><b>Not armed. No live order can go out.</b>
              <span className="muted">To arm for today, type the name "{d.name}" and press Arm. Arming ends at the end of the day, on the daily loss limit, or with the kill switch.</span>
              <div className="row"><input value={armName} onChange={(e) => setArmName(e.target.value)} placeholder={d.name} />
                <button className="danger" disabled={armName.trim() !== d.name.trim()} onClick={() => act("arm", { confirm_name: armName })}>Arm for live trading today</button></div></div>)}
        </div>)}
      <div className="grid g4">
        <div className="stat"><div className="k">Today</div><div className={"v " + (det.data.day_pnl >= 0 ? "pos" : "neg")}>{inr(det.data.day_pnl)}</div></div>
        <div className="stat"><div className="k">Closed trades</div><div className="v">{closed.length}</div></div>
        <div className="stat"><div className="k">All-time net</div><div className="v">{inr(closed.reduce((s: number, p: any) => s + (p.net_pnl || 0), 0))}</div></div>
        <div className="stat"><div className="k">Last bar checked</div><div className="v" style={{ fontSize: 14 }}>{d.state?.last_signal?.time?.slice(0, 16) || "–"}
          {d.state?.last_signal && <span className="muted"> {d.state.last_signal.long ? "bullish" : d.state.last_signal.short ? "bearish" : "no signal"}</span>}</div></div>
      </div>
      {open && <div className="card"><h2>Open position</h2><div className="tablescroll"><table><tbody><tr>
        <td>{open.side === "sell" ? "Short" : "Long"} {open.qty} {open.symbol}</td><td>entry {num(open.entry_price)} at {open.entry_time?.slice(11, 16)}</td>
        <td>stop {open.stop ? num(open.stop) : "–"}</td><td>target {open.target ? num(open.target) : "–"}</td><td>best {num(open.best)}</td></tr></tbody></table></div></div>}
      {edit && <EditCard d={d} edit={edit} setEdit={setEdit} accounts={brokers.data?.accounts || []} onSaved={() => { setEdit(null); det.reload(); }} />}
      <div className="card"><h2>Trades</h2>{closed.length === 0 ? <div className="muted">No closed trades yet.</div> :
        <div className="tablewrap"><table><thead><tr><th>Entry</th><th>Contract</th><th>Qty</th><th>In</th><th>Out</th><th>Exit</th><th>Why</th><th>Net</th></tr></thead>
          <tbody>{closed.map((p: any) => <tr key={p.id}><td>{p.entry_time?.slice(0, 16)}</td><td>{p.symbol}</td><td>{p.qty}</td><td>{num(p.entry_price)}</td>
            <td>{num(p.exit_price)}</td><td>{p.exit_time?.slice(11, 16)}</td><td className="muted">{p.exit_reason}</td>
            <td className={p.net_pnl >= 0 ? "pos" : "neg"}>{inr(p.net_pnl)}</td></tr>)}</tbody></table></div>}</div>
      <div className="grid g2">
        <div className="card"><h2>Orders</h2>{det.data.orders.length === 0 ? <div className="muted">No orders yet.</div> :
          <div className="tablewrap"><table><thead><tr><th>Time</th><th>Side</th><th>Qty</th><th>Price</th><th>Status</th><th>Fill</th></tr></thead>
            <tbody>{det.data.orders.map((o: any) => <tr key={o.id} title={o.error || o.response || ""}><td>{when(o.ts)}</td><td>{o.side} {o.symbol}</td><td>{o.qty}</td>
              <td>{num(o.price)}</td><td><span className={"badge " + (o.status === "rejected" ? "red" : o.status === "complete" ? "green" : "")}>{o.status}</span></td>
              <td>{o.avg_price ? num(o.avg_price) : "–"}</td></tr>)}</tbody></table></div>}</div>
        <div className="card"><h2>Log</h2><div className="tablewrap"><table><tbody>{det.data.events.map((e: any) => (
          <tr key={e.id}><td className="muted">{when(e.ts)}</td><td className={e.level === "error" ? "neg" : e.level === "warning" ? "warn" : ""} style={{ whiteSpace: "normal" }}>{e.message.split("\n")[0]}</td></tr>))}</tbody></table></div></div>
      </div>
    </div>
  );
}

function EditCard({ d, edit, setEdit, accounts, onSaved }: any) {
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setErr(null);
    try {
      await api.put(`/api/deployments/${d.id}`, { ...edit, strategy_id: d.strategy_id, account_id: edit.account_id ? Number(edit.account_id) : null });
      onSaved();
    } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="card stack"><h2>Edit</h2>
      <p className="muted" style={{ margin: 0 }}>Saving also loads the strategy's current rules and disarms live mode.</p>
      <div className="grid g4">
        <label>Name<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
        <label>Mode<select value={edit.mode} onChange={(e) => setEdit({ ...edit, mode: e.target.value })}>
          <option value="paper">Paper</option><option value="shadow">Shadow</option><option value="sandbox">Upstox sandbox</option><option value="live">Live</option></select></label>
        <label>Account<select value={edit.account_id} onChange={(e) => setEdit({ ...edit, account_id: e.target.value })}>
          <option value="">Default data account</option>{accounts.map((a: any) => <option key={a.id} value={a.id}>{a.broker}: {a.label}</option>)}</select></label>
      </div>
      {Object.keys(edit.params || {}).length > 0 && <div className="row">{Object.entries(edit.params).map(([k, v]: any) => (
        <label key={k}>${k}<input type="number" step="any" style={{ width: 90 }} value={v} onChange={(e) => setEdit({ ...edit, params: { ...edit.params, [k]: Number(e.target.value) } })} /></label>))}</div>}
      <RiskForm risk={edit.risk} setRisk={(k, v) => setEdit({ ...edit, risk: { ...edit.risk, [k]: v } })} />
      {err && <div className="alert">{err}</div>}
      <div className="row"><button className="primary" onClick={save}>Save</button><button onClick={() => setEdit(null)}>Cancel</button></div>
    </div>
  );
}
