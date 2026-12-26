import { useEffect, useMemo, useState } from "react";
import { Button, Icon, Labeled, Modal, Problem, SearchField, useAction } from "../components/ui";
import { api, useApi, type Movie, type Page, type Show, type Term } from "../lib/api";
import { plural } from "../lib/format";
import { useLangs } from "../lib/langs";
import { HELP } from "./help";
import { Card, useSettings } from "./store";

const FIRST = 6; // titles in view before "Show all"
const HITS = 20; // terms in view for one search

type Group = { scope: string; title: string; terms: Term[]; latest: number };

/** One row per title. What counts everywhere comes first, then the title that got a term last. */
function byTitle(terms: Term[]): Group[] {
  const groups = new Map<string, Group>();
  for (const t of terms) {
    const g = groups.get(t.scope) ?? { scope: t.scope, title: t.scope_title ?? "Everywhere", terms: [], latest: 0 };
    g.terms.push(t);
    g.latest = Math.max(g.latest, t.id);
    groups.set(t.scope, g);
  }
  return [...groups.values()].sort((a, b) => Number(b.scope === "global") - Number(a.scope === "global") || b.latest - a.latest);
}

/** `where` adds the title under each term, for a list that mixes titles. */
function TermList({ terms, where, onChange }: { terms: Term[]; where?: boolean; onChange: () => Promise<unknown> }) {
  const { s } = useSettings();
  const { list, name } = useLangs();
  const { busy, run } = useAction();
  const rtl = (c: string | null) => !!list.find((l) => l.code === (c || s.target_languages[0]))?.rtl;
  // With one language to translate to, "Hebrew only" on every line says nothing.
  const only = (c: string | null) => c && (s.target_languages.length > 1 || !s.target_languages.includes(c)) ? `${name(c)} only` : "";
  return (
    <ul className="-mx-2">
      {terms.map((t) => {
        const note = [where && (t.scope_title ?? "Everywhere"), only(t.target_lang)].filter(Boolean).join(", ");
        return (
          <li key={t.id} className="flex items-center gap-3 rounded-ctl py-1 pl-3 hover:bg-s2">
            <div className="min-w-0 flex-1 py-1.5">
              <div className="flex gap-4">
                <span className="min-w-0 flex-1 break-words" dir="auto">{t.source_term}</span>
                <span className="min-w-0 flex-1 break-words" dir={rtl(t.target_lang) ? "rtl" : "ltr"} lang={t.target_lang ?? s.target_languages[0]}>{t.target_term}</span>
              </div>
              {note && <p className="text-sm break-words text-mute">{note}</p>}
            </div>
            <Button variant="ghost" icon="trash" aria-label={`Delete ${t.source_term}`} busy={busy === `d${t.id}`} onClick={() => run(`d${t.id}`, async () => { await api.del(`/glossary/${t.id}`); await onChange(); })} />
          </li>
        );
      })}
    </ul>
  );
}

