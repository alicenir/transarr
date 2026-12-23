import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CompareDialog } from "../components/Compare";
import { Frame, SubText } from "../components/Frame";
import { STATUS } from "../components/media";
import { Bar, Button, Chips, LinkButton, Loading, PageHead, Problem, SearchField, useAction, useUi } from "../components/ui";
import { api, useApi, type Line, type Queue, type Req, type ReqDetail, type Settings } from "../lib/api";
import { ago, bare, clock, count, lettersPerSecond, money, plural, why } from "../lib/format";
import { useLangs } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { navigate } from "../lib/router";

const TOO_FAST = 20;
type Fix = "shorter" | "casual" | "formal" | "speaker_f" | "speaker_m" | "to_f" | "to_m" | "to_women" | "to_group" | "again";
const MAIN: [Fix, string][] = [["shorter", "Shorter"], ["casual", "More casual"], ["to_f", "Said to a woman"], ["to_m", "Said to a man"], ["again", "Try again"]];
const REST: [Fix, string][] = [["to_women", "To several women"], ["to_group", "To a group"], ["speaker_f", "A woman says it"], ["speaker_m", "A man says it"], ["formal", "More formal"]];

/** Keys don't count while someone types, or while a dialog is open. */
const typing = (e: KeyboardEvent) => {
  const t = e.target;
  return e.ctrlKey || e.metaKey || e.altKey || (t instanceof Element && !!t.closest("input, textarea, select, [contenteditable]")) || !!document.querySelector("dialog[open]");
};
const KEYS: [string, string][] = [["J", "next line"], ["K", "previous line"], ["N", "next to check"], ["P", "previous to check"], ["A", "looks good, next"], ["E", "edit the line"], ["/", "search"]];
const Kbd = ({ k }: { k: string }) => <kbd className="num inline-grid h-6 min-w-6 place-items-center rounded-chip bg-s3 px-1.5 text-sm font-medium text-soft">{k}</kbd>;

const Row = memo(function Row({ l, on, rtl, lang, onPick }: { l: Line; on: boolean; rtl: boolean; lang: string; onPick: (id: number) => void }) {
  const reason = l.check ? why(l.flag_reason, l.warnings) || "Worth a look" : "";
  return (
    <button type="button" id={`line-${l.id}`} aria-pressed={on} onClick={() => onPick(l.id)} className={`line-row flex w-full flex-col gap-1 rounded-ctl px-4 py-3.5 text-left leading-snug transition-colors ${on ? "bg-s3" : "hover:bg-s2"}`}>
      <span className="flex justify-between gap-3 text-mute"><span className="min-w-0 break-words">{bare(l.source)}</span><span className="num shrink-0">{clock(l.start_ms)}</span></span>
      <span dir={rtl ? "rtl" : "ltr"} lang={lang} className={`self-stretch text-start text-xl font-medium whitespace-pre-line ${l.target ? "" : "text-mute"}`}>{l.target ? bare(l.target) : "…"}</span>
      {reason && <span className="text-warn">{reason}</span>}
    </button>
  );
});

