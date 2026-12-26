# Release notes

What changed in TransArr, newest first. The app shows these notes too: Settings, About and backups.

## 4.0.5 (2026-12-26)

- **Temporary passwords by email:** *Forgot your password?* now sends a temporary password to your email address. You sign in
  with it and choose a new one. Your old password keeps working until then.
- **To use it,** set up **Email** in Settings, Sign-in and access, with your own mail account, and give yourself an address
  with **Edit** under Users. The file in the config folder still works too.
- **People can register:** the sign-in page can offer *Create an account*. Whoever registers has to wait until one of you
  lets them in. This is off until you switch it on under Users.
- **Sign in with your username or your email address.**

## 4.0.4 (2026-12-26)

- **Forgot your password?** The sign-in page now has a button for that. TransArr writes a code to the file
  `password-reset.txt` in its config folder, and with it you choose a new password. The code works once, for 15 minutes.
- **The code can come to Telegram or Discord too.** That's off until you switch on *Send password codes by message* in
  Settings, Sign-in and access. Only use it with a private chat.
- **Capitals in your username don't matter anymore** when you sign in.

## 4.0.3 (2026-12-26)

- **More users:** give everyone in your home their own username and password in Settings, Sign-in and access. Everyone can do
  everything, so only add people you trust.
- **Change a password** there too, your own or that of someone who forgot theirs.
- **Two-step sign-in (2FA):** after your password, TransArr can also ask for six digits from an authenticator app on your
  phone. Set it up in Settings, Sign-in and access. You get eight recovery codes for when you lose your phone. The API
  key and the webhooks keep working as before.
- **Pictures on the sign-in page come by themselves:** after an update that needs it, the library is synced right away,
  so you don't have to do it in Tasks.

## 4.0.2 (2026-12-26)

- **Emby has its own connection** in Settings, Connections, and in the quick start. New subtitles show up in Emby right
  away, and it works with *Watching next first*, *Watch now* and posters for your media folders.
- If you connected Emby under *Jellyfin* before, connect it on the new card and disconnect it there.
- **The sign-in page shows your library:** a large picture of a movie or show behind the form, another one each time. The
  pictures come with the next library sync. Anyone who can open the page sees them, also without signing in; switch them
  off in Settings, Sign-in and access.
- **A tidier corner in the side menu:** your name with a sign-out button. *Live updates on* is gone; you only see a
  message when the connection is lost.

## 4.0.1 (2026-12-26)

- **A new version is easier to notice:** in Settings, About and backups, a blinking green *New* stands beside the version
  you can install.
- The TMDB logo is now also on the *Posters* card in Settings, Connections.

## 4.0.0 (2026-12-26)

- **TransArr works without Radarr and Sonarr:** pick a folder, and it reads your movies and shows from the file names. You
  see what it found before anything is added. If you use Radarr and Sonarr, nothing changes, and you can add folders
  beside them.
- **The quick start asks where your movies and shows are:** Radarr and Sonarr, or a folder.
- **Unclear names aren't guessed:** they're listed, and you type what a file is once. *Correct the title* on a title's
  page fixes a wrong one. Your files are never renamed.
- **New files are found every 15 minutes,** or as often as you choose. *Look now* does it at once. A file that is still
  being copied waits until it's done.
- **Videos on a NAS share:** type the address of the share, and TransArr writes the text to paste into Portainer or your
  compose file. The password stays there.
- **Posters and proper titles for your folders** with a free key from TMDB, or from Plex or Jellyfin.
- All of it is in Settings, Connections, under *Media folders* and *Posters*.

## 3.10.14 (2026-12-26)

- **Names and terms is short again:** instead of one long list, every title has one row with the number of its terms.
  Press it to see, add or delete them in a window.
- You can search for a word, its translation or a title.

## 3.10.13 (2026-12-26)

