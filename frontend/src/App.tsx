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
import { Mark } from "./components/Mark";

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
  const logout = async () => { await api.post("/api/auth/logout"); load(); };
  const links: [string, string, string][] = [
    ["/", "Overview", "Home"],
    ["/strategies", "Strategies", "Strategies"],
    ["/runs", "Backtests", "Tests"],
    ["/trading", "Paper and live", "Trade"],
    ["/data", "Market data", "Data"],
    ["/settings", "Settings", "Settings"],
  ];
  return (
    <div className="app">
      <header className="header">
        <NavLink to="/" className="brand"><Mark /> Options lab</NavLink>
        <nav className="nav">
          {links.map(([to, label]) => <NavLink key={to} to={to} end={to === "/"}>{label}</NavLink>)}
        </nav>
        <span className="spacer" />
        <KillSwitch />
        <span className="who">{auth.user?.username}</span>
        <button className="ghost small logout" onClick={logout}>Log out</button>
      </header>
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
          <Route path="/settings" element={<Settings user={auth.user?.username} onLogout={logout} />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <nav className="tabbar" aria-label="Sections">
        {links.map(([to, , short]) => <NavLink key={to} to={to} end={to === "/"}>{short}</NavLink>)}
      </nav>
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
      if (!confirm("Kill switch: stop every strategy, disarm live trading and close all open positions now?")) return;
    }
    const r = await api.post("/api/kill", { on: !on });
    setOn(r.kill_switch);
  };
  return (
    <button className={"kill" + (on ? " on" : "")} onClick={toggle} title="Stops every strategy and closes open positions">
      <span className="ring" />{on ? "Kill switch on, tap to reset" : "Kill switch"}
    </button>
  );
}
