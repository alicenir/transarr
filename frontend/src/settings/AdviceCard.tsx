import { useState } from "react";
import { BlindTestDialog, keyOf, PickText, priceOf } from "../components/Advice";
import { Button, Problem, useAction, useUi } from "../components/ui";
import { api, useApi, type Advice } from "../lib/api";
import { ago } from "../lib/format";
import { HELP } from "./help";
import { Card, SwitchRow, useSettings } from "./store";

/** Three picks out of the services that were added, the reason for each, and the blind test. */
export function AdviceCard({ onChange }: { onChange: () => void }) {
  const { s } = useSettings();
  const { data, error, reload } = useApi<Advice>(`/models/advice?on=${s.recommend_enabled}`);
  const [testing, setTesting] = useState(false);
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const use = async (m: { service_id: number; model: string; name: string }) => {
    if (!(await ask({ title: `Use ${m.name} from now on?`, body: "It translates every new title, also the automatic ones, until you choose another. For a show you're in the middle of, you may want to stay with the model you started with, so names and tone stay the same.", confirm: "Use it" }))) return false;
    await api.post("/models/use", { service_id: m.service_id, model: m.model });
    toast(`${m.name} is now the usual model`);
    onChange();
    return true;
  };
  return (
    <Card title="Which model to use" help={HELP.recommend} sub="Picked from the services you added. TransArr only recommends, it never changes your model by itself.">
      {error && <Problem message={error} retry={reload} />}
      {s.recommend_enabled && data && (data.picks.length ? (
        <>
          <ul className="grid gap-2">
            {data.picks.map((p) => (
              <li key={keyOf(p)} className="flex flex-col gap-3 rounded-ctl p-4 shadow-[inset_0_0_0_1px_var(--color-s3)]">
                <PickText p={p} price={priceOf(p.cost_usd, " a film")} />
                {!p.usual && <Button className="self-start" busy={busy === keyOf(p)} onClick={() => run(keyOf(p), () => use(p))}>Use it</Button>}
              </li>
            ))}
          </ul>
          {data.picks.some((p) => p.seen === "new") && <p className="max-w-[65ch] text-sm text-mute">Until you test, this is based on a <a href="https://benchlm.ai/best/translation" target="_blank" rel="noreferrer" className="text-accent underline">general language score</a> and the price. That score isn't about Hebrew or subtitles. A blind test on your own titles tells you more.</p>}
        </>
      ) : <p className="text-mute">{data.models.length ? "There's only one model to choose from. Add another service to get a recommendation." : "Add a service first."}</p>)}
      {s.compare_enabled && data && data.models.length > 1 && (
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1 basis-60"><h3 className="font-medium">Blind test</h3><p className="mt-0.5 text-sm text-mute">Read the same lines from a few models without their names, and pick the one that sounds best. You see the price before it starts.</p></div>
          <Button onClick={() => setTesting(true)}>Start a blind test</Button>
        </div>
      )}
      {!!data?.tests.length && (
        <details>
          <summary className="inline-flex min-h-11 items-center text-mute hover:text-text">Your blind tests</summary>
          <ul className="mt-2 grid gap-3">
            {data.tests.map((t) => <li key={t.id}><span className="block font-medium break-words">{t.same ? `About the same, so ${t.winner}` : t.winner}</span><span className="block text-sm break-words text-mute">{t.title}, {ago(t.at)}. Between {t.models.join(", ")}.</span></li>)}
          </ul>
          <Button className="mt-3" busy={busy === "forget"} onClick={() => run("forget", async () => {
            if (await ask({ title: "Forget your blind tests?", body: "The recommendations go back to published scores and your library's numbers.", confirm: "Forget them", danger: true })) { await api.del("/models/blind"); await reload(); }
          })}>Forget them</Button>
        </details>
      )}
      <SwitchRow k="recommend_enabled" label="Recommend models" hint="Here, and in the window where you translate a title." />
      {testing && data && <BlindTestDialog advice={data} onUse={use} onClose={() => { setTesting(false); void reload(); }} />}
    </Card>
  );
}