function Editor({ line, req, rtl, onSaved, onNext }: { line: Line; req: ReqDetail; rtl: boolean; onSaved: (l: Line, r: Req, saved: boolean) => void; onNext: () => void }) {
  const [text, setText] = useState(line.target ?? "");
  const [more, setMore] = useState(false);
  const { busy, run } = useAction();
  const { name } = useLangs();
  const cps = lettersPerSecond(text, line.start_ms, line.end_ms);
  const fast = cps > TOO_FAST;
  const fixes = [...(fast ? MAIN : [...MAIN.slice(1, 4), MAIN[0], MAIN[4]]), ...(more ? REST : [])];
  const approve = () => run("ok", async () => {
    const changed = text.trim() !== (line.target ?? "").trim();
    const r = await api.patch<{ saved: boolean; line: Line; request: Req }>(`/requests/${req.id}/lines/${line.id}`, changed ? { target: text.trim() } : {});
    onSaved(r.line, r.request, r.saved);
    onNext();
  });
  const reason = line.check ? why(line.flag_reason, (line.warnings ?? "").split("|").filter((w) => !w.startsWith("high_cps")).join("|")) : ""; // speed is shown live
  const go = useRef(approve);
  go.current = approve;
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (typing(e)) return;
      if (e.key === "a" || e.key === "A") { e.preventDefault(); void go.current(); }
      if (e.key === "e" || e.key === "E" || e.key === "Enter") { e.preventDefault(); document.getElementById("line-editor")?.focus(); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  return (
    <>
      <Frame requestId={req.id} at={(line.start_ms + line.end_ms) / 2} className="-mx-4 w-auto! sm:mx-0 sm:rounded-card lg:aspect-[2.4]"><SubText text={text} lang={req.target_lang} rtl={rtl} /></Frame>
      <section className="card flex flex-col gap-4">
        <div className="flex flex-wrap justify-between gap-x-6 gap-y-1">
          <span className="min-w-0 text-xl whitespace-pre-line break-words">{line.speaker && <span className="text-mute">{line.speaker}{line.addressee && ` to ${line.addressee}`}: </span>}{bare(line.source)}</span>
          <span className={`num ${fast ? "text-warn" : "text-ok"}`}>{fast ? `Too fast to read, ${cps} letters a second` : "Comfortable to read"}</span>
        </div>
        {reason && <p className="text-warn">{reason}</p>}
        <textarea id="line-editor" dir={rtl ? "rtl" : "ltr"} lang={req.target_lang} rows={2} aria-label={`${name(req.target_lang)} line`} value={text} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void approve(); }
            if (e.key === "Escape") e.currentTarget.blur();
          }} className="field field-sizing-content text-[22px]! leading-snug! font-medium! sm:text-[26px]!" />
        <div className="grid grid-cols-2 gap-2.5 sm:flex sm:flex-wrap sm:items-center">
          {fixes.map(([kind, label]) => <Button key={kind} className="px-3! font-medium! sm:px-5!" busy={busy === kind} disabled={!!busy} onClick={() => run(kind, async () => setText((await api.post<{ text: string }>(`/requests/${req.id}/lines/${line.id}/fix`, { kind })).text))}>{label}</Button>)}
          {!more && <Button variant="ghost" className="font-medium!" onClick={() => setMore(true)}>More fixes</Button>}
          <Button variant="accent" className="col-span-2 min-h-[60px] text-lg sm:ml-auto sm:min-h-12 sm:text-base" title="A, or Ctrl + Enter while editing" busy={busy === "ok"} disabled={!!busy || !text.trim()} onClick={approve}>Looks good, next</Button>
        </div>
        <p className="hidden flex-wrap gap-x-4 gap-y-2 text-sm text-mute [@media(hover:hover)_and_(pointer:fine)]:flex">
          {KEYS.map(([k, what]) => <span key={k} className="inline-flex items-center gap-1.5"><Kbd k={k} />{what}</span>)}
          <span className="inline-flex items-center gap-1.5"><Kbd k="Esc" />stop editing</span>
        </p>
      </section>
    </>
  );
}

