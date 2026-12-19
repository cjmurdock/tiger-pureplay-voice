# Tiger reference

Say **"Tiger"** followed by a command. Speech is recognised offline on the CPU (Vosk), so it doesn't
touch the GPU or need the internet. Anything that doesn't start with "Tiger" and match a full command
is ignored, so talking about your 7 iron does nothing.

- **Aim and club** go through the Pureplay Accessory API: exact degrees, any club by name, aim at the
  pin, pick a club for a distance.
- **Everything else** presses the Pureplay hotkeys (mulligan, flyover, cameras, scorecard…), the same
  way JoyToKey does. JoyToKey can keep running alongside.
- **Callouts:** when a shot is set up, Tiger says who's up (in group play) and the distance.

> **Already using Tiger? To update:** open **Tiger Settings** and go to the **Updates** tab, then press **Update now** (or double-click **`update.bat`** in your Tiger folder). It downloads the latest version from GitHub, closes and restarts Tiger for you, and keeps your settings (`config.json`), your Pureplay pairing (`token.json`) and the speech model. Any new settings are added with their defaults, and the replaced files are backed up in `backups\`.
>
> **No Updates tab yet?** (copies from before 24 November 2026) Download **[Tiger_Update.bat](https://github.com/cjmurdock/tiger-pureplay-voice/releases/latest/download/Tiger_Update.bat)** (also on the [Releases page](https://github.com/cjmurdock/tiger-pureplay-voice/releases)) and double-click it. Running it from your Downloads folder is fine. It finds your Tiger folder, closes Tiger, updates it with the same rules, and starts Tiger again. If Windows warns about an unknown app, choose *More info*, then *Run anyway*. After that, use the Updates tab. <details><summary>Prefer to do it by hand?</summary>Close Tiger, download the ZIP (**Code > Download ZIP** on the GitHub page), open the `tiger-pureplay-voice-main` folder inside it, and copy **everything in it except `config.json`** into your Tiger folder, choosing *Replace* when Windows asks. Don't delete your old folder first: the speech model in `models\` isn't in the download. You don't need to run `setup.bat` again.</details>

## Setup (once)

1. Install Python 3.10+ from python.org if it isn't installed. Tick **Add python.exe to PATH**.
2. Copy this folder somewhere permanent, for example `C:\Tiger`.
3. Double-click **setup.bat**. It installs the packages, downloads the speech model and lists your mics.
4. Double-click **Tiger Settings.bat** and pick your mic on the Microphone tab (or, in **config.json**,
   set `"device"` under `"mic"` to part of your mic's name, for example `"TONOR"`; `null` means the
   Windows default mic).
5. In Pureplay, open **Settings > Accessories**:
   - **Allow apps from:** This PC
   - **Ask about new apps:** on (for the first connection)
   - **Let Apps Change Aim and Club:** on
   - Press Apply.
6. Start Pureplay, then **run_tiger.bat**. The first time, Pureplay shows an approval prompt for
   "Tiger Voice Control". Approve it **with aim and club control**. Tiger saves a token in `token.json`
   and won't ask again.

### Test before the mic arrives
`run_tiger.bat --type` lets you type commands instead of speaking (for example `seven iron` or
`aim left 3`, with the wake word optional). Add `--dry-run` to see which keys would be pressed
without pressing them.

### Start it with the sim
Add this line to your launcher .bat, after Pureplay starts:
```
start "Tiger" /min "C:\Tiger\run_tiger.bat"
```

## Commands

Start with **"Tiger"** and then ask naturally. Tiger listens for the words that matter and
ignores polite filler, so these all work the same:
"Tiger, seven iron" · "Tiger, give me a seven iron" · "Tiger, could you give me a seven iron please".

| What you want | Things you can say ("Tiger, …") |
|---|---|
| A club | give me a seven iron · can I get the driver · I'll hit a pitching wedge · let's go with a three wood · putter please |
| Club for a distance | what should I hit from one fifty · club for a hundred and twenty · what club for one oh five |
| Club for this shot | what club should I hit · what should I hit · club for the pin (putter on the green). Uses Pureplay's suggested club from the player's own bag when club suggestion is on |
| Pureplay's suggestion | suggest a club · reset the club |
| Step through the bag | next club · previous club · club up · club down |
| Nudge aim | aim left · aim a little right (1°) · aim a lot left (5°) · aim right three degrees · move it left ten |
| Aim at the cup | aim at the pin · aim at the flag · line me up on the flag |
| Reset aim | reset the aim |
| Mulligan | take a mulligan · mulligan · do over |
| Skip / fast forward | skip player · fast forward |
| Tee position | move the tee left · tee right |
| Cameras | do a flyover · fly to the ball · aim point · fly to the aim point · first person |
| Screens | show me the scorecard · heat map · green grid · ball trails · hud · weather · show FPS · full screen · shortcuts |
| Other | switch hands · mute |
| Questions | how far · what's the yardage · how am I doing · what club am I hitting |
| Lights (Home Assistant) | lights down · dim the lights · lights up |
| LED strip (Home Assistant) | lights on · lights off · lights blue · make the lights warm white · lights brighter · lights dimmer — "led", "strip" and "light strip" work too. "Lights up / lights down / dim the lights / brighten the lights" are the room-light presets (`light_entity`). |
| Lights to a set brightness (Home Assistant) | dim the lights to thirty percent · set the lights to forty five percent · turn the lights down to twenty percent · lights at sixty · bring the lights up to eighty percent · set the brightness to fifty percent · lights to half · full brightness — any 5% step from 5 to 100% (other numbers like "thirty three percent" work too if heard). Goes to the LED strip, or to `light_entity` if there's no strip. |
| Projector | projector on · turn on the projector · projector off · turn the projector off · shut down the projector — runs `projector.on_command` / `projector.off_command` from config.json (for example a script that switches a smart plug and the Windows displays). Empty = "The projector isn't set up in my config." |
| Music (Spotify) | play music · pause · stop the music · next song · skip this song · previous song · what's playing · who is this · music louder · turn the music down · music volume forty |
| Music, with Spotify connected | play my golf bangers (any playlist by name) · shuffle my chill playlist · play my liked songs · shuffle on · shuffle off · like this song |
| Tiger's voice | switch to Linda · use Mark · change your voice to Richard · let me hear Zira · next voice · what voices do you have |
| Voice speed / volume | talk faster · talk slower · slow down · speak up · louder · quieter · not so loud |
| Settings window | settings · open settings · show me the settings · close settings |
| Tiger itself | go to sleep · wake up · help |
| Questions about Pureplay | how do I change the green speed · what does spin axis mean · where is focus mode · how do I connect my launch monitor — see *Questions about Pureplay* below |
| The full steps of an answer | show the steps · show the steps on the side screen · next step · close the steps |
| What changed in the guide | what's new · what changed in the guide |
| Command list (this PDF) | show the commands · show me the voice commands · what can I say · close the commands — opens `docs/Tiger_Voice_Commands.pdf` in your PDF viewer; "close" closes just that tab or document |

Voice names are the ones installed on the PC (Tiger reads them at startup). Voice, speed and volume
changes are saved to config.json, so they stick. Speed moves one step and volume 10% at a time.

"Skip" on its own is still *skip player*; say "skip this song" for the music. "Louder" and "quieter"
on their own are Tiger's voice; add "music" for the music.

Plain left/right with no number nudges 2°. Numbers can be said the golf way ("one fifty",
"one oh five") or in full ("a hundred and fifty").

## Questions about Pureplay

Ask Tiger how to do something in Pureplay and it answers from the **Pureplay User's Guide** (and
the other Pureplay help articles, release notes included):
"Tiger, how do I change the green speed?" · "Tiger, what does spin axis mean?" ·
"Tiger, can I play with friends online?"

- Start the question with *how, what, where, why, when, is there* or *can I*. Questions that are
  already Tiger commands ("what club should I hit", "how far") still do what they always did.
- Tiger says the first steps. If there's more, it asks **"Want the full steps on the side screen?"**
  (or "on screen?" if you show them on the main screen). Say **yes** (or "main screen" / "side
  screen") and they appear in a window; say **"Tiger, close the steps"** to close it, or it closes
  by itself after 3 minutes. **"Tiger, next step"** reads the next few out loud instead.
- **"Tiger, what's new"** (or "what's in the latest release", "release notes") reads the newest
  Pureplay release notes and offers to show them in full. Pureplay posts its release notes on its
  Discord, not in its help center. Tiger checks for new ones every 3 hours, copied from Discord
  automatically (see *Release notes from Discord* below). If one hasn't come through, add it
  yourself: copy the post from Discord, then in Tiger Settings → **Answers** click
  **Add release notes...**, paste it and click **Save**. Tiger picks it up right away (no
  restart) and can answer questions from release notes too ("Tiger, what's the caddie?").
  **Remove the newest** takes the last one you pasted back out. With no release notes added, Tiger says what changed in
  the guide since it started keeping track, or, on a new install, which guide articles Pureplay
  updated in the last two weeks.
- **How it works:** Tiger keeps its own copy of the manuals (about 130 KB) and finds the best
  section with a plain keyword search. No AI and no graphics card are used, nothing runs while
  nobody's asking, and it works offline once it has its copy. Tiger downloads the guide from
  Pureplay's help center the first time it starts (a few seconds), checks for a new version when it
  starts and once a day, downloads only what changed, and keeps the last good copy if the internet is
  down. When Pureplay's list of keyboard shortcuts changes a
  key Tiger presses, Tiger tells you.
- **Speech:** after it hears "Tiger", Tiger also listens with an open vocabulary until the sentence
  ends, so it can understand questions. Speak clearly; the log (`tiger_log.txt`) shows what it heard.
- **Tiger Settings → Answers:** turn answers on or off; choose the manuals (the Pureplay guide,
  Tiger's own help, and the Spectrum Element launch monitor docs, which are off unless you turn them
  on); check for new versions now; choose whether to show the full steps (ask each time, always or
  never) and where (the main screen, beside the game, or a side screen); and press **Test** to see
  the steps window.
- **AI add-on (optional, off by default):** paste your own free **Google Gemini** API key (press
  **Get a free key** to get one from Google AI Studio) and tick **Use the AI add-on**. Tiger then
  sends the question and the few sections it found, and says a short answer in its own words. Each
  person uses their own key, so it's free and nobody's use counts against anyone else's. If the key
  is missing, wrong, or the free daily limit runs out, Tiger goes back to reading the manual itself.
  **Test** checks the key. **Model** can stay on *Automatic*; **List models** shows what your key can use. *Other (OpenAI-compatible API)* works with any service that speaks that
  API: give its address (for example `https://api.groq.com/openai/v1`), key and model.
