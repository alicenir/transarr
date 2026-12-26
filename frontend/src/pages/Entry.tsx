import { useEffect, useState, type ReactNode } from "react";
import { api, errText, type SignInPicture } from "../lib/api";
import { Button, Labeled } from "../components/ui";
import { CredentialsForm } from "../settings/System";
import { CodeField } from "../settings/TwoFactor";

/** The name beside the logo, or below a bigger one where there is room. */
export function Logo({ stacked = false }: { stacked?: boolean }) {
  const size = stacked ? 88 : 48;
  return (
    <span className={`flex items-center font-semibold ${stacked ? "flex-col gap-2 text-2xl" : "gap-3 text-xl"}`}>
      <img src="/icon.png" alt="" width={size} height={size} className={stacked ? "rounded-card" : "rounded-chip"} />
      <span>Trans<span className="brand">Arr</span></span>
    </span>
  );
}

const LAST = "transarr-sign-in-picture";
/** TMDB keeps smaller copies; other addresses stay as they are. */
const sized = (url: string, size: string) => url.replace("/t/p/original/", `/t/p/${size}/`);

/** A movie or show from the library behind the form: the wide picture, or the poster on an upright phone. */
function Backdrop() {
  const [pic, setPic] = useState<SignInPicture | null>(null);
  const [shown, setShown] = useState(false);
  const [noLogo, setNoLogo] = useState(false);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    let here = true;
    api.get<SignInPicture | null>(`/auth/picture?last=${localStorage.getItem(LAST) ?? ""}`).then((p) => {
      if (!here || !p) return;
      localStorage.setItem(LAST, p.key);
      setNoLogo(false);
      setPic(p);
    }).catch(() => undefined); // without a picture the page is simply plain
    return () => { here = false; };
  }, [tries]);
  if (!pic) return null;
  return (
    <div className={`fixed inset-0 overflow-hidden ${shown ? "appear" : "opacity-0"}`}>
      <picture key={pic.key}>
        {pic.tall && <source media="(orientation: portrait)" srcSet={sized(pic.tall, "w780")} />}
        <source media="(max-width: 1280px)" srcSet={sized(pic.wide, "w1280")} />
        <img src={pic.wide} alt="" className="h-full w-full object-cover" onLoad={() => setShown(true)}
          onError={() => { setPic(null); setShown(false); if (tries < 3) setTries(tries + 1); }} />
      </picture>
      <div aria-hidden className="absolute inset-0 bg-linear-to-t from-black/80 via-black/25 to-black/40" />
      <div className={`absolute bottom-8 left-8 max-w-[min(340px,calc(50vw-256px))] max-md:hidden ${pic.tall ? "portrait:hidden" : ""}`}>
        {pic.logo && !noLogo ? <img src={sized(pic.logo, "w500")} alt={pic.title} className="max-h-28 max-w-full object-contain object-left-bottom drop-shadow-lg" onError={() => setNoLogo(true)} />
          : <p dir="auto" className="text-xl font-semibold text-white [text-shadow:0_1px_8px_#000]">{pic.title}{pic.year && <span className="block text-base font-normal text-white/80">{pic.year}</span>}</p>}
      </div>
    </div>
  );
}

interface Who { username: string; password: string }

/** The second step: six digits from the app, or a recovery code. */
function CodeStep({ who, onDone, onBack }: { who: Who; onDone: () => void; onBack: () => void }) {
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError(null);
      try { await api.post("/auth/login", { ...who, code }); onDone(); } catch (x) { setError(errText(x)); setCode(""); } finally { setBusy(false); }
    }}>
      <CodeField key={String(recovery)} recovery={recovery} value={code} onChange={setCode} error={error} />
      <Button type="submit" variant="primary" busy={busy} disabled={code.trim().length < 6}>Sign in</Button>
      <Button type="button" variant="ghost" onClick={() => { setRecovery(!recovery); setCode(""); setError(null); }}>{recovery ? "Use a code from the app" : "Lost your phone? Use a recovery code"}</Button>
      <Button type="button" variant="ghost" onClick={onBack}>Back</Button>
    </form>
  );
}

type Sent = { file: string; by_mail: boolean; by_message: boolean };

/** Asks for a temporary password; it is typed on the normal form. */
function Forgot({ onSent, onBack }: { onSent: (name: string, sent: Sent) => void; onBack: () => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError(null);
      try { onSent(name.trim(), await api.post<Sent>("/auth/forgot", { username: name.trim() })); } catch (x) { setError(errText(x)); } finally { setBusy(false); }
    }}>
      <p>TransArr makes a temporary password. You sign in with it and then choose a new one.</p>
      <Labeled label="Username or email address" error={error}>{(id) => <input id={id} className="field" autoComplete="username" autoCapitalize="none" value={name} onChange={(e) => setName(e.target.value)} />}</Labeled>
      <Button type="submit" variant="primary" busy={busy} disabled={!name.trim()}>Get a temporary password</Button>
      <Button type="button" variant="ghost" onClick={onBack}>Back</Button>
    </form>
  );
}

