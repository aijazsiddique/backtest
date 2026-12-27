import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, when } from "../api";
import { useApi } from "../hooks";

export default function Settings({ user, onLogout }: { user?: string; onLogout?: () => void }) {
  const [sp] = useSearchParams();
  const b = useApi<any>("/api/brokers");
  const events = useApi<any[]>("/api/events?limit=60", 10000);
  return (
    <div className="stack">
      <div className="topbar"><div><h1>Settings</h1><p className="sub">Broker accounts, login security and trading costs.</p></div>
        <button className="only-mobile" onClick={onLogout}>Log out {user}</button></div>
      {sp.get("broker_ok") && <div className="ok">Upstox login worked. The token lasts until 3:30 AM IST.</div>}
      {sp.get("broker_error") && <div className="alert">Upstox login did not finish ({sp.get("broker_error")?.replace("_", " ")}). Try again from the account below.</div>}
      <Brokers b={b} />
      <div className="grid g2"><Security /><Costs /></div>
      <div className="card"><h2>Recent events</h2><div className="tablewrap"><table><tbody>{(events.data || []).map((e) => (
        <tr key={e.id}><td className="muted">{when(e.ts)}</td><td>{e.source}</td>
          <td className={e.level === "error" ? "neg" : e.level === "warning" ? "warn" : ""} style={{ whiteSpace: "normal" }}>{e.message.split("\n")[0]}</td></tr>))}</tbody></table></div></div>
    </div>
  );
}

function Brokers({ b }: { b: any }) {
  const [adding, setAdding] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  if (!b.data) return null;
  const { accounts, fields, redirect_uri, server_ip } = b.data;
  const run = async (fn: () => Promise<any>, ok?: string) => {
    setErr(null); setInfo(null);
    try { await fn(); if (ok) setInfo(ok); b.reload(); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="card stack">
      <div className="row spread"><h2>Broker accounts</h2>
        <div className="row"><button onClick={() => setAdding("upstox")}>Add Upstox</button><button onClick={() => setAdding("angel")}>Add Angel One</button></div></div>
      <div className="note">
        In each broker's developer page, register this server's IP <b className="mono">{server_ip}</b> as the static IP for orders.
        For Upstox, set the app's redirect URL to <span className="mono">{redirect_uri}</span>. Keys are stored encrypted and never shown again.
      </div>
      {err && <div className="alert">{err}</div>}
      {info && <div className="ok">{info}</div>}
      {adding && <AccountForm broker={adding} fields={fields[adding]} onCancel={() => setAdding(null)}
        onSave={(label, values) => run(async () => { await api.post("/api/brokers", { broker: adding, label, values }); setAdding(null); }, "Saved.")} />}
      {accounts.length === 0 && !adding && <div className="muted">No accounts yet.</div>}
      {accounts.map((a: any) => <Account key={a.id} a={a} fields={fields[a.broker]} run={run} />)}
    </div>
  );
}

function Account({ a, fields, run }: any) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="rule stack">
      <div className="row spread">
        <div className="row"><b>{a.broker === "upstox" ? "Upstox" : "Angel One"}: {a.label}</b>
          {a.logged_in ? <span className="badge green">logged in until {when(a.token_expires)}</span> : <span className="badge amber">not logged in today</span>}
          {a.use_for_data && <span className="badge">data source</span>}</div>
        <div className="row">
          {a.broker === "upstox" && <button onClick={() => run(async () => { const r = await api.get(`/api/brokers/${a.id}/authorize`); window.location.href = r.url; })}>Log in on Upstox</button>}
          {(a.broker === "angel" || a.fields.find((f: any) => f.key === "totp_secret")?.is_set) &&
            <button onClick={() => run(() => api.post(`/api/brokers/${a.id}/login`), "Logged in.")}>Log in now{a.broker === "upstox" ? " (TOTP)" : ""}</button>}
          {a.logged_in && <button onClick={() => run(() => api.get(`/api/brokers/${a.id}/check`), "Connection works.")}>Check</button>}
          <button className="ghost" onClick={() => setEditing(!editing)}>Edit</button>
          <button className="ghost" onClick={() => confirm(`Remove ${a.label}?`) && run(() => api.del(`/api/brokers/${a.id}`))}>Remove</button>
        </div>
      </div>
      {a.last_error && <div className="muted neg">{a.last_error}</div>}
      <div className="muted" style={{ fontSize: 12.5 }}>{a.fields.map((f: any) => `${f.label.split(" (")[0]}: ${f.is_set ? (f.value ?? "set") : "not set"}`).join("; ")}</div>
      {editing && <AccountForm broker={a.broker} fields={fields} label={a.label} useForData={a.use_for_data} existing onCancel={() => setEditing(false)}
        onSave={(label, values, useForData) => run(async () => { await api.put(`/api/brokers/${a.id}`, { broker: a.broker, label, values, use_for_data: useForData }); setEditing(false); }, "Saved.")} />}
    </div>
  );
}

