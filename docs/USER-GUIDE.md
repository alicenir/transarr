# TransArr user guide

What TransArr does, how to install it and set it up, and how to use it day to day. The same guide is in
TransArr itself, under **Guide** in the menu. For why it works the way it does, see [DESIGN.md](DESIGN.md).

**Contents**

[What TransArr does](#what-transarr-does)

1. [What you need](#1-what-you-need)
2. [Install](#2-install)
3. [Quick start](#3-quick-start)
4. [The library](#4-the-library)
5. [A movie or show](#5-a-movie-or-show)
6. [Translating many titles at once](#6-translating-many-titles-at-once)
7. [The queue](#7-the-queue)
8. [Checking lines](#8-checking-lines)
9. [Timing against the sound](#9-timing-against-the-sound)
10. [Right-to-left screens](#10-right-to-left-screens)
11. [Tasks and the log](#11-tasks-and-the-log)
12. [Settings, section by section](#12-settings-section-by-section)
13. [File names](#13-file-names)
14. [Costs, and what TransArr never does](#14-costs-and-what-transarr-never-does)
15. [Updating, backups and moving](#15-updating-backups-and-moving)
16. [Other apps: API key, webhooks, health](#16-other-apps-api-key-webhooks-health)
17. [Troubleshooting](#17-troubleshooting)
18. [Extras you can switch on](#18-extras-you-can-switch-on)

---

## What TransArr does

TransArr finds the movies and episodes in your library that have no subtitle in your language, and translates
one for them with the AI service you choose. It runs on your own computer or NAS, with Radarr and Sonarr or on its own.
Any language works. Hebrew is the default, and right-to-left languages get special care.

### How it works

1. **It reads your library.** Radarr and Sonarr tell it which movies and shows you have, or it reads them from your
   folders ([Media folders](#media-folders)). It then looks at the subtitles each one has, also those inside the video file.
2. **It shows what's missing.** The library says which titles need your language.
3. **You pick, or it picks.** Translate one title, a season or everything that's missing. Or switch on
   automatic translation.
4. **It translates.** It takes a subtitle in another language, checks that its timing fits the video, reads the
   story if you want that, and sends the lines to your AI service. The timing and the order of the lines stay.
5. **It checks every line.** A line that comes back empty, in the wrong language or far too long is asked for
   again, then sent to another service if you have one, and otherwise marked for you.
6. **It saves the subtitle next to the video,** for example `Movie.he.srt`, and tells Plex, Jellyfin, Emby and Bazarr.

### What you can do with it

- **See the cost first.** Before many titles are translated you see the price and the time, and can set a limit.
  See [Translating many titles at once](#6-translating-many-titles-at-once).
- **Get he and she right.** English doesn't say who is spoken to. TransArr can read the whole film first and note
  who everyone is. See [A movie or show](#5-a-movie-or-show).
- **Check only what matters.** Lines that could be wrong are listed over a picture from the scene, with fixes of
  one tap. See [Checking lines](#8-checking-lines).
- **Fix subtitles you already have.** Correct the timing or the direction of the text, also in files that TransArr
  didn't make. This is free. See [Timing against the sound](#9-timing-against-the-sound).
- **Let it work by itself.** New titles are translated on a schedule, after a wait in which Bazarr can find a
  subtitle made by a person. See [Automation](#automation).
- **Hear about it.** Telegram or Discord tells you when a title is ready or something needs you. See
  [Notifications](#notifications).
- **Know which AI to use.** TransArr recommends a model and says why, and a blind test shows which one sounds best to
  you. See [Which model to use](#which-model-to-use).
- **Start watching sooner (beta).** The first minutes of a title are translated before the rest, so you can press play
  while the rest follows. See [Watch now (beta)](#watch-now-beta).
- **Follow the numbers.** Stats shows your library, your spending and each AI model. See [Stats](#stats).

### What it doesn't do

- It doesn't download movies, shows or subtitles. Radarr, Sonarr and Bazarr do that.
- It never changes your videos.
- It doesn't replace a subtitle on its own. That takes your click, or an extra that you switched on.
- It isn't free to translate, unless you use a model on your own computer. You pay your AI service directly, and
  TransArr adds nothing. See [Costs](#14-costs-and-what-transarr-never-does).

### Words you will meet

| Word | Meaning |
|---|---|
| Source | The subtitle that is translated from, for example the English one. |
| Sound descriptions, SDH | Lines for people who don't hear well, such as [door slams] or the name of who speaks. |
| To check | Lines that might be wrong. The subtitle is saved and works; these are worth a look. |
| Context level | How much TransArr reads before it translates: Quick, Scene or Full story. |
| Batch | Many titles translated in one go, with one estimate and one limit. |
| Fallback service | A second AI service, used for lines the first one gets wrong. |
| Direction marks | Invisible signs that keep full stops and English names in the right place in Hebrew. |
| Path mapping | How TransArr finds a file that Radarr or Sonarr know under another folder name. |

## 1. What you need

- **Docker** on the computer or NAS that will run TransArr (Docker Compose, Portainer or Dockge).
- **A way to find your movies and shows.** Either **Radarr and/or Sonarr**: you need each one's address (for example
  `http://192.168.1.10:7878`) and API key (in Radarr or Sonarr: Settings, General). Or just **a folder** with your
  videos, which TransArr reads itself. You can use both.
- **Your media folder**, mounted into TransArr, so it can read subtitles and write new ones next to
  the videos.
- **An AI service** that translates: an API key for OpenAI, Anthropic, Google Gemini, DeepSeek,
  Mistral or xAI, or a local model through anything OpenAI-compatible (Ollama, LM Studio,
  OpenRouter).
- Optional: **Bazarr**, **Plex** or **Jellyfin** or **Emby**, and **Telegram** or **Discord** for messages.

## 2. Install

### With Docker Compose

1. Get the project: `git clone https://github.com/alicenir/transarr.git` and open the folder.
2. Copy `.env.example` to `.env` and fill it in (see the table below). At least set `MEDIA_PATH`.
3. Run `docker compose up -d --build`.
4. Open `http://your-server:8787`.

### With Portainer (from GitHub)

1. **Stacks**, **Add stack**, choose **Repository**.
2. Repository URL `https://github.com/alicenir/transarr`, reference `refs/heads/main`, compose path
   `docker-compose.yml`.
3. Under **Environment variables** add at least `MEDIA_PATH` and `CONFIG_PATH` (see below).
4. **Deploy the stack**, then open `http://your-nas:8787`.

### Settings that must exist before it starts

Everything else is set in the web page. These go in `.env` or in Portainer's environment variables:

| Name | What it is | Default |
|---|---|---|
| `MEDIA_PATH` | The folder on the host with your movies and shows. If you use Radarr and Sonarr, it must contain the files they manage. Mounted as `/media`. | `./media` |
| `CONFIG_PATH` | Where TransArr keeps its database and encryption key. Mounted as `/config`. | `./config` |
| `TZ` | Your time zone, for schedules, for example `Asia/Jerusalem`. | `Asia/Jerusalem` |
| `TRANSARR_SECRET_KEY` | The key that encrypts your API keys. Leave empty and one is made in `/config/.secret_key`. | empty |
| `TRANSARR_WORKER_CONCURRENCY` | How many titles are translated at the same time. | `2` |
| `TRANSARR_LOG_LEVEL` | How much goes into the container log: `INFO` or `DEBUG`. | `INFO` |

TransArr listens on port **8787**. To reach Ollama or LM Studio on the same machine, use
`http://host.docker.internal:11434/v1` as the service address.

### From a phone or another computer

Open `http://<the server's address>:8787` from any device on your network. On an iPhone you can add it
to the Home Screen from Safari's share menu. If anyone else can reach that address, turn on the login
(see [Sign-in and access](#sign-in-and-access)). Don't open the port to the internet without a reverse proxy with HTTPS.

## 3. Quick start

The first time you open TransArr, a quick start takes you through five steps:

![The first step of the quick start, with Radarr connected](guide/quick-start.webp)

1. **Your library.** Choose where your movies and shows are: **Radarr and Sonarr**, or **A folder**. For a folder, see
   [Media folders](#media-folders). For Radarr and Sonarr, enter the address and API key of one or both and press **Connect**. If you opened TransArr
   by the server's number, such as `http://192.168.1.10:8787`, the usual addresses are filled in. **Open that page** takes
   you to the page with the key. TransArr checks both before saving, and then checks that it can find your videos. If
   Radarr and Sonarr use other folder names than TransArr (for example `/data/movies` and `/media/movies`), it finds
   the match by comparing real files and saves it. The same step shows how to add
   [the webhook](#the-webhook-step-by-step), which is optional.
2. **Other apps.** Bazarr, Overseerr or Jellyseerr, Plex, Jellyfin or Emby. All optional.
3. **AI service.** Choose a provider, paste the key and choose a model. **Get a key** opens the provider's page. TransArr
   translates two short lines as a test and says what to do if the key is refused. The list shows prices per million
   tokens; larger models cost more and usually translate better. Later, [Which model to use](#which-model-to-use)
   recommends one.
4. **Languages.** What to translate to (Hebrew by default) and what to translate from (English by default).
5. **Login.** Optional, recommended if others can reach the address.

The last page shows what is set up, what is still missing, and what you can do next.

- **Skipping:** *Skip this step* goes on without it, and *Skip setup* at the top goes straight to the library.
- **Coming back:** *Settings, Quick start* opens it again, with everything you filled in. Without an AI service, the
  library also shows a button to choose one.
- **Your library is read in the background** from the moment you leave the first step. It takes a few minutes the first
  time, because every title is checked for subtitles.
- **Moving from another server?** Skip the setup and restore your backup (see
  [Updating, backups and moving](#15-updating-backups-and-moving)).

## 4. The library

The home page. The title says where you stand, for example "37 titles need Hebrew".

![The library, with the titles that need a subtitle and those that are ready](guide/library.webp)

- **All, Movies, TV:** what the page is about. The title, the numbers, **Select all missing** and **Translate all**
  follow it: with **TV** chosen, only episodes are counted and translated. Your choice is remembered.
- **Filters:** Any status, Needs (your language), To check, Ready. On a phone the first two are called Any and Missing.
- **Search and order:** A to Z or newest first. On a phone, the order is the small button beside the search.
- **Posters or list:** beside the search. The list shows one row per title with its
  status, handy for big libraries. Your choice is remembered.
- **What's under each poster:**

  | Text | Meaning |
  |---|---|
  | Needs Hebrew / 3 episodes need Hebrew | No subtitle in your language yet. |
  | In the queue / Translating, 40% | Being translated now, or waiting its turn. |
  | 12 lines to check | Done, but some lines are worth a look (see [Checking lines](#8-checking-lines)). |
  | Hebrew ready | Done (named after your language). |
  | No subtitle to translate | No subtitle in a language you translate from. |
  | Labelled Hebrew, but isn't | A file is named as Hebrew but written in another language. |
  | Video not found | TransArr can't see the file. With Radarr or Sonarr, check path mapping. With a media folder, check that the disk or NAS is on. |
  | Left out | Excluded from automatic translation. |

- **Opening a title:** tap the poster or the name.
- **Choosing titles to translate:** tap the round circle in the poster's corner (or at the start of a
  row in the list). A bar appears at the bottom with the number of lines, the estimated cost and time,
  and **Translate**. **Select all missing** picks everything that needs your language,
  in what you chose: All, Movies or TV.
- **Translate all** starts the bulk page for everything that's missing in what you chose: All, Movies or TV (see [Translating many titles at once](#6-translating-many-titles-at-once)).
- Search, filters and order are kept in the address. Going back from a title returns you to the same
  spot.

## 5. A movie or show

The page of one title.

![The page of a show, with the subtitles of every episode](guide/title.webp)

- **Subtitles:** every subtitle the title has, as badges. A green badge such as `HE ✓` means your
  language is there. Source badges (`EN`, `EN · SDH`) are buttons: tap one to translate from that
  subtitle. Picture-based subtitles (PGS, VobSub) are grey: they can't be read.
- **Translate:** asks which subtitle to start from, which language to translate to, and what to do
  with sound descriptions such as [door slams]. If a file in that language already exists, you're asked
  before it's replaced.
- **Translate again:** for a title that already has your language, on the movie's page and on each
  episode. Every line is asked for again and paid for again, so you get a new translation, not the
  saved one. You can start from another subtitle, for example one inside the video.
- **Best quality, Best value, Cheapest** (in both windows): the recommended models, each with the reason and the
  price of this title. Tap one to use it for this translation. When the other episodes of a show were translated with
  another model, TransArr says so: staying with it keeps names and tone the same. See
  [Which model to use](#which-model-to-use).
- **AI model** (in both windows): the services from Settings with their models, each with an estimated price for
  this title. Pick a stronger one for a difficult film. It counts for this translation only; your
  settings stay the same, and your other services still step in if it fails.
- **Fix the direction** (in the same window): for Hebrew and Arabic files with full stops or question
  marks on the wrong side. It rewrites the `.srt` file that is there, also one made by a person or
  downloaded by Bazarr. The words and times stay, nothing is translated, and it's free.
- **Delete** (in the same window): removes the translation that is there now, whoever made it, after
  asking. The video and the other subtitles stay. Bazarr or automatic translation may add a new one.
- **Episodes (shows):** grouped by season. Each episode has its badges, a **Translate** button and a
  switch to include or leave it out. **Translate season** does every missing episode of that season,
  and each season has its own switch too.
- **Correct the title** (only for titles from a [media folder](#media-folders)): type the right title and year, or pick
  the right one from TMDB. Your files keep their names.
- **Look again:** reads the title's subtitles again. You rarely need it: opening the page already notices files that were
  added, changed or deleted outside TransArr.
- **Automatic translation:** whether this title is translated on its own when automation is on, and
  how many hours to wait after a file arrives (empty uses the default).
- **The story** (when a title has been read): what the translator knows. Correct it freely; new
  translations follow it.
  - **Who's in it:** each character and whether they're a man or a woman, so "are you ready?" is
    translated to the right form. Correct a mistake here.
  - **Names and words:** a place, nickname or term that should always be translated the same way.
  - **Read it now** (for a show: **Read season 1, episode 1**): the AI reads the subtitles once (about a
    minute) and fills this in. **Read again** after a correction to the subtitle. The Full story level
    does this on its own when it translates.
- **Watch now (beta):** translates the first minutes before the rest, so you can start soon. For a show, choose the
  episode. See [Watch now (beta)](#watch-now-beta).

## 6. Translating many titles at once

You get here from **Translate** in the selection bar or **Translate all** in the library.

![The price and the choices before many titles are translated](guide/many.webp)

1. **What to translate:** the titles, grouped, with lines per title. Titles that don't need it are
   listed with the reason.
2. **How much should it read first?** The context level for this batch only. It doesn't change the
   setting that automation uses.

   | Level | What it reads | When to use it |
   |---|---|---|
   | Quick | The lines just before and after. | Fast and cheapest. Can get he/she wrong. |
   | Scene | The whole conversation, plus names from the show. | A good default. |
   | Full story | Reads the whole film first and notes who everyone is. | Best, costs a little more. |

3. **The estimate:** lines, cost and time, before anything starts. It uses real costs once there are
   finished translations to learn from.
4. **Spending limit:** an amount in dollars, or empty for no limit. The batch pauses when it reaches
   the limit; finished lines are kept.
5. **Try one title first:** translates one title and stops, so you can look at it. Then **Continue
   with the rest**.

Something you start yourself always goes ahead of a batch.

## 7. The queue

Every translation while it runs, with lines appearing live.

![The queue while a movie is being translated](guide/queue.webp)

- **Now:** what is being read, timed or translated, with its progress. Phases you may see: *Reading
  the video* (getting a subtitle out of the video file), *Checking the timing*, *Reading the story*,
  then the percentage translated.
- **Waiting:** what comes next.
- **Batches:** each bulk translation with its progress and cost. **Stop** stops it; lines already done
  are kept and **Continue** picks up where it stopped. When it pauses at your spending limit, raise the
  limit there to go on.
- **To check:** titles with lines worth a look, and **Mark all as checked**.
- **Failed:** what went wrong in plain words, with buttons that say what they do, for example **Correct
  the timing and translate**, **Translate anyway**, **Use another subtitle** or **Add an AI service**. Use
  another subtitle looks in the folder first, so a file you just added is in the list.
- **Clear history:** removes finished, stopped and failed translations from the list. Subtitle files stay
  where they are, Stats keep their numbers, TransArr still knows which files it wrote, and titles with
  lines to check are kept. It asks first.
- If your AI service refuses its key or runs out of credit, translating pauses instead of failing every
  title. Fix the service in Settings, then continue.

A restart of the container never loses work: a running translation resumes and keeps its finished
lines.

## 8. Checking lines

Open a title from **To check** (in the library or the queue). Only lines that could really be wrong
are marked: empty, still in the original language, far too long or short, too fast to read, or a line
the AI itself wasn't sure about.

![Checking a line, with the line shown on the picture](guide/check.webp)

- **The scene:** a still from the video at that moment, with the line drawn on it as a player shows it.
- **The line:** the original above, who speaks to whom if known, and whether it is comfortable to read
  (letters per second).
- **Edit** the text directly, or use a fix: *Shorter*, *More casual*, *Said to a woman*, *Said to a
  man*, *Try again*, and under *More fixes*: *To several women*, *To a group*, *A woman says it*, *A
  man says it*, *More formal*. Fixes cost a single small request.
- **Looks good, next** saves the line (and the subtitle file) and jumps to the next line to check.
- **Mark all as checked** keeps the text of all remaining lines as it is. Use it when the rest look
  fine; going line by line through 200 lines isn't needed.
- **All lines / To check** and the search narrow the list.

**Keys on a computer** (they don't work while you type in the line):

| Key | Does |
|---|---|
| J / K | next / previous line |
| N / P | next / previous line to check |
| A | looks good, next |
| E or Enter | edit the line |
| Esc | stop editing |
| Ctrl + Enter | looks good, next, while editing |
| / | search the lines |

**On a phone** a bar at the bottom steps through the lines to check: arrows, and a time for each line.
The full list is folded away behind **Show all lines**.

**File and details** (at the bottom): where the file was saved, **Download**, **Translate the marked
lines again**, **Start over** (translates everything again and is paid again), and **Delete the
subtitle** (only that file; the video and other subtitles stay).

If something else changed the subtitle file after TransArr wrote it, your edits are kept in TransArr
and the file is left alone until you press **Replace that file**.

## 9. Timing against the sound

A translation keeps the timing of the subtitle it came from. If that subtitle was made for another
release of the film, every line is early or late. So before translating, TransArr checks the timing. It
uses no AI and costs nothing.

**When the video has a subtitle inside in the same language,** its times are the right ones: it was
made with the video. TransArr finds the same words in both and gives every line its exact time. This
also repairs lines that are off by less than a second, lines that drift, and scenes that are missing
or extra. Lines of a scene that isn't in your video are not shown. TransArr has to read the whole video
for it, which takes a few minutes for a big film. Turn it off with **Take exact times from inside the
video** in Settings, Subtitle files, Source subtitles.

**Without one,** or when it has other words, TransArr listens to twelve short moments of the video and
compares them with the lines. That takes up to a minute and is about half a second exact:

- **The lines fit the sound:** it goes ahead.
- **The lines don't fit, but the video has a subtitle track inside in the same language:** TransArr
  uses that track instead, because it always fits. The log says so. (Only when tracks inside the video
  may be used: Settings, Subtitle files, Source subtitles.) The next two points are for videos without one.
- **The lines come about 2 seconds too late** (or early, or drift): it stops before anything is paid
  and offers **Correct the timing and translate** or **Translate as it is**.
- **Made for a different cut:** the first and last parts fit at different places, so a scene is
  missing or extra. **Use another subtitle** is the fix; **Translate anyway** is there too.
- **No clear answer:** it never blocks a translation.

**Correct a subtitle you already have:** open the movie or episode, press **Translate again**, then
**Correct the timing**. For an episode, **Whole season** does all its translated files, one after the
other. Nothing is translated again and every word stays. It also works for files whose history you
cleared, and for files TransArr didn't make. The result is in the window and in the Log, and the old
file can be put back.

For a finished title, the **Timing** box on its check page has **Check the timing**, **Correct the
timing** and **Put the lines back**. Turn the check off in Settings, Subtitle files, Source subtitles.

## 10. Right-to-left screens

Shown in the menu under the name of your language (for example **Hebrew**) when you translate to a right-to-left
language. TVs and phones disagree about where a question mark or an English name goes in a Hebrew
line. This page finds out what your players do.

![The test for right-to-left screens](guide/screens.webp)

1. **Put the clip in my library** places a one-minute clip next to your movies, so your TV finds it.
   You can also download the video and subtitle.
2. **Play it** on your TV, phone or player, and tap the picture that matches what you see.
3. TransArr picks the direction marks that suit that player: the strongest marks, standard marks, no
   marks, or no marks with the punctuation placed by hand. Test every player you use; files are written
   to suit all of them.
4. **Save them again** rewrites subtitles you already have with the new setting.
5. **Remove the clip** when you're done.

**Line layout** shows how long lines are split, using your settings for the longest line and lines on
screen.

## 11. Tasks and the log

**Tasks** shows each job, when it last ran, and **Run now**:

![Tasks, with the last sync of movies and shows](guide/tasks.webp)

- **Sync movies / Sync TV shows:** read the library from Radarr and Sonarr. Their schedule is set here
  (a cron expression: minute, hour, day, month, weekday).
- **Media folders:** looks for new files in the folders you added, every 15 minutes unless you choose another time.
  **Look now** does it at once. With media folders, only the apps you connected are listed beside it.
- **Translate what is missing:** the automation run, when automation is on.
- **Save finished subtitles again:** rewrites every finished subtitle, for example after changing the
  direction marks.
- **Clear old history:** runs at night on its own.

**When a title is deleted** from Radarr, Sonarr or your media folder, it leaves TransArr on the next sync. Choose whether
its translated files are deleted too or listed under *Leftovers* for your OK. Only files TransArr wrote,
unchanged, inside your library, whose video is gone, are ever deleted. If many titles vanish at once
(for example your NAS was offline), cleanup stops and asks first.

**Log** lists what went wrong in plain words, each with what to do and, where possible, a button that
does it (for example *Open AI services*). The same problem repeating updates one entry instead of
adding many. Entries are kept for 30 days. Keys and passwords are never written to the log.

### Stats

**Stats** (on a phone: **More**, then **Stats**) shows how your library and your translations are doing.
Pick a period at the top: 7, 30 or 90 days, a year, or all time.

![Stats of the last 30 days](guide/stats.webp)

- **Your library now:** the share of movies and episodes that have your language, split into written by
  TransArr, downloaded, still needed, and nothing to translate from.
- **Titles, lines, spent and cost per title** for the period, next to the period before it.
- **Translated per day** (per week for a year, per month for all time): titles, lines or cost. Hover a
  bar for its numbers, or press **Table** for every value.
- **Models:** titles, lines and cost per model, the share of lines that needed a look, and the time per
  title.
- **How it went:** lines waiting to be checked, lines you edited, lines reused free from the cache, and
  titles whose timing was corrected.
- **Who started them:** you, a bulk translation, automatic translation or a new download.
- **Subtitles in your library** by language, and the titles translated most recently.

The numbers are kept even after old history is cleared.

## 12. Settings, section by section

Settings save as you change them. On a wide screen the sections stay listed on the left, and the search
box above them finds any setting by name. The **(i)** beside every title explains what that part does and
how to use it: point at it, or press it to keep it open. The sections are **General** (languages and the look),
**Connections**, **AI services**, **Subtitle files**, **Automation**, **Notifications**, **Quality and
glossary**, **Sign-in and access**, and **About and backups**. The [extras](#18-extras-you-can-switch-on)
live in these sections too.

![Settings, with its sections](guide/settings.webp)

### Connections

![Radarr and Sonarr connected in Settings](guide/connections.webp)

- **Radarr, Sonarr:** address and API key; **Test and save** checks them first.
- **Path mapping:** when Radarr and Sonarr see your files under another folder than TransArr does.
  **Detect automatically** compares real files on both sides and proposes the mapping; you can also add
  one by hand ("Folder in Radarr or Sonarr" and "Same folder in TransArr").
- **Media folders:** movies and shows that TransArr reads from your files, without Radarr or Sonarr. See
  [Media folders](#media-folders).
- **Posters** (optional): a free key from The Movie Database (TMDB) for posters, proper titles and episode names in your
  media folders.
- **Bazarr** (optional): told to rescan after TransArr writes a subtitle, so it doesn't download one
  too.
- **Plex** (optional): told to look at that title's folder again, so the new subtitle shows up right
  away. Needs your Plex token: in Plex, open any movie, choose **Get Info**, then **View XML**; the
  token is at the end of the address after `X-Plex-Token=`.
- **Jellyfin** (optional): the same, with an API key from Dashboard, API Keys.
- **Emby** (optional): the same, with an API key from the server's settings. Under **Advanced**, open **Security** or
  **API Keys**, depending on your version. If you connected Emby under Jellyfin before, disconnect it there.
- Test shows the libraries that Plex, Jellyfin or Emby has. No folder mapping is needed for them.
- **React to new downloads** (optional): a webhook lets Radarr and Sonarr tell TransArr about a new file at once,
  instead of at the next sync. See [The webhook, step by step](#the-webhook-step-by-step).
- **New titles:** whether new movies and shows are included in automatic translation.

### Media folders

For movies and shows that don't come from Radarr or Sonarr. TransArr looks through a folder and reads the titles, seasons
and episodes from the names of your files. It never moves, renames or deletes a video.

**Add a folder**

1. Go to Settings, Connections, **Media folders**, and press **Add a folder**. The quick start has the same card.
2. Say what it holds: movies, TV shows or both.
3. Open the folder in the list. You see what TransArr can see: `/media` and other folders you gave the container.
4. Press **Show what's in it**. You see the movies and shows it found. Nothing is added yet.
5. Press **Add this folder**.

**Names that work**

| What | Examples |
|---|---|
| Movies | `Heat (1995)/Heat.1995.1080p.mkv`, `Heat (1995).mkv` |
| Episodes | `Dark (2017)/Season 1/Dark - S01E02.mkv`, `Dark/Season 1/02.mkv`, `Dark 1x02.mkv` |

- **A name that isn't clear** is not guessed. It's listed under the folder. Press **Name it**, type what it is once, and
  TransArr remembers. **Leave this file out** hides files that aren't movies or episodes.
- **A wrong title:** open its page and press **Correct the title**.
- **New files** are found every 15 minutes. Choose another time under **Look for new files**, or *Only when I press Look
  now*. A file that is still being copied or downloaded waits until it has stopped growing.
- **Together with Radarr and Sonarr:** a file they already know isn't added a second time.
- **Bazarr** isn't told about these titles, because it only knows the ones from Radarr and Sonarr.
- **Removing a folder** from the list takes its titles out of TransArr. Your files stay.

**Posters and proper titles.** Under **Posters**, paste a free key from [TMDB](https://www.themoviedb.org/settings/api)
and press **Test and save**. Only the title and year are sent there. Without a key, posters come from Plex, Jellyfin
or Emby if you connected one. Otherwise you see a plain card with the title.

### A share on your NAS

TransArr runs in Docker, so it only sees folders that Docker gives it. A drive letter such as `M:` on your computer
isn't one of them. If your videos are on another computer or NAS, connect its share:

1. Under **Media folders**, press **Connect a share** and type its address, the way you open it in File Explorer:
   `\\nas\movies`.
2. TransArr writes the lines for your compose file. Copy them into the stack in Portainer or into `docker-compose.yml`.
3. Add the two environment variables `SHARE_USER` and `SHARE_PASSWORD` there. TransArr itself never asks for them and
   never sees them in its settings. The account must be allowed to write, because subtitles are saved next to the videos.
4. Deploy the stack again. The share is now in the list when you press **Add a folder**.

If your stack comes from GitHub, Portainer doesn't let you edit its text. Then connect the share on the server that runs
Docker, and set `MEDIA_PATH` to that folder.

### AI services

Add one or more. The first one translates; the next ones are fallbacks used when a line still fails.
Move them up or down to change the order.

![Three AI services, in the order they are used](guide/services.webp)

- **Provider, key and model.** The key is stored encrypted and never shown again.
- **Local models:** choose OpenAI-compatible and set the address, for example
  `http://host.docker.internal:11434/v1` for Ollama.
- **Requests at once / per minute:** limits for providers with rate limits (0 means no limit).
- **Prices per million tokens:** filled in for known models; only used for estimates.
- **Which model to use:** the best quality, the best value and the cheapest of your models, and the blind test. See
  [Which model to use](#which-model-to-use).

### General: languages and look

- **Translate to:** one or more languages. Titles without a subtitle in them are shown as missing.
- **Only need one of these:** automation stops once a title has the first language in the list.
- **Translate from:** in order of preference. The first one a title has is used. Lines in other
  languages inside it are still translated.

### Subtitle files

- **Format:** SRT (plays everywhere) or ASS (with alignment and styling).
- **Extra tag in the file name:** optional, for example `transarr` gives `Movie.he.transarr.srt`.
- **Right-to-left text:** the direction marks, set by the screen test (see [Right-to-left screens](#10-right-to-left-screens)).
- **Say who translated it:** shows "Translated by TransArr" and the model for a few seconds at the start
  of every movie and episode, in the subtitle's language. It never covers dialogue.
- **Add a UTF-8 marker (BOM):** turn on if an older TV shows question marks instead of letters.
- **Longest line** and **lines on screen:** how lines are split.

**Source subtitles:**

- **Sound descriptions** (lines like [door slams] and speaker names): translate them, remove them and
  keep the dialogue, or skip lines that have them.
- **Check the timing first** and **Take exact times from inside the video:** see
  [Timing against the sound](#9-timing-against-the-sound).
- **Prefer subtitles without sound descriptions:** when a title has both `en.srt` and `en.hi.srt`.
- **Use subtitles inside the video file:** when there is no separate file, the text track is
  extracted.
- **Count a translation inside the video as done:** when off, only a separate file such as `he.srt`
  counts.

### Automation

Off by default. When on, TransArr finds included titles that are missing your language and translates
them on its own.

![The switches for automatic translation](guide/automation.webp)

- **Check for missing subtitles:** how often (a schedule).
- **Translations per run, at most:** start small; each translation uses your paid service.
- **Skip titles that aren't monitored** in Radarr or Sonarr.
- **Wait for downloaded subtitles first:** hours to wait after a movie or episode arrives, so Bazarr
  can find a human-made subtitle first. Each title can override this on its own page.
- Automation never replaces a file that is already there, and rotates through the library so every
  title gets its turn.

### Notifications

- **Telegram:** in Telegram, open **@BotFather**, send `/newbot` and copy the token. Send your new bot
  any message (for a group or channel, add the bot and post something). Paste the token, press **Find
  my chat**, pick the chat, then **Turn on and send a test**.
- **Discord:** in the channel's settings choose Integrations, Webhooks, New Webhook, Copy Webhook URL.
  Paste it and press **Turn on and send a test**.
- **What to send:** a title is ready (with the poster, lines, lines to check, cost, model, time,
  timing and which subtitle it came from), a sample line, failures, problems that need you, and one
  summary per bulk translation (plus each title in it, if you want). With Watch now (beta), also when the first part
  is ready, and when the daily limit stopped a title that is playing.
- **Link in the messages:** TransArr's address as your phone reaches it, for the button that opens the
  title. **Use** fills in the address you're on.

The test message uses your latest real translation, so you see exactly what will arrive.

### Quality and glossary

- **How much to read first:** the context level for automation, and the starting point when you
  translate yourself (see the table in [Translating many titles at once](#6-translating-many-titles-at-once)).
- **Instructions for the translator:** added to every request, for example a tone or how to handle
  swearing. For one title only, use its story on the title page.
- **Proofread after translating:** a second pass that improves the wording; roughly doubles the cost.
- **Fine tuning:** lines per request (smaller is more accurate, larger is cheaper), retries for a
  failed line, lines given as context before and after, tries with a fallback service, and how many
  foreign letters a line may contain before it is translated again. The defaults suit most services.
- **Names and terms:** words that are always translated the way you write them, everywhere or in one title.
  TransArr also adds the names it finds when it reads a title's story. Each title has one row with the number
  of its terms: press it to see, add or delete them. **Everywhere** comes first, then the title that got a
  term last. The search finds a title, an original word or its translation.

### Sign-in and access

- **Login:** ask for a username and password. Recommended if anyone else can reach the address.
- **Pictures on the sign-in page:** a large picture of a movie or show from your library behind the sign-in form, another
  one each time. The pictures come from Radarr, Sonarr or TMDB; titles whose poster is from Plex, Jellyfin or Emby have
  none here. Anyone who can open the page sees them, also without signing in, so switch this off if strangers can reach the
  address and shouldn't see what you have.
- **Users:** give others their own username and password, or let them register. See [below](#users).
- **Email:** the mail account that temporary passwords are sent from. See [below](#email).
- **Two-step sign-in (2FA):** after your password, TransArr also asks for six digits from an app on your phone, so a stolen
  password alone isn't enough. See [below](#two-step-sign-in).
- **API key:** for other apps that talk to TransArr (see [Other apps: API key, webhooks, health](#16-other-apps-api-key-webhooks-health)).

#### Users

Switch the login on first. Then **Add a user** makes an account for someone else: choose a username and a first password,
and give them both. Everyone can do everything you can, also change settings and start translations you pay for, so only
add people you trust.

- **Edit** changes the email address or the password, yours or that of someone else. It asks for your own password first.
  After a new password, that person is signed out on their other devices.
- **Let people register** puts **Create an account** on the sign-in page. Off by default. Someone who registers fills in a
  username, an email address and a password, then shows up in this list and can't do anything until you press **Let in**.
  You hear about it by email, Telegram or Discord, if those are set up.
- The bin removes a user and signs them out everywhere. Their translations stay. You can't remove yourself, so there is
  always someone who can sign in.

You can sign in with your username or your email address.

#### Email

TransArr has no mail service of its own, so it sends through yours. Fill in what your mail provider calls SMTP: the server,
a username and a password. **Turn on and send a test** saves it only when the test went out.

With Gmail, the server is `smtp.gmail.com` with *TLS (port 465)*, the username is your Gmail address, and the password is an
**app password**, not your normal one. You make one in your Google account, under Security, once 2-Step Verification is on.

Only temporary passwords and news about new accounts are mailed. The password of the mail account is kept encrypted.

#### Two-step sign-in

Off by default, and set up by each user for their own account. You need an authenticator app, such as Google Authenticator, Microsoft Authenticator, 2FAS or a password
manager that makes codes.

1. Press **Set it up** and type your password.
2. Scan the code with the app, or type the key under it, and type the six digits the app shows. You're signed out on your
   other devices.
3. Keep the eight **recovery codes** somewhere safe, but not only on your phone. Each one signs you in once instead of a
   code. **New recovery codes** replaces them.

After five wrong codes, TransArr waits 15 minutes before it accepts another. Apps that use the API key and the webhooks from
Radarr and Sonarr aren't asked for a code, so keep that key private.

### About and backups

The version, and whether the database, the media folder and your services are healthy. See
[Updating, backups and moving](#15-updating-backups-and-moving) and [Backups](#backups). It also carries the credit for
posters: this product uses the TMDB API but is not endorsed or certified by TMDB.

## 13. File names

New subtitles are saved next to the video, named after it:

| Source | Sound descriptions | Saved as |
|---|---|---|
| `Movie.en.srt` | any | `Movie.he.srt` |
| `Movie.en.hi.srt` (or a hearing-impaired track) | translated | `Movie.he.hi.srt` |
| `Movie.en.hi.srt` | removed or skipped | `Movie.he.srt` |

With an extra tag the tag comes last: `Movie.he.hi.transarr.srt`. A title that already has
`Movie.he.srt` or `Movie.he.hi.srt` counts as having Hebrew and is never translated again on its own.
Subtitles in older Hebrew encodings (Windows-1255) are read correctly; new files are UTF-8.

## 14. Costs, and what TransArr never does

- **You see the cost first.** Every bulk translation shows an estimate; a spending limit stops it.
- **Nothing is paid twice.** Finished lines are cached. A restart resumes where it stopped. The
  timing check runs before any paid request.
- **It never overwrites silently.** Automation skips existing files; replacing one takes your action.
- **It never passes off English as translated.** A line that stays in the original language is
  retried, sent to a fallback service, and otherwise marked for you.
- **It only deletes its own files,** unchanged, inside your library, whose video is gone.
- **Keys stay secret.** They are encrypted in the database, never sent back to the browser, and removed
  from logs.

## 15. Updating, backups and moving

- **A new version is out:** TransArr looks when you open it or sign in, and at least every 24 hours. It says so at the bottom of the menu and in
  Settings, About and backups, with a blinking green **New** beside the number. **Check for updates** on that page looks right away. It reads one public
  file on GitHub and sends nothing about you. The switch for looking by itself is on the same page. In the first
  minutes after a release it may still say that you have the newest version, or that GitHub is still building the new
  one. Try again a few minutes later.
- **What changed:** press **Release notes** on that page. When a newer version is out, its notes are at the top, so you can read them before you update. They are also in `CHANGELOG.md` and on the
  Releases page of the GitHub project.
- **Update now, from TransArr itself:** set this up once under **Update with one button** on the same page.
  In Portainer, open the stack, copy the link beside **Webhook** and paste it in TransArr. In older versions of
  Portainer, switch on **GitOps updates** first and choose **Webhook**. If there is no webhook, or the stack has an
  **Editor** tab, see [the steps below](#a-stack-with-the-update-now-button). From then on, **Update now** appears when a new version is ready to download. TransArr makes a backup
  (the last three are kept), asks Portainer for the new version and is away for a few minutes. A running
  translation continues afterwards. If the new version doesn't arrive, TransArr says so and tells you what to do.
  **Install new versions by itself** does the same as soon as a new version is found, so also right after you open
  TransArr. It is off until you switch it on. The link is
  stored encrypted. Keep it private: anyone who has it can restart TransArr.
- **Update with Portainer:** open the stack, press **Pull and redeploy**, and switch on **Re-pull image**.
  GitHub builds the image, so your NAS only downloads it. If the page still looks the same, Portainer
  reused its old image: stop the stack, remove the `transarr` image under **Images**, and deploy again.
- **Update with Compose:** `git pull`, then `docker compose pull` and `docker compose up -d`. To build it
  yourself instead, use `docker compose up -d --build`.
- A new version is ready to download some minutes after it appears on GitHub.
- **Back up** the whole config folder (`CONFIG_PATH`): `transarr.db` and `.secret_key` belong
  together. Without the key, the saved API keys can't be read and have to be entered again.
- **Moving to another machine:** copy the config folder, point `MEDIA_PATH` at the same media, and
  start it. Each install has its own config, so a new install starts empty and asks for setup again.

### A stack with the Update now button

Portainer's free edition only has webhooks for stacks that come from GitHub. If your stack has an **Editor** tab, its text was pasted in, so make it again once.
Your settings stay, because they are in the config folder and not in the stack.

1. In TransArr, open Settings, About and backups, press **Back up now** and then **Download**.
2. In Portainer, open the old stack, tab **Editor**. Write down what is before `:/config` and before `:/media`, and
   the network under `networks:`, if there is one. If the part before `:/config` starts with `./`, stop here: that
   folder is inside Portainer, and has to be copied to a normal folder first.
3. **Sources**, add a source of the type Git: any name, URL `https://github.com/alicenir/transarr`, with
   **Authentication** and **Enable polling** off. (Older versions have no Sources; there you enter the URL in step 5.)
4. Open the old stack and press **Stop this stack**. Do not delete it yet: **Start this stack** brings it back if
   something goes wrong. If **Containers** still lists `transarr` afterwards, remove that one container, without
   its volumes. Otherwise the new stack says that the name is already in use.
5. **Stacks**, **Add stack**. Name `transarr-app` (the old stack still has its own name), build method **Repository**, the source from step 3, reference
   `refs/heads/main`. The compose path is `docker-compose.portainer.yml` when your old stack was on a network with
   the other apps, otherwise `docker-compose.yml`.
6. Switch on **Create a Webhook** and press **Copy link**. Keep the link for step 9.
7. Under **Environment variables** add `CONFIG_PATH` and `MEDIA_PATH` with the folders from step 2, and
   `DOCKER_NETWORK` with the name of the network when you chose `docker-compose.portainer.yml`. If the old stack
   had `TRANSARR_SECRET_KEY`, add it with the same value.
8. **Deploy the stack** and open TransArr. Your library, settings and services should be there, and Settings,
   Connections should say **Connected**. If TransArr asks for setup, a folder is wrong: stop the new stack, start the
   old one, and check step 7.
9. In Settings, About and backups, paste the link under **Update with one button**.
10. When everything works, the old stack can be deleted.

## 16. Other apps: API key, webhooks, health

- **API:** every route under `/api`. When the login is on, send the API key from Settings, Sign-in and access as
  the `X-Api-Key` header.
- **Webhooks:** `POST /api/webhooks/radarr` and `/api/webhooks/sonarr`. The addresses shown in Settings already carry
  the key. How to add them: [The webhook, step by step](#the-webhook-step-by-step).
- **Health:** `GET /api/health` answers 200 when TransArr is up. Docker uses it for the container's
  health status.

### The webhook, step by step

**What it does.** A webhook is a short message that Radarr or Sonarr sends to TransArr when a file arrives, is replaced
by a better one, or is renamed. TransArr then looks at that one title right away:

- The title and its subtitles are up to date in the library at once.
- With automatic translation on, the title is translated when the time in **Wait for downloaded subtitles first** is
  over (6 hours unless you changed it), so Bazarr can find a human-made subtitle first. With 0 hours it starts right away.
- With automatic translation off, nothing is translated and nothing is paid.

It's optional. Without it, TransArr finds new files at its next library sync, every 6 hours unless you changed it in Tasks.

![The webhook card in Settings, with the steps and both addresses](guide/webhook.webp)

**Add it in Radarr, and then the same way in Sonarr:**

1. In TransArr, open Settings, Connections, **React to new downloads** and copy the address for Radarr.
2. In Radarr, open **Settings**, then **Connect** (called **Connections** in some versions). Press **+** and choose
   **Webhook**.
3. Give it a name, such as `TransArr`.
4. Tick **On File Import**, **On File Upgrade** and **On Rename**. Older versions call the first two *On Import* and
   *On Upgrade*. Leave the rest off.
5. Paste the address in **Webhook URL**. Leave **Method** on *POST*, and the username and password empty.
6. Press **Test**. A green check means that Radarr reached TransArr. Then press **Save**.

Sonarr has its own address, so copy that one for Sonarr.

**If the test fails:**

- *Connection refused, or no answer:* Radarr can't reach that address. Replace the part before `/api` with your server's
  number and port, such as `http://192.168.1.10:8787`. `localhost` doesn't work when Radarr runs in its own container.
- *401 or Unauthorized:* the key at the end of the address is missing or old. Copy the address again. This happens after
  you make a new API key in Settings, Sign-in and access.

Keep the address private, because it contains your API key.

## 17. Troubleshooting

**The library is empty after setup.** The first sync takes a few minutes. Check Tasks: if *Sync
movies* failed, the log says why (usually the address or API key).

**"Video not found" on many titles.** Radarr or Sonarr see the files under another folder than
TransArr. Settings, Connections, Path mapping, **Detect automatically**. Also check that `MEDIA_PATH`
is the folder that holds the files.

**A movie or episode from my folder is missing.** Look at Settings, Connections, Media folders. The file may be waiting for
a name, or it's still being copied. If you just added it, press **Look now**.

**A title from my folder has the wrong name or poster.** Open it and press **Correct the title**.

**My share or drive isn't in the list of folders.** Docker has to give it to TransArr first. See
[A share on your NAS](#a-share-on-your-nas).

**I lost my phone and can't sign in.** Press **Lost your phone? Use a recovery code** on the sign-in page. Without
recovery codes, open the console of the TransArr container (in Portainer: the container, **Console**, **Connect**) and
run `python -m app.unlock` with your username after it. That switches the second step off for you; your password stays the same.

**I forgot my password.** Press **Forgot your password?** on the sign-in page and type your username or email address.
TransArr sends a temporary password to your email address. Sign in with it and choose a new password. It works for an hour,
and your old password keeps working until you choose a new one.

If email isn't set up, you find the temporary password in the file `password-reset.txt` in TransArr's config folder, the one
that also holds `transarr.db`. Another user can also give you a new password in Settings, Sign-in and access. If you use
two-step sign-in, you're still asked for that code.

**The temporary password doesn't arrive.** Look in the spam folder. Then look in **Log**: if the mail server refused it, it
says why. Asking again within 5 minutes doesn't send another. The page never says whether a user exists or has an address.

**The codes from my authenticator app are refused.** The clock of the server or the phone is probably wrong. A code only
counts for about a minute. Set both to get their time by themselves.

**"No subtitle to translate".** The title has no subtitle in a language you translate from, or only a
picture-based one (PGS, VobSub). Let Bazarr find a text subtitle, or turn on *Use subtitles inside the
video file*.

**A title I deleted the Hebrew file from still says it has Hebrew.** Open the title: that checks its
folder. Or run *Sync* in Tasks.

**Translating paused, "Your AI service stopped working".** The key was refused or the credit ran out.
Fix it in Settings, AI services, then **Continue** in the queue. Finished lines are kept.

**Question marks or boxes instead of Hebrew letters on an old TV.** Turn on *Add a UTF-8 marker
(BOM)* and run *Save finished subtitles again* in Tasks.

**Punctuation on the wrong side, or boxes around words.** Run the screen test (see [Right-to-left screens](#10-right-to-left-screens)) for that
player.

**The lines are early or late.** Open the movie or episode, press **Translate again**, then **Correct the
timing**. It's free and nothing is translated again.

**Plex doesn't show the new subtitle.** In Settings, Connections, test Plex: it should list your
libraries. Plex may need a minute after the scan. In Plex, *Scan my library automatically* doesn't
work on network folders, which is why TransArr asks it to scan.

**Telegram says it can't find the chat.** Send your bot a message first, then **Find my chat** again.
For a group or channel, the bot has to be a member.

**Portainer installed an old version.** Remove the image `ghcr.io/alicenir/transarr:latest` (or `transarr:latest`)
under **Images** and deploy again.

**I pressed Watch now, but my player shows no Hebrew.** Players read a subtitle when the video starts. Stop the video,
resume it and choose the subtitle. In the part that isn't ready yet you see the original language; stop and resume
once more when the title page says that the whole subtitle is ready.

**Plex says "Playback error" when the subtitle is ready.** Nothing is wrong. That is how some players show that TransArr
stopped the video for the new subtitle; the line below it says so. Press play to go on.

**After that message Plex starts from the beginning.** TransArr corrects the place Plex saved, for the Plex account it is
connected with. Wait about five seconds before you press play, and choose to resume if Plex asks. For someone with
another Plex account TransArr can't see or change the place.

**Something else.** Open **Log** in the menu. Every failure there says what happened and what to do.
The container log (`docker logs transarr`) has the technical detail; set `TRANSARR_LOG_LEVEL=DEBUG` for
more.

## 18. Extras you can switch on

Each of these has its own switch or setting, and each is off unless it says otherwise. Turning one off
stops it at once; nothing it already did is undone.

### Monthly budget

*Settings, Automation, Monthly budget.* Adds up what every translation costs this month. You choose the
budget, when to be warned (80% by default, also by Telegram or Discord) and what stops when it is spent:
only automatic translations, or everything. The Stats page shows how much is left.

### Putting a subtitle back

*Settings, Subtitle files, Keep the old file for a while.* On by default. Before TransArr replaces, fixes
or deletes a subtitle because you asked it to, it saves a copy in `/config/kept` for 30 days. **Put it
back** is on the message right after, in the translate window under **Earlier files**, and in Tasks. The
file that is there at that moment is kept in turn, so putting one back can be undone too.

### Checking the files you already have

*Settings, Subtitle files, Check the files you already have.* On by default. Every night TransArr reads the
translated files in your library that are new or changed, also those it didn't make, and lists the ones
that will look wrong. It uses no AI and changes nothing by itself: the list is in Tasks, with one button
to fix them all, and **It's fine** for a file you want left alone. The words are never changed.

- **Also files without direction marks** (off): most players show those right. Switch it on if yours
  puts the full stop on the wrong side in downloaded subtitles.
- **Also compare them with the sound** (off): finds subtitles that come too early or too late, 25 titles a
  night. A steady shift can be fixed. A subtitle made for another cut of the video can't.

### Backups

*Settings, About and backups.* On by default: one file a week with your settings, AI services, history,
and names and terms, keeping the last four. **Back up now** makes one at any time, **Download** saves it,
and **Restore** puts one back (it asks first). Keys stay encrypted with this install's secret key, so keep
`.secret_key` with the backups.

### Temporary passwords by message

With **Temporary passwords by message** in Settings, Sign-in and access, the temporary password of someone who pressed
**Forgot your password?** also goes to the Telegram or Discord you set up under Notifications. Anyone who can read those
messages can sign in with it, so only switch it on for a private chat. Off by default.

### Pictures on the sign-in page

*Settings, Sign-in and access, Login.* On by default once a login is set. Shows a movie or show from your library behind
the sign-in form, to anyone who can open that page.

### A two-language file

*Settings, Subtitle files, Also save a two-language file.* Next to `Movie.he.srt` TransArr also writes
`Movie.he.dual.srt`, with the original line and the translation on screen together. Useful for
learning a language, or for watching with someone who doesn't read Hebrew. **Original on top** chooses
the order.

### Lines in a third language

*Settings, Subtitle files, Also translate lines spoken in a third language.* Some movies come with a
small "forced" subtitle for the scenes in another language (`Movie.en.forced.srt`). TransArr translates
it into its own `Movie.he.forced.srt`, so players show those lines even when subtitles are off.

### When a video is replaced

*Settings, Automation, When a video is replaced.* Radarr and Sonarr swap in better copies, and a new copy
can start a few seconds earlier or later. TransArr can check its subtitle against the sound of the new
copy and tell you, or also correct the timing on its own.

### When a person's subtitle turns up later

*Settings, Automation, When a person's subtitle turns up later.* Bazarr may find a human-made subtitle
after TransArr translated the title. TransArr notices it, whether it was saved next to its own file or
over it, and either asks you on the title's page (keep theirs, ours, or both) or keeps the person's
subtitle on its own. A file that is set aside is moved to the config folder, never deleted.

### Learn from your edits

*Settings, Quality and glossary, Learned from your edits.* On by default. When you correct the same word
the same way more than once on the check page, it is offered as a names-and-terms entry, with the likely
original word picked from the source lines. Nothing changes until you press **Add**.

### Which model to use

*Settings, AI services, Which model to use.* On by default, and free. Out of the services you added, TransArr names three
models and says why:

![The recommended models, with a price for each](guide/models.webp)

- **Best quality:** for films with wordplay, slang or many characters.
- **Best value:** the everyday choice. It costs clearly less than the best one and isn't far behind it.
- **Cheapest:** fine if a few lines sound a bit rough.

One model can be more than one of them. **Use it** makes a model the usual one. TransArr only recommends: it never
changes your model by itself.

What the reason is based on, the strongest first:

1. **Your blind tests.** The model you picked most often is the best quality for you.
2. **Your library.** How many lines of a model needed a look, once it has translated at least 500. With more than
   one in ten, a model is no longer recommended for quality or value. This counts lines that look wrong, not how
   natural they sound.
3. **A general language score and the price.** The score comes from BenchLM (December 2026). It isn't about Hebrew
   or subtitles, so "Not tested on your library yet" stands beside it. When only the version before a model has a
   score, the reason says so.

**Blind test:** press **Start a blind test**, choose a title you already translated and two to four models. The price is
on the button. Every model translates the same 30 lines from a part with a lot of talking, and you read them as A, B and C.
Press the letter that sounds best, or **About the same**; then the cheapest of them counts as the better buy. After that you
see the names. A second test with another title makes the answer surer. The price counts toward the month, and your
subtitle files don't change. The test has the same switch as [Compare services](#compare-services).

### Compare services

*Settings, AI services, Compare services.* On by default. On a check page, **Compare** sends one scene
with the same names and context to two or more of your services, and shows the results side by side
with the cost, time and checks of each. Nothing is written to your files; the few cents count toward the
month. **Make it the main service** moves the one you liked to the top.

### Watching next first

*Settings, Automation, Watching next first.* Each automatic run starts with what people are about to
watch: Plex On Deck, Next Up and Continue Watching in Jellyfin and Emby, and the next episodes after those, plus
recent Overseerr or Jellyseerr requests (add Overseerr under Connections). The usual rules still apply:
the wait for a human subtitle, the cap per run, and files that already exist.

### Watch now (beta)

*Settings, Automation, Watch now.* For a title without a subtitle that you want to see right away. This is a beta: it
works, but it isn't tried on every player yet.

1. Open the movie or show and press the button under **Watch now**. If the title is already on in Plex, Jellyfin or Emby,
   TransArr begins at that minute.
2. It goes before everything else in the queue. When the first 10 minutes are translated, the file is saved and the page
   says from where to where you can watch. Telegram or Discord tells you too.
3. Start the video, or stop and resume it, and choose the subtitle. TransArr goes on translating and saves again after
   every 10 minutes. Lines that aren't ready yet show in the original language.
4. Stop and resume once more later, to load the rest.

The settings:

- **Use it:** never, when you press the button (the start setting), or also by itself when something without a subtitle
  plays in Plex, Jellyfin or Emby. By itself skips titles that you left out of automatic translation, doesn't start in the
  last five minutes of a video, and counts toward the monthly budget.
- **Minutes to translate first:** fewer is quicker, more gives you a longer start.
- **Requests to the AI service at once:** 8. More is quicker and costs about the same. If the first part still takes long
  and the Log says your service is busy, lower it. Other translations keep the number under *AI services*, and so does
  your own server, such as Ollama.
- **Started by itself, at most a day:** 5 unless you change it. It counts the last 24 hours, with the next episodes that
  were prepared. When a title is playing but the limit is reached, Telegram or Discord tells you.
- **Jellyfin or Emby loads the subtitle by itself:** off. Jellyfin or Emby starts the video again at the same second with the subtitle on:
  once for the first part, and once before that part runs out. Not every player does this. Play something that already
  has a subtitle, press **Look now** and then **Try it**: it's free and tells you whether yours does.
- **For Plex, and for the next episode:** see the steps below.

Good to know: it costs about the same as an ordinary translation. Half price isn't used, because the answer would come
too late, and the film isn't read as a whole first, so check the he and she forms if that matters to you. The timing
check runs after the translation instead of before it. If you cancel or the translation fails, the unfinished file is
removed. A file that was already there is never replaced by an unfinished one. For a title with the text only inside the
video, TransArr has to read the whole video first, which can take a few minutes.

#### Without opening TransArr

People only press play in Plex, Jellyfin or Emby. Set this up once, in *Settings, Automation, Watch now*:

1. Set **Use it** to **By itself when something plays**. TransArr sees within about 15 seconds what is on, and
   starts. Plex shows nothing until the first part is ready.
2. Switch on **Translate the next episode while one is playing**. From the second episode on, the subtitle is usually
   there before anyone presses play. Choose 1 to 3 episodes ahead. Each one costs the usual price, also when nobody
   watches it, and counts toward the limit a day and the monthly budget.
3. For Plex: switch on **Plex stops and says when the subtitle is ready**. For a film or a first episode, the video
   stops with "Not an error: the Hebrew subtitle is ready. Press play to continue from 3:10." Plex may show "Playback
   error" above it; that title is Plex's own and nothing is wrong. If Plex asks, choose to resume. If it starts from the
   beginning anyway, skip to the time in the message. This happens once for
   the first part and once more before that part runs out. Play something, press **Look now** and then **Try it** before
   you rely on it: some Plex setups may not allow it without Plex Pass. TransArr also chooses the new subtitle, and makes
   sure play goes on from the same place, for the Plex account it is connected with. For other people Plex decides both.
4. Let Plex turn the subtitle on by itself. Each person does this once: open app.plex.tv on a computer, click your
   picture, **Account Settings**, and go to **Audio & Subtitle Settings**. Switch on **Automatically Select Audio and
   Subtitle Tracks**, choose the subtitle language, and set **Auto-Select Subtitle Mode** to **Always Enabled**. For a
   title where someone chose another subtitle or None by hand, Plex keeps that choice.

A title whose last translation failed, or that you stopped, isn't started again by itself for 24 hours. Open its page
and start it under **Watch now** to try anyway.

#### With Infuse

Infuse, connected to your Plex server, tells Plex what it plays, so TransArr can see it and start the translation. But it
may not listen when Plex asks it to stop, and then no message appears on the TV. What works best:

1. Switch on **Translate the next episode while one is playing**. The subtitle is then there before you press play.
2. For a film or a first episode, let Telegram or Discord tell you: *Settings, Notifications*, **The first part is ready to
   watch**. Then stop the video in Infuse and start it again. The Log says it too when a player went on playing.
3. If the subtitle isn't in Infuse's list, open the title's page in Infuse and choose **Refresh** once.

If Infuse isn't under **Look now** while it plays, it doesn't get its videos through Plex, for example because the same
folder was also added to Infuse as a network share.

**Nothing happens?** While the video plays, press **Look now** in the Watch now settings. Under its name it says whether
the translation started, and if not, why: it already has a subtitle, the limit a day is reached, the queue is paused, and so on. Reasons you
can do something about are in the **Log** too. Before each start TransArr looks in the title's folder, so a subtitle you
just deleted there counts as missing.

### Half price, slower

*Settings, AI services, Half price, slower.* OpenAI, Anthropic and Gemini translate at half the price
when the answer may take a while. TransArr sends the whole title as one job and does other work while
it waits; most titles come back within an hour, some take up to a day. The queue shows "At half price,
back within a day". Lines that fail the checks are redone right away at the usual price. Choose
whether this is used for automatic translations and Translate many only, or for everything. It only
applies when your first service is one of those three.

### Subtitles from the sound

*Settings, AI services, Subtitles from the sound.* For a title with no subtitle at all, TransArr can
listen to the video, write down what is said, and translate that. It uses your first OpenAI service
(about 36 cents an hour of video), or any address that answers the same way, such as a Whisper server
on your NAS (set its price to 0). Choose **When I press the button on a title** to get a **Make
subtitles from the sound** button on those titles, or also let automation and Translate many use it.
The written-down text is kept in the config folder, so a second language never pays for it again.
Machine listening can get names and quiet lines wrong, so these titles are worth a look on the check
page.
