import { Link, useNavigate } from "react-router-dom";
import { api, when } from "../api";
import { useApi } from "../hooks";

export default function Strategies() {
  const list = useApi<any[]>("/api/strategies");
  const nav = useNavigate();
  return (
    <div className="stack">
      <div className="topbar">
        <div><h1>Strategies</h1><p className="sub">Rules on the index decide when; the option leg decides what to trade.</p></div>
        <div className="row">
          <button className="primary" onClick={() => nav("/strategies/new")}>New strategy</button>
          <button onClick={async () => {
            const ex = await api.get("/api/strategies/example");
            const r = await api.post("/api/strategies", { name: ex.name, spec: ex });
            nav(`/strategies/${r.id}`);
          }}>Add the example</button>
        </div>
      </div>
      <div className="card">
        {list.data && list.data.length === 0 && <div className="empty">No strategies yet. Start a new one or add the example.</div>}
        {list.data && list.data.length > 0 && (
          <div className="tablescroll"><table><thead><tr><th>Name</th><th>Index</th><th>Timeframe</th><th>Updated</th><th></th></tr></thead>
            <tbody>{list.data.map((s) => (
              <tr key={s.id} className="click" onClick={() => nav(`/strategies/${s.id}`)}>
                <td>{s.name}</td><td>{s.underlying}</td><td>{s.timeframe} min</td><td className="muted">{when(s.updated)}</td>
                <td onClick={(e) => e.stopPropagation()} className="row">
                  <Link to={`/runs?strategy=${s.id}`}>Backtest</Link>
                  <button className="small ghost" onClick={async () => {
                    if (!confirm(`Delete "${s.name}"?`)) return;
                    try { await api.del(`/api/strategies/${s.id}`); list.reload(); } catch (e: any) { alert(e.message); }
                  }}>Delete</button>
                </td></tr>))}</tbody></table></div>)}
      </div>
    </div>
  );
}
