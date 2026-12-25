import { useState } from "react";
import { api, errText, useApi, type Advice, type ModelChoice, type Page, type PickLabel, type Req } from "../lib/api";
import { about, bare, clock, money, plural, upper } from "../lib/format";
import { useLangs } from "../lib/langs";
import { Button, Check, Icon, Labeled, Loading, Modal, Problem, useAction, useUi } from "./ui";

const PICKS: Record<PickLabel, { title: string; use: string }> = {
  quality: { title: "Best quality", use: "For films with wordplay, slang or many characters." },
  value: { title: "Best value", use: "The everyday choice." },
  cheapest: { title: "Cheapest", use: "Fine if a few lines sound a bit rough." },
};
const SEEN = { tested: "From your blind tests", used: "From your library", new: "Not tested on your library yet" } as const;
export const keyOf = (m: { service_id: number; model: string }) => `${m.service_id}|${m.model}`;
export const priceOf = (usd: number | null, per = "") => (usd === null ? "Price not known" : `${upper(about(usd))}${per}`);

/** What one recommended model is good for, and the reason. */
export function PickText({ p, price }: { p: Pick<ModelChoice, "labels" | "why" | "seen" | "name" | "model" | "service" | "usual">; price: string }) {
  const labels = p.labels ?? [];
  const title = labels.map((l, i) => (i ? PICKS[l].title.toLowerCase() : PICKS[l].title)).join(labels.length > 2 ? ", " : " and ");
  return (
    <span className="block min-w-0">
      <span className="flex flex-wrap items-baseline justify-between gap-x-3"><span className="text-lg font-semibold">{title}</span><span className="num text-soft">{price}</span></span>
      <span className="block break-words text-soft">{p.name ?? p.model}{p.usual ? ", the one you use now" : ""}</span>
      <span className="mt-1 block text-sm text-soft">{labels.length === 1 && `${PICKS[labels[0]].use} `}{p.why}</span>
      {p.seen && <span className={`mt-1 flex items-center gap-1.5 text-sm ${p.seen === "new" ? "text-mute" : "text-ok"}`}>{p.seen !== "new" && <Icon name="check" size={16} />}{SEEN[p.seen]}</span>}
    </span>
  );
}

/** The recommended models of one title, as buttons. */
export function PickButtons({ models, chosen, onPick }: { models: ModelChoice[]; chosen: string; onPick: (key: string) => void }) {
  const order = (m: ModelChoice) => ["quality", "value", "cheapest"].indexOf(m.labels![0]);
  const picks = models.filter((m) => m.labels?.length).sort((a, b) => order(a) - order(b));
  if (!picks.length) return null;
  return (
    <div role="group" aria-label="Recommended models" className="grid gap-2">
      {picks.map((m) => {
        const on = keyOf(m) === chosen;
        return (
          <button key={keyOf(m)} type="button" aria-pressed={on} onClick={() => onPick(keyOf(m))}
            className={`press rounded-ctl px-4 py-3 text-left ${on ? "bg-s2 shadow-[inset_0_0_0_2px_var(--color-accent)]" : "shadow-[inset_0_0_0_1px_var(--color-s3)] hover:bg-s2"}`}>
            <PickText p={m} price={priceOf(m.cost_usd)} />
          </button>
        );
      })}
    </div>
  );
}

type Test = { id: number; title: string; target_lang: string; cost_usd: number; failed: number; letters: string[]; lines: { position: number; start_ms: number; source: string; texts: Record<string, string | null> }[] };
const textOf = (l: Test["lines"][number], x: string) => { const t = l.texts[x === "=" ? "A" : x]; return t ? bare(t) : "…"; };
const alike = (l: Test["lines"][number]) => new Set(Object.values(l.texts)).size === 1;
type Told = { same: boolean; models: { letter: string; service_id: number; model: string; name: string; cost_usd: number; flagged: number; winner: boolean }[] };

