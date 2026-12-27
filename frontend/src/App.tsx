import { useEffect, useState } from "react";
import { NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { api } from "./api";
import Login from "./pages/Login";
import Home from "./pages/Home";
import DataPage from "./pages/Data";
import Strategies from "./pages/Strategies";
import Builder from "./pages/Builder";
import Runs from "./pages/Runs";
import RunView from "./pages/RunView";
import Trading from "./pages/Trading";
import DeploymentView from "./pages/DeploymentView";
import Settings from "./pages/Settings";

export default function App() {
  const [auth, setAuth] = useState<any>(null);
  const load = () => api.get("/api/auth/state").then(setAuth).catch(() => setAuth({ logged_in: false }));
  useEffect(() => {
    load();
    const h = () => setAuth((a: any) => ({ ...(a || {}), logged_in: false }));
    window.addEventListener("bt:logged-out", h);
    return () => window.removeEventListener("bt:logged-out", h);
  }, []);
  if (!auth) return <div className="empty">Loading…</div>;
  if (!auth.logged_in) return <Login setupNeeded={auth.setup_needed} onDone={load} />;
  return (
    <div className="shell">
      <aside className="side">
        <div className="brand"><span className="dot" /> bt · options lab</div>
        <nav className="nav">
          <NavLink to="/" end>Overview</NavLink>
          <NavLink to="/strategies">Strategies</NavLink>
          <NavLink to="/runs">Backtests &amp; optimizer</NavLink>
          <NavLink to="/trading">Paper &amp; live</NavLink>
          <NavLink to="/data">Market data</NavLink>
          <NavLink to="/settings">Settings</NavLink>
        </nav>
        <div className="grow" />
        <KillSwitch />
        <button className="ghost small" onClick={async () => { await api.post("/api/auth/logout"); load(); }}>
          Log out {auth.user?.username}
        </button>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/strategies" element={<Strategies />} />
          <Route path="/strategies/new" element={<Builder />} />
          <Route path="/strategies/:id" element={<Builder />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/runs/:id" element={<RunView />} />
          <Route path="/trading" element={<Trading />} />
          <Route path="/trading/:id" element={<DeploymentView />} />
          <Route path="/data" element={<DataPage />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </div>
  );
}

function NotFound() {
  const nav = useNavigate();
  return <div className="empty">Page not found. <button onClick={() => nav("/")}>Go to overview</button></div>;
}

function KillSwitch() {
  const [on, setOn] = useState<boolean | null>(null);
  const refresh = () => api.get("/api/deployments").then((d) => setOn(d.kill_switch)).catch(() => {});
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 10000);
    return () => clearInterval(t);
  }, []);
  const toggle = async () => {
    if (!on) {
      if (!confirm("KILL SWITCH: stop every strategy, disarm live trading and close all open positions now?")) return;
    }
    const r = await api.post("/api/kill", { on: !on });
    setOn(r.kill_switch);
  };
  return (
    <button className={"kill" + (on ? " on" : "")} onClick={toggle} title="Stops all runners and closes open positions">
      {on ? "Kill switch ON · tap to reset" : "KILL SWITCH"}
    </button>
  );
}
