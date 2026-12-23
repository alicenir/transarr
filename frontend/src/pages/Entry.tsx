import { useEffect, useId, useState } from "react";
import { Button, Icon, useAction } from "../components/ui";
import { api, useApi, type AuthState, type Service } from "../lib/api";
import { navigate } from "../lib/router";
import { ArrCard, PathMappingCard } from "../settings/Connections";
import { LangList } from "../settings/Options";
import { Services } from "../settings/Services";
import { Card, SavePill, SettingsProvider, useSettings } from "../settings/store";
import { CredentialsForm } from "../settings/System";
import { HELP } from "../settings/help";

export function Logo() {
  const grad = `logo-${useId().replace(/:/g, "")}`;
  return (
    <span className="flex items-center gap-2.5 text-xl font-semibold">
      <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden>
        <defs><linearGradient id={grad} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="var(--color-accent-soft)" /><stop offset="0.55" stopColor="var(--color-accent)" /><stop offset="1" stopColor="#5b8cff" /></linearGradient></defs>
        <rect width="34" height="34" rx="10" fill={`url(#${grad})`} />
        <rect x="7" y="13" width="20" height="4" rx="2" className="fill-deep" />
        <rect x="14" y="20" width="13" height="4" rx="2" className="fill-deep" />
      </svg>
      TransArr
    </span>
  );
}

export function Login({ onDone }: { onDone: () => void }) {
  useEffect(() => { document.title = "Sign in · TransArr"; }, []);
  return (
    <main className="mx-auto grid min-h-dvh max-w-sm content-center gap-6 p-5">
      <Logo />
      <h1>Sign in</h1>
      <CredentialsForm action="Sign in" submit={async (username, password) => { await api.post("/auth/login", { username, password }); onDone(); }} />
    </main>
  );
}

const STEPS = ["Library", "AI service", "Languages", "Login"];

function Steps({ auth, onDone }: { auth: AuthState; onDone: () => void }) {
  const [step, setStep] = useState(0);
  const { s, save } = useSettings();
  const { data: services, reload } = useApi<Service[]>("/services");
  const { busy, run } = useAction();
  const hasArr = !!((s.radarr_url && s.radarr_api_key.set) || (s.sonarr_url && s.sonarr_api_key.set));
  const ready = [hasArr, !!services?.length, true, auth.has_users][step];
  const finish = () => run("finish", async () => {
    if (!(await save({ onboarding_done: true }))) return;
    if (hasArr) await api.post("/library/sync").catch(() => undefined); // Tasks has its own sync button
    navigate("/", true);
    onDone();
  });
  const go = (n: number) => { setStep(n); window.scrollTo(0, 0); };
  return (
    <main className="mx-auto max-w-3xl p-5 pb-32 sm:pt-10">
      <div className="mb-8 flex items-center justify-between gap-3"><Logo /><SavePill /></div>
      <ol className="mb-6 flex flex-wrap gap-x-5 gap-y-2" aria-label="Setup steps">
        {STEPS.map((x, i) => <li key={x} aria-current={i === step ? "step" : undefined} className={`flex items-center gap-1.5 ${i === step ? "font-semibold" : "text-mute"}`}>{i < step ? <Icon name="check" size={16} className="text-ok" /> : <span className="num">{i + 1}</span>}{x}</li>)}
      </ol>
      <div className="grid gap-4">
        {step === 0 && <><h1>Connect your library</h1><p className="-mt-2 mb-1 text-mute">Connect one or both. TransArr reads your titles from them and saves new subtitles next to your videos.</p><ArrCard app="radarr" /><ArrCard app="sonarr" />{hasArr && <PathMappingCard />}</>}
        {step === 1 && <><h1>Choose the AI that translates</h1><Services onChange={() => void reload()} /></>}
        {step === 2 && <><h1>Pick your languages</h1><Card title="Languages" help={HELP.languages}>
          <LangList k="target_languages" label="Translate to" hint="Titles that lack a subtitle in these languages are shown as missing." />
          <LangList k="source_languages" label="Translate from" hint="The first one a title has is used." />
        </Card></>}
        {step === 3 && <><h1>Protect it with a login</h1>{auth.has_users ? <p className="text-mute">A login already exists. You can manage it in Settings.</p> : (
          <Card title="Create a login" help={HELP.login} sub="You can skip this on a home network you trust, and add it later in Settings.">
            <CredentialsForm isNew action="Create login and finish" submit={async (username, password) => {
              await api.post("/auth/users", { username, password });
              await api.post("/auth/login", { username, password });
              await save({ auth_enabled: true });
              await finish();
            }} />
          </Card>
        )}</>}
      </div>
      <div className="fixed inset-x-0 bottom-0 bg-s2">
        <div className="mx-auto flex max-w-3xl items-center gap-2 p-3 px-5">
          {step > 0 && <Button variant="ghost" icon="back" onClick={() => go(step - 1)}>Back</Button>}
          <span className="flex-1" />
          {step < 3
            ? <Button variant={ready ? "primary" : "soft"} onClick={() => go(step + 1)}>{ready ? "Continue" : "Skip for now"}</Button>
            : <Button variant={ready ? "primary" : "soft"} busy={busy === "finish"} onClick={finish}>{ready ? "Finish" : "Finish without a login"}</Button>}
        </div>
      </div>
    </main>
  );
}

export function Onboarding({ auth, onDone }: { auth: AuthState; onDone: () => void }) {
  useEffect(() => { document.title = "Set up · TransArr"; }, []);
  return <SettingsProvider><Steps auth={auth} onDone={onDone} /></SettingsProvider>;
}
