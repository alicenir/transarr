import { useState, type ReactNode } from "react";
import { Button, CommitInput, Icon, Labeled, useAction } from "../components/ui";
import { api, errText } from "../lib/api";
import { Card, SwitchRow, useSettings } from "./store";
import { HELP } from "./help";

type Outcome = { ok: true } | { ok: false; text: string } | null;

function Result({ r }: { r: Outcome }) {
  if (!r) return null;
  return r.ok
    ? <span role="status" className="flex items-center gap-1.5 text-ok"><Icon name="check" size={16} />Sent. Have a look.</span>
    : <span role="alert" className="min-w-0 break-words text-bad">{r.text}</span>;
}

function Steps({ children }: { children: ReactNode }) {
  return <ol className="grid max-w-[65ch] list-decimal gap-1 pl-5 text-sm text-mute marker:text-mute">{children}</ol>;
}

function Telegram() {
  const { s, save } = useSettings();
  const saved = s.notify_telegram_token.set && !!s.notify_telegram_chat;
  const [token, setToken] = useState("");
  const [chat, setChat] = useState(s.notify_telegram_chat);
  const [chats, setChats] = useState<{ id: string; name: string; kind: string }[] | null>(null);
  const [result, setResult] = useState<Outcome>(null);
  const { busy, run } = useAction();
  const hasToken = !!token.trim() || s.notify_telegram_token.set;
  const find = () => run("find", async () => {
    setResult(null);
    try {
      const r = await api.post<{ chats: typeof chats }>("/notifications/telegram/chats", { token: token.trim() || null });
      setChats(r.chats);
      if (r.chats?.length === 1) setChat(r.chats[0].id);
    } catch (e) { setResult({ ok: false, text: errText(e) }); }
  });
  const test = () => run("test", async () => {
    setResult(null);
    try {
      await api.post("/notifications/test", { channel: "telegram", token: token.trim() || null, chat: chat.trim() });
      if (await save({ notify_telegram_chat: chat.trim(), ...(token.trim() && { notify_telegram_token: token.trim() }) })) setToken("");
      setResult({ ok: true });
    } catch (e) { setResult({ ok: false, text: errText(e) }); }
  });
  const off = async () => { if (await save({ notify_telegram_token: "", notify_telegram_chat: "" })) { setToken(""); setChat(""); setChats(null); setResult(null); } };
  return (
    <Card title="Telegram" help={HELP.telegram} sub="Messages from your own bot, with the poster." action={saved && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />On</span>}>
      {!saved && (
        <Steps>
          <li>In Telegram, open <span className="text-text">@BotFather</span>, send <span className="text-text">/newbot</span> and copy the token it gives you.</li>
          <li>Open your new bot and send it any message. For a group or channel, add the bot there and post something.</li>
          <li>Paste the token here and press Find my chat.</li>
        </Steps>
      )}
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void test(); }}>
        <div className="grid gap-4 md:grid-cols-2">
          <Labeled label="Bot token">
            {(id) => <input id={id} type="password" className="field" autoComplete="new-password" spellCheck={false} placeholder={s.notify_telegram_token.set ? `Saved (${s.notify_telegram_token.masked})` : "123456789:AA…"} value={token} onChange={(e) => setToken(e.target.value)} />}
          </Labeled>
          <Labeled label="Chat" hint="A number, filled in for you by Find my chat.">
            {(id) => <input id={id} className="field" inputMode="numeric" autoComplete="off" spellCheck={false} value={chat} onChange={(e) => setChat(e.target.value)} />}
          </Labeled>
        </div>
        {chats && (chats.length ? (
          <div className="flex flex-wrap gap-2.5">
            {chats.map((c) => <Button key={c.id} variant={c.id === chat ? "primary" : "soft"} onClick={() => setChat(c.id)}>{c.name}{c.kind !== "private" && <span className="font-normal text-mute">&nbsp;{c.kind}</span>}</Button>)}
          </div>
        ) : <p role="status" className="text-warn">No chats yet. Send your bot a message in Telegram, then press Find my chat again.</p>)}
        <div className="flex flex-wrap items-center gap-3">
          <Button busy={busy === "find"} disabled={!hasToken || !!busy} onClick={find}>Find my chat</Button>
          <Button type="submit" variant={saved ? "soft" : "primary"} busy={busy === "test"} disabled={!hasToken || !chat.trim() || !!busy}>{saved ? "Save and send a test" : "Turn on and send a test"}</Button>
          {saved && <Button variant="ghost" onClick={off}>Turn off</Button>}
          <Result r={result} />
        </div>
      </form>
    </Card>
  );
}

