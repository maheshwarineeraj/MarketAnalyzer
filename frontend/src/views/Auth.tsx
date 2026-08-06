import { useState, type FormEvent } from "react";
import { api, ApiError } from "../lib/api";
import { Button, Card, Field, Note, Spinner } from "../components/ui";
import { Icon } from "../components/Icon";

/** Sign-in, or first-run account creation when no user exists yet. */
export function Auth({ needsSetup, onDone, version }: {
  needsSetup: boolean; onDone: () => void; version: string;
}) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (needsSetup && password !== confirm) {
      setError("The two passwords do not match");
      return;
    }
    setBusy(true);
    try {
      if (needsSetup) {
        await api.setup({ username, password, display_name: displayName || undefined });
      } else {
        await api.login({ username, password });
      }
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
      setBusy(false);
    }
  }

  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <div className="auth-brand">
          <span className="brand-mark"><Icon name="trendUp" size={17} /></span>
          <div>
            <div className="brand-name">Market Analyzer</div>
            <div className="brand-ver">v{version}</div>
          </div>
        </div>

        <Card>
          <h2>{needsSetup ? "Create your account" : "Sign in"}</h2>
          <p className="lede">
            {needsSetup
              ? "This is the first account, so it gets administrator rights. Your data stays on this machine."
              : "Your journal, settings and screens are private to your account."}
          </p>

          {error && <Note tone="fail">{error}</Note>}

          <form onSubmit={submit} className="auth-fields">
            <Field label="Username">
              <input value={username} autoFocus autoComplete="username"
                     onChange={(e) => setUsername(e.target.value)}
                     placeholder="lowercase, no spaces" required />
            </Field>

            {needsSetup && (
              <Field label="Display name" hint="Optional — how you want to be greeted.">
                <input value={displayName} autoComplete="name"
                       onChange={(e) => setDisplayName(e.target.value)} />
              </Field>
            )}

            <Field label="Password"
                   hint={needsSetup ? "At least 8 characters." : undefined}>
              <input type="password" value={password}
                     autoComplete={needsSetup ? "new-password" : "current-password"}
                     onChange={(e) => setPassword(e.target.value)} required />
            </Field>

            {needsSetup && (
              <Field label="Confirm password">
                <input type="password" value={confirm} autoComplete="new-password"
                       onChange={(e) => setConfirm(e.target.value)} required />
              </Field>
            )}

            <Button variant="primary" type="submit" disabled={busy}
                    style={{ justifyContent: "center", width: "100%" }}>
              {busy ? <Spinner /> : <Icon name="arrowRight" size={15} />}
              {needsSetup ? "Create account" : "Sign in"}
            </Button>
          </form>
        </Card>

        <p className="auth-foot">
          Experimental project. Screening output only — <b>not</b> buy or sell
          recommendations, and not investment advice.
        </p>
      </div>
    </div>
  );
}
