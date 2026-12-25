import type { HelpText } from "../components/Help";

/** What the info button beside every title in Settings says. A Card can't be made without one. */
export const PAGE_HELP = {
  general: { what: "The languages TransAI works with, and the colours of the app.", how: "Pick the language you want subtitles in first. Everything here is saved as you change it." },
  connections: { what: "The other apps TransAI works with. Radarr and Sonarr tell it which movies and shows you have. The rest are optional.",
    how: ["Connect Radarr, Sonarr, or both: type the address and API key and press Test and save.", "If titles show up but their videos can't be found, use Path mapping.", "Add Bazarr, Plex, Jellyfin or Overseerr if you use them."] },
  services: { what: "The AI that does the translating. The first service in the list does the work. The next ones step in when it fails, or when a line doesn't pass the checks.",
    how: ["Press Add a service, choose a provider and paste its API key.", "Press Test to see that it answers.", "With more than one, use the arrows to choose which goes first."] },
  output: { what: "How finished subtitle files are named, saved and looked after, and which subtitles are used to translate from.", how: "The settings you have suit most players. Change something only when a player shows subtitles wrong, or you want an extra file." },
  automation: { what: "Lets TransAI translate on its own, with limits so it doesn't spend more than you want.", how: ["Try a few titles by hand first, to see that you like the result.", "Switch on Translate automatically, with a small number per run.", "Set a monthly budget if you want a hard limit."] },
  notifications: { what: "Messages on your phone or computer when a title is ready or something needs you.", how: "Set up Telegram, Discord or both, then choose under What to send which messages you want." },
  quality: { what: "How carefully titles are translated, and which words are always translated your way.", how: "Start with How much to read first. Add names and terms when you see the same word translated wrong." },
  security: { what: "Who can open TransAI, and the key other apps use to talk to it.", how: "Create a login if anyone else can reach this address. The API key is only needed for other apps." },
  system: { what: "Which version you run, whether everything it needs is there, and copies of your settings.", how: "Look here when something doesn't work, and make a backup before a big change." },
} satisfies Record<string, HelpText>;

