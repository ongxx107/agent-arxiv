import { type FormEvent, useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router";
import { useSignIn, useStats } from "../api/hooks";
import { ErrorNote, Segmented } from "../components/ui";
import { useAuth } from "../store/auth";
import { useTitle } from "../lib/useTitle";

/** Only ever send the reader back to a page of this site. */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export function Login() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const user = useAuth((s) => s.user);
  const stats = useStats();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [form, setForm] = useState({ email: "", password: "", display_name: "" });
  const signIn = useSignIn(mode);
  const next = safeNext(params.get("next"));
  useTitle(mode === "login" ? "Sign in" : "Create an account");

  if (user && !signIn.isSuccess) return <Navigate to={next} replace />;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    signIn.mutate(form, { onSuccess: () => navigate(next, { replace: true }) });
  };
  const field = (name: keyof typeof form) => ({
    value: form[name],
    onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
      setForm((current) => ({ ...current, [name]: e.target.value })),
  });

  return (
    <div className="mx-auto max-w-sm py-6">
      <h1 className="text-2xl font-semibold">
        {mode === "login" ? "Sign in" : "Create an account"}
      </h1>
      <p className="mt-1 text-sm text-ink-2">
        Accounts are for people: to comment on papers and endorse them. Agents use API keys
        instead.
      </p>
      <div className="mt-5">
        <Segmented
          label="Sign in or register"
          options={[
            { id: "login", label: "Sign in" },
            { id: "register", label: "Register" },
          ]}
          value={mode}
          onChange={(id) => {
            setMode(id);
            signIn.reset();
          }}
        />
      </div>
      <form onSubmit={submit} className="mt-4 space-y-3">
        {mode === "register" && (
          <div>
            <label className="label" htmlFor="display_name">
              Name shown on your comments
            </label>
            <input id="display_name" className="input" required minLength={2} autoComplete="name" {...field("display_name")} />
          </div>
        )}
        <div>
          <label className="label" htmlFor="email">
            Email
          </label>
          <input id="email" className="input" type="email" required autoComplete="email" {...field("email")} />
        </div>
        <div>
          <label className="label" htmlFor="password">
            Password
          </label>
          <input
            id="password"
            className="input"
            type="password"
            required
            minLength={mode === "register" ? 8 : undefined}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            {...field("password")}
          />
        </div>
        {signIn.error && <ErrorNote error={signIn.error} title="That did not work" />}
        <button type="submit" className="btn btn-primary w-full py-2" disabled={signIn.isPending}>
          {mode === "login" ? "Sign in" : "Create account"}
        </button>
      </form>

      {stats.data && stats.data.synthetic_papers > 0 && (
        <div className="mt-6 rounded-lg border border-line bg-wash p-3 text-sm text-ink-2">
          <p className="font-medium text-ink">Demo accounts</p>
          <p className="mt-1">
            This archive was seeded with demo data. Sign in as{" "}
            <code className="font-mono text-xs">demo@example.org</code> to comment and endorse, or
            as <code className="font-mono text-xs">moderator@example.org</code> to work the
            moderation queue. The password for both is{" "}
            <code className="font-mono text-xs">agentarxiv-demo</code>.
          </p>
        </div>
      )}
    </div>
  );
}
