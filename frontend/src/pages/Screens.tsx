import { useEffect, useState } from "react";
import { Button, Chips, Icon, Labeled, Loading, PageHead, Problem, useAction, useUi } from "../components/ui";
import { api, useApi, type Advice, type Player, type RtlMode, type Screens, type Seen } from "../lib/api";
import { plural } from "../lib/format";
import { useTarget } from "../lib/langs";

const MARKS = /[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]/g;
const SKY = "linear-gradient(#1b2550, #5a3154 70%, #171125)";
const RESULT: Record<Seen, string> = {
  perfect: "Perfect. This player reads the marks properly, so it gets the strongest ones.",
  jumped: "The mark jumped to the wrong side. This player ignores direction, so TransArr will place the punctuation for it.",
  boxes: "This player shows the marks as boxes, so TransArr will write files without them.",
  boxes_jumped: "Boxes, and the mark jumped. TransArr will write files without marks and place the punctuation itself.",
};
const SHORT: Record<Seen, string> = { perfect: "Reads right", jumped: "Ignores direction", boxes: "Shows boxes", boxes_jumped: "Boxes, ignores direction" };
const MODE: Record<RtlMode, string> = { strong: "the strongest direction marks", standard: "standard direction marks", plain: "no direction marks", flipped: "no marks, with the punctuation placed by hand" };

function Picture({ kind, line, marked, on, onPick, n }: { kind: Seen; line: string; marked: string; on: boolean; onPick: () => void; n: number }) {
  const text = kind.startsWith("boxes") ? marked.replace(MARKS, "▯") : line;
  return (
    <button type="button" aria-pressed={on} aria-label={`Picture ${n}`} onClick={onPick} className={`@container flex aspect-video items-end justify-center rounded-[18px] px-2.5 pb-4 ${on ? "shadow-[0_0_0_4px_#0f0f11,0_0_0_8px_var(--color-accent)]" : ""}`} style={{ background: SKY }}>
      <bdo dir="ltr" style={{ unicodeBidi: "normal" }}><span dir={kind.endsWith("jumped") ? "ltr" : "rtl"} lang="he" className={`sub block whitespace-nowrap! ${kind.startsWith("boxes") ? "text-[clamp(10px,4.7cqw,20px)]" : "text-[clamp(11px,6cqw,22px)]"}`}>{text}</span></bdo>
    </button>
  );
}

function adviceText(a: Advice | null): { tone: string; text: string } | null {
  if (a?.problem === "conflict") return { tone: "text-warn", text: `${a.names.join(" and ")} ${a.names.length === 1 ? "ignores" : "ignore"} direction, but your other players don't. One file can't be right on both, so files follow the others. A different player app on ${a.names[0]} usually solves it.` };
  if (a?.problem === "recheck") return { tone: "text-warn", text: `Files are now written without marks. Play the clip again on ${a.names.join(" and ")} to make sure it still reads right there.` };
  return a ? { tone: "text-ok", text: "Files suit every player you tested." } : null;
}