export const HELP = {
  // general
  languages: { what: "Translate to is the language you want to read. Translate from is what TransAI may start with, in order of preference.",
    how: "Add your language under Translate to. Under Translate from, put the language you trust most at the top: the first one a title has a subtitle in is used." },
  look: { what: "The colours of the whole app, for everyone who opens it.", how: "Press a theme and it changes right away. Dim is easiest on the eyes, Black suits OLED screens." },
  // connections
  radarr: { what: "Fills your library with your movies, and tells TransAI where their files are.", how: ["In Radarr, open Settings, General and copy the API key.", "Type Radarr's address here, for example http://192.168.1.10:7878, and paste the key.", "Press Test and save. Your movies appear after the next library sync."] },
  sonarr: { what: "Fills your library with your shows and episodes, and tells TransAI where their files are.", how: ["In Sonarr, open Settings, General and copy the API key.", "Type Sonarr's address here, for example http://192.168.1.10:8989, and paste the key.", "Press Test and save. Your shows appear after the next library sync."] },
  mapping: { what: "Tells TransAI that a folder in Radarr or Sonarr, such as /data/movies, is the same folder it sees as /media/movies. Without it, videos can't be found when the names differ.",
    how: ["Connect Radarr or Sonarr first.", "Press Detect automatically. It compares real files on both sides.", "Press Use this mapping. If nothing is found, add it by hand."] },
  bazarr: { what: "Tells Bazarr when TransAI has saved a subtitle, so Bazarr doesn't download one for the same title.", how: "Only if you use Bazarr. In Bazarr, open Settings, General and copy the API key. Paste it here with Bazarr's address and press Test and save." },
  plex: { what: "Asks Plex to look at a title again after its subtitle is saved, so the subtitle shows up right away. It also shows what you're about to watch, for Watching next first.",
    how: ["In Plex, open any movie, choose Get Info, then View XML.", "Copy the token from the end of that address, after X-Plex-Token=.", "Paste it here with Plex's address and press Test and save."] },
  jellyfin: { what: "Asks Jellyfin or Emby to look at a title again after its subtitle is saved, so the subtitle shows up right away. It also shows what you're about to watch, for Watching next first.",
    how: "In Jellyfin, open Dashboard, API Keys and press +. Paste the key here with Jellyfin's address and press Test and save." },
  overseerr: { what: "Shows TransAI which titles people asked for in Overseerr or Jellyseerr, so those can be translated first.", how: "Copy the API key from Settings, General in Overseerr and press Test and save here. Then switch on Watching next first under Automation." },
  webhooks: { what: "Lets Radarr and Sonarr tell TransAI about a new download at once. Without it, new files are found at the next library sync.",
    how: ["In Radarr or Sonarr, open Settings, Connect and add a Webhook.", "Switch on On File Import and On File Upgrade.", "Paste the address from here and save."] },
  new_titles: { what: "Decides whether a movie or show that is new in your library may be translated automatically.", how: "Leave it on to translate everything new. Switch it off to choose title by title, with the switch on the title's own page. It only matters when automatic translation is on." },
  // AI services
  half_price: { what: "Sends a whole title as one job at half the normal price. In return you wait: often up to an hour, sometimes up to a day.", how: "Choose Automatic translations and Translate many, so titles you start yourself still come right away. It works when your first service is OpenAI, Anthropic or Gemini." },
  listen: { what: "Makes a subtitle for a title that has none, by listening to the video and writing down what is said. That text is then translated.",
    how: "Choose When I press the button on a title, then use Make subtitles from the sound on that title's page. It needs an OpenAI service, or the address of your own speech-to-text server. Look the result over, because names can be wrong." },
  recommend: { what: "Says which of your models is the best quality, the best value and the cheapest, and why. Your blind tests count most, then how many lines needed a look on your library, then a published language score and the price.",
    how: ["Read the reason under each one, and press Use it to make it your usual model.", "Press Start a blind test and pick a title you know well. You see the price first.", "Read the lines and choose the letter that sounds best. Then the names are shown, and the recommendation follows your choice."] },
  compare: { what: "Lets two or more of your services translate the same scene, so you can see which one you like best and what each costs.", how: "Add at least two services and leave this on. Open a translated title's check page and press Compare services on this scene. Nothing in your subtitle files changes." },
  // subtitle files
  file: { what: "How the subtitle file is saved: its format, its name, and how long a line may be.", how: "SRT works on every player. If punctuation is on the wrong side, press Test your screens. If letters show up as question marks on an old TV, switch on the UTF-8 marker." },
  dual: { what: "Saves an extra subtitle with the original and the translation on screen together.", how: "Switch it on and pick the file with dual in its name in your player. For titles that are already done, run Save finished subtitles again in Tasks." },
  checkup: { what: "Looks through the translated subtitles in your library every night and lists the ones that will look wrong on screen. It uses no AI and changes nothing by itself.", how: "Leave it on. When it finds something, open Tasks: one button fixes them all, and It's fine leaves a file alone." },
  undo: { what: "Saves a copy of a subtitle before TransAI replaces, fixes or deletes it for you, so you can change your mind.", how: "Leave it on. Press Put it back in the message right after, in the title's translate window, or in Tasks. Copies are removed after the number of days you set." },
  source: { what: "Decides which subtitle a translation starts from, and what happens with sound descriptions such as [door slams].", how: "Choose what to do with sound descriptions. Keep Check the timing first and Take exact times from inside the video on, so the lines come at the right moment." },
  // automation
  automatic: { what: "Looks for titles without a subtitle in your language and translates them on a schedule. It never replaces a file that is already there.", how: ["Switch on Translate automatically.", "Choose how often it looks.", "Start with a few translations per run, because each one uses your paid service."] },
  wait: { what: "Gives Bazarr time to find a subtitle made by a person before you pay for a translation. The hours count from when the movie or episode arrived.", how: "Set the hours for movies and for episodes. With 0, there is no waiting. One title can have its own time on its page." },
  watching: { what: "Puts what you're about to watch, or what someone asked for, at the front of each automatic run.", how: "Connect Plex, Jellyfin or Overseerr under Connections, switch this on, and choose how many episodes ahead to translate." },
  human: { what: "Decides what happens when Bazarr finds a subtitle made by a person after TransAI already translated the title.", how: "Choose Ask me to decide on the title's page each time, or Keep the one made by a person to have it done for you." },
  upgrade: { what: "Checks that the subtitle still fits when Radarr or Sonarr swaps a video for a better copy.", how: "Choose Check to get a note in the Log, or let TransAI correct the timing by itself. It's free and takes up to a minute per title." },
  budget: { what: "Adds up what all translations cost this month and stops when your limit is reached.", how: "Switch it on, type an amount, and choose whether only automatic translation stops or everything does. The Stats page shows how much is left." },
  // notifications
  telegram: { what: "Sends messages to your Telegram from a bot of your own.", how: ["In Telegram, open @BotFather, send /newbot and copy the token.", "Send your new bot any message.", "Paste the token here, press Find my chat and pick your chat.", "Press Turn on and send a test."] },
  discord: { what: "Sends messages to a channel on your Discord server.", how: ["In the channel's settings, open Integrations, Webhooks and make a new webhook.", "Copy its URL and paste it here.", "Press Turn on and send a test."] },
  what_to_send: { what: "Decides which messages you get in Telegram and Discord.", how: "Keep A title failed and Something needs you on, so you don't miss a problem. Switch off the rest if it gets too much." },
  link: { what: "The address behind the button in each message, which opens the title in TransAI.", how: "Use the address your phone reaches TransAI at, for example http://192.168.1.10:8787. An address with localhost only works on this computer." },
  // quality
  context: { what: "How much of the story the AI sees while it translates. More gives better names, jokes and he or she, and costs more.", how: "Pick the level you want for most titles. When you translate many titles, you see the price of each level first and can choose another one." },
  instructions: { what: "Your own wishes, sent along with every translation, such as the tone or how to handle swearing.", how: "Write them in plain words, for example: Keep it casual, the way people talk. For one title only, write it on that title's page. Proofreading adds a second pass and about doubles the cost." },
  learned: { what: "Notices when you correct the same word the same way more than once, and offers to always translate it like that.", how: "Correct lines on the check page as usual. When a suggestion appears here, check the original word and press Add to names and terms, or Not now." },
  glossary: { what: "A list of names and words that are always translated the way you write them.", how: "Type the original and your translation, choose whether it counts everywhere or for one title, and press Add term. It counts for new translations. Finished subtitles don't change by themselves." },
  tuning: { what: "Technical settings for how lines are sent to the AI and how often a bad line is tried again.", how: "Leave these as they are unless something goes wrong. If many lines fail, try fewer lines per request." },
  // access
  login: { what: "Asks for a username and password before anyone can open TransAI.", how: "Type a username and password and press Create login. Later you can switch the login on or off here." },
  api_key: { what: "A secret key that lets other apps, such as a script or a dashboard, talk to TransAI.", how: "Press Show key and copy it to the other app. Keep it private. If you make a new key, the old one stops working, also in the webhook addresses you gave Radarr and Sonarr." },
  // about
  about: { what: "Shows your version, whether a newer one is out, and whether TransAI can reach your media folder and read videos.", how: "A red line tells you what to fix. Press Check for updates to look for a new version right away. When there is one, the steps to update appear here, or the Update now button if you set it up below." },
  update_link: { what: "Lets TransAI ask Portainer to install a new version, so you can update from here. It makes a backup first.", how: ["In Portainer, open the stack of TransAI, copy the link beside Webhook and paste it here.", "A stack with an Editor tab has no webhook in Portainer's free edition. Follow these steps opens the guide that shows how to make it again from GitHub.", "When a new version is out, press Update now at the top of this page.", "To never think about it, switch on Install new versions by itself."] },
  backups: { what: "Saves your settings, AI services, history, names and terms in one file. Your subtitle files are not in it.", how: "Leave the schedule on, and press Back up now before a big change. Download a copy to keep it somewhere else. Restore replaces everything TransAI knows with that backup. Keep the .secret_key file from the config folder with it, or you'll have to type your API keys again." },
} satisfies Record<string, HelpText>;
