import { useEffect, useState } from "react";
import { api, errText, type SignInPicture } from "../lib/api";
import { Button } from "../components/ui";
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

export function Login({ onDone }: { onDone: () => void }) {
  const [who, setWho] = useState<Who | null>(null);
  useEffect(() => { document.title = "Sign in · TransArr"; }, []);
  return (
    <>
      <Backdrop />
      <main className="relative grid min-h-dvh place-items-center p-5 max-md:portrait:items-end">
        <div className="edge grid w-full max-w-sm gap-6 rounded-card bg-ink/80 p-6 shadow-2xl backdrop-blur-xl sm:p-8">
          <Logo stacked />
          <h1 className="text-center text-2xl!">{who ? "One more step" : "Sign in"}</h1>
          {who ? <CodeStep who={who} onDone={onDone} onBack={() => setWho(null)} /> : (
            <CredentialsForm wide action="Sign in" submit={async (username, password) => {
              const r = await api.post<{ ok: boolean; two_factor?: boolean }>("/auth/login", { username, password });
              if (r.two_factor) setWho({ username, password });
              else onDone();
            }} />
          )}
        </div>
      </main>
    </>
  );
}
