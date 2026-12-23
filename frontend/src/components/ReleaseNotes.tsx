import { useEffect } from "react";
import { api, useApi, type ReleaseNotes } from "../lib/api";
import { Button, Loading, Modal, Problem } from "./ui";

const day = (iso: string) => new Date(`${iso}T12:00`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });

const Points = ({ items }: { items: ReleaseNotes["items"] }) => (
  <ul className="grid gap-4">
    {items.map((x) => (
      <li key={x.lead + x.text}>
        {x.lead && <strong className="block text-lg font-semibold">{x.lead.replace(/[:,.]$/, "")}</strong>}
        <span className="text-soft">{x.text.charAt(0).toUpperCase() + x.text.slice(1)}</span>
      </li>
    ))}
  </ul>
);

function Version({ v, isNew }: { v: ReleaseNotes; isNew?: boolean }) {
  return (
    <section className="grid gap-4 rounded-ctl bg-s2 p-[18px]">
      <header className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h3 className="text-xl font-semibold">{v.version} {isNew ? <span className="blink ml-1.5 inline-block rounded-chip bg-ok px-2.5 text-base font-semibold text-deep">New</span> : <span className="ml-1 text-base font-medium text-info">Your version</span>}</h3>
        {v.date && <span className="text-mute">{day(v.date)}</span>}
      </header>
      <Points items={v.items} />
    </section>
  );
}

/** What a newer version brings, what this one changed, and the ones before it folded up. */
export function ReleaseNotesWindow({ onClose }: { onClose: () => void }) {
  const { data, error, reload } = useApi<{ notes: ReleaseNotes[]; coming: ReleaseNotes[] }>("/updates/notes");
  // read now, so the note in the menu can go
  useEffect(() => {
    if (data) void api.post("/updates/notes/seen").then(() => window.dispatchEvent(new Event("transarr:settings"))).catch(() => undefined);
  }, [data]);
  const [now, ...before] = data?.notes ?? [];
  return (
    <Modal title="Release notes" onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      {error && !data ? <Problem message={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="grid gap-3">
          {data.coming.map((v) => <Version key={v.version} v={v} isNew />)}
          {now ? <Version v={now} /> : <p className="text-mute">The release notes could not be read.</p>}
          {before.length > 0 && <h3 className="mt-3 font-medium text-mute">Earlier versions</h3>}
          <div>
            {before.map((v) => (
              <details key={v.version} className="border-t border-line">
                <summary className="flex min-h-13 items-center text-lg font-medium">{v.version}{v.date && <span className="ml-auto text-base font-normal text-mute">{day(v.date)}</span>}</summary>
                <div className="pt-1 pb-5 pl-5"><Points items={v.items} /></div>
              </details>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}
