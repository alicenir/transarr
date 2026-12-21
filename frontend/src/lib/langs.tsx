import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useApi, type Lang } from "./api";

const Ctx = createContext<{ list: Lang[]; name: (c: string | null) => string }>({ list: [], name: (c) => c ?? "Unknown" });
export function LangProvider({ children }: { children: ReactNode }) {
  const { data } = useApi<Lang[]>("/languages");
  const value = useMemo(() => {
    const m = new Map((data ?? []).map((l) => [l.code, l.name]));
    return { list: data ?? [], name: (c: string | null) => (c ? (m.get(c) ?? c.toUpperCase()) : "Unknown") };
  }, [data]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
export const useLangs = () => useContext(Ctx);
