import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../hooks";

type Num = number | { param: string };
type Operand = { kind: string; name?: string | null; output?: string | null; params?: Record<string, Num>; value?: Num | null; shift?: number };
type Cond = { type: "cond"; left: Operand; op: string; right?: Operand | null; within?: number };
type Group = { type: "group"; logic: "all" | "any"; items: (Cond | Group)[] };

const OPS = [">", "<", ">=", "<=", "==", "!=", "crosses_above", "crosses_below", "is_true", "is_false"];
const OP_LABEL: Record<string, string> = { crosses_above: "crosses above", crosses_below: "crosses below", is_true: "is true", is_false: "is false" };
const KINDS: Record<string, string> = { value: "Number", price: "Price", time: "Time", talib: "TA-Lib", smc: "SMC", vp: "Volume profile", mp: "Market profile", of: "Order flow" };

const blankStrategy = () => ({
  name: "New strategy", underlying: "NIFTY", timeframe: 5,
  long: { type: "group", logic: "all", items: [] }, short: { type: "group", logic: "all", items: [] },
  leg: { side: "buy", strike_mode: "atm_offset", strike_offset: 0, target_premium: 100, expiry: "current", expiry_day: "trade", lots: 1 },
  exits: { sl_type: "pct", sl_value: 30, tgt_type: "pct", tgt_value: 60, trail_type: "none", trail_value: 20, trail_activate: 0,
    exit_time: "15:15", exit_on_opposite: true, max_hold_minutes: 0 },
  filters: { entry_start: "09:20", entry_end: "14:45", max_trades_per_day: 3, cooldown_minutes: 0, max_losses_per_day: 0, weekdays: [0, 1, 2, 3, 4] },
  execution: { slippage_pct: 0.5, slippage_points: 0, same_bar_rule: "stop_first" },
  params: [] as any[],
});

