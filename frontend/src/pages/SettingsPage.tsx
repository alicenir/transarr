import { useState } from "react";
import { Icon, PageHead, SearchField, type IconName } from "../components/ui";
import { Help } from "../components/Help";
import { useApi, type Service, type Settings } from "../lib/api";
import { plural } from "../lib/format";
import { useLangs, useTarget } from "../lib/langs";
import { Link } from "../lib/router";
import { useWide } from "../lib/wide";
import { AdviceCard } from "../settings/AdviceCard";
import { Connections } from "../settings/Connections";
import { Automation, CompareCard, HalfPriceCard, ListenCard, Languages, Look, Output, Quality } from "../settings/Options";
import { PAGE_HELP } from "../settings/help";
import { Notifications } from "../settings/Notifications";
import { searchSettings } from "../settings/search";
import { Services } from "../settings/Services";
import { SavePill, SettingsProvider, useSettings } from "../settings/store";
import { Backups, Security, System, UpdateLink } from "../settings/System";

type Summary = (s: Settings, x: { name: (c: string) => string; services: Service[] | null; folders: boolean }) => { text: string; todo?: boolean };
const THEMES = { dim: "Dim", dark: "Dark", black: "Black" } as const;
const SECTIONS: { id: keyof typeof PAGE_HELP; title: string; icon: IconName; summary: Summary }[] = [
  { id: "general", title: "General", icon: "globe", summary: (s, { name }) => ({ text: `${s.source_languages.map(name).join(", ")} to ${s.target_languages.map(name).join(", ")} · ${THEMES[s.ui_theme]}` }) },
  { id: "connections", title: "Connections", icon: "link", summary: (s, { folders }) => {
    const on = (["radarr", "sonarr", "bazarr", "plex", "jellyfin", "emby", "overseerr"] as const).filter((k) => s[`${k}_url`] && s[`${k}_api_key`].set).map((k) => k[0].toUpperCase() + k.slice(1));
    if (folders) on.unshift("Media folders");
    return on.length ? { text: on.join(", ") } : { text: "Connect Radarr or Sonarr, or add a folder", todo: true };
  } },
  { id: "services", title: "AI services", icon: "spark", summary: (_, { services }) => {
    const on = services?.filter((x) => x.enabled) ?? [];
    return !services ? { text: "" } : on.length ? { text: on.map((x) => x.name).join(", then ") } : { text: "Add one to start translating", todo: true };
  } },
  { id: "output", title: "Subtitle files", icon: "lines", summary: (s) => ({ text: `${s.output_format.toUpperCase()}, up to ${plural(s.max_lines, "line")} of ${s.max_line_chars} characters` }) },
  { id: "automation", title: "Automation", icon: "bolt", summary: (s) => ({ text: s.automation_enabled ? `On, up to ${s.max_translations_per_run} per run` : "Off, you start every translation" }) },
  { id: "notifications", title: "Notifications", icon: "bell", summary: (s) => {
    const on = [s.notify_telegram_token.set && s.notify_telegram_chat && "Telegram", s.notify_discord_webhook.set && "Discord"].filter(Boolean);
    return { text: on.length ? on.join(" and ") : "Telegram or Discord, when a title is ready" };
  } },
  { id: "quality", title: "Quality and glossary", icon: "book", summary: (s) => ({ text: s.proofread_enabled ? "Proofreading on" : "Instructions, names and terms" }) },
  { id: "security", title: "Sign-in and access", icon: "lock", summary: (s) => ({ text: s.auth_enabled ? "Login required" : "No login" }) },
  { id: "system", title: "About and backups", icon: "info", summary: (s) => ({ text: s.backup_enabled ? "Version, health, backups on a schedule" : "Version, health and backups" }) },
];
const ALIASES: Record<string, string> = { languages: "general" };

const QUICK = { href: "/start", title: "Quick start", text: "The first steps again, one by one" } as const;

/** Only on phones and small windows, where there is no room for the side menu. */
function Overview() {
  const { s } = useSettings();
  const { name } = useLangs();
  const { data: services } = useApi<Service[]>("/services");
  const folders = !!useTarget().status?.folders;
  return (
    <ul className="card p-2.5! sm:p-3!">
      {SECTIONS.map((x) => {
        const { text, todo } = x.summary(s, { name, services, folders });
        return (
          <li key={x.id}>
            <Link href={`/settings/${x.id}`} className="flex min-h-[72px] items-center gap-4 rounded-ctl px-4 py-2 hover:bg-s2">
              <span className="grid h-11 w-11 shrink-0 place-items-center rounded-ctl bg-s2 text-accent"><Icon name={x.icon} /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-lg font-medium">{x.title}</span>
                <span className={`flex min-w-0 items-center gap-1.5 break-words text-sm ${todo ? "text-warn" : "text-mute"}`}>{todo && <Icon name="warn" size={16} />}{text}</span>
              </span>
              <Icon name="next" size={18} className="text-mute" />
            </Link>
          </li>
        );
      })}
      <li>
        <Link href={QUICK.href} className="flex min-h-[72px] items-center gap-4 rounded-ctl px-4 py-2 hover:bg-s2">
          <span className="grid h-11 w-11 shrink-0 place-items-center rounded-ctl bg-s2 text-accent"><Icon name="play" /></span>
          <span className="min-w-0 flex-1"><span className="block text-lg font-medium">{QUICK.title}</span><span className="block text-sm text-mute">{QUICK.text}</span></span>
          <Icon name="next" size={18} className="text-mute" />
        </Link>
      </li>
    </ul>
  );
}

