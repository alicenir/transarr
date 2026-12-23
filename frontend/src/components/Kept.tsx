import { api, useApi, type KeptFile, type KeptList } from "../lib/api";
import { ago, plural } from "../lib/format";
import { useLive } from "../lib/live";
import { Button, useAction, useUi } from "./ui";

const WHAT: Record<KeptFile["action"], string> = { deleted: "Deleted", replaced: "Replaced", changed: "Before it was fixed" };

/** Put a kept subtitle back, from a message or a list. */
export function usePutBack() {
  const { toast } = useUi();
  const { busy, run } = useAction();
  const putBack = (id: number, title: string, done?: () => unknown) => run(`kept${id}`, async () => {
    await api.post(`/kept/${id}/put-back`);
    toast(`Put back the subtitle of ${title}`);
    await done?.();
  });
  return { busy, putBack };
}

function Rows({ files, withTitle, onDone }: { files: KeptFile[]; withTitle?: boolean; onDone: () => unknown }) {
  const { busy, putBack } = usePutBack();
  return (
    <ul className="grid gap-1">
      {files.map((f) => (
        <li key={f.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-1.5">
          <span className="min-w-0 flex-1 basis-60">
            {withTitle && <span className="block text-lg font-medium break-words">{f.title}</span>}
            <span className="block text-sm wrap-anywhere text-soft">{WHAT[f.action]} {ago(f.kept_at)}. {f.file}{f.by_us ? ", made by TransArr" : ""}</span>
          </span>
          <Button className={withTitle ? "" : "bg-s3!"} aria-label={`Put back ${f.file}`} busy={busy === `kept${f.id}`} disabled={!!busy} onClick={() => putBack(f.id, f.title, onDone)}>Put it back</Button>
        </li>
      ))}
    </ul>
  );
}

/** The earlier files of one title, inside the translate window. */
export function KeptOfTitle({ kind, id, onDone }: { kind: "movies" | "episodes"; id: number; onDone: () => unknown }) {
  const { data } = useApi<KeptList>(`/kept?${kind === "movies" ? "movie_id" : "episode_id"}=${id}`);
  if (!data?.files.length) return null;
  return <section className="grid gap-2 rounded-ctl bg-s2 p-4"><h3 className="font-semibold">Earlier files</h3><Rows files={data.files} onDone={onDone} /></section>;
}

/** Everything that can still be put back, on the Tasks page. */
export function KeptCard() {
  const { data, reload } = useApi<KeptList>("/kept");
  useLive({ "library.changed": () => void reload(), reconnected: () => void reload() });
  if (!data?.files.length) return null;
  return (
    <section className="card">
      <h2>{plural(data.files.length, "subtitle")} you can put back</h2>
      <p className="mt-1.5 mb-3 text-mute">Files that were deleted, replaced or fixed are kept for {plural(data.days, "day")}. Putting one back keeps the file that is there now, so you can change your mind.</p>
      <div className="max-h-[480px] overflow-y-auto"><Rows files={data.files} withTitle onDone={reload} /></div>
    </section>
  );
}