- From a command window, `python tiger.py --update-manuals` downloads the latest manuals now.


### Release notes from Discord

Pureplay posts its release notes on its Discord server. Tiger's GitHub repository copies them
for everyone: a Discord server owned by whoever runs the repository *Follows* Pureplay's
announcement channels, so each new post is copied into a channel there. Every 3 hours the
**Pureplay release notes** GitHub Action (`.github/workflows/release-notes.yml`) has a bot read
that channel and saves the posts to `release_notes.json` on the `release-notes` branch, which
every Tiger downloads. No bot runs on anyone's PC, and no token is in Tiger. Setup, done once by
the repository owner:

1. In Discord, create a server (**+** → *Create My Own*) with a text channel, such as
   `pureplay-updates`.
2. In Pureplay's Discord, open each release-notes channel and click **Follow** (only shown on
   announcement channels), then pick your server and channel.
3. At <https://discord.com/developers/applications> click **New Application**. Under **Bot**,
   turn off *Public Bot*, turn on **Message Content Intent**, and click **Reset Token** to copy
   the token.
4. Under **OAuth2 → URL Generator**, tick *bot*, then *View Channels* and *Read Message
   History*. Open the URL it makes and add the bot to your server.
5. In Discord, turn on *Settings → Advanced → Developer Mode*, right-click the channel and
   choose **Copy Channel ID**.
