import source from "../../../docs/USER-GUIDE.md?raw";

/** Every picture comes in two sizes: name.webp and name-phone.webp. */
const FILES = import.meta.glob<string>("../../../docs/guide/*.webp", { eager: true, query: "?url", import: "default" });
export const picture = (name: string) => FILES[`../../../docs/guide/${name}.webp`];

/** The guide on GitHub and the Guide page are one file. This reads the few kinds of Markdown it uses. */
export type Block =
  | { t: "h"; text: string; id: string }
  | { t: "p"; text: string }
  | { t: "img"; name: string; alt: string }
  | { t: "list"; ordered: boolean; items: Block[][] }
  | { t: "table"; head: string[]; rows: string[][] };
/** One heading inside a topic with what is below it; the first has no title. */
export type Part = { id: string | null; title: string | null; blocks: Block[] };
export type Topic = { id: string; title: string; parts: Part[] };

const slug = (s: string) => s.toLowerCase().replace(/[^\w\s-]/g, "").trim().replace(/\s+/g, "-");
const MARKER = /^(-|\d+\.) +/;
const starts = (line: string) => MARKER.test(line) || /^(\||#{2,4} |---|!\[)/.test(line);
const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

function parse(lines: string[]): Block[] {
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || line.startsWith("---")) { i++; continue; }
    const head = /^#{2,4} (.*)/.exec(line);
    if (head) { out.push({ t: "h", text: head[1], id: slug(head[1]) }); i++; continue; }
    const img = /^!\[(.*)\]\(guide\/([\w-]+)\.webp\)$/.exec(line.trim());
    if (img) { out.push({ t: "img", name: img[2], alt: img[1] }); i++; continue; }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      for (; i < lines.length && lines[i].startsWith("|"); i++) rows.push(cells(lines[i]));
      out.push({ t: "table", head: rows[0], rows: rows.slice(2) }); // the second row is the dashes
      continue;
    }
    if (MARKER.test(line)) {
      const ordered = line[0] !== "-";
      const items: Block[][] = [];
      while (i < lines.length) {
        const m = MARKER.exec(lines[i]);
        if (!m || (m[1] !== "-") !== ordered) break;
        const own = [lines[i].slice(m[0].length)];
        for (i++; i < lines.length; i++) {
          if (lines[i].startsWith("  ")) own.push(lines[i].slice(Math.min(m[0].length, lines[i].search(/\S/))));
          else if (!lines[i].trim() && lines[i + 1]?.startsWith("  ")) own.push("");
          else break;
        }
        items.push(parse(own));
        if (!lines[i]?.trim() && MARKER.test(lines[i + 1] ?? "")) i++;
      }
      out.push({ t: "list", ordered, items });
      continue;
    }
    const text = [line.trim()];
    for (i++; i < lines.length && lines[i].trim() && !starts(lines[i]); i++) text.push(lines[i].trim());
    out.push({ t: "p", text: text.join(" ") });
  }
  return out;
}

function topic(text: string): Topic {
  const [first, ...rest] = text.split("\n");
  const title = first.replace(/^\d+\.\s*/, "").trim();
  const parts: Part[] = [{ id: null, title: null, blocks: [] }];
  for (const b of parse(rest)) {
    if (b.t === "h") parts.push({ id: b.id, title: b.text, blocks: [] });
    else parts[parts.length - 1].blocks.push(b);
  }
  return { id: slug(title), title, parts: parts.filter((p) => p.title || p.blocks.length) };
}

export const TOPICS: Topic[] = source.replace(/\r/g, "").split(/^## /m).slice(1).map(topic);

/** Where a link inside the guide goes: "#8-checking-lines" or the name of a smaller heading. */
export function guideHref(anchor: string): string {
  const id = anchor.replace(/^#/, "").replace(/^\d+-/, "");
  if (TOPICS.some((t) => t.id === id)) return `/guide/${id}`;
  const t = TOPICS.find((x) => x.parts.some((p) => p.id === id));
  return t ? `/guide/${t.id}?at=${id}` : "/guide";
}

/** The words without the marks around them. */
export const plain = (s: string) => s.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\*\*|`/g, "").replace(/(^|[\s(])\*([^*]+)\*/g, "$1$2");

const words = (b: Block): string =>
  b.t === "img" ? "" : b.t === "list" ? b.items.flat().map(words).join(" ") : b.t === "table" ? [b.head, ...b.rows].map((r) => r.join(", ")).join(". ") : b.text;

/** Every paragraph, point and table row on its own, so a search lands on the right spot. */
export type Entry = { topic: Topic; part: string | null; at: string; lead: string; text: string };
export const spot = (part: number, block: number, item?: number) => `s${part}-${block}${item === undefined ? "" : `-${item}`}`;
const ENTRIES: Entry[] = TOPICS.flatMap((t) => t.parts.flatMap((p, pi) => p.blocks.flatMap((b, bi): Entry[] => {
  if (b.t === "img") return []; // the text beside it says the same
  const entry = (raw: string, at: string, lead = ""): Entry => ({ topic: t, part: p.title, at, lead, text: plain(raw) });
  if (b.t === "list") return b.items.map((item, ii) => {
    const raw = item.map(words).join(" ");
    return entry(raw, spot(pi, bi, ii), /^\*\*(.+?)\*\*/.exec(raw)?.[1] ?? "");
  });
  if (b.t === "table") return b.rows.map((r, ri) => entry(r.join(": "), spot(pi, bi, ri), r[0]));
  return [entry(words(b), spot(pi, bi), /^\*\*(.+?)\*\*/.exec(words(b))?.[1] ?? "")];
})));

/** Everything that has all the words, best first: in a heading, then in the first words of a point, then anywhere. */
export function searchGuide(query: string): { topic: Topic; hits: Entry[] }[] {
  const want = query.toLowerCase().split(/\s+/).filter(Boolean);
  const all = (s: string) => want.every((w) => s.toLowerCase().includes(w));
  const groups = new Map<Topic, { e: Entry; score: number }[]>();
  for (const e of ENTRIES) {
    const score = all(e.lead) ? 3 : all(e.part ?? "") ? 2 : all(e.text) ? 1 : all(`${e.topic.title} ${e.part ?? ""} ${e.text}`) ? 0.5 : 0;
    if (score) groups.set(e.topic, [...(groups.get(e.topic) ?? []), { e, score: score + (all(e.topic.title) ? 2 : 0) }]);
  }
  return [...groups].map(([t, list]) => ({ topic: t, list: list.sort((a, b) => b.score - a.score) }))
    .sort((a, b) => b.list[0].score - a.list[0].score)
    .map(({ topic: t, list }) => ({ topic: t, hits: list.slice(0, 4).map((x) => x.e) }));
}
