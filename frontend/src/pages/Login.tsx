import { useState } from "react";
import { api } from "../api";
import { Mark } from "../components/Mark";

export default function Login({ setupNeeded, onDone }: { setupNeeded: boolean; onDone: () => void }) {
  const [username, setUsername] = useState("aijaz");
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [code, setCode] = useState("");
  const [totp, setTotp] = useState("");
  const [needTotp, setNeedTotp] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    try {
      if (setupNeeded) {
        if (password !== password2) throw new Error("The two passwords are different");
        await api.post("/api/auth/setup", { setup_code: code, username, password });
        onDone();
      } else {
        const r = await api.post("/api/auth/login", { username, password, totp: totp || undefined });
        if (r.totp_required) setNeedTotp(true);
        else onDone();
      }
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login card">
      <div className="brand"><Mark /> Options lab</div>
      <h1>{setupNeeded ? "Set up your account" : "Log in"}</h1>
      <p className="sub" style={{ marginBottom: 14 }}>
        {setupNeeded ? "Use the one-time setup code from the app's Docker Manager logs." : "Nifty and Sensex option strategies"}
      </p>
      <form className="stack" onSubmit={submit}>
        {setupNeeded && <label>Setup code<input value={code} onChange={(e) => setCode(e.target.value)} autoFocus /></label>}
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
          autoComplete={setupNeeded ? "new-password" : "current-password"} /></label>
        {setupNeeded && <label>Password again<input type="password" value={password2}
          onChange={(e) => setPassword2(e.target.value)} autoComplete="new-password" /></label>}
        {needTotp && <label>Authenticator code<input value={totp} onChange={(e) => setTotp(e.target.value)} autoFocus
          inputMode="numeric" autoComplete="one-time-code" /></label>}
        {err && <div className="alert">{err}</div>}
        <button className="primary" disabled={busy}>{setupNeeded ? "Create account" : "Log in"}</button>
      </form>
    </div>
  );
}
