# TransArr design (v3)

Why the app works the way it does. For what it does, see the [README](../README.md); for commands and
the file layout, see [CLAUDE.md](../CLAUDE.md).

## The idea

Your library is the app. Radarr and Sonarr say what you own, TransArr shows which titles lack a
subtitle in your language, and AI services translate them. Any target language works. Hebrew is the
default, and it drives the two hardest problems: who is speaking to whom, and text that runs right to
left.

A title is done when it has a separate subtitle file in your language (`he.srt`, `he.hi.srt`). A track
built into the video doesn't count: it can't be corrected, and a title whose file you deleted would
still look translated. The page says "HE only in the video" instead. Settings has a switch to count it.

## Context

English hides gender and number; Hebrew can't. "Are you ready?" has at least three translations.

| Level | What the AI gets | Extra cost |
|---|---|---|
| Quick | the lines just before and after | none |
| Scene (default) | the whole conversation, plus the characters and words already known for the title | more input |
| Full story | the whole script is read first: plot, characters with gender, names, scenes | one extra read per film or episode |

- What was learned is kept per movie or show and can be corrected by hand. Hand edits win over a new
  reading.
- The model says who speaks to whom and marks lines it isn't sure about. Those show up as lines to
  check.
- If the first reading fails, the title is translated scene by scene instead of failing.
- The level is a setting. Choosing another one for a batch affects only that batch, so automation never
  gets more expensive by surprise.

## Right to left

Players differ. Some follow the Unicode direction rules, some ignore them, and some draw direction
marks as boxes. No single file suits every player, so there are four ways to write one:

| Mode | For players that | How |
|---|---|---|
| strong (default) | read marks, or ignore line direction | the whole line and each foreign part are marked |
| standard | behave well | light marks |
| plain | show boxes and handle direction | no marks |
| flipped | show boxes or ignore everything | no marks, punctuation placed by hand |

The Hebrew page has a one-minute test clip. You say which of four pictures matches your screen, per
player, and TransArr picks the mode that suits all of them, or says plainly when none does. 41 tricky
lines (numbers, prices, English names, brackets, two speakers) are part of the test suite.

## Quality

Parse, detect languages, look in the cache, translate in batches, check every line, retry only the
lines that failed, try the next service, flag what is left. A line that stays in the source language is
flagged, never passed off as translated.

A person is asked to check a line only when that can matter: it failed the checks, it is too fast to
read, or the AI was unsure who is speaking *and* its other guess would read differently. The first real
film had 182 lines to check; most were doubts about who said "Oh".

When one sentence runs over two subtitles, models tend to put all of it in the first and repeat the end
in the second. The repeated words are cut from the first, which costs nothing; if both came back with
the same full text, both are asked for again.

The cache key covers everything that can change the answer: text, languages, model, prompt version,
glossary, story and the neighbouring lines.

A separate subtitle file always comes before a text track inside the video. Reading a track means reading
the whole video, minutes on a NAS, so it is only done when there is no file.

## Which model to use

- It recommends and never switches. The strongest reason is the person's own ear (a blind test), then the share of
  lines that needed a look here, then a published score and the price.
- The published score is a general one. No published Hebrew test covered the listed versions when it was added, so
  the app says that a pick isn't tested here yet. Scores live in `advice.py` with their date and source; a score
  that belongs to an earlier version carries that version's name into the reason.
- In a blind test the server keeps which model is behind which letter, and doesn't send prices, times or failed
  checks that could give it away. The first answer stays, because after it the names are known.
- "About the same" counts for the cheapest model in the test: when you can't hear the difference, don't pay for it.

## Watch now (beta)

- Players read a subtitle file once, when the video starts. So the file is saved in parts, and someone has to load it
  again; there is no way to add lines to a film that is on. Jellyfin and Emby can be told to start the video again at the same
  second with the subtitle on, but clients differ, so it's off until the free try on that player worked. TransArr looks
  afterwards whether the subtitle is really on, and otherwise puts a line on the screen. In Plex, starting a video from
  outside depends on the player, but the server can stop one with a message. TransArr does that only after Plex lists the
  new subtitle, or the interruption would be for nothing.