function ScopeSelect({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  const { data: shows } = useApi<Page<Show>>("/shows?size=200");
  const { data: movies } = useApi<Page<Movie>>("/movies?size=200");
  return (
    <select id={id} className="field" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="global">Everywhere</option>
      {!!shows?.items.length && <optgroup label="Shows">{shows.items.map((x) => <option key={x.id} value={`show:${x.id}`}>{x.title}</option>)}</optgroup>}
      {!!movies?.items.length && <optgroup label="Movies">{movies.items.map((x) => <option key={x.id} value={`movie:${x.id}`}>{x.title}</option>)}</optgroup>}
    </select>
  );
}

/** With `scope` the term belongs to that title; without it, the form asks. */
function TermForm({ scope, onAdded }: { scope?: string; onAdded: () => Promise<unknown> }) {
  const { s } = useSettings();
  const { name } = useLangs();
  const [d, setD] = useState({ source: "", target: "", lang: "", scope: "global" });
  const { busy, run } = useAction();
  const add = () => run("add", async () => {
    const [kind, id] = (scope ?? d.scope).split(":");
    await api.post("/glossary", {
      source_term: d.source, target_term: d.target, target_lang: d.lang || null, case_sensitive: false,
      show_id: kind === "show" ? Number(id) : null, movie_id: kind === "movie" ? Number(id) : null,
    });
    setD({ ...d, source: "", target: "" });
    await onAdded();
  });
  return (
    <form className="grid items-end gap-3 md:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void add(); }}>
      <Labeled label="Original">{(id) => <input id={id} autoFocus className="field" value={d.source} onChange={(e) => setD({ ...d, source: e.target.value })} />}</Labeled>
      <Labeled label="Translation">{(id) => <input id={id} className="field" dir="auto" value={d.target} onChange={(e) => setD({ ...d, target: e.target.value })} />}</Labeled>
      {!scope && <Labeled label="Where it applies">{(id) => <ScopeSelect id={id} value={d.scope} onChange={(v) => setD({ ...d, scope: v })} />}</Labeled>}
      {s.target_languages.length > 1 && (
        <Labeled label="Language">
          {(id) => <select id={id} className="field" value={d.lang} onChange={(e) => setD({ ...d, lang: e.target.value })}><option value="">All target languages</option>{s.target_languages.map((c) => <option key={c} value={c}>{name(c)}</option>)}</select>}
        </Labeled>
      )}
      <div className="md:col-span-2"><Button type="submit" variant="primary" busy={busy === "add"} disabled={!d.source.trim() || !d.target.trim()}>Add term</Button></div>
    </form>
  );
}

function TitleTerms({ group, onClose, onChange }: { group: Group; onClose: () => void; onChange: () => Promise<unknown> }) {
  const [adding, setAdding] = useState(false);
  return (
    <Modal title={group.title} onClose={onClose}>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <p className="text-mute">{plural(group.terms.length, "term")}, {group.scope === "global" ? "used for every title" : "used only here"}</p>
        {!adding && <Button onClick={() => setAdding(true)}>Add a term</Button>}
      </div>
      {adding && <div className="mb-5"><TermForm scope={group.scope} onAdded={onChange} /></div>}
      <TermList terms={group.terms} onChange={onChange} />
    </Modal>
  );
}

export function GlossaryCard({ nonce }: { nonce: number }) {
  const { data, error, reload } = useApi<Term[]>("/glossary");
  useEffect(() => { if (nonce) void reload(); }, [nonce, reload]);
  const [query, setQuery] = useState("");
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const groups = useMemo(() => byTitle(data ?? []), [data]);
  const opened = groups.find((g) => g.scope === open);
  const gone = !!data && open !== null && !opened;
  useEffect(() => { if (gone) setOpen(null); }, [gone]); // its last term was deleted
  const q = query.trim().toLowerCase();
  const titles = q ? groups.filter((g) => g.title.toLowerCase().includes(q)) : groups;
  const hits = q ? (data ?? []).filter((t) => `${t.source_term}\n${t.target_term}`.toLowerCase().includes(q)) : [];
  const shown = all ? titles : titles.slice(0, FIRST);
  return (
    <Card title="Names and terms" help={HELP.glossary} sub="Always translated the way you write them here.">
      {error && <Problem message={error} retry={reload} />}
      {!!data?.length && <SearchField wide value={query} onChange={setQuery} label="Search names and terms" placeholder="Search a word or a title" />}
      {!!shown.length && (
        <ul className="-mx-2">
          {shown.map((g) => (
            <li key={g.scope}>
              <button type="button" aria-haspopup="dialog" onClick={() => setOpen(g.scope)} className="press flex min-h-13 w-full items-center gap-4 rounded-ctl px-3 text-left hover:bg-s2">
                <span className="min-w-0 flex-1 font-medium break-words">{g.title}</span>
                <span className="num shrink-0 text-mute">{plural(g.terms.length, "term")}</span>
                <Icon name="next" size={18} className="text-mute" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {!!hits.length && <TermList where terms={hits.slice(0, HITS)} onChange={reload} />}
      {hits.length > HITS && <p className="text-mute">{plural(hits.length - HITS, "more term")}. Type more letters to find the right one.</p>}
      {q && !titles.length && !hits.length && <p className="text-mute">Nothing matches “{query.trim()}”.</p>}
      {data?.length === 0 && <p className="text-mute">Nothing yet. TransArr adds the names it finds when it reads a title&apos;s story, and you can add your own.</p>}
      <div className="flex flex-wrap gap-2.5">
        <Button onClick={() => setAdding(true)}>Add a term</Button>
        {titles.length > FIRST && <Button variant="ghost" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${titles.length} titles`}</Button>}
      </div>
      {opened && <TitleTerms key={opened.scope} group={opened} onClose={() => setOpen(null)} onChange={reload} />}
      {adding && <Modal title="Add a term" onClose={() => setAdding(false)}><TermForm onAdded={async () => { await reload(); setAdding(false); }} /></Modal>}
    </Card>
  );
}
