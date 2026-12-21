# TransArr

Self-hosted subtitle translation for your Radarr and Sonarr library. It shows which movies and
episodes lack a subtitle in your language and translates one with the AI service you choose.
Any target language works. Hebrew and other right-to-left languages get special care.

![Status: v2](https://img.shields.io/badge/version-2.0.0-f5d547)

## What it does

- **Your library is the app.** Movies and TV shows from Radarr and Sonarr, each with the subtitles it
  has, including tracks inside the video file. Filter to what's missing and translate with one click.
- **Checked line by line.** Lines that come back empty, in the wrong language or badly out of
  proportion are retried, then sent to a fallback service, then flagged for you. English is never
  left in silently.
- **Right-to-left done properly.** Punctuation, numbers and English names stay in place, lines are
  balanced, and older Hebrew encodings (Windows-1255) are read correctly.
- **Live progress.** Watch lines arrive, fix one in place, resume after a restart without paying twice.
- **Automatic if you want it.** Schedules, webhooks, a waiting period so Bazarr can find a human-made
  subtitle first, and a cap per run. It's off by default.
- **Services:** OpenAI, Anthropic, Google Gemini, DeepSeek, Mistral, xAI, and anything
  OpenAI-compatible such as Ollama, LM Studio or OpenRouter.

## Install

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

See [CLAUDE.md](CLAUDE.md) for the architecture and commands, and [docs/DESIGN.md](docs/DESIGN.md)
for why it works the way it does.