- The best answer to "the player reads it once" is to have it before play is pressed. So while an episode is on, the
  next ones are translated whole, with the timing check and the story, but never at half price: that comes too late.
- Lines that aren't ready stay in the source language in the saved part, so nobody watches a silent stretch. That is only
  allowed while the request runs: when it fails or is cancelled, the part is taken away, unless someone changed it.
- A part is never saved over a file that was there before. The finished file replaces our own part without a copy for
  undo, because half a translation isn't something to go back to.
- It runs beside the workers and doesn't wait for one: a bulk run must not keep someone waiting on the couch.
- By itself it waits for two looks 20 seconds apart, so a wrong button in the player costs nothing.
- Before it decides, it lists the title's folder. What the last sync found can be hours old, and a subtitle deleted by
  hand would still count as there. When nothing is started, the reason is kept for Look now, and in the log when a person
  can do something about it: silence can't be told from a fault.
- Plex doesn't always keep the place of a video that the server stops. So the place is read before and after the stop,
  and set only when it is more than 30 seconds off. This is done only when the server's owner is watching: the place is
  stored for each account, and another person's would land in the owner's. The place is held until play is pressed, for
  two minutes at most, because the message stays on the TV and the player may report the beginning only when it is closed.
- Plex's list of what is on doesn't always hold every player (Infuse comes and goes), so a title counts as seen twice when
  it was on that device in the last 90 seconds. A player that goes on after a stop is not asked again until a restart.
- Some Plex players put "Playback error" above our text and that can't be changed, so the text itself says that nothing
  is wrong.

## Timing against the sound

- A translation keeps the timing of its source, so a source made for another release wastes the money.
  Before a separate subtitle file is translated, its lines are compared with the sound of the video.
- When the video has a text track in the same language with the same words, that is better than the sound:
  `align.py` matches the two word by word (runs of three words first, then what is left between them), and
  every line that starts or ends with a cue of the track takes its time exactly. Other lines follow their
  neighbours; at a cut, the side their words are on. A translated file without history borrows the words of
  the source with the same times. The track is first held against the sound, because a file with its own
  wrong times can have been put into the video. If it doesn't fit, it isn't used at all.
- This reads the whole video, against the rule above. A wrong timing spoils the whole translation, so it
  is worth the minutes; there is a switch.
- Otherwise the sound decides. Twelve samples of 20 seconds, spread over the video, become a loudness curve of the voice range. The
  shift and speed at which it agrees best with the lines is the right timing. No AI, and no more than
  about 1 GB read from a big file, so it takes up to a minute on a NAS.
- The sound is about half a second exact, so less than a second is never called wrong by it.
- When the first and last parts fit at different shifts, a scene is missing or extra. That can't be
  corrected by moving everything, so it is only reported.
- No clear answer never blocks a translation. A clear mismatch stops it before anything is paid, and
  continuing corrects our subtitle. The source file is never changed.
- A finished title can be checked, corrected and put back from its check page.
- Tracks inside the video are not checked first: they were made with it.

## Notifications

- Telegram (your own bot) and Discord (a channel webhook). The token and the webhook are secrets like
  the other keys. Find my chat reads the bot's recent messages, so nobody looks up a chat number.
- A finished title brings its poster, the numbers that matter, one sample line with its original, and
  a button back to its check page. The button needs TransArr's address as the phone sees it.
- Inside a bulk translation only the summary goes out, so 40 episodes aren't 40 messages.
- Failures come from the log, so each problem is sent once while it stays open.
- Sending never holds up translating. A channel that refuses is reported in the log, never to itself.

## Bulk translation

- The estimate shows lines, cost and time before anything starts, and uses real costs once there are
  enough finished titles with the same model and level.
- A spending limit stops the batch. It is checked before each call, so it can be passed by at most the
  calls already under way.
