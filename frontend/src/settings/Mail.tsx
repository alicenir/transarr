import { useState } from "react";
import { Button, Icon, Labeled, useAction } from "../components/ui";
import { api, errText, type Settings } from "../lib/api";
import { HELP } from "./help";
import { Card, useSettings } from "./store";

const PORTS = { tls: "465", starttls: "587", none: "25" };

/** The mail account TransArr sends from. Tested with a real message before it is saved. */
export function MailCard() {
  const { s, save } = useSettings();
  const saved = !!s.mail_host;
  const [host, setHost] = useState(s.mail_host);
  const [security, setSecurity] = useState<Settings["mail_security"]>(s.mail_security);
  const [port, setPort] = useState(String(s.mail_port));
  const [username, setUsername] = useState(s.mail_username);
  const [password, setPassword] = useState("");
  const [sender, setSender] = useState(s.mail_from);
  const [to, setTo] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const { busy, run } = useAction();
  const target = to.trim() || sender.trim() || username.trim();
  const test = () => run("test", async () => {
    setResult(null);
    const typed = { host: host.trim(), port: Number(port) || 0, security, username: username.trim(), sender: sender.trim() };
    try {
      await api.post("/auth/mail/test", { ...typed, password: password || null, to: target });
      if (await save({ mail_host: typed.host, mail_port: typed.port, mail_security: security, mail_username: typed.username, mail_from: typed.sender, ...(password && { mail_password: password }) })) {
        setPassword("");
        setResult({ ok: true, text: `Sent to ${target}. Have a look, also in the spam folder.` });
      }
    } catch (e) { setResult({ ok: false, text: errText(e) }); }
  });
  const off = async () => {
    if (await save({ mail_host: "", mail_username: "", mail_password: "", mail_from: "", mail_port: 465, mail_security: "tls" })) {
      setHost(""); setUsername(""); setPassword(""); setSender(""); setPort("465"); setSecurity("tls"); setResult(null);
    }
  };
  return (
    <Card title="Email" help={HELP.mail} sub="TransArr sends temporary passwords through your own mail account." action={saved && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />On</span>}>
      {!saved && <p className="max-w-[65ch] text-sm text-mute">With Gmail: the server is smtp.gmail.com, the username is your Gmail address, and the password is an app password. You make one in your Google account, under Security, once 2-Step Verification is on.</p>}
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void test(); }}>
        <div className="grid gap-4 md:grid-cols-2">
          <Labeled label="Mail server">{(id) => <input id={id} className="field" autoComplete="off" autoCapitalize="none" spellCheck={false} placeholder="smtp.example.com" value={host} onChange={(e) => setHost(e.target.value)} />}</Labeled>
          <Labeled label="Security">
            {(id) => (
              <select id={id} className="field" value={security} onChange={(e) => { const v = e.target.value as keyof typeof PORTS; setSecurity(v); setPort(PORTS[v]); }}>
                <option value="tls">TLS (port 465)</option>
                <option value="starttls">STARTTLS (port 587)</option>
                <option value="none">None, only in your own network</option>
              </select>
            )}
          </Labeled>
          <Labeled label="Username">{(id) => <input id={id} className="field" autoComplete="off" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} />}</Labeled>
          <Labeled label="Password">{(id) => <input id={id} type="password" className="field" autoComplete="new-password" placeholder={s.mail_password.set ? `Saved (${s.mail_password.masked})` : ""} value={password} onChange={(e) => setPassword(e.target.value)} />}</Labeled>
          <Labeled label="Port">{(id) => <input id={id} type="number" min={1} max={65535} className="field" value={port} onChange={(e) => setPort(e.target.value)} />}</Labeled>
          <Labeled label="Send from" hint="Leave empty if it's the same as the username.">{(id) => <input id={id} type="email" className="field" autoComplete="off" value={sender} onChange={(e) => setSender(e.target.value)} />}</Labeled>
          <Labeled label="Send the test to" hint="Leave empty to send it to yourself.">{(id) => <input id={id} type="email" className="field" autoComplete="email" value={to} onChange={(e) => setTo(e.target.value)} />}</Labeled>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant={saved ? "soft" : "primary"} busy={busy === "test"} disabled={!host.trim() || !target || !!busy}>{saved ? "Save and send a test" : "Turn on and send a test"}</Button>
          {saved && <Button variant="ghost" onClick={off}>Turn off</Button>}
          {result && <span role={result.ok ? "status" : "alert"} className={`min-w-0 break-words ${result.ok ? "text-ok" : "text-bad"}`}>{result.text}</span>}
        </div>
      </form>
    </Card>
  );
}
