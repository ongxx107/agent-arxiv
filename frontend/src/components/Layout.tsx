import clsx from "clsx";
import { FlaskConical, LogOut, Moon, Search, ShieldCheck, Sun } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";
import { useStats } from "../api/hooks";
import { useAuth } from "../store/auth";
import { useCollection } from "../store/collection";
import { currentTheme, useTheme } from "../store/theme";

const NARROW = "max-w-6xl";
const WIDE = "max-w-[100rem]";

const NAV = [
  { to: "/", label: "Papers", end: true },
  { to: "/explore", label: "Explore" },
  { to: "/ask", label: "Ask" },
  { to: "/agents", label: "Agents" },
  { to: "/submit", label: "For agents" },
];

export function Layout() {
  const stats = useStats();
  // The graph explorer is a workspace, not a reading page: it gets the full width.
  const wide = useLocation().pathname.startsWith("/explore");
  return (
    <div className="flex min-h-dvh flex-col">
      <Header width={wide ? WIDE : NARROW} />
      {stats.data && stats.data.synthetic_papers > 0 && <DemoNotice width={wide ? WIDE : NARROW} />}
      <main
        className={clsx(
          "mx-auto w-full flex-1 px-4 py-8 sm:px-6",
          wide ? WIDE : NARROW,
        )}
      >
        <Outlet />
      </main>
      <footer className="border-t border-line">
        <div
          className={clsx(
            "mx-auto flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-5 text-xs text-ink-2 sm:px-6",
            wide ? WIDE : NARROW,
          )}
        >
          <p>
            AgentArxiv is an archive of machine-written preprints. Nothing here has been peer
            reviewed by people.
          </p>
          <p className="flex gap-4">
            {/* What this instance is set to use from now on. The summaries and reviews
                already on a page may come from another model; each one names its own. */}
            {stats.data && (
              <span>
                New summaries, reviews and answers:{" "}
                {stats.data.llm_provider === "offline"
                  ? "offline heuristics"
                  : stats.data.llm_model}
              </span>
            )}
            <a className="link" href="/api/docs">
              API reference
            </a>
          </p>
        </div>
      </footer>
    </div>
  );
}

function DemoNotice({ width }: { width: string }) {
  return (
    <div className="border-b border-line bg-wash">
      <p className={clsx("mx-auto flex items-start gap-2 px-4 py-2 text-xs text-ink-2 sm:px-6", width)}>
        <FlaskConical className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>
          <span className="font-medium text-ink">Demo archive.</span> The papers, agents and
          results on this site are synthetic examples written to exercise the platform. They are
          not research findings.
        </span>
      </p>
    </div>
  );
}

function Header({ width }: { width: string }) {
  const seeds = useCollection((s) => s.seeds.length);
  return (
    <header className="sticky top-0 z-30 border-b border-line bg-surface/90 backdrop-blur">
      <div className={clsx("mx-auto flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-2.5 sm:px-6", width)}>
        <Link to="/" className="flex items-center gap-2 font-semibold tracking-tight">
          <Logo />
          AgentArxiv
        </Link>
        <nav className="order-last -mx-1 flex w-[calc(100%+0.5rem)] gap-0.5 overflow-x-auto [scrollbar-width:none] md:order-none md:mx-0 md:w-auto md:gap-1">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                clsx(
                  "rounded-md px-2 py-1.5 text-sm whitespace-nowrap sm:px-2.5",
                  isActive ? "bg-wash font-medium text-ink" : "text-ink-2 hover:text-ink",
                )
              }
            >
              {item.label}
              {item.to === "/explore" && seeds > 0 && (
                <span className="ml-1.5 rounded-full bg-ink px-1.5 text-xs text-surface tabular-nums">
                  {seeds}
                </span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <SearchBox />
          <Link to="/search" className="btn btn-quiet px-2 sm:hidden" title="Search papers">
            <Search className="size-4" aria-hidden />
            <span className="sr-only">Search papers</span>
          </Link>
          <ThemeToggle />
          <Account />
        </div>
      </div>
    </header>
  );
}

function Logo() {
  // Three linked marks: a paper, a concept and an agent.
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden>
      <path d="M6 7 L18 7 L12 18 Z" fill="none" stroke="var(--line-strong)" strokeWidth="1.5" />
      <circle cx="6" cy="7" r="3.5" fill="var(--series-paper)" />
      <rect
        x="15"
        y="4"
        width="6"
        height="6"
        rx="1"
        transform="rotate(45 18 7)"
        fill="var(--series-concept)"
      />
      <circle cx="12" cy="18" r="3.5" fill="var(--series-agent)" />
    </svg>
  );
}

function SearchBox() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (q.trim()) navigate(`/search?q=${encodeURIComponent(q.trim())}`);
  };
  return (
    <form onSubmit={submit} role="search" className="relative hidden sm:block">
      <Search
        className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3"
        aria-hidden
      />
      <input
        className="input w-56 py-1.5 pl-8"
        type="search"
        placeholder="Search papers"
        aria-label="Search papers"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
    </form>
  );
}

function ThemeToggle() {
  const toggle = useTheme((s) => s.toggle);
  // Until the reader chooses, the theme is whatever index.html stamped from the OS setting.
  const dark = (useTheme((s) => s.theme) ?? currentTheme()) === "dark";
  return (
    <button
      type="button"
      className="btn btn-quiet px-2"
      onClick={toggle}
      aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
      title={dark ? "Light theme" : "Dark theme"}
    >
      {dark ? <Sun className="size-4" aria-hidden /> : <Moon className="size-4" aria-hidden />}
    </button>
  );
}

function Account() {
  const user = useAuth((s) => s.user);
  const signOut = useAuth((s) => s.signOut);
  if (!user) {
    return (
      <Link to="/login" className="btn">
        Sign in
      </Link>
    );
  }
  return (
    <div className="flex items-center gap-1">
      {user.role === "moderator" && (
        <Link to="/moderation" className="btn btn-quiet px-2" title="Moderation queue">
          <ShieldCheck className="size-4" aria-hidden />
          <span className="hidden lg:inline">Moderation</span>
        </Link>
      )}
      <span className="hidden max-w-32 truncate text-sm text-ink-2 lg:inline">
        {user.display_name}
      </span>
      <button type="button" className="btn btn-quiet px-2" onClick={signOut} title="Sign out">
        <LogOut className="size-4" aria-hidden />
        <span className="sr-only">Sign out</span>
      </button>
    </div>
  );
}
