import { useCallback, useEffect, useState } from "react";
import { api, type Glossary, type GlossaryInput, type GlossaryTerm } from "../api/client";
import { Button, Card, Empty, Field, Sheet, inputCls, useToast } from "../components/ui";

const blank: GlossaryInput = { external_id: "", media_type: "series", title: "", tone_notes: "", terms: [] };
const blankTerm: GlossaryTerm = { source_term: "", hebrew_term: "", gender: null, case_sensitive: false, notes: null };

export default function GlossariesPage() {
  const [items, setItems] = useState<Glossary[]>([]);
  const [edit, setEdit] = useState<{ open: boolean; g: Glossary | null }>({ open: false, g: null });
  const load = useCallback(() => api.glossaries().then(setItems).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Glossaries</h2>
        <Button kind="primary" onClick={() => setEdit({ open: true, g: null })}>+ New</Button>
      </div>
      {items.length === 0 ? (
        <Card><Empty title="No glossaries">Pin character names, places and gender per title. Link with tmdb:ID / tvdb:ID and Radarr/Sonarr jobs pick it up automatically.</Empty></Card>
      ) : (
        <div className="grid md:grid-cols-2 gap-3">
          {items.map((g) => (
            <button key={g.id} onClick={() => setEdit({ open: true, g })} className="bg-s1 hover:bg-s2 rounded-3xl p-5 text-left min-h-[88px]">
              <div className="font-semibold">{g.title}</div>
              <div className="text-xs text-mute mt-1">{g.external_id ?? "not linked"} · {g.media_type} · {g.terms.length} terms</div>
              {g.terms.length > 0 && (
                <div className="he text-sm text-mute mt-2 truncate" dir="rtl">{g.terms.slice(0, 6).map((t) => t.hebrew_term).join(" · ")}</div>
              )}
            </button>
          ))}
        </div>
      )}
      <Editor open={edit.open} g={edit.g} onClose={() => setEdit({ open: false, g: null })} onSaved={load} />
    </div>
  );
}

function Editor({ open, g, onClose, onSaved }: { open: boolean; g: Glossary | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<GlossaryInput>(blank);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => {
    if (open) setF(g ? { external_id: g.external_id ?? "", media_type: g.media_type, title: g.title, tone_notes: g.tone_notes ?? "", terms: g.terms.map((t) => ({ ...t })) } : { ...blank, terms: [{ ...blankTerm }] });
  }, [open, g]);
  const setTerm = (i: number, patch: Partial<GlossaryTerm>) => setF((x) => ({ ...x, terms: x.terms.map((t, j) => (j === i ? { ...t, ...patch } : t)) }));

  const save = async () => {
    setBusy(true);
    try {
      const body: GlossaryInput = {
        ...f,
        external_id: f.external_id?.trim() || null,
        tone_notes: f.tone_notes?.trim() || null,
        terms: f.terms.filter((t) => t.source_term.trim() && t.hebrew_term.trim()).map(({ id: _id, ...t }) => t),
      };
      if (g) await api.replaceGlossary(g.id, body); else await api.createGlossary(body);
      toast("Glossary saved");
      onSaved(); onClose();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  return (
    <Sheet open={open} onClose={onClose} wide title={g ? g.title : "New glossary"}
      footer={<>
        {g && <Button kind="danger" className="mr-auto" onClick={async () => { if (confirm("Delete glossary?")) { await api.deleteGlossary(g.id); onSaved(); onClose(); } }}>Delete</Button>}
        <Button kind="quiet" onClick={onClose}>Cancel</Button>
        <Button kind="primary" busy={busy} onClick={save} disabled={!f.title.trim()}>Save</Button>
      </>}>
      <div className="flex flex-col gap-5">
        <div className="grid md:grid-cols-3 gap-3">
          <Field label="Title"><input className={inputCls} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="External ID" hint="tmdb:12345 (movie) or tvdb:67890 (series)">
            <input className={inputCls} value={f.external_id ?? ""} placeholder="tvdb:81189" onChange={(e) => setF({ ...f, external_id: e.target.value })} />
          </Field>
          <Field label="Type">
            <select className={inputCls} value={f.media_type} onChange={(e) => setF({ ...f, media_type: e.target.value as "movie" | "series" })}>
              <option value="series">Series</option><option value="movie">Movie</option>
            </select>
          </Field>
        </div>
        <Field label="Tone notes" hint="Sent with every batch, e.g. 'Teen comedy, casual slang; Walter speaks formally'">
          <textarea rows={2} className="p-4 outline-none focus:ring-2 focus:ring-accent/60" value={f.tone_notes ?? ""} onChange={(e) => setF({ ...f, tone_notes: e.target.value })} />
        </Field>
        <div className="flex flex-col gap-2">
          <div className="text-sm text-mute">Terms</div>
          {f.terms.map((t, i) => (
            <div key={i} className="grid grid-cols-[1fr_1fr] md:grid-cols-[1fr_1fr_140px_auto_auto] gap-2 items-center bg-s2/50 rounded-2xl p-2">
              <input className={inputCls} placeholder="Source term" value={t.source_term} onChange={(e) => setTerm(i, { source_term: e.target.value })} />
              <input className={`${inputCls} he`} dir="rtl" lang="he" placeholder="מונח בעברית" value={t.hebrew_term} onChange={(e) => setTerm(i, { hebrew_term: e.target.value })} />
              <select className={inputCls} value={t.gender ?? ""} onChange={(e) => setTerm(i, { gender: (e.target.value || null) as GlossaryTerm["gender"] })}>
                <option value="">Gender —</option><option value="m">זכר (m)</option><option value="f">נקבה (f)</option><option value="plural">רבים</option><option value="neutral">ניטרלי</option>
              </select>
              <button type="button" onClick={() => setTerm(i, { case_sensitive: !t.case_sensitive })} aria-pressed={t.case_sensitive}
                className={`h-[60px] px-4 rounded-2xl text-sm ${t.case_sensitive ? "bg-white text-black" : "bg-s2 text-mute"}`}>Aa</button>
              <button type="button" aria-label="Remove term" onClick={() => setF((x) => ({ ...x, terms: x.terms.filter((_, j) => j !== i) }))}
                className="h-[60px] w-[60px] rounded-2xl text-mute hover:text-bad hover:bg-s2 text-xl">×</button>
            </div>
          ))}
          <Button onClick={() => setF((x) => ({ ...x, terms: [...x.terms, { ...blankTerm }] }))}>+ Add term</Button>
        </div>
      </div>
    </Sheet>
  );
}
