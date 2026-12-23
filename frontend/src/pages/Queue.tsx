import { FailActions } from "../components/FailActions";
import { useEffect, useRef, useState } from "react";
import { Frame, SubText } from "../components/Frame";
import { SmallPoster, STATUS } from "../components/media";
import { Bar, Button, Empty, Icon, LinkButton, Loading, PageHead, Problem, TONE, useAction, useUi } from "../components/ui";
import { api, useApi, type Batch, type Queue, type QueueItem } from "../lib/api";
import { count, duration, money, plural } from "../lib/format";
import { useLangs, useTarget } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link } from "../lib/router";

interface Live { id: number; at: number; text: string }
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Finished lines come in groups; play them one by one so they can be read. */
function useLiveLine(running: QueueItem[]) {
  const waiting = useRef<Live[]>([]);
  const [now, setNow] = useState<Live | null>(null);
  const [shot, setShot] = useState<{ id: number; at: number; when: number } | null>(null);
  useLive({
    "request.line": (l) => {
      if (l.target && l.status !== "flagged") waiting.current = [...waiting.current, { id: l.request_id, at: (l.start_ms + l.end_ms) / 2, text: l.target }].slice(-24);
    },
  });
  useEffect(() => {
    const step = () => {
      const next = still() ? waiting.current.at(-1) : waiting.current.shift();
      if (still()) waiting.current = [];
      if (!next) return;
      setNow(next);
      // a new picture costs a read from the NAS: one every 12 seconds is plenty
      setShot((s) => (s && s.id === next.id && Date.now() - s.when < 12000 ? s : { id: next.id, at: next.at, when: Date.now() }));
    };
    const t = setInterval(step, 2600);
    return () => clearInterval(t);
  }, []);
  const item = running.find((r) => r.id === now?.id) ?? running[0];
  return { item, text: item && now?.id === item.id ? now.text : null, shot: item && shot?.id === item.id ? shot : null };
}

function Row({ r, paused, onAct, onDone }: { r: QueueItem; paused: boolean; onDone: () => Promise<unknown>; onAct: (r: QueueItem, what: "stop" | "again") => void }) {
  const waiting = r.status === "pending";
  const say = r.running ? (paused ? "Pausing" : r.phase === "listening" ? "Listening to the sound" : r.phase === "extracting" ? "Reading the video" : r.phase === "timing" ? "Checking the timing" : r.phase === "reading" ? "Reading the story" : `${Math.min(99, r.progress)}%`)
    : waiting && r.waiting_until ? "At half price, back within a day"
    : waiting ? (r.progress ? `Waiting at ${Math.min(99, r.progress)}%` : "Waiting") : r.status === "needs_review" ? `${count(r.flagged_lines)} to check` : STATUS[r.status].label;
  const home = r.movie_id ? `/movie/${r.movie_id}` : r.show_id ? `/show/${r.show_id}` : `/check/${r.id}`;
  return (
    <li className={r.status === "failed" ? "py-1.5" : ""}><div className="flex items-center gap-1">
      <Link href={waiting ? home : `/check/${r.id}`} className="flex min-h-16 min-w-0 flex-1 items-center gap-3.5 rounded-ctl hover:text-accent">
        <SmallPoster url={r.poster_url} title={r.title} />
        <span className="min-w-0 flex-1 py-1"><span className="line-clamp-2 font-medium break-words">{r.title}</span>{r.error && r.status === "failed" && <span className="block text-sm text-mute">{r.error}</span>}</span>
        <span className={`num whitespace-nowrap ${r.running ? "text-accent" : TONE[STATUS[r.status].tone]}`}>{say}</span>
      </Link>
      {(r.running || waiting) && <Button variant="ghost" icon="x" aria-label={`Stop ${r.title}`} onClick={() => onAct(r, "stop")} />}
      {r.status === "cancelled" && <Button aria-label={`Continue ${r.title}`} title="Continue from where it stopped" onClick={() => onAct(r, "again")}>Continue</Button>}
    </div>
      {r.status === "failed" && <div className="pt-2 pb-2 sm:pl-12"><FailActions req={r} onDone={onDone} /></div>}
    </li>
  );
}

