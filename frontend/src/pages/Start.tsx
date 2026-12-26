import { useEffect, useRef, useState, type ReactNode } from "react";
import { Bar, Button, Choices, Icon, useAction, useUi, type IconName } from "../components/ui";
import { api, useApi, type AuthState, type Service } from "../lib/api";
import { count, plural } from "../lib/format";
import { useLangs } from "../lib/langs";
import { useLive } from "../lib/live";
import { Link, navigate, useLocation } from "../lib/router";
import { ArrCard, PathMappingCard, WebhooksCard } from "../settings/Connections";
import { FoldersCard, TmdbCard, useFolders } from "../settings/Folders";
import { LangList } from "../settings/Options";
import { Services } from "../settings/Services";
import { Card, SavePill, SettingsProvider, SwitchRow, useSettings } from "../settings/store";
import { CredentialsForm } from "../settings/System";
import { HELP } from "../settings/help";
import { Logo } from "./Entry";

/** Each step has its own address, so the browser's back works and a reload (a phone does that) stays where you were. */
const STEPS = [
  { id: "library", label: "Your library" },
  { id: "apps", label: "Other apps" },
  { id: "ai", label: "AI service" },
  { id: "languages", label: "Languages" },
  { id: "login", label: "Login" },
] as const;
type StepId = (typeof STEPS)[number]["id"];

const EXTRAS = [
  { app: "bazarr", name: "Bazarr", text: "Knows when TransArr made a subtitle, so it doesn't look for another one." },
  { app: "overseerr", name: "Overseerr or Jellyseerr", text: "Shows TransArr what people asked for." },
  { app: "plex", name: "Plex", text: "Shows a new subtitle right away." },
  { app: "jellyfin", name: "Jellyfin", text: "Shows a new subtitle right away." },
  { app: "emby", name: "Emby", text: "Shows a new subtitle right away." },
] as const;

function Extra({ app, name, text, connected }: (typeof EXTRAS)[number] & { connected: boolean }) {
  const [open, setOpen] = useState(false);
  if (open || connected) return <ArrCard app={app} guess />;
  return (
    <button type="button" onClick={() => setOpen(true)} className="card press flex w-full items-center gap-4 text-left hover:bg-s2">
      <span className="min-w-0 flex-1"><span className="block text-lg font-semibold">{name}</span><span className="block text-mute">{text}</span></span>
      <span className="flex shrink-0 items-center gap-1.5 font-medium text-accent"><Icon name="plus" size={18} />Connect</span>
    </button>
  );
}

const Need = ({ icon, title, children }: { icon: IconName; title: string; children: ReactNode }) => (
  <li className="flex items-start gap-4">
    <span className="grid h-11 w-11 shrink-0 place-items-center rounded-ctl bg-s2 text-accent"><Icon name={icon} /></span>
    <span className="min-w-0"><span className="block text-lg font-medium">{title}</span><span className="block text-mute">{children}</span></span>
  </li>
);

