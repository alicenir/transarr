import { useEffect, useState } from "react";
import { api, useApi, type Character, type Gender, type PersonLines, type Story, type Term } from "../lib/api";
import { ago, bare, plural } from "../lib/format";
import { useTarget } from "../lib/langs";
import { Button, Labeled, useAction, useUi } from "./ui";

const FACES = ["#ffb7a5", "#a8d5ff", "#ffd98a", "#b9e6c4", "#d9c2ff", "#ffc2dd", "#c5e3e6"];
type Kind = "movie" | "show";

function Person({ c, color, onChange, onRemove, onOpen, open }: { c: Character; color: string; onChange: (c: Character) => void; onRemove: () => void; onOpen: () => void; open: boolean }) {
  const { rtl, code } = useTarget();
  const [d, setD] = useState(c);
  useEffect(() => setD(c), [c]);
  const pick: [Gender, string][] = [["f", "She"], ["m", "He"], ["group", "Group"]];
  const commit = () => { if (d.name.trim() && JSON.stringify(d) !== JSON.stringify(c)) onChange({ ...d, name: d.name.trim(), edited: true }); };
  return (
    <li className="py-1">
      <div className="flex min-h-[72px] flex-wrap items-center gap-x-4 gap-y-2">
        <span aria-hidden className="grid h-[46px] w-[46px] shrink-0 place-items-center rounded-full text-[19px] font-semibold text-deep" style={{ background: color }}>{c.name[0]?.toUpperCase()}</span>
        <button type="button" aria-expanded={open} onClick={onOpen} className="min-w-0 flex-1 basis-40 rounded-lg text-left">
          <strong className="text-lg font-semibold break-words">{c.name}</strong>{c.target_name && <span dir={rtl ? "rtl" : "ltr"} lang={code} className="ml-2 text-lg text-soft">{c.target_name}</span>}
          <span className="block text-mute">{c.note || (c.gender === "unknown" ? "Not sure who this is" : "Edit")}</span>
        </button>
        <span role="group" aria-label={`${c.name} is`} className="flex rounded-2xl bg-s2 p-1">
          {pick.map(([v, label]) => <button key={v} type="button" aria-pressed={c.gender === v} aria-label={`${c.name}: ${label}`} onClick={() => onChange({ ...c, gender: v, edited: true })} className={`min-h-11 min-w-15 rounded-xl px-3 font-medium ${c.gender === v ? "bg-white text-black" : "text-soft"}`}>{label}</button>)}
        </span>
      </div>
      {open && (
        <div className="mt-1 mb-3 grid gap-3 rounded-[18px] bg-s2 p-4 [&_.field]:bg-s3! sm:grid-cols-2">
          <Labeled label="Name">{(id) => <input id={id} className="field" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} onBlur={commit} />}</Labeled>
          <Labeled label="Name in the subtitles">{(id) => <input id={id} dir="auto" className="field" value={d.target_name} onChange={(e) => setD({ ...d, target_name: e.target.value })} onBlur={commit} />}</Labeled>
          <div className="sm:col-span-2"><Labeled label="Who this is">{(id) => <input id={id} className="field" maxLength={120} value={d.note} onChange={(e) => setD({ ...d, note: e.target.value })} onBlur={commit} />}</Labeled></div>
          <div><Button variant="ghost" className="text-bad!" onClick={onRemove}>Remove {c.name}</Button></div>
        </div>
      )}
    </li>
  );
}

