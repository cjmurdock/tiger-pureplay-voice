"""Tiger: voice control for Pureplay golf."""
import argparse
import asyncio
import json
import subprocess
import logging
import os
import sys
import threading
import time

from . import config_store, keys
from .config_store import ConfigError
from .commands import Vocabulary, Command, MAX_COMMAND_WORDS, club_spoken, pick_club_for, number_phrases, spoken_number
from .commands import loft_in_name, loft_spoken, standard_wedge, NAMED, named_club
from .commands import plain_answer, club_name_words, CLUB_LOOKUP, DEFAULT_CARRY_YARDS, check_club_names
from .pureplay_api import PurePlayClient, ApiError
from . import music, manual, ai, screens
from .commands import manual_question, release_question
from .spotify_web import SpotifyWeb, SpotifyError, speakable

log = logging.getLogger("tiger")
heard_log = logging.getLogger("tiger.heard")
LOG_FILE = "tiger_log.txt"
FOLLOWUP_S = 5      # after "Tiger" alone (or an unfinished command), keep listening this long
FOLLOWUP_MAX_WORDS = 4   # only a short start ("tiger", "tiger turn the") waits for the rest
DEFAULT_MIN_CONFIDENCE = 0.85
OLD_DEFAULT_MIN_CONFIDENCE = 0.55   # before 2026-12-01; acted on mumbled room conversation

M_TO_YD = 1.09361
M_TO_FT = 3.28084

BLOCKER_WORDS = {
    "shot_in_progress": "the ball's still moving",
    "not_in_play": "there's no round in play",
    "interrupted": "the game is between phases",
    "not_your_turn": "nobody is up",
    "awaiting_decision": "the game is waiting on a ruling",
    "controls_disabled": "turn on Let Apps Change Aim and Club in Pureplay's Accessories settings",
}


def azure_settings(cfg):
    az = cfg.get("azure") or {}
    return {"key": az.get("key", ""), "region": az.get("region", ""),
            "voice": (cfg.get("voice") or {}).get("azure_voice", "")}


def azure_voice_entries(base_dir, cfg):
    """Azure voices Tiger can switch to by name: those with a library here, plus the current one."""
    from .voice_library import downloaded_voices, load_voice_list
    keep = set(downloaded_voices(base_dir)) | {(cfg.get("voice") or {}).get("azure_voice")}
    return [{"name": v["name"], "description": f"Azure: {v['id']}", "engine": "azure", "id": v["id"]}
            for v in load_voice_list(base_dir) if v["id"] in keep]