6. In the GitHub repository, go to *Settings → Secrets and variables → Actions*. Add a
   **secret** `DISCORD_BOT_TOKEN` (the token) and a **variable** `DISCORD_CHANNEL_IDS` (the
   channel ID; separate several with commas).
7. Under **Actions → Pureplay release notes**, click **Run workflow** to test it.

## Tiger Settings window

Say **"Tiger, open settings"**, or double-click **Tiger Settings.bat** (or run
`python tiger.py --settings`). "Tiger, close settings" closes it and puts Pureplay back in front.

- **Voice:** choose **Windows voices** (built in) or **Azure voices** (Microsoft's neural voices;
  see *Azure voices* below). Double-click or press **Preview** to hear one with the line in the box,
  then **Use this voice**. **Speed** and **Volume** save as you move them.
- **Microphone:** pick the mic, talk and watch the level bar, then **Use this microphone**. The
  slider below it is `min_confidence`. **Wake word:** type a new one and press **Check and use**.
  It must be one word, not a word Tiger's commands use, and known to the speech model (checked);
  common or golf words ("hey", "caddie") get a warning because they come up in normal talk. A
  running Tiger is restarted so the new word works straight away (`wake_word` in config.json).
- **Wedges by loft:** "Tiger, give me the fifty six", "the sixty", "fifty two degree", "the
  fifty four wedge" (any loft 44–64). Tiger picks the club whose Pureplay name has that loft in
  it ("56°", "SW 56", "Vokey 58.08"), so two sand wedges (a 54 and a 58) are told apart. If no
  name has it, it uses a club you named with that loft on the Bag tab, then the usual wedge
  (44–49 pitching, 50–53 gap, 54–57 sand, 58–64 lob) if your bag has just one of those. Tiger
  answers "Fifty six degree." "What am I hitting" says the loft too. Tip: put the loft in each
  wedge's name in Pureplay's bag.