- "Try one title first" stops after one title so it can be looked at.
- If a service refuses the key or stops answering, the batch pauses instead of failing every title.
- A batch never replaces a subtitle that is already there, also when one appears while it waits.
- Something you start yourself goes ahead of a batch.

## Deleted movies and shows

- A title that disappears from Radarr or Sonarr leaves TransArr on the next sync.
- If many titles vanish at once, the sync holds them and asks: that is usually an offline NAS or a
  reinstalled Radarr, not a big cleanup.
- TransArr remembers each file it wrote with a fingerprint. Only those files, unchanged, inside the
  library folders, and without their video, are ever offered for deletion.

## Media folders

Not everyone runs Radarr and Sonarr, so TransArr can also read a library from plain folders. The same tables, pages and
queue serve both; only the way a title gets in differs.

- **Names are read, not guessed.** A file whose name doesn't say what it is goes on a short list for the person. A wrong
  guess would give the translator the wrong story and the wrong characters.
- **The person sees the result first.** Adding the wrong folder should cost nothing, so there is a preview.
- **Looking on a schedule, not watching for changes.** File events don't arrive from network shares, which is where most
  of these libraries are. A file counts as finished when it has stopped growing.
- **A folder that vanishes isn't a deleted library.** If a folder can't be read, or many titles are gone at once, the
  titles are held and TransArr asks, as with Radarr and Sonarr.
- **Docker mounts the share, not TransArr.** Mounting from inside would need extra rights for the container and the
  password in our database. TransArr writes the text for the compose file instead.
- **Posters are optional.** TMDB asks every app for a key and a credit, so each user brings a free key of their own.

## The log

Written for people: what failed, in plain words, and what to do, with a button that does it. Entries
stay for 30 days and survive a restart. A failure is marked solved when the same thing works again.
Keys and passwords are removed before anything is written.

## Interface

- True black, cards with only a faint edge, one accent, white for the main action. Rubik, because it has real
  Hebrew letterforms next to the English.
- The page title always says the state: "37 titles need Hebrew", "11 of 37 done", "1 thing failed".
- It never claims more than is true: titles in the queue or without a usable subtitle don't count as
  done.
- Text direction follows the language of each line, not the page.

## Plex, Jellyfin and Emby

- After a subtitle is written, the media server is asked to look at that one folder again, so
  the subtitle shows up without waiting for the next library scan.
- Each sees the files under its own folders. The folder is used as TransArr or Radarr/Sonarr see it when
  that is inside one of the server's libraries; otherwise the title's own folder ("Movie (2020)",
  "Show/Season 01") is tried under each movie or TV library. No path mapping to set up.
- Emby has its own connection. Jellyfin grew out of it, but signing in, listing libraries and users, showing a message
  and starting a video differ (`EmbyClient`, written after Emby's documentation).
- A server that doesn't answer never holds up anything; it is noted in the server log.

## Finding your way

- A poster opens its title. Choosing titles for a bulk translation is the round control on the poster.
- Search, filters and order live in the address. Going back returns to the same spot on the page.
- A list view shows one line per title for big libraries.
- The check page has keys on a computer (J K lines, N P lines to check, A approve, E edit, / search). On
  a phone a strip at the bottom steps through the lines to check; the full list folds away.

## Stats

The Stats page answers two questions: how much of the library has a subtitle in your language now, and
what translating took over a period (7, 30 or 90 days, a year, all time). Coverage splits each title into
written by TransArr, downloaded, still needed and nothing to translate from. Finished translations are
cleared after `history_days`, so daily totals (`StatDaily`) and a tally per day, model and how it was
started (`StatTally`) are kept for good; the tally is filled once from the history that exists when it
first appears. The chart is drawn in plain SVG with the accent and an aqua stepped for black that were
checked for colour blindness; every value is also in its table view. On phones the bottom bar has no
room for a sixth item, so Stats sits beside Tasks and Log there.

## Limits

- AI services only. DeepL and Google Translate can't take story context.
- Subtitles that are pictures (PGS, VobSub) can't be read; those titles need a text subtitle.
- Direction marks can be tested on your own screens only by you. The clip exists for that.