/** On a phone: step through the lines that need a look without scrolling past a long list. */
function Strip({ open, lines, cur, onPick }: { open: Line[]; lines: Line[]; cur: number | undefined; onPick: (id: number) => void }) {
  const steps = open.length ? open : lines;
  const at = lines.findIndex((l) => l.id === cur);
  const step = (dir: 1 | -1) => {
    const order = dir === 1 ? lines.slice(at + 1) : lines.slice(0, Math.max(at, 0)).reverse();
    const to = order.find((l) => !open.length || l.check) ?? (dir === 1 ? steps[0] : steps.at(-1));
    if (to) onPick(to.id);
  };
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.querySelector("[aria-current=true]")?.scrollIntoView({ inline: "center", block: "nearest" }); }, [cur]);
  return (
    <nav aria-label="Lines to check" className="edge sticky bottom-[calc(70px+env(safe-area-inset-bottom))] z-20 flex items-center gap-1.5 rounded-card bg-s2/90 p-1.5 shadow-[0_-12px_40px_#000] backdrop-blur-xl lg:hidden">
      <Button icon="back" aria-label={open.length ? "Previous line to check" : "Previous line"} onClick={() => step(-1)} />
      {open.length > 0 ? (
        <div ref={box} className="flex min-w-0 flex-1 gap-1.5 overflow-x-auto [scrollbar-width:none]!">
          {open.map((l, i) => (
            <button key={l.id} type="button" aria-current={l.id === cur} aria-label={`Line to check ${i + 1} of ${open.length}, at ${clock(l.start_ms)}`} onClick={() => onPick(l.id)}
              className={`press num min-h-12 shrink-0 rounded-chip px-3 text-sm font-medium ${l.id === cur ? "bg-white text-black" : "bg-s3 text-soft"}`}>{clock(l.start_ms)}</button>
          ))}
        </div>
      ) : <span className="num min-w-0 flex-1 text-center text-mute">Line {at + 1} of {count(lines.length)}</span>}
      <Button icon="next" aria-label={open.length ? "Next line to check" : "Next line"} onClick={() => step(1)} />
    </nav>
  );
}

/** Do the lines appear when people speak? Checking uses no AI. */
function TimingCard({ req, onAct, busy }: { req: ReqDetail; onAct: (path: "" | "/fix" | "/undo") => void; busy: string | null }) {
  const t = req.timing, checking = req.phase === "timing";
  const wrong = !checking && (t?.state === "off" || t?.state === "cut");
  const text = checking ? "Listening to a few moments of the video. This takes up to a minute."
    : t?.state ? t.text : t?.moved ? "The lines were moved to fit the sound." : "Compare the lines with the sound of the video. This uses no AI, so it's free.";
  return (
    <section aria-live="polite" className={`card flex flex-wrap items-center gap-4 ${wrong ? "bg-warn-bg!" : ""}`}>
      <div className="min-w-0 flex-1 basis-72"><h2 className="text-lg font-medium">{checking ? "Checking the timing" : "Timing"}</h2><p className={`mt-0.5 max-w-[70ch] ${wrong ? "" : "text-mute"}`}>{text}</p></div>
      <div className="flex flex-wrap gap-2.5">
        {!checking && t?.state === "off" && <Button variant="primary" busy={busy === "time/fix"} disabled={!!busy} onClick={() => onAct("/fix")}>Correct the timing</Button>}
        {!checking && t?.moved && <Button busy={busy === "time/undo"} disabled={!!busy} onClick={() => onAct("/undo")}>Put the lines back</Button>}
        <Button className={wrong ? "bg-warn-ctl! hover:bg-warn-ctl-hover!" : ""} busy={checking || busy === "time"} disabled={!!busy || checking} onClick={() => onAct("")}>{t ? "Check again" : "Check the timing"}</Button>
      </div>
    </section>
  );
}

