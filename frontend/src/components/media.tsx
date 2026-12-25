import { useState } from "react";
import { api, useApi, type KeptList, type MediaItem, type ModelChoice, type Movie, type ReqStatus, type Sub, type TargetState } from "../lib/api";
import { about, plural, upper } from "../lib/format";
import { Link } from "../lib/router";
import { useLangs } from "../lib/langs";
import { useLive } from "../lib/live";
import { keyOf, PickButtons } from "./Advice";
import { KeptOfTitle, usePutBack } from "./Kept";
import { Button, Icon, Labeled, Modal, Spinner, TONE, useAction, useUi, type Tone } from "./ui";

const code = (c: string | null) => (c ? c.toUpperCase() : "?");
export const STATUS: Record<ReqStatus, { label: string; tone: Tone }> = {
  pending: { label: "Waiting", tone: "mute" }, in_progress: { label: "Translating", tone: "accent" },
  completed: { label: "Ready", tone: "ok" }, needs_review: { label: "Lines to check", tone: "warn" },
  failed: { label: "Failed", tone: "bad" }, cancelled: { label: "Stopped", tone: "mute" },
};
export const isActive = (s?: ReqStatus) => s === "pending" || s === "in_progress";
export const StatusText = ({ status, progress }: { status: ReqStatus; progress?: number }) => (
  <span className={`inline-flex items-center gap-1.5 whitespace-nowrap ${TONE[STATUS[status].tone]}`}>
    {status === "in_progress" ? <Spinner size={14} /> : status === "completed" ? <Icon name="check" size={16} /> : status === "failed" || status === "needs_review" ? <Icon name="warn" size={16} /> : null}
    {STATUS[status].label}{status === "in_progress" && progress !== undefined && <span className="num">{progress}%</span>}
  </span>
);

const badge = "inline-flex min-h-9 items-center gap-1.5 rounded-chip px-2.5 text-sm font-medium whitespace-nowrap";

function TargetBadge({ lang, t, own, onOpen }: { lang: string; t: TargetState; own: boolean; onOpen: () => void }) {
  const { name } = useLangs();
  const r = t.request;
  if (r && isActive(r.status))
    return <Link href={`/check/${r.id}`} title={`Translating to ${name(lang)}`} className={`${badge} relative overflow-hidden bg-s2 text-accent`}>
      <span className="absolute inset-y-0 left-0 bg-accent/20 transition-[width]" style={{ width: `${r.progress}%` }} />
      <span className="num relative">{code(lang)} {r.status === "pending" ? "waiting" : `${r.progress}%`}</span>
    </Link>;
  if (r?.status === "needs_review")
    return <Link href={`/check/${r.id}`} title={`${plural(r.flagged, "line")} to check`} className={`${badge} bg-s2 text-warn`}><Icon name="warn" size={14} />{code(lang)} <span className="num">{r.flagged}</span> to check</Link>;
  if (t.state === "have" && own) return <button type="button" title={`${name(lang)} subtitles present. Translate again, fix or delete`} onClick={onOpen} className={`${badge} bg-s2 text-ok hover:bg-s3`}>{code(lang)}<Icon name="check" size={14} /></button>;
  if (t.state === "have") return <span title={`${name(lang)} subtitles present`} className={`${badge} bg-s2 text-ok`}>{code(lang)}<Icon name="check" size={14} />{!own && t.in_video && "in the video"}</span>;
  if (t.state === "invalid") return <span title={`The file is labelled ${name(lang)} but isn't written in ${name(lang)}`} className={`${badge} bg-s2 text-bad`}><Icon name="warn" size={14} />{code(lang)} wrong language</span>;
  if (t.state === "missing" && t.in_video) return <span title={`The video has a ${name(lang)} track built in, but there is no separate ${name(lang)} file`} className={`${badge} text-mute`}>{code(lang)} only in the video</span>;
  return <span title={t.state === "forced_only" ? "Only a forced track (signs, foreign lines) exists" : undefined} className={`${badge} text-mute`}>{code(lang)} {t.state === "forced_only" ? "forced only" : "missing"}</span>;
}