function Discord() {
  const { s, save } = useSettings();
  const saved = s.notify_discord_webhook.set;
  const [hook, setHook] = useState("");
  const [result, setResult] = useState<Outcome>(null);
  const { busy, run } = useAction();
  const test = () => run("test", async () => {
    setResult(null);
    try {
      await api.post("/notifications/test", { channel: "discord", webhook: hook.trim() || null });
      if (hook.trim() && (await save({ notify_discord_webhook: hook.trim() }))) setHook("");
      setResult({ ok: true });
    } catch (e) { setResult({ ok: false, text: errText(e) }); }
  });
  const off = async () => { if (await save({ notify_discord_webhook: "" })) { setHook(""); setResult(null); } };
  return (
    <Card title="Discord" help={HELP.discord} sub="Messages in a channel of your server, with the poster." action={saved && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />On</span>}>
      {!saved && (
        <Steps>
          <li>In Discord, open the settings of the channel the messages should go to.</li>
          <li>Under Integrations, choose Webhooks, then New Webhook, then Copy Webhook URL.</li>
          <li>Paste it here.</li>
        </Steps>
      )}
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void test(); }}>
        <Labeled label="Webhook address">
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" spellCheck={false} placeholder={saved ? `Saved (${s.notify_discord_webhook.masked})` : "https://discord.com/api/webhooks/…"} value={hook} onChange={(e) => setHook(e.target.value)} />}
        </Labeled>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant={saved ? "soft" : "primary"} busy={busy === "test"} disabled={(!hook.trim() && !saved) || !!busy}>{saved ? (hook.trim() ? "Save and send a test" : "Send a test") : "Turn on and send a test"}</Button>
          {saved && <Button variant="ghost" onClick={off}>Turn off</Button>}
          <Result r={result} />
        </div>
      </form>
    </Card>
  );
}

export function Notifications() {
  const { s, save } = useSettings();
  const here = window.location.origin;
  const local = /\/\/(localhost|127\.)/.test(here);
  return (
    <>
      <Telegram />
      <Discord />
      <Card title="What to send" help={HELP.what_to_send}>
        <SwitchRow k="notify_done" label="A title is ready" hint="With the poster, lines, lines to check, cost, model, how long it took and the timing." />
        <SwitchRow k="notify_sample_line" label="Include a sample line" hint="One translated line from the middle, with the original under it." />
        {s.watch_mode !== "off" && <SwitchRow k="notify_watch" label="The first part is ready to watch" hint="For Watch now (beta): from which minute to which minute, so you know when to start." />}
        {s.watch_mode === "auto" && <SwitchRow k="notify_watch_limit" label="The daily limit stopped what you're watching" hint="For Watch now (beta): something is playing without a subtitle, but no more translations may start by themselves today. Once a day for each title." />}
        <SwitchRow k="notify_failed" label="A title failed" hint="What went wrong and what to do." />
        <SwitchRow k="notify_problems" label="Something needs you" hint="Your AI service ran out of credit or refused its key, Radarr or Sonarr didn't answer, titles vanished at once." />
        <SwitchRow k="notify_batches" label="A bulk translation ended" hint="One summary at the end, or when it stops at your spending limit." />
        {s.notify_batches && <SwitchRow k="notify_batch_titles" label="Also each title in a bulk translation" hint="Off: only the summary, so 40 episodes don't mean 40 messages." />}
      </Card>
      <Card title="Link in the messages" help={HELP.link} sub="Messages have a button that opens the title here. Use an address your phone can reach.">
        <Labeled label="TransArr's address">
          {(id) => <CommitInput id={id} inputMode="url" spellCheck={false} className="max-w-md" placeholder="http://192.168.1.10:8787" value={s.public_url} onCommit={(v) => { const t = v.trim().replace(/\/+$/, ""); void save({ public_url: t && !/^https?:\/\//.test(t) ? `http://${t}` : t }); }} />}
        </Labeled>
        {s.public_url !== here && !local && <div><Button onClick={() => save({ public_url: here })}>Use {here}</Button></div>}
        {!s.public_url && <p className="text-sm text-mute">Without it, messages have no button.</p>}
      </Card>
    </>
  );
}
