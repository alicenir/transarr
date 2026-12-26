import { useState } from "react";
import { Button, Labeled, Modal, Problem, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type Person } from "../lib/api";
import { moment } from "../lib/format";
import { HELP } from "./help";
import { Card } from "./store";
import { CredentialsForm } from "./System";

function NewPassword({ person, onClose, onDone }: { person: Person; onClose: () => void; onDone: () => void }) {
  const { toast } = useUi();
  const [mine, setMine] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={person.you ? "Change your password" : `New password for ${person.username}`} onClose={onClose}>
      <form className="grid gap-5" onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try { await api.post(`/auth/users/${person.id}/password`, { password: mine, new_password: next }); toast("Password changed"); onDone(); onClose(); } catch (x) { setError(errText(x)); } finally { setBusy(false); }
      }}>
        <p>{person.you ? "You stay signed in here and are signed out on your other devices." : `${person.username} is signed out everywhere and signs in with the new password.`}</p>
        <Labeled label={person.you ? "Your password now" : "Your own password"} error={error}>
          {(id) => <input id={id} type="password" className="field" autoComplete="current-password" value={mine} onChange={(e) => setMine(e.target.value)} />}
        </Labeled>
        <Labeled label="New password" hint="At least 8 characters.">
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}
        </Labeled>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!mine || next.length < 8}>Change password</Button>
        </div>
      </form>
    </Modal>
  );
}

function People() {
  const { data, error, reload } = useApi<Person[]>("/auth/users");
  const { ask, toast } = useUi();
  const { busy, run } = useAction();
  const [adding, setAdding] = useState(false);
  const [changing, setChanging] = useState<Person | null>(null);
  if (error && !data) return <Problem message={error} retry={reload} />;
  const remove = async (p: Person) => {
    if (!(await ask({ title: `Remove ${p.username}?`, body: "They are signed out everywhere and can't sign in anymore. Their translations stay.", confirm: "Remove", danger: true }))) return;
    if (await run(`del${p.id}`, () => api.del(`/auth/users/${p.id}`))) { toast(`${p.username} was removed`); await reload(); }
  };
  return (
    <>
      <ul className="grid">
        {data?.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line py-3 first:border-0 first:pt-0">
            <div className="min-w-0 flex-1 basis-56">
              <p className="font-medium break-words">{p.username}{p.you && <span className="font-normal text-mute"> (you)</span>}</p>
              <p className="text-sm text-mute">{p.last_login_at ? `Last sign-in: ${moment(p.last_login_at)}` : "Hasn't signed in yet"}{p.two_factor && " · 2FA is on"}</p>
            </div>
            <div className="flex gap-2">
              <Button onClick={() => setChanging(p)}>Change password</Button>
              {!p.you && <Button variant="ghost" icon="trash" aria-label={`Remove ${p.username}`} busy={busy === `del${p.id}`} onClick={() => remove(p)} />}
            </div>
          </li>
        ))}
      </ul>
      <div><Button variant="primary" icon="plus" onClick={() => setAdding(true)}>Add a user</Button></div>
      {adding && (
        <Modal title="Add a user" onClose={() => setAdding(false)}>
          <div className="grid gap-5">
            <p>They can do everything you can, also change settings and start translations you pay for. Give them the username and password; they can change the password after signing in.</p>
            <CredentialsForm isNew wide action="Add user" submit={async (username, password) => {
              await api.post("/auth/users", { username, password });
              toast(`${username} can sign in now`);
              setAdding(false);
              await reload();
            }} />
          </div>
        </Modal>
      )}
      {changing && <NewPassword person={changing} onClose={() => setChanging(null)} onDone={() => void reload()} />}
    </>
  );
}

export const UsersCard = ({ auth }: { auth: AuthState }) => (
  <Card title="Users" help={HELP.users} sub="Give everyone in your home their own username and password.">
    {auth.auth_enabled && auth.user ? <People /> : <p className="text-mute">Switch on the login above first, and sign in.</p>}
  </Card>
);
