import { useEffect, useState } from "react";
import { api, type ArrInput, type ArrInstance } from "../api/client";
import { Button, Field, Sheet, Toggle, inputCls, useToast } from "./ui";

const blank: ArrInput = {
  name: "", kind: "radarr", base_url: "http://radarr:7878", path_from: "", path_to: "/media/movies", enabled: true,
  sync_interval_minutes: 360, respect_monitored: true, require_bazarr_wanted: false, allow_embedded_he: false, api_key: "",
};
const DEFAULT_URL = { radarr: "http://radarr:7878", sonarr: "http://sonarr:8989", bazarr: "http://bazarr:6767" };

export default function ArrModal({ open, inst, onClose, onSaved }: { open: boolean; inst: ArrInstance | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<ArrInput>(blank);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => { if (open) setF(inst ? { ...inst, api_key: "" } : blank); }, [open, inst]);
  const set = <K extends keyof ArrInput>(k: K, v: ArrInput[K]) => setF((x) => ({ ...x, [k]: v }));

  const submit = async () => {
    setBusy(true);
    try {
      const body: Partial<ArrInput> = { ...f, name: f.name || f.kind[0].toUpperCase() + f.kind.slice(1) };
      if (inst && !f.api_key) delete body.api_key;
      if (inst) { delete body.kind; await api.updateArr(inst.id, body); } else await api.createArr(body as ArrInput);
      toast(inst ? "Instance updated" : "Instance added");
      onSaved();
      onClose();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  return (
    <Sheet open={open} onClose={onClose} title={inst ? `Edit ${inst.name}` : "Add Radarr / Sonarr / Bazarr"}
      footer={<><Button kind="quiet" onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} onClick={submit} disabled={!f.base_url}>Save</Button></>}>
      <div className="flex flex-col gap-5">
        {!inst && (
          <div className="grid grid-cols-3 gap-2">
            {(["radarr", "sonarr", "bazarr"] as const).map((k) => (
              <button key={k} type="button" onClick={() => setF((x) => ({ ...x, kind: k, base_url: DEFAULT_URL[k], path_to: k === "sonarr" ? "/media/tv" : k === "radarr" ? "/media/movies" : "" }))}
                className={`min-h-[64px] rounded-2xl capitalize ${f.kind === k ? "bg-white text-black font-semibold" : "bg-s2 hover:bg-s3"}`}>{k}</button>
            ))}
          </div>
        )}
        <Field label="Name"><input className={inputCls} value={f.name} placeholder={f.kind} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label="URL"><input className={inputCls} value={f.base_url} onChange={(e) => set("base_url", e.target.value)} /></Field>
        <Field label="API key" hint={inst?.has_api_key ? `Stored (${inst.api_key_masked}). Leave empty to keep it.` : "Settings → General → API Key. Encrypted at rest."}>
          <input className={inputCls} type="password" autoComplete="off" value={f.api_key ?? ""} onChange={(e) => set("api_key", e.target.value)} />
        </Field>
        {f.kind !== "bazarr" && (
          <>
            <div className="grid md:grid-cols-2 gap-3">
              <Field label={`Path in ${f.kind}`} hint="e.g. /movies"><input className={inputCls} value={f.path_from ?? ""} onChange={(e) => set("path_from", e.target.value)} /></Field>
              <Field label="Path in IvritSub" hint="e.g. /media/movies"><input className={inputCls} value={f.path_to ?? ""} onChange={(e) => set("path_to", e.target.value)} /></Field>
            </div>
            <Field label="Sync every (minutes)"><input className={inputCls} type="number" min={5} value={f.sync_interval_minutes} onChange={(e) => set("sync_interval_minutes", +e.target.value)} /></Field>
            <Toggle checked={f.respect_monitored} onChange={(v) => set("respect_monitored", v)} label="Only monitored items" />
            <Toggle checked={f.require_bazarr_wanted} onChange={(v) => set("require_bazarr_wanted", v)} label="Require Bazarr 'wanted' for Hebrew" hint="Skip items Bazarr isn't looking for" />
            <Toggle checked={f.allow_embedded_he} onChange={(v) => set("allow_embedded_he", v)} label="Translate even if embedded Hebrew exists" />
          </>
        )}
        <Toggle checked={f.enabled} onChange={(v) => set("enabled", v)} label="Enabled" />
      </div>
    </Sheet>
  );
}
