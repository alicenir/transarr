import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { Icon, LinkButton, Modal, PageHead, SearchField, type IconName } from "../components/ui";
import { guideHref, plain, searchGuide, spot, picture, TOPICS, type Block, type Entry, type Topic } from "../lib/guide";
import { Link, navigate, useLocation, useScrollMemory } from "../lib/router";
import { useWide } from "../lib/wide";

/** The order of the menu, and the page each topic is about. A topic that isn't listed here goes under More. */
const GROUPS: { label: string; topics: { id: string; icon: IconName; open?: [href: string, label: string] }[] }[] = [
  { label: "Start here", topics: [
    { id: "what-transarr-does", icon: "spark" },
    { id: "what-you-need", icon: "check" },
    { id: "install", icon: "download" },
    { id: "quick-start", icon: "play", open: ["/start", "Open the quick start"] },
  ] },
  { label: "Every day", topics: [
    { id: "the-library", icon: "grid", open: ["/", "Open the library"] },
    { id: "a-movie-or-show", icon: "film", open: ["/", "Open the library"] },
    { id: "translating-many-titles-at-once", icon: "globe", open: ["/", "Open the library"] },
    { id: "the-queue", icon: "list", open: ["/queue", "Open the queue"] },
    { id: "checking-lines", icon: "edit", open: ["/queue", "Open the queue"] },
    { id: "tasks-and-the-log", icon: "clock", open: ["/tasks", "Open Tasks"] },
  ] },
  { label: "Getting more out of it", topics: [
    { id: "settings-section-by-section", icon: "gear", open: ["/settings", "Open Settings"] },
    { id: "extras-you-can-switch-on", icon: "plus", open: ["/settings", "Open Settings"] },
    { id: "timing-against-the-sound", icon: "mic" },
    { id: "right-to-left-screens", icon: "tv", open: ["/screens", "Open the test"] },
    { id: "file-names", icon: "doc" },
    { id: "costs-and-what-transarr-never-does", icon: "money", open: ["/stats", "Open Stats"] },
  ] },
  { label: "Keep it running", topics: [
    { id: "troubleshooting", icon: "warn", open: ["/log", "Open the log"] },
    { id: "updating-backups-and-moving", icon: "refresh", open: ["/settings/system", "Open About and backups"] },
    { id: "other-apps-api-key-webhooks-health", icon: "link" },
  ] },
];
type Row = { topic: Topic; icon: IconName; open?: [string, string] };
const listed = new Set(GROUPS.flatMap((g) => g.topics.map((x) => x.id)));
const MENU: { label: string; rows: Row[] }[] = [
  ...GROUPS.map((g) => ({ label: g.label, rows: g.topics.flatMap(({ id, ...x }) => { const topic = TOPICS.find((t) => t.id === id); return topic ? [{ topic, ...x }] : []; }) })),
  { label: "More", rows: TOPICS.filter((t) => !listed.has(t.id)).map((topic) => ({ topic, icon: "book" as IconName })) },
].filter((g) => g.rows.length);
const ORDER = MENU.flatMap((g) => g.rows);

/** "Settings, Automation, Monthly budget" in the text opens that page of Settings. */
const SETTINGS: Record<string, string> = {
  General: "general", Connections: "connections", "AI services": "services", "Subtitle files": "output", Automation: "automation",
  Notifications: "notifications", "Quality and glossary": "quality", "Sign-in and access": "security", "About and backups": "system",
};
const settingsHref = (text: string) => {
  const id = /^Settings, ([^,.]+)/.exec(text)?.[1];
  return id && SETTINGS[id] ? `/settings/${SETTINGS[id]}` : null;
};
const LINK = "text-accent underline underline-offset-4";

