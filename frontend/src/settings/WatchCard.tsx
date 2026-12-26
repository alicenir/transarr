import { useState } from "react";
import { Button, Icon, Spinner, useAction, useUi } from "../components/ui";
import { Beta } from "../components/WatchNow";
import { api, useApi } from "../lib/api";
import { Link } from "../lib/router";
import { HELP } from "./help";
import { Card, NumberRow, SelectRow, SwitchRow, useSettings } from "./store";

interface OnNow { server: string; session: string; device: string; app?: string; title: string; href: string | null; at: string; can_reload: boolean; why: string | null }

export function WatchCard() {
  const { s } = useSettings();
  const plex = !!(s.plex_url && s.plex_api_key.set), jellyfin = !!(s.jellyfin_url && s.jellyfin_api_key.set), emby = !!(s.emby_url && s.emby_api_key.set);
  const jelly = jellyfin || emby; // the same abilities
  const reloads = [jellyfin && "Jellyfin", emby && "Emby"].filter(Boolean);
  return (
    <Card title="Watch now" badge={<Beta />} help={HELP.watch_now} sub="For a title you want to see right away: the first minutes are translated before the rest, and the rest follows while you watch. This is new and not tried on every player yet.">
      <SelectRow k="watch_mode" label="Use it" options={[
        ["off", "Never"],
        ["ask", "When I press the button on a title"],
        ["auto", "By itself when something plays"],
      ]} hint={s.watch_mode !== "auto" ? undefined : plex || jelly ? "When something without a subtitle plays in Plex, Jellyfin or Emby, its translation starts. Each one uses your paid service, whoever is watching. Titles you left out of automatic translation are skipped, and the monthly budget counts." : undefined} />
      {s.watch_mode === "auto" && !plex && !jelly && <p className="text-warn">Connect Plex, Jellyfin or Emby in Settings, <Link href="/settings/connections" className="underline">Connections</Link>, so TransArr can see what is playing.</p>}
      {s.watch_mode !== "off" && (
        <>
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberRow k="watch_minutes" label="Minutes to translate first" hint="Fewer is quicker, more gives you a longer start." min={3} max={60} />
            <NumberRow k="watch_at_once" label="Requests to the AI service at once" hint="More is quicker and costs about the same. Lower it if your service says there are too many requests. Your own server, such as Ollama, keeps its own number." min={2} max={20} />
            {(s.watch_mode === "auto" || s.watch_next) && <NumberRow k="watch_per_day" label="Started by itself, at most a day" min={1} max={50} />}
          </div>
          {(plex || jelly) && <SwitchRow k="watch_next" label="Translate the next episode while one is playing" hint="So it's there when you press play. Each one costs the usual price, also when nobody watches it. Counts toward the limit a day and the monthly budget." />}
          {(plex || jelly) && s.watch_next && <NumberRow k="watch_next_count" label="Episodes ahead" min={1} max={3} />}
          {plex && <SwitchRow k="watch_stop" label="Plex stops and says when the subtitle is ready" hint="The video stops with a message on the screen. Plex may call it a playback error, but nothing is wrong. Pressing play goes on from there with the subtitle: once when the first part is ready, and once before that part runs out. Not every player listens to this; Infuse may just go on. Try it below first." />}
          {jelly && <SwitchRow k="watch_reload" label={`${reloads.join(" and ")} ${reloads.length > 1 ? "load" : "loads"} the subtitle by ${reloads.length > 1 ? "themselves" : "itself"}`} hint="The video starts again at the same second, which interrupts it for a moment: once when the first part is ready, and once before that part runs out. Try it below first." />}
          {plex && <p className="text-sm text-mute">To have Plex turn the subtitle on by itself, open your Plex account settings, Audio and subtitles. Choose your language for subtitles and Always enabled. Each person does this once.</p>}
          {(plex || jelly) && <Try />}
        </>
      )}
    </Card>
  );
}

/** The app that plays it, when that isn't the media server's own. */
const other = (p: OnNow) => (p.app && !p.app.startsWith(p.server) ? p.app : "");

/** What is on, and a free try of loading a subtitle on that television. */
function Try() {
  const { busy, run } = useAction();
  const { ask } = useUi();
  const [open, setOpen] = useState(false);
  const { data, reload } = useApi<OnNow[]>(open ? "/watch/playing" : null);
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);
  const go = async (p: OnNow) => {
    const plex = p.server === "Plex";
    if (!(await ask({ title: `Try it on ${p.device}?`, body: plex ? `${p.title} stops with a message on the screen, and play goes on from the same place. It's free and changes no file.` : `${p.title} starts again at the same second with the subtitle it already has. It's free and changes no file, but whoever is watching sees it stop for a moment.`, confirm: "Try it" }))) return;
    setSaid(null);
    await run(p.session, async () => {
      const { worked } = await api.post<{ worked: boolean }>("/watch/try", { session: p.session });
      if (plex) await reload();
      if (plex) setSaid(worked ? { ok: true, text: `The video on ${p.device} stopped. Did you see the message, and did play go on from the same place? Then you can switch it on.` } : { ok: false, text: `${p.device} went on playing. ${other(p) || "This player"} doesn't stop when Plex asks it to. When the subtitle is ready, stop the video and start it again yourself.` });
      else setSaid(worked ? { ok: true, text: `${p.device} loaded the subtitle by itself. You can switch it on.` } : { ok: false, text: `${p.device} did not load it. Leave the switch off, and stop and resume the video yourself.` });
    });
  };
  return (
    <div className="grid gap-3 rounded-ctl bg-s2 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1 basis-60"><h3 className="font-semibold">What is playing</h3><p className="mt-1 text-sm text-mute">Play something that already has a subtitle, then try what your player does. It&apos;s free.</p></div>
        <Button className="bg-s3!" busy={busy === "look"} onClick={() => run("look", async () => { setSaid(null); if (open) await reload(); else setOpen(true); })}>{open ? "Look again" : "Look now"}</Button>
      </div>
      {open && !data && <Spinner />}
      {data && !data.length && <p>Nothing is playing right now.</p>}
      {data?.map((p) => (
        <div key={p.server + p.session} className="flex flex-wrap items-center gap-3">
          <p className="min-w-0 flex-1 basis-60 wrap-anywhere">{p.href ? <Link href={p.href} className="hover:text-accent">{p.title}</Link> : p.title} <span className="text-mute">· {p.device}{other(p) && ` (${other(p)})`}, {p.server}, at {p.at}{p.href ? "" : ". Not in your library here"}</span>{p.why && <span className="mt-1 block text-sm">{p.why}</span>}</p>
          {p.can_reload && <Button className="bg-s3!" busy={busy === p.session} disabled={!!busy} onClick={() => go(p)}>Try it</Button>}
        </div>
      ))}
      <div aria-live="polite">{said && <p className={`flex gap-2.5 ${said.ok ? "text-ok" : "text-warn"}`}><Icon name={said.ok ? "check" : "warn"} className="mt-0.5 shrink-0" />{said.text}</p>}</div>
    </div>
  );
}