function Stopped({ b, first, onGo, busy }: { b: Batch; first: number | undefined; onGo: (body: object) => void; busy: boolean }) {
  const [cap, setCap] = useState(String(Math.ceil((b.cap_usd ?? 0) * 1.5)));
  const n = Number(cap.replace(/[$\s]/g, ""));
  if (b.paused_reason === "trial") {
    return (
      <section className="flex flex-wrap items-center gap-4 rounded-card bg-info-bg p-6">
        <div className="min-w-0 flex-1 basis-72"><h2>The first title is ready</h2><p className="mt-1 text-info">Look at it, then continue with the other {count(b.total - b.done)}.</p></div>
        <div className="flex flex-wrap gap-3">{first && <LinkButton href={`/check/${first}`} className="bg-info-ctl! hover:bg-info-ctl-hover!">Look at it</LinkButton>}<Button variant="accent" busy={busy} onClick={() => onGo({})}>Continue with the rest</Button></div>
      </section>
    );
  }
  if (b.paused_reason === "service") {
    return (
      <section className="flex flex-wrap items-center gap-4 rounded-card bg-bad-bg p-6">
        <div className="min-w-0 flex-1 basis-72"><h2>Your AI service stopped working</h2><p className="mt-1 text-[#f0cccc]">{plural(b.total - b.done, "title")} waiting, and finished lines are kept. The log says what went wrong.</p></div>
        <div className="flex flex-wrap gap-3"><LinkButton href="/log" className="bg-[#5a2b2b]! hover:bg-[#6b3535]!">Open the log</LinkButton><Button variant="primary" busy={busy} onClick={() => onGo({})}>Try again</Button></div>
      </section>
    );
  }
  if (b.paused_reason !== "cap") return null;
  return (
    <section className="flex flex-wrap items-end gap-4 rounded-card bg-warn-bg p-6">
      <div className="min-w-0 flex-1 basis-72"><h2>Stopped at your {money(b.cap_usd ?? 0)} limit</h2><p className="mt-1 text-[#ecd9bd]">{count(b.total - b.done)} titles are left. Finished lines are kept.</p></div>
      <label className="flex flex-col gap-1.5 font-medium">New limit, in dollars<input className="field w-36!" inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} /></label>
      <Button variant="primary" className="min-h-13!" busy={busy} disabled={!(n > b.spent_usd)} onClick={() => onGo({ cap_usd: n })}>Continue</Button>
    </section>
  );
}

