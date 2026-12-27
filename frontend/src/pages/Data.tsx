import { useState } from "react";
import { Link } from "react-router-dom";
import { api, isoDay } from "../api";
import { CandleChart } from "../components/Charts";
import { useApi, useJob } from "../hooks";
import { RunsTable } from "./Home";

export default function DataPage() {
  const cov = useApi<any[]>("/api/data/coverage");
  const brokers = useApi<any>("/api/brokers");
  const dl = useApi<any[]>("/api/jobs?kind=download&limit=5", 5000);
  const upstox = (brokers.data?.accounts || []).filter((a: any) => a.broker === "upstox");
  const [form, setForm] = useState({ underlying: "NIFTY", start: "2024-01-01", end: isoDay(new Date()), strikes_each_side: 10,
    account_id: "", with_options: true, with_futures: true, days_before_expiry: 8 });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [demoJob, setDemoJob] = useState<number | null>(null);
  const demo = useJob(demoJob);
  const set = (k: string, v: any) => setForm({ ...form, [k]: v });

  const start = async (recent = false) => {
    setErr(null);
    try {
      const r = await api.post("/api/data/download", { ...form, account_id: form.account_id ? Number(form.account_id) : null, recent });
      setMsg(`Download started (run #${r.job_id}). It keeps going if you leave this page.`);
      dl.reload();
    } catch (e: any) { setErr(e.message); }
  };

  return (
    <div className="stack">
      <div className="topbar"><div><h1>Market data</h1>
        <p className="sub">1-minute index, futures and option candles stored on your server.</p></div></div>
      <div className="card">
        <h2>What's stored</h2>
        <div className="tablescroll"><table><thead><tr><th></th><th>Index from</th><th>Index to</th><th>Futures months</th><th>Expiries with options</th><th>Option contracts</th></tr></thead>
          <tbody>{(cov.data || []).map((c) => (
            <tr key={c.underlying}><td>{c.underlying}</td><td>{c.index?.from?.slice(0, 16) ?? "–"}</td><td>{c.index?.to?.slice(0, 16) ?? "–"}</td>
              <td>{c.fut?.months ?? 0}</td><td>{c.options.expiries_with_data}{c.options.first_expiry ? ` (${c.options.first_expiry} → ${c.options.last_expiry})` : ""}</td>
              <td>{c.options.contracts}</td></tr>))}</tbody></table></div>
      </div>
      <div className="grid g2">
        <div className="card stack">
          <h2>Download from Upstox</h2>
          <p className="muted" style={{ margin: 0 }}>
            Expired option candles need Upstox Plus. Minute data starts January 2022. Only strikes within the range below of
            the index during each expiry week are fetched.
          </p>
          {upstox.length === 0 && <div className="note">Add an Upstox account in <Link to="/settings">Settings</Link> first.</div>}
          <div className="grid g3">
            <label>Index<select value={form.underlying} onChange={(e) => set("underlying", e.target.value)}>
              <option>NIFTY</option><option>SENSEX</option></select></label>
            <label>From<input type="date" value={form.start} onChange={(e) => set("start", e.target.value)} /></label>
            <label>To<input type="date" value={form.end} onChange={(e) => set("end", e.target.value)} /></label>
            <label>Strikes each side<input type="number" min={2} max={40} value={form.strikes_each_side}
              onChange={(e) => set("strikes_each_side", Number(e.target.value))} /></label>
            <label>Days before expiry<input type="number" min={3} max={35} value={form.days_before_expiry}
              onChange={(e) => set("days_before_expiry", Number(e.target.value))} /></label>
            <label>Account<select value={form.account_id} onChange={(e) => set("account_id", e.target.value)}>
              <option value="">Default</option>{upstox.map((a: any) => <option key={a.id} value={a.id}>{a.label}</option>)}</select></label>
          </div>
          <div className="row">
            <label className="check"><input type="checkbox" checked={form.with_options} onChange={(e) => set("with_options", e.target.checked)} />Options</label>
            <label className="check"><input type="checkbox" checked={form.with_futures} onChange={(e) => set("with_futures", e.target.checked)} />Futures (for volume)</label>
          </div>
          <p className="muted" style={{ margin: 0, fontSize: 12 }}>Days before expiry sets how much of each contract's life is stored; use 15 or more if strategies trade the next expiry.</p>
          <div className="row">
            <button className="primary" disabled={!upstox.length} onClick={() => start(false)}>Download expired contracts</button>
            <button disabled={!upstox.length} onClick={() => start(true)}>Download current week</button>
          </div>
          {msg && <div className="ok">{msg}</div>}
          {err && <div className="alert">{err}</div>}
        </div>
        <div className="stack">
          <ImportCard onDone={cov.reload} />
          <div className="card stack">
            <h2>Demo data</h2>
            <p className="muted" style={{ margin: 0 }}>Made-up prices so you can try every screen before your data is in. Never judge a strategy on it.</p>
            <div className="row"><button onClick={async () => setDemoJob((await api.post("/api/data/demo")).job_id)}>Make demo data</button>
              {demo && <span className="muted">{demo.status}{demo.status === "done" ? " ✓" : "…"}</span>}</div>
          </div>
        </div>
      </div>
      <div className="card"><h2>Recent downloads</h2><RunsTable rows={dl.data || []} /></div>
      <Preview />
    </div>
  );
}

