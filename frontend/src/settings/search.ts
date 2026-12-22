/** Every setting by the words people use for it, so the search box can find the right section. */
export const SEARCH: [section: string, label: string, words?: string][] = [
  ["general", "Translate from", "source language english original"],
  ["general", "Translate to", "target language hebrew"],
  ["general", "Only need one of these", "first target"],
  ["general", "Theme", "dim dark black colours colors look oled appearance"],
  ["connections", "Radarr", "movies arr"],
  ["connections", "Sonarr", "shows series episodes arr"],
  ["connections", "Bazarr", "downloaded subtitles"],
  ["connections", "Plex", "player rescan media server"],
  ["connections", "Overseerr", "jellyseerr requests"],
  ["connections", "Jellyfin", "player rescan media server emby"],
  ["connections", "Path mapping", "folder docker volume"],
  ["connections", "Webhooks for new downloads", "radarr sonarr react"],
  ["connections", "Include new titles in automatic translation", "default"],
  ["services", "AI services", "model provider key anthropic claude openai gpt gemini openrouter ollama"],
  ["services", "Prices", "cost tokens money"],
  ["services", "Half price, slower", "batch api cheaper discount 50 wait 24 hours"],
  ["services", "Compare services", "compare models side by side scene which model best"],
  ["services", "Requests per minute", "rate limit"],
  ["output", "Also translate lines spoken in a third language", "forced foreign signs"],
  ["output", "Both languages in one file", "dual two bilingual learning original english"],
  ["output", "Format", "srt ass"],
  ["output", "Right-to-left mode", "rtl punctuation hebrew arabic"],
  ["output", "Lines on screen", "max lines"],
  ["output", "Longest line, in characters", "length"],
  ["output", "Extra tag in the file name", "file name"],
  ["output", "Say who translated it", "credit"],
  ["output", "Add a UTF-8 marker (BOM)", "encoding"],
  ["output", "Sound descriptions", "sdh hearing impaired hi"],
  ["output", "Check the timing first", "sync audio sound offset"],
  ["output", "Use subtitles inside the video file", "embedded tracks"],
  ["automation", "Translate automatically", "automatic schedule"],
  ["automation", "Translations per run, at most", "cap limit"],
  ["automation", "Wait for downloaded subtitles first", "delay hours bazarr"],
  ["automation", "Watching next first", "plex on deck jellyfin next up overseerr jellyseerr requests priority continue watching"],
  ["automation", "When a person's subtitle turns up later", "human bazarr downloaded replace keep both"],
  ["automation", "When a video is replaced", "upgrade timing sync new copy release"],
  ["automation", "Monthly budget", "money cost spend limit dollars warning"],
  ["automation", "Check for missing subtitles", "schedule cron"],
  ["automation", "Context", "how much to read first story"],
  ["notifications", "Telegram", "message bot"],
  ["notifications", "Discord", "message webhook"],
  ["notifications", "What to send", "ready failed bulk"],
  ["quality", "Learned from your edits", "learn suggest corrections names terms glossary"],
  ["quality", "Instructions for the translator", "prompt custom"],
  ["quality", "Names and terms", "glossary"],
  ["quality", "Proofread after translating", "review"],
  ["quality", "Lines per request", "batch size"],
  ["quality", "Retries", "fallback"],
  ["security", "Ask for a username and password", "login auth password"],
  ["security", "API key", "token webhook"],
  ["system", "Version and health", "about update"],
  ["system", "Backups", "backup restore export import save copy"],
];

export function searchSettings(query: string) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return SEARCH.filter(([, label, extra]) => {
    const hay = `${label} ${extra ?? ""}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}
