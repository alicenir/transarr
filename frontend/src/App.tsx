import { useCallback, useEffect, useState } from "react";
import { api, type Health } from "./api/client";
import { ToastHost } from "./components/ui";
import EligibilityPage from "./pages/EligibilityPage";
import GlossariesPage from "./pages/GlossariesPage";
import ProvidersPage from "./pages/ProvidersPage";
import QueuePage from "./pages/QueuePage";

type Tab = "queue" | "library" | "providers" | "glossaries";
const TABS: { id: Tab; label: string; icon: string }[] = [
  { id: "queue", label: "Queue", icon: "☰" },
  { id: "library", label: "Library", icon: "▦" },
  { id: "providers", label: "Providers", icon: "◈" },
  { id: "glossaries", label: "Glossaries", icon: "א" },
];

function readHash(): { tab: Tab; job: number | null } {
  const [t, j] = location.hash.replace(/^#\/?/, "").split("/");
  const tab = (TABS.some((x) => x.id === t) ? t : "queue") as Tab;
  return { tab, job: tab === "queue" && j ? Number(j) || null : null };
}

export default function App() {
  const [{ tab, job }, setRoute] = useState(readHash);
  const [health, setHealth] = useState<Health | null>(null);

  useEffect(() => {
    const on = () => setRoute(readHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    const h = () => api.health().then(setHealth).catch(() => setHealth(null));
    h();
    const t = setInterval(h, 15000);
    return () => clearInterval(t);
  }, []);

  const go = useCallback((t: Tab, jobId: number | null = null) => {
    location.hash = jobId ? `/${t}/${jobId}` : `/${t}`;
  }, []);

  return (
    <ToastHost>
      <div className="min-h-dvh flex">
        {/* desktop rail */}
        <nav className="hidden md:flex flex-col gap-2 w-60 shrink-0 p-4 sticky top-0 h-dvh">
          <div className="px-3 pt-2 pb-6">
            <div className="text-xl font-bold tracking-tight">Ivrit<span className="text-accent">Sub</span></div>
            <div className="text-xs text-mute mt-1">Hebrew subtitles, self-hosted</div>
          </div>
          {TABS.map((t) => (
            <button key={t.id} onClick={() => go(t.id)} aria-current={tab === t.id ? "page" : undefined}
              className={`h-16 px-4 rounded-2xl flex items-center gap-4 text-[15px] ${tab === t.id ? "bg-s2 text-white font-semibold" : "text-mute hover:text-white hover:bg-s1"}`}>
              <span className="w-6 text-center text-lg">{t.icon}</span>{t.label}
            </button>
          ))}
          <div className="mt-auto px-3 text-xs text-mute flex items-center gap-2">
            <span className={`size-2 rounded-full ${health?.status === "ok" ? "bg-ok" : "bg-bad"}`} />
            {health ? `v${health.version} · ${health.journal_mode.toUpperCase()} · queue ${health.queue_depth}${health.ffprobe ? "" : " · no ffprobe"}` : "offline"}
          </div>
        </nav>

        <main className="flex-1 min-w-0 px-4 md:px-8 pt-6 pb-28 md:pb-10 max-w-6xl">
          <header className="md:hidden flex items-center justify-between mb-5">
            <div className="text-xl font-bold">Ivrit<span className="text-accent">Sub</span></div>
            <span className={`size-2.5 rounded-full ${health?.status === "ok" ? "bg-ok" : "bg-bad"}`} title={health?.status ?? "offline"} />
          </header>
          {tab === "queue" && <QueuePage openJobId={job} setOpenJobId={(id) => go("queue", id)} />}
          {tab === "library" && <EligibilityPage onOpenJob={(id) => go("queue", id)} />}
          {tab === "providers" && <ProvidersPage />}
          {tab === "glossaries" && <GlossariesPage />}
        </main>

        {/* mobile bottom bar: 68px touch targets */}
        <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 bg-black/95 backdrop-blur grid grid-cols-4 pb-[env(safe-area-inset-bottom)]">
          {TABS.map((t) => (
            <button key={t.id} onClick={() => go(t.id)} aria-current={tab === t.id ? "page" : undefined}
              className={`h-[68px] flex flex-col items-center justify-center gap-1 text-xs ${tab === t.id ? "text-white" : "text-mute"}`}>
              <span className="text-xl leading-none">{t.icon}</span>{t.label}
            </button>
          ))}
        </nav>
      </div>
    </ToastHost>
  );
}
