import type { Level, ScopeBody } from "./api";
import { navigate } from "./router";

/** What the user picked to translate, handed from the library to the Translate page. Survives a reload. */
const KEY = "transarr.scope";
export function translate(scope: ScopeBody) {
  sessionStorage.setItem(KEY, JSON.stringify(scope));
  navigate("/translate");
}
export function pickedScope(): ScopeBody | null {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? "null");
  } catch {
    return null;
  }
}

export const LEVELS: { value: Level; title: string; text: string }[] = [
  { value: "quick", title: "Quick", text: "The lines just before and after. Fast and cheap." },
  { value: "scene", title: "Scene", text: "The whole conversation, plus names from the show." },
  { value: "full", title: "Full story", text: "Reads the whole film first and notes who everyone is." },
];