function Changes({ kind, id, person, nonce }: { kind: Kind; id: number; person: Character; nonce: number }) {
  const { data } = useApi<PersonLines>(`/story/${kind}/${id}/lines?name=${encodeURIComponent(person.name)}&v=${nonce}`);
  const { rtl, code } = useTarget();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  if (!data?.lines.length) return null;
  const again = async () => {
    if (!(await ask({ title: `Translate ${plural(data.total, "line")} again?`, body: `Only lines said by or to ${person.name}. Lines you edited yourself are kept.`, confirm: "Translate again" }))) return;
    await run("again", async () => {
      for (const r of data.request_ids) await api.post(`/requests/${r}/retranslate-people`, { names: [person.name] });
      toast(`Fixing the lines with ${person.name}`, { href: "/queue", hrefLabel: "Open queue" });
    });
  };
  return (
    <section className="rounded-card bg-[#17233c] p-[18px] sm:p-6">
      <h2>What it changes</h2>
      <p className="mt-1.5 mb-4 text-[#c3d0e8]">Lines said by or to {person.name}, as they are now.</p>
      <ul className="flex flex-col gap-5">
        {data.lines.slice(0, 5).map((l, i) => (
          <li key={i}><span className="text-[#c3d0e8]">{[l.speaker, l.addressee].filter(Boolean).join(" to ")}: {bare(l.source)}</span>
            <div dir={rtl ? "rtl" : "ltr"} lang={code} className="mt-1 text-[24px] leading-snug font-medium whitespace-pre-line">{bare(l.target ?? "")}</div></li>
        ))}
      </ul>
      {data.total > 0 && <Button variant="accent" className="mt-5" busy={busy === "again"} onClick={again}>Translate {plural(data.total, "line")} again</Button>}
    </section>
  );
}

function Words({ kind, id }: { kind: Kind; id: number }) {
  const { data, reload } = useApi<Term[]>(`/glossary?${kind}_id=${id}`);
  const { rtl, code, name } = useTarget();
  const [adding, setAdding] = useState(false);
  const [d, setD] = useState({ a: "", b: "" });
  const { busy, run } = useAction();
  return (
    <section className="card">
      <h2 className="mb-2">Names and words</h2>
      {!data?.length && !adding && <p className="mb-2 text-mute">Always translate a place, nickname or term the same way.</p>}
      <ul>
        {data?.map((t) => (
          <li key={t.id} className="flex min-h-13 items-center gap-4 text-lg"><span className="min-w-0 flex-1 break-words">{t.source_term}</span><span dir={rtl ? "rtl" : "ltr"} lang={code} className="font-medium">{t.target_term}</span>
            <Button variant="ghost" icon="x" aria-label={`Remove ${t.source_term}`} onClick={() => run("del", async () => { await api.del(`/glossary/${t.id}`); await reload(); })} /></li>
        ))}
      </ul>
      {adding ? (
        <form className="mt-2 grid gap-3" onSubmit={(e) => { e.preventDefault(); void run("add", async () => { await api.post("/glossary", { source_term: d.a.trim(), target_term: d.b.trim(), [`${kind}_id`]: id }); setD({ a: "", b: "" }); await reload(); }); }}>
          <Labeled label="In the original">{(x) => <input id={x} autoFocus className="field" value={d.a} onChange={(e) => setD({ ...d, a: e.target.value })} />}</Labeled>
          <Labeled label={`In ${name}`}>{(x) => <input id={x} dir="auto" className="field" value={d.b} onChange={(e) => setD({ ...d, b: e.target.value })} />}</Labeled>
          <div className="flex gap-2"><Button type="submit" variant="primary" busy={busy === "add"} disabled={!d.a.trim() || !d.b.trim()}>Add</Button><Button variant="ghost" onClick={() => setAdding(false)}>Close</Button></div>
        </form>
      ) : <Button className="mt-2" onClick={() => setAdding(true)}>Add a word</Button>}
    </section>
  );
}