function AccountForm({ broker, fields, label: l0, existing, useForData: u0 = true, onSave, onCancel }: {
  broker: string; fields: any[]; label?: string; existing?: boolean; useForData?: boolean;
  onSave: (label: string, values: any, useForData: boolean) => void; onCancel: () => void;
}) {
  const [label, setLabel] = useState(l0 || (broker === "upstox" ? "Upstox" : "Angel One"));
  const [vals, setVals] = useState<any>({});
  const [ufd, setUfd] = useState(u0);
  return (
    <div className="rule stack">
      <b>{existing ? "Update" : "Add"} {broker === "upstox" ? "Upstox" : "Angel One"} account</b>
      {existing && <span className="muted">Leave a field empty to keep what is saved.</span>}
      <div className="grid g3">
        <label>Label<input value={label} onChange={(e) => setLabel(e.target.value)} /></label>
        {fields.map((f) => <label key={f.key}>{f.label}<input type={f.secret ? "password" : "text"} autoComplete="off"
          value={vals[f.key] || ""} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></label>)}
      </div>
      <label className="check"><input type="checkbox" checked={ufd} onChange={(e) => setUfd(e.target.checked)} />Use for market data</label>
      <div className="row"><button className="primary" onClick={() => onSave(label, vals, ufd)}>Save</button><button onClick={onCancel}>Cancel</button></div>
    </div>
  );
}

function Security() {
  const [pw, setPw] = useState({ current: "", new: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [totp, setTotp] = useState<any>(null);
  const [code, setCode] = useState("");
  const state = useApi<any>("/api/auth/state");
  const run = async (fn: () => Promise<any>, ok: string) => { setMsg(null); try { await fn(); setMsg(ok); state.reload(); } catch (e: any) { setMsg(e.message); } };
  const has = state.data?.user?.has_totp;
  return (
    <div className="card stack"><h2>Your login</h2>
      <div className="grid g2">
        <label>Current password<input type="password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></label>
        <label>New password<input type="password" value={pw.new} onChange={(e) => setPw({ ...pw, new: e.target.value })} /></label>
      </div>
      <div><button onClick={() => run(() => api.post("/api/auth/password", pw), "Password changed.")}>Change password</button></div>
      <h3>Authenticator code at login</h3>
      {has ? <div className="row"><span className="badge green">on</span>
        <button className="small" onClick={() => run(() => api.post("/api/auth/totp/disable", { current: pw.current, new: "" }), "Turned off.")}>Turn off (enter current password above)</button></div>
        : !totp ? <div><button onClick={async () => setTotp(await api.post("/api/auth/totp/start"))}>Turn on</button></div>
          : <div className="stack"><span className="muted">Add this key to your authenticator app, then type the 6-digit code.</span>
            <code style={{ wordBreak: "break-all" }}>{totp.secret}</code>
            <div className="row"><input value={code} onChange={(e) => setCode(e.target.value)} placeholder="123456" inputMode="numeric" />
              <button onClick={() => run(async () => { await api.post("/api/auth/totp/confirm", { code }); setTotp(null); }, "Authenticator is on.")}>Confirm</button></div></div>}
      {msg && <div className="muted">{msg}</div>}
    </div>
  );
}

function Costs() {
  const [c, setC] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { api.get("/api/settings/costs").then(setC); }, []);
  if (!c) return null;
  const sched = (k: string, label: string) => (
    <label>{label} (from date: rate %)<input value={c[k].map((x: any) => `${x[0]}:${(x[1] * 100).toFixed(5).replace(/0+$/, "")}`).join(", ")}
      onChange={(e) => {
        try {
          const v = e.target.value.split(",").map((p) => p.trim()).filter(Boolean).map((p) => { const [d, r] = p.split(":"); return [d.trim(), Number(r) / 100]; });
          setC({ ...c, [k]: v });
        } catch { /* keep typing */ }
      }} /></label>);
  return (
    <div className="card stack"><h2>Trading costs</h2>
      <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>Used by backtests and paper P&amp;L. Rates are dated so older trades use older rates.</p>
      <div className="grid g2">
        <label>Brokerage per order (₹)<input type="number" value={c.brokerage_per_order} onChange={(e) => setC({ ...c, brokerage_per_order: Number(e.target.value) })} /></label>
        <label>GST on charges (%)<input type="number" value={c.gst_rate * 100} onChange={(e) => setC({ ...c, gst_rate: Number(e.target.value) / 100 })} /></label>
      </div>
      {sched("stt_schedule", "STT on sell side")}
      {sched("nse_txn_schedule", "NSE transaction charge")}
      {sched("bse_txn_schedule", "BSE transaction charge")}
      <div className="row"><button onClick={async () => { setC(await api.put("/api/settings/costs", c)); setMsg("Saved."); }}>Save costs</button>{msg && <span className="muted">{msg}</span>}</div>
    </div>
  );
}