/** Every subtitle a title has. Source badges are buttons: click one to translate from it. */
export function Badges({ item, onPick }: { item: MediaItem; onPick: (s: Sub | null) => void }) {
  const targets = Object.entries(item.targets);
  const isTarget = (l: string | null) => l !== null && targets.some(([t]) => t.split("-")[0] === l.split("-")[0]);
  // the same track often exists several times (sidecar + embedded): one badge per language and caption type
  const seen = new Map<string, Sub>();
  for (const s of item.subtitles) {
    const k = `${s.lang}|${s.caption}`;
    if (!isTarget(s.lang) && (!seen.has(k) || (seen.get(k)!.kind === "image" && s.kind !== "image"))) seen.set(k, s);
  }
  const all = [...seen.values()];
  const shown = all.slice(0, 5);
  if (item.source && !shown.some((s) => s.lang === item.source!.lang && s.caption === item.source!.caption)) shown.unshift(item.source);
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {targets.map(([l, t]) => <TargetBadge key={l} lang={l} t={t} onOpen={() => onPick(null)} own={item.subtitles.some((s) => s.kind === "sidecar" && s.lang?.split("-")[0] === l.split("-")[0])} />)}
      {shown.map((s) => {
        const label = `${code(s.lang)}${s.caption === "none" ? "" : ` · ${s.caption === "sdh" ? "SDH" : "forced"}`}`;
        const usable = s.kind !== "image" && s.caption !== "forced";
        const about = `${s.lang_name}${s.caption === "sdh" ? ", for the hard of hearing" : s.caption === "forced" ? ", forced lines only" : ""}, ${s.kind === "sidecar" ? "separate file" : s.kind === "embedded" ? "inside the video" : "picture-based, can't be translated"}`;
        return usable
          ? <button key={s.id} type="button" title={`${about}. Translate from this`} onClick={() => onPick(s)} className={`${badge} bg-s2 hover:bg-s3`}>{label}</button>
          : <span key={s.id} title={about} className={`${badge} text-mute opacity-70`}>{label}</span>;
      })}
      {all.length > 5 && <span className="text-sm text-mute" title={all.slice(5).map((s) => s.lang_name).join(", ")}>+{all.length - 5}</span>}
      {!item.subtitles.length && !item.file_missing && <span className="text-sm text-mute">No subtitles found</span>}
      {item.file_missing && <span className="inline-flex items-center gap-1 text-sm text-bad" title={item.file_path ?? undefined}><Icon name="warn" size={14} />File not found</span>}
    </div>
  );
}

export type Kind = "movies" | "episodes";
export const wants = (item: MediaItem) => !item.file_missing && Object.values(item.targets).some((t) => t.state !== "have" && !isActive(t.request?.status));

const why: Record<string, string> = {
  "no source subtitle": "There's no subtitle in your source languages to translate from.",
  "file not found": "The video file can't be found. Check path mapping in Settings.",
  "already translated": "Nothing is missing here.", "already queued or output exists": "A subtitle file with that name already exists.",
};
export function useTranslate() {
  const { toast } = useUi();
  const { busy, run } = useAction();
  const go = (kind: Kind, id: number, title: string, body: object = { overwrite: false }) => run(`${kind}${id}`, async () => {
    const r = await api.post<{ queued: number; reason: string | null }>(`/${kind}/${id}/translate`, body);
    if (r.queued) toast(`Queued ${title}`, { href: "/queue", hrefLabel: "Open queue" });
    else toast(why[r.reason ?? ""] ?? r.reason ?? "Nothing to translate.", { tone: "bad" });
  });
  return { busy, go };
}

