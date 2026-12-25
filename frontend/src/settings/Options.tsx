import { useEffect, useState } from "react";
import { Button, Choices, CommitInput, Icon, Labeled, LinkButton, Problem, useAction } from "../components/ui";
import { api, useApi, type Movie, type Page, type Show, type Term, type Theme } from "../lib/api";
import { useLangs } from "../lib/langs";
import { Link } from "../lib/router";
import { LEVELS } from "../lib/scope";
import { Card, NumberRow, ScheduleRow, SelectRow, SwitchRow, useSettings } from "./store";
import { HELP } from "./help";
import { WatchCard } from "./WatchCard";

// ---------------------------------------------------------------- languages
export function LangList({ k, label, hint }: { k: "source_languages" | "target_languages"; label: string; hint: string }) {
  const { s, save } = useSettings();
  const { list, name } = useLangs();
  const codes = s[k];
  const swap = (i: number, j: number) => { const n = [...codes]; [n[i], n[j]] = [n[j], n[i]]; void save({ [k]: n }); };
  return (
    <div>
      <h3 className="text-lg font-medium">{label}</h3>
      <p className="mt-0.5 mb-2 max-w-[60ch] text-sm text-mute">{hint}</p>
      <ol className="mb-3 grid max-w-md gap-1.5">
        {codes.length === 1 ? ( // the only one can be swapped for another in one go
          <li>
            <select aria-label={label} className="field" value={codes[0]} onChange={(e) => save({ [k]: [e.target.value] })}>
              {!list.length && <option value={codes[0]}>{name(codes[0])}</option>}
              {list.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </li>
        ) : codes.map((c, i) => (
          <li key={c} className="flex min-h-12 items-center rounded-ctl bg-s2 pl-4">
            <span className="flex-1"><span className="num mr-2 text-mute">{i + 1}</span>{name(c)}</span>
            <Button variant="ghost" icon="up" aria-label={`Move ${name(c)} up`} disabled={i === 0} onClick={() => swap(i, i - 1)} />
            <Button variant="ghost" icon="down" aria-label={`Move ${name(c)} down`} disabled={i === codes.length - 1} onClick={() => swap(i, i + 1)} />
            <Button variant="ghost" icon="x" aria-label={`Remove ${name(c)}`} onClick={() => save({ [k]: codes.filter((x) => x !== c) })} />
          </li>
        ))}
      </ol>
      <select aria-label={`Add to ${label.toLowerCase()}`} className="field max-w-md" value="" onChange={(e) => save({ [k]: [...codes, e.target.value] })}>
        <option value="" disabled>Add another language</option>
        {list.filter((l) => !codes.includes(l.code)).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
      </select>
    </div>
  );
}

export function Languages() {
  const { s } = useSettings();
  return (
    <Card title="Languages" help={HELP.languages}>
      <LangList k="target_languages" label="Translate to" hint="Titles that lack a subtitle in these languages are shown as missing." />
      {s.target_languages.length > 1 && <SwitchRow k="first_target_only" label="Only need one of these" hint="Automatic translation stops once a title has the first language in the list." />}
      <LangList k="source_languages" label="Translate from" hint="The first language that a title has a subtitle in is used. Lines in other languages are still translated." />
    </Card>
  );
}

export function Look() {
  const { s, save } = useSettings();
  const options: { value: Theme; title: string; text: string; swatch: string }[] = [
    { value: "dim", title: "Dim", text: "Soft grey with a touch of blue. Easiest on the eyes.", swatch: "#21252d" },
    { value: "dark", title: "Dark", text: "Darker grey, still lifted off black.", swatch: "#17191e" },
    { value: "black", title: "Black", text: "True black. Best on OLED screens at night.", swatch: "#000000" },
  ];
  return (
    <Card title="Look" help={HELP.look} sub="For everyone who opens TransArr.">
      <div role="group" aria-label="Theme" className="grid gap-2.5 sm:grid-cols-3">
        {options.map((o) => (
          <button key={o.value} type="button" aria-pressed={s.ui_theme === o.value} onClick={() => save({ ui_theme: o.value })}
            className={`press flex flex-col gap-3 rounded-ctl p-4 text-left ${s.ui_theme === o.value ? "bg-white text-black" : "bg-s2 text-soft hover:bg-s3"}`}>
            <span aria-hidden className="h-14 rounded-chip shadow-[inset_0_0_0_1px_rgb(255_255_255/0.12)]" style={{ background: o.swatch }} />
            <span><strong className="block text-lg font-semibold">{o.title}</strong>{o.text}</span>
          </button>
        ))}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- output
export function Output() {
  const { s, save } = useSettings();
  const { list, name } = useLangs();
  const target = s.target_languages[0] ?? "he";
  const rtl = s.target_languages.some((c) => list.find((l) => l.code === c)?.rtl);
  return (
    <>
      <Card title="Subtitle file" help={HELP.file} sub={<>Saved next to the video as <span className="text-text">Movie.{target}{s.subtitle_tag && `.${s.subtitle_tag}`}.{s.output_format}</span>
        {s.sdh_mode === "translate" ? <>, or <span className="text-text">Movie.{target}.hi{s.subtitle_tag && `.${s.subtitle_tag}`}.{s.output_format}</span> when it's translated from a subtitle for the hard of hearing and keeps the sound descriptions. Either one counts as having {name(target)}.</> : "."}</>}>
        <SelectRow k="output_format" label="Format" options={[["srt", "SRT, plays everywhere"], ["ass", "ASS, with built-in alignment and styling"]]} />
        <Labeled label="Extra tag in the file name" hint="Optional. Helps tell these files apart from downloaded ones.">
          {(id) => <CommitInput id={id} className="max-w-60" spellCheck={false} placeholder="None" value={s.subtitle_tag} onCommit={(v) => save({ subtitle_tag: v.trim() })} />}
        </Labeled>
        {rtl && (
          <div className="flex flex-wrap items-center gap-3">
            <div className="min-w-0 flex-1 basis-64"><div className="font-medium">Right-to-left text</div><div className="mt-0.5 max-w-[60ch] text-sm text-mute">How punctuation, numbers and English words stay in place. Test your players and TransArr picks what suits them.</div></div>
            <LinkButton href="/screens">Test your screens</LinkButton>
          </div>
        )}
        <SwitchRow k="add_credit" label="Say who translated it" hint={'Shows "Translated by TransArr" and the AI model for a few seconds at the start of every movie and episode, in the subtitle\'s language. It never covers a spoken line. To change finished subtitles too, run "Save finished subtitles again" in Tasks.'} />
        <SwitchRow k="write_bom" label="Add a UTF-8 marker (BOM)" hint="Turn on if an older TV or player shows question marks instead of letters." />
        <div className="grid gap-5 sm:grid-cols-2">
          <NumberRow k="max_line_chars" label="Longest line, in characters" min={20} max={80} />
          <NumberRow k="max_lines" label="Lines on screen" min={1} max={4} />
        </div>
      </Card>
      <Card title="Both languages in one file" help={HELP.dual} sub={<>An extra file, <span className="text-text">Movie.{target}.dual.srt</span>, with the original under each line. Handy for learning, or for watching with someone who reads the other language. The usual file is still saved.</>}>
        <SwitchRow k="dual_enabled" label="Also save a two-language file" hint={'Finished titles get one the next time they are saved. To add it to all of them now, run "Save finished subtitles again" in Tasks.'} />
        {s.dual_enabled && <SwitchRow k="dual_original_on_top" label="Original on top" hint="Off: your language on top, the original under it, in grey." />}
      </Card>
      <Card title="Check the files you already have" help={HELP.checkup} sub="Every night TransArr looks through the translated files in your library, also those it didn't make. It changes nothing. What it finds waits in Tasks, with one button to fix it.">
        <SwitchRow k="checkup_enabled" label="Check for text that shows up wrong" hint="Finds files with the full stops and question marks on the wrong side. Free, no AI." />
        {s.checkup_enabled && <>
          <SwitchRow k="checkup_marks" label="Also files without direction marks" hint="They look right in most players. Switch this on if your player puts the full stop on the wrong side in subtitles you downloaded." />
          <SwitchRow k="checkup_timing" label="Also compare them with the sound" hint="Finds subtitles that come too early or too late. Up to a minute per title, so 25 titles every night until all are done." />
        </>}
      </Card>
      <Card title="When a subtitle is replaced or deleted" help={HELP.undo}>
        <SwitchRow k="undo_enabled" label="Keep the old file for a while" hint="Before TransArr replaces, fixes or deletes a subtitle for you, it saves a copy in its own config folder. Put it back from the title's page or from Tasks." />
        {s.undo_enabled && <NumberRow k="undo_days" label="Days to keep it" min={1} max={365} />}
      </Card>
      <Card title="Source subtitles" help={HELP.source}>
        <SelectRow k="sdh_mode" label="Sound descriptions" hint="Lines such as [door slams] and speaker names." options={[["translate", "Translate them"], ["strip_tags", "Remove them, keep the dialogue"], ["skip", "Skip lines that have them"]]} />
        <SwitchRow k="check_timing" label="Check the timing first" hint="Compares the subtitle with the sound of the video before anything is paid for. Uses no AI and takes up to a minute per title. If it's off, TransArr stops and offers to correct it." />
        {s.check_timing && s.use_embedded_subtitles && <SwitchRow k="match_track" label="Take exact times from inside the video" hint="When the video has a subtitle inside in the same language, every line gets its exact time from it. It's free, but reads the whole video, which takes a few minutes for a big film." />}
        <SwitchRow k="prefer_non_sdh_source" label="Prefer subtitles without sound descriptions" />
        <SwitchRow k="forced_enabled" label="Also translate lines spoken in a third language" hint={<>Some movies come with a small extra subtitle, such as <span className="text-text">en.forced.srt</span>, that only has the lines spoken in another language. TransArr makes <span className="text-text">{target}.forced.srt</span> from it, which players show on their own. It's a few lines, so it costs little.</>} />
        <SwitchRow k="use_embedded_subtitles" label="Use subtitles inside the video file" hint="When there's no separate subtitle file, the text track is extracted from the video." />
        <SwitchRow k="count_embedded_targets" label="Count a translation inside the video as done" hint="Some videos come with your language built in. When this is off, only a separate file such as he.srt counts." />
      </Card>
    </>
  );
}

// ---------------------------------------------------------------- automation
export function Automation() {
  const { s } = useSettings();
  return (
    <>
      <Card title="Automatic translation" help={HELP.automatic} sub="Finds included titles that miss a subtitle and translates them without you asking.">
        <SwitchRow k="automation_enabled" label="Translate automatically" hint="Each translation uses your paid service, so start with a small number per run." />
        {s.automation_enabled && <ScheduleRow k="automation_schedule" label="Check for missing subtitles" />}
        <NumberRow k="max_translations_per_run" label="Translations per run, at most" min={1} max={500} />
        <SwitchRow k="skip_unmonitored" label="Skip titles that aren't monitored in Radarr or Sonarr" />
      </Card>
      <Card title="Wait for downloaded subtitles first" help={HELP.wait} sub="Gives Bazarr and others time to find a human-made subtitle before a translation is made.">
        <div className="grid gap-5 sm:grid-cols-2">
          <NumberRow k="movie_delay_hours" label="Hours to wait for movies" min={0} max={1440} />
          <NumberRow k="show_delay_hours" label="Hours to wait for episodes" min={0} max={1440} />
        </div>
      </Card>
      <WatchCard />
      <WatchingNext />
      <Card title="When a person's subtitle turns up later" help={HELP.human} sub="Bazarr may find a human-made subtitle after TransArr translated the title. It can sit next to TransArr's, or be saved over it.">
        <SelectRow k="human_arrival" label="What to do" hint="TransArr's own can always be saved again from its lines, and someone else's file is never deleted." options={[
          ["off", "Nothing, leave the files as they are"],
          ["ask", "Ask me on the title's page"],
          ["human", "Keep the one made by a person"],
        ]} />
      </Card>
      <Card title="When a video is replaced" help={HELP.upgrade} sub="Radarr and Sonarr swap in better copies. A different copy can start a few seconds earlier or later, so the subtitle may no longer fit.">
        <SelectRow k="upgrade_check" label="Check the subtitle against the new copy" hint="Listens to the sound, up to a minute per title. Uses no AI and costs nothing." options={[
          ["off", "Don't check"],
          ["check", "Check, and tell me in the Log when it's off"],
          ["fix", "Check, and correct the timing when it's off"],
        ]} />
      </Card>
      <Card title="Monthly budget" help={HELP.budget} sub="What every translation costs this month, counted together. Off: no limit.">
        <SwitchRow k="budget_enabled" label="Keep to a monthly budget" />
        {s.budget_enabled && <>
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberRow k="budget_usd" label="Budget per month, in dollars" min={0.5} max={100000} step={0.5} />
            <NumberRow k="budget_warn_pct" label="Warn me at, in percent" min={10} max={100} />
          </div>
          <SelectRow k="budget_stops" label="When the budget is spent" options={[
            ["automatic", "Stop automatic translation, keep mine"],
            ["everything", "Pause the queue until next month"],
          ]} />
          <SwitchRow k="notify_budget" label="Send the warning to Telegram or Discord" hint="Only if you set them up under Notifications." />
        </>}
      </Card>
      <p className="flex flex-wrap items-center gap-x-2 px-1 text-mute"><Icon name="refresh" size={18} />Library sync has its own place under <Link href="/tasks" className="inline-flex min-h-11 items-center text-text underline">Tasks</Link></p>
    </>
  );
}

// ---------------------------------------------------------------- quality
export function Quality() {
  const { s, save } = useSettings();
  const [added, setAdded] = useState(0);
  const [text, setText] = useState(s.custom_instructions);
  return (
    <>
      <Card title="How much to read first" help={HELP.context} sub="Used for automatic translations, and as the starting point when you translate yourself.">
        <Choices label="Context" value={s.context_level} onChange={(context_level) => void save({ context_level })} options={LEVELS} className="grid gap-3 sm:grid-cols-3" />
      </Card>
      <Card title="Instructions for the translator" help={HELP.instructions} sub="Added to every request. For one title only, use its own page in the library.">
        <Labeled label="Your instructions">
          {(id) => <textarea id={id} dir="auto" rows={4} className="field" placeholder="Keep it casual, the way people talk." value={text} onChange={(e) => setText(e.target.value)} onBlur={() => { if (text !== s.custom_instructions) void save({ custom_instructions: text }); }} />}
        </Labeled>
        <SwitchRow k="proofread_enabled" label="Proofread after translating" hint="A second pass that improves the wording. Roughly doubles the cost." />
      </Card>
      <Learned onAdded={() => setAdded((n) => n + 1)} />
      <Glossary nonce={added} />
      <Card title="Fine tuning" help={HELP.tuning} sub="The defaults suit most services.">
        <div className="grid gap-5 sm:grid-cols-2">
          <NumberRow k="batch_size" label="Lines per request" hint="Smaller is more accurate, larger is cheaper." min={10} max={50} />
          <NumberRow k="primary_retries" label="Retries for a failed line" min={0} max={5} />
          <NumberRow k="context_before" label="Earlier lines given as context" min={0} max={20} />
          <NumberRow k="context_after" label="Later lines given as context" min={0} max={20} />
          <NumberRow k="fallback_retries" label="Tries with a fallback service" min={0} max={5} />
          <NumberRow k="leak_threshold" label="Foreign letters allowed in a line" hint="As a fraction. Above this, a line is translated again." min={0.05} max={1} step={0.05} />
        </div>
      </Card>
    </>
  );
}

type Suggestion = { key: string; old: string; new: string; target_lang: string; candidates: string[]; count: number; scope_title: string | null; examples: { source: string; before: string; after: string }[] };

/** The same correction made again and again, offered as a Names and terms entry. */
function Learned({ onAdded }: { onAdded: () => void }) {
  const { s } = useSettings();
  const { data, reload } = useApi<Suggestion[]>(s.learn_enabled ? "/glossary/suggestions" : null);
  const [source, setSource] = useState<Record<string, string>>({});
  const { busy, run } = useAction();
  return (
    <Card title="Learned from your edits" help={HELP.learned} sub="When you correct the same word the same way more than once, it shows up here to add to Names and terms.">
      <SwitchRow k="learn_enabled" label="Suggest names and terms from my corrections" />
      {s.learn_enabled && <NumberRow k="learn_min_count" label="Suggest after this many matching corrections" min={2} max={20} />}
      {s.learn_enabled && !!data?.length && (
        <ul className="grid gap-2.5">
          {data.map((g) => {
            const value = source[g.key] ?? g.candidates[0] ?? "";
            return (
              <li key={g.key} className="flex flex-col gap-3 rounded-ctl p-4 shadow-[inset_0_0_0_1px_var(--color-s3)]">
                <p><span dir="auto" className="text-mute line-through">{g.old}</span> → <strong dir="auto" className="font-semibold">{g.new}</strong> <span className="text-sm text-mute">· corrected {g.count} times{g.scope_title ? ` in ${g.scope_title}` : ""}</span></p>
                <p className="text-sm text-mute">For example: “{g.examples[0]?.source}”</p>
                <div className="flex flex-wrap items-end gap-2.5">
                  <Labeled label="The original word">
                    {(id) => <input id={id} list={`cand-${g.key}`} className="field max-w-60" value={value} onChange={(e) => setSource({ ...source, [g.key]: e.target.value })} />}
                  </Labeled>
                  <datalist id={`cand-${g.key}`}>{g.candidates.map((c) => <option key={c} value={c} />)}</datalist>
                  <Button variant="primary" busy={busy === `a:${g.key}`} disabled={!value.trim()} onClick={() => run(`a:${g.key}`, async () => { await api.post(`/glossary/suggestions/${g.key}`, { source_term: value }); await reload(); onAdded(); })}>Add to names and terms</Button>
                  <Button variant="ghost" busy={busy === `d:${g.key}`} onClick={() => run(`d:${g.key}`, async () => { await api.del(`/glossary/suggestions/${g.key}`); await reload(); })}>Not now</Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {s.learn_enabled && data?.length === 0 && <p className="text-mute">Nothing yet. Corrections you make while checking a title are counted here.</p>}
    </Card>
  );
}

function Glossary({ nonce }: { nonce: number }) {
  const { data, error, reload } = useApi<Term[]>("/glossary");
  useEffect(() => { if (nonce) void reload(); }, [nonce, reload]);
  const { data: shows } = useApi<Page<Show>>("/shows?size=200");
  const { data: movies } = useApi<Page<Movie>>("/movies?size=200");
  const { s } = useSettings();
  const { list, name } = useLangs();
  const empty = { source_term: "", target_term: "", target_lang: "", scope: "" };
  const [d, setD] = useState(empty);
  const { busy, run } = useAction();
  const rtl = (c: string | null) => !!list.find((l) => l.code === (c || s.target_languages[0]))?.rtl;
  const add = () => run("add", async () => {
    const [kind, id] = d.scope.split(":");
    await api.post("/glossary", {
      source_term: d.source_term, target_term: d.target_term, target_lang: d.target_lang || null, case_sensitive: false,
      show_id: kind === "show" ? Number(id) : null, movie_id: kind === "movie" ? Number(id) : null,
    });
    setD({ ...empty, scope: d.scope, target_lang: d.target_lang });
    await reload();
  });
  return (
    <Card title="Names and terms" help={HELP.glossary} sub="Always translated the way you write them here.">
      {error && <Problem message={error} retry={reload} />}
      {!!data?.length && (
        <ul className="-mx-2">
          {data.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center gap-x-4 rounded-ctl py-1 pl-3 hover:bg-s2">
              <span className="min-w-0 flex-1 break-words">{t.source_term}</span>
              <span className="min-w-0 flex-1 break-words" dir={rtl(t.target_lang) ? "rtl" : "ltr"}>{t.target_term}</span>
              <span className="w-full text-sm text-mute sm:w-48">{t.scope_title ?? "Everywhere"}{t.target_lang && `, ${name(t.target_lang)} only`}</span>
              <Button variant="ghost" icon="trash" aria-label={`Delete ${t.source_term}`} onClick={() => run("del", async () => { await api.del(`/glossary/${t.id}`); await reload(); })} />
            </li>
          ))}
        </ul>
      )}
      <form className="grid items-end gap-3 md:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void add(); }}>
        <Labeled label="Original">{(id) => <input id={id} className="field" value={d.source_term} onChange={(e) => setD({ ...d, source_term: e.target.value })} />}</Labeled>
        <Labeled label="Translation">{(id) => <input id={id} className="field" dir="auto" value={d.target_term} onChange={(e) => setD({ ...d, target_term: e.target.value })} />}</Labeled>
        <Labeled label="Where it applies">
          {(id) => (
            <select id={id} className="field" value={d.scope} onChange={(e) => setD({ ...d, scope: e.target.value })}>
              <option value="">Everywhere</option>
              {!!shows?.items.length && <optgroup label="Shows">{shows.items.map((x) => <option key={x.id} value={`show:${x.id}`}>{x.title}</option>)}</optgroup>}
              {!!movies?.items.length && <optgroup label="Movies">{movies.items.map((x) => <option key={x.id} value={`movie:${x.id}`}>{x.title}</option>)}</optgroup>}
            </select>
          )}
        </Labeled>
        {s.target_languages.length > 1 && (
          <Labeled label="Language">
            {(id) => <select id={id} className="field" value={d.target_lang} onChange={(e) => setD({ ...d, target_lang: e.target.value })}><option value="">All target languages</option>{s.target_languages.map((c) => <option key={c} value={c}>{name(c)}</option>)}</select>}
          </Labeled>
        )}
        <div><Button type="submit" busy={busy === "add"} disabled={!d.source_term.trim() || !d.target_term.trim()}>Add term</Button></div>
      </form>
    </Card>
  );
}

export function ListenCard() {
  const { s, save } = useSettings();
  const own = !!s.listen_url;
  return (
    <Card title="Subtitles from the sound" help={HELP.listen} sub="For a title that has no subtitle at all: TransArr listens to the video, writes down what is said, and translates that. Made by a machine from the sound, so names and quiet lines can be wrong.">
      <SelectRow k="listen_mode" label="Make them" options={[
        ["off", "Never"],
        ["ask", "When I press the button on a title"],
        ["auto", "Also in automatic translations and Translate many"],
      ]} hint={own ? "Uses the address below." : "Uses your first OpenAI service, at about 36 cents an hour of video. Or give your own address below."} />
      {s.listen_mode !== "off" && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Labeled label="Own speech-to-text address" hint="Optional. Any server that answers like OpenAI, such as a Whisper server on your NAS.">
            {(id) => <CommitInput id={id} inputMode="url" spellCheck={false} placeholder="http://192.168.1.10:8000/v1" value={s.listen_url} onCommit={(v) => { const t = v.trim().replace(/\/+$/, ""); void save({ listen_url: t && !/^https?:\/\//.test(t) ? `http://${t}` : t }); }} />}
          </Labeled>
          {own && (
            <Labeled label="Its key" hint="Leave empty if it needs none.">
              {(id) => <CommitInput id={id} type="password" autoComplete="new-password" spellCheck={false} placeholder={s.listen_api_key.set ? `Saved (${s.listen_api_key.masked})` : ""} value="" onCommit={(v) => save({ listen_api_key: v.trim() })} />}
            </Labeled>
          )}
          <Labeled label="Model" hint={own ? "The name your server expects." : "whisper-1 gives the timing subtitles need."}>
            {(id) => <CommitInput id={id} spellCheck={false} className="max-w-60" value={s.listen_model} onCommit={(v) => v.trim() && save({ listen_model: v.trim() })} />}
          </Labeled>
          <NumberRow k="listen_price" label="Price per minute of sound, in dollars" hint={own ? "0 if it runs on your own computer." : "Counted in the month's spending."} min={0} max={1} step={0.001} />
        </div>
      )}
    </Card>
  );
}

export function HalfPriceCard() {
  return (
    <Card title="Half price, slower" help={HELP.half_price} sub="OpenAI, Anthropic and Gemini translate at half the price when the work can wait. Most titles come back within an hour, some take up to a day. Lines that fail the checks are redone right away at the usual price.">
      <SelectRow k="batch_api" label="Use half price for" hint="Only for the main service, and only when it's OpenAI, Anthropic or Gemini." options={[
        ["off", "Nothing, always translate right away"],
        ["automatic", "Automatic translations and Translate many"],
        ["everything", "Everything, including single titles"],
      ]} />
    </Card>
  );
}

export function CompareCard() {
  return (
    <Card title="Compare services" help={HELP.compare} sub="On a title's check page, send one scene to two or more services and read the results side by side. It runs only when you press the button, and costs a few cents.">
      <SwitchRow k="compare_enabled" label="Show the compare button and the blind test" />
    </Card>
  );
}

type Watching = { at: string | null; titles: { title: string; href: string; why: string }[] };

/** What people are about to watch goes ahead of the rest of the automatic run. */
function WatchingNext() {
  const { s } = useSettings();
  const { data } = useApi<Watching>(s.next_enabled ? "/watching" : null);
  const plex = !!(s.plex_url && s.plex_api_key.set), jelly = !!(s.jellyfin_url && s.jellyfin_api_key.set), seerr = !!(s.overseerr_url && s.overseerr_api_key.set);
  const none = !plex && !jelly && !seerr;
  return (
    <Card title="Watching next first" help={HELP.watching} sub="Each automatic run starts with what people are about to watch, or asked for. The usual rules still apply: the wait for a human subtitle, the cap per run, and files that already exist.">
      <SwitchRow k="next_enabled" label="Translate what's watched next first" />
      {s.next_enabled && (
        <>
          {none && <p className="text-warn">Connect Plex, Jellyfin or Overseerr in Settings, Connections, so TransArr can see what's next.</p>}
          {plex && <SwitchRow k="next_plex" label="Plex On Deck" />}
          {jelly && <SwitchRow k="next_jellyfin" label="Jellyfin Next Up and Continue watching" />}
          {seerr && <SwitchRow k="next_requests" label="Overseerr or Jellyseerr requests" />}
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberRow k="next_episodes_ahead" label="Episodes ahead" hint="From the next episode on, how many to translate." min={1} max={10} />
            {seerr && <NumberRow k="next_request_days" label="Requests from the last days" min={1} max={90} />}
          </div>
          {!!data?.titles.length && (
            <div>
              <p className="mb-2 text-sm text-mute">Looked at first on the last run</p>
              <ul className="grid gap-1">
                {data.titles.map((t) => <li key={t.href + t.title}><Link href={t.href} className="hover:text-accent">{t.title}</Link> <span className="text-mute">· {t.why}</span></li>)}
              </ul>
            </div>
          )}
        </>
      )}
    </Card>
  );
}