/** What the translator knows about a title. `readFrom` is the movie or episode to read when nothing is known yet. */
export function StoryPanel({ kind, id, readFrom, nonce }: { kind: Kind; id: number; readFrom: { id: number; label: string } | null; nonce: number }) {
  const { data, setData, reload } = useApi<Story>(`/story/${kind}/${id}`);
  const { name } = useTarget();
  const { busy, run } = useAction();
  const { toast } = useUi();
  const [text, setText] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [looked, setLooked] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => { void reload(); }, [nonce, reload]);
  useEffect(() => { if (data) setText(data.summary); }, [data]);
  if (!data) return null;
  const save = (p: Partial<Story>) => {
    setData((d) => d && { ...d, ...p });
    return run("save", async () => setData(await api.put<Story>(`/story/${kind}/${id}`, p)));
  };
  const people = (f: (l: Character[]) => Character[]) => save({ characters: f(data.characters) });
  const person = data.characters.find((c) => c.name === looked) ?? data.characters[0];
  const read = () => run("read", async () => { await api.post(`/story/${kind === "movie" ? "movie" : "episode"}/${readFrom!.id}/read`); await reload(); toast("Read. Check who is who below."); });
  const shown = all ? data.characters : data.characters.slice(0, 8);
  const empty = !data.characters.length && !data.summary;
  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]">
      <div className="flex min-w-0 flex-col gap-5">
        <section className="card">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1 basis-60">
              <h2>Who's in it</h2>
              <p className="mt-1.5 text-mute">{empty ? "The AI reads the subtitles once and notes who everyone is, so she is never called he. Full story does this on its own when it translates." : "Found by reading the subtitles. Correct a mistake here and new translations follow it."}</p>
            </div>
            {readFrom && <Button busy={busy === "read"} onClick={read}>{busy === "read" ? "Reading, about a minute" : empty ? readFrom.label : "Read again"}</Button>}
          </div>
          <ul className="mt-3">
            {shown.map((c, i) => (
              <Person key={c.name} c={c} color={FACES[i % FACES.length]} open={open === c.name} onOpen={() => { setOpen(open === c.name ? null : c.name); setLooked(c.name); }}
                onChange={(n) => { setLooked(n.name); if (open === c.name) setOpen(n.name); void people((l) => l.map((x) => (x.name === c.name ? n : x))); }}
                onRemove={() => { setOpen(null); void people((l) => l.filter((x) => x.name !== c.name)); }} />
            ))}
          </ul>
          <div className="mt-2 flex flex-wrap gap-2">
            {data.characters.length > shown.length && <Button onClick={() => setAll(true)}>Show all {data.characters.length}</Button>}
            {!empty && <Button variant="ghost" icon="plus" onClick={() => { const n = `Person ${data.characters.length + 1}`; setAll(true); setOpen(n); void people((l) => [...l, { name: n, aliases: [], target_name: "", gender: "unknown", note: "", edited: true }]); }}>Add someone</Button>}
          </div>
        </section>
        <section className="card">
          <h2 className="mb-3">The story</h2>
          <Labeled label="What the translator knows. Edit it freely." hint={data.read_at ? `Read ${ago(data.read_at)}.` : undefined}>
            {(x) => <textarea id={x} dir="auto" rows={4} className="field text-[17px]!" placeholder="Two siblings cross the country by train. They tease each other all the way." value={text} onChange={(e) => setText(e.target.value)} onBlur={() => { if (text.trim() !== data.summary) void save({ summary: text.trim() }); }} />}
          </Labeled>
          <div className="mt-5 grid gap-5 sm:grid-cols-2">
            <Labeled label="How they talk">{(x) => <select id={x} className="field" value={data.register} onChange={(e) => save({ register: e.target.value as Story["register"] })}><option value="everyday">Everyday {name}</option><option value="slang">Street slang</option><option value="formal">Formal</option><option value="period">Period or fantasy</option></select>}</Labeled>
            <Labeled label="Swearing">{(x) => <select id={x} className="field" value={data.swearing} onChange={(e) => save({ swearing: e.target.value as Story["swearing"] })}><option value="keep">As strong as the original</option><option value="soften">Softer</option></select>}</Labeled>
          </div>
          {data.episodes.length > 0 && (
            <details className="mt-4"><summary className="inline-flex min-h-11 items-center text-mute hover:text-text">What happened, episode by episode</summary>
              <ul className="mt-1 grid gap-3">{data.episodes.map((e) => <li key={e.episode_id}><span className="num text-mute">S{e.season} E{e.number}{e.title && `, ${e.title}`}</span><br />{e.summary}</li>)}</ul>
            </details>
          )}
        </section>
      </div>
      <div className="flex min-w-0 flex-col gap-5">
        {person && <Changes kind={kind} id={id} person={person} nonce={nonce} />}
        <Words kind={kind} id={id} />
      </div>
    </div>
  );
}