- **Watch now no longer skips a title because of an old attempt (beta):** a translation that failed or was stopped kept
  the title from starting by itself for 24 hours, even when a later one had worked. Now only the last one counts.
- *Look now* says whether that last translation failed or was stopped, and what to press.

## 3.10.12 (2026-12-26)

- **New versions are found sooner:** TransArr now looks when you open it, sign in or come back to it, and at least
  every 24 hours. Before, it looked only once a day, at 06:20.
- **Install new versions by itself** follows the same moments. If you switched it on, a new version may be installed
  right after you open TransArr. The menu says so, and the page opens again by itself when the update is done.

## 3.10.11 (2026-12-26)

- **Watch now is quicker (beta):** while you wait, TransArr asks the AI service for 8 parts at once instead of the usual 2, so
  the first minutes are ready sooner and the rest follows sooner too. It costs about the same. The number is a new
  setting under Settings, Automation, Watch now. Your own server, such as Ollama, keeps its own number.
- **It notices sooner:** a video that plays in Plex or Jellyfin is seen within about 15 seconds instead of 40.
- *Look now* says so when nothing starts because the queue is paused.

## 3.10.10 (2026-12-25)

- **Movies and TV have their own buttons** in the library: *All*, *Movies*, *TV*. They replace the menu, and your choice
  is remembered.
- The title, the numbers, *Select all missing* and *Translate all* now follow that choice. Before, *Translate all*
  took movies and shows together, even while you looked at one of them.
- The bar for selected titles says how many movies and how many episodes you picked.
- On a phone, the order and the poster or list view are small buttons beside the search, so the posters start higher.

## 3.10.9 (2026-12-25)

- **Pictures in the guide:** the most used pages now show what they look like. On a phone you see the phone's own
  layout. Press a picture to enlarge it.
- On *Translate many titles*, the words no longer stick out of the three choices in a window of medium width.

## 3.10.8 (2026-12-25)

- **Quick start:** a new install opens with five short steps: Radarr and Sonarr, other apps (Bazarr, Overseerr, Plex,
  Jellyfin), an AI service, languages and a login. Skip any step or all of it, and open it again any time under Settings,
  Quick start.
- **Less to type and look up:** the usual addresses are filled in when TransArr can guess them, a link opens the page with
  the key, and different folder names are matched by themselves.
- **A refused key says so:** testing an AI service now tells you when the key is wrong or the account has no credit,
  and what to do.
- **The webhook, explained:** the quick start, Settings, Connections and the guide now say what the webhook for Radarr
  and Sonarr does and how to add it, step by step. Its address goes on working when you add a login later.
- **Off means off:** with automatic translation off, a new download could still start a translation through the webhook
  if the waiting time was 0. Now it only updates the library. If you relied on that, switch on automatic translation.
- **"Get a key" works:** the links to the providers' pages led nowhere.
- With one language chosen, you can change it in one go instead of adding the new one and removing the old one.

## 3.10.7 (2026-12-25)

- **A message when the daily limit stops you:** if something is playing without a subtitle, but Watch now already started
  as many translations as it may in 24 hours, Telegram or Discord tells you. Once a day for each title. You can switch it
  off in Settings, Notifications.
- **No more "It's in its last five minutes" at the start:** some players, such as Infuse, can report a place or a length that
  can't be true when a video starts. TransArr no longer goes by that.
- Very short videos, under ten minutes, are now translated too when you play them from the beginning.

## 3.10.6 (2026-12-25)

- **Watch now in Plex keeps your place longer:** the place is guarded until you press play, for two minutes at most. Before,
  it could be lost if the message stayed on the TV for a while.
- **The message names the time:** "Press play to continue from 3:10." If your player starts from the beginning anyway, you
  know where to skip to, and the Log says that it happened.
- **Infuse and other players:** TransArr also sees players that come and go in Plex's list. If one goes on playing when
  Plex asks it to stop, the Log says so, and that the subtitle is ready. Look now shows which app is playing.