- **Bag:** your clubs. **Bag for** at the top picks whose bag you're editing: the default
  bag, or a player (by Pureplay name: names with a "say it as" name, a bag of their own, or seen
  this session). Saving a player's bag gives them their own; **Use the default bag** removes it.
  When a player is up, Tiger uses their own bag (carries and own names), else the default. So
  "rescue" can be one player's 4 hybrid and another's 3 hybrid.
- **New players:** the first time a player on this PC is up and has no bag in Tiger, Tiger asks
  "<name>, I haven't seen you before. Want me to save your bag? Say yes or no." For about 20
  seconds a plain "yes" or "no" answers (no wake word needed; "Tiger, yes" works too). Yes saves
  their bag from Pureplay: their clubs with the default bag's carries, and Pureplay club names
  you can say (like "Big Dog") as their own names. No is remembered (`bag_offer_declined`).
  Players on other sims aren't asked. Turn it off on the Status tab (`bag_offer`).
- **Tiger Settings opens with Tiger** (Status tab: "Open Tiger Settings whenever Tiger starts",
  `settings_on_start`, on by default). Only one Tiger Settings window ever opens. **Carry** (yards, `carry_yards`) is used when Pureplay's club suggestion is
  off or you ask about a distance other than the one you have; blank means you don't carry that
  club. **Also call it** (`club_names`) adds your own names, separated by commas: "56 degree,
  fifty six" on the sand wedge makes "Tiger, give me the 56 degree" work; "rescue" on a hybrid,
  "flat stick" on the putter. Digits and ° are read out ("56°" = "fifty six degree"). A name
  that's only a number ("fifty six") is ignored next to other numbers or in a distance question,
  so "what should I hit from one fifty six" still asks about 156 yards; "56 degree" is the safest
  kind of name. Names already used by another club or by a command (like "left") are refused.
  **Add a club** shows clubs not in the list (1 iron, 2/6/8 wood, 7–9 hybrid); **Reset to Tiger's
  bag** puts back the standard clubs and distances. Your bag is yours: updates never change it.