const fileName = (path: string) => path.split(/[\\/]/).at(-1);
export function TranslateDialog({ kind, item, title, initial, onClose }: { kind: Kind; item: MediaItem; title: string; initial: Sub | null; onClose: () => void }) {
  const { name } = useLangs();
  const { busy, go } = useTranslate();
  const { busy: fixing, run } = useAction();
  const { ask, toast } = useUi();
  const { putBack } = usePutBack();
  const { data: kept } = useApi<KeptList>(`/kept?${kind === "movies" ? "movie_id" : "episode_id"}=${item.id}`);
  const undo = kept?.enabled ? ` The old file is kept for ${plural(kept.days, "day")}, so you can put it back.` : "";
  const targets = Object.entries(item.targets);
  const sources = item.subtitles.filter((s) => s.kind !== "image" && s.caption !== "forced" && !targets.some(([t]) => s.lang?.split("-")[0] === t.split("-")[0]));
  const [path, setPath] = useState(initial?.path ?? item.source?.path ?? sources[0]?.path ?? "");
  const [target, setTarget] = useState(targets.find(([, t]) => t.state !== "have")?.[0] ?? targets[0]?.[0] ?? "");
  const [sdh, setSdh] = useState("");
  const { data: models } = useApi<ModelChoice[]>(path ? `/${kind}/${item.id}/models?source_path=${encodeURIComponent(path)}` : null);
  const [picked, setPicked] = useState("");
  const model = models?.find((m) => (picked ? keyOf(m) === picked : m.usual));
  const price = !model ? "" : model.cost_usd === null ? "No price is known for this model." : `${upper(about(model.cost_usd))} for this title.`;
  const ofShow = models?.find((m) => m.same_show); // the model the other episodes were translated with
  const exists = item.targets[target] && item.targets[target].state !== "missing";
  const there = item.subtitles.filter((s) => s.kind === "sidecar" && s.lang?.split("-")[0] === target.split("-")[0]);
  const theirs = there.length > 0 && !there.some((s) => s.created_by_us);
  const canFix = item.subtitles.some((s) => s.kind === "sidecar" && s.rtl && s.path.toLowerCase().endsWith(".srt"));
  const submit = async () => {
    if (exists && !(await ask({ title: `Replace the ${name(target)} subtitle?`, body: `${theirs ? `The ${name(target)} file of ${title} was not made by TransArr. ` : ""}Every line is translated again and paid for again. ${price && `${price} `}A ${name(target)} file with the same name is replaced.${undo}`, confirm: "Translate and replace", danger: true }))) return;
    if (await go(kind, item.id, title, { target_lang: target, source_path: path, sdh_mode: sdh || null, overwrite: exists, fresh: exists && !theirs, ...(picked && model && { service_id: model.service_id, model: model.model }) })) onClose();
  };
  const remove = async (s: Sub) => {
    if (!(await ask({ title: `Delete the ${name(target)} subtitle?`, body: `This deletes ${fileName(s.path)} from your library folder. The video and the other subtitles stay. Bazarr or automatic translation may add a new one later.${undo || (s.created_by_us ? "" : " TransArr did not make this file, so it can't bring it back.")}`, confirm: "Delete", danger: true }))) return;
    await run(s.path, async () => { const r = await api.post<{ kept_id: number | null }>(`/${kind}/${item.id}/delete-subtitle`, { path: s.path }); toast(`Deleted the ${name(target)} subtitle of ${title}`, r.kept_id ? { act: () => putBack(r.kept_id!, title), actLabel: "Put it back" } : {}); onClose(); });
  };
  const fix = () => run("fix", async () => {
    const r = await api.post<{ fixed: number }>(`/${kind}/${item.id}/fix-direction`);
    if (r.fixed) { toast(`Fixed the text direction of ${title}`); onClose(); }
    else toast("The file already has the direction from your settings. If it still looks wrong on your TV, run the player test.", { href: "/screens", hrefLabel: "Open the player test" });
  });
  const { data: matching, reload: reloadMatching } = useApi<{ paths: string[] }>("/matching");
  const [answer, setAnswer] = useState<string | null>(null);
  const srt = there.filter((s) => s.path.toLowerCase().endsWith(".srt"));
  const timing = srt.some((s) => matching?.paths.includes(s.path));
  useLive({
    "timing.match": (r) => { if (srt.some((s) => s.path === r.path)) setAnswer(r.text); void reloadMatching(); },
    reconnected: () => void reloadMatching(),
  });
  const retime = (season: boolean) => run(season ? "season" : "time", async () => {
    if (kept && !kept.enabled && !(await ask({ title: "Correct the timing?", body: "Only the times change, every word stays. Keeping old files is switched off, so a file without a history in TransArr can't be put back.", confirm: "Correct it" }))) return;
    setAnswer(null);
    const r = await api.post<{ started: number }>(`/${kind}/${item.id}/match-timing${season ? "?season=true" : ""}`);
    if (season) toast(r.started ? `Correcting the timing of ${plural(r.started, "file")}, one after the other. The Log shows each result.` : "These files are already being corrected.");
    await reloadMatching();
  });
  return (
    <Modal title={`Translate ${title}${exists ? " again" : ""}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="primary" busy={!!busy} disabled={!path || !target} onClick={submit}>Translate to {name(target)}</Button>
    </>}>
      <div className="grid gap-4">
        {there.length > 0 && <section className="grid gap-4 rounded-ctl bg-s2 p-4">
          {there.map((s) => (
            <div key={s.path} className="flex flex-wrap items-center gap-3">
              <div className="min-w-0 flex-1 basis-60"><h3 className="font-semibold">The {name(target)} file now</h3><p className="mt-1 text-sm wrap-anywhere text-soft">{fileName(s.path)}. {s.created_by_us ? "Made by TransArr." : "Not made by TransArr."}</p></div>
              <Button className="bg-s3! text-bad!" busy={fixing === s.path} onClick={() => remove(s)}>Delete</Button>
            </div>
          ))}
          {canFix && <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 basis-60 text-sm text-soft">Full stops or question marks on the wrong side? Fixing that is free and keeps the words.</p>
            <Button className="bg-s3!" busy={fixing === "fix"} onClick={fix}>Fix the direction</Button>
          </div>}
          {srt.length > 0 && <div className="flex flex-wrap items-center gap-3">
            <p aria-live="polite" className="min-w-0 flex-1 basis-60 text-sm text-soft">{timing ? "Correcting the timing. This reads the whole video, so it can take a few minutes. You can close this window." : answer ?? "Do the lines come too early or too late? Correcting that is free and keeps the words."}</p>
            <span className="flex flex-wrap gap-2.5">
              <Button className="bg-s3!" busy={timing || fixing === "time"} disabled={timing || !!fixing} onClick={() => retime(false)}>Correct the timing</Button>
              {kind === "episodes" && <Button className="bg-s3!" busy={fixing === "season"} disabled={!!fixing} onClick={() => retime(true)}>Whole season</Button>}
            </span>
          </div>}
        </section>}
        <KeptOfTitle kind={kind} id={item.id} onDone={onClose} />
        <Labeled label="From">{(id) => <select id={id} className="field" value={path} onChange={(e) => setPath(e.target.value)}>
          {sources.map((s) => <option key={s.id} value={s.path}>{s.lang_name}{s.caption === "sdh" ? " (SDH)" : ""} · {s.kind === "sidecar" ? s.path.split(/[\\/]/).at(-1) : `inside the video${s.title ? `, ${s.title}` : ""}`}</option>)}
        </select>}</Labeled>
        {targets.length > 1 && <Labeled label="To">{(id) => <select id={id} className="field" value={target} onChange={(e) => setTarget(e.target.value)}>
          {targets.map(([t, st]) => <option key={t} value={t}>{name(t)}{st.state === "have" ? " (already present)" : ""}</option>)}
        </select>}</Labeled>}
        {!!models?.length && <PickButtons models={models} chosen={model ? keyOf(model) : ""} onPick={setPicked} />}
        {ofShow && model && ofShow.model !== model.model && <div className="flex flex-wrap items-center gap-3 rounded-ctl bg-s2 p-4">
          <p className="min-w-0 flex-1 basis-60 text-sm text-soft">{plural(ofShow.same_show!, "other episode")} of this show {ofShow.same_show === 1 ? "was" : "were"} translated with {ofShow.name ?? ofShow.model}. Staying with it keeps names and tone the same.</p>
          <Button className="bg-s3!" onClick={() => setPicked(keyOf(ofShow))}>Use the same</Button>
        </div>}
        {!!models?.length && <Labeled label="AI model" hint={`${price}${picked ? " Only for this translation, your settings stay the same." : ""}`}>{(id) => <select id={id} className="field" value={picked || (model ? keyOf(model) : "")} onChange={(e) => setPicked(e.target.value)}>
          {[...new Set(models.map((m) => m.service_id))].map((sid) => {
            const of = models.filter((m) => m.service_id === sid);
            return <optgroup key={sid} label={of[0].service}>{of.map((m) => <option key={m.model} value={keyOf(m)}>{m.model}{m.usual ? " (the usual one)" : ""}{m.cost_usd !== null ? `, ${about(m.cost_usd)}` : ""}</option>)}</optgroup>;
          })}
        </select>}</Labeled>}
        <Labeled label="Sound descriptions" hint="Lines such as [door slams] and speaker names.">{(id) => <select id={id} className="field" value={sdh} onChange={(e) => setSdh(e.target.value)}>
          <option value="">Use my setting</option><option value="translate">Translate them</option><option value="strip_tags">Remove them, keep the dialogue</option><option value="skip">Skip lines that have them</option>
        </select>}</Labeled>
      </div>
    </Modal>
  );
}

const HUES = ["#7a2f4d", "#123f6e", "#1d5f5b", "#7c2413", "#5b8096", "#3b2a63", "#2a5f75", "#5f7f52", "#3a3a48", "#6e4a12"];
/** A poster that fills its box; titles without one get a colour of their own and their name. */
export function Poster({ url, title, size = 342 }: { url: string | null; title: string; size?: 92 | 342 }) {
  const [failed, setFailed] = useState(false);
  if (url && !failed) return <img src={url.replace("/original/", `/w${size}/`)} alt="" loading="lazy" onError={() => setFailed(true)} className="h-full w-full bg-s2 object-cover" />;
  const hue = HUES[[...title].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % HUES.length];
  return <span aria-hidden className="flex h-full w-full items-end p-[8%] text-left font-semibold text-white/90" style={{ background: `linear-gradient(${hue}, #101014)` }}>{size === 342 && <span className="line-clamp-5 text-lg leading-tight break-words">{title}</span>}</span>;
}
export const SmallPoster = ({ url, title }: { url: string | null; title: string }) => <span className="block h-[51px] w-[34px] shrink-0 overflow-hidden rounded-chip"><Poster url={url} title={title} size={92} /></span>;

export function DelayEditor({ value, fallback, onSave }: { value: number | null; fallback: number; onSave: (hours: number | null) => Promise<unknown> }) {
  const [v, setV] = useState(value === null ? "" : String(value));
  return (
    <Labeled label="Wait before translating" hint={`Hours after the file arrives, so other tools can find subtitles first. Empty uses the default (${fallback} h).`}>
      {(id) => <input id={id} type="number" min={0} max={1440} inputMode="numeric" className="field max-w-40" placeholder={String(fallback)} value={v} onChange={(e) => setV(e.target.value)}
        onBlur={() => { const n = v.trim() === "" ? null : Math.max(0, Math.min(1440, Math.round(Number(v)))); if (n !== value) void onSave(n); }} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />}
    </Labeled>
  );
}
/** Apply a live request update to any item that owns it. */
export function patchItem<T extends MediaItem>(it: T, r: { id: number; target_lang: string; status: ReqStatus; progress: number; flagged_lines: number }): T {
  const t = it.targets[r.target_lang];
  if (!t) return it;
  const keep = isActive(r.status) || r.status === "needs_review";
  return { ...it, targets: { ...it.targets, [r.target_lang]: { ...t, request: keep ? { id: r.id, status: r.status, progress: r.progress, flagged: r.flagged_lines } : null } } };
}
export const movieTitle = (m: Movie) => (m.year ? `${m.title} (${m.year})` : m.title);