const INLINE = /`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\s][^*]*)\*|\[([^\]]+)\]\(([^)]+)\)/g;
function inline(text: string): ReactNode {
  const out: ReactNode[] = [];
  let from = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(from, m.index));
    from = m.index + m[0].length;
    const [, code, bold, italic, label, href] = m;
    if (code) out.push(<code className="rounded-chip bg-s2 px-1.5 py-0.5 text-sm break-words text-text">{code}</code>);
    else if (bold) out.push(<strong className="font-semibold text-text">{inline(bold)}</strong>);
    else if (italic) { const to = settingsHref(italic); out.push(to ? <><Link href={to} className={LINK}>{italic.replace(/\.$/, "")}</Link>{italic.endsWith(".") && "."}</> : <em className="text-text">{inline(italic)}</em>); }
    else if (href.startsWith("#")) out.push(<Link href={guideHref(href)} className={LINK}>{inline(label)}</Link>);
    else out.push(<a href={href} target="_blank" rel="noreferrer" className={LINK}>{inline(label)}</a>);
  }
  out.push(text.slice(from));
  return out.map((x, i) => <Fragment key={i}>{x}</Fragment>);
}

/** Phones get the phone's own picture. The space is kept while it loads, so a jump further down lands right. */
function Picture({ name, alt }: { name: string; alt: string }) {
  const [open, setOpen] = useState(false);
  const wide = picture(name), phone = picture(`${name}-phone`);
  if (!wide || !phone) return null;
  const img = (cls: string) => <picture><source media="(width < 40rem)" srcSet={phone} /><img src={wide} alt={alt} loading="lazy" decoding="async" className={cls} /></picture>;
  return (
    <>
      <button type="button" aria-label={`Enlarge the picture: ${alt}`} onClick={() => setOpen(true)} className="press block w-full cursor-zoom-in overflow-hidden rounded-ctl bg-s2 shadow-[inset_0_0_0_1px_rgb(255_255_255/0.08)] max-sm:mx-auto max-sm:max-w-xs">
        {img("block aspect-[13/24] w-full sm:aspect-[8/5]")}
      </button>
      {open && <Modal title={alt} onClose={() => setOpen(false)} wide="full">{img("mx-auto block max-h-[calc(100dvh-160px)] max-w-full rounded-ctl")}</Modal>}
    </>
  );
}

/** `at` names a block, so a search result can land on it. */
function Show({ block: b, at }: { block: Block; at?: (item?: number) => string }) {
  if (b.t === "p" || b.t === "h") return <p id={at?.()} className="max-w-[70ch] scroll-mt-6">{inline(b.text)}</p>;
  if (b.t === "img") return <Picture name={b.name} alt={b.alt} />;
  if (b.t === "table") return ( // on phones each row is a small block, so nothing runs off the screen
    <table className="w-full text-left max-sm:block">
      <thead className="max-sm:sr-only"><tr>{b.head.map((c, i) => <th key={i} scope="col" className="border-b border-line py-2.5 pr-5 text-sm font-medium text-mute">{inline(c)}</th>)}</tr></thead>
      <tbody className="max-sm:block">
        {b.rows.map((r, i) => (
          <tr key={i} id={at?.(i)} className="scroll-mt-6 border-b border-line last:border-0 max-sm:block max-sm:py-3">
            {r.map((c, j) => (
              <td key={j} className={`align-top max-sm:block sm:py-3 sm:pr-5 ${j ? "" : "font-medium text-text sm:min-w-40"}`}>
                {j > 0 && b.head.length > 2 && <span aria-hidden className="mr-1.5 text-mute sm:hidden">{b.head[j]}:</span>}{inline(c)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
  const List = b.ordered ? "ol" : "ul";
  return (
    <List className={`grid max-w-[70ch] gap-3 pl-6 marker:text-mute ${b.ordered ? "list-decimal" : "list-disc"}`}>
      {b.items.map((item, i) => <li key={i} id={at?.(i)} className="scroll-mt-6 pl-1"><div className="grid grid-cols-[minmax(0,1fr)] gap-3">{item.map((x, j) => <Show key={j} block={x} />)}</div></li>)}
    </List>
  );
}

function Menu({ current }: { current: string | null }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { // keep the open topic in view, without moving the page
    const nav = ref.current, link = nav?.querySelector<HTMLElement>("[aria-current]");
    if (!nav || !link) return;
    const by = link.getBoundingClientRect().top - nav.getBoundingClientRect().top;
    if (by < 0 || by > nav.clientHeight - link.offsetHeight) nav.scrollTop += by - nav.clientHeight / 2;
  }, [current]);
  return (
    <nav ref={ref} aria-label="Guide topics" className="-mr-2 min-h-0 overflow-y-auto pr-2">
      {MENU.map((g, i) => (
        <Fragment key={g.label}>
          <p className={`mb-1.5 px-3.5 text-sm font-medium text-mute ${i ? "mt-5" : ""}`}>{g.label}</p>
          <ul className="grid gap-0.5">
            {g.rows.map(({ topic: t, icon }) => (
              <li key={t.id}>
                <Link href={`/guide/${t.id}`} aria-current={t.id === current ? "page" : undefined}
                  className={`press flex min-h-12 items-center gap-3 rounded-ctl px-3.5 py-1.5 font-medium ${t.id === current ? "bg-s1 text-text shadow-[inset_0_0_0_1px_rgb(255_255_255/0.06)]" : "text-soft hover:bg-s1 hover:text-text"}`}>
                  <Icon name={icon} className={`shrink-0 ${t.id === current ? "text-accent" : ""}`} />{t.title}
                </Link>
              </li>
            ))}
          </ul>
        </Fragment>
      ))}
    </nav>
  );
}

/** Phones and small windows: the topics are the page. */
function Overview() {
  return MENU.map((g) => (
    <section key={g.label} className="card p-2.5! sm:p-3!">
      <h2 className="px-3 pt-2 pb-1 text-sm! font-medium text-mute">{g.label}</h2>
      <ul>
        {g.rows.map(({ topic: t, icon }) => (
          <li key={t.id}>
            <Link href={`/guide/${t.id}`} className="flex min-h-14 items-center gap-4 rounded-ctl px-3 py-2 hover:bg-s2">
              <Icon name={icon} className="shrink-0 text-accent" /><span className="min-w-0 flex-1 text-lg font-medium">{t.title}</span><Icon name="next" size={18} className="shrink-0 text-mute" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  ));
}

/** The words around the first one that was looked for. */
function snippet(e: Entry, query: string) {
  const first = query.toLowerCase().split(/\s+/).filter(Boolean).map((w) => e.text.toLowerCase().indexOf(w)).filter((i) => i >= 0);
  const from = Math.max(0, e.text.lastIndexOf(" ", Math.max(0, Math.min(...first, e.text.length) - 50)));
  return `${from ? "…" : ""}${e.text.slice(from, from + 170).trim()}${e.text.length > from + 170 ? "…" : ""}`;
}

function Results({ query, onPick }: { query: string; onPick: () => void }) {
  const found = searchGuide(query);
  if (!found.length) return <div className="card text-mute">Nothing in the guide matches “{query.trim()}”. Try another word, like timing, Plex or price.</div>;
  return found.map(({ topic: t, hits }) => (
    <section key={t.id} className="card p-2.5! sm:p-3!">
      <h2 className="px-3 pt-2 pb-1 text-sm! font-medium text-mute">{t.title}</h2>
      <ul>
        {hits.map((e) => (
          <li key={e.at}>
            <Link href={`/guide/${t.id}?at=${e.at}`} onClick={onPick} className="flex min-h-12 items-center gap-3 rounded-ctl px-3 py-2.5 hover:bg-s2">
              <span className="min-w-0 flex-1">{e.part && <span className="block font-medium">{e.part}</span>}<span className="block break-words text-soft">{snippet(e, query)}</span></span>
              <Icon name="next" size={18} className="shrink-0 text-mute" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  ));
}

const jump = (id: string) => {
  const el = document.getElementById(id);
  el?.scrollIntoView();
  if (el && /^s\d/.test(id)) el.animate([{ backgroundColor: "var(--color-info-bg)" }, { backgroundColor: "transparent" }], { duration: 2500, easing: "ease-in" });
};

function Reader({ row }: { row: Row }) {
  const { topic: t } = row;
  const at = useLocation().query.get("at");
  useEffect(() => { if (at) jump(at); }, [at]);
  useScrollMemory(true);
  const i = ORDER.indexOf(row);
  const heads = t.parts.filter((p) => p.id);
  return (
    <>
      {heads.length > 2 && (
        <select aria-label="On this page" className="field sm:hidden" value="" onChange={(e) => { const id = e.target.value; navigate(`/guide/${t.id}?at=${id}`); jump(id); }}>
          <option value="" disabled>On this page</option>
          {heads.map((p) => <option key={p.id} value={p.id!}>{plain(p.title!)}</option>)}
        </select>
      )}
      {heads.length > 2 && (
        <nav aria-label="On this page" className="hidden flex-wrap gap-2 sm:flex">
          {heads.map((p) => <Link key={p.id} href={`/guide/${t.id}?at=${p.id}`} onClick={() => jump(p.id!)} className="press inline-flex min-h-12 shrink-0 items-center rounded-ctl bg-s1 px-4 font-medium text-soft hover:bg-s2 hover:text-text">{plain(p.title!)}</Link>)}
        </nav>
      )}
      {t.parts.map((p, pi) => {
        const to = t.id === "settings-section-by-section" && p.title ? settingsHref(`Settings, ${p.title.split(":")[0]}`) : null;
        return (
          <section key={p.id ?? "top"} id={p.id ?? undefined} className="card grid scroll-mt-6 grid-cols-[minmax(0,1fr)] gap-4 leading-relaxed text-soft">
            {p.title && <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-text">{plain(p.title)}</h2>{to && <LinkButton href={to}>Open</LinkButton>}</div>}
            {p.blocks.map((b, bi) => <Show key={bi} block={b} at={(item) => spot(pi, bi, item)} />)}
          </section>
        );
      })}
      <nav aria-label="Other topics" className="grid gap-3 sm:grid-cols-2">
        {[ORDER[i - 1], ORDER[i + 1]].map((r, side) => r ? (
          <Link key={side} href={`/guide/${r.topic.id}`} className={`press flex min-h-16 items-center gap-3 rounded-ctl bg-s1 px-4 py-3 hover:bg-s2 ${side ? "text-right sm:col-start-2" : ""}`}>
            {!side && <Icon name="back" size={18} className="shrink-0 text-mute" />}
            <span className="min-w-0 flex-1"><span className="block text-sm text-mute">{side ? "Next" : "Previous"}</span><span className="block font-medium">{r.topic.title}</span></span>
            {!!side && <Icon name="next" size={18} className="shrink-0 text-mute" />}
          </Link>
        ) : null)}
      </nav>
    </>
  );
}

export function GuidePage({ topic }: { topic: string | null }) {
  const wide = useWide();
  const row = ORDER.find((r) => r.topic.id === topic) ?? (wide ? ORDER[0] : null); // beside a menu there is always an open topic
  const [query, setQuery] = useState("");
  const searching = query.trim().length > 1;
  const field = <SearchField value={query} onChange={setQuery} label="Search the guide" placeholder="Search the guide" wide />;
  return (
    <div className={`grid gap-8 ${row ? "lg:grid-cols-[280px_minmax(0,56rem)]" : "max-w-[56rem]"}`}>
      {row && <div className="hidden max-h-[calc(100dvh-4rem)] flex-col gap-4 self-start lg:sticky lg:top-8 lg:flex">{field}<Menu current={searching ? null : row.topic.id} /></div>}
      <div className="flex min-w-0 flex-col gap-5">
        {searching ? <PageHead title="Search the guide" /> : row ? (
          <PageHead title={row.topic.title} back={wide ? undefined : { href: "/guide", label: "Guide" }}>{row.open && <LinkButton href={row.open[0]}>{row.open[1]}</LinkButton>}</PageHead>
        ) : <PageHead title="Guide" sub="What TransArr does and how to use it." />}
        {(searching || !row) && <div className={row ? "lg:hidden" : ""}>{field}</div>}
        {searching ? <Results query={query} onPick={() => setQuery("")} /> : row ? <Reader row={row} /> : <Overview />}
      </div>
    </div>
  );
}
