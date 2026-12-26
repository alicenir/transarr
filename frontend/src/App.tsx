import { useEffect, useRef, useState, type ReactNode } from "react";
import { Bar, Empty, Icon, LinkButton, Loading, PageHead, Problem, UiProvider, type IconName } from "./components/ui";
import { api, useApi, type AuthState, type Settings, type Status } from "./lib/api";
import { applyTheme } from "./lib/theme";
import { LangProvider, TargetProvider, useTarget } from "./lib/langs";
import { LiveProvider, useLive, useLiveStatus } from "./lib/live";
import { Link, useLocation } from "./lib/router";
import { BulkPage } from "./pages/Bulk";
import { ReleaseNotesWindow } from "./components/ReleaseNotes";
import { Login, Logo } from "./pages/Entry";
import { LibraryPage } from "./pages/Library";
import { GuidePage } from "./pages/Guide";
import { LogPage } from "./pages/Log";
import { StartPage } from "./pages/Start";
import { StatsPage } from "./pages/Stats";
import { QueuePage } from "./pages/Queue";
import { ReviewPage } from "./pages/Review";
import { ScreensPage } from "./pages/Screens";
import { SettingsPage } from "./pages/SettingsPage";
import { TasksPage } from "./pages/Tasks";
import { TitlePage } from "./pages/Title";

type NavItem = { href: string; label: string; icon: IconName; on: string[]; badge?: number; tone?: string; hint?: string; group: "main" | "system" };

function useNav() {
  const { path } = useLocation();
  const { rtl, rtlName } = useTarget();
  const { active, failures } = useLiveStatus();
  const items: NavItem[] = [
    { href: "/", label: "Library", icon: "grid", on: ["", "movie", "show", "translate"], group: "main" },
    { href: "/queue", label: "Queue", icon: "list", on: ["queue", "check"], badge: active, tone: "bg-accent text-deep", hint: `${active} in the queue`, group: "main" },
    { href: "/stats", label: "Stats", icon: "chart", on: ["stats"], group: "main" },
    ...(rtl ? [{ href: "/screens", label: rtlName, icon: "tv", on: ["screens"], group: "main" } as NavItem] : []),
    { href: "/tasks", label: "Tasks", icon: "clock", on: ["tasks"], group: "system" },
    { href: "/log", label: "Log", icon: "doc", on: ["log"], badge: failures, tone: "bg-bad text-on-bad", hint: `${failures} failed`, group: "system" },
    { href: "/settings", label: "Settings", icon: "gear", on: ["settings"], group: "system" },
    { href: "/guide", label: "Guide", icon: "book", on: ["guide"], group: "system" },
  ];
  const root = path.split("/")[1] ?? "";
  return { root, items: items.map((i) => ({ ...i, current: i.on.includes(root) })) };
}
const Badge = ({ n, tone, hint }: { n: number; tone: string; hint: string }) => <span aria-label={hint} className={`num rounded-chip px-2 text-sm leading-6 font-semibold ${tone}`}>{n > 999 ? "999+" : n}</span>;

/** The version, and this month's spending when a budget is set. */
function useFoot() {
  const { active } = useLiveStatus();
  const { data, reload } = useApi<Status>("/status");
  useEffect(() => { void reload(); }, [active, reload]);
  useEffect(() => {
    const f = () => void reload();
    window.addEventListener("transarr:settings", f);
    return () => window.removeEventListener("transarr:settings", f);
  }, [reload]);
  return data;
}