- **Players:** how Tiger says each Pureplay player's name (`player_names`), e.g. "cjmurdock" → "Cameron"
  in "you're up" and the score. Names appear once Tiger has seen them; **Test** says "<name>, you're up."
- **Music:** turn music control on, set the **music volume** and how far it's **turned down**
  while someone talks, choose what turns it down (the wake word, Tiger talking, Pureplay voice chat),
  pick Pureplay's voice-chat sound channel, and connect Spotify for playlists. See *Music* below.
- **Status:** whether Tiger is running, how it's paired with Pureplay, **Re-pair Tiger**, and
  buttons to open the Tiger folder and config.json. **Start Tiger** runs `run_tiger.bat` if it isn't
  running.
- **Updates:** checks GitHub when the window opens ("Updates (new)" on the tab means there's one).
  **Update now** closes Tiger, installs the update (keeping config.json, token.json and the speech
  model, and adding any new settings with their defaults), starts Tiger again, and saves the
  replaced files in `backups\`. `update.bat` does the same from a command window.

Everything is saved to config.json straight away, changing only that setting, with the previous file
kept as `config.backup.json`. A running Tiger checks config.json every second and uses the new voice
or mic without restarting (the wake word needs a restart, which the Microphone tab does for you). If config.json has a typo, Tiger
keeps its last good settings and the window shows where the mistake is.

## Azure voices

Microsoft's Azure neural voices are much more natural than the Windows ones. Setup (about 10 minutes):

1. Create a free account at azure.microsoft.com (a card is asked for to verify you; the free tier
   doesn't charge).
2. In portal.azure.com: **Create a resource** → search **Speech** → create it with any resource group,
   a region near you (e.g. Canada Central, West US 2) and the **Free F0** pricing tier.
3. Open it → **Keys and Endpoint** → copy **KEY 1** and the **Location/Region** (e.g. `canadacentral`).
4. Tiger Settings → Voice → **Azure voices** → paste key and region → **Connect**.
5. Pick a voice → **Preview** → **Download voice library** → **Use this voice**.

**The voice library:** every sentence Tiger can say (fixed replies, club names, distances 1–600,
aim 1–45°, scores, "<name>, you're up." for each player…, about 4,000 sentences and 90,000 characters)
saved as WAV files in `voices\azure\<voice>\speed<step>\`, so lines play instantly and offline.
Downloading asks Azure for 40 sentences at a time with long pauses between them and cuts the audio at
the pauses. Each voice and speed has its own library (volume is applied on the PC). A line that isn't
in the library is fetched the first time it's said (3-second limit) and kept; if Azure can't be reached
or the key is wrong, Tiger says it with the Windows voice instead and says why once in its window. New
player names are fetched in the background the first time they're seen. The free F0 tier covers
500,000 characters a month of the regular neural voices (HD voices aren't included). `voices\` is kept
by updates and isn't on GitHub. Voices with a library can be chosen by voice too ("Tiger, switch to
Liam"); Tiger reads that list when it starts.

## Music (Spotify)

Tiger plays and controls **Spotify on the sim PC** (through the sim speakers) and turns the music
down whenever someone needs to be heard, then fades it back up. The music keeps playing; only
Spotify's volume in the Windows volume mixer changes, never Pureplay's. Turn it on in
**Tiger Settings → Music**.

**Turning the music down ("ducking")** happens:
- the moment Tiger hears its wake word, so the rest of the command is easier to hear,
- while Tiger talks (Tiger waits a quarter of a second for the music to dip first),
- while Pureplay's **party voice chat** has sound (pick its channel once, below).

It comes back up about a second after the last of these ends. **Music volume** sets Spotify's level
in the mixer (Tiger keeps it there), and **Turn it down to** is the ducked level as a share of it.
The **Test** button has Tiger say a line so you can hear the dip.

**Voice chat:** Windows gives each program one or more sound channels. Open the Music tab while
someone in your party is talking and watch the list: the Pureplay line that jumps with their voice is
voice chat. Select it and press **This is voice chat**. If Pureplay has only one channel, voice chat
is mixed with the game sound and can't be picked out; leave it unset (ball strikes and crowd noise
would otherwise turn the music down too).

**Without connecting Spotify** (any account): play, pause, next and previous use the Windows media
keys, "what's playing" reads Spotify's window title, and music volume and ducking work. If Spotify
isn't open, "play music" opens it.

**Connecting Spotify** (Premium only; Spotify's rule since February 2026) adds playlists by name,
shuffle, liked songs, and always playing on this PC (moving playback here from a phone):
1. Go to https://developer.spotify.com/dashboard, sign in with your Spotify account and press
   **Create app**. Any name and description. **Redirect URI:** `http://127.0.0.1:8898/callback`
   (exactly). Tick **Web API**, agree, **Save**.
2. Open the app's **Settings** and copy the **Client ID**.
3. Tiger Settings → Music → paste it → **Connect**. Approve Tiger in the browser page that opens.

Tiger then fetches your playlist names (again every 30 minutes) and adds them to what it listens
for, so "Tiger, play my golf bangers" works. Emoji and symbols in names are ignored, and "90s" is
said "nineties". The sign-in is saved in `spotify_token.json` (kept by updates, never on GitHub).
**Disconnect** removes it. There's no client secret: Tiger signs in with PKCE.

## Settings (config.json)

- **`carry_yards`**: your carry distance for each club. Only a backup: with Pureplay's club
  suggestion on, "what club should I hit" (and "what should I hit from N" when N is the distance you
  have) uses Pureplay's suggestion from the player's own bag. These numbers are used for other
  distances and when suggestion is off. Club names are
  `Driver`, `Wood3`, `Hybrid4`, `Iron7`, `PitchingWedge`, `GapWedge`, `SandWedge`, `LobWedge`.
- **`settings_on_start`** (true), **`bag_offer`** (true), **`bag_offer_declined`** (players who
  said no; never changed by updates).
- **`player_bags`**: per-player bags, e.g. `{"@Chase M": {"carry_yards": {...}, "club_names":
  {...}}}` (set on the Bag tab; never changed by updates).
- **`club_names`**: your own names for clubs, e.g. `{"SandWedge": ["56 degree", "fifty six"]}`
  (set on the Bag tab). Updates never add to or change `carry_yards` or `club_names`.
  The numbers in it are placeholders, so replace them with yours.
- **`announce`**: `your_turn` and `distance_on_turn` are the callouts when a shot is set up.
  Set `shot_result` to `true` for "Carry 152. 18 to go." after each shot.
- **`voice.name`**: which Windows voice Tiger speaks with (`null` for the Windows default). Easiest
  in Tiger Settings. From the command line: `python tiger.py --list-voices`, then put the name here
  (for example `"Zira"` or `"Mark"`), and try one with
  `python tiger.py --voice Zira --say "Seven iron. One fifty to the pin."` If the named voice isn't
  installed, Tiger uses the Windows default and says so in its window.
- **`voice.rate`**: speaking speed (about 180 is normal; 220 is brisk).
- **`voice.volume`**: 0.1 to 1.0.
- **`voice.engine`**: `"windows"` or `"azure"`; **`voice.azure_voice`**: the Azure voice id (e.g.
  `"en-CA-LiamNeural"`); **`azure.key`**, **`azure.region`**: your Speech resource's key and region.
  The key is private: don't share your config.json.
- **`player_names`**: `{"Pureplay name": "name to say"}`, e.g. `{"cjmurdock": "Cameron"}`.
- **`voice.confirm_hotkeys`**: `"beep"`, `"voice"` (says the action) or `"none"`.
- **`min_confidence`**: default 0.85. Raise it if Tiger acts on things you didn't say, lower it
  (e.g. 0.7) if it ignores you. Copies set up before 2026-12-01 had 0.55, which let room
  conversation through; Tiger raises an untouched 0.55 to 0.85 once (and notes that with
  `min_confidence_updated`). Tiger also ignores a wake word with more than 4 words in front of it
  or more than 13 after it, since real commands are short.
- **`hotkeys`**: change these if you rebind keys in Pureplay. Combos look like `"ctrl+m"`.
- **`units`**: `"yards"` or `"metres"`.
- **`game_window_title`**: Tiger brings the Pureplay window to the front before pressing keys. If keys
  don't land, run `python tiger.py --list-windows` and put part of Pureplay's window title here.
- **`home_assistant`**: set `enabled` to true, plus your URL, a long-lived access token (HA profile >
  Security) and the light entity. `auto_dim_on_round_start` dims the room when a round starts.
  `led_entity` is the LED strip (e.g. `light.sim_led_strip`); leave it empty if you don't have one.
  Strip colours: red, green, blue, white, warm white, yellow, orange, purple, pink, magenta, teal, cyan.

- **`answers`**: `enabled` (true); `sources` (`pureplay`, `tiger`, `spectrum`: which manuals to
  search); `show_steps` (`"ask"`, `"always"` or `"never"`); `screen` (`"main"` or `"side"`);
  `side_monitor` (Windows' name for the side screen, e.g. `"\\.\DISPLAY2"`; empty = any screen
  but the game's); `announce_updates` (true); `min_confidence` (0.6, for questions);
  `close_after_s` (180). Downloaded manuals are kept in the `manuals\` folder, which updates
  never touch.
- **`ai`**: `enabled` (false); `provider` (`"gemini"` or `"openai"`); `api_key`; `model` (empty, or a name Gemini doesn't have, =
  pick the newest free Gemini Flash model); `base_url` (for `"openai"`). The key is private: don't
  share your config.json.

- **`music`**: `enabled`; `volume` (Spotify's mixer level, %); `duck_to` (% of that while ducked);
  `duck_on_wake_word`, `duck_while_tiger_talks`, `duck_for_chat`; `chat_channel` (set in the Music
  tab); `chat_threshold` (how loud voice chat must be, 0–1, default 0.04); `fade_down_s`,
  `fade_up_s`, `hold_s` (timings in seconds); `spotify_client_id`; `spotify_device` (a Spotify
  Connect device name to play on instead of this PC; empty means this PC).

## Troubleshooting

- **"Approve … on the Pureplay screen" keeps appearing:** approve it within 60 seconds. If you
  removed Tiger in Settings > Accessories, delete `token.json` and restart.
- **"I'm paired read only" / a "Read only" tag next to Tiger in Settings > Accessories:** Tiger was
  approved read-only, so it can read the game (distance, score) but not change aim or club. Click
  **Remove** next to it in Pureplay's Settings > Accessories, then press **Re-pair Tiger** on the
  Status tab of Tiger Settings and choose **Aim and club** before **Allow**. (By hand: close Tiger,
  delete `token.json`, start Tiger again.) Nothing extra needs installing, because the
  API is built into Pureplay.
- **"Pureplay won't let me change aim or club":** Tiger has control permission but *Let Apps
  Change Aim and Club* is off. Turn it on in Settings > Accessories.
- **Tiger Settings doesn't open:** run the Python installer again, choose **Modify** and tick
  **tcl/tk and IDLE**.
- **It doesn't hear you:** watch the level bar on the Microphone tab of Tiger Settings, check the mic
  with `python tiger.py --list-mics`, raise the mic level in
  Windows Sound settings, and run with `--debug` to see everything it hears.
- **Hotkeys don't work but aim/club do:** Pureplay probably wasn't the active window. See
  `game_window_title` above.
