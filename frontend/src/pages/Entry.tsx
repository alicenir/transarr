import { useEffect, useState } from "react";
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

/** A code that only somebody with access to the server can read, then a new password. */
function Forgot({ signIn, onBack }: { signIn: (who: Who) => Promise<void>; onBack: () => void }) {
  const [name, setName] = useState("");
  const [sent, setSent] = useState<{ file: string; by_message: boolean } | null>(null);
  const [code, setCode] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const username = name.trim();
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError(null);
      try {
        if (!sent) setSent(await api.post("/auth/forgot", { username }));
        else {
          await api.post("/auth/forgot/finish", { username, code, new_password: next });
          await signIn({ username, password: next });
        }
      } catch (x) { setError(errText(x)); } finally { setBusy(false); }
    }}>
      {!sent ? <>
        <p>TransArr makes a code that only someone with access to your server can read. With it you choose a new password.</p>
        <Labeled label="Username" error={error}>{(id) => <input id={id} className="field" autoComplete="username" autoCapitalize="none" value={name} onChange={(e) => setName(e.target.value)} />}</Labeled>
        <Button type="submit" variant="primary" busy={busy} disabled={!username}>Get a code</Button>
      </> : <>
        <p>If there is a user called {username}, the code is now in the file <strong className="font-medium">{sent.file}</strong> in TransArr's config folder{sent.by_message && ", and on its way to your Telegram or Discord"}. It works for 15 minutes.</p>
        <Labeled label="Code" error={error}>{(id) => <input id={id} className="field num" autoComplete="one-time-code" autoCapitalize="none" spellCheck={false} maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} />}</Labeled>
        <Labeled label="New password" hint="At least 8 characters.">{(id) => <input id={id} type="password" className="field" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}</Labeled>
        <Button type="submit" variant="primary" busy={busy} disabled={code.trim().length < 10 || next.length < 8}>Save and sign in</Button>
      </>}
      <Button type="button" variant="ghost" onClick={onBack}>Back</Button>
    </form>
  );
}

export function Login({ onDone }: { onDone: () => void }) {
  const [who, setWho] = useState<Who | null>(null);
  const [forgot, setForgot] = useState(false);
  const signIn = async (w: Who) => {
    const r = await api.post<{ ok: boolean; two_factor?: boolean }>("/auth/login", w);
    if (r.two_factor) { setWho(w); setForgot(false); } else onDone();
  };
  useEffect(() => { document.title = "Sign in · TransArr"; }, []);
  return (
    <>
      <Backdrop />
      <main className="relative grid min-h-dvh place-items-center p-5 max-md:portrait:items-end">
        <div className="edge grid w-full max-w-sm gap-6 rounded-card bg-ink/80 p-6 shadow-2xl backdrop-blur-xl sm:p-8">
          <Logo stacked />
          <h1 className="text-center text-2xl!">{who ? "One more step" : forgot ? "New password" : "Sign in"}</h1>
          {who ? <CodeStep who={who} onDone={onDone} onBack={() => setWho(null)} /> : forgot ? <Forgot signIn={signIn} onBack={() => setForgot(false)} /> : (
            <div className="grid gap-2">
              <CredentialsForm wide action="Sign in" submit={(username, password) => signIn({ username, password })} />
              <Button variant="ghost" onClick={() => setForgot(true)}>Forgot your password?</Button>
            </div>
          )}
        </div>
      </main>
    </>
  );
}
