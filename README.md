# TransArr

<img src="docs/logo.jpg" alt="TransArr, AI-powered media translation" width="320">

Self-hosted subtitle translation for your movies and shows, with Radarr and Sonarr or straight from a folder. It shows which movies and
episodes lack a subtitle in your language and translates them with the AI service you choose.
Any target language works. Hebrew and other right-to-left languages get special care.

**[See the website](https://alicenir.github.io/transarr/)** · [User guide](docs/USER-GUIDE.md) · [Release notes](CHANGELOG.md)

![Version 4](https://img.shields.io/badge/version-4.0.2-8ab4ff)

## What it does

- **Your library is the app.** Movies and TV shows from Radarr and Sonarr, each with the subtitles it
  has, including tracks inside the video file.
- **Or just a folder.** No Radarr or Sonarr? Pick a folder, also on a NAS share. TransArr reads the titles from the file
  names, shows what it found before it adds anything, and looks for new files as often as you like.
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
- **Plex, Jellyfin and Emby.** Told to look at the title again after a subtitle is written, so it shows up right away.
- **Telegram and Discord.** A message with the poster when a title is ready: lines, lines to check, cost,
  model, time, timing and a sample line, with a button back to TransArr. Also failures, problems that
  need you, and one summary per bulk translation.
- **Credit line, if you want it.** "Translated by TransArr with Claude Haiku 5.5" at the start of each movie
  and episode, in the subtitle's language.
- **Stats.** How much of your library has your language, who made each subtitle, what each model
  translated and cost, lines that needed a look, and activity per day, week or month.
- **Knows which model to use.** Names the best quality, the best value and the cheapest of your models, with the
  reason. In a blind test you read the same lines from a few models without their names and pick the best.
- **Watch now (beta).** The first minutes of a title are translated before the rest, so you can start watching while the
  rest follows. By a button, or by itself when something plays in Plex, Jellyfin or Emby. The next episode can be ready
  before you press play.
- **Tasks and log.** Sync movies and shows, clean up after deleted titles, and see what failed in plain
  words with a button that fixes it.
- **Automatic if you want it.** Schedules, webhooks, a waiting period so Bazarr can find a human-made
  subtitle first, and a cap per run. It's off by default.
- **Extras, each behind its own switch:** a monthly budget, scheduled backups, a two-language file,
  lines spoken in a third language, a timing check when a video is replaced, noticing a person's
  subtitle that turns up later, names and terms learned from your corrections, comparing services on
  one scene, translating what's watched next first (Plex, Jellyfin, Emby, Overseerr), half-price batch jobs,
  and subtitles made from the sound for titles that have none.
- **Services:** OpenAI, Anthropic, Google Gemini, DeepSeek, Mistral, xAI, and anything
  OpenAI-compatible such as Ollama, LM Studio or OpenRouter.

## Install

```yaml
services:
  transarr:
    image: ghcr.io/alicenir/transarr:latest
    container_name: transarr
    restart: unless-stopped
    ports: ["8787:8787"]
    environment:
      - TZ=Asia/Jerusalem
    volumes:
      - ./config:/config
      - /path/to/your/media:/media
```

Run `docker compose up -d`, open `http://your-server:8787` and follow the quick start (every step can be skipped). You need the
address and API key of Radarr and/or Sonarr, or a folder with your videos, and a key for a translation service (or a local model).

**With Portainer:** Stacks, Add stack, Repository. URL `https://github.com/alicenir/transarr`, reference
`refs/heads/main`, compose path `docker-compose.yml`. Under Environment variables set `MEDIA_PATH` (your
media folder on the NAS) and `CONFIG_PATH` (where TransArr keeps its database), then Deploy. If Radarr and Sonarr
are on a Docker network of their own, use `docker-compose.portainer.yml` instead and set `DOCKER_NETWORK` to its name.

`/media` has to contain your videos. If Radarr and Sonarr use different folder names,
setup detects the mapping by comparing real files.

## How to use it

1. **Connect your library.** On first start, enter the address and API key of Radarr and/or Sonarr
   (Settings, General in each), or choose **A folder**. TransArr reads your movies and shows and finds their subtitles.
2. **Add an AI service.** Pick OpenAI, Anthropic, Gemini, DeepSeek, Mistral, xAI or a local model,
   paste the key and choose a model. Prices are shown next to each model.
3. **Pick your languages.** What to translate to (Hebrew by default) and from (English by default).
4. **Translate.** In the library, tap the circle on a poster to select it, or **Translate all** for
   everything that's missing. You see the cost and time first, can set a spending limit, and can try
   one title before the rest.
5. **Check.** Titles with lines worth a look show "12 lines to check". Open one, fix a line with a tap
   (*Shorter*, *Said to a woman* …) or **Mark all as checked**. On a computer, J/K and N/P move between
   lines and A approves.
6. **Right-to-left screens.** On the language tab (for example **Hebrew**), play the one-minute test
   clip on each TV or phone and tap what you see. Files are then written to suit every player.
7. **Optional:**
   - **Automation** (Settings): translates new titles on its own, after waiting for Bazarr.
   - **Plex, Jellyfin or Emby** (Settings, Connections): shows a new subtitle right away.
   - **Telegram or Discord** (Settings, Notifications): a message with the poster when a title is ready.

Files are saved next to the video as `Movie.he.srt`, or `Movie.he.hi.srt` when translated from a subtitle
for the hard of hearing with the sound descriptions kept. A title with either one is never translated
again on its own, and an existing file is never replaced without your OK.

**Updating:** in Portainer, open the stack and press **Pull and redeploy** with
**Re-pull image** switched on. With Compose, run `docker compose pull` and `docker compose up -d`. TransArr
tells you when a new version is out. With Portainer you can also set up an
**Update now** button inside TransArr ([how](docs/USER-GUIDE.md#15-updating-backups-and-moving)). What changed is in the
[release notes](CHANGELOG.md). Back up the config folder: `transarr.db` and
`.secret_key` belong together.

### Full guide

[docs/USER-GUIDE.md](docs/USER-GUIDE.md) covers everything in detail. The same guide is in the app, under **Guide** in the menu:
[what you need](docs/USER-GUIDE.md#1-what-you-need) ·
[install](docs/USER-GUIDE.md#2-install) ·
[quick start](docs/USER-GUIDE.md#3-quick-start) ·
[the library](docs/USER-GUIDE.md#4-the-library) ·
[a movie or show](docs/USER-GUIDE.md#5-a-movie-or-show) ·
[translating many titles](docs/USER-GUIDE.md#6-translating-many-titles-at-once) ·
[the queue](docs/USER-GUIDE.md#7-the-queue) ·
[checking lines](docs/USER-GUIDE.md#8-checking-lines) ·
[timing](docs/USER-GUIDE.md#9-timing-against-the-sound) ·
[right-to-left screens](docs/USER-GUIDE.md#10-right-to-left-screens) ·
[tasks and the log](docs/USER-GUIDE.md#11-tasks-and-the-log) ·
[every setting](docs/USER-GUIDE.md#12-settings-section-by-section) ·
[file names](docs/USER-GUIDE.md#13-file-names) ·
[costs](docs/USER-GUIDE.md#14-costs-and-what-transarr-never-does) ·
[updating and backups](docs/USER-GUIDE.md#15-updating-backups-and-moving) ·
[API and webhooks](docs/USER-GUIDE.md#16-other-apps-api-key-webhooks-health) ·
[troubleshooting](docs/USER-GUIDE.md#17-troubleshooting) ·
[extras you can switch on](docs/USER-GUIDE.md#18-extras-you-can-switch-on)

## Security

- API keys are encrypted in the database, never sent back to the browser, and removed from logs.
- The encryption key is `TRANSARR_SECRET_KEY`, or a generated file at `/config/.secret_key`. Back it
  up together with the database.
- Login is optional. Turn it on in Settings, Sign-in and access if others can reach the address, and don't
  expose the port to the internet without a reverse proxy with HTTPS.

## Credits

Posters for media folders can come from [TMDB](https://www.themoviedb.org). This product uses the TMDB API but is not
endorsed or certified by TMDB.

## Development

See [CLAUDE.md](CLAUDE.md) for the architecture and commands, and [docs/DESIGN.md](docs/DESIGN.md)
for why it works the way it does.

## License

[MIT](LICENSE.md): anyone may use, change and share it, as long as the license text stays with it. There is no warranty.
