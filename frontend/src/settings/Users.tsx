import { useState } from "react";
import { Button, Labeled, Modal, Problem, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type Person } from "../lib/api";
import { moment } from "../lib/format";
import { HELP } from "./help";
import { Card, SwitchRow } from "./store";
import { CredentialsForm } from "./System";

function Edit({ person, onClose, onDone }: { person: Person; onClose: () => void; onDone: () => void }) {
  const { toast } = useUi();
  const [email, setEmail] = useState(person.email ?? "");
  const [next, setNext] = useState("");
  const [mine, setMine] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const changed = email.trim() !== (person.email ?? "") || !!next;
  return (
    <Modal title={person.you ? "Your account" : person.username} onClose={onClose}>
      <form className="grid gap-5" onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try { await api.patch(`/auth/users/${person.id}`, { password: mine, email, new_password: next || null }); toast("Saved"); onDone(); onClose(); } catch (x) { setError(errText(x)); } finally { setBusy(false); }
      }}>
        <Labeled label="Email address" hint="A temporary password goes here when the password is forgotten.">
          {(id) => <input id={id} type="email" className="field" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Labeled>
        <Labeled label="New password" hint={`Leave empty to keep it. At least 8 characters. ${person.you ? "You're signed out on your other devices." : "They're signed out everywhere."}`}>
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}
        </Labeled>
        <Labeled label={person.you ? "Your password now" : "Your own password"} hint="So nobody else can change this on a computer you left open." error={error}>
          {(id) => <input id={id} type="password" className="field" autoComplete="current-password" value={mine} onChange={(e) => setMine(e.target.value)} />}
        </Labeled>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!changed || !mine || (!!next && next.length < 8)}>Save</Button>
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
  const [editing, setEditing] = useState<Person | null>(null);
  if (error && !data) return <Problem message={error} retry={reload} />;
  const remove = async (p: Person) => {
    if (!(await ask(p.waiting ? { title: `Turn ${p.username} away?`, body: "Their account is removed. They can register again.", confirm: "Turn away", danger: true }
      : { title: `Remove ${p.username}?`, body: "They are signed out everywhere and can't sign in anymore. Their translations stay.", confirm: "Remove", danger: true }))) return;
    if (await run(`del${p.id}`, () => api.del(`/auth/users/${p.id}`))) { toast(`${p.username} was removed`); await reload(); }
  };
  const letIn = async (p: Person) => {
    if (!(await ask({ title: `Let ${p.username} in?`, body: `${p.email ? `${p.email}. ` : ""}They can then do everything you can, also change settings and start translations you pay for.`, confirm: "Let them in" }))) return;
    if (await run(`in${p.id}`, () => api.post(`/auth/users/${p.id}/let-in`))) { toast(`${p.username} can sign in now`); await reload(); }
  };
  const people = [...(data ?? [])].sort((a, b) => Number(b.waiting) - Number(a.waiting));
  return (
    <>
      <ul className="grid">
        {people.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line py-3 first:border-0 first:pt-0">
            <div className="min-w-0 flex-1 basis-56">
              <p className="font-medium break-words">{p.username}{p.you && <span className="font-normal text-mute"> (you)</span>}</p>
              <p className="text-sm wrap-anywhere text-mute">{p.email ?? "No email address"}</p>
              {p.waiting ? <p className="text-sm text-warn">Registered, waits to be let in</p>
                : <p className="text-sm text-mute">{p.last_login_at ? `Last sign-in: ${moment(p.last_login_at)}` : "Hasn't signed in yet"}{p.two_factor && " · 2FA is on"}</p>}
            </div>
            <div className="flex gap-2">
              {p.waiting ? <Button variant="primary" busy={busy === `in${p.id}`} onClick={() => letIn(p)}>Let in</Button> : <Button icon="edit" onClick={() => setEditing(p)}>Edit</Button>}
              {!p.you && <Button variant="ghost" icon="trash" aria-label={`${p.waiting ? "Turn away" : "Remove"} ${p.username}`} busy={busy === `del${p.id}`} onClick={() => remove(p)} />}
            </div>
          </li>
        ))}
      </ul>
      <div><Button variant="primary" icon="plus" onClick={() => setAdding(true)}>Add a user</Button></div>
      <SwitchRow k="register_open" label="Let people register" hint="The sign-in page gets a button to create an account. Whoever registers can't do anything until one of you lets them in here." />
      {adding && (
        <Modal title="Add a user" onClose={() => setAdding(false)}>
          <div className="grid gap-5">
            <p>They can do everything you can, also change settings and start translations you pay for. Give them the username and password; they can change the password after signing in.</p>
            <CredentialsForm isNew wide email="optional" action="Add user" submit={async (username, password, email) => {
              await api.post("/auth/users", { username, password, email });
              toast(`${username} can sign in now`);
              setAdding(false);
              await reload();
            }} />
          </div>
        </Modal>
      )}
      {editing && <Edit person={editing} onClose={() => setEditing(null)} onDone={() => void reload()} />}
    </>
  );
}

export const UsersCard = ({ auth }: { auth: AuthState }) => (
  <Card title="Users" help={HELP.users} sub="Give everyone in your home their own username and password.">
    {auth.auth_enabled && auth.user ? <People /> : <p className="text-mute">Switch on the login above first, and sign in.</p>}
  </Card>
);