- **Guide:** a new part, With Infuse, under Watch now.

## 3.10.5 (2026-12-25)

- **The name is TransArr again:** another company sells translators called TransAI, so the app has its first name back.
  You see it in the menu, messages, the guide and the credit line of new translations. Your settings, subtitles and
  updates stay as they are, and nothing has to be set up again.
- Subtitles you already have keep the name in their credit line. Translate a title again if you want it changed.
- **Hebrew test clip:** making the clip again replaces the one with the other name.
- **License:** TransArr is free and open source, under the MIT license.
- **Website:** the app has its own page now, at alicenir.github.io/transarr

## 3.10.4 (2026-12-25)

- **Watch now in Plex goes on from the same place:** after the video stops for the new subtitle, TransArr checks the place
  Plex saved and corrects it, so play doesn't start from the beginning. This works for the Plex account TransArr is
  connected with.
- **A clearer message on the TV:** it now says "Not an error: the Hebrew subtitle is ready. Press play to continue
  watching." Some Plex players show "Playback error" above it. That title is Plex's own.

## 3.10.3 (2026-12-25)

- **Watch now sees a deleted subtitle right away:** if you delete a subtitle in the folder and press play, its
  translation starts. Before, TransArr went by the last sync, thought the subtitle was still there, and did nothing.
- **It says why nothing happened:** in Settings, Automation, Watch now, press Look now. Under each video that is playing
  you see whether its translation started, and if not, why. Reasons you can do something about are in the Log too.
- A video that Plex has to convert for the TV is recognised as well when Plex leaves out its file name.

## 3.10.2 (2026-12-25)

More for Watch now (beta), so nobody has to open TransArr. Both are off until you switch them on in Settings, Automation.

- **The next episode is ready before you press play:** while an episode is on in Plex or Jellyfin, TransArr translates the
  next one. You can choose up to 3 ahead.
- **A message on the TV in Plex:** when the first part is ready, the video stops and says so. Press play and it goes on
  from the same place with the subtitle. "Try it" shows you for free whether your Plex allows this.
- A title that is already being translated when you start watching it now also saves its parts early.
- A title that failed, or that you stopped, isn't started again by itself for 24 hours.

## 3.10.1 (2026-12-25)

- **Watch now (beta):** want to see a title that has no subtitle yet? Press the button under Watch now on its page. The
  first 10 minutes are translated before everything else, and the rest follows while you watch.
- If the title is already on in Plex or Jellyfin, it begins at the minute you're at.
- Telegram or Discord tells you when you can start.
- It can also start by itself when something plays, with a limit per day. That is off until you choose it in Settings,
  Automation.
- Jellyfin can load the subtitle by itself on some players. "Try it" in Settings is free and tells you whether yours
  does. In Plex, stop and resume the video.
- It is a beta: not every player has been tried yet.

## 3.10.0 (2026-12-25)

- **Which model to use:** Settings, AI services now shows the best quality, the best value and the cheapest of your
  models, with the reason and the price of a film. The same choices are in the window where you translate a title.
- **Blind test:** a few models translate the same 30 lines and you read them without their names. Pick the one that
  sounds best, and the recommendation follows your choice. You see the price before it starts.
- **Your own numbers count:** how many lines of each model needed a look on your library is part of the reason.
- **Same model for a show:** when you choose another model than the one the other episodes were translated with,
  TransArr says so.
- TransArr never changes your model by itself.

## 3.9.1 (2026-12-24)

- **Better filter bars on a phone:** the bar in the Library (All, Missing, To check, Ready) now fits the screen, with
  nothing cut off at the side. The same goes for Stats, Tasks and Log, the check page and the player test.
- **Guide on a phone:** "On this page" is now a list you open, instead of a long row to swipe.

## 3.9.0 (2026-12-24)

- **Exact timing:** when the video has a subtitle inside in the same language, every translated line now gets its exact
  time from it. Before, TransArr only listened to the sound and let up to a second pass.