export function QueuePage() {
  const { data, error, reload, setData } = useApi<Queue>("/queue");
  const { name } = useTarget();
  const { isRtl } = useLangs();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const soon = useDebounced(reload, 700);
  useLive({
    "request.progress": (r) => {
      setData((d) => d && { ...d, running: d.running.map((x) => (x.id === r.id ? { ...x, ...r } : x)) });
      if (r.status !== "in_progress" || !data?.running.some((x) => x.id === r.id)) soon();
    },
    "request.created": soon, "request.deleted": soon, "batch.changed": soon, "queue.changed": soon, reconnected: soon,
  });
  const live = useLiveLine(data?.running ?? []);
  if (error && !data) return <><PageHead title="Queue" /><Problem message={error} retry={reload} /></>;
  if (!data) return <Loading />;

  const open = data.batches.filter((b) => b.status === "running" || b.status === "paused");
  const active = data.running.length + data.waiting_total;
  const stopped = open.filter((b) => b.status === "paused");
  const paused = data.paused || (open.length > 0 && stopped.length === open.length && !data.running.length);
  const shownBatches = open.length ? open : active ? [] : data.batches.filter((b) => b.status === "completed");
  const total = shownBatches.reduce((a, b) => a + b.total, 0);
  const done = shownBatches.reduce((a, b) => a + b.done, 0);
  const spent = open.reduce((a, b) => a + b.spent_usd, 0);
  const cap = open.length === 1 ? open[0].cap_usd : null;
  const money_ = spent > 0 ? `${money(spent)}${cap ? ` of ${money(cap)}` : ""} spent` : null;
  const status = active
    ? [data.paused ? "Paused. Finished lines are kept" : paused ? "Waiting for you" : `About ${duration(data.seconds_left)} left`, money_].filter(Boolean).join(", ")
    : data.finished.length ? "Nothing is waiting" : "Pick titles in your library and they show up here.";
  const title = total && (active || open.length) ? `${count(done)} of ${count(total)} done` : active ? `Translating ${plural(active, "title")}` : "The queue is empty";
  const resume = (body: object = {}) => run("go", async () => { await api.post("/queue/resume", body); await reload(); });
  const act = (r: QueueItem, what: "stop" | "again") => run(`r${r.id}`, async () => {
    if (what === "stop" && !(await ask({ title: `Stop translating ${r.title}?`, body: "Lines that are already done are kept, so you can continue later.", confirm: "Stop" }))) return;
    await api.post(`/requests/${r.id}/${what === "stop" ? "cancel" : "resume"}`);
    await reload();
  });
  const cancelBatch = async (b: Batch) => {
    if (await ask({ title: "Stop this batch?", body: `${plural(b.total - b.done, "title")} won't be translated. Finished subtitles stay where they are.`, confirm: "Stop the batch", danger: true }))
      await run("stop", async () => { await api.post(`/batches/${b.id}/cancel`); await reload(); });
  };
  const checkAll = async () => {
    const { lines, titles } = data.check;
    const where = titles > 1 ? ` in ${plural(titles, "title")}` : "";
    if (await ask({ title: `Mark ${plural(lines, "line")}${where} as checked?`, body: "They keep the text they have now, and the subtitle files don't change. Lines without a translation stay marked.", confirm: "Mark as checked" }))
      await run("check", async () => {
        const r = await api.post<{ left: number }>("/requests/check-all");
        await reload();
        toast(r.left ? `${plural(r.left, "line")} without a translation still need a look` : "All lines are marked as checked");
      });
  };
  const clearable = data.finished.filter((r) => r.status !== "needs_review").length;
  const clearHistory = async () => {
    if (await ask({ title: "Clear the history?", body: "Finished, stopped and failed translations leave this list. Subtitle files stay where they are, and Stats keep their numbers. Titles with lines to check are kept.", confirm: "Clear history", danger: true }))
      await run("clear", async () => {
        const r = await api.post<{ removed: number }>("/requests/clear", { statuses: ["completed", "cancelled", "failed"] });
        await reload();
        toast(r.removed ? `${plural(r.removed, "translation")} cleared from the history` : "There was nothing to clear");
      });
  };
  const it = live.item;
  const more = data.waiting_total - data.waiting.length;
  return (
    <>
      <PageHead title={title} sub={status}>
        {active > 0 && (data.paused ? <Button busy={busy === "go"} icon="play" onClick={() => resume()}>Continue</Button>
          : !paused && <Button busy={busy === "pause"} icon="pause" onClick={() => run("pause", async () => { await api.post("/queue/pause"); await reload(); })}>Pause</Button>)}
        {data.check.first_id && <LinkButton href={`/check/${data.check.first_id}`} variant="primary">Check {plural(data.check.lines, "line")}</LinkButton>}
        {data.check.first_id && <Button busy={busy === "check"} disabled={!!busy} onClick={checkAll}>Mark all as checked</Button>}
        {!active && !data.check.first_id && <LinkButton href="/" variant="primary">Open your library</LinkButton>}
      </PageHead>
      {total > 0 && (active > 0 || open.length > 0) && <Bar tall label="Batch progress" value={(100 * (done + data.running.reduce((a, r) => a + r.progress / 100, 0))) / total} />}
      {stopped.map((b) => <Stopped key={`${b.id}${b.cap_usd}`} b={b} first={data.finished.find((r) => r.batch_id === b.id)?.id} busy={busy === "go"} onGo={resume} />)}
      {!active && !data.finished.length ? (
        <Empty title="Nothing here yet" action={<LinkButton href="/" variant="primary">Choose what to translate</LinkButton>}>Every translation shows up here while it runs, with its lines appearing live.</Empty>
      ) : (
        <div className={`grid items-start gap-6 ${it ? "lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]" : ""}`}>
          {it && (
            <section className="flex min-w-0 flex-col gap-4">
              <Frame requestId={live.shot?.id ?? null} at={live.shot?.at ?? null}>
                {live.text ? <SubText text={live.text} lang={it.target_lang} rtl={isRtl(it.target_lang)} />
                  : <span className="px-6 text-center text-lg text-white/80">{it.phase === "extracting" ? "Getting the subtitles out of the video. This can take a few minutes" : it.phase === "reading" ? "Reading the whole story first" : `Finished ${name} lines appear here`}</span>}
              </Frame>
              <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
                <Link href={`/check/${it.id}`} className="text-[22px] font-semibold break-words hover:text-accent">{it.title}</Link>
                <span className="num text-lg text-accent">{it.phase === "extracting" ? "Reading the video" : it.phase === "reading" ? "Reading the story" : `Line ${count(it.done_lines)} of ${count(it.total_lines)}`}</span>
              </div>
            </section>
          )}
          <section className="card">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
              <h2>{open.length ? "This batch" : active ? "Up next" : "Just finished"}</h2>
              {clearable > 0 && <Button variant="ghost" icon="trash" busy={busy === "clear"} disabled={!!busy} onClick={clearHistory}>Clear history</Button>}
            </div>
            <ul className={it ? "" : "lg:grid lg:grid-cols-2 lg:gap-x-10"}>
              {[...data.running, ...(it ? data.finished.filter((r) => r.status === "needs_review" || r.status === "failed").slice(0, 6) : data.finished), ...data.waiting].map((r) => <Row key={r.id} r={r} paused={data.paused} onAct={act} onDone={reload} />)}
            </ul>
            {more > 0 && <p className="num mt-3 text-mute">{count(more)} more waiting</p>}
            {it && data.finished.some((r) => r.status === "completed") && (
              <details className="mt-3">
                <summary className="inline-flex min-h-11 items-center text-mute hover:text-text">Finished</summary>
                <ul>{data.finished.filter((r) => r.status === "completed" || r.status === "cancelled").map((r) => <Row key={r.id} r={r} paused={false} onAct={act} onDone={reload} />)}</ul>
              </details>
            )}
            {open.map((b) => <Button key={b.id} variant="ghost" className="mt-2 text-bad!" busy={busy === "stop"} onClick={() => cancelBatch(b)}><Icon name="stop" size={18} />{open.length > 1 ? `Stop ${b.title}` : "Stop the batch"}</Button>)}
          </section>
        </div>
      )}
    </>
  );
}