/** A newer version is out, or this one was just installed. */
function VersionNote({ status }: { status: Status | null }) {
  const [notes, setNotes] = useState(false);
  const look = "press block w-full rounded-ctl bg-info-bg p-3.5 text-left text-sm font-medium text-info";
  return (<>
    {status?.updating ? <p role="status" className="rounded-ctl bg-info-bg p-3.5 text-sm font-medium text-info">Updating to {status.updating}. TransArr is away for a few minutes, then this page opens again.</p>
      : status?.update ? <Link href="/settings/system" className={look}>Version {status.update} is out</Link>
      : status?.whats_new && <button type="button" aria-haspopup="dialog" onClick={() => setNotes(true)} className={look}>What's new in {status.version}</button>}
    {notes && <ReleaseNotesWindow onClose={() => setNotes(false)} />}
  </>);
}

function Foot() {
  const data = useFoot();
  const out = <VersionNote status={data} />;
  const b = data?.budget;
  if (!b) return out;
  const tone = b.over ? "bg-bad" : b.near ? "bg-warn" : "bg-accent";
  return (<>
    {out}
    <Link href="/settings/automation" className="press flex flex-col gap-2 rounded-ctl bg-s1 p-3.5 text-sm hover:bg-s2">
      <span className="flex items-baseline justify-between gap-2"><span className="text-soft">This month</span><span className="num font-medium">${b.spent.toFixed(2)} <span className="text-mute">of ${b.limit.toFixed(0)}</span></span></span>
      <Bar value={b.pct} tone={tone} label="Monthly budget used" />
      {(b.near || b.over) && <span className={b.over ? "text-bad" : "text-warn"}>{b.over ? (b.stops === "everything" ? "Budget spent. The queue is paused." : "Budget spent. Automatic translation waits.") : `${Math.round(b.pct)}% used`}</span>}
    </Link>
  </>);
}

function SideMenu({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const { items } = useNav();
  const link = (n: (typeof items)[number]) => (
    <Link key={n.href} href={n.href} aria-current={n.current ? "page" : undefined} className={`press flex min-h-12 items-center gap-3 rounded-ctl px-3.5 font-medium ${n.current ? "bg-s2 text-text" : "text-soft hover:bg-s1 hover:text-text"}`}>
      <Icon name={n.icon} /><span className="min-w-0 flex-1 truncate">{n.label}</span>{!!n.badge && <Badge n={n.badge} tone={n.tone ?? ""} hint={n.hint ?? ""} />}
    </Link>
  );
  return (
    <aside className="sticky top-0 hidden h-dvh w-[248px] shrink-0 flex-col gap-6 overflow-y-auto bg-side px-3.5 py-5 shadow-[inset_-1px_0_0_rgb(255_255_255/0.06)] md:flex">
      <Link href="/" aria-label="TransArr, your library" className="flex justify-center rounded-ctl py-1"><Logo stacked /></Link>
      <nav aria-label="Main" className="flex flex-col gap-0.5">
        {items.filter((n) => n.group === "main").map(link)}
        <p className="mt-5 mb-1.5 px-3.5 text-sm font-medium text-mute">System</p>
        {items.filter((n) => n.group === "system").map(link)}
      </nav>
      <div className="mt-auto flex flex-col gap-2.5">
      <Foot />
      {user && (
        <div className="flex items-center gap-3 border-t border-line pt-3 pl-2">
          <span aria-hidden className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-s3 font-semibold text-accent">{[...user][0]?.toUpperCase()}</span>
          <span className="min-w-0 flex-1 truncate font-medium" title={user}>{user}</span>
          <button type="button" aria-label="Sign out" title="Sign out" onClick={onSignOut} className="press grid h-12 w-12 shrink-0 place-items-center rounded-ctl text-mute hover:bg-s2 hover:text-text"><Icon name="signout" /></button>
        </div>
      )}
      </div>
    </aside>
  );
}

/** Phones: four places in the bar; everything else opens from More. */
function PhoneMenu({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const { items } = useNav();
  const status = useFoot();
  const ref = useRef<HTMLDialogElement>(null);
  const { path } = useLocation();
  useEffect(() => { ref.current?.close(); }, [path]);
  const inBar = ["/", "/queue", "/tasks"];
  const bar = items.filter((n) => inBar.includes(n.href));
  const rest = items.filter((n) => !inBar.includes(n.href));
  const moreCurrent = rest.some((n) => n.current);
  const moreBadge = rest.reduce((a, n) => a + (n.badge ?? 0), 0);
  const tab = "relative flex min-h-14 flex-col items-center justify-center gap-0.5 text-[13px]";
  return (
    <>
      <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 bg-side/95 px-2 pt-1 pb-[max(8px,env(safe-area-inset-bottom))] shadow-[inset_0_1px_0_rgb(255_255_255/0.06)] backdrop-blur-xl md:hidden">
        {bar.map((n) => (
          <Link key={n.href} href={n.href} aria-current={n.current ? "page" : undefined} className={`${tab} ${n.current ? "font-semibold text-text" : "text-mute"}`}>
            <Icon name={n.icon} size={22} />{n.label}
            {!!n.badge && <span aria-label={n.hint} className={`absolute top-1.5 left-[calc(50%+8px)] h-2.5 w-2.5 rounded-full ${n.tone}`} />}
          </Link>
        ))}
        <button type="button" aria-haspopup="dialog" aria-current={moreCurrent ? "page" : undefined} onClick={() => ref.current?.showModal()} className={`${tab} ${moreCurrent ? "font-semibold text-text" : "text-mute"}`}>
          <Icon name="menu" size={22} />More
          {moreBadge > 0 && <span aria-label={`${moreBadge} need you`} className="absolute top-1.5 left-[calc(50%+8px)] h-2.5 w-2.5 rounded-full bg-bad" />}
        </button>
      </nav>
      <dialog ref={ref} aria-label="More" onClick={(e) => e.target === ref.current && ref.current?.close()}
        className="mx-0! mt-auto! mb-0! w-full! max-w-none! rounded-b-none! bg-s1! px-4! pt-3! pb-[max(20px,env(safe-area-inset-bottom))]! md:hidden">
        <div aria-hidden className="mx-auto mb-4 h-1.5 w-10 rounded-full bg-s4" />
        <div className="mb-2.5 empty:hidden"><VersionNote status={status} /></div>
        <div className="grid grid-cols-3 gap-2.5">
          {rest.map((n) => (
            <Link key={n.href} href={n.href} aria-current={n.current ? "page" : undefined} className={`press relative flex min-h-[88px] flex-col items-center justify-center gap-2 rounded-ctl text-center ${n.current ? "bg-s3" : "bg-s2"}`}>
              <Icon name={n.icon} size={22} /><span className="px-1 text-sm">{n.label}</span>
              {!!n.badge && <span className="absolute top-2 right-2.5"><Badge n={n.badge} tone={n.tone ?? ""} hint={n.hint ?? ""} /></span>}
            </Link>
          ))}
        </div>
        <p className="mt-5 mb-1 px-1 text-sm font-medium text-mute">Settings</p>
        {([["services", "AI services"], ["automation", "Automation"], ["notifications", "Notifications"]] as const).map(([id, label]) => (
          <Link key={id} href={`/settings/${id}`} className="flex min-h-13 items-center justify-between border-t border-line px-1">{label}<Icon name="next" size={18} className="text-mute" /></Link>
        ))}
        {user && <button type="button" onClick={onSignOut} className="mt-2 min-h-12 w-full rounded-ctl bg-s2 font-medium">Sign out</button>}
      </dialog>
    </>
  );
}

/** Opening TransArr, signing in or coming back to it looks for a new version. When one is installed meanwhile, its pages load. */
function VersionWatch() {
  const loaded = useRef("");
  useEffect(() => {
    void api.get<{ version: string }>("/health").then((h) => { loaded.current ||= h.version; }).catch(() => undefined);
    const look = () => { if (document.visibilityState === "visible") void api.post("/updates/opened").catch(() => undefined); };
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, []);
  const updating = useRef(false);
  const tell = async () => {
    window.dispatchEvent(new Event("transarr:settings"));
    updating.current = !!(await api.get<Status>("/status").catch(() => null))?.updating;
  };
  useLive({
    "task.state": (t) => { if (t.name === "updates" && t.status !== "running") void tell(); },
    reconnected: async () => {
      if (!updating.current) return;
      const h = await api.get<{ version: string }>("/health").catch(() => null);
      if (h && loaded.current && h.version !== loaded.current) window.location.reload();
    },
  });
  return null;
}

/** Puts the chosen theme on the page, and again whenever settings change. */
function ThemeSync() {
  const { data, reload } = useApi<Settings>("/settings");
  useEffect(() => { if (data) applyTheme(data.ui_theme); }, [data]);
  useEffect(() => {
    const f = () => void reload();
    window.addEventListener("transarr:settings", f);
    return () => window.removeEventListener("transarr:settings", f);
  }, [reload]);
  return null;
}

function Shell({ children, user, onSignOut }: { children: ReactNode; user: string | null; onSignOut: () => void }) {
  const { connected } = useLiveStatus();
  return (
    <>
      <ThemeSync />
      <VersionWatch />
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-ctl focus:bg-s3 focus:p-3">Skip to content</a>
      <div className="md:flex">
        <SideMenu user={user} onSignOut={onSignOut} />
        <div className="min-w-0 flex-1">
          <header className="flex items-center px-4 pt-4 pb-1 md:hidden">
            <Link href="/" aria-label="TransArr, your library" className="inline-flex min-h-12 items-center"><Logo /></Link>
          </header>
          <main id="main" className="mx-auto flex max-w-[1360px] flex-col gap-6 px-4 pt-3 pb-32 sm:px-8 md:pt-8 md:pb-12 lg:px-10">
            {!connected && <p role="status" className="flex items-center gap-2 rounded-ctl bg-s1 px-4 py-3 text-warn"><Icon name="warn" size={18} />Live updates are paused. Reconnecting.</p>}
            {children}
          </main>
        </div>
      </div>
      <PhoneMenu user={user} onSignOut={onSignOut} />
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
  if (root === "guide") return <GuidePage key={sub} topic={sub} />;
  if (root === "settings") return <SettingsPage key={sub} section={sub} onAuthChange={onAuthChange} />;
  return <><PageHead title="Page not found" /><Empty title="There's nothing at this address" action={<LinkButton href="/" variant="primary">Open your library</LinkButton>} /></>;
}

function Gate() {
  const { data: auth, error, reload } = useApi<AuthState>("/auth/state");
  const { path } = useLocation();
  useEffect(() => {
    const f = () => void reload();
    window.addEventListener("transarr:unauthorised", f);
    return () => window.removeEventListener("transarr:unauthorised", f);
  }, [reload]);
  if (error && !auth) return <main className="mx-auto max-w-lg p-5 pt-20"><Problem message={error} retry={reload} /></main>;
  if (!auth) return <Loading />;
  if (auth.auth_enabled && !auth.user) return <Login canRegister={auth.can_register} onDone={reload} />;
  return (
    <LangProvider>
      <LiveProvider>
        {!auth.onboarding_done || path.split("/")[1] === "start" ? <StartPage auth={auth} onDone={reload} /> : (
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
