import { useEffect, useState } from "react";
import { api, type Provider, type ProviderInput, type Vendor } from "../api/client";
import { Button, Field, Sheet, Toggle, inputCls, useToast } from "./ui";

const VENDORS: { id: Vendor; label: string; model: string; base?: string }[] = [
  { id: "openai", label: "OpenAI", model: "gpt-5-mini" },
  { id: "anthropic", label: "Anthropic", model: "claude-sonnet-5-5" },
  { id: "gemini", label: "Google Gemini", model: "gemini-2.5-flash" },
  { id: "openai_compat", label: "OpenAI-compatible", model: "qwen3:14b", base: "http://ollama:11434/v1" },
];

const blank: ProviderInput = {
  name: "", vendor: "openai", base_url: null, model_name: "", role: "primary", max_concurrency: 2, rpm_limit: 60,
  cost_per_1m_in: 0, cost_per_1m_out: 0, is_active: true, api_key: "",
};

export default function ProviderModal({ open, provider, onClose, onSaved }: {
  open: boolean; provider: Provider | null; onClose: () => void; onSaved: () => void;
}) {
  const [f, setF] = useState<ProviderInput>(blank);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  useEffect(() => {
    if (!open) return;
    setF(provider ? { ...provider, api_key: "" } : blank);
  }, [open, provider]);

  const set = <K extends keyof ProviderInput>(k: K, v: ProviderInput[K]) => setF((x) => ({ ...x, [k]: v }));
  const vendor = VENDORS.find((v) => v.id === f.vendor)!;

  const submit = async () => {
    setBusy(true);
    try {
      const body: Partial<ProviderInput> = { ...f, name: f.name || `${vendor.label} ${f.model_name}` };
      if (provider && !f.api_key) delete body.api_key; // keep stored key
      if (provider) await api.updateProvider(provider.id, body);
      else await api.createProvider(body as ProviderInput);
      toast(provider ? "Provider updated" : "Provider added");
      onSaved();
      onClose();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  return (
    <Sheet open={open} onClose={onClose} title={provider ? `Edit ${provider.name}` : "Add provider"}
      footer={<><Button kind="quiet" onClick={onClose}>Cancel</Button>
        <Button kind="primary" onClick={submit} busy={busy} disabled={!f.model_name || (f.vendor === "openai_compat" && !f.base_url)}>Save</Button></>}>
      <div className="flex flex-col gap-5">
        <div className="grid grid-cols-2 gap-2">
          {VENDORS.map((v) => (
            <button key={v.id} type="button" onClick={() => { set("vendor", v.id); if (!f.model_name) set("model_name", v.model); if (v.base && !f.base_url) set("base_url", v.base); }}
              className={`min-h-[64px] rounded-2xl px-4 text-left text-[15px] ${f.vendor === v.id ? "bg-white text-black font-semibold" : "bg-s2 hover:bg-s3"}`}>
              {v.label}
            </button>
          ))}
        </div>
        <Field label="Display name"><input className={inputCls} value={f.name} placeholder={`${vendor.label} ${f.model_name}`} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label="Model"><input className={inputCls} value={f.model_name} placeholder={vendor.model} onChange={(e) => set("model_name", e.target.value)} /></Field>
        {(f.vendor === "openai_compat" || f.base_url) && (
          <Field label="Base URL" hint="Ollama, LM Studio, vLLM, OpenRouter… must expose /chat/completions">
            <input className={inputCls} value={f.base_url ?? ""} placeholder={vendor.base ?? "https://…/v1"} onChange={(e) => set("base_url", e.target.value || null)} />
          </Field>
        )}
        <Field label="API key" hint={provider?.has_api_key ? `Stored (${provider.api_key_masked}). Leave empty to keep it.` : "Encrypted at rest with Fernet; never shown again."}>
          <input className={inputCls} type="password" autoComplete="off" value={f.api_key ?? ""} placeholder={provider?.has_api_key ? "••••••••" : "sk-…"}
            onChange={(e) => set("api_key", e.target.value)} />
        </Field>
        <Field label="Role">
          <div className="grid grid-cols-3 gap-2">
            {(["primary", "fallback", "polish"] as const).map((r) => (
              <button key={r} type="button" onClick={() => set("role", r)}
                className={`min-h-[60px] rounded-2xl capitalize ${f.role === r ? "bg-white text-black font-semibold" : "bg-s2 hover:bg-s3"}`}>{r}</button>
            ))}
          </div>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Max concurrency"><input className={inputCls} type="number" min={1} max={64} value={f.max_concurrency} onChange={(e) => set("max_concurrency", +e.target.value)} /></Field>
          <Field label="Requests / minute"><input className={inputCls} type="number" min={1} value={f.rpm_limit} onChange={(e) => set("rpm_limit", +e.target.value)} /></Field>
          <Field label="$ / 1M input"><input className={inputCls} type="number" step="0.01" min={0} value={f.cost_per_1m_in} onChange={(e) => set("cost_per_1m_in", +e.target.value)} /></Field>
          <Field label="$ / 1M output"><input className={inputCls} type="number" step="0.01" min={0} value={f.cost_per_1m_out} onChange={(e) => set("cost_per_1m_out", +e.target.value)} /></Field>
        </div>
        <Toggle checked={f.is_active} onChange={(v) => set("is_active", v)} label="Active" />
      </div>
    </Sheet>
  );
}