class Tiger:
    def __init__(self, cfg, base_dir, speaker, dry_run=False, voices=None):
        self.cfg = cfg
        self.base_dir = base_dir
        self.speaker = speaker
        self.dry_run = dry_run
        self.voices = voices or []          # [{'name': 'Linda', 'description': ...}, ...]
        self.spotify = SpotifyWeb(base_dir)
        self.playlists = self.spotify.cached_playlists()   # [{name, uri}], refreshed online
        self.ducker = None                  # music.Ducker, set in main()
        self._followup = None               # (unfinished wake-word sentence, deadline)
        self._loft_player = None            # player whose bag a loft is being looked up in
        self._question = None               # (kind, data, deadline): a yes/no Tiger asked
        self._bag_asked = set()             # players asked about saving their bag this session
        self._playlists_checked = 0
        self._spotify_token_mtime = None
        self.vocab = Vocabulary.build(cfg.get("wake_word", "tiger"),
                                      [v["name"] for v in self.voices],
                                      [p["name"] for p in self.playlists],
                                      cfg.get("club_names") or {},
                                      cfg.get("player_bags") or {})
        self.listener = None                # set once the mic is open
        self.manuals = manual.Manuals(base_dir, enabled_sources(cfg))   # "Tiger, how do I ..."
        self.ai = ai.Helper()               # optional AI add-on for answers (own API key)
        self.ai.configure(cfg)
        self._answer = None                 # the last manual answer: steps on screen, next step
        self._manual_task = None
        self._manual_checked = 0.0
        self._steps_file = os.path.join(base_dir, manual.MANUALS_DIR, "steps_now.json")
        self._release_hint_said = False
        self.input_mode = "mic"
        self._cfg_mtime = config_store.config_mtime(base_dir)
        self._cfg_error = None
        self._last_message = ""
        self._api_task = None
        self.sleeping = False
        self.players_seen = []              # Pureplay player names seen this session
        self._prefetched = set()
        self.announced_shots = set()
        self.api = PurePlayClient(cfg["pureplay"]["host"], cfg["pureplay"]["port"],
                                  cfg["pureplay"].get("client_name", "Tiger Voice Control"),
                                  os.path.join(base_dir, "token.json"),
                                  on_event=self.on_event, on_status=self.status)
        self.queue = None
        self.loop = None
        for name, combo in cfg["hotkeys"].items():
            keys.parse_combo(combo)   # fail fast on a typo in config.json

    # ---------- plumbing ----------
    def status(self, text):
        print(f"[Tiger] {text}")
        self._last_message = text

    def submit_text(self, text, conf, free=None):
        """Called from the listener thread. free = what the open-vocabulary recogniser heard."""
        self.loop.call_soon_threadsafe(self.queue.put_nowait, (text, conf, free))

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self._api_task = asyncio.create_task(self.api.run_forever())
        asyncio.create_task(self.housekeeping())
        if self.cfg.get("settings_on_start", True) and not self.dry_run and \
                not keys.find_exact_window("Tiger Settings"):
            self.open_settings_window()               # Tiger Settings opens with Tiger
        while True:
            text, conf, free = await self.queue.get()
            await self.handle_text(text, conf, free)

    def units_distance(self, metres):
        if self.cfg.get("units", "yards") == "metres" or self.cfg.get("units") == "meters":
            return metres, "metres"
        return metres * M_TO_YD, "yards"

    # ---------- settings: live reload, saving, status for the Settings window ----------
    async def housekeeping(self):
        """Once a second: pick up config.json changes, handle Settings window requests and
        write status.json so the Settings window can show what Tiger is doing."""
        last_status = 0
        while True:
            try:
                self.reload_config_if_changed()
                req = config_store.take_request(self.base_dir)
                if req:
                    await self.handle_request(req)
                self.maybe_refresh_playlists()
                self.maybe_update_manuals()
                self.manuals.reload_if_changed()            # release notes added in Tiger Settings
                if time.monotonic() - last_status >= 2:
                    last_status = time.monotonic()
                    await asyncio.to_thread(config_store.write_status, self.base_dir,
                                            self.status_snapshot())
            except Exception:
                log.exception("Housekeeping failed")
            await asyncio.sleep(1)

    def status_snapshot(self):
        return {
            "running": True,
            "connected": self.api.connected.is_set(),
            "control": self.api.has_control,
            "read_only": self.api.is_read_only,
            "pairing_pending": self.api.pairing_pending,
            "voice": self.speaker.active_voice,
            "voice_setting": self.cfg.get("voice", {}).get("name"),
            "mic": self.listener.describe_device() if self.listener else
                   ("typing (--type)" if self.input_mode == "type" else None),
            "sleeping": self.sleeping,
            "config_error": self._cfg_error,
            "message": self._last_message,
            "players": self.players_seen,
            "music": self.music_status(),
            "manuals": {src: self.manuals.info(src) for src in manual.SOURCES},
            "manuals_updating": self.manuals.updating,
            "ai": {"on": self.ai.client is not None, "error": self.ai.last_error},
        }

    def reload_config_if_changed(self):
        mtime = config_store.config_mtime(self.base_dir)
        if mtime is None or mtime == self._cfg_mtime:
            return
        self._cfg_mtime = mtime
        try:
            new = config_store.load_config(self.base_dir)
            for combo in (new.get("hotkeys") or {}).values():
                keys.parse_combo(combo)
            if "hotkeys" not in new or "pureplay" not in new:
                raise ConfigError("config.json is missing its hotkeys or pureplay section.")
        except (ConfigError, ValueError, KeyError) as e:
            if str(e) != self._cfg_error:
                self.status(f"{e} Still using the previous settings.")
            self._cfg_error = str(e)
            return
        self._cfg_error = None
        self.apply_config(new)

    def apply_config(self, new):
        old = self.cfg
        self.cfg = new
        ov, nv = old.get("voice", {}), new.get("voice", {})
        if any(ov.get(k) != nv.get(k) for k in ("name", "rate", "volume", "enabled", "engine",
                                                "azure_voice")) or old.get("azure") != new.get("azure"):
            self.speaker.configure(voice_name=nv.get("name") or "", rate=nv.get("rate", 190),
                                   volume=nv.get("volume", 1.0), enabled=nv.get("enabled", True),
                                   engine=nv.get("engine", "windows"), azure=azure_settings(new))
            print("[Tiger] Voice settings updated.")
            self._prefetched.clear()
        if (old.get("mic") or {}).get("device") != (new.get("mic") or {}).get("device"):
            if self.listener is not None:
                self.listener.set_device((new.get("mic") or {}).get("device"))
                print("[Tiger] Switching microphone.")
        if (old.get("club_names") or {}) != (new.get("club_names") or {}) or \
                (old.get("player_bags") or {}) != (new.get("player_bags") or {}):
            self.rebuild_vocab()            # your own club names, from Tiger Settings > Bag
            self.status("Club names updated.")
        if old.get("answers") != new.get("answers"):
            self.manuals.set_enabled(enabled_sources(new))
            if self.listener is not None:
                self.listener.free_speech = answers_on(new)
        self.ai.configure(new)
        if old.get("wake_word") != new.get("wake_word"):
            self.status("The wake word changes the next time Tiger starts.")

    def save(self, changes):
        """Save settings changed by voice, keeping the rest of config.json as it is."""
        try:
            new = config_store.update_config(self.base_dir, changes)
        except (ConfigError, OSError) as e:
            self.status(f"Couldn't save to config.json: {e}")
            self.speaker.say("I couldn't save that. Check config dot json.")
            return False
        self._cfg_mtime = config_store.config_mtime(self.base_dir)
        self.apply_config(new)
        return True

    async def handle_request(self, req):
        action = req.get("action")
        if action == "repair":
            await self.api.repair()
            if self._api_task is not None and self._api_task.done():
                self._api_task = asyncio.create_task(self.api.run_forever())
        elif action == "quit":
            # Tiger Settings is about to update Tiger's files.
            self.status("Closing so Tiger can be updated.")
            config_store.write_status(self.base_dir, {"running": False})
            if self.ducker is not None:
                self.ducker.stop()                # put the music back at its normal volume
            os._exit(0)     # also releases the single-instance lock
        elif action == "manual_update":
            self.maybe_update_manuals(force=True)
        elif action == "say" and req.get("text"):
            self.speaker.say(str(req["text"])[:300])

    # ---------- recognised speech ----------
    async def handle_text(self, text, conf, free=None):
        # A plain "yes" / "no" answers a question Tiger just asked (no wake word needed).
        q = self._question
        if q and time.monotonic() < q[2] and self.vocab.wake_word not in text.split():
            ans = plain_answer(text.split())
            if ans is not None and conf >= self.cfg.get("min_confidence", 0.85):
                heard_log.info("heard %r (%.2f): answer %s", text, conf,
                               ans if isinstance(ans, str) else "yes" if ans else "no")
                return await self.do_answer(ans)
        # "Tiger, what's in the latest Pureplay release?"
        if free and answers_on(self.cfg) and not self.sleeping and \
                free.get("conf", 0) >= answers_settings(self.cfg)["min_confidence"] and \
                release_question(free.get("text"), self.vocab.wake_word) and \
                (self.vocab.parse(text) or Command("")).action in ("", "whats_new"):
            self._followup = None
            heard_log.info("heard %r (%.2f): what's new in Pureplay", free.get("text"), free.get("conf", 0))
            return await self.do_whats_new(None, release=True)
        # "Tiger, how do I ..." - a question for the manuals
        question = self.manual_question_in(free)
        if question:
            self._followup = None
            if self.ducker is not None:
                self.ducker.release("listening", after=0.6)
            fconf = free.get("conf", 0.0)
            need = answers_settings(self.cfg)["min_confidence"]
            if self.sleeping:
                heard_log.info("heard question %r (%.2f): asleep, ignored", question, fconf)
            elif fconf < need:
                heard_log.info("heard question %r (%.2f): not sure enough (needs %.2f), ignored",
                               question, fconf, need)
            else:
                print(f"? {question}   ({fconf:.2f})")
                heard_log.info("heard question %r (%.2f)", question, fconf)
                try:
                    await self.do_manual_question(question)
                except Exception:
                    log.exception("Answering failed: %s", question)
                    self.speaker.say("Sorry, I couldn't look that up.")
            return
        cmd = self.vocab.parse(text)
        # tiger_log.txt keeps only sentences that contain the wake word, not room conversation.
        woke = self.vocab.wake_word in text.split()
        follow = self._followup
        self._followup = None
        if (cmd is None and not woke and follow and time.monotonic() < follow[1]
                and len(text.split()) <= MAX_COMMAND_WORDS):
            # "Tiger ... (waits for the music to dip) ... pause": the first part ended at the
            # pause, so this sentence finishes it.
            for joined in (f"{follow[0]} {text}", f"{self.vocab.wake_word} {text}"):
                cmd = self.vocab.parse(joined)
                if cmd is not None:
                    text, woke = joined, True
                    break
        if cmd is None:
            log.debug("Ignored: %r (%.2f)", text, conf)
            if woke and len(text.split()) <= FOLLOWUP_MAX_WORDS and conf >= self.min_confidence():
                heard_log.info("heard %r (%.2f): not a command (yet); listening %ds for the rest",
                               text, conf, FOLLOWUP_S)
                self._followup = (text, time.monotonic() + FOLLOWUP_S)
                if self.listener is not None and self.listener.free_speech:
                    self.listener.listen_free_next(FOLLOWUP_S)   # it may be a question
                if self.ducker is not None:
                    self.ducker.hold("listening", FOLLOWUP_S)
            elif woke:
                heard_log.info("heard %r (%.2f): not a command", text, conf)
            return
        if self.ducker is not None:
            self.ducker.release("listening", after=0.6)
        min_conf = self.min_confidence()
        if conf < min_conf:
            print(f"  heard '{text}' but not sure ({conf:.2f} < {min_conf}); ignoring")
            heard_log.info("heard %r (%.2f): not sure enough (needs %.2f), ignored", text, conf, min_conf)
            return
        if self.sleeping and cmd.action != "wake":
            heard_log.info("heard %r (%.2f): asleep, ignored", text, conf)
            return
        print(f"> {text}   ({conf:.2f})")
        heard_log.info("heard %r (%.2f) -> %s %s", text, conf, cmd.action, cmd.arg if cmd.arg is not None else "")
        handler = getattr(self, f"do_{cmd.action}", None)
        if handler is None:
            log.warning("No handler for %s", cmd.action)
            return
        try:
            await handler(cmd.arg)
        except ApiError as e:
            self.explain(e)
        except Exception:
            log.exception("Command failed: %s", text)
            self.speaker.say("Sorry, that didn't work.")

    def min_confidence(self):
        try:
            return float(self.cfg.get("min_confidence", DEFAULT_MIN_CONFIDENCE))
        except (TypeError, ValueError):
            return DEFAULT_MIN_CONFIDENCE

    def explain(self, e):
        if e.code == "disconnected":
            self.speaker.say("I'm not connected to Pureplay.")
        elif e.code == "not_ready" and e.blockers:
            self.speaker.say("Not right now, " + BLOCKER_WORDS.get(e.blockers[0], "the game isn't ready") + ".")
        elif e.code == "forbidden_scope":
            if self.api.is_read_only:
                # Paired read-only: the toggle can't fix this, only re-pairing can.
                self.status("Tiger is paired READ-ONLY. In Pureplay > Settings > Accessories, click "
                            "Remove next to Tiger Voice Control, close Tiger, delete token.json, "
                            "start Tiger again and choose 'Aim and club' before Allow.")
                self.speaker.say("I'm paired read only, so I can't change aim or club. "
                                 "In Pureplay's Accessories settings, remove me, delete token dot json, "
                                 "restart me, and choose aim and club when you approve.")
            else:
                self.status("Pureplay refused an aim/club change. In Settings > Accessories, turn on "
                            "'Let Apps Change Aim and Club'.")
                self.speaker.say("Pureplay won't let me change aim or club. "
                                 "Turn on Let Apps Change Aim and Club in the Accessories settings.")
        elif e.code == "not_allowed":
            self.speaker.say("Pureplay won't allow that right now.")
        else:
            log.info("API error: %s", e)
            self.speaker.say("Pureplay said no.")

    # ---------- helpers ----------
    async def press(self, name, confirm=True):
        combo = self.cfg["hotkeys"][name]
        if self.cfg.get("focus_game_before_keys", True) and not self.dry_run:
            await asyncio.to_thread(keys.focus_window, self.cfg.get("game_window_title", "Pureplay"))
        await asyncio.to_thread(keys.press, combo, 0.06, self.dry_run)
        if confirm:
            mode = self.cfg["voice"].get("confirm_hotkeys", "beep")
            if mode == "beep":
                self.speaker.beep()
            elif mode == "voice":
                self.speaker.say(name.replace("_", " "))

    # ---------- player names ----------
    def spoken_name(self, player, default="Next player"):
        """The name to say for a Pureplay player: their "say it as" name if one is set."""
        name = (player or {}).get("name") or ""
        names = {k.strip().lower(): v for k, v in (self.cfg.get("player_names") or {}).items()
                 if isinstance(v, str) and v.strip()}
        return names.get(name.strip().lower(), name).strip() or default

    def note_players(self, players):
        """Remember Pureplay names (for the Players tab) and, with an Azure voice, fetch their
        lines in the background the first time each name is seen."""
        for p in players:
            name = (p.get("name") or "").strip()
            if name and name not in self.players_seen:
                self.players_seen.append(name)
        spoken = {self.spoken_name(p, "") for p in players} - {""} - self._prefetched
        if spoken and self.cfg.get("voice", {}).get("engine") == "azure":
            self._prefetched |= spoken
            threading.Thread(target=self._prefetch_names, args=(sorted(spoken),), daemon=True).start()

    def _prefetch_names(self, names):
        from .azure_tts import AzureTTS, AzureError
        from .lines import repertoire
        try:
            lib = self.speaker.library()
            az = self.cfg.get("azure") or {}
            tts = AzureTTS(az.get("key"), az.get("region"))
            if not tts.configured:
                return
            wanted = [s for s in repertoire({"units": self.cfg.get("units")}, names)
                      if any(s.startswith(n + ",") for n in names) and not lib.has(s)]
            lib.download(tts, wanted)
        except (AzureError, OSError) as e:
            log.info("Couldn't fetch player lines: %s", e)

    async def active_player(self):
        snap = await self.api.snapshot()
        turn = snap.get("turn") or {}
        pid = turn.get("activeShooterId")
        players = snap.get("players") or []
        self.note_players(players)
        player = next((p for p in players if p.get("playerId") == pid), None)
        if player is None:
            player = next((p for p in players if p.get("isLocal")), None)
        return snap, player

    def need_control(self):
        if not self.api.connected.is_set():
            raise ApiError("disconnected")
        if not self.api.has_control:
            raise ApiError("forbidden_scope")

    async def set_club_type(self, club_type, prefix=""):
        snap, player = await self.active_player()
        if not player:
            raise ApiError("not_ready", blockers=["not_your_turn"])
        bag = player.get("bag") or []
        entry = next((b for b in bag if b.get("type") == club_type), None)
        if entry is None:
            self.speaker.say(f"No {club_spoken(club_type)} in the bag.")
            return
        if player.get("clubId") == entry["clubId"]:
            self.speaker.say(prefix + club_spoken(club_type))
            return
        res = await self.api.command("club.set", clubId=entry["clubId"])
        self.speaker.say(prefix + club_spoken(res.get("club") or club_type))

    # ---------- actions ----------
    async def do_hotkey(self, name):
        await self.press(name)

    # ---------- bags (Tiger Settings > Bag): a shared default, and optional per-player bags ----------
    def bag_for(self, player):
        """(carry_yards, club_names) for this player: their own bag if they have one, else the
        default bag. Matched on the Pureplay name, ignoring case."""
        name = ((player or {}).get("name") or "").strip().lower()
        for key, bag in (self.cfg.get("player_bags") or {}).items():
            if key.strip().lower() == name and name:
                return (bag.get("carry_yards") or {}), (bag.get("club_names") or {})
        return (self.cfg.get("carry_yards") or {}), (self.cfg.get("club_names") or {})

    async def resolve_club_name(self, spoken):
        """Someone's own club name ("rescue") -> the club type in the active player's bag."""
        try:
            _, player = await self.active_player()
        except ApiError:
            player = None
        ctype = named_club(self.bag_for(player)[1], spoken)
        if ctype is None:
            who = self.spoken_name(player, "") if player else ""
            self.speaker.say(f"{spoken.capitalize()} isn't one of {who}'s clubs." if who else
                             f"{spoken.capitalize()} isn't one of the clubs.")
        return ctype

    async def do_club_set(self, club_type):
        if isinstance(club_type, str) and club_type.startswith(NAMED):
            club_type = await self.resolve_club_name(club_type[len(NAMED):])
            if club_type is None:
                return
        if not self.api.has_control:
            if club_type == "Putter":
                return await self.press("putter")
            self.need_control()
        await self.set_club_type(club_type)

    def find_loft_club(self, bag, loft):
        """The club in a Pureplay bag that is this wedge loft, and how Tiger found it.
        1. a club whose Pureplay name has the loft in it ("56°", "SW 56");
        2. a club type the person named with this loft on the Bag tab ("fifty six degree");
        3. the usual wedge for the loft (54-57 = sand wedge...), if the bag has just one."""
        for b in bag:
            if loft_in_name(b.get("name")) == loft:
                return b
        spoken = number_phrases(loft)[0]
        names = self.bag_for(self._loft_player)[1]
        ctype = named_club(names, f"{spoken} degree") or named_club(names, spoken)
        if ctype:
            match = [b for b in bag if b.get("type") == ctype]
            if match:
                return match[0]
        std = [b for b in bag if b.get("type") == standard_wedge(loft)]
        if len(std) == 1 and loft_in_name(std[0].get("name")) is None:
            return std[0]
        return None

    async def do_club_loft(self, loft):
        self.need_control()
        snap, player = await self.active_player()
        if not player:
            raise ApiError("not_ready", blockers=["not_your_turn"])
        self._loft_player = player
        entry = self.find_loft_club(player.get("bag") or [], loft)
        if entry is None:
            self.speaker.say(f"No {loft_spoken(loft)} in the bag.")
            return
        if player.get("clubId") != entry["clubId"]:
            await self.api.command("club.set", clubId=entry["clubId"])
        self.speaker.say(loft_spoken(loft).capitalize() + ".")

    async def do_club_step(self, direction):
        self.need_control()
        res = await self.api.command("club.next" if direction == "next" else "club.prev")
        self.speaker.say(club_spoken(res.get("club")))

    async def do_club_reset(self, _):
        self.need_control()
        res = await self.api.command("club.reset")
        self.speaker.say(club_spoken(res.get("club")))

    @staticmethod
    def pureplay_suggests(snap):
        """True when Pureplay's own club suggestion (club.reset) can be used right now: it's on
        for this round and player, and it uses the distances in that player's Pureplay bag."""
        return "club.reset" in ((snap.get("readiness") or {}).get("allowedCommands") or [])

    async def pureplay_club(self, prefix=""):
        res = await self.api.command("club.reset")
        self.speaker.say(prefix + club_spoken(res.get("club")))

    async def do_club_for(self, yards, prefix_distance=True):
        self.need_control()
        snap, player = await self.active_player()
        if not player:
            raise ApiError("not_ready", blockers=["not_your_turn"])
        if self.cfg.get("units") in ("metres", "meters"):
            yards = yards * M_TO_YD
        # Asking about the shot in front of you: let Pureplay pick from the player's own bag.
        to_pin = player.get("distanceToHoleM")
        if to_pin is not None and abs(to_pin * M_TO_YD - yards) <= 5 and self.pureplay_suggests(snap):
            return await self.pureplay_club()
        types = [b.get("type") for b in player.get("bag") or []]
        choice = pick_club_for(yards, self.bag_for(player)[0], types)
        if not choice:
            self.speaker.say("Add your carry distances in Tiger Settings first.")
            return
        await self.set_club_type(choice)

    async def do_club_for_pin(self, _):
        snap, player = await self.active_player()
        if not player or player.get("distanceToHoleM") is None:
            raise ApiError("not_ready", blockers=["not_your_turn"])
        if player.get("lie") == "Green" or (player.get("hole") or {}).get("onGreen"):
            if self.api.has_control:
                return await self.set_club_type("Putter")
            return await self.press("putter")
        self.need_control()
        dist, unit = self.units_distance(player["distanceToHoleM"])
        prefix = f"{spoken_number(dist)} out. "
        if self.pureplay_suggests(snap):
            # Pureplay's suggestion uses the distances in this player's own Pureplay bag.
            return await self.pureplay_club(prefix)
        yards = player["distanceToHoleM"] * M_TO_YD
        types = [b.get("type") for b in player.get("bag") or []]
        choice = pick_club_for(yards, self.bag_for(player)[0], types)
        if not choice:
            self.speaker.say("Turn on club suggestion in Pureplay, or add your distances in "
                             "Tiger Settings.")
            return
        await self.set_club_type(choice, prefix=prefix)

    async def do_aim_nudge(self, deg):
        self.need_control()
        res = await self.api.command("aim.nudge", deltaDeg=deg)
        applied = res.get("deltaDeg", deg)
        self.speaker.say(f"{'Left' if applied < 0 else 'Right'} {spoken_number(abs(applied))}")

    async def do_aim_pin(self, _):
        self.need_control()
        snap = await self.api.snapshot()
        pin = (snap.get("hole") or {}).get("pin")
        if not pin:
            raise ApiError("not_ready", blockers=["not_in_play"])
        await self.api.command("aim.set", target=pin)
        self.speaker.say("At the pin.")

    async def do_aim_reset(self, _):
        if self.api.has_control:
            await self.api.command("aim.reset")
            self.speaker.say("Aim reset.")
        else:
            await self.press("aim_reset")

    async def do_say_distance(self, _):
        snap, player = await self.active_player()
        if not player or player.get("distanceToHoleM") is None:
            self.speaker.say("I don't have a distance right now.")
            return
        m = player["distanceToHoleM"]
        if player.get("lie") == "Green" or (player.get("hole") or {}).get("onGreen"):
            self.speaker.say(f"{spoken_number(m * M_TO_FT)} feet.")
        else:
            d, unit = self.units_distance(m)
            self.speaker.say(f"{spoken_number(d)} {unit} to the pin.")

    async def do_say_score(self, _):
        snap, player = await self.active_player()
        if not player:
            self.speaker.say("There's no round in play.")
            return
        to_par = player.get("toPar")
        if to_par is None:
            score = "no score yet"
        elif to_par == 0:
            score = "even par"
        else:
            score = f"{spoken_number(abs(to_par))} {'over' if to_par > 0 else 'under'}"
        strokes = (player.get("hole") or {}).get("strokes") or 0
        hole = (snap.get("hole") or {}).get("number")
        extra = f" Hitting {spoken_number(strokes + 1)} on {spoken_number(hole)}." if hole else ""
        self.speaker.say(f"{self.spoken_name(player, 'You')}, {score}.{extra}")

    async def do_say_club(self, _):
        snap, player = await self.active_player()
        if not player:
            self.speaker.say("No club yet.")
            return
        held = next((b for b in player.get("bag") or [] if b.get("clubId") == player.get("clubId")), {})
        loft = loft_in_name(held.get("name"))
        self.speaker.say(loft_spoken(loft).capitalize() + "." if loft else club_spoken(player.get("club")))

    async def do_lights(self, level):
        ha = self.cfg.get("home_assistant", {})
        if not ha.get("enabled"):
            self.speaker.say("Home Assistant isn't set up in my config.")
            return
        from .home_assistant import set_light
        try:
            await asyncio.to_thread(set_light, ha, level)
            self.speaker.beep()
        except Exception as e:
            log.warning("Home Assistant call failed: %s", e)
            self.speaker.say("I couldn't reach Home Assistant.")

    async def do_led(self, arg):
        ha = self.cfg.get("home_assistant", {})
        if not ha.get("enabled") or not (ha.get("led_entity") or ha.get("light_entity")):
            self.speaker.say("The lights aren't set up in my config.")
            return
        if not ha.get("led_entity"):
            ha = dict(ha, led_entity=ha["light_entity"])  # no strip: use the room light
        from .home_assistant import led
        action, value = arg
        try:
            await asyncio.to_thread(led, ha, action, value)
            self.speaker.beep()
        except Exception as e:
            log.warning("Home Assistant call failed: %s", e)
            self.speaker.say("I couldn't reach Home Assistant.")

    # ---------- projector power ----------
    async def do_projector(self, state):
        """Run the projector on/off command from config.json "projector" (e.g. a script that
        switches a smart plug and the Windows displays). Runs in the background."""
        cmd = (self.cfg.get("projector") or {}).get(f"{state}_command", "").strip()
        if not cmd:
            self.speaker.say("The projector isn't set up in my config.")
            return
        try:
            subprocess.Popen(cmd, shell=True, cwd=self.base_dir,
                             creationflags=0x08000000 if sys.platform == "win32" else 0)  # no window
        except OSError as e:
            log.warning("Projector %s command failed: %s", state, e)
            self.speaker.say("Sorry, that didn't work.")
            return
        self.speaker.say("Turning the projector on." if state == "on" else "Turning the projector off.")

    # ---------- music (Spotify) ----------
    def music_status(self):
        m = music.settings(self.cfg)
        d = self.ducker.snapshot() if self.ducker else {}
        tok = self.spotify._load() or {}
        return {"enabled": m["enabled"], "ducker": d, "installed": music.spotify_installed(),
                "spotify_user": tok.get("user") if tok.get("refresh_token") else None,
                "playlists": len(self.playlists)}

    def maybe_refresh_playlists(self):
        """Fetch the playlist list when Spotify is (re)connected, and every 30 minutes."""
        try:
            mtime = os.path.getmtime(self.spotify.token_path)
        except OSError:
            mtime = None
        changed = mtime != self._spotify_token_mtime
        self._spotify_token_mtime = mtime
        if mtime is None:
            return
        due = time.monotonic() - self._playlists_checked > 1800
        # The token file is also rewritten when the sign-in refreshes; that's harmless here.
        if (changed or due) and music.settings(self.cfg)["enabled"]:
            self._playlists_checked = time.monotonic()
            asyncio.create_task(self.refresh_playlists())

    async def refresh_playlists(self):
        try:
            pls = await asyncio.to_thread(self.spotify.playlists)
            await asyncio.to_thread(self.spotify.save_playlists, pls)
        except Exception as e:  # SpotifyError, or network/SSL errors from the token refresh
            log.warning("Couldn't get Spotify playlists: %s: %s", type(e).__name__, e)
            return
        if [p["name"] for p in pls] != [p["name"] for p in self.playlists]:
            self.playlists = pls
            self.rebuild_vocab()
            print(f"[Tiger] {len(pls)} Spotify playlists ready to ask for by name.")

    def rebuild_vocab(self):
        self.vocab = Vocabulary.build(self.cfg.get("wake_word", "tiger"),
                                      [v["name"] for v in self.voices],
                                      [p["name"] for p in self.playlists],
                                      self.cfg.get("club_names") or {},
                                      self.cfg.get("player_bags") or {})
        if self.listener is not None:
            self.listener.set_grammar(self.vocab.grammar())


    async def do_music(self, arg):
        action, value = arg
        m = music.settings(self.cfg)
        if not m["enabled"]:
            self.speaker.say("Music control is turned off in Tiger Settings.")
            return
        try:
            await getattr(self, f"music_{action}")(value, m)
        except SpotifyError as e:
            log.warning("Spotify: %s (%s %s)", e, e.status, e.reason)
            if e.reason == "PREMIUM_REQUIRED":
                self.speaker.say("Spotify says that needs Premium.")
            elif e.reason == "OFFLINE":
                self.speaker.say("I can't reach Spotify.")
            elif e.reason == "NOT_CONNECTED":
                self.speaker.say("Connect Spotify in Tiger Settings first.")
            else:
                self.speaker.say("Spotify said no.")

    def _web(self):
        return self.spotify if self.spotify.connected else None

    async def _device(self, web, m):
        """The Spotify device to play on, starting the Spotify app here if needed."""
        dev = await asyncio.to_thread(web.find_device, m["spotify_device"])
        if dev:
            return dev
        if not m["spotify_device"] and not music.spotify_running():
            if not music.start_spotify():
                self.speaker.say("Spotify isn't installed on this PC.")
                return None
        for _ in range(15):
            await asyncio.sleep(1)
            dev = await asyncio.to_thread(web.find_device, m["spotify_device"])
            if dev:
                return dev
        self.speaker.say("I can't find Spotify on this PC. Open the Spotify app and try again.")
        return None

    async def _start_spotify_locally(self):
        """No Spotify sign-in: open the app if needed. Returns its window title, or None."""
        title = music.spotify_window_title()
        if title is None:
            if not music.start_spotify():
                self.speaker.say("Spotify isn't installed on this PC.")
                return None
            for _ in range(20):
                await asyncio.sleep(0.5)
                title = music.spotify_window_title()
                if title is not None:
                    await asyncio.sleep(2)          # let it finish loading
                    return music.spotify_window_title() or ""
            self.speaker.say("Spotify didn't open.")
            return None
        return title

    async def music_play(self, _, m):
        web = self._web()
        if web:
            dev = await self._device(web, m)
            if not dev:
                return
            state = await asyncio.to_thread(web.state)
            if state and (state.get("device") or {}).get("id") == dev["id"]:
                if not state.get("is_playing"):
                    await asyncio.to_thread(web.play, dev["id"])
            elif state and state.get("item"):
                await asyncio.to_thread(web.transfer, dev["id"], True)   # bring it to this PC
            else:
                try:
                    await asyncio.to_thread(web.play, dev["id"])
                except SpotifyError:
                    await self.music_liked(True, m)                   # nothing to resume
                    return
            self.speaker.beep()
            return
        title = await self._start_spotify_locally()
        if title is None:
            return
        playing = self.music_is_playing()
        log.info("Music: play (playing: %s, window: %r)", playing, title)
        if not playing:
            music.media_key("play_pause")
        self.speaker.beep()

    def music_is_playing(self):
        """Is Spotify making sound on this PC? (Its sound level, else its window title.)"""
        if self.ducker is not None and self.ducker.spotify_found:
            return self.ducker.music_playing()
        return music.now_playing_from_title(music.spotify_window_title()) is not None

    async def music_pause(self, _, m):
        web = self._web()
        if web:
            state = await asyncio.to_thread(web.state)
            if state and state.get("is_playing"):
                await asyncio.to_thread(web.pause)
            self.speaker.beep()
            return
        playing = self.music_is_playing()
        log.info("Music: pause (playing: %s, window: %r)", playing, music.spotify_window_title())
        if playing:
            music.media_key("play_pause")
        self.speaker.beep()

    async def music_next(self, _, m):
        web = self._web()
        if web:
            await asyncio.to_thread(web.next)
        else:
            music.media_key("next")
        self.speaker.beep()

    async def music_previous(self, _, m):
        web = self._web()
        if web:
            await asyncio.to_thread(web.previous)
        else:
            music.media_key("previous")
        self.speaker.beep()

    async def music_what(self, _, m):
        song = None
        web = self._web()
        if web:
            try:
                state = await asyncio.to_thread(web.state)
                item = (state or {}).get("item") or {}
                if item.get("name"):
                    artists = [a.get("name") for a in item.get("artists") or [] if a.get("name")]
                    song = (item["name"], ", ".join(artists[:2]))
            except SpotifyError as e:
                log.info("Spotify: %s", e)
        if song is None:
            song = music.now_playing_from_title(music.spotify_window_title())
        if not song:
            self.speaker.say("Nothing's playing.")
        elif song[1]:
            self.speaker.say(f"{song[0]}, by {song[1]}.")
        else:
            self.speaker.say(f"{song[0]}.")

    async def music_like(self, _, m):
        web = self._web()
        if not web:
            self.speaker.say("To like songs, connect Spotify in Tiger Settings.")
            return
        state = await asyncio.to_thread(web.state)
        uri = ((state or {}).get("item") or {}).get("uri")
        if not uri:
            self.speaker.say("Nothing's playing.")
            return
        await asyncio.to_thread(web.like, uri)
        self.speaker.say("Saved to your liked songs.")

    async def music_shuffle(self, on, m):
        web = self._web()
        if not web:
            self.speaker.say("To change shuffle, connect Spotify in Tiger Settings.")
            return
        await asyncio.to_thread(web.shuffle, on)
        self.speaker.say("Shuffle on." if on else "Shuffle off.")

    async def music_playlist(self, arg, m):
        name, shuffle = arg
        web = self._web()
        if not web:
            self.speaker.say("To play playlists, connect Spotify in Tiger Settings.")
            return
        pl = next((p for p in self.playlists if p["name"] == name), None)
        if not pl:
            self.speaker.say("I don't know that playlist.")
            return
        dev = await self._device(web, m)
        if not dev:
            return
        await asyncio.to_thread(web.shuffle, shuffle, dev["id"])
        await asyncio.to_thread(web.play, dev["id"], pl["uri"])
        self.speaker.say(f"Playing {speakable(name)}.")

    async def music_liked(self, shuffle, m):
        web = self._web()
        if not web:
            self.speaker.say("To play your liked songs, connect Spotify in Tiger Settings.")
            return
        dev = await self._device(web, m)
        if not dev:
            return
        await asyncio.to_thread(web.shuffle, bool(shuffle), dev["id"])
        try:
            me = await asyncio.to_thread(web.me)
            await asyncio.to_thread(web.play, dev["id"], f"spotify:user:{me.get('id')}:collection")
        except SpotifyError:
            uris = await asyncio.to_thread(web.liked_track_uris)
            if not uris:
                self.speaker.say("You don't have any liked songs yet.")
                return
            if shuffle:
                import random
                random.shuffle(uris)
            await asyncio.to_thread(web.play, dev["id"], None, uris)
        self.speaker.say("Playing your liked songs.")

    async def music_volume(self, pct, m):
        pct = max(0, min(100, int(pct)))
        if self.save({"music.volume": pct}):
            self.speaker.say(f"Music at {spoken_number(pct)} percent.")

    async def music_volume_step(self, step, m):
        vol = int(m["volume"])
        new = max(0, min(100, vol + step))
        if new == vol:
            self.speaker.say("That's as loud as the music goes." if step > 0
                             else "The music is already off.")
            return
        if self.save({"music.volume": new}):
            self.speaker.beep()

    async def do_sleep(self, _):
        self.sleeping = True
        self.speaker.say(f"Going quiet. Say {self.vocab.wake_word} wake up to bring me back.")

    async def do_wake(self, _):
        self.sleeping = False
        self.speaker.say("I'm listening.")

    # ---------- Tiger's voice ----------
    def _voice_named(self, name):
        name = (name or "").lower()
        return next((v for v in self.voices if v["name"].lower() == name), None)

    def _current_voice(self):
        vc = self.cfg.get("voice", {})
        if vc.get("engine") == "azure":
            return next((v for v in self.voices if v.get("id") == vc.get("azure_voice")), None)
        desc = self.speaker.active_voice or ""
        return next((v for v in self.voices if v["description"] == desc and v.get("engine") != "azure"),
                    None)

    async def do_voice_set(self, name):
        v = self._voice_named(name)
        if v is None:
            self.speaker.say(f"I don't have a voice called {name}.")
            return
        if v.get("engine") == "azure":
            changes = {"voice.engine": "azure", "voice.azure_voice": v["id"]}
        else:
            changes = {"voice.engine": "windows", "voice.name": v["name"]}
        if self.save(changes):
            self.speaker.say(f"This is {v['name']}.")

    async def do_voice_next(self, _):
        if len(self.voices) < 2:
            self.speaker.say("This is the only voice on this PC.")
            return
        cur = self._current_voice()
        i = self.voices.index(cur) if cur in self.voices else -1
        await self.do_voice_set(self.voices[(i + 1) % len(self.voices)]["name"])

    async def do_voice_list(self, _):
        if not self.voices:
            self.speaker.say("I can't see the voices on this PC.")
            return
        names = [v["name"] for v in self.voices]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        cur = self._current_voice()
        self.speaker.say(f"I have {listed}." + (f" I'm {cur['name']}." if cur else ""))

    async def do_voice_speed(self, direction):
        from .audio import rate_to_step, step_to_rate, RATE_MIN_STEP, RATE_MAX_STEP
        step = rate_to_step(self.cfg.get("voice", {}).get("rate", 190))
        new = max(RATE_MIN_STEP, min(RATE_MAX_STEP, step + direction))
        if new == step:
            self.speaker.say("That's as fast as I go." if direction > 0 else "That's as slow as I go.")
            return
        if self.save({"voice.rate": step_to_rate(new)}):
            self.speaker.say("Faster." if direction > 0 else "Slower.")

    async def do_voice_volume(self, direction):
        vol = float(self.cfg.get("voice", {}).get("volume", 1.0))
        new = round(max(0.1, min(1.0, vol + 0.1 * direction)), 2)
        if new == round(vol, 2):
            self.speaker.say("That's as loud as I go." if direction > 0 else "That's as quiet as I go.")
            return
        if self.save({"voice.volume": new}):
            self.speaker.say("Louder." if direction > 0 else "Quieter.")

    # ---------- the Tiger Settings window ----------
    def open_settings_window(self):
        """Start the Tiger Settings window (no console). Returns False if it couldn't."""
        python = sys.executable
        pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
        if sys.platform == "win32" and os.path.exists(pythonw):
            python = pythonw                         # no console window
        try:
            subprocess.Popen([python, os.path.join(self.base_dir, "tiger.py"), "--settings"],
                             cwd=self.base_dir,
                             creationflags=0x00000008 if sys.platform == "win32" else 0)  # DETACHED
            return True
        except OSError as e:
            self.status(f"Couldn't open Tiger Settings: {e}")
            return False

    async def do_settings_open(self, _):
        hwnd = keys.find_exact_window("Tiger Settings")
        if hwnd:
            keys.bring_to_front(hwnd)
            self.speaker.say("Here are the settings.")
            return
        if not self.open_settings_window():
            self.speaker.say("I couldn't open the settings.")
            return
        self.speaker.say("Opening settings.")
        # Bring it in front of Pureplay once it has appeared.
        for _ in range(30):
            await asyncio.sleep(0.2)
            hwnd = keys.find_exact_window("Tiger Settings")
            if hwnd:
                keys.bring_to_front(hwnd)
                break

    async def do_settings_close(self, _):
        hwnd = keys.find_exact_window("Tiger Settings")
        if not hwnd:
            self.speaker.say("The settings aren't open.")
            return
        keys.close_window(hwnd)
        self.speaker.say("Closing settings.")
        await asyncio.sleep(0.5)
        await asyncio.to_thread(keys.focus_window, self.cfg.get("game_window_title", "Pureplay"))

    # ---------- the voice commands PDF ----------
    COMMANDS_PDF = "Tiger_Voice_Commands.pdf"
    # Window titles: readers show the file name, Edge/Chrome show the PDF's own title.
    COMMANDS_TITLES = ("Tiger_Voice_Commands", "Tiger Voice Commands")

    def commands_window(self):
        for t in self.COMMANDS_TITLES:
            hwnd = keys.find_window_containing(t)
            if hwnd:
                return hwnd
        return None

    def commands_pdf(self):
        """docs/Tiger_Voice_Commands.pdf (kept current by the updater), else an older copy
        in the Tiger folder itself."""
        for path in (os.path.join(self.base_dir, "docs", self.COMMANDS_PDF),
                     os.path.join(self.base_dir, self.COMMANDS_PDF)):
            if os.path.isfile(path):
                return path
        return None

    async def do_commands_open(self, _):
        hwnd = self.commands_window()
        if hwnd:
            keys.bring_to_front(hwnd)
            self.speaker.say("Here are the commands.")
            return
        path = self.commands_pdf()
        if not path:
            self.speaker.say("I couldn't find the commands file.")
            self.status(f"Couldn't find {self.COMMANDS_PDF} in {self.base_dir}\\docs")
            return
        try:
            os.startfile(path)                  # opens in the default PDF viewer
        except (OSError, AttributeError) as e:
            self.status(f"Couldn't open the commands: {e}")
            self.speaker.say("I couldn't open the commands.")
            return
        self.speaker.say("Here are the commands.")
        for _ in range(40):                     # bring it in front of Pureplay once it appears
            await asyncio.sleep(0.25)
            hwnd = self.commands_window()
            if hwnd:
                keys.bring_to_front(hwnd)
                break

    async def do_commands_close(self, _):
        hwnd = self.commands_window()
        if not hwnd:
            self.speaker.say("The commands aren't open.")
            return
        # Ctrl+W closes just this document (a browser tab, or the file in a PDF reader), so
        # other tabs in the same browser window stay open.
        keys.bring_to_front(hwnd)
        await asyncio.sleep(0.3)
        if keys.foreground_window() == hwnd:
            await asyncio.to_thread(keys.press, "ctrl+w")
        else:
            keys.close_window(hwnd)
        self.speaker.say("Closing the commands.")
        await asyncio.sleep(0.5)
        await asyncio.to_thread(keys.focus_window, self.cfg.get("game_window_title", "Pureplay"))

    async def do_help(self, _):
        self.speaker.say("Just ask naturally. For example: give me a seven iron, aim a little left, "
                         "aim at the pin, what should I hit from one fifty, take a mulligan, "
                         "do a flyover, how far, how am I doing, or talk faster. "
                         "Say show the commands to see them all.")

    # ---------- answers from the manuals ("Tiger, how do I ...") ----------
    def manual_question_in(self, free):
        if not free or not answers_on(self.cfg):
            return None
        wake = self.vocab.wake_word
        text = free.get("text") or ""
        follow_text = None
        if wake not in text.split()[:5]:
            # the second half of "Tiger ... (pause) ... how do I ..."
            follow_text = f"{wake} {text}"
        return manual_question(follow_text or text, wake, self._examples(), self.vocab.voices,
                               self.vocab.playlists, self.vocab.clubs)

    def _examples(self):
        if getattr(self, "_examples_for", None) is not self.vocab:
            self._examples_for = self.vocab
            self._example_set = set(self.vocab.examples)
        return self._example_set

    async def do_manual_question(self, question):
        hits = await asyncio.to_thread(self.manuals.search, question, 5)
        reply, used = None, hits[:1]
        if hits and self.ai.available():
            self.speaker.beep()                                  # thinking...
            r = await asyncio.to_thread(self.ai.answer, question, hits)
            if r:
                if r.get("found") is False or not r.get("answer"):
                    heard_log.info("AI: not in the manual (%s)", question)
                    self.speaker.say("I couldn't find that in the manual.")
                    self._answer = None
                    return
                reply = manual.speakable(str(r["answer"]))
                nums = [n for n in (r.get("sections") or []) if isinstance(n, int) and 1 <= n <= len(hits)]
                used = [hits[n - 1] for n in nums] or hits[:1]
        if reply is None:
            if not manual.good_enough(hits) and "pureplay" in self.manuals.enabled and \
                    not self.manuals.data.get("pureplay"):
                self.speaker.say("I don't have the Pureplay guide yet. I'll download it once this "
                                 "PC is online.")
                self.maybe_update_manuals(force=True)
                return
            if not manual.good_enough(hits):
                heard_log.info("no good match for %r (best %s)", question,
                               f"{hits[0]['doc']} / {hits[0]['heading']}" if hits else "none")
                self.speaker.say("I couldn't find that in the manual. Try asking another way.")
                self._answer = None
                return
            reply, left = manual.short_answer(hits[0], question)
            more = left > 0
            steps_said = len(hits[0].get("steps") or []) - left if hits[0].get("steps") else 0
        else:
            more = any(h.get("steps") for h in used) or len(used) > 1 or \
                sum(len((h.get("text") or "").split()) for h in used) > 60
            steps_said = 0                       # the AI put it in its own words: "next step" starts at 1
        best = used[0]
        heard_log.info("answer from %s / %s: %s", best["doc"], best.get("heading", ""), reply)
        self._answer = {"question": question, "hits": used, "steps_said": steps_said, "at": time.monotonic()}
        self.speaker.say(reply)
        if more:
            self.offer_steps()

    def offer_steps(self, what="the full steps"):
        a = answers_settings(self.cfg)
        if a["show_steps"] == "never":
            if self._answer and self._answer["hits"][0].get("steps"):
                self.speaker.say("Say next step to hear more.")
            return
        screen = self.steps_screen()
        if a["show_steps"] == "always":
            asyncio.get_running_loop().create_task(self.show_steps(screen))
            return
        where = "on the side screen" if screen == "side" else "on screen"
        self.speaker.say(f"Want {what} {where}?")
        self._question = ("show_steps", None, time.monotonic() + 15)
        if self.ducker is not None:
            self.ducker.hold("listening", 15)

    def steps_screen(self):
        """Where the steps go: the side screen if one is set up and plugged in, else the main."""
        a = answers_settings(self.cfg)
        if a["screen"] == "side" and (self.input_mode == "type" or screens.has_side_screen()):
            return "side"
        return "main"

    async def show_steps(self, screen=None):
        if not self._answer:
            self.speaker.say("Ask me a question first.")
            return
        a = answers_settings(self.cfg)
        screen = screen or self.steps_screen()
        data = {"question": self._answer["question"], "items": manual.full_text(self._answer["hits"]),
                "where": screen, "close_after_s": a["close_after_s"]}
        if self.input_mode == "type" or sys.platform != "win32":
            from .steps_window import as_text
            print(f"--- Tiger Steps ({screen} screen) ---\n{as_text(data)}\n---")
            return
        mon, where = await asyncio.to_thread(screens.pick, screen, a["side_monitor"],
                                             self.cfg.get("game_window_title", "Pureplay"))
        data["monitor"], data["where"] = mon, where
        await asyncio.to_thread(self.close_steps_window)
        try:
            os.makedirs(os.path.dirname(self._steps_file), exist_ok=True)
            with open(self._steps_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            python = sys.executable
            pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
            if os.path.exists(pythonw):
                python = pythonw
            subprocess.Popen([python, os.path.join(self.base_dir, "tiger.py"), "--steps", self._steps_file],
                             cwd=self.base_dir, creationflags=0x00000008)
        except OSError as e:
            self.status(f"Couldn't show the steps: {e}")
            self.speaker.say("I couldn't show the steps.")
            return
        if screen == "side" and where == "main":
            self.speaker.say("I can't find a side screen, so here they are on the main screen.")
        # Give Pureplay its focus back once the window is up, so the game keeps its sound
        # and keys.
        for _ in range(20):
            await asyncio.sleep(0.25)
            if keys.find_exact_window(STEPS_TITLE):
                break
        await asyncio.to_thread(keys.focus_window, self.cfg.get("game_window_title", "Pureplay"))

    def close_steps_window(self):
        hwnd = keys.find_exact_window(STEPS_TITLE)
        if hwnd:
            keys.close_window(hwnd)
            return True
        return False

    async def do_steps(self, arg):
        action, screen = arg
        if action == "show":
            await self.show_steps(screen)
        elif action == "close":
            if not await asyncio.to_thread(self.close_steps_window):
                self.speaker.say("The steps aren't up.")
            else:
                await asyncio.sleep(0.3)
                await asyncio.to_thread(keys.focus_window, self.cfg.get("game_window_title", "Pureplay"))
        else:                                                    # next step(s)
            a = self._answer
            steps = (a or {}).get("hits", [{}])[0].get("steps") or []
            if not a or not steps:
                self.speaker.say("There are no more steps." if a else "Ask me a question first.")
                return
            start = a["steps_said"]
            if start >= len(steps):
                self.speaker.say("That was the last step.")
                return
            chunk = manual.limit_words(steps[start:start + manual.MAX_SPOKEN_STEPS], 45)
            a["steps_said"] = start + len(chunk)
            self.speaker.say(manual.speakable(" ".join(f"Step {start + i + 1}: {x.rstrip('.')}."
                                                       for i, x in enumerate(chunk))))
            if a["steps_said"] >= len(steps):
                self.speaker.say("That's the last step.")

    async def do_whats_new(self, _, release=False):
        """The newest Pureplay release notes (pasted in Tiger Settings, or from the help
        center if it ever has any); else what changed in the manuals since Tiger started
        tracking; else the articles Pureplay updated recently."""
        pp = self.manuals.data.get("pureplay") if "pureplay" in self.manuals.enabled else None
        pasted = self.manuals.releases() if manual.RELEASES in self.manuals.enabled else []
        notes = sorted(pasted + manual.release_docs(pp), key=lambda d: d.get("updated_at", ""), reverse=True)
        if notes:
            return await self.say_doc(notes[0], "What's in the latest Pureplay release?")
        if manual.RELEASES in self.manuals.enabled and (release or not self._release_hint_said):
            # Pureplay posts release notes only on its Discord: say how to add them.
            self._release_hint_said = True
            self.speaker.say(NO_RELEASE_NOTES)
        entries = [e for e in self.manuals.whats_new() if e.get("source") in self.manuals.enabled]
        if not entries:
            recent = manual.recent_docs(pp)
            if recent:
                self.speaker.say(manual.speakable(manual.describe_recent(recent)))
                self._answer = {"question": "What did Pureplay update recently?",
                                "hits": [{"source": "pureplay", "doc": d["title"], "url": d.get("url", ""),
                                          "heading": "", "text": f"Updated {d['updated_at'][:10]}.",
                                          "steps": []} for d in recent],
                                "steps_said": 0, "at": time.monotonic()}
                return
            self.speaker.say("Nothing has changed in the manuals since I started keeping track.")
            return
        unheard = [e for e in entries if not e.get("heard")] or entries[:1]
        reply = None
        if self.ai.available():
            text = "\n\n".join(f"{c['kind'].upper()}: {c['title']}\n{c.get('text', '')}"
                               for e in unheard[:3] for c in e["changes"][:6])
            self.speaker.beep()
            reply = await asyncio.to_thread(self.ai.whats_new, text)
        if not reply:
            reply = " ".join(manual.describe_changes(e) for e in unheard[:2])
        self.speaker.say(manual.speakable(reply))
        await asyncio.to_thread(self.manuals.mark_heard)

    async def say_doc(self, doc, question):
        """Read out (or have the AI sum up) one whole article, e.g. release notes."""
        src = manual.RELEASES if doc["id"].startswith(("rel-", "dc-")) else "pureplay"
        hits = [{"source": src, "doc": doc["title"], "url": doc.get("url", ""), **sec}
                for sec in doc.get("sections", [])]
        if not hits:
            return
        reply = None
        if self.ai.available():
            self.speaker.beep()
            text = "\n".join(f"{h.get('heading', '')}: {h.get('text', '')} {' '.join(h.get('steps') or [])}"
                             for h in hits)
            reply = await asyncio.to_thread(self.ai.whats_new, f"{doc['title']}\n{text}")
        if not reply:
            first, _ = manual.short_answer(hits[0], question)
            reply = f"From {doc['title']}: {first}"
        self._answer = {"question": question, "hits": hits[:12], "steps_said": 0, "at": time.monotonic()}
        self.speaker.say(manual.speakable(reply))
        self.offer_steps("the full release notes")

    def maybe_update_manuals(self, force=False):
        """Start a background check of the manuals at start-up and every day (hourly look to
        see whether a day has passed). Never blocks; keeps the last good copy if offline."""
        if not answers_on(self.cfg) or (self._manual_task and not self._manual_task.done()):
            return
        if not force and time.monotonic() - self._manual_checked < 3600 and self._manual_checked:
            return
        self._manual_checked = time.monotonic()
        self._manual_task = asyncio.get_running_loop().create_task(self._update_manuals(force))

    async def _update_manuals(self, force):
        try:
            changes = await asyncio.to_thread(self.manuals.update_all, force)
        except Exception:
            log.exception("Manual update failed")
            return
        if not changes:
            if force:
                self.status("The manuals are up to date.")
            return
        names = ", ".join(manual.SOURCES[s]["short"] for s in changes)
        self.status(f"Updated {names}. Say \"Tiger, what's new\" to hear what changed.")
        if answers_settings(self.cfg)["announce_updates"] and not self.sleeping:
            self.speaker.say(f"I just got an update to {names}. Say what's new to hear about it.")
        if "pureplay" in changes:
            for name, label, mine, theirs in manual.hotkey_changes(self.manuals.data.get("pureplay"),
                                                                   self.cfg.get("hotkeys")):
                msg = (f"Pureplay's guide now says {label.title()} is {theirs.upper()}, "
                       f"but Tiger presses {mine.upper()}. Change \"{name}\" in config.json if it moved.")
                self.status(msg)
                log.warning(msg)
                if not self.sleeping:
                    self.speaker.say(f"Heads up: Pureplay's guide has a new key for {label}. "
                                     "Check Tiger's hotkeys.")

    # ---------- game events ----------
    async def on_event(self, name, data):
        ann = self.cfg.get("announce", {})
        ha = self.cfg.get("home_assistant", {})
        if name == "shot.ready_changed":
            sid = data.get("shotId")
            if data.get("ready") and sid and sid not in self.announced_shots and not self.sleeping:
                self.announced_shots.add(sid)
                if ann.get("your_turn") or ann.get("distance_on_turn"):
                    await self.announce_turn()
        elif name == "shot.completed" and ann.get("shot_result") and not self.sleeping:
            outcome = data.get("outcome")
            if outcome == "Holed":
                self.speaker.say("In the hole!")
            elif not data.get("isPutt") and data.get("carryM"):
                carry, unit = self.units_distance(data["carryM"])
                left = data.get("endDistToHoleM")
                msg = f"Carry {spoken_number(carry)}."
                if outcome in ("OB", "Water", "Lost"):
                    msg += f" {'Out of bounds' if outcome == 'OB' else outcome}."
                elif left:
                    if outcome == "Green":
                        msg += f" {spoken_number(left * M_TO_FT)} feet left."
                    else:
                        msg += f" {spoken_number(self.units_distance(left)[0])} to go."
                self.speaker.say(msg)
        elif name == "match.started":
            self.announced_shots.clear()
            if ha.get("enabled") and ha.get("auto_dim_on_round_start"):
                await self.do_lights("dim")
        elif name == "match.ended":
            if ha.get("enabled") and ha.get("auto_brighten_on_round_end"):
                await self.do_lights("bright")
        elif name == "context.invalidated":
            self.announced_shots.clear()

    # ---------- new players: offer to save their bag ----------
    def has_own_bag(self, name):
        return any(k.strip().lower() == name.strip().lower()
                   for k in (self.cfg.get("player_bags") or {}))

    def maybe_offer_bag(self, player):
        """First time a player on this PC is up: ask whether to save their bag in Tiger."""
        name = ((player or {}).get("name") or "").strip()
        if not name or not self.cfg.get("bag_offer", True) or not player.get("bag"):
            return                                   # bag is None for players on other sims
        low = name.lower()
        declined = {n.strip().lower() for n in self.cfg.get("bag_offer_declined") or []}
        if low in self._bag_asked or low in declined or self.has_own_bag(name):
            return
        self._bag_asked.add(low)
        self._question = ("save_bag", dict(player), time.monotonic() + 20)
        if self.ducker is not None:
            self.ducker.hold("listening", 20)
        self.speaker.say(f"{self.spoken_name(player)}, I haven't seen you before. "
                         "Want me to save your bag? Say yes or no.")

    def bag_from_pureplay(self, player):
        """A Tiger bag for this player from their Pureplay bag: their clubs with the default
        bag's carries, and their Pureplay club names as their own names where those are
        sayable and new (lofts like "56°" already work without a name)."""
        default = self.cfg.get("carry_yards") or {}
        carries, names = {}, {}
        for b in player.get("bag") or []:
            ctype = b.get("type")
            if not ctype or ctype == "Putter":
                continue
            yards = default.get(ctype, DEFAULT_CARRY_YARDS.get(ctype))
            if yards is not None:
                carries[ctype] = yards
            name = (b.get("name") or "").strip()
            spoken = club_name_words(name)
            if spoken and spoken not in CLUB_LOOKUP and loft_in_name(name) is None:
                trial = dict(names)
                trial.setdefault(ctype, []).append(name)
                if not check_club_names(trial):
                    names = trial
        return {"carry_yards": carries, "club_names": names}

    async def do_answer(self, yes):
        q, self._question = self._question, None
        if self.ducker is not None:
            self.ducker.release("listening", after=0.6)
        if not q or time.monotonic() > q[2]:
            return                                   # nothing was asked: ignore
        kind, player, _ = q
        if kind == "show_steps":
            if yes is False:
                self.speaker.say("Okay.")
            else:
                await self.show_steps(yes if isinstance(yes, str) else None)
            return
        if isinstance(yes, str):
            self._question = q                       # "side screen" doesn't answer this one
            return
        if kind == "save_bag":
            name = player.get("name") or ""
            spoken = self.spoken_name(player)
            if yes:
                bags = dict(self.cfg.get("player_bags") or {})
                bags[name] = self.bag_from_pureplay(player)
                if self.save({"player_bags": bags}):
                    self.speaker.say(f"Saved. {spoken} has their own bag now. "
                                     "Check the distances in Tiger Settings, Bag.")
            else:
                declined = list(self.cfg.get("bag_offer_declined") or [])
                if name not in declined:
                    declined.append(name)
                if self.save({"bag_offer_declined": declined}):
                    self.speaker.say(f"Okay, {spoken} will use the default bag.")

    async def announce_turn(self):
        ann = self.cfg.get("announce", {})
        try:
            snap, player = await self.active_player()
        except ApiError:
            return
        if not player:
            return
        parts = []
        if ann.get("your_turn") and len(snap.get("players") or []) > 1:
            parts.append(f"{self.spoken_name(player)}, you're up.")
        m = player.get("distanceToHoleM")
        if ann.get("distance_on_turn") and m:
            if player.get("lie") == "Green" or (player.get("hole") or {}).get("onGreen"):
                parts.append(f"{spoken_number(m * M_TO_FT)} feet.")
            else:
                d, unit = self.units_distance(m)
                parts.append(f"{spoken_number(d)} to the pin.")
        if parts:
            self.speaker.say(" ".join(parts))
        self.maybe_offer_bag(player)


STEPS_TITLE = "Tiger Steps"
NO_RELEASE_NOTES = ("I don't have Pureplay's release notes yet. Pureplay posts them on Discord. "
                    "Copy them into Tiger Settings, Answers, Add release notes.")
ANSWER_DEFAULTS = {"enabled": True, "sources": {k: v["default"] for k, v in manual.SOURCES.items()},
                   "show_steps": "ask", "screen": "main", "side_monitor": "",
                   "announce_updates": True, "min_confidence": 0.6, "close_after_s": 180}


def answers_settings(cfg):
    a = dict(ANSWER_DEFAULTS)
    a.update((cfg or {}).get("answers") or {})
    a["sources"] = {**ANSWER_DEFAULTS["sources"], **(a.get("sources") or {})}
    return a


def answers_on(cfg):
    return bool(answers_settings(cfg)["enabled"])


def enabled_sources(cfg):
    a = answers_settings(cfg)
    return [k for k, on in a["sources"].items() if on and k in manual.SOURCES]


# ---------------------------------------------------------------------------
def load_config(base_dir):
    try:
        cfg = config_store.load_config(base_dir)
    except ConfigError as e:
        print(e)
        sys.exit(1)
    return raise_old_confidence(base_dir, cfg)


def raise_old_confidence(base_dir, cfg):
    """One-time change for copies set up before 2026-12-01: the old default confidence (0.55)
    let Tiger act on mumbled room conversation, so it is raised to the new default once.
    A value someone picked themselves (anything but 0.55) is left alone, and so is 0.55 if
    they set it back after this change."""
    if cfg.get("min_confidence_updated") or cfg.get("min_confidence") != OLD_DEFAULT_MIN_CONFIDENCE:
        return cfg
    try:
        return config_store.update_config(base_dir, {"min_confidence": DEFAULT_MIN_CONFIDENCE,
                                                     "min_confidence_updated": True})
    except (ConfigError, OSError) as e:
        log.warning("Couldn't raise min_confidence: %s", e)
        return cfg


def main(argv=None):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Tiger - voice control for Pureplay")
    ap.add_argument("--type", action="store_true", help="type commands instead of using the mic")
    ap.add_argument("--dry-run", action="store_true", help="don't send any keystrokes")
    ap.add_argument("--list-mics", action="store_true", help="show microphones and exit")
    ap.add_argument("--list-windows", action="store_true", help="show window titles and exit")
    ap.add_argument("--debug", action="store_true", help="show everything the recogniser hears")
    ap.add_argument("--list-voices", action="store_true", help="show installed voices and exit")
    ap.add_argument("--say", metavar="TEXT", help="speak TEXT with the configured voice and exit")
    ap.add_argument("--voice", metavar="NAME", help="voice to use (overrides config.json)")
    ap.add_argument("--settings", action="store_true", help="open the Tiger Settings window")
    ap.add_argument("--update", action="store_true", help="update Tiger from GitHub (update.bat)")
    ap.add_argument("--steps", metavar="FILE", help=argparse.SUPPRESS)        # the Tiger Steps window
    ap.add_argument("--update-manuals", action="store_true",
                    help="download the latest manuals now and exit")
    ap.add_argument("--from-zip", metavar="ZIP", help=argparse.SUPPRESS)
    ap.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--target", metavar="FOLDER", help=argparse.SUPPRESS)
    ap.add_argument("--find", action="store_true", help=argparse.SUPPRESS)  # Tiger_Update.bat
    ap.add_argument("--hint", metavar="FOLDER", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.update:
        from .updater import run as run_update
        if args.find:
            # Run from a fresh download by Tiger_Update.bat: find the person's own Tiger folder.
            from .updater import choose_tiger_folder
            target = choose_tiger_folder(hints=[args.hint], skip=[base_dir])
            if not target:
                print("No Tiger folder chosen, so nothing was changed.")
                sys.exit(1)
        else:
            target = os.path.abspath(args.target) if args.target else base_dir
        sys.exit(run_update(target, zip_path=args.from_zip, assume_yes=args.yes))

    if args.steps:
        from .steps_window import main as steps_main
        steps_main(args.steps)
        return

    if args.update_manuals:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        cfg = config_store.load_config(base_dir)
        m = manual.Manuals(base_dir, enabled_sources(cfg))
        changes = m.update_all(force=True)
        for src in m.enabled:
            i = m.info(src)
            print(f"{manual.SOURCES[src]['label']}: {i['docs']} articles, {i['sections']} sections"
                  + (f" - couldn't check: {i['error']}" if i["error"] else ""))
        for src, ch in changes.items():
            print(manual.describe_changes({"source": src, "date": manual.now_iso(), "changes": ch}))
        return

    if args.settings:
        from .settings_window import main as settings_main
        settings_main(base_dir)
        return

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    try:
        # tiger_log.txt: what Tiger heard and did, plus warnings, for checking afterwards.
        log_path = os.path.join(base_dir, LOG_FILE)
        if os.path.exists(log_path) and os.path.getsize(log_path) > 512 * 1024:
            os.replace(log_path, log_path + ".old")
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter("%(asctime)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        logging.getLogger().addHandler(fh)
    except OSError:
        pass

    if args.list_mics:
        from .audio import list_mics
        print("\n".join(list_mics()))
        return
    if args.list_voices:
        from .audio import list_voices
        print("\n".join(list_voices()))
        return
    if args.list_windows:
        for _, title in keys.list_windows():
            print(title)
        return

    if sys.platform == "win32":
        os.system("title Tiger Voice Control")
        if not args.type:
            # Only one listening copy at a time (e.g. if the sim launcher is run twice).
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            _mutex = kernel32.CreateMutexW(None, False, config_store.MUTEX_NAME)
            if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
                print("Tiger is already running.")
                return
            main._mutex = _mutex                 # keep the handle alive

    cfg = load_config(base_dir)
    from .audio import Speaker, Listener, voice_info
    v = cfg.get("voice", {})
    messages = []
    speaker = Speaker(v.get("enabled", True), v.get("rate", 190), v.get("volume", 1.0),
                      args.voice or v.get("name"), on_message=messages.append,
                      engine="windows" if args.voice else v.get("engine", "windows"),
                      azure=azure_settings(cfg), base_dir=base_dir)
    if args.say:
        speaker.say(args.say)
        speaker.wait_until_done()
        for m in messages:
            print(m)
        return
    try:
        voices = voice_info()
    except Exception as e:      # not Windows / no pywin32
        log.debug("Can't list voices: %s", e)
        voices = []
    voices += azure_voice_entries(base_dir, cfg)
    tiger = Tiger(cfg, base_dir, speaker, dry_run=args.dry_run, voices=voices)
    speaker.on_message = tiger.status
    ducker = music.Ducker(lambda: tiger.cfg, speaker, on_message=tiger.status)
    tiger.ducker = ducker
    speaker.before_say = ducker.before_speech
    speaker.after_say = ducker.after_speech
    ducker.start()
    for m in messages:
        tiger.status(m)
    stop = threading.Event()

    def start_input():
        if args.type:
            tiger.input_mode = "type"
            print(f"Type commands (e.g. '{tiger.vocab.wake_word} seven iron'). Ctrl+C to quit.")
            def typer():
                while tiger.loop is None:            # piped input can arrive before Tiger is up
                    time.sleep(0.05)
                for line in sys.stdin:
                    line = " ".join(number_phrases(int(w))[0] if w.isdigit() and 0 < int(w) < 400 else w
                                    for w in line.strip().lower().replace(",", " ").split())
                    if line and not line.startswith(tiger.vocab.wake_word + " "):
                        line = f"{tiger.vocab.wake_word} {line}"
                    if line:
                        tiger.submit_text(line, 1.0, {"text": line, "conf": 1.0})
            threading.Thread(target=typer, daemon=True).start()
        else:
            model = cfg["vosk_model"]
            if not os.path.isabs(model):
                model = os.path.join(base_dir, model)
            if not os.path.isdir(model):
                print(f"Speech model not found at {model}. Run setup.bat first.")
                sys.exit(1)
            mic = cfg.get("mic", {})
            def on_text(text, conf, free=None):
                if args.debug:
                    print(f"  (heard: '{text}' {conf:.2f})" +
                          (f"  (any words: '{free['text']}' {free['conf']:.2f})" if free else ""))
                tiger.submit_text(text, conf, free)
            listener = Listener(model, tiger.vocab.grammar(), on_text,
                                device=mic.get("device"), sample_rate=mic.get("sample_rate", 16000),
                                speaker=speaker, wake_word=tiger.vocab.wake_word,
                                on_wake=ducker.on_wake_word, on_heard=ducker.on_heard,
                                free_speech=answers_on(cfg))
            tiger.listener = listener
            threading.Thread(target=listener.run, args=(stop,), daemon=True).start()
        print(f"Tiger is ready. Say '{tiger.vocab.wake_word}' then a command.")

    async def runner():
        start_input()
        await tiger.run()

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        stop.set()
        print("Bye.")
    finally:
        ducker.stop()
        config_store.write_status(base_dir, {"running": False})