function Steps({ auth, onDone }: { auth: AuthState; onDone: () => Promise<void> }) {
  const { path } = useLocation();
  const [, root, at = ""] = path.split("/");
  const here = root === "start" ? at : "";
  const step = STEPS.findIndex((x) => x.id === here);
  const done = here === "done";
  const { s, save } = useSettings();
  const { name, isRtl } = useLangs();
  const { data: services, reload } = useApi<Service[]>("/services");
  const folders = useFolders().data?.folders ?? [];
  const [picked, setPicked] = useState<"apps" | "folders" | null>(null); // where the titles come from
  const [aiWorks, setAiWorks] = useState<boolean | null>(null); // the last test in this visit
  const { busy, run } = useAction();
  const { toast } = useUi();
  const head = useRef<HTMLDivElement>(null);
  const synced = useRef(false);
  const [reading, setReading] = useState<Record<string, [number, number]>>({});
  const [read, setRead] = useState(false);
  useLive({
    "sync.progress": (e) => { setRead(false); setReading((r) => ({ ...r, [e.kind]: [e.done, e.total] })); },
    "library.changed": (e) => { setReading(({ [e.kind]: _, folders: _f, ...rest }) => rest); setRead(true); },
  });

  const on = (app: "radarr" | "sonarr" | (typeof EXTRAS)[number]["app"]) => !!s[`${app}_url`] && s[`${app}_api_key`].set;
  const arrs = (["radarr", "sonarr"] as const).filter(on);
  const extras = EXTRAS.filter((x) => on(x.app));
  const ai = services?.filter((x) => x.enabled) ?? [];
  const from = picked ?? (folders.length && !arrs.length ? "folders" : "apps");
  const has = arrs.length > 0 || folders.length > 0;
  const others = EXTRAS.filter((x) => x.app !== "bazarr" || on("bazarr") || arrs.length || !folders.length); // Bazarr works on what Radarr and Sonarr know
  const ready: Record<StepId, boolean> = { library: has, apps: extras.length > 0, ai: ai.length > 0 && aiWorks !== false, languages: true, login: auth.has_users };

  const sync = () => { synced.current = true; void api.post("/library/sync").catch(() => undefined); }; // Tasks has its own sync button
  const go = (id: string) => {
    if (here === "library" && has) sync(); // so the library is there by the end
    navigate(id ? `/start/${id}` : "/start");
  };
  const leave = (to: string) => run("leave", async () => {
    if (has && !synced.current && !auth.onboarding_done) sync();
    if (!auth.onboarding_done && !(await save({ onboarding_done: true }))) return;
    await onDone();
    navigate(to, true);
  });
  const skipAll = async () => {
    const first = !auth.onboarding_done;
    if ((await leave("/")) && first) toast("You can finish this any time.", { href: "/start", hrefLabel: "Quick start" });
  };

  useEffect(() => {
    document.title = `${done ? "Ready" : step >= 0 ? STEPS[step].label : "Quick start"} · TransArr`;
    if (here) head.current?.querySelector("h1")?.focus({ preventScroll: true }); // screen readers hear the new step
  }, [here, step, done]);
  useEffect(() => {
    if (!done) return;
    if (has && !synced.current) sync();
    void save({ onboarding_done: true }); // closing the page here counts as finished
  }, [done]); // eslint-disable-line react-hooks/exhaustive-deps

  const title = (text: string, sub: ReactNode) => <div className="mb-2"><h1 tabIndex={-1} className="outline-none">{text}</h1><p className="mt-3 max-w-[65ch] text-lg text-mute">{sub}</p></div>;
  const counts = Object.values(reading);
  const summary: { id: StepId; text: string; state: "ok" | "todo" | "skipped" }[] = [
    { id: "library", text: has ? [...arrs.map((a) => a[0].toUpperCase() + a.slice(1)), folders.length && plural(folders.length, "folder")].filter(Boolean).join(" and ") : "Not connected. TransArr can't see your titles yet.", state: ready.library ? "ok" : "todo" },
    { id: "apps", text: extras.map((x) => x.name).join(", ") || "None. They're optional.", state: ready.apps ? "ok" : "skipped" },
    { id: "ai", text: !ai.length ? "None yet. Nothing can be translated without one." : aiWorks === false ? `${ai[0].name} is added, but the test didn't work.` : `${ai[0].name}, ${ai[0].model}`, state: ready.ai ? "ok" : "todo" },
    { id: "languages", text: `${s.source_languages.map(name).join(", ")} to ${s.target_languages.map(name).join(", ")}`, state: "ok" },
    { id: "login", text: s.auth_enabled ? "Asks for a username and password" : "No login. Anyone who reaches this address can use TransArr.", state: s.auth_enabled ? "ok" : "skipped" },
  ];
  const all = ready.library && ready.ai;
  const next: { href: string; icon: IconName; title: string; text: string }[] = [
    { href: "/", icon: "film", title: "Translate one title", text: "Open a movie or an episode in the library and press Translate. You see the price before it starts." },
    ...(s.target_languages.some(isRtl) ? [{ href: "/screens", icon: "tv" as const, title: "Test your TVs and phones", text: "A one-minute clip shows whether punctuation lands on the right side." }] : []),
    { href: "/settings/automation", icon: "bolt", title: "Let it work by itself", text: "Automatic translation is off until you switch it on." },
    { href: "/guide", icon: "book", title: "Read the guide", text: "Everything TransArr can do, with a search." },
  ];

  return (
    <main className={`mx-auto max-w-3xl p-5 sm:pt-10 ${step >= 0 ? "pb-32" : "pb-16"}`}>
      <div className="mb-6 flex items-center justify-between gap-3">
        <Logo />
        <div className="flex items-center gap-1"><SavePill />{!done && <Button variant="ghost" busy={busy === "leave"} onClick={skipAll}>{auth.onboarding_done ? "Close" : "Skip setup"}</Button>}</div>
      </div>
      {step >= 0 && (
        <nav aria-label="Quick start" className="mb-8">
          <ol className="grid grid-cols-5 gap-2">
            {STEPS.map((x, i) => (
              <li key={x.id}>
                <Link href={`/start/${x.id}`} aria-label={x.label} aria-current={i === step ? "step" : undefined} onClick={(e) => { e.preventDefault(); if (i !== step) go(x.id); }}
                  className={`press flex min-h-12 flex-col justify-center gap-2 rounded-chip text-sm ${i === step ? "font-semibold text-text" : "text-mute hover:text-text"}`}>
                  <span aria-hidden className={`h-1.5 rounded-full ${i === step ? "bg-white" : i < step ? "bg-accent" : "bg-s3"}`} />
                  <span className="hidden items-center gap-1 sm:flex">{i < step && ready[x.id] && <Icon name="check" size={16} className="text-ok" />}<span className="truncate">{x.label}</span></span>
                </Link>
              </li>
            ))}
          </ol>
          <p className="text-sm text-mute sm:hidden">Step {step + 1} of {STEPS.length}</p>
        </nav>
      )}
      <div ref={head} className="grid gap-4">
        {step < 0 && !done && <>
          {title("Welcome to TransArr", "Five short steps and your first subtitle can be on its way. You can skip any of them, and change everything later in Settings.")}
          <section className="card grid gap-5">
            <h2>Have these ready</h2>
            <ul className="grid gap-5">
              <Need icon="film" title="Your movies and shows">The address and API key of Radarr and Sonarr. If you don&apos;t use them, just the folder your videos are in.</Need>
              <Need icon="spark" title="A key for an AI service">From OpenAI, Anthropic, Google or another one. Or your own server, such as Ollama.</Need>
              <Need icon="plus" title="If you use them">Bazarr, Overseerr or Jellyseerr, Plex, Jellyfin or Emby.</Need>
            </ul>
            <div><Button variant="primary" onClick={() => go("library")}>Start</Button></div>
          </section>
          {!auth.onboarding_done && <p className="text-mute">Moving from another server? Skip the setup and restore your backup in Settings, About and backups.</p>}
        </>}
        {here === "library" && <>
          {title("Where are your movies and shows?", "New subtitles are saved next to your videos, wherever they come from.")}
          <Choices label="Where are your movies and shows?" className="grid gap-2.5 sm:grid-cols-2" value={from} onChange={setPicked} options={[
            { value: "apps", title: "Radarr and Sonarr", text: "They know what you have, with posters and all. Connect one or both." },
            { value: "folders", title: "A folder", text: "TransArr looks through it and reads the titles from the file names." },
          ]} />
          {from === "apps" ? <>
            <ArrCard app="radarr" guess /><ArrCard app="sonarr" guess />
            {arrs.length > 0 && <PathMappingCard key={arrs.join()} auto />}
            <WebhooksCard apps={arrs} />
          </> : <><FoldersCard first /><TmdbCard /></>}
        </>}
        {here === "apps" && <>
          {title("Do you use any of these?", "They're all optional. Connect the ones you have, or go on without them.")}
          {others.map((x) => <Extra key={x.app} {...x} connected={on(x.app)} />)}
          {extras.some((x) => x.app !== "bazarr") && (
            <Card title="Watching next first" help={HELP.watching}>
              <SwitchRow k="next_enabled" label="Translate what's watched next first" hint="Also what people asked for in Overseerr. It counts once you switch on automatic translation." />
            </Card>
          )}
        </>}
        {here === "ai" && <>
          {title("Choose the AI that translates", "You pay the provider for what you use, and TransArr shows the price before you start. The key comes from the provider's developer website, which is separate from its chat app.")}
          <Services onChange={() => { setAiWorks(null); void reload(); }} onTested={setAiWorks} />
        </>}
        {here === "languages" && <>
          {title("Pick your languages", "What you want to read, and which subtitles TransArr may start from.")}
          <Card title="Languages" help={HELP.languages}>
            <LangList k="target_languages" label="Translate to" hint="Titles that lack a subtitle in these languages are shown as missing." />
            <LangList k="source_languages" label="Translate from" hint="The first one a title has is used." />
          </Card>
        </>}
        {here === "login" && <>
          {title("Protect it with a login", "Anyone who can open this address can change settings and start translations you pay for. A login prevents that.")}
          {auth.has_users ? <section className="card flex items-center gap-3"><Icon name="lock" className="text-ok" /><p>There is a login already. You can manage it in Settings, Sign-in and access.</p></section> : (
            <Card title="Create a login" help={HELP.login} sub="You can skip this on a home network you trust, and add it later.">
              <CredentialsForm isNew email="optional" action="Create login" submit={async (username, password, email) => {
                await api.post("/auth/users", { username, password, email });
                await api.post("/auth/login", { username, password });
                await save({ auth_enabled: true });
                await onDone();
                go("done");
              }} />
            </Card>
          )}
        </>}
        {done && <>
          {title(all ? "You're ready" : "Almost there", all ? "Here is what's set up. You can change it any time in Settings." : "You can already look around. What's marked is needed before TransArr can translate.")}
          {has && (
            <section role="status" className="card grid gap-3">
              {counts.length ? <>
                <p>Reading your library, <span className="num">{count(counts.reduce((a, [d]) => a + d, 0))} of {count(counts.reduce((a, [, t]) => a + t, 0))}</span> titles</p>
                <Bar label="Titles read" value={(100 * counts.reduce((a, [d]) => a + d, 0)) / Math.max(1, counts.reduce((a, [, t]) => a + t, 0))} />
              </> : read ? <p className="flex items-center gap-2"><Icon name="check" className="text-ok" />Your library is loaded.</p>
                : <p>TransArr is reading your library. The first time takes a few minutes, and you don't have to wait here.</p>}
            </section>
          )}
          <ul className="card grid gap-1">
            {summary.map((x) => (
              <li key={x.id} className="flex min-h-14 items-center gap-3">
                <Icon name={x.state === "ok" ? "check" : x.state === "todo" ? "warn" : "next"} className={x.state === "ok" ? "text-ok" : x.state === "todo" ? "text-warn" : "text-mute"} />
                <span className="min-w-0 flex-1"><span className="block font-medium">{STEPS.find((y) => y.id === x.id)!.label}</span><span className={`block text-sm break-words ${x.state === "todo" ? "text-warn" : "text-mute"}`}>{x.text}</span></span>
                <Button variant="ghost" aria-label={`${x.state === "ok" ? "Change" : "Set up"}: ${STEPS.find((y) => y.id === x.id)!.label}`} onClick={() => go(x.id)}>{x.state === "ok" ? "Change" : "Set up"}</Button>
              </li>
            ))}
          </ul>
          <div><Button variant="primary" busy={busy === "leave"} onClick={() => leave("/")}>Open your library</Button></div>
          <h2 className="mt-4">What to do next</h2>
          <ul className="grid gap-3 sm:grid-cols-2">
            {next.map((x) => (
              <li key={x.href} className="grid">
                <button type="button" disabled={!!busy} onClick={() => leave(x.href)} className="card press flex items-start gap-4 text-left hover:bg-s2">
                  <Icon name={x.icon} className="mt-1 text-accent" /><span className="min-w-0"><span className="block text-lg font-medium">{x.title}</span><span className="block text-mute">{x.text}</span></span>
                </button>
              </li>
            ))}
          </ul>
        </>}
      </div>
      {step >= 0 && (
        <div className="fixed inset-x-0 bottom-0 z-20 bg-s2">
          <div className="mx-auto flex max-w-3xl items-center justify-between gap-2 px-5 pt-3 pb-[max(12px,env(safe-area-inset-bottom))]">
            <Button variant="ghost" icon="back" onClick={() => go(step ? STEPS[step - 1].id : "")}>Back</Button>
            <Button variant={ready[STEPS[step].id] ? "primary" : "soft"} className={ready[STEPS[step].id] ? "" : "bg-s4!"} onClick={() => go(STEPS[step + 1]?.id ?? "done")}>{ready[STEPS[step].id] ? "Continue" : "Skip this step"}</Button>
          </div>
        </div>
      )}
    </main>
  );
}

export const StartPage = (p: { auth: AuthState; onDone: () => Promise<void> }) => <SettingsProvider><Steps {...p} /></SettingsProvider>;
