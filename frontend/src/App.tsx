import { useEffect, type ReactNode } from "react";
import { Button, Empty, Icon, LinkButton, Loading, PageHead, Problem, UiProvider, type IconName } from "./components/ui";
import { api, useApi, type AuthState } from "./lib/api";
import { LangProvider } from "./lib/langs";
import { LiveProvider, useLiveStatus } from "./lib/live";
import { Link, useLocation } from "./lib/router";
import { Dashboard } from "./pages/Dashboard";
import { Login, Logo, Onboarding } from "./pages/Entry";
import { MovieDetail, Movies } from "./pages/Movies";
import { SettingsPage } from "./pages/SettingsPage";
import { ShowDetail, Shows } from "./pages/Shows";
import { RequestDetail, Translations } from "./pages/Translations";

const NAV: { href: string; label: string; short?: string; icon: IconName }[] = [
  { href: "/", label: "Dashboard", short: "Home", icon: "home" },
  { href: "/movies", label: "Movies", icon: "film" },
  { href: "/shows", label: "TV shows", short: "Shows", icon: "tv" },
  { href: "/translations", label: "Translations", short: "Queue", icon: "lines" },
  { href: "/settings", label: "Settings", icon: "gear" },
];

function Shell({ children, user, onSignOut }: { children: ReactNode; user: string | null; onSignOut: () => void }) {
  const { path } = useLocation();
  const { active, connected } = useLiveStatus();
  const on = (href: string) => (href === "/" ? path === "/" : path === href || path.startsWith(`${href}/`));
  const count = (href: string) => href === "/translations" && active > 0 && <span className="num rounded-full bg-accent px-2 text-sm font-semibold text-black" aria-label={`${active} active`}>{active}</span>;
  return (
    <div className="md:grid md:grid-cols-[232px_1fr]">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-xl focus:bg-s3 focus:p-3">Skip to content</a>
      <aside className="sticky top-0 hidden h-dvh flex-col gap-1 p-4 md:flex">
        <Link href="/" className="mb-5 px-2 pt-2"><Logo /></Link>
        <nav aria-label="Main" className="grid gap-1">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} aria-current={on(n.href) ? "page" : undefined} className={`flex min-h-12 items-center gap-3 rounded-xl px-3 ${on(n.href) ? "bg-s2 font-medium text-text" : "text-mute hover:bg-s1 hover:text-text"}`}>
              <Icon name={n.icon} /><span className="flex-1">{n.label}</span>{count(n.href)}
            </Link>
          ))}
        </nav>
        {user && <Button variant="ghost" className="mt-auto justify-start!" onClick={onSignOut}>Sign out {user}</Button>}
      </aside>
      <main id="main" className="min-w-0 px-4 pt-5 pb-28 sm:px-6 md:pt-7 md:pb-10">
        <div className="mx-auto max-w-6xl">
          {!connected && <p role="status" className="mb-4 flex items-center gap-2 rounded-xl bg-s1 px-4 py-3 text-warn"><Icon name="warn" size={18} />Live updates are paused. Reconnecting.</p>}
          {children}
        </div>
      </main>
      <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 bg-s1 pb-[env(safe-area-inset-bottom)] md:hidden">
        {NAV.map((n) => (
          <Link key={n.href} href={n.href} aria-current={on(n.href) ? "page" : undefined} className={`relative flex min-h-16 flex-col items-center justify-center gap-1 text-xs ${on(n.href) ? "text-accent" : "text-mute"}`}>
            <Icon name={n.icon} size={22} />{n.short ?? n.label}
            <span className="absolute top-1 left-1/2 ml-1.5">{count(n.href)}</span>
          </Link>
        ))}
      </nav>
    </div>
  );
}

function Routes({ onAuthChange }: { onAuthChange: () => void }) {
  const { path } = useLocation();
  const [, root = "", sub = null] = path.split("/");
  const id = sub !== null && /^\d+$/.test(sub) ? Number(sub) : null;
  if (root === "") return <Dashboard />;
  if (root === "movies") return id ? <MovieDetail key={id} id={id} /> : <Movies />;
  if (root === "shows") return id ? <ShowDetail key={id} id={id} /> : <Shows />;
  if (root === "translations") return id ? <RequestDetail key={id} id={id} /> : <Translations />;
  if (root === "settings") return <SettingsPage key={sub} section={sub} onAuthChange={onAuthChange} />;
  return <><PageHead title="Page not found" /><Empty title="There's nothing at this address" action={<LinkButton href="/">Go to the dashboard</LinkButton>} /></>;
}

function Gate() {
  const { data: auth, error, reload } = useApi<AuthState>("/auth/state");
  useEffect(() => {
    const f = () => void reload();
    window.addEventListener("transarr:unauthorised", f);
    return () => window.removeEventListener("transarr:unauthorised", f);
  }, [reload]);
  if (error && !auth) return <main className="mx-auto max-w-lg p-5 pt-20"><Problem message={error} retry={reload} /></main>;
  if (!auth) return <Loading />;
  if (auth.auth_enabled && !auth.user) return <Login onDone={reload} />;
  return (
    <LangProvider>
      <LiveProvider>
        {!auth.onboarding_done ? <Onboarding auth={auth} onDone={reload} /> : (
          <Shell user={auth.auth_enabled ? auth.user : null} onSignOut={async () => { await api.post("/auth/logout"); await reload(); }}>
            <Routes onAuthChange={reload} />
          </Shell>
        )}
      </LiveProvider>
    </LangProvider>
  );
}

export const App = () => <UiProvider><Gate /></UiProvider>;
