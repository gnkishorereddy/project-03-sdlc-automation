import React, { useEffect, useId, useState } from "react";
import "./auth.css";

type User = { username: string; expires_at: number };
const key = "sdlc-token";

function PasswordField({ label, ...input }: React.ComponentProps<"input"> & { label: string }) {
  const id = useId();
  const [visible, setVisible] = useState(false);
  const toggleLabel = `${visible ? "Hide" : "Show"} ${label.toLowerCase()}`;
  return (
    <div className="password-field">
      <label htmlFor={id}>{label}</label>
      <div className="password-control">
        <input {...input} id={id} type={visible ? "text" : "password"} />
        <button className="password-toggle" type="button" aria-label={toggleLabel}
          aria-controls={id} title={toggleLabel} onClick={() => setVisible((shown) => !shown)}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6S2 12 2 12Z" />
            <circle cx="12" cy="12" r="2.5" />
            {visible && <path d="m3 3 18 18" />}
          </svg>
        </button>
      </div>
    </div>
  );
}

export async function authorizedFetch(path: string, options: RequestInit = {}) {
  const token = sessionStorage.getItem(key);
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", "Bearer " + token);
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && token && token === sessionStorage.getItem(key)) {
    window.dispatchEvent(new Event("session-ended"));
  }
  return response;
}

export function ProtectedRoute({ children }: {
  children: (props: { username: string; logout: () => void }) => React.ReactNode;
}) {
  const [user, setUser] = useState<User | null>(null);
  const [busy, setBusy] = useState(!!sessionStorage.getItem(key));
  const [message, setMessage] = useState("");
  const [signup, setSignup] = useState(false);
  const [verificationFailed, setVerificationFailed] = useState(false);
  const [verificationAttempt, setVerificationAttempt] = useState(0);

  function clearSession(reason: string) {
    sessionStorage.removeItem(key);
    document.documentElement.dataset.theme = "dark";
    setUser(null);
    setVerificationFailed(false);
    setMessage(reason);
  }

  useEffect(() => {
    let active = true;
    const expired = () => clearSession("Your session ended. Please sign in again.");
    window.addEventListener("session-ended", expired);
    if (sessionStorage.getItem(key)) {
      setBusy(true);
      authorizedFetch("/auth/me")
        .then(async (response) => {
          if (response.status === 401) return;
          if (!response.ok) throw Error();
          const current = await response.json();
          if (active && sessionStorage.getItem(key)) setUser(current);
        })
        .catch(() => {
          if (active) {
            setVerificationFailed(true);
            setMessage("Could not check your session. Try again.");
          }
        })
        .finally(() => { if (active) setBusy(false); });
    }
    return () => {
      active = false;
      window.removeEventListener("session-ended", expired);
    };
  }, [verificationAttempt]);

  useEffect(() => {
    if (!user) return;
    const timer = window.setTimeout(
      () => clearSession("Session expired. Please sign in again."),
      user.expires_at * 1000 - Date.now(),
    );
    return () => window.clearTimeout(timer);
  }, [user]);

  async function logout() {
    const request = authorizedFetch("/auth/logout", { method: "POST" });
    clearSession("");
    setBusy(true);
    try {
      const response = await request;
      if (!response.ok && response.status !== 401) throw Error();
    } catch {
      setMessage("Signed out locally. The server could not confirm logout.");
    } finally {
      setBusy(false);
    }
  }

  async function login(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (signup && form.get("password") !== form.get("confirm")) {
      return setMessage("Passwords do not match.");
    }
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(signup ? "/auth/signup" : "/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: form.get("username"), password: form.get("password") }),
      });
      if (response.status === 401) return setMessage("Incorrect username or password.");
      if (response.status === 409) return setMessage("Username already taken. Choose another or sign in.");
      if (response.status === 422) {
        const { detail } = await response.json();
        return setMessage(typeof detail === "string" ? detail : "Check your username and password.");
      }
      if (!response.ok) throw Error();
      const session = await response.json();
      sessionStorage.setItem(key, session.access_token);
      setVerificationFailed(false);
      setSignup(false);
      setUser({ username: session.username, expires_at: session.expires_at });
    } catch {
      setMessage("Check the API connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  if (user) return children({ username: user.username, logout });
  return (
    <div className="login-screen">
      <form className="login-card" key={signup ? "signup" : "login"} onSubmit={login}>
        <div className="login-brand">
          <img alt="" width="44" height="44" src="/workbench/favicon.svg" />
          SDLC Workbench
        </div>
        <h1>{signup ? "Create account" : "Sign in"}</h1>
        <p>{signup ? "Join the shared classroom workspace." : "Access your projects and review workflows."}</p>
        <label>Username
          <input name="username" autoComplete="username" required autoFocus
            minLength={signup ? 3 : undefined} maxLength={signup ? 32 : undefined} />
        </label>
        <PasswordField label="Password" name="password" autoComplete={signup ? "new-password" : "current-password"}
          minLength={signup ? 8 : undefined} maxLength={signup ? 128 : undefined}
          placeholder={signup ? "At least 8 characters" : undefined} required />
        {signup && <PasswordField label="Confirm password" name="confirm" autoComplete="new-password" required />}
        {message && <div role="alert">{message}</div>}
        {verificationFailed && <button type="button" disabled={busy} onClick={() => {
          setMessage("");
          setVerificationFailed(false);
          setVerificationAttempt((attempt) => attempt + 1);
        }}>Retry session check</button>}
        <button type="submit" disabled={busy}>{busy ? "Please wait…" : signup ? "Create account" : "Sign in"}</button>
        <div className="auth-switch">
          {signup ? "Already have an account?" : "New here?"}{" "}
          <button type="button" disabled={busy} onClick={() => {
            setMessage("");
            setSignup(!signup);
          }}>{signup ? "Sign in" : "Sign up"}</button>
        </div>
      </form>
    </div>
  );
}
