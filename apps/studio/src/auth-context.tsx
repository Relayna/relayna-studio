import type { FormEvent, ReactNode } from "react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { fetchStudioSession, logoutStudio, setStudioCsrfToken, StudioApiError } from "./api";
import type { StudioMember } from "./types";
import { StudioBrandLogo, StudioThemeProvider } from "./studio-theme";

type AuthContextValue = {
  user: StudioMember;
  isAdmin: boolean;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function AuthSurface({ title, body, action }: { title: string; body: string; action?: ReactNode }) {
  return (
    <main className="studio-auth-shell">
      <section className="studio-auth-card">
        <picture>
          <StudioBrandLogo />
        </picture>
        <span className="studio-auth-eyebrow">Make distributed work visible.</span>
        <h1>{title}</h1>
        <p>{body}</p>
        {action}
      </section>
    </main>
  );
}

export function SignOutButton({ signOut, className }: { signOut: () => Promise<void>; className?: string }) {
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");
  async function submit() {
    setState("busy");
    try {
      await signOut();
    } catch {
      setState("failed");
    }
  }
  return (
    <div>
      <button type="button" className={className} disabled={state === "busy"} onClick={() => void submit()}>Sign out</button>
      {state === "failed" && <div role="alert">Sign out failed. Try again.</div>}
    </div>
  );
}

function OperatorLogin({ onSignedIn }: { onSignedIn: () => Promise<void> }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/studio/auth/login", {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": "operator-login" },
        body: JSON.stringify({ token }), signal: AbortSignal.timeout(20_000),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || "Unable to sign in.");
      setToken("");
      await onSignedIn();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Unable to sign in.");
    } finally { setBusy(false); }
  }
  return <form onSubmit={(event) => void submit(event)} className="studio-stack-sm">
    <label htmlFor="operator-token">Operator token</label>
    <input id="operator-token" type="password" required maxLength={4096} autoComplete="current-password" value={token} onChange={(event) => setToken(event.target.value)} style={{ width: "100%", boxSizing: "border-box", padding: "12px", borderRadius: "8px", border: "1px solid var(--studio-border-strong)", background: "var(--studio-surface-strong)", color: "var(--studio-text)" }} />
    {error && <p role="alert">{error}</p>}
    <button className="studio-auth-button" disabled={busy} type="submit">{busy ? "Signing in…" : "Sign in"}</button>
  </form>;
}

