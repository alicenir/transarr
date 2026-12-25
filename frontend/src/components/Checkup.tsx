import { useState } from "react";
import { api, useApi, type CheckedFile, type CheckupList } from "../lib/api";
import { count, plural } from "../lib/format";
import { useLive } from "../lib/live";
import { Link } from "../lib/router";
import { Button, useAction, useUi } from "./ui";

/** Translated files already in the library that will look wrong on screen, on the Tasks page. */
export function CheckupCard({ language, undo }: { language: string; undo: boolean }) {
  const { data, reload } = useApi<CheckupList>("/checkup");
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const [off, setOff] = useState<Set<string>>(new Set());
  useLive({ "checkup.changed": () => void reload(), "library.changed": () => void reload(), reconnected: () => void reload() });
  if (!data?.enabled) return null;
  if (!data.files.length) return (
    <section className="card">
      <h2>{data.checked ? `Your ${language} files look right` : `Your ${language} files haven't been checked yet`}</h2>
      <p className="mt-1.5 text-mute">{data.checked ? `${plural(data.checked, "file")} checked for ${data.timing ? "direction and timing" : "text direction"}.` : "Every night TransArr looks for files that would show up wrong on screen. Press Run now below to start."}{data.waiting > 0 && ` ${count(data.waiting)} still to compare with the sound, some every night.`}</p>
    </section>
  );
  const can = data.files.filter((f) => f.fixable);
  const picked = can.filter((f) => !off.has(f.path));
  const flip = (path: string) => setOff((s) => { const n = new Set(s); if (!n.delete(path)) n.add(path); return n; });
  const fix = async () => {
    if (!undo && !(await ask({ title: `Fix ${plural(picked.length, "file")}?`, body: "Only the direction marks, the place of the punctuation and the timing change. Keeping old files is switched off, so this can't be undone.", confirm: "Fix them" }))) return;
    await run("fix", async () => {
      const r = await api.post<{ fixed: number; failed: number; busy: number }>("/checkup/fix", { paths: picked.map((f) => f.path) });
      const rest = [r.busy && `${r.busy} being translated right now`, r.failed && `${r.failed} could not be changed`].filter(Boolean).join(", ");
      toast(`${plural(r.fixed, "file")} fixed${rest && `, ${rest}`}`, { tone: r.failed ? "bad" : "ok" });
      await reload();
    });
  };
  const fine = (f: CheckedFile) => run(f.path, async () => { await api.post("/checkup/dismiss", { path: f.path }); await reload(); });
  return (
    <section className="card">
      <h2>{plural(data.files.length, `${language} file`)} will look wrong on screen</h2>
      <p className="mt-1.5 mb-3 text-mute">Fixing them is free and keeps every word. {undo && "The files as they are now can be put back."}</p>
      <ul className="max-h-[480px] overflow-y-auto">
        {data.files.map((f) => {
          const href = f.movie_id ? `/movie/${f.movie_id}` : f.show_id ? `/show/${f.show_id}` : null;
          return (
            <li key={f.path} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-1.5">
              <label className={`flex min-h-[72px] min-w-0 flex-1 basis-72 items-center gap-4 ${f.fixable ? "cursor-pointer" : ""}`} title={f.file}>
                <input type="checkbox" className="box" disabled={!f.fixable} checked={f.fixable && !off.has(f.path)} onChange={() => flip(f.path)} />
                <span className="min-w-0 flex-1"><span className="block text-lg font-medium break-words">{f.title}</span><span className="text-mute">{f.text}{!f.fixable && " This can't be fixed here, another subtitle is needed."}</span></span>
              </label>
              {href && !f.fixable && <Link href={href} className="inline-flex min-h-12 items-center px-3 font-medium text-accent">Open it</Link>}
              <Button variant="ghost" aria-label={`${f.title} is fine`} busy={busy === f.path} disabled={!!busy} onClick={() => fine(f)}>It's fine</Button>
            </li>
          );
        })}
      </ul>
      {can.length > 0 && <div className="mt-4 flex justify-end"><Button variant="accent" busy={busy === "fix"} disabled={!picked.length || !!busy} onClick={fix}>{picked.length ? `Fix ${plural(picked.length, "file")}` : "Choose something first"}</Button></div>}
    </section>
  );
}
