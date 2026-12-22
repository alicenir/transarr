# TransArr

Self-hosted subtitle translation for your Radarr and Sonarr library. It shows which movies and
episodes lack a subtitle in your language and translates them with the AI service you choose.
Any target language works. Hebrew and other right-to-left languages get special care.

![Version 3](https://img.shields.io/badge/version-3.0.0-8ab4ff)

## What it does

- **Your library is the app.** Movies and TV shows from Radarr and Sonarr, each with the subtitles it
  has, including tracks inside the video file.
- **Translate one or all.** Pick titles or take everything that's missing. You see the cost and time
  first, can set a spending limit, and can try one title before the rest.
- **It knows the story.** English hides who speaks to whom. TransArr can read the whole film first, note
  who everyone is, and use it in every line. You can correct what it learned.
- **Checked line by line.** Lines that come back empty, in the wrong language or badly out of
  proportion are retried, then sent to a fallback service, then flagged for you. English is never
  left in silently.
- **Right-to-left done properly.** Punctuation, numbers and English names stay in place. A one-minute
  test clip shows how your TV and phone behave, and files are written to suit them. Older Hebrew
  encodings (Windows-1255) are read correctly.
- **Quick to check.** Only lines that could really be wrong are listed, over a still from the scene, with
  one-tap fixes such as "shorter" or "said to a woman". Mark the rest as checked in one go.
- **Live progress.** Watch lines arrive, and resume after a restart without paying twice.
- **Timing check.** Compares the subtitle with the sound of the video before anything is paid for, and
  corrects lines that come too early or too late. Uses no AI.
- **Plex and Jellyfin.** Told to look at the title again after a subtitle is written, so it shows up right away.
- **Telegram and Discord.** A message with the poster when a title is ready: lines, lines to check, cost,
  model, time, timing and a sample line, with a button back to TransArr. Also failures, problems that
  need you, and one summary per bulk translation.
- **Credit line, if you want it.** "Translated by TransArr with Claude Haiku 5.5" at the start of each movie
  and episode, in the subtitle's language.
- **Tasks and log.** Sync movies and shows, clean up after deleted titles, and see what failed in plain
  words with a button that fixes it.
- **Automatic if you want it.** Schedules, webhooks, a waiting period so Bazarr can find a human-made
  subtitle first, and a cap per run. It's off by default.
- **Services:** OpenAI, Anthropic, Google Gemini, DeepSeek, Mistral, xAI, and anything
  OpenAI-compatible such as Ollama, LM Studio or OpenRouter.

## Install

The full guide, from installing to every setting and what to do when something goes wrong, is
[docs/USER-GUIDE.md](docs/USER-GUIDE.md).

```yaml
services:
  transarr:
    build: https://github.com/alicenir/transarr.git
    container_name: transarr
    restart: unless-stopped
    ports: ["8787:8787"]
    environment:
      - TZ=Asia/Jerusalem
    volumes:
      - ./config:/config
      - /path/to/your/media:/media
```

Run `docker compose up -d`, open `http://your-server:8787` and follow the setup. You need the
address and API key of Radarr and/or Sonarr, and a key for a translation service (or a local model).

`/media` has to contain the files that Radarr and Sonarr manage. If they use different folder names,
setup detects the mapping by comparing real files.

## Security

- API keys are encrypted in the database, never sent back to the browser, and removed from logs.
- The encryption key is `TRANSARR_SECRET_KEY`, or a generated file at `/config/.secret_key`. Back it
  up together with the database.
- Login is optional. Turn it on in Settings, Security if others can reach the address, and don't
  expose the port to the internet without a reverse proxy with HTTPS.

## Development

How to use it: [docs/USER-GUIDE.md](docs/USER-GUIDE.md). See [CLAUDE.md](CLAUDE.md) for the architecture and commands, and [docs/DESIGN.md](docs/DESIGN.md)
for why it works the way it does.
