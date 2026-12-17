import { type FormEvent, useState } from "react";

import { ConnectThisPc } from "../components/ConnectThisPc";
import { useFleetStore } from "../store/useFleetStore";

export function Login() {
  const login = useFleetStore((state) => state.login);
  const loading = useFleetStore((state) => state.loading);
  const error = useFleetStore((state) => state.error);
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    await login(username.trim(), password);
  };

  return (
    <div className="flex min-h-full items-center justify-center p-6">
      <div className="w-full max-w-sm space-y-3">
        <form
          onSubmit={submit}
          className="w-full rounded-2xl border border-line bg-surface p-6 shadow-strong"
        >
          <div className="mb-6">
            <div className="mb-2 inline-flex h-10 w-10 items-center justify-center rounded-lg bg-accent/15 text-accent-text">
              <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.6}>
                <rect x="3" y="4" width="18" height="12" rx="2" />
                <path d="M8 20h8M12 16v4" strokeLinecap="round" />
              </svg>
            </div>
            <h1 className="text-xl font-semibold text-fg">Fleet Dashboard</h1>
            <p className="mt-1 text-sm text-subtle">Sign in to manage your Windows fleet over SSH.</p>
          </div>

          <label className="mb-3 block text-xs font-medium text-subtle">
            Username
            <input
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm text-fg outline-none focus:border-accent"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
            />
          </label>

          <label className="mb-4 block text-xs font-medium text-subtle">
            Password
            <input
              type="password"
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm text-fg outline-none focus:border-accent"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
            />
          </label>

          {error ? (
            <p className="mb-3 rounded border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>
          ) : null}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-md bg-accent px-4 py-2 text-sm font-semibold text-accent-fg hover:bg-accent/90 disabled:opacity-50"
          >
            {loading ? "Signing in..." : "Sign in"}
          </button>
        </form>

        <ConnectThisPc variant="login" />
      </div>
    </div>
  );
}
