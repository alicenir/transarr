import { useCallback, useEffect, useState } from "react";
import { api, type Provider } from "../api/client";
import ProviderModal from "../components/ProviderModal";
import { Button, Card, Chip, Empty, useToast } from "../components/ui";

const ROLE_HELP: Record<string, string> = {
  primary: "Translates every batch",
  fallback: "Takes cues the primary failed twice",
  polish: "Optional fluency pass (IVRISUB_ENABLE_POLISH)",
};

export default function ProvidersPage() {
  const [items, setItems] = useState<Provider[]>([]);
  const [modal, setModal] = useState<{ open: boolean; p: Provider | null }>({ open: false, p: null });
  const [testing, setTesting] = useState<number | null>(null);
  const [samples, setSamples] = useState<Record<number, string>>({});
  const toast = useToast();
  const load = useCallback(() => api.providers().then(setItems).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);

  const test = async (p: Provider) => {
    setTesting(p.id);
    try {
      const r = await api.testProvider(p.id);
      toast(r.ok ? `${p.name}: OK in ${r.latency_ms} ms` : `${p.name}: ${r.message}`, r.ok ? "ok" : "bad");
      if (r.sample) setSamples((s) => ({ ...s, [p.id]: r.sample! }));
    } finally { setTesting(null); }
  };

  const hasPrimary = items.some((p) => p.role === "primary" && p.is_active);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">LLM providers</h2>
        <Button kind="primary" onClick={() => setModal({ open: true, p: null })}>+ Add</Button>
      </div>
      {!hasPrimary && items.length > 0 && <div className="text-warn text-sm">No active primary provider — jobs will fail until one is set.</div>}
      {items.length === 0 ? (
        <Card><Empty title="No providers">Add OpenAI, Anthropic, Gemini or any OpenAI-compatible endpoint (Ollama, LM Studio, vLLM, OpenRouter). Keys are Fernet-encrypted at rest.</Empty></Card>
      ) : (
        <div className="grid md:grid-cols-2 gap-3">
          {items.map((p) => (
            <Card key={p.id} className="flex flex-col gap-3">
              <button className="text-left min-h-[56px]" onClick={() => setModal({ open: true, p })}>
                <div className="flex items-center gap-2">
                  <span className="font-semibold">{p.name}</span>
                  <Chip value={p.role === "primary" ? "ok" : p.role === "fallback" ? "retried" : "queued"} label={p.role} />
                  {!p.is_active && <Chip value="skip" label="inactive" />}
                </div>
                <div className="text-xs text-mute mt-1">{p.vendor} · {p.model_name} · {p.max_concurrency}× · {p.rpm_limit} rpm {p.has_api_key ? `· key ${p.api_key_masked}` : "· no key"}</div>
                <div className="text-xs text-mute/70">{ROLE_HELP[p.role]}</div>
              </button>
              {samples[p.id] && <div className="he bg-s2 rounded-2xl px-4 py-3 text-[17px]" dir="rtl" lang="he">{samples[p.id]}</div>}
              <div className="flex gap-2">
                <Button onClick={() => test(p)} busy={testing === p.id}>Test</Button>
                <Button kind="danger" onClick={async () => { if (confirm(`Delete ${p.name}?`)) { await api.deleteProvider(p.id); load(); } }}>Delete</Button>
              </div>
            </Card>
          ))}
        </div>
      )}
      <ProviderModal open={modal.open} provider={modal.p} onClose={() => setModal({ open: false, p: null })} onSaved={load} />
    </div>
  );
}