function ImportCard({ onDone }: { onDone: () => void }) {
  const [und, setUnd] = useState("NIFTY");
  const [kind, setKind] = useState("option");
  const [lot, setLot] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    if (!file) return;
    const f = new FormData();
    f.append("underlying", und); f.append("kind", kind); if (lot) f.append("lot_size", lot); f.append("file", file);
    setErr(null); setRes("Uploading…");
    try { const r = await api.form("/api/data/import", f); setRes(`Imported ${r.rows} rows${r.contracts ? `, ${r.contracts} contracts` : ""}.`); onDone(); }
    catch (e: any) { setErr(e.message); setRes(null); }
  };
  return (
    <div className="card stack">
      <h2>Import CSV</h2>
      <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>Columns: ts, open, high, low, close, volume (oi optional). Option files also need expiry, strike, opt_type and can hold many contracts.</p>
      <div className="grid g3">
        <label>Index<select value={und} onChange={(e) => setUnd(e.target.value)}><option>NIFTY</option><option>SENSEX</option></select></label>
        <label>Kind<select value={kind} onChange={(e) => setKind(e.target.value)}><option value="index">Index</option><option value="fut">Futures</option><option value="option">Options</option></select></label>
        <label>Lot size<input value={lot} onChange={(e) => setLot(e.target.value)} placeholder="if not in file" /></label>
      </div>
      <input type="file" accept=".csv" onChange={(e) => setFile(e.target.files?.[0] || null)} />
      <div className="row"><button disabled={!file} onClick={go}>Import</button>{res && <span className="muted">{res}</span>}</div>
      {err && <div className="alert">{err}</div>}
    </div>
  );
}

function Preview() {
  const [und, setUnd] = useState("NIFTY");
  const [day, setDay] = useState("");
  const [tf, setTf] = useState(5);
  const today = isoDay(new Date());
  const from = day || isoDay(new Date(Date.now() - 6 * 86400000));
  const c = useApi<any[]>(`/api/data/candles?underlying=${und}&start=${from}&end=${day || today}&tf=${tf}`);
  return (
    <div className="card stack">
      <div className="row spread"><h2>Chart</h2>
        <div className="row"><select value={und} onChange={(e) => setUnd(e.target.value)}><option>NIFTY</option><option>SENSEX</option></select>
          <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
          <select value={tf} onChange={(e) => setTf(Number(e.target.value))}>{[1, 3, 5, 15, 30, 60].map((x) => <option key={x} value={x}>{x} min</option>)}</select></div></div>
      {c.data && c.data.length ? <CandleChart candles={c.data} /> : <div className="muted">No index data for these dates.</div>}
    </div>
  );
}
