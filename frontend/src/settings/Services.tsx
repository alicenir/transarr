import { useState } from "react";
import { Button, Empty, Icon, Labeled, Loading, Modal, Problem, Toggle, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type Provider, type Service } from "../lib/api";
import { why } from "../lib/format";
import { useLangs } from "../lib/langs";

interface TestResult { ok: boolean; target_lang?: string; latency_ms?: number; error?: string | null; lines?: { source: string; target: string | null; status: string; reason?: string | null }[] }

function TestView({ r }: { r: TestResult }) {
  const { list } = useLangs();
  const rtl = list.find((l) => l.code === r.target_lang)?.rtl;
  return (
    <div role="status" className="mt-3 rounded-ctl bg-s2 p-4">
      {r.error && !r.lines?.length ? <p className="break-words text-bad">{r.error}</p> : (
        <>
          <p className={`mb-2 flex items-center gap-1.5 text-sm ${r.ok ? "text-ok" : "text-warn"}`}>
            <Icon name={r.ok ? "check" : "warn"} size={16} />{r.ok ? "Works" : "Answered, but some lines have problems"}
            {!!r.latency_ms && <span className="num text-mute">in {(r.latency_ms / 1000).toFixed(1)} s</span>}
          </p>
          <ul className="grid gap-2">
            {r.lines?.map((l, i) => (
              <li key={i} className="grid gap-x-6 sm:grid-cols-2">
                <span className="text-mute">{l.source}</span>
                <span dir={rtl ? "rtl" : "ltr"} lang={r.target_lang}>{l.target ?? "No answer"}{l.reason && <span className="block text-sm text-warn" dir="ltr">{why(l.reason, null)}</span>}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

const blank = { provider: "", name: "", model: "", base_url: "", api_key: "", enabled: true, max_concurrency: "2", rpm_limit: "0", cost_per_1m_in: "0", cost_per_1m_out: "0" };

const OTHER = "other";
const short = (s: string) => s.replace(/ \(.*/, "");
/** Known prices are filled in, so cost estimates work without looking anything up. */
const priceOf = (p: Provider, model: string) => ({ cost_per_1m_in: String(p.prices[model]?.in ?? 0), cost_per_1m_out: String(p.prices[model]?.out ?? 0) });

function ServiceDialog({ service, providers, onClose, onSaved }: { service: Service | null; providers: Provider[]; onClose: () => void; onSaved: (s: Service) => void }) {
  const [f, setF] = useState(service ? {
    ...blank, provider: service.provider, name: service.name, model: service.model, base_url: service.base_url ?? "", enabled: service.enabled,
    max_concurrency: String(service.max_concurrency), rpm_limit: String(service.rpm_limit), cost_per_1m_in: String(service.cost_per_1m_in), cost_per_1m_out: String(service.cost_per_1m_out),
  } : { ...blank, provider: providers[0].id, name: short(providers[0].name), model: providers[0].default_model, ...priceOf(providers[0], providers[0].default_model) });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const p = providers.find((x) => x.id === f.provider) ?? providers[0];
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const [other, setOther] = useState(!p.models.includes(f.model));
  const pickModel = (m: string) => {
    setOther(m === OTHER);
    setF({ ...f, model: m === OTHER ? "" : m, ...priceOf(p, m) });
  };
  const pickProvider = (id: string) => {
    const n = providers.find((x) => x.id === id)!;
    setOther(false);
    setF({ ...f, provider: id, model: n.default_model, base_url: "", name: !f.name || f.name === short(p.name) ? short(n.name) : f.name, ...priceOf(n, n.default_model) });
  };
  const ready = f.name.trim() && f.model.trim() && (!p.needs_key || f.api_key.trim() || service?.has_api_key) && (!p.needs_base_url || f.base_url.trim());
  const submit = async () => {
    setBusy(true);
    setError(null);
    const body = {
      provider: f.provider, name: f.name.trim(), model: f.model.trim(), base_url: f.base_url.trim() || null, api_key: f.api_key.trim() || null, enabled: f.enabled,
      max_concurrency: Number(f.max_concurrency), rpm_limit: Number(f.rpm_limit), cost_per_1m_in: Number(f.cost_per_1m_in), cost_per_1m_out: Number(f.cost_per_1m_out),
    };
    try {
      onSaved(service ? await api.put<Service>(`/services/${service.id}`, body) : await api.post<Service>("/services", body));
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };
  return (
    <Modal title={service ? `Edit ${service.name}` : "Add an AI service"} onClose={onClose}>
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <Labeled label="Provider">{(id) => <select id={id} className="field" value={f.provider} onChange={(e) => pickProvider(e.target.value)}>{providers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>}</Labeled>
        {(p.note || p.key_url) && <p className="-mt-1 text-sm text-mute">{p.note} {p.key_url && <a href={p.key_url} target="_blank" rel="noreferrer" className="text-accent underline">Get a key</a>}</p>}
        {(p.needs_base_url || f.base_url) && (
          <Labeled label="Address" hint="From inside Docker, a server on this computer is http://host.docker.internal:11434/v1">
            {(id) => <input id={id} className="field" inputMode="url" spellCheck={false} placeholder="http://192.168.1.10:11434/v1" value={f.base_url} onChange={set("base_url")} />}
          </Labeled>
        )}
        <Labeled label={p.needs_key ? "API key" : "API key (if the server needs one)"} hint="Stored encrypted. It's never shown again after saving.">
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" placeholder={service?.has_api_key ? `Saved (${service.api_key_masked})` : ""} value={f.api_key} onChange={set("api_key")} />}
        </Labeled>
        {p.models.length > 0 && (
          <Labeled label="Model" hint="Prices are per 1M tokens, in and out. Larger models cost more and usually translate better. Which model to use, below the list, recommends one.">
            {(id) => (
              <select id={id} className="field" value={other ? OTHER : f.model} onChange={(e) => pickModel(e.target.value)}>
                {p.models.map((m) => <option key={m} value={m}>{m}{p.prices[m] && ` ($${p.prices[m].in} in, $${p.prices[m].out} out)`}</option>)}
                <option value={OTHER}>Another model</option>
              </select>
            )}
          </Labeled>
        )}
        {(other || !p.models.length) && (
          <Labeled label={p.models.length ? "Model name" : "Model"} hint="Exactly as the provider writes it.">
            {(id) => <input id={id} className="field" spellCheck={false} value={f.model} onChange={set("model")} />}
          </Labeled>
        )}
        <Labeled label="Name in TransArr">{(id) => <input id={id} className="field" value={f.name} onChange={set("name")} />}</Labeled>
        <details>
          <summary className="inline-flex min-h-11 items-center text-mute hover:text-text">Limits and cost</summary>
          <div className="mt-2 grid gap-4 sm:grid-cols-2">
            <Labeled label="Requests at once">{(id) => <input id={id} type="number" min={1} max={32} className="field" value={f.max_concurrency} onChange={set("max_concurrency")} />}</Labeled>
            <Labeled label="Requests per minute" hint="0 means no limit.">{(id) => <input id={id} type="number" min={0} className="field" value={f.rpm_limit} onChange={set("rpm_limit")} />}</Labeled>
            <Labeled label="Price per 1M input tokens ($)">{(id) => <input id={id} type="number" min={0} step="any" className="field" value={f.cost_per_1m_in} onChange={set("cost_per_1m_in")} />}</Labeled>
            <Labeled label="Price per 1M output tokens ($)" hint="Only used to estimate cost.">{(id) => <input id={id} type="number" min={0} step="any" className="field" value={f.cost_per_1m_out} onChange={set("cost_per_1m_out")} />}</Labeled>
          </div>
        </details>
        {error && <p role="alert" className="break-words text-bad">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!ready}>{service ? "Save" : "Add and test"}</Button>
        </div>
      </form>
    </Modal>
  );
}

export function Services({ onChange }: { onChange?: (n: number) => void }) {
  const { data: list, error, reload } = useApi<Service[]>("/services");
  const { data: providers } = useApi<Provider[]>("/services/providers");
  const [edit, setEdit] = useState<Service | "new" | null>(null);
  const [tests, setTests] = useState<Record<number, TestResult>>({});
  const { busy, run } = useAction();
  const { ask } = useUi();
  if (error) return <Problem message={error} retry={reload} />;
  if (!list || !providers) return <Loading />;
  const refresh = async () => { await reload(); onChange?.(1); };
  const test = (id: number) => run(`t${id}`, async () => {
    let r: TestResult;
    try { r = await api.post<TestResult>(`/services/${id}/test`); } catch (e) { r = { ok: false, error: errText(e) }; }
    setTests((t) => ({ ...t, [id]: r }));
  });
  const move = (i: number, by: number) => run("move", async () => {
    const ids = list.map((s) => s.id);
    [ids[i], ids[i + by]] = [ids[i + by], ids[i]];
    await api.post("/services/reorder", { ids });
    await refresh();
  });
  const update = (s: Service, change: Partial<Service>) => run(`u${s.id}`, async () => {
    const n = { ...s, ...change };
    await api.put(`/services/${s.id}`, {
      provider: n.provider, name: n.name, model: n.model, base_url: n.base_url, api_key: null, enabled: n.enabled,
      max_concurrency: n.max_concurrency, rpm_limit: n.rpm_limit, cost_per_1m_in: n.cost_per_1m_in, cost_per_1m_out: n.cost_per_1m_out,
    });
    await refresh();
  });
  const remove = async (s: Service) => {
    if (await ask({ title: `Delete ${s.name}?`, body: "Its API key is deleted too. Finished translations are kept.", confirm: "Delete", danger: true }))
      await run(`d${s.id}`, async () => { await api.del(`/services/${s.id}`); await refresh(); });
  };
  const firstOn = list.findIndex((s) => s.enabled);
  return (
    <>
      {!list.length ? (
        <Empty title="Add a service to start translating" action={<Button variant="primary" icon="plus" onClick={() => setEdit("new")}>Add a service</Button>}>
          Use an API key from a provider such as Anthropic, OpenAI or Google, or point TransArr at your own Ollama server.
        </Empty>
      ) : (
        <>
          <p className="max-w-[65ch] text-mute">The first service translates everything. If it fails, or returns a line that doesn't pass the checks, the next one is tried.</p>
          <ol className="grid gap-3">
            {list.map((s, i) => (
              <li key={s.id} className="card">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  {list.length > 1 && (
                    <div className="flex">
                      <Button variant="ghost" icon="up" aria-label={`Move ${s.name} up`} disabled={i === 0 || !!busy} onClick={() => move(i, -1)} />
                      <Button variant="ghost" icon="down" aria-label={`Move ${s.name} down`} disabled={i === list.length - 1 || !!busy} onClick={() => move(i, 1)} />
                    </div>
                  )}
                  <div className={`min-w-0 flex-1 basis-full sm:basis-40 ${s.enabled ? "" : "opacity-55"}`}>
                    <div className="text-lg font-semibold break-words">{s.name}</div>
                    <div className="text-sm break-words text-mute">{s.model}{s.enabled ? (i === firstOn ? ", used first" : ", fallback") : ", turned off"}</div>
                  </div>
                  <Button busy={busy === `t${s.id}`} onClick={() => test(s.id)}>Test</Button>
                  <Button variant="ghost" icon="edit" aria-label={`Edit ${s.name}`} onClick={() => setEdit(s)} />
                  <Button variant="ghost" icon="trash" aria-label={`Delete ${s.name}`} onClick={() => remove(s)} />
                  <Toggle label={`Use ${s.name}`} checked={s.enabled} onChange={(enabled) => update(s, { enabled })} />
                </div>
                {tests[s.id] && <TestView r={tests[s.id]} />}
              </li>
            ))}
          </ol>
          <div><Button icon="plus" onClick={() => setEdit("new")}>Add another service</Button></div>
        </>
      )}
      {edit && <ServiceDialog service={edit === "new" ? null : edit} providers={providers} onClose={() => setEdit(null)} onSaved={(s) => { setEdit(null); void refresh().then(() => test(s.id)); }} />}
    </>
  );
}