export function ScreensPage() {
  const { data, error, reload, setData } = useApi<Screens>("/screens");
  const { rtlName, reload: reloadTarget } = useTarget();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const [who, setWho] = useState<string>("");
  const [fresh, setFresh] = useState("Living room TV");
  const [seen, setSeen] = useState<Seen | null>(null);
  const [chars, setChars] = useState<number | null>(null);
  const [changed, setChanged] = useState(false);
  useEffect(() => { if (data && !who) setWho(data.players.length ? String((data.players.find((p) => !p.result) ?? data.players[0]).id) : "new"); }, [data, who]);
  if (error && !data) return <><PageHead title={rtlName || "Screens"} /><Problem message={error} retry={reload} /></>;
  if (!data) return <Loading />;
  const player = data.players.find((p) => String(p.id) === who);
  const apply = (r: { players: Player[]; advice: Advice | null; mode: RtlMode }) => {
    if (r.mode !== data.mode && data.finished_files) setChanged(true);
    setData((d) => d && { ...d, ...r });
    void reload();
  };
  const use = () => run("use", async () => {
    const body = { name: player?.name ?? fresh.trim(), result: seen };
    const r = await (player ? api.put(`/screens/players/${player.id}`, body) : api.post("/screens/players", body)) as { players: Player[]; advice: Advice | null; mode: RtlMode };
    apply(r);
    const saved = r.players.find((p) => p.name === body.name);
    if (saved) setWho(String(saved.id));
    setSeen(null);
    toast(`Saved for ${body.name}`);
  });
  const remove = async (p: Player) => {
    if (await ask({ title: `Remove ${p.name}?`, body: "Files then follow the players that are left.", confirm: "Remove", danger: true }))
      await run("rm", async () => { apply(await api.del(`/screens/players/${p.id}`)); setWho(""); });
  };
  const rewrite = () => run("rewrite", async () => { await api.post("/tasks/rewrite/run"); setChanged(false); toast("Saving finished subtitles again", { href: "/tasks", hrefLabel: "See progress" }); });
  const mark = seen ?? player?.result ?? null;
  const note = adviceText(data.advice);
  const len = chars ?? data.max_line_chars;
  const clip = data.clip;
  return (
    <>
      <PageHead title={`${rtlName} that reads right on your screens`} sub="Players handle right-to-left text differently. Test each one once and TransArr writes files that suit them all." />
      <section className="card">
        <h2>Play the test clip. What do you see?</h2>
        {clip.ready
          ? <p className="mt-1.5 text-mute">The clip appears in your movies as "{clip.name}". Refresh your player's library if you don't see it yet.</p>
          : <p className="mt-1.5 text-mute">First put the one-minute clip next to your movies, so your TV can find it. You can remove it when you're done.</p>}
        <div className="mt-3 flex flex-wrap gap-2.5">
          {clip.ready
            ? <Button busy={busy === "clip"} onClick={() => run("clip", async () => { await api.del("/screens/clip"); await reload(); })}>Remove the clip</Button>
            : <Button variant="primary" busy={busy === "clip"} onClick={() => run("clip", async () => { await api.post("/screens/clip"); await reload(); })}>{busy === "clip" ? "Making the clip" : "Put the clip in my library"}</Button>}
          <a href="/api/screens/clip/video" download className="inline-flex min-h-12 items-center rounded-ctl px-4 text-mute hover:text-text">Download the video</a>
          <a href="/api/screens/clip/subtitle" download className="inline-flex min-h-12 items-center rounded-ctl px-4 text-mute hover:text-text">Download the subtitle</a>
        </div>
        <div className="mt-5 flex flex-wrap items-end gap-4">
          <Chips label="Which screen are you testing?" value={who} onChange={(v) => { setWho(v); setSeen(null); }} options={[...data.players.map((p) => ({ value: String(p.id), label: p.name })), { value: "new", label: data.players.length ? "Add a player" : "New player" }]} />
          {who === "new" && <div className="w-full max-w-72"><Labeled label="Name of this screen">{(id) => <input id={id} className="field" value={fresh} onChange={(e) => setFresh(e.target.value)} />}</Labeled></div>}
        </div>
        <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {(["perfect", "jumped", "boxes", "boxes_jumped"] as const).map((k, i) => <Picture key={k} n={i + 1} kind={k} line={clip.line} marked={clip.marked} on={mark === k} onPick={() => setSeen(k)} />)}
        </div>
        <div className="mt-5 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <p role="status" className="flex-1 basis-80 text-lg">{mark ? RESULT[mark] : "Pick the picture that looks like your screen."}</p>
          <Button variant="primary" busy={busy === "use"} disabled={!seen || seen === player?.result || (who === "new" && !fresh.trim())} onClick={use}>{player?.result && (!seen || seen === player.result) ? "Saved" : `Use this for ${player?.name ?? (fresh.trim() || "this screen")}`}</Button>
        </div>
      </section>
      {changed && (
        <section className="flex flex-wrap items-center gap-4 rounded-card bg-[#17233c] p-6">
          <div className="min-w-0 flex-1 basis-72"><h2>Update the subtitles you already have?</h2><p className="mt-1 text-[#c3d0e8]">New files follow the change. {plural(data.finished_files, "finished file")} can be saved again the same way. It's free and quick.</p></div>
          <div className="flex gap-3"><Button variant="ghost" className="text-white!" onClick={() => setChanged(false)}>Not now</Button><Button variant="accent" busy={busy === "rewrite"} onClick={rewrite}>Save them again</Button></div>
        </section>
      )}
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(330px,400px)]">
        <section className="card">
          <h2 className="mb-4">The same lines on a player that ignores direction</h2>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px]">
              <thead><tr className="text-[17px]"><th scope="col" className="w-[22%] px-3 pb-3 text-left font-medium">Tricky line</th><th scope="col" className="w-[39%] px-3 pb-3 font-medium">Ordinary subtitle file</th><th scope="col" className="w-[39%] px-3 pb-3 font-medium">With TransArr</th></tr></thead>
              <tbody>
                {data.tricky.map((t) => (
                  <tr key={t.name} className="border-t border-line">
                    <th scope="row" className="px-3 py-3.5 text-left font-normal text-mute">{t.name}</th>
                    {[t.plain, t.ours].map((ls, i) => <td key={i} className="px-3 py-3.5 text-center">{ls.map((l, j) => <div key={j} dir="ltr" lang="he" className={`text-[21px] leading-snug font-medium ${i ? "" : "text-bad"}`}>{l}</div>)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <section className="card">
          <h2 className="mb-2">Your players</h2>
          {!data.players.length && <p className="text-mute">None tested yet. Until then files use {MODE[data.mode]}.</p>}
          <ul>
            {data.players.map((p) => (
              <li key={p.id} className="flex min-h-16 items-center gap-3"><span className="min-w-0 flex-1 text-[17px] font-medium break-words">{p.name}</span>
                <span className={p.result === "perfect" ? "text-ok" : p.result ? "text-warn" : "text-mute"}>{p.result ? SHORT[p.result] : "Not tested"}</span>
                <Button variant="ghost" icon="x" aria-label={`Remove ${p.name}`} onClick={() => remove(p)} /></li>
            ))}
          </ul>
          {note && <p className={`mt-2 flex items-start gap-2 ${note.tone}`}><Icon name={note.tone === "text-ok" ? "check" : "warn"} className="mt-0.5" />{note.text}</p>}
          <h2 className="mt-8 mb-3">Line layout</h2>
          <label className="flex flex-col gap-1 font-medium"><span className="num">Longest line: {len} letters</span>
            <input type="range" min={28} max={50} value={len} onChange={(e) => setChars(Number(e.target.value))}
              onPointerUp={() => len !== data.max_line_chars && void run("len", async () => { await api.patch("/settings", { max_line_chars: len }); if (data.finished_files) setChanged(true); await reload(); await reloadTarget(); })}
              onKeyUp={() => len !== data.max_line_chars && void run("len", async () => { await api.patch("/settings", { max_line_chars: len }); if (data.finished_files) setChanged(true); await reload(); })} />
          </label>
          <div aria-hidden className="mt-3 overflow-hidden rounded-2xl px-3 py-7 text-center" style={{ background: SKY }}>
            {data.wraps[String(Math.min(50, Math.max(28, len)))]?.map((w, i) => <div key={i} dir="rtl" lang="he" className="sub text-[15px] whitespace-nowrap!">{w}</div>)}
          </div>
        </section>
      </div>
    </>
  );
}