const SentNote = ({ name, sent }: { name: string; sent: Sent }) => {
  const places = [sent.by_mail && "in the mail of that user", sent.by_message && "in your Telegram or Discord"].filter(Boolean).join(" and ");
  return (
    <div role="status" className="grid gap-2 rounded-ctl bg-s2 p-4 wrap-anywhere">
      <p>If there is a user {name}, a temporary password is {places ? `on its way. Look ${places}, also in the spam folder.` : "ready."} Type it below as the password. It works for an hour.</p>
      <p className="text-sm text-mute">{places ? "Nothing arrived? It's also" : "It's"} in the file {sent.file} in TransArr's config folder, for whoever runs the server.</p>
    </div>
  );
};

/** Signed in with a temporary password: first a password of their own. */
function ChooseNew({ who, signIn, onBack }: { who: Who; signIn: (who: Who) => Promise<void>; onBack: () => void }) {
  const [next, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError(null);
      try {
        await api.post("/auth/forgot/finish", { username: who.username, temporary: who.password, new_password: next });
        await signIn({ username: who.username, password: next });
      } catch (x) { setError(errText(x)); } finally { setBusy(false); }
    }}>
      <p>That was your temporary password. Choose a new one of your own.</p>
      <input type="hidden" autoComplete="username" value={who.username} readOnly />
      <Labeled label="New password" hint="At least 8 characters." error={error}>{(id) => <input id={id} type="password" className="field" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}</Labeled>
      <Button type="submit" variant="primary" busy={busy} disabled={next.length < 8}>Save and sign in</Button>
      <Button type="button" variant="ghost" onClick={onBack}>Back</Button>
    </form>
  );
}

type View = { at: "sign-in"; note?: ReactNode } | { at: "forgot" | "register" | "registered" } | { at: "code" | "new"; who: Who };
const TITLES: Record<View["at"], string> = { "sign-in": "Sign in", forgot: "Forgot your password?", register: "Create an account", registered: "Almost there", code: "One more step", new: "New password" };

export function Login({ canRegister, onDone }: { canRegister: boolean; onDone: () => void }) {
  const [view, setView] = useState<View>({ at: "sign-in" });
  const back = () => setView({ at: "sign-in" });
  const signIn = async (who: Who) => {
    const r = await api.post<{ ok: boolean; two_factor?: boolean; new_password?: boolean }>("/auth/login", who);
    if (r.ok) onDone();
    else setView({ at: r.new_password ? "new" : "code", who });
  };
  useEffect(() => { document.title = "Sign in · TransArr"; }, []);
  return (
    <>
      <Backdrop />
      <main className="relative grid min-h-dvh place-items-center p-5 max-md:portrait:items-end">
        <div className="edge grid w-full max-w-sm gap-6 rounded-card bg-ink/80 p-6 shadow-2xl backdrop-blur-xl sm:p-8">
          <Logo stacked />
          <h1 className="text-center text-2xl!">{TITLES[view.at]}</h1>
          {view.at === "code" && <CodeStep who={view.who} onDone={onDone} onBack={back} />}
          {view.at === "new" && <ChooseNew who={view.who} signIn={signIn} onBack={back} />}
          {view.at === "forgot" && <Forgot onBack={back} onSent={(name, sent) => setView({ at: "sign-in", note: <SentNote name={name} sent={sent} /> })} />}
          {view.at === "sign-in" && <>
            {view.note}
            <div className="grid gap-2">
              <CredentialsForm wide action="Sign in" submit={(username, password) => signIn({ username, password })} />
              <Button variant="ghost" onClick={() => setView({ at: "forgot" })}>Forgot your password?</Button>
              {canRegister && <Button variant="ghost" onClick={() => setView({ at: "register" })}>Create an account</Button>}
            </div>
          </>}
          {view.at === "register" && (
            <div className="grid gap-2">
              <CredentialsForm wide isNew email="needed" action="Create account" submit={async (username, password, email) => {
                await api.post("/auth/register", { username, password, email });
                setView({ at: "registered" });
              }} />
              <Button variant="ghost" onClick={back}>Back</Button>
            </div>
          )}
          {view.at === "registered" && <>
            <p role="status">Your account is made. Someone who already uses TransArr has to let you in first. After that you can sign in.</p>
            <Button onClick={back}>Back to sign in</Button>
          </>}
        </div>
      </main>
    </>
  );
}
