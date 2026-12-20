import { basename, type Eligibility } from "../api/client";
import { Chip } from "./ui";

export const REASONS: Record<string, string> = {
  ELIGIBLE: "Eligible",
  FORCED_OVERRIDE: "Forced",
  ALREADY_EXISTS_HE_SRT: "Hebrew .srt exists",
  INVALID_HE_SIDECAR: "Invalid Hebrew sidecar",
  EMBEDDED_HEBREW_PRESENT: "Embedded Hebrew",
  NOT_WANTED_IN_BAZARR: "Not wanted in Bazarr",
  BAZARR_UNAVAILABLE: "Bazarr unreachable",
  UNMONITORED_OR_MISSING: "Unmonitored / missing",
  NO_SOURCE_SUBS: "No source subs",
  PROBE_ERROR: "Probe failed",
};

export default function EligibilityTable({ rows, onOverride, onQueue, onOpenJob }: {
  rows: Eligibility[];
  onOverride: (row: Eligibility, v: boolean) => void;
  onQueue: (row: Eligibility) => void;
  onOpenJob: (jobId: number) => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      {rows.map((r) => (
        <div key={r.id} className="bg-s1 rounded-2xl px-4 py-3 flex flex-col md:flex-row md:items-center gap-3">
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-medium truncate">{r.title}</span>
              <Chip value={r.decision} />
              <span className="text-xs text-mute">{REASONS[r.reason_code] ?? r.reason_code}</span>
              {r.embedded_he_subs && <Chip value="emb" label="embedded he" />}
            </div>
            <div className="text-xs text-mute truncate mt-1" title={r.source_sub_path ?? ""}>
              {r.source_sub_path ? `source: ${basename(r.source_sub_path)}` : r.file_path ? basename(r.file_path) : "no file"}
              {r.external_id && <span className="ml-2 opacity-70">{r.external_id}</span>}
            </div>
          </div>
          <div className="flex gap-2 shrink-0">
            {r.job_id ? (
              <button onClick={() => onOpenJob(r.job_id!)} className="min-h-[60px] px-4 rounded-2xl bg-s2 hover:bg-s3 text-sm">Job #{r.job_id}</button>
            ) : r.decision !== "translate" && r.source_sub_path ? (
              <button onClick={() => onQueue(r)} className="min-h-[60px] px-4 rounded-2xl bg-s2 hover:bg-s3 text-sm">Translate now</button>
            ) : null}
            <button onClick={() => onOverride(r, !r.force_override)} aria-pressed={r.force_override}
              className={`min-h-[60px] px-4 rounded-2xl text-sm ${r.force_override ? "bg-warn/20 text-warn" : "bg-s2 hover:bg-s3 text-mute"}`}>
              {r.force_override ? "Forced" : "Force"}
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