/** The same lines by a few models, without their names. The names come after the choice. */
export function BlindTestDialog({ advice, onUse, onClose }: { advice: Advice; onUse: (m: { service_id: number; model: string; name: string }) => Promise<unknown>; onClose: () => void }) {
  const { data: done, error } = useApi<Page<Req>>("/requests?status=completed,needs_review&size=100");
  const { isRtl } = useLangs();
  const { ask } = useUi();
  const { busy, run } = useAction();
  const [chosen, setChosen] = useState<string[]>(() => (advice.picks.length > 1 ? advice.picks : advice.models.slice(0, 2)).map(keyOf));
  const [title, setTitle] = useState("");
  const [test, setTest] = useState<Test | null>(null);
  const [told, setTold] = useState<Told | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const attempt = (name: string, fn: () => Promise<void>) => run(name, async () => { setProblem(null); try { await fn(); } catch (e) { setProblem(errText(e)); } });
  const models = advice.models.filter((m) => chosen.includes(keyOf(m)));
  const total = models.reduce((sum, m) => sum + (m.test_usd ?? 0), 0);
  const unknown = models.some((m) => m.test_usd === null);
  const titles = (done?.items ?? []).filter((r, i, all) => all.findIndex((x) => x.title === r.title && x.target_lang === r.target_lang) === i); // the newest of each
  const from = title || String(titles[0]?.id ?? "");
  const start = () => attempt("start", async () => setTest(await api.post<Test>("/models/blind", { request_id: Number(from), models: models.map(({ service_id, model }) => ({ service_id, model })) })));
  const choose = (choice: string) => attempt(choice, async () => setTold(await api.post<Told>(`/models/blind/${test!.id}/choose`, { choice })));
  const close = async () => {
    if (busy === "start" && !(await ask({ title: "Close while the test is running?", body: "The models are already translating and are paid for. You won't see the result.", confirm: "Close" }))) return;
    if (test && !told && !(await ask({ title: "Close without choosing?", body: "The test is paid for, but without your choice TransArr learns nothing from it.", confirm: "Close" }))) return;
    onClose();
  };
  const best = told?.models.find((m) => m.winner);
  const bestIsUsual = best && advice.models.some((m) => m.usual && keyOf(m) === keyOf(best));

  if (test && told && best) return (
    <Modal title={told.same ? "About the same to you" : `You picked ${best.name}`} onClose={onClose} footer={<>
      {!bestIsUsual && <Button busy={busy === "use"} onClick={() => run("use", async () => { if (await onUse(best)) onClose(); })}>Use {best.name} from now on</Button>}
      <Button variant="primary" onClick={onClose}>Done</Button>
    </>}>
      {told.same && <p className="mb-4 text-soft">Then the cheapest of them, {best.name}, is the better buy. That is what TransArr remembers.</p>}
      <ul className="grid gap-2">
        {told.models.map((m) => (
          <li key={m.letter} className={`flex items-center gap-4 rounded-ctl px-4 py-3 ${m.winner ? "bg-s2" : ""}`}>
            <Letter l={m.letter} />
            <span className="min-w-0 flex-1"><span className="block font-semibold break-words">{m.name}</span>
              <span className="block text-sm text-soft">{money(m.cost_usd)} for these lines{m.flagged ? `, ${plural(m.flagged, "line")} failed the checks` : ""}</span></span>
            {m.winner && <Icon name="check" className="text-ok" />}
          </li>
        ))}
      </ul>
      <p className="mt-4 text-soft">Your choice now counts more than any published score. A second test with another title makes it surer.</p>
    </Modal>
  );

  if (test) return (
    <Modal wide title="Which one sounds best?" onClose={() => void close()}>
      <p className="mb-5 max-w-[65ch] text-soft">{plural(test.lines.length, "line")} from {test.title}. The letters are in random order, and the names come after you choose.{test.failed ? ` ${plural(test.failed, "model")} didn't answer and ${test.failed === 1 ? "isn't" : "aren't"} here.` : ""} This test cost {money(test.cost_usd)}.</p>
      <ol className="flex flex-col gap-5">
        {test.lines.map((l) => (
          <li key={l.position} className="flex flex-col gap-2 border-t border-line pt-4">
            <span className="flex justify-between gap-3 text-mute"><span className="min-w-0 break-words">{bare(l.source)}</span><span className="num shrink-0">{clock(l.start_ms)}</span></span>
            {(alike(l) ? ["="] : test.letters).map((x) => (
              <span key={x} className="flex items-start gap-3">{x === "=" ? <span className="grid h-9 shrink-0 place-items-center rounded-chip bg-s2 px-2.5 text-sm text-mute">All the same</span> : <Letter l={x} />}
                <span dir={isRtl(test.target_lang) ? "rtl" : "ltr"} lang={test.target_lang} className="min-w-0 flex-1 pt-1 text-lg font-medium whitespace-pre-line">{textOf(l, x)}</span></span>
            ))}
          </li>
        ))}
      </ol>
      <div className="sticky bottom-0 -mx-5 mt-6 -mb-5 flex flex-wrap items-center gap-2.5 border-t border-line bg-s1 px-5 py-4 sm:-mx-6 sm:-mb-6 sm:px-6">
        {problem && <div className="basis-full"><Problem message={problem} /></div>}
        <span className="basis-full font-medium sm:basis-auto sm:pr-2">Best overall:</span>
        {test.letters.map((x) => <Button key={x} variant="primary" className="min-w-14" aria-label={`${x} sounds best`} busy={busy === x} disabled={!!busy} onClick={() => choose(x)}>{x}</Button>)}
        <Button busy={busy === "same"} disabled={!!busy} onClick={() => choose("same")}>About the same</Button>
      </div>
    </Modal>
  );

  return (
    <Modal title="Blind test" onClose={() => void close()} footer={!!done?.items.length && <Button variant="primary" busy={busy === "start"} disabled={models.length < 2 || !from} onClick={start}>Start{models.length > 1 && !unknown && `, ${about(total)}`}</Button>}>
      {error && <Problem message={error} />}
      {!done && !error && <Loading />}
      {done && !done.items.length && <p className="text-soft">Translate one title first. The test takes its lines from a title you already have.</p>}
      {!!done?.items.length && (
        <div className="grid gap-5">
          <p className="text-soft">Each model translates the same {advice.test_lines} lines. You read them without knowing which model wrote what, and pick the one that sounds best. Your subtitle files don't change.</p>
          <Labeled label="Lines from" hint="A title you know well works best. TransArr takes a part with a lot of talking.">
            {(id) => <select id={id} className="field" value={from} onChange={(e) => setTitle(e.target.value)}>{titles.map((r) => <option key={r.id} value={r.id}>{r.title}</option>)}</select>}
          </Labeled>
          <fieldset>
            <legend className="mb-1 font-medium">Models to compare, 2 to 4</legend>
            <ul>
              {advice.models.map((m) => (
                <li key={keyOf(m)} className="flex items-center gap-2">
                  <Check label={`Test ${m.name}`} checked={chosen.includes(keyOf(m))} onChange={(v) => setChosen(v ? [...chosen, keyOf(m)].slice(-4) : chosen.filter((k) => k !== keyOf(m)))} />
                  <span className="min-w-0 flex-1 break-words">{m.name}{m.usual && <span className="text-mute">, the one you use now</span>}</span>
                  <span className="num text-sm text-mute">{m.test_usd === null ? "price not known" : money(m.test_usd)}</span>
                </li>
              ))}
            </ul>
          </fieldset>
          {unknown && models.length > 1 && <p className="text-sm text-warn">The price of one of these isn't known, so the test may cost more than {money(total)}.</p>}
          {busy === "start" && <p aria-live="polite" className="text-soft">Translating. This can take a minute.</p>}
          {problem && <Problem message={problem} />}
        </div>
      )}
    </Modal>
  );
}
const Letter = ({ l }: { l: string }) => <span className="grid h-9 w-9 shrink-0 place-items-center rounded-chip bg-s3 font-semibold">{l}</span>;