export default function Builder() {
  const { id } = useParams();
  const nav = useNavigate();
  const cat = useApi<any>("/api/catalog");
  const [spec, setSpec] = useState<any>(null);
  const [notes, setNotes] = useState("");
  const [tab, setTab] = useState("rules");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [json, setJson] = useState("");

  useEffect(() => {
    if (id) api.get(`/api/strategies/${id}`).then((r) => { setSpec(r.spec); setNotes(r.notes || ""); });
    else setSpec(blankStrategy());
  }, [id]);
  useEffect(() => { if (tab === "json" && spec) setJson(JSON.stringify(spec, null, 2)); }, [tab]);

  if (!spec || !cat.data) return <div className="empty">Loading…</div>;
  const up = (path: string[], v: any) => {
    const next = structuredClone(spec);
    let o = next;
    for (const k of path.slice(0, -1)) o = o[k];
    o[path[path.length - 1]] = v;
    setSpec(next);
  };
  const paramNames: string[] = (spec.params || []).map((p: any) => p.name);

  const save = async () => {
    setErr(null); setMsg(null);
    let s = spec;
    if (tab === "json") {
      try { s = JSON.parse(json); setSpec(s); } catch { setErr("The JSON is not valid"); return; }
    }
    try {
      if (id) { await api.put(`/api/strategies/${id}`, { name: s.name, spec: s, notes }); setMsg("Saved."); }
      else { const r = await api.post("/api/strategies", { name: s.name, spec: s, notes }); nav(`/strategies/${r.id}`, { replace: true }); setMsg("Saved."); }
    } catch (e: any) { setErr(e.message); }
  };

  return (
    <div className="stack">
      <div className="topbar">
        <div className="row" style={{ flex: "1 1 280px" }}><input className="namefield" aria-label="Strategy name" value={spec.name} onChange={(e) => up(["name"], e.target.value)} /></div>
        <div className="row">
          {id && <button onClick={() => nav(`/runs?strategy=${id}`)}>Backtest / optimize</button>}
          {id && <button onClick={() => nav(`/trading?strategy=${id}`)}>Paper trade</button>}
          <button className="primary" onClick={save}>Save</button>
        </div>
      </div>
      {msg && <div className="ok">{msg}</div>}
      {err && <div className="alert">{err}</div>}
      <div className="card grid g4">
        <label>Index<select value={spec.underlying} onChange={(e) => up(["underlying"], e.target.value)}><option>NIFTY</option><option>SENSEX</option></select></label>
        <label>Timeframe<select value={spec.timeframe} onChange={(e) => up(["timeframe"], Number(e.target.value))}>
          {[1, 2, 3, 5, 10, 15, 30, 60, 75].map((x) => <option key={x} value={x}>{x} min</option>)}</select></label>
        <label className="wide">Side<select value={spec.leg.side} onChange={(e) => up(["leg", "side"], e.target.value)}>
          <option value="buy">Buy options (CE on bullish, PE on bearish)</option><option value="sell">Sell options (PE on bullish, CE on bearish)</option></select></label>
        <label>Lots<NumField v={spec.leg.lots} params={paramNames} onChange={(v) => up(["leg", "lots"], v)} /></label>
      </div>
      <div className="tabs">
        {[["rules", "Entry rules"], ["leg", "Option and exits"], ["filters", "Filters"], ["params", "Parameters"], ["json", "JSON"]].map(([k, l]) =>
          <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {tab === "rules" && (
        <div className="grid g2">
          <div className="card stack"><h2 className="pos">Bullish entry</h2>
            <p className="muted" style={{ margin: 0 }}>Checked when each bar closes.</p>
            <GroupEdit g={spec.long} cat={cat.data} params={paramNames} onChange={(g) => up(["long"], g)} /></div>
          <div className="card stack"><h2 className="neg">Bearish entry</h2>
            <p className="muted" style={{ margin: 0 }}>Checked when each bar closes.</p>
            <GroupEdit g={spec.short} cat={cat.data} params={paramNames} onChange={(g) => up(["short"], g)} /></div>
        </div>)}
      {tab === "leg" && <LegExits spec={spec} up={up} params={paramNames} />}
      {tab === "filters" && <Filters spec={spec} up={up} params={paramNames} />}
      {tab === "params" && <Params spec={spec} up={up} />}
      {tab === "json" && <div className="card stack"><p className="muted" style={{ margin: 0 }}>Edit the whole strategy as JSON. Save checks it.</p>
        <textarea className="mono" rows={28} value={json} onChange={(e) => setJson(e.target.value)} /></div>}
      <div className="card"><label>Notes<textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} /></label></div>
    </div>
  );
}

function NumField({ v, params, onChange, step }: { v: Num; params: string[]; onChange: (v: Num) => void; step?: number }) {
  const isParam = typeof v === "object" && v !== null;
  return (
    <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
      {isParam ? (
        <select value={(v as any).param} onChange={(e) => onChange(e.target.value === "" ? 0 : { param: e.target.value })}>
          <option value="">number…</option>{params.map((p) => <option key={p} value={p}>${p}</option>)}</select>
      ) : (
        <input className="n" type="number" step={step ?? "any"} value={v as number} style={{ width: 80 }} onChange={(e) => onChange(Number(e.target.value))} />
      )}
      {!isParam && params.length > 0 && <select className="parampick" value="" title="Use a parameter" aria-label="Use a parameter" onChange={(e) => e.target.value && onChange({ param: e.target.value })}>
        <option value="">$</option>{params.map((p) => <option key={p} value={p}>${p}</option>)}</select>}
    </span>
  );
}

function GroupEdit({ g, cat, params, onChange, depth = 0 }: { g: Group; cat: any; params: string[]; onChange: (g: Group | null) => void; depth?: number }) {
  if (!g) return <button onClick={() => onChange({ type: "group", logic: "all", items: [] })}>Add rules</button>;
  const setItem = (i: number, it: any) => {
    const items = [...g.items];
    if (it === null) items.splice(i, 1); else items[i] = it;
    onChange({ ...g, items });
  };
  return (
    <div className={depth ? "group" : "rule"}>
      <div className="row">
        <select value={g.logic} onChange={(e) => onChange({ ...g, logic: e.target.value as any })}>
          <option value="all">All of these</option><option value="any">Any of these</option></select>
        <button className="small" onClick={() => onChange({ ...g, items: [...g.items, { type: "cond", op: ">", left: { kind: "price", name: "close" }, right: { kind: "talib", name: "EMA", output: "real", params: { timeperiod: 20 } }, within: 1 }] })}>+ Condition</button>
        <button className="small" onClick={() => onChange({ ...g, items: [...g.items, { type: "group", logic: "any", items: [] }] })}>+ Group</button>
        {depth > 0 && <button className="small ghost" onClick={() => onChange(null)}>Remove group</button>}
      </div>
      {g.items.length === 0 && <div className="muted" style={{ padding: "8px 0" }}>No conditions: this side never enters.</div>}
      {g.items.map((it, i) => it.type === "group"
        ? <GroupEdit key={i} g={it} cat={cat} params={params} depth={depth + 1} onChange={(x) => setItem(i, x)} />
        : <CondEdit key={i} c={it} cat={cat} params={params} onChange={(x) => setItem(i, x)} />)}
    </div>
  );
}

function CondEdit({ c, cat, params, onChange }: { c: Cond; cat: any; params: string[]; onChange: (c: Cond | null) => void }) {
  const unary = c.op === "is_true" || c.op === "is_false";
  return (
    <div className="cond">
      <OperandEdit o={c.left} cat={cat} params={params} onChange={(o) => onChange({ ...c, left: o })} />
      <select value={c.op} onChange={(e) => onChange({ ...c, op: e.target.value })}>
        {OPS.map((o) => <option key={o} value={o}>{OP_LABEL[o] || o}</option>)}</select>
      {!unary && <OperandEdit o={c.right || { kind: "value", value: 0 }} cat={cat} params={params} onChange={(o) => onChange({ ...c, right: o })} />}
      <span className="muted" title="true on any of the last N bars">within</span>
      <input type="number" min={1} style={{ width: 52 }} value={c.within ?? 1} onChange={(e) => onChange({ ...c, within: Number(e.target.value) })} />
      <span className="muted">bars</span>
      <button className="small ghost" aria-label="Remove condition" onClick={() => onChange(null)}>Remove</button>
    </div>
  );
}

function OperandEdit({ o, cat, params, onChange }: { o: Operand; cat: any; params: string[]; onChange: (o: Operand) => void }) {
  const talib = useMemo(() => cat.talib as any[], [cat]);
  const fn = o.kind === "talib" ? talib.find((f) => f.name === o.name) : null;
  const group = cat.groups[o.kind];
  const setKind = (k: string) => {
    if (k === "value") onChange({ kind: "value", value: 0 });
    else if (k === "talib") onChange({ kind: "talib", name: "EMA", output: "real", params: { timeperiod: 20 } });
    else onChange({ kind: k, name: cat.groups[k].outputs[0], params: {} });
  };
  const paramDefs: Record<string, any> = o.kind === "talib" ? (fn?.params || {}) : (group?.params || {});
  return (
    <span className="operand">
      <select value={o.kind} onChange={(e) => setKind(e.target.value)}>
        {Object.entries(KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      {o.kind === "value" && <NumField v={(o.value ?? 0) as Num} params={params} onChange={(v) => onChange({ ...o, value: v })} />}
      {o.kind === "talib" && <>
        <select value={o.name || ""} onChange={(e) => {
          const f = talib.find((x) => x.name === e.target.value);
          const p: Record<string, Num> = {};
          Object.entries(f?.params || {}).forEach(([k, v]) => (p[k] = v as number));
          onChange({ ...o, name: e.target.value, output: f?.outputs[0], params: p });
        }}>
          {Object.entries(groupBy(talib)).map(([gname, fs]) => <optgroup key={gname} label={gname}>
            {fs.map((f: any) => <option key={f.name} value={f.name}>{f.name}</option>)}</optgroup>)}
        </select>
        {fn && fn.outputs.length > 1 && <select value={o.output || ""} onChange={(e) => onChange({ ...o, output: e.target.value })}>
          {fn.outputs.map((x: string) => <option key={x}>{x}</option>)}</select>}
      </>}
      {o.kind !== "value" && o.kind !== "talib" && group && <select value={o.name || ""} onChange={(e) => onChange({ ...o, name: e.target.value })}>
        {group.outputs.map((x: string) => <option key={x} value={x}>{x.replaceAll("_", " ")}{cat.boolean_outputs.includes(x) ? " ✓" : ""}</option>)}</select>}
      {Object.keys(paramDefs).map((k) => (
        <span key={k} className="row" style={{ gap: 2 }} title={k}><span className="muted" style={{ fontSize: 11 }}>{k.replace("timeperiod", "len")}</span>
          <NumField v={(o.params?.[k] ?? paramDefs[k]) as Num} params={params} onChange={(v) => onChange({ ...o, params: { ...(o.params || {}), [k]: v } })} /></span>))}
      {o.kind !== "value" && <span className="row" style={{ gap: 2 }}><span className="muted" style={{ fontSize: 11 }}>bars ago</span>
        <input type="number" min={0} style={{ width: 46 }} value={o.shift || 0} onChange={(e) => onChange({ ...o, shift: Number(e.target.value) })} /></span>}
    </span>
  );
}

function groupBy(fs: any[]) {
  const out: Record<string, any[]> = {};
  for (const f of fs) (out[f.group] ||= []).push(f);
  return out;
}

function LegExits({ spec, up, params }: any) {
  const L = spec.leg, X = spec.exits;
  return (
    <div className="grid g2">
      <div className="card stack"><h2>Option to trade</h2>
        <div className="grid g2">
          <label>Strike<select value={L.strike_mode} onChange={(e) => up(["leg", "strike_mode"], e.target.value)}>
            <option value="atm_offset">ATM plus or minus N strikes</option><option value="premium">Premium nearest a price</option></select></label>
          {L.strike_mode === "atm_offset"
            ? <label>Strikes from ATM (+ OTM, − ITM)<NumField v={L.strike_offset} params={params} onChange={(v) => up(["leg", "strike_offset"], v)} /></label>
            : <label>Target premium (₹)<NumField v={L.target_premium} params={params} onChange={(v) => up(["leg", "target_premium"], v)} /></label>}
          <label>Expiry<select value={L.expiry} onChange={(e) => up(["leg", "expiry"], e.target.value)}>
            <option value="current">Nearest</option><option value="next">Next</option></select></label>
          <label>On expiry day<select value={L.expiry_day} onChange={(e) => up(["leg", "expiry_day"], e.target.value)}>
            <option value="trade">Trade the expiring contract</option><option value="use_next">Use the next expiry</option><option value="skip">Don't trade</option></select></label>
        </div>
      </div>
      <div className="card stack"><h2>Exits</h2>
        <div className="grid g2">
          <label>Stop loss<select value={X.sl_type} onChange={(e) => up(["exits", "sl_type"], e.target.value)}>
            <option value="none">None</option><option value="pct">% of premium</option><option value="points">Premium points</option><option value="underlying_points">Index points</option></select></label>
          <label>Stop value<NumField v={X.sl_value} params={params} onChange={(v) => up(["exits", "sl_value"], v)} /></label>
          <label>Target<select value={X.tgt_type} onChange={(e) => up(["exits", "tgt_type"], e.target.value)}>
            <option value="none">None</option><option value="pct">% of premium</option><option value="points">Premium points</option><option value="underlying_points">Index points</option></select></label>
          <label>Target value<NumField v={X.tgt_value} params={params} onChange={(v) => up(["exits", "tgt_value"], v)} /></label>
          <label>Trailing stop<select value={X.trail_type} onChange={(e) => up(["exits", "trail_type"], e.target.value)}>
            <option value="none">None</option><option value="pct">% from best price</option><option value="points">Points from best price</option></select></label>
          <label>Trail distance<NumField v={X.trail_value} params={params} onChange={(v) => up(["exits", "trail_value"], v)} /></label>
          <label>Start trailing after profit of<NumField v={X.trail_activate} params={params} onChange={(v) => up(["exits", "trail_activate"], v)} /></label>
          <label>Exit by (IST)<input type="time" value={X.exit_time} onChange={(e) => up(["exits", "exit_time"], e.target.value)} /></label>
          <label>Max hold minutes (0 = none)<NumField v={X.max_hold_minutes} params={params} onChange={(v) => up(["exits", "max_hold_minutes"], v)} /></label>
          <label className="check" style={{ marginTop: 20 }}><input type="checkbox" checked={X.exit_on_opposite} onChange={(e) => up(["exits", "exit_on_opposite"], e.target.checked)} />Exit on the opposite signal</label>
        </div>
      </div>
      <div className="card stack"><h2>Fills in backtests</h2>
        <div className="grid g3">
          <label>Slippage % per side<input type="number" step="0.1" value={spec.execution.slippage_pct} onChange={(e) => up(["execution", "slippage_pct"], Number(e.target.value))} /></label>
          <label>Slippage points per side<input type="number" step="0.05" value={spec.execution.slippage_points} onChange={(e) => up(["execution", "slippage_points"], Number(e.target.value))} /></label>
          <label>Stop and target in one candle<select value={spec.execution.same_bar_rule} onChange={(e) => up(["execution", "same_bar_rule"], e.target.value)}>
            <option value="stop_first">Count the stop (safer)</option><option value="target_first">Count the target</option></select></label>
        </div>
      </div>
    </div>
  );
}

function Filters({ spec, up, params }: any) {
  const F = spec.filters;
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri"];
  return (
    <div className="card grid g3">
      <label>New entries from<input type="time" value={F.entry_start} onChange={(e) => up(["filters", "entry_start"], e.target.value)} /></label>
      <label>New entries until<input type="time" value={F.entry_end} onChange={(e) => up(["filters", "entry_end"], e.target.value)} /></label>
      <label>Max trades a day<NumField v={F.max_trades_per_day} params={params} onChange={(v) => up(["filters", "max_trades_per_day"], v)} /></label>
      <label>Wait after an exit (minutes)<NumField v={F.cooldown_minutes} params={params} onChange={(v) => up(["filters", "cooldown_minutes"], v)} /></label>
      <label>Stop for the day after N losses (0 = never)<NumField v={F.max_losses_per_day} params={params} onChange={(v) => up(["filters", "max_losses_per_day"], v)} /></label>
      <div><span className="muted" style={{ fontSize: 12 }}>Trade on</span><div className="row" style={{ marginTop: 6 }}>
        {days.map((d, i) => <label key={d} className="check"><input type="checkbox" checked={F.weekdays.includes(i)} onChange={(e) =>
          up(["filters", "weekdays"], e.target.checked ? [...F.weekdays, i].sort() : F.weekdays.filter((x: number) => x !== i))} />{d}</label>)}</div></div>
    </div>
  );
}

function Params({ spec, up }: any) {
  const ps = spec.params as any[];
  const set = (i: number, k: string, v: any) => { const n = structuredClone(ps); n[i][k] = v; up(["params"], n); };
  return (
    <div className="card stack">
      <p className="muted" style={{ margin: 0 }}>A parameter is a named number. Use it in any field with the <code>$</code> picker; the optimizer searches its range.</p>
      <div className="tablescroll"><table><thead><tr><th>Name</th><th>Default</th><th>Min</th><th>Max</th><th>Step</th><th>Whole number</th><th></th></tr></thead>
        <tbody>{ps.map((p, i) => (
          <tr key={i}><td><input value={p.name} onChange={(e) => set(i, "name", e.target.value.replace(/[^a-zA-Z0-9_]/g, ""))} /></td>
            {["default", "min", "max", "step"].map((k) => <td key={k}><input type="number" step="any" style={{ width: 90 }} value={p[k] ?? ""}
              onChange={(e) => set(i, k, e.target.value === "" ? null : Number(e.target.value))} /></td>)}
            <td><input type="checkbox" checked={p.is_int} onChange={(e) => set(i, "is_int", e.target.checked)} /></td>
            <td><button className="small ghost" onClick={() => up(["params"], ps.filter((_, j) => j !== i))}>✕</button></td></tr>))}</tbody></table></div>
      <div><button onClick={() => up(["params"], [...ps, { name: `p${ps.length + 1}`, default: 10, min: 5, max: 30, step: 1, is_int: true }])}>+ Parameter</button></div>
    </div>
  );
}
