import { Icon, PageHead } from "../components/ui";
import { useApi, type Service, type Settings } from "../lib/api";
import { plural } from "../lib/format";
import { useLangs } from "../lib/langs";
import { Link } from "../lib/router";
import { Connections } from "../settings/Connections";
import { Automation, Languages, Output, Quality } from "../settings/Options";
import { Notifications } from "../settings/Notifications";
import { Services } from "../settings/Services";
import { SavePill, SettingsProvider, useSettings } from "../settings/store";
import { Security, System } from "../settings/System";

type Summary = (s: Settings, x: { name: (c: string) => string; services: Service[] | null }) => { text: string; todo?: boolean };
const SECTIONS: { id: string; title: string; summary: Summary }[] = [
  { id: "connections", title: "Connections", summary: (s) => {
    const on = (["radarr", "sonarr", "bazarr", "plex", "jellyfin"] as const).filter((k) => s[`${k}_url`] && s[`${k}_api_key`].set).map((k) => k[0].toUpperCase() + k.slice(1));
    return on.length ? { text: on.join(", ") } : { text: "Connect Radarr or Sonarr", todo: true };
  } },
  { id: "services", title: "AI services", summary: (_, { services }) => {
    const on = services?.filter((x) => x.enabled) ?? [];
    return !services ? { text: "" } : on.length ? { text: on.map((x) => x.name).join(", then ") } : { text: "Add one to start translating", todo: true };
  } },
  { id: "languages", title: "Languages", summary: (s, { name }) => ({ text: `${s.source_languages.map(name).join(", ")} to ${s.target_languages.map(name).join(", ")}` }) },
  { id: "output", title: "Subtitle files", summary: (s) => ({ text: `${s.output_format.toUpperCase()}, up to ${plural(s.max_lines, "line")} of ${s.max_line_chars} characters` }) },
  { id: "automation", title: "Automation", summary: (s) => ({ text: s.automation_enabled ? `On, up to ${s.max_translations_per_run} per run` : "Off, you start every translation" }) },
  { id: "notifications", title: "Notifications", summary: (s) => {
    const on = [s.notify_telegram_token.set && s.notify_telegram_chat && "Telegram", s.notify_discord_webhook.set && "Discord"].filter(Boolean);
    return { text: on.length ? on.join(" and ") : "Telegram or Discord, when a title is ready" };
  } },
  { id: "quality", title: "Quality and glossary", summary: (s) => ({ text: s.proofread_enabled ? "Proofreading on" : "Instructions, names and terms" }) },
  { id: "security", title: "Security", summary: (s) => ({ text: s.auth_enabled ? "Login required" : "No login" }) },
  { id: "system", title: "About", summary: () => ({ text: "Version and health" }) },
];

function Overview() {
  const { s } = useSettings();
  const { name } = useLangs();
  const { data: services } = useApi<Service[]>("/services");
  return (
    <>
      <PageHead title="Settings" />
      <ul className="card p-2.5! sm:p-3!">
        {SECTIONS.map((x) => {
          const { text, todo } = x.summary(s, { name, services });
          return (
            <li key={x.id}>
              <Link href={`/settings/${x.id}`} className="flex min-h-[72px] items-center gap-4 rounded-ctl px-4 py-2 hover:bg-s2">
                <span className="min-w-0 flex-1 sm:flex sm:items-center">
                  <span className="block text-lg font-medium sm:w-64 sm:shrink-0">{x.title}</span>
                  <span className={`flex min-w-0 items-center gap-1.5 break-words ${todo ? "text-warn" : "text-mute"}`}>{todo && <Icon name="warn" size={16} />}{text}</span>
                </span>
                <Icon name="next" size={18} className="text-mute" />
              </Link>
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** On a wide screen the sections stay in view beside the one that is open. */
function SideMenu({ current }: { current: string }) {
  const { s } = useSettings();
  const { name } = useLangs();
  return (
    <nav aria-label="Settings sections" className="sticky top-28 hidden self-start lg:block">
      <ul className="grid gap-0.5">
        {SECTIONS.map((x) => {
          const todo = x.summary(s, { name, services: null }).todo;
          return (
            <li key={x.id}>
              <Link href={`/settings/${x.id}`} aria-current={x.id === current ? "page" : undefined}
                className={`press flex min-h-12 items-center gap-2 rounded-ctl px-4 font-medium ${x.id === current ? "bg-s2 text-white" : "text-mute hover:bg-s1 hover:text-text"}`}>
                <span className="min-w-0 flex-1">{x.title}</span>{todo && <Icon name="warn" size={16} className="text-warn" />}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

export function SettingsPage({ section, onAuthChange }: { section: string | null; onAuthChange: () => void }) {
  const def = SECTIONS.find((x) => x.id === section);
  return (
    <SettingsProvider>
      {!def ? <Overview /> : (
        <div className="grid gap-10 lg:grid-cols-[220px_minmax(0,56rem)]">
        <SideMenu current={def.id} />
        <div className="flex min-w-0 flex-col gap-6">
          <div className="lg:[&_header_a:first-child]:hidden"><PageHead title={def.title} back={{ href: "/settings", label: "Settings" }}><SavePill /></PageHead></div>
          <div className="grid gap-5">
            {section === "connections" && <Connections />}
            {section === "services" && <Services />}
            {section === "languages" && <Languages />}
            {section === "output" && <Output />}
            {section === "automation" && <Automation />}
            {section === "notifications" && <Notifications />}
            {section === "quality" && <Quality />}
            {section === "security" && <Security onAuthChange={onAuthChange} />}
            {section === "system" && <System />}
          </div>
        </div>
        </div>
      )}
    </SettingsProvider>
  );
}