/** On a wide screen the sections stay in view beside the one that is open. */
function SideMenu({ current }: { current: string | null }) {
  const { s } = useSettings();
  const { name } = useLangs();
  const folders = !!useTarget().status?.folders;
  return (
    <nav aria-label="Settings sections">
      <ul className="grid gap-0.5">
        {SECTIONS.map((x) => {
          const todo = x.summary(s, { name, services: null, folders }).todo;
          return (
            <li key={x.id}>
              <Link href={`/settings/${x.id}`} aria-current={x.id === current ? "page" : undefined}
                className={`press flex min-h-12 items-center gap-3 rounded-ctl px-3.5 font-medium ${x.id === current ? "bg-s1 text-text shadow-[inset_0_0_0_1px_rgb(255_255_255/0.06)]" : "text-soft hover:bg-s1 hover:text-text"}`}>
                <Icon name={x.icon} className={x.id === current ? "text-accent" : ""} />
                <span className="min-w-0 flex-1">{x.title}</span>{todo && <Icon name="warn" size={16} className="text-warn" />}
              </Link>
            </li>
          );
        })}
        <li className="mt-3 border-t border-line pt-3"><Link href={QUICK.href} className="press flex min-h-12 items-center gap-3 rounded-ctl px-3.5 font-medium text-soft hover:bg-s1 hover:text-text"><Icon name="play" />{QUICK.title}</Link></li>
      </ul>
    </nav>
  );
}

function Results({ query, onPick }: { query: string; onPick: () => void }) {
  const hits = searchSettings(query);
  if (!hits.length) return <div className="card text-mute">Nothing matches “{query.trim()}”. Try another word, like Plex, timing or Telegram.</div>;
  const bySection = SECTIONS.map((x) => ({ x, rows: hits.filter(([id]) => id === x.id) })).filter((g) => g.rows.length);
  return (
    <div className="grid gap-4">
      {bySection.map(({ x, rows }) => (
        <section key={x.id} className="card p-2.5! sm:p-3!">
          <h2 className="flex items-center gap-2 px-3 pt-2 pb-1 text-sm! font-medium text-mute"><Icon name={x.icon} size={16} />{x.title}</h2>
          <ul>
            {rows.map(([, label]) => (
              <li key={label}><Link href={`/settings/${x.id}`} onClick={onPick} className="flex min-h-12 items-center justify-between gap-3 rounded-ctl px-3 hover:bg-s2">{label}<Icon name="next" size={18} className="text-mute" /></Link></li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/** The list and the recommendation tell each other when something changed. */
function ServicesAndAdvice() {
  const [list, setList] = useState(0);
  const [advice, setAdvice] = useState(0);
  return <><Services key={`s${list}`} onChange={() => setAdvice((n) => n + 1)} /><AdviceCard key={`a${advice}`} onChange={() => { setList((n) => n + 1); setAdvice((n) => n + 1); }} /></>;
}

export function SettingsPage({ section, onAuthChange }: { section: string | null; onAuthChange: () => void }) {
  const wide = useWide();
  const id = section ? (ALIASES[section] ?? section) : wide ? "general" : null; // with a side menu there is always an open section
  const def = SECTIONS.find((x) => x.id === id) ?? null;
  const [query, setQuery] = useState("");
  const searching = query.trim().length > 0;
  return (
    <SettingsProvider>
      <div className={`grid gap-8 ${def ? "lg:grid-cols-[250px_minmax(0,56rem)]" : "max-w-[56rem]"}`}>
        {def && (
          <div className="hidden flex-col gap-4 self-start lg:sticky lg:top-8 lg:flex">
            <SearchField value={query} onChange={setQuery} label="Search settings" placeholder="Search settings" wide />
            <SideMenu current={searching ? null : def.id} />
          </div>
        )}
        <div className="flex min-w-0 flex-col gap-6">
          {searching || !def ? (
            <>
              <PageHead title={searching ? "Search" : "Settings"} sub={searching ? undefined : "Changes save as you make them."}><SavePill /></PageHead>
              <div className={def ? "lg:hidden" : ""}><SearchField value={query} onChange={setQuery} label="Search settings" placeholder="Search settings, like Plex or timing" wide /></div>
              {searching ? <Results query={query} onPick={() => setQuery("")} /> : <Overview />}
            </>
          ) : (
            <>
              <div className="lg:[&_header_a:first-child]:hidden"><PageHead title={def.title} help={<Help key={def.id} about={def.title} text={PAGE_HELP[def.id]} />} back={{ href: "/settings", label: "Settings" }}><SavePill /></PageHead></div>
              <div className="grid gap-5">
                {def.id === "general" && <><Languages /><Look /></>}
                {def.id === "connections" && <Connections />}
                {def.id === "services" && <><ServicesAndAdvice /><HalfPriceCard /><ListenCard /><CompareCard /></>}
                {def.id === "output" && <Output />}
                {def.id === "automation" && <Automation />}
                {def.id === "notifications" && <Notifications />}
                {def.id === "quality" && <Quality />}
                {def.id === "security" && <Security onAuthChange={onAuthChange} />}
                {def.id === "system" && <><System /><UpdateLink /><Backups /></>}
              </div>
            </>
          )}
        </div>
      </div>
    </SettingsProvider>
  );
}
