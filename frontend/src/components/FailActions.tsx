import { useState } from "react";
import { api, useApi, type FailKind, type OtherSource, type Req } from "../lib/api";
import { navigate } from "../lib/router";
import { Button, Choices, LinkButton, Loading, Modal, Problem, useAction, useUi } from "./ui";

type Way = { label: string; body?: object };
/** What can be done about each kind of failure; the first one is the best bet. */
const WAYS: Record<FailKind, { go: Way[]; other?: "first" | "last"; link?: [string, string] }> = {
  off: { go: [{ label: "Correct the timing and translate" }, { label: "Translate as it is", body: { fix_timing: false } }], other: "last" },
  cut: { go: [{ label: "Translate anyway", body: { fix_timing: false } }], other: "first" },
  language: { go: [], other: "first" },
  no_service: { go: [{ label: "Try again" }], link: ["/settings/services", "Add an AI service"] },
  service: { go: [{ label: "Try again" }], link: ["/settings/services", "Check the AI service"] },
  source: { go: [{ label: "Try again" }], other: "last" },
  halfway: { go: [{ label: "Continue where it stopped" }] },
  other: { go: [{ label: "Try again" }], other: "last" },
};

/** Named buttons for a title that was not translated, in the queue and on its own page (``main``). */
export function FailActions({ req, onDone, main }: { req: Req; onDone: () => Promise<unknown>; main?: boolean }) {
  const { busy, run } = useAction();
  const [picking, setPicking] = useState(false);
  const { go, other, link } = WAYS[req.problem ?? "other"];
  const canPick = !!other && !!(req.movie_id || req.episode_id);
  const first = main ? "primary" : "soft";
  const pick = canPick && <Button key="pick" variant={other === "first" ? first : "ghost"} onClick={() => setPicking(true)}>Use another subtitle</Button>;
  return (
    <div className="flex flex-wrap gap-2">
      {other === "first" && pick}
      {link && <LinkButton href={link[0]} variant={req.problem === "no_service" ? first : "ghost"}>{link[1]}</LinkButton>}
      {go.map((w, i) => (
        <Button key={w.label} aria-label={`${w.label}: ${req.title}`} variant={i === 0 && other !== "first" && req.problem !== "no_service" ? first : "ghost"} busy={busy === w.label} disabled={!!busy}
          onClick={() => run(w.label, async () => { await api.post(`/requests/${req.id}/resume`, w.body); await onDone(); })}>{w.label}</Button>
      ))}
      {other === "last" && pick}
      {picking && <OtherSubtitle req={req} main={main} onClose={() => setPicking(false)} onDone={onDone} />}
    </div>
  );
}

function OtherSubtitle({ req, main, onClose, onDone }: { req: Req; main?: boolean; onClose: () => void; onDone: () => Promise<unknown> }) {
  const { data, error, reload } = useApi<OtherSource[]>(`/requests/${req.id}/sources`);
  const { busy, run } = useAction();
  const { toast } = useUi();
  const [path, setPath] = useState<string | null>(null);
  const chosen = path ?? data?.[0]?.path ?? null;
  const go = () => run("go", async () => {
    const r = await api.post<{ id: number }>(`/requests/${req.id}/source`, { path: chosen });
    toast(`Queued ${req.title}`);
    onClose();
    if (main) navigate(`/check/${r.id}`, true); else await onDone();
  });
  return (
    <Modal title={`Another subtitle for ${req.title}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>Cancel</Button>
      {!!data?.length && <Button variant="primary" busy={busy === "go"} onClick={go}>Translate from this one</Button>}
    </>}>
      {error ? <Problem message={error} retry={reload} /> : !data ? <Loading /> : !data.length
        ? <p className="text-mute">There is no other subtitle for this title yet. When Bazarr finds one, or you put one next to the video, open this again.</p>
        : <Choices label="Translate from" value={chosen!} onChange={setPath} options={data.map((s) => ({
          value: s.path, title: `${s.lang_name}${s.caption === "sdh" ? ", with sound descriptions" : ""}`,
          text: s.kind === "embedded" ? `Inside the video${s.title ? `, ${s.title}` : ""}. It always fits, but reading it can take some minutes.` : s.path.split(/[\\/]/).at(-1)!,
        }))} />}
    </Modal>
  );
}