export function StudioAuthProvider({ children }: { children: ReactNode }) {
  const callbackError = new URLSearchParams(window.location.search).get("auth_error");
  const [authMode, setAuthMode] = useState("entra");
  const [user, setUser] = useState<StudioMember | null>(null);
  const [loading, setLoading] = useState(true);
  const [signedOut, setSignedOut] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [permissionMessage, setPermissionMessage] = useState<string | null>(null);
  const pendingSession = useRef<ReturnType<typeof fetchStudioSession> | null>(null);

  const loadSession = useCallback(async (background = false) => {
    // Share a read only until this session ends, even if the response arrives after logout.
    if (pendingSession.current) return;
    const request = fetchStudioSession();
    pendingSession.current = request;
    // Permission refreshes must preserve the mounted workspace and its inputs.
    if (!background) {
      setLoading(true);
      setPermissionMessage(null);
    }
    setError(null);
    try {
      const session = await request;
      if (pendingSession.current !== request) return;
      setStudioCsrfToken(session.csrf_token);
      setUser(session.user);
      setAuthMode(session.auth_mode || "entra");
      setSignedOut(false);
    } catch (fetchError) {
      if (pendingSession.current !== request) return;
      setStudioCsrfToken(null);
      setUser(null);
      if (fetchError instanceof StudioApiError && fetchError.status === 401) {
        setAuthMode(fetchError.authMode || "entra");
        setSignedOut(true);
      } else {
        setError(fetchError instanceof Error ? fetchError.message : "Unable to load the Studio session.");
      }
    } finally {
      if (pendingSession.current === request) {
        pendingSession.current = null;
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadSession();
    return () => { pendingSession.current = null; };
  }, [loadSession]);

  useEffect(() => {
    function handleApiError(event: Event) {
      const detail = (event as CustomEvent<{ status?: number; input?: string; message?: string; authMode?: string }>).detail;
      // Session failures are handled by the current loadSession request above.
      if (detail?.input === "/studio/auth/session" || signedOut) return;
      const status = detail?.status;
      if (status === 401) {
        pendingSession.current = null;
        setStudioCsrfToken(null);
        setUser(null);
        if (detail?.authMode === "operator") {
          setAuthMode("operator");
          setSignedOut(true);
        } else {
          const returnTo = encodeURIComponent(window.location.pathname + window.location.search);
          window.location.assign(`/studio/auth/login?return_to=${returnTo}`);
        }
      }
      if (status === 403) {
        setPermissionMessage(detail?.message || "You do not have permission to perform that action.");
        void loadSession(true);
      }
    }
    window.addEventListener("relayna:api-error", handleApiError);
    return () => window.removeEventListener("relayna:api-error", handleApiError);
  }, [loadSession, signedOut]);

  const value = useMemo<AuthContextValue | null>(
    () =>
      user
        ? {
            user,
            isAdmin: user.role === "admin" && user.status === "active",
            async signOut() {
              await logoutStudio();
              pendingSession.current = null;
              setStudioCsrfToken(null);
              setUser(null);
              setPermissionMessage(null);
              setError(null);
              setSignedOut(true);
            },
          }
        : null,
    [user],
  );

  function retrySession() {
    if (callbackError) {
      const url = new URL(window.location.href);
      url.searchParams.delete("auth_error");
      window.history.replaceState(window.history.state, "", url);
    }
    void loadSession();
  }

  let content: ReactNode;
  if (loading) {
    content = <AuthSurface title="Signing you in" body="Checking your secure Studio session…" />;
  } else if ((error || callbackError) && !user) {
    content = <AuthSurface title="Authorization error" body={error || callbackError || "Unable to authorize Studio."} action={<button className="studio-auth-button" onClick={retrySession}>Try again</button>} />;
  } else if (signedOut || !user) {
    content = (
      <AuthSurface
        title="Sign in to Studio"
        body={authMode === "operator" ? "Enter the operator token to access this Studio." : "Use your organization’s Microsoft Entra account to continue."}
        action={authMode === "operator" ? <OperatorLogin onSignedIn={loadSession} /> : <a className="studio-auth-button" href={`/studio/auth/login?return_to=${encodeURIComponent(window.location.pathname + window.location.search)}`}>Sign in with Microsoft Entra</a>}
      />
    );
  } else if (user.status === "pending") {
    content = <AuthSurface title="Access pending" body="A Studio administrator must approve your account before you can continue." action={value && <SignOutButton className="studio-auth-button" signOut={value.signOut} />} />;
  } else if (user.status === "blocked") {
    content = <AuthSurface title="Access blocked" body="Your Studio account has been blocked. Contact a Studio administrator." action={value && <SignOutButton className="studio-auth-button" signOut={value.signOut} />} />;
  } else {
    content = (
      <AuthContext.Provider value={value}>
        {permissionMessage ? (
          <div className="studio-permission-banner" role="alert">
            <span>{permissionMessage}</span>
            <button type="button" onClick={() => setPermissionMessage(null)}>Dismiss</button>
          </div>
        ) : null}
        {children}
      </AuthContext.Provider>
    );
  }
  return <StudioThemeProvider forceLight={loading || signedOut || !user || user.status !== "active"}>{content}</StudioThemeProvider>;
}

export function useStudioAuth() {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error("useStudioAuth must be used within StudioAuthProvider.");
  }
  return value;
}
