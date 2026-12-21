import { useEffect, useRef, useState } from "react";
import { btnClass, Choices, Empty, Icon, LinkButton, Loading, PageHead, Problem, Spinner, useAction } from "../components/ui";
import { api, ApiError, errText, useApi, type Estimate, type Level, type ScopeBody, type Service, type Settings } from "../lib/api";
import { count, duration, money, plural } from "../lib/format";
import { useTarget } from "../lib/langs";
import { Link, navigate } from "../lib/router";
import { LEVELS, pickedScope } from "../lib/scope";

const EXAMPLE: Record<Level, [string, string, string]> = {
  quick: ["אתה מוכן?", "Quick can guess a man, which is wrong", "text-bad"],
  scene: ["את מוכנה?", "Correct, taken from the conversation", "text-ok"],
  full: ["את מוכנה?", "Correct, and stays correct for the whole film", "text-ok"],
};
const WHY: Record<string, string> = {
  "no source subtitle": "without a subtitle to translate from", "file not found": "with a missing video", "already translated": "already translated",
  "already queued or output exists": "in the queue already, or with a file of that name",
};

export function BulkPage() {
  const [scope] = useState<ScopeBody>(() => pickedScope() ?? { all_missing: true });
  const { name, code } = useTarget();
  const { data: settings } = useApi<Settings>("/settings");
  const { data: services } = useApi<Service[]>("/services");
  const [all, setAll] = useState<Estimate | null>(null); // every group, so switched-off ones stay on screen
  const [est, setEst] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [off, setOff] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<Level | null>(null);
  const [order, setOrder] = useState("newest");
  const [cap, setCap] = useState<string | null>(null); // null = follow the estimate
  const [counting, setCounting] = useState(true);
  const seq = useRef(0);
  const { busy, run } = useAction();
  const level = picked ?? settings?.context_level ?? "scene";

  useEffect(() => {
    const mine = ++seq.current;
    setCounting(true);
    const t = setTimeout(async () => {
      try {
        const e = await api.post<Estimate>("/bulk/estimate", { ...scope, exclude: [...off] });
        if (mine !== seq.current) return;
        if (!off.size) setAll(e);
        setEst(e);
        setError(null);
      } catch (x) {
        if (mine === seq.current) setError(errText(x));
      } finally {
        if (mine === seq.current) setCounting(false);
      }
    }, off.size ? 200 : 0);
    return () => clearTimeout(t);
  }, [scope, off]);

  const back = { href: "/", label: "Library" };
  if (error && !all) return <><PageHead title="Translate" back={back} /><Problem message={error} /></>;
  if (!all || !est || !settings) return <Loading />;
  if (!all.titles) {
    const left = Object.entries(all.skipped);
    return <><PageHead title="Nothing to translate" back={back} /><Empty title={`These titles don't need a ${name} subtitle right now`} action={<LinkButton href="/" variant="primary">Back to your library</LinkButton>}>{left.length ? left.map(([k, n]) => `${plural(n, "title")}: ${WHY[k] ?? k}.`).join(" ") : `Everything you picked already has ${name}.`}</Empty></>;
  }
  const p = est.levels[level];
  const suggested = p.cost_usd === null ? "" : String(Math.max(1, Math.ceil(p.cost_usd * 1.5)));
  const capText = cap ?? suggested;
  const capValue = Number(capText.replace(/[$\s]/g, "").replace(",", "."));
  const capBad = capText.trim() !== "" && !(capValue > 0);
  const enabled = services?.filter((s) => s.enabled) ?? [];
  const start = (trial: boolean) => run(trial ? "trial" : "all", async () => {
    try {
      await api.post("/bulk/start", { ...scope, exclude: [...off], context_level: level, order, cap_usd: capText.trim() ? capValue : null, trial });
      navigate("/queue");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setOff((s) => new Set(s)); // something changed meanwhile: count again
      throw e;
    }
  });
  const [ex, exSay, exTone] = EXAMPLE[level];
  const flip = (k: string) => setOff((s) => { const n = new Set(s); if (!n.delete(k)) n.add(k); return n; });
  const left = Object.entries(all.skipped);
  return (
    <>
      <PageHead title={`Translate ${plural(est.titles, "title")} to ${name}`} back={back} />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(340px,420px)]">
        <div className="flex min-w-0 flex-col gap-5">
          <section className="card">
            <h2>How much should it read first?</h2>
            <p className="mt-1.5 mb-4 text-mute">English hides who is speaking to whom. {name} {code === "he" || code === "ar" ? "can't" : "may not"}. More context means fewer "he" and "she" mistakes.</p>
            <Choices label="Context" value={level} onChange={setPicked} options={LEVELS} className="grid gap-3 sm:grid-cols-3" />
            {code === "he" && (
              <div className="mt-4 grid items-center gap-x-10 gap-y-4 rounded-[18px] bg-s2 p-5 sm:grid-cols-2">
                <div><span className="text-[15px] text-mute">Tom asks Maya</span><div className="text-xl">Are you ready?</div></div>
                <div aria-live="polite"><span className={`text-[15px] ${exTone}`}>{exSay}</span><div dir="rtl" lang="he" className="text-left text-[28px] font-medium">{ex}</div></div>
              </div>
            )}
          </section>
          <section className="card">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
              <h2>What to translate</h2>
              <label className="flex items-center gap-2.5 text-mute">Start with
                <select className="field min-h-12! w-auto! text-text" value={order} onChange={(e) => setOrder(e.target.value)}><option value="newest">newest first</option><option value="shortest">shortest first</option><option value="oldest">oldest first</option></select>
              </label>
            </div>
            {all.groups.map((g) => {
              const on = !off.has(g.key);
              return (
                <label key={g.key} className={`flex min-h-16 cursor-pointer items-center gap-4 text-[17px] ${on ? "" : "opacity-60"}`}>
                  <input type="checkbox" className="box" checked={on} onChange={() => flip(g.key)} />
                  <span className="min-w-0 flex-1 py-2 font-medium break-words">{g.name}<span className="num block text-[15px] font-normal text-mute sm:hidden">{plural(g.count, g.kind === "movies" ? "movie" : "episode")}, {plural(g.lines, "line")}</span></span>
                  <span className="num hidden text-mute sm:block">{plural(g.count, g.kind === "movies" ? "movie" : "episode")}</span>
                  <span className="num hidden w-28 text-right text-mute sm:block">{plural(g.lines, "line")}</span>
                </label>
              );
            })}
            {left.length > 0 && <p className="mt-3 text-[15px] text-mute">Left out: {left.map(([k, n]) => `${count(n)} ${WHY[k] ?? k}`).join(", ")}.</p>}
          </section>
        </div>
        <aside className="flex flex-col gap-5 rounded-card bg-accent p-6 text-deep lg:sticky lg:top-6 lg:p-7">
          <div aria-live="polite">
            <span className="flex items-center gap-2 text-[17px]">{p.cost_usd === null ? "Price" : p.from_real_costs ? "About, going by your own translations" : "About"}{counting && <Spinner size={14} />}</span>
            <div className={`num leading-none font-semibold tracking-tight ${p.cost_usd === null ? "mt-1 text-4xl" : "text-[64px] sm:text-[72px]"}`}>{p.cost_usd === null ? "Not known" : money(p.cost_usd).replace("less than ", "< ")}</div>
          </div>
          <div className="num text-lg leading-relaxed">
            {plural(est.titles, "title")}, {plural(est.lines, "line")}<br />Ready in about {duration(p.seconds)}
            {!!enabled.length && <><br />Using {enabled[0].name}{enabled[1] && `, then ${enabled[1].name} if a line fails`}</>}
          </div>
          {services && !enabled.length ? (
            <>
              <p className="flex items-start gap-2 font-medium"><Icon name="warn" className="mt-0.5" />Add an AI service first. It does the translating.</p>
              <Link href="/settings/services" className={`${btnClass("primary")} min-h-[60px] bg-deep! text-lg text-white!`}>Add a service</Link>
            </>
          ) : (
            <>
              {p.cost_usd === null && services && <p>Your service has no price set, or runs for free. <Link href="/settings/services" className="font-medium underline">Set a price</Link></p>}
              <label className="flex flex-col gap-2 font-medium">Stop if it costs more than
                <span className="flex min-h-13 items-center gap-1 rounded-ctl bg-white px-4 text-lg font-semibold has-focus-visible:outline-3 has-focus-visible:outline-deep">$
                  <input type="text" inputMode="decimal" placeholder="No limit" aria-invalid={capBad} value={capText} onChange={(e) => setCap(e.target.value)} className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-deep/60" />
                </span>
                {capBad && <span role="alert" className="font-normal">Write an amount like 25, or leave it empty for no limit.</span>}
              </label>
              <div className="grid gap-2.5">
                <button type="button" disabled={!!busy || !est.titles || capBad} onClick={() => start(false)} className={`${btnClass("primary")} min-h-[60px] bg-deep! text-lg text-white! disabled:opacity-60`}>{busy === "all" && <Spinner />}Translate {plural(est.titles, "title")}</button>
                {est.titles > 1 && <button type="button" disabled={!!busy || capBad} onClick={() => start(true)} className={`${btnClass("primary")} bg-[#b5d0ff]! text-deep! disabled:opacity-60`}>{busy === "trial" && <Spinner />}Try one title first</button>}
              </div>
            </>
          )}
          <p>{name} subtitles you already have are never replaced.</p>
        </aside>
      </div>
    </>
  );
}