- **Correct the timing of subtitles you already have:** open an episode or movie, press Translate again, then Correct
  the timing. Whole season does all its episodes. It's free, keeps every word, and can be put back.
- **A new switch** in Settings, Subtitle files, Source subtitles: Take exact times from inside the video.

## 3.8.1 (2026-12-23)

- **New stands out:** in the release notes, a version you don't have yet has a green, blinking New beside it.

## 3.8.0 (2026-12-23)

- **Guide:** a new page in the menu that says what TransArr does and how to use every part of it, with a search.
  Many topics have a button that opens the page they are about.

## 3.7.2 (2026-12-23)

- **Release notes in a window:** a button in Settings, About and backups opens them in bigger text. The note in the
  menu after an update opens them too.

## 3.7.1 (2026-12-23)

- **Bigger logo:** in the side menu and on the sign-in page, with the name below it.
- **Update with one button:** the steps now fit newer versions of Portainer, and say what to do when your stack has no
  webhook. `docker-compose.portainer.yml` is for a TransArr that shares a network with Radarr and Sonarr.

## 3.7.0 (2026-12-23)

- **Release notes:** Settings, About and backups shows what's new in your version, and what a newer version brings
  before you install it. After an update, a note in the menu takes you there.
- **Releases on GitHub:** every new version gets its own release page with the same notes.

## 3.6.0 (2026-12-23)

- **Update now:** install a new version from TransArr itself. Paste the webhook of your Portainer stack once under
  Update with one button. A backup is made first, and the page opens again when the new version is running.
- **Install new versions by itself:** a switch that does the same every morning. Off until you switch it on.
- **When an update doesn't arrive:** TransArr notices, says so and tells you what to do.

## 3.5.0 (2026-12-23)

- **New name and logo:** TransArr is now called TransAI. The GitHub project, the Docker image and your files keep the
  old name, so nothing has to be set up again.
- **Hebrew test clip:** making the clip again replaces the one with the old name.

## 3.4.1 (2026-12-23)

- **Check for updates:** a button in Settings, About and backups looks for a new version right away.

## 3.4.0 (2026-12-23)

- **Explanations in Settings:** the (i) beside every page and card says what it does and how to use it.

## 3.3.0 (2026-12-23)

- **Undo:** a subtitle that is replaced, fixed or deleted is kept for 30 days and can be put back.
- **Nightly check:** looks through the translated files you already have, with one button to fix what looks wrong.
- **Always up to date:** opening a movie or show checks its folder, so files changed elsewhere show up right away.
- **Failed titles:** each one says what went wrong and has buttons with the ways to solve it. A title can also start
  from another subtitle.
- **Pick the AI model for one title,** with its price before you start.
- **New versions:** TransArr tells you when one is out, and your NAS downloads it ready-made.

## 3.2.1 (2026-12-23)

- **A subtitle that doesn't fit the video:** the track inside the video is used instead of stopping.

## 3.2.0 (2026-12-23)

- **Translate again:** redo a movie or episode, fix the text direction of a file, or delete it, from one window.

## 3.1.1 (2026-12-22)

- **While a title is translating,** its lines are under the picture instead of beside it.

## 3.1.0 (2026-12-22)

- **New look:** Dim, Dark and Black themes, a side menu, and settings you can search.
- **Stats:** how much of your library is translated, activity, models and cost.
- **Monthly budget:** a warning, and a stop when the money for the month is spent.
- **Backup and restore** of your settings and history.
- **More to switch on:** subtitles from the sound, half-price batches, watching next first, comparing AI services, both
  languages in one file, lines in a third language, learning from your corrections, a check when a video is replaced,
  and what to do when a person's subtitle turns up later.
- **Clear history** in the queue.

## 3.0.0 (2026-12-21)

- **A new app:** your library as a wall of posters, bulk translation, a live queue, a page to check lines, and Hebrew
  that reads right on every player.
