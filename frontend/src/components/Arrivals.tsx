import { useApi, api, type Arrival } from "../lib/api";
import { useLangs } from "../lib/langs";
import { useLive } from "../lib/live";
import { Button, Icon, useAction, useUi } from "./ui";

/** A subtitle made by a person turned up after TransArr's: keep theirs, ours, or both. */
export function Arrivals({ movieId, showId }: { movieId?: number; showId?: number }) {
  const q = movieId ? `movie_id=${movieId}` : `show_id=${showId}`;
  const { data, reload } = useApi<Arrival[]>(`/arrivals?${q}`);
  const { name } = useLangs();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  useLive({ "arrivals.changed": () => void reload(), reconnected: () => void reload() });
  if (!data?.length) return null;
  const keep = async (a: Arrival, choice: "human" | "ours" | "both") => {
    if (choice === "ours" && !(await ask({
      title: "Keep TransArr's subtitle?",
      body: `${a.theirs} is moved out of the library to /config/set-aside, so you can still get it back. TransArr's subtitle is saved again as ${a.ours}.`,
      confirm: "Keep TransArr's", danger: true,
    }))) return;
    await run(`${a.id}:${choice}`, async () => {
      await api.post(`/arrivals/${a.id}`, { keep: choice });
      await reload();
      toast(choice === "human" ? "Kept the one made by a person" : choice === "ours" ? "Kept TransArr's" : "Kept both");
    });
  };
  return (
    <section className="card flex flex-col gap-4 shadow-[inset_0_0_0_1px_var(--color-warn)]!" aria-labelledby="arrivals-head">
      <h2 id="arrivals-head" className="flex items-center gap-2.5"><Icon name="info" className="text-warn" />A subtitle made by a person turned up</h2>
      <ul className="grid gap-3">
        {data.map((a) => (
          <li key={a.id} className="flex flex-col gap-3 rounded-ctl bg-s2 p-4">
            <p>
              {showId && <strong className="block font-medium">{a.title}</strong>}
              <span className="text-soft">
                {a.overwritten
                  ? `${a.theirs} was saved over TransArr's ${name(a.lang)} subtitle. TransArr's can be saved again from its lines.`
                  : `${a.theirs} appeared next to TransArr's ${a.ours}. Players may pick either one.`}
              </span>
            </p>
            <div className="flex flex-wrap gap-2.5">
              <Button variant="primary" busy={busy === `${a.id}:human`} onClick={() => void keep(a, "human")}>Keep the one made by a person</Button>
              <Button busy={busy === `${a.id}:ours`} onClick={() => void keep(a, "ours")}>Keep TransArr's</Button>
              {!a.overwritten && <Button variant="ghost" busy={busy === `${a.id}:both`} onClick={() => void keep(a, "both")}>Keep both</Button>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