export function ReviewPage({ id }: { id: number }) {
  const { data: req, error, reload, setData } = useApi<ReqDetail>(`/requests/${id}`);
  const { data: queue, reload: reloadQueue } = useApi<Queue>("/queue");
  const { name, isRtl } = useLangs();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const [cur, setCur] = useState<number | null>(null);
  const [only, setOnly] = useState<"check" | "all">("all");
  const [q, setQ] = useState("");
  const [foreign, setForeign] = useState(false);
  const [comparing, setComparing] = useState(false);
  const { data: settings } = useApi<Settings>("/settings");
  const [allLines, setAllLines] = useState(false); // on a phone the full list is folded away
  const list = useRef<HTMLDivElement>(null);
  const soon = useDebounced(reload, 500);
  useLive({
    "request.progress": (r) => {
      if (r.id !== id) return;
      setData((d) => d && { ...d, ...r });
      if (r.status !== "in_progress" && r.status !== "pending") soon();
    },
    "request.line": (l) => { if (l.request_id === id) setData((d) => d && { ...d, lines: d.lines.map((x) => (x.position === l.position ? { ...x, ...l } : x)) }); },
    "request.deleted": (e) => { if (e.id === id) navigate("/queue"); },
    reconnected: soon,
  });
  const lines = req?.lines ?? [];
  const open = useMemo(() => lines.filter((l) => l.check), [lines]);
  const active = req?.status === "in_progress" || req?.status === "pending";
  const line = lines.find((l) => l.id === cur) ?? open[0] ?? lines.find((l) => l.target) ?? lines[0];
  const shown = useMemo(() => {
    const w = q.trim().toLowerCase();
    return lines.filter((l) => (only === "all" || l.check || l.id === line?.id) && (!w || l.source.toLowerCase().includes(w) || (l.target ?? "").includes(w)));
  }, [lines, only, q, line?.id]);
  const lineId = line?.id;
  useEffect(() => { // keep the current line in view inside its own list, without moving the page
    const box = list.current, el = lineId ? document.getElementById(`line-${lineId}`) : null;
    if (!box || !el) return;
    const place = () => { box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 3; };
    place();
    const t = requestAnimationFrame(place); // rows off screen have estimated heights until they are drawn
    return () => cancelAnimationFrame(t);
  }, [lineId, only]);
  const pick = useCallback((x: number) => setCur(x), []);
  const keys = useRef({ shown, open, lineId });
  keys.current = { shown, open, lineId };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (typing(e)) return;
      const { shown, open, lineId } = keys.current;
      const k = e.key.toLowerCase();
      const among = k === "j" || k === "k" ? shown : k === "n" || k === "p" ? open : null;
      if (k === "/") { e.preventDefault(); (document.querySelector('input[aria-label="Search the lines"]') as HTMLInputElement | null)?.focus(); return; }
      if (!among?.length) return;
      e.preventDefault();
      const all = keys.current.shown;
      const at = among.findIndex((l) => l.id === lineId);
      let to: Line | undefined;
      if (at >= 0) to = among[at + (k === "j" || k === "n" ? 1 : -1)];
      else { // the current line isn't in that list: the nearest one after (or before) it
        const pos = all.findIndex((l) => l.id === lineId);
        const after = (l: Line) => all.findIndex((x) => x.id === l.id) > pos;
        to = k === "j" || k === "n" ? among.find(after) : [...among].reverse().find((l) => !after(l));
      }
      if (to) setCur(to.id);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  if (error && !req) return <><PageHead title="Translation" back={{ href: "/queue", label: "Queue" }} /><Problem message={error} retry={reload} /></>;
  if (!req) return <Loading />;
  const rtl = isRtl(req.target_lang);
  const onSaved = (l: Line, r: Req, saved: boolean) => {
    setForeign(!saved);
    setData((d) => d && { ...d, ...r, lines: d.lines.map((x) => (x.id === l.id ? l : x)) });
    void reloadQueue();
  };
  const next = () => {
    const i = lines.findIndex((l) => l.id === line?.id);
    const after = [...lines.slice(i + 1), ...lines.slice(0, i)].find((l) => l.check);
    setCur((after ?? (open.length <= 1 ? line : lines[i + 1]) ?? line)?.id ?? null);
  };
  const again = async (path: string, title: string, body: string) => {
    if (await ask({ title, body, confirm: "Translate again", danger: true })) await run("again", async () => { await api.post(`/requests/${id}/${path}`); await reload(); });
  };
  const checkRest = async () => {
    const empty = open.filter((l) => !l.target).length;
    const body = `They keep the text they have now, and the subtitle file doesn't change.${empty ? ` ${plural(empty, "line")} without a translation will stay marked.` : ""}`;
    if (await ask({ title: `Mark ${plural(open.length - empty, "line")} as checked?`, body, confirm: "Mark as checked" })) await run("rest", async () => {
      await api.post(`/requests/${id}/check-rest`);
      setOnly("all");
      await Promise.all([reload(), reloadQueue()]);
    });
  };
  const timing = (path: "" | "/fix" | "/undo") => run(`time${path}`, async () => {
    const r = await api.post<{ saved?: boolean }>(`/requests/${id}/timing${path}`);
    if (path) { setForeign(!r.saved); if (r.saved) toast(path === "/fix" ? "Timing corrected and saved" : "Lines put back and saved"); }
    await reload();
  });
  const asIs = req?.status === "failed" && !req.total_lines && req.timing?.state === "off";
  const other = queue?.check.first_id && queue.check.first_id !== id ? queue.check.first_id : null;
  const title = active ? (req.status === "pending" ? (req.waiting_until ? "Sent at half price, back within a day" : "Waiting for its turn") : req.phase === "listening" ? "Listening to the sound" : req.phase === "extracting" ? "Getting the subtitles out of the video" : req.phase === "timing" ? "Checking the timing against the sound" : req.phase === "reading" ? "Reading the story" : `${req.progress}% translated`)
    : req.status === "failed" ? "Not translated" : req.status === "cancelled" ? "Stopped" : open.length ? `${plural(open.length, "line")} to check` : "All lines checked";
  const sub = `${req.title}, ${plural(req.total_lines, "line")}${req.cost_usd ? `, ${money(req.cost_usd)}` : ""}`;
  return (
    <>
      <PageHead title={title} sub={sub} back={{ href: "/queue", label: "Queue" }}>
        {active && <Button busy={busy === "stop"} onClick={() => run("stop", async () => { await api.post(`/requests/${id}/cancel`); await reload(); })}>Stop</Button>}
        {asIs && <Button busy={busy === "asis"} disabled={!!busy} onClick={() => run("asis", async () => { await api.post(`/requests/${id}/resume`, { fix_timing: false }); await reload(); })}>Continue without correcting</Button>}
        {(req.status === "failed" || req.status === "cancelled") && <Button variant="primary" busy={busy === "go"} onClick={() => run("go", async () => { await api.post(`/requests/${id}/resume`); await reload(); })}>Continue</Button>}
        {!active && !open.length && other && <LinkButton href={`/check/${other}`} variant="primary">Check the next title</LinkButton>}
        {!active && open.some((l) => l.target) && <Button variant="primary" busy={busy === "rest"} disabled={!!busy} onClick={checkRest}>Mark all as checked</Button>}
        {!active && <LinkButton href={req.movie_id ? `/movie/${req.movie_id}` : "/"}>Done</LinkButton>}
      </PageHead>
      {active && <Bar tall label="Progress" value={req.progress} />}
      {req.error && !active && <Problem message={req.error} />}
      {foreign && (
        <div role="alert" className="card flex flex-wrap items-center gap-4 bg-warn-bg!">
          <p className="min-w-0 flex-1 basis-72">The subtitle file next to the video was changed by something else, so TransArr left it alone. Your edits are kept here.</p>
          <Button busy={busy === "save"} onClick={() => run("save", async () => { await api.post(`/requests/${id}/save`); setForeign(false); toast("Saved"); })}>Replace that file</Button>
        </div>
      )}
      {!lines.length ? (active ? <Loading /> : null) : (
        // while translating, the lines go under the picture; when checking, they sit beside the editor
        <div className={`grid items-start gap-6 ${active ? "max-w-[60rem]" : "lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]"}`}>
          <div className="flex min-w-0 flex-col gap-5">
            {line && (active
              ? <Frame requestId={null} at={null} className="rounded-card lg:aspect-[2.4]">{line.target && <SubText text={[...lines].reverse().find((l) => l.target)?.target ?? ""} lang={req.target_lang} rtl={rtl} />}</Frame>
              : <Editor key={`${line.id}${line.target}`} line={line} req={req} rtl={rtl} onSaved={onSaved} onNext={next} />)}
            {!active && line && <Strip open={open} lines={lines} cur={line.id} onPick={pick} />}
            {!active && line && settings?.compare_enabled && <Button variant="ghost" className="self-start" onClick={() => setComparing(true)}>Compare services on this scene</Button>}
            {!active && <Button className="lg:hidden" aria-expanded={allLines} onClick={() => setAllLines((v) => !v)}>{allLines ? "Hide the list of lines" : `Show all ${count(lines.length)} lines`}</Button>}
          </div>
          <section className={`card flex flex-col gap-3 p-3.5! ${active ? "" : "lg:sticky lg:top-24 lg:max-h-[calc(100dvh-120px)]"} ${active || allLines ? "" : "max-lg:hidden"}`}>
            <div className="flex flex-col gap-2.5">
              {open.length > 0 && <Chips label="Lines" value={only} onChange={setOnly} options={[{ value: "all", label: "All lines" }, { value: "check", label: "To check", count: open.length }]} />}
              <div className="[&>label]:w-full!"><SearchField label="Search the lines" placeholder="Search the lines" value={q} onChange={setQ} /></div>
            </div>
            <div ref={list} className={`max-h-[55vh] min-h-0 overflow-y-auto ${active ? "" : "lg:max-h-none lg:flex-1"}`}>
              {shown.map((l) => <Row key={l.id} l={l} on={l.id === line?.id && !active} rtl={rtl} lang={req.target_lang} onPick={pick} />)}
              {!shown.length && <p className="p-4 text-mute">No line matches.</p>}
            </div>
          </section>
        </div>
      )}
      {comparing && line && <CompareDialog requestId={id} start={line.position} targetLang={req.target_lang} onClose={() => setComparing(false)} />}
      {(req.status === "completed" || req.status === "needs_review") && <TimingCard req={req} onAct={timing} busy={busy} />}
      {!active && (
        <details className="card">
          <summary className="flex min-h-11 items-center font-medium">File and details</summary>
          <dl className="mt-3 grid gap-x-8 gap-y-3 sm:grid-cols-[auto_1fr]">
            <dt className="text-mute">Status</dt><dd>{STATUS[req.status].label}, {ago(req.completed_at ?? req.created_at)}</dd>
            <dt className="text-mute">From</dt><dd className="wrap-anywhere">{name(req.detected_lang ?? req.source_lang)}{req.secondary_langs.length > 0 && ` with some ${req.secondary_langs.map(name).join(", ")}`}, {req.source_path}</dd>
            <dt className="text-mute">Saved as</dt><dd className="wrap-anywhere">{req.output_exists ? req.output_path : "Not saved, or deleted since"}</dd>
            <dt className="text-mute">Lines</dt><dd className="num">{count(req.done_lines)} of {count(req.total_lines)}</dd>
          </dl>
          <div className="mt-5 flex flex-wrap gap-2.5">
            {req.done_lines > 0 && <a href={`/api/requests/${id}/download`} download className="inline-flex min-h-12 items-center rounded-ctl bg-s2 px-5 font-semibold hover:bg-s3">Download</a>}
            {lines.some((l) => l.status === "flagged") && <Button busy={busy === "again"} onClick={() => again("retranslate-flagged", "Translate the marked lines again?", "Only lines that failed the checks are sent again.")}>Translate the marked lines again</Button>}
            <Button busy={busy === "again"} onClick={() => again("retry", `Translate all of ${req.title} again?`, "Every line is translated again and paid for again. Lines you edited are replaced too.")}>Start over</Button>
            <Button variant="ghost" className="text-bad!" busy={busy === "del"} onClick={async () => {
              if (await ask({ title: `Delete the ${name(req.target_lang)} subtitle?`, body: `This deletes ${req.output_path.split(/[\\/]/).at(-1)} from your library folder. The video and other subtitles stay.${settings?.undo_enabled ? ` The file is kept for ${plural(settings.undo_days, "day")}. Put it back from Tasks.` : ""}`, confirm: "Delete", danger: true }))
                await run("del", async () => { await api.del(`/requests/${id}?delete_file=true`); navigate("/queue"); });
            }}>Delete the subtitle</Button>
          </div>
        </details>
      )}
    </>
  );
}
