import { useEffect } from "react";
import { api } from "../lib/api";
import { CredentialsForm } from "../settings/System";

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

export function Login({ onDone }: { onDone: () => void }) {
  useEffect(() => { document.title = "Sign in · TransArr"; }, []);
  return (
    <main className="mx-auto grid min-h-dvh max-w-sm content-center gap-6 p-5">
      <Logo stacked />
      <h1>Sign in</h1>
      <CredentialsForm action="Sign in" submit={async (username, password) => { await api.post("/auth/login", { username, password }); onDone(); }} />
    </main>
  );
}
