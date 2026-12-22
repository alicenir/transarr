import { useEffect, type ReactNode } from "react";
import { Button, Empty, Icon, LinkButton, Loading, PageHead, Problem, UiProvider } from "./components/ui";
import { api, useApi, type AuthState } from "./lib/api";
import { LangProvider, TargetProvider, useTarget } from "./lib/langs";
import { LiveProvider, useLiveStatus } from "./lib/live";
import { Link, useLocation } from "./lib/router";
import { BulkPage } from "./pages/Bulk";
import { Login, Logo, Onboarding } from "./pages/Entry";
import { LibraryPage } from "./pages/Library";
import { LogPage } from "./pages/Log";
import { StatsPage } from "./pages/Stats";
import { QueuePage } from "./pages/Queue";
import { ReviewPage } from "./pages/Review";
import { ScreensPage } from "./pages/Screens";
import { SettingsPage } from "./pages/SettingsPage";
import { TasksPage } from "./pages/Tasks";
import { TitlePage } from "./pages/Title";

function useNav() {
  const { path } = useLocation();
  const { rtl, rtlName } = useTarget();
  const { active, failures } = useLiveStatus();
  const items = [
    { href: "/", label: "Library", on: ["", "movie", "show", "translate"] },
    { href: "/queue", label: "Queue", on: ["queue", "check"], badge: active || null, tone: "bg-accent text-deep", hint: `${active} in the queue` },
    { href: "/stats", label: "Stats", on: ["stats"], wide: true }, // phones reach it from Tasks
    { href: "/tasks", label: "Tasks", on: ["tasks", "log"], badge: failures || null, tone: "bg-bad text-on-bad", hint: `${failures} failed` },
    ...(rtl ? [{ href: "/screens", label: rtlName, on: ["screens"] }] : []),
    { href: "/settings", label: "Settings", on: ["settings"] },
  ];
  const root = path.split("/")[1] ?? "";
  return items.map((i) => ({ badge: null, tone: "", hint: "", wide: false, ...i, current: i.on.includes(root), phoneCurrent: i.on.includes(root) || (i.href === "/tasks" && root === "stats") }));
}
const Badge = ({ n, tone, hint }: { n: number; tone: string; hint: string }) => <span aria-label={hint} className={`num rounded-full px-2 text-sm leading-6 font-semibold ${tone}`}>{n > 999 ? "999+" : n}</span>;

function Shell({ children, user, onSignOut }: { children: ReactNode; user: string | null; onSignOut: () => void }) {
  const nav = useNav();
  const { connected } = useLiveStatus();
  return (
    <>
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-ctl focus:bg-s3 focus:p-3">Skip to content</a>
      <div className="md:sticky md:top-0 md:z-30 md:bg-ink/80 md:shadow-[inset_0_-1px_0_rgb(255_255_255/0.06)] md:backdrop-blur-xl">
      <header className="mx-auto flex max-w-[1440px] items-center gap-7 px-4 pt-4 pb-1 sm:px-10 sm:py-4">
        <Link href="/" aria-label="TransArr, your library" className="inline-flex min-h-12 items-center"><Logo /></Link>
        <nav aria-label="Main" className="hidden flex-1 gap-1 md:flex">
          {nav.map((n) => (
            <Link key={n.href} href={n.href} aria-current={n.current ? "page" : undefined} className={`inline-flex min-h-12 items-center gap-2 rounded-ctl px-[18px] font-medium ${n.current ? "bg-s2 text-white" : "text-mute hover:text-text"}`}>
              {n.label}{n.badge !== null && <Badge n={n.badge} tone={n.tone} hint={n.hint} />}
            </Link>
          ))}
        </nav>
        {user && <Button variant="ghost" className="ml-auto" onClick={onSignOut}>Sign out</Button>}
      </header>
      </div>
      <main id="main" className="mx-auto flex max-w-[1440px] flex-col gap-6 px-4 pt-3 pb-32 sm:px-10 md:pt-6 md:pb-12">
        {!connected && <p role="status" className="flex items-center gap-2 rounded-ctl bg-s1 px-4 py-3 text-warn"><Icon name="warn" size={18} />Live updates are paused. Reconnecting.</p>}
        {children}
      </main>
      <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 grid auto-cols-fr grid-flow-col bg-ink/90 px-2 shadow-[inset_0_1px_0_rgb(255_255_255/0.06)] backdrop-blur-xl pt-1 pb-[max(8px,env(safe-area-inset-bottom))] md:hidden">
        {nav.filter((n) => !n.wide).map((n) => (
          <Link key={n.href} href={n.href} aria-current={n.phoneCurrent ? "page" : undefined} className={`relative flex min-h-13 items-center justify-center text-sm ${n.phoneCurrent ? "font-semibold text-white" : "text-mute"}`}>
            {n.label}
            {n.badge !== null && <span aria-label={n.hint} className={`absolute top-2 left-[calc(50%+24px)] h-2.5 w-2.5 rounded-full ${n.tone}`} />}
          </Link>
        ))}
      </nav>
    </>
  );
}

function Routes({ onAuthChange }: { onAuthChange: () => void }) {
  const { path } = useLocation();
  const [, root = "", sub = null] = path.split("/");
  const id = sub !== null && /^\d+$/.test(sub) ? Number(sub) : null;
  if (root === "") return <LibraryPage />;
  if ((root === "movie" || root === "show") && id) return <TitlePage key={`${root}${id}`} kind={root} id={id} />;
  if (root === "translate") return <BulkPage />;
  if (root === "queue") return <QueuePage />;
  if (root === "check" && id) return <ReviewPage key={id} id={id} />;
  if (root === "tasks") return <TasksPage />;
  if (root === "stats") return <StatsPage />;
  if (root === "log") return <LogPage />;
  if (root === "screens") return <ScreensPage />;
  if (root === "settings") return <SettingsPage key={sub} section={sub} onAuthChange={onAuthChange} />;
  return <><PageHead title="Page not found" /><Empty title="There's nothing at this address" action={<LinkButton href="/" variant="primary">Open your library</LinkButton>} /></>;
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
          <TargetProvider>
            <Shell user={auth.auth_enabled ? auth.user : null} onSignOut={async () => { await api.post("/auth/logout"); await reload(); }}>
              <Routes onAuthChange={reload} />
            </Shell>
          </TargetProvider>
        )}
      </LiveProvider>
    </LangProvider>
  );
}

export const App = () => <UiProvider><Gate /></UiProvider>;
