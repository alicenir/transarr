import { useState, type ReactNode } from "react";
import { Button, Labeled, Modal, useUi } from "../components/ui";
import { api, errText, type AuthState } from "../lib/api";
import { copyText } from "./Connections";
import { HELP } from "./help";
import { Card } from "./store";

type Step = "password" | "scan" | "codes";
interface Start { secret: string; qr: { size: number; path: string } }

export const CodeField = ({ value, onChange, error, recovery, label }: { value: string; onChange: (v: string) => void; error?: string | null; recovery?: boolean; label?: string }) => (
  <Labeled label={label ?? (recovery ? "Recovery code" : "Code from your authenticator app")} error={error}>
    {(id) => <input id={id} className="field num" autoComplete="one-time-code" autoCapitalize="none" spellCheck={false} inputMode={recovery ? "text" : "numeric"} maxLength={20} value={value} onChange={(e) => onChange(e.target.value)} />}
  </Labeled>
);

const Password = ({ value, onChange, error }: { value: string; onChange: (v: string) => void; error?: string | null }) => (
  <Labeled label="Your password" error={error}>
    {(id) => <input id={id} type="password" className="field" autoComplete="current-password" value={value} onChange={(e) => onChange(e.target.value)} />}
  </Labeled>
);

function RecoveryCodes({ codes }: { codes: string[] }) {
  const { toast } = useUi();
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([`TransArr recovery codes. Each one works once.\n\n${codes.join("\n")}\n`], { type: "text/plain" }));
    a.download = "transarr-recovery-codes.txt";
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return (
    <div className="grid gap-4">
      <p>Keep these somewhere safe, but not only on your phone. If you lose your phone, one of them signs you in instead of a code. Each works once, and they aren't shown again.</p>
      <ul className="num grid grid-cols-2 gap-2 rounded-ctl bg-s2 p-4 text-lg font-medium">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      <div className="flex flex-wrap gap-2">
        <Button icon="copy" onClick={async () => { if (await copyText(codes.join("\n"))) toast("Copied"); else toast("Your browser blocked copying. Select the codes and copy them.", { tone: "bad" }); }}>Copy</Button>
        <Button icon="download" onClick={save}>Save as a file</Button>
      </div>
    </div>
  );
}

/** Setting it up: password, scan and prove it, keep the recovery codes. "again" makes new codes, "off" switches it off. */
function Dialog({ mode, onClose, onChanged }: { mode: "on" | "again" | "off"; onClose: () => void; onChanged: () => void }) {
  const { toast } = useUi();
  const [step, setStep] = useState<Step>("password");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [start, setStart] = useState<Start | null>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const act = async () => {
    setBusy(true);
    setError(null);
    try {
      if (mode === "off") {
        await api.post("/auth/two-factor/off", { password, code });
        toast("Two-step sign-in is off");
        onChanged();
        return onClose();
      }
      if (mode === "on" && step === "password") {
        setStart(await api.post<Start>("/auth/two-factor/start", { password }));
        setStep("scan");
      } else {
        const r = await api.post<{ recovery: string[] }>(`/auth/two-factor/${mode === "on" ? "on" : "recovery"}`, mode === "on" ? { code } : { password, code });
        setCodes(r.recovery);
        setStep("codes");
        onChanged();
      }
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  const title = step === "codes" ? "Your recovery codes" : { on: "Set up two-step sign-in", again: "New recovery codes", off: "Turn off two-step sign-in?" }[mode];
  const text: ReactNode = { on: "First, your password, so nobody else can set this up on a computer you left open.", again: "The codes you have now stop working.", off: "After that, your password alone is enough to sign in." }[mode];
  const ready = mode === "on" ? (step === "password" ? !!password : code.trim().length > 5) : !!password && code.trim().length > 5;
  const withCode = mode !== "on";
  return (
    <Modal title={title} onClose={onClose}>
      {step === "codes" ? (
        <div className="grid gap-6"><RecoveryCodes codes={codes} /><div className="flex justify-end"><Button variant="primary" onClick={onClose}>I've kept them</Button></div></div>
      ) : (
        <form className="grid gap-5" onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void act(); }}>
          {step === "password" && <>
            <p>{text}</p>
            <Password value={password} onChange={setPassword} error={withCode ? null : error} />
            {withCode && <CodeField recovery label="Code from your authenticator app, or a recovery code" value={code} onChange={setCode} error={error} />}
          </>}
          {step === "scan" && start && <>
            <p>Scan this with an authenticator app on your phone, such as Google Authenticator, Microsoft Authenticator, 2FAS or your password manager.</p>
            <svg viewBox={`0 0 ${start.qr.size} ${start.qr.size}`} shapeRendering="crispEdges" role="img" aria-label="QR code for your authenticator app" className="w-full max-w-60 justify-self-center rounded-ctl bg-white">
              <path d={start.qr.path} fill="#000" />
            </svg>
            <details><summary className="flex min-h-12 items-center">Can't scan it? Type this key in the app</summary>
              <p className="num pt-1 pb-2 pl-5 text-lg break-all select-all">{start.secret.match(/.{4}/g)?.join(" ")}</p>
            </details>
            <CodeField label="Then type the 6 digits the app shows" value={code} onChange={setCode} error={error} />
          </>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant={mode === "off" ? "danger" : "primary"} busy={busy} disabled={!ready}>{mode === "off" ? "Turn off" : mode === "again" ? "Make new codes" : step === "password" ? "Continue" : "Turn on"}</Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

export function TwoFactorCard({ auth, onChanged }: { auth: AuthState; onChanged: () => void }) {
  const [open, setOpen] = useState<"on" | "again" | "off" | null>(null);
  const left = auth.recovery_left;
  return (
    <Card title="Two-step sign-in (2FA)" help={HELP.two_factor} sub="For your own account. After your password, TransArr also asks for a code from an app on your phone. A stolen password alone is then not enough.">
      {!auth.auth_enabled || !auth.user ? <p className="text-mute">Switch on the login above first, and sign in.</p>
        : auth.two_factor ? <>
          <div>
            <p className="font-medium text-ok">On</p>
            <p className={left > 2 ? "text-mute" : "text-warn"}>{left === 0 ? "You have no recovery codes left. Make new ones." : `${left} recovery ${left === 1 ? "code" : "codes"} left.`}</p>
          </div>
          <div className="flex flex-wrap gap-2"><Button onClick={() => setOpen("again")}>New recovery codes</Button><Button variant="ghost" onClick={() => setOpen("off")}>Turn off</Button></div>
        </> : <div><Button variant="primary" onClick={() => setOpen("on")}>Set it up</Button></div>}
      {open && <Dialog mode={open} onClose={() => setOpen(null)} onChanged={onChanged} />}
    </Card>
  );
}
