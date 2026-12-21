import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";
import { useApi, type Lang, type Status } from "./api";

interface Langs { list: Lang[]; name: (c: string | null) => string; isRtl: (c: string | null) => boolean }
const Ctx = createContext<Langs>({ list: [], name: (c) => c ?? "Unknown", isRtl: () => false });
export function LangProvider({ children }: { children: ReactNode }) {
  const { data } = useApi<Lang[]>("/languages");
  const value = useMemo(() => {
    const m = new Map((data ?? []).map((l) => [l.code, l]));
    return {
      list: data ?? [],
      name: (c: string | null) => (c ? (m.get(c)?.name ?? c.toUpperCase()) : "Unknown"),
      isRtl: (c: string | null) => !!c && !!m.get(c)?.rtl,
    };
  }, [data]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
export const useLangs = () => useContext(Ctx);

/** The language(s) being translated to. `wanted` reads well in "64 titles need …". */
interface Target { codes: string[]; code: string; name: string; wanted: string; rtl: boolean; rtlName: string; firstRtl: boolean; status: Status | null; reload: () => Promise<void> }
const TargetCtx = createContext<Target | null>(null);
export function TargetProvider({ children }: { children: ReactNode }) {
  const { data: status, reload } = useApi<Status>("/status");
  const { name, isRtl } = useLangs();
  useEffect(() => {
    const f = () => void reload();
    window.addEventListener("transarr:settings", f);
    return () => window.removeEventListener("transarr:settings", f);
  }, [reload]);
  const value = useMemo(() => {
    const codes = status?.target_languages ?? ["he"];
    const rtl = codes.find(isRtl);
    return {
      codes, code: codes[0], name: name(codes[0]), wanted: codes.length > 1 ? "subtitles" : name(codes[0]),
      rtl: !!rtl, rtlName: rtl ? name(rtl) : "", firstRtl: isRtl(codes[0]), status, reload,
    };
  }, [status, name, isRtl, reload]);
  return <TargetCtx.Provider value={value}>{children}</TargetCtx.Provider>;
}
export const useTarget = () => useContext(TargetCtx)!;
