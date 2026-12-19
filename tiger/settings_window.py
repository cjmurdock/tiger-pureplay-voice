"""Tiger Settings: a small window for the settings people usually change.

    Voice        pick a voice, hear a preview, set speed and volume
    Microphone   pick the mic, watch a live level meter, set how sure Tiger must be
    Bag          your clubs: carry distances and your own names for them
    Music        Spotify: music volume, turning it down for voices, playlists by name
    Answers      "Tiger, how do I ...": which manuals, where the full steps go, the AI add-on
    Status       is Tiger running, is it paired with Pureplay (and how), re-pair

    Updates      check GitHub for a new version and install it in one click

Start it with "Tiger Settings.bat" or "python tiger.py --settings". Changes are saved to
config.json straight away (keeping everything else in the file), and a running Tiger picks
them up within a second, so there's no need to restart it.
"""
import array
import math
import os
import queue
import subprocess
import threading
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import config_store
from .config_store import ConfigError, get, tiger_is_running

PREVIEW_TEXT = "You're up. One fifty to the pin."

from .commands import ALL_CLUB_TYPES

# Clubs always shown on the Bag tab, longest first (Accessory API club types).
CLUB_ORDER = (["Driver", "Wood3", "Wood4", "Wood5", "Wood7", "Wood9",
               "Hybrid2", "Hybrid3", "Hybrid4", "Hybrid5", "Hybrid6"] +
              [f"Iron{n}" for n in range(2, 10)] +
              ["PitchingWedge", "GapWedge", "SandWedge", "LobWedge"])


def club_label(club_type):
    from .commands import club_spoken
    return club_spoken(club_type).capitalize()


class SettingsWindow:
    def __init__(self, root, base_dir):
        self.root = root
        self.base_dir = base_dir
        self.cfg = {}
        self.cfg_error = None
        self._cfg_mtime = None
        self._save_jobs = {}
        self._preview = None              # Speaker used for previews (created on first use)
        self.voices = []
        self.mic_stream = None
        self.mic_level = 0.0
        self.mic_devices = []
        self._ui = queue.Queue()          # work from background threads, run on the UI thread
        self.latest = None
        self.updating = False
        self._channels_stop = None         # threading.Event while the sound-channel meter runs
        self.channels = []

        root.title("Tiger Settings")
        root.minsize(700, 640)
        self.load_config()

        style = ttk.Style()
        style.configure("Hint.TLabel", foreground="#555555")
        style.configure("Good.TLabel", foreground="#1a7f37")
        style.configure("Bad.TLabel", foreground="#b42318")
        style.configure("Big.TLabel", font=("Segoe UI", 11, "bold"))

        self.banner = ttk.Label(root, style="Bad.TLabel", wraplength=600, padding=(12, 8, 12, 0))
        self.banner.pack(fill="x")
        self.tabs = {}
        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="both", expand=True, padx=10, pady=10)
        self.build_voice_tab()
        self.build_mic_tab()
        self.build_distance_tab()
        self.build_players_tab()
        self.build_music_tab()
        self.build_answers_tab()
        self.build_status_tab()
        self.build_update_tab()
        self.saved_label = ttk.Label(root, style="Hint.TLabel", padding=(12, 0, 12, 10))
        self.saved_label.pack(fill="x")

        self.nb.bind("<<NotebookTabChanged>>", self.on_tab_changed)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show_config_error()
        self.root.after(500, self.tick)

    def current_tab(self):
        sel = self.nb.select()
        return next((n for n, t in self.tabs.items() if str(t) == sel), None)

    # ------------------------------------------------------------------ config
    def load_config(self):
        try:
            self.cfg = config_store.load_config(self.base_dir)
            self.cfg_error = None
        except ConfigError as e:
            self.cfg_error = str(e)
        self._cfg_mtime = config_store.config_mtime(self.base_dir)

    def show_config_error(self):
        if self.cfg_error:
            self.banner.configure(text=f"{self.cfg_error}  Settings can't be saved until it's fixed.")
            return
        other = config_store.tiger_running_elsewhere(self.base_dir)
        if other is not None:
            where = other or "another folder"
            self.banner.configure(text=f"The Tiger that's running is the copy in {where}, but this "
                                       f"Tiger Settings is for {self.base_dir}. Changes and updates "
                                       f"here won't reach it: open Tiger Settings from {where} "
                                       "(or say \"Tiger, open settings\").")
        else:
            self.banner.configure(text="")

    def save(self, changes, what="Saved"):
        try:
            self.cfg = config_store.update_config(self.base_dir, changes)
            self.cfg_error = None
        except (ConfigError, OSError) as e:
            self.cfg_error = str(e)
            self.show_config_error()
            return False
        self._cfg_mtime = config_store.config_mtime(self.base_dir)
        self.show_config_error()
        when = ("Tiger is using it now." if tiger_is_running(self.base_dir)
                else "Tiger will use it the next time it starts.")
        self.saved_label.configure(text=f"{what}. {when}")
        return True

    def save_later(self, key, changes, what, delay=600):
        """Save after a slider stops moving, rather than on every pixel."""
        pending = self._save_jobs.pop(key, None)
        if pending:
            self.root.after_cancel(pending[0])

        def run():
            self._save_jobs.pop(key, None)
            self.save(changes(), what)
        self._save_jobs[key] = (self.root.after(delay, run), run)

    # ------------------------------------------------------------------ voice tab
    def build_voice_tab(self):
        from .audio import rate_to_step, RATE_MIN_STEP, RATE_MAX_STEP
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Voice")
        self.tabs["Voice"] = tab
        v = self.cfg.get("voice", {})

        top = ttk.Frame(tab)
        top.pack(fill="x")
        self.engine_var = tk.StringVar(value=v.get("engine") or "windows")
        ttk.Radiobutton(top, text="Windows voices (built in)", value="windows",
                        variable=self.engine_var, command=self.show_engine).pack(side="left")
        ttk.Radiobutton(top, text="Azure voices (most natural, free Azure key)", value="azure",
                        variable=self.engine_var, command=self.show_engine).pack(side="left", padx=(16, 0))
        self.engine_note = ttk.Label(tab, style="Hint.TLabel", wraplength=640, justify="left")
        self.engine_note.pack(anchor="w", pady=(4, 0))

        self.voice_area = ttk.Frame(tab)
        self.voice_area.pack(fill="both", expand=True, pady=(6, 6))

        # --- Windows voices
        self.win_frame = ttk.Frame(self.voice_area)
        lf = ttk.Frame(self.win_frame)
        lf.pack(fill="both", expand=True)
        self.voice_tree = ttk.Treeview(lf, columns=("lang", "gender", "use"), height=7,
                                       selectmode="browse")
        for col, text, width in (("#0", "Voice", 150), ("lang", "Language", 220),
                                 ("gender", "", 80), ("use", "", 110)):
            self.voice_tree.heading(col, text=text)
            self.voice_tree.column(col, width=width)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.voice_tree.yview)
        self.voice_tree.configure(yscrollcommand=sb.set)
        self.voice_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.voice_tree.bind("<Double-1>", lambda e: self.preview())
        ttk.Button(self.win_frame, text="Use the Windows default",
                   command=self.use_default_voice).pack(anchor="e", pady=(6, 0))

        # --- Azure voices
        self.az_frame = ttk.Frame(self.voice_area)
        keyrow = ttk.Frame(self.az_frame)
        keyrow.pack(fill="x")
        az = self.cfg.get("azure") or {}
        ttk.Label(keyrow, text="Key").pack(side="left")
        self.az_key = tk.StringVar(value=az.get("key", ""))
        ttk.Entry(keyrow, textvariable=self.az_key, show="•", width=34).pack(side="left", padx=(6, 12))
        ttk.Label(keyrow, text="Region").pack(side="left")
        self.az_region = tk.StringVar(value=az.get("region", ""))
        ttk.Entry(keyrow, textvariable=self.az_region, width=12).pack(side="left", padx=(6, 12))
        self.az_connect_btn = ttk.Button(keyrow, text="Connect", command=self.azure_connect)
        self.az_connect_btn.pack(side="left")
        lf2 = ttk.Frame(self.az_frame)
        lf2.pack(fill="both", expand=True, pady=(6, 0))
        self.az_tree = ttk.Treeview(lf2, columns=("accent", "gender", "lib", "use"), height=6,
                                    selectmode="browse")
        for col, text, width in (("#0", "Voice", 120), ("accent", "Accent", 190),
                                 ("gender", "", 70), ("lib", "Library", 120), ("use", "", 90)):
            self.az_tree.heading(col, text=text)
            self.az_tree.column(col, width=width)
        sb2 = ttk.Scrollbar(lf2, orient="vertical", command=self.az_tree.yview)
        self.az_tree.configure(yscrollcommand=sb2.set)
        self.az_tree.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        self.az_tree.bind("<Double-1>", lambda e: self.preview())
        self.az_tree.bind("<<TreeviewSelect>>", lambda e: self.show_library_count())
        dl = ttk.Frame(self.az_frame)
        dl.pack(fill="x", pady=(6, 0))
        self.dl_btn = ttk.Button(dl, text="Download voice library", command=self.start_download)
        self.dl_btn.pack(side="left")
        self.dl_stop_btn = ttk.Button(dl, text="Stop", command=self.stop_download)
        self.dl_stop_btn.pack(side="left", padx=(6, 10))
        self.dl_stop_btn.state(["disabled"])
        self.dl_bar = ttk.Progressbar(dl, maximum=100, length=160)
        self.dl_bar.pack(side="left")
        self.dl_label = ttk.Label(dl, style="Hint.TLabel")
        self.dl_label.pack(side="left", padx=(10, 0))

        # --- shared: speed, volume, preview
        sliders = ttk.Frame(tab)
        sliders.pack(fill="x")
        sliders.columnconfigure(1, weight=1)
        ttk.Label(sliders, text="Speed").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.rate_var = tk.IntVar(value=rate_to_step(v.get("rate", 190)))
        ttk.Scale(sliders, from_=RATE_MIN_STEP, to=RATE_MAX_STEP, variable=self.rate_var,
                  command=lambda _: self.on_rate()).grid(row=0, column=1, sticky="ew")
        self.rate_label = ttk.Label(sliders, width=12)
        self.rate_label.grid(row=0, column=2, sticky="w", padx=(10, 0))
        ttk.Label(sliders, text="Volume").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        self.vol_var = tk.IntVar(value=int(round(float(v.get("volume", 1.0)) * 100)))
        ttk.Scale(sliders, from_=10, to=100, variable=self.vol_var,
                  command=lambda _: self.on_volume()).grid(row=1, column=1, sticky="ew", pady=(6, 0))
        self.vol_label = ttk.Label(sliders, width=12)
        self.vol_label.grid(row=1, column=2, sticky="w", padx=(10, 0), pady=(6, 0))
        self.update_slider_labels()

        pv = ttk.Frame(tab)
        pv.pack(fill="x", pady=(10, 0))
        ttk.Label(pv, text="Preview line").pack(side="left", padx=(0, 10))
        self.preview_var = tk.StringVar(value=PREVIEW_TEXT)
        ttk.Entry(pv, textvariable=self.preview_var).pack(side="left", fill="x", expand=True)

        btns = ttk.Frame(tab)
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="Preview", command=self.preview).pack(side="left")
        ttk.Button(btns, text="Stop", command=self.stop_preview).pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="Use this voice", command=self.use_voice).pack(side="right")
        self.download_stop = None
        self.load_voices()
        self.load_azure_voices()
        self.show_engine()

    def show_engine(self):
        engine = self.engine_var.get()
        for f in (self.win_frame, self.az_frame):
            f.pack_forget()
        if engine == "azure":
            self.az_frame.pack(fill="both", expand=True)
            self.engine_note.configure(
                text="Microsoft's neural voices. Enter the key and region of your Azure Speech "
                     "resource (see the setup guide), press Connect, pick a voice and download its "
                     "library: every line Tiger says is saved on this PC, so it plays instantly and "
                     "without internet. A library is about 90,000 characters; Azure's free tier "
                     "allows 500,000 a month.")
        else:
            self.win_frame.pack(fill="both", expand=True)
            self.engine_note.configure(text="The voices built into Windows. Double-click one, or "
                                            "press Preview, to hear it.")

    def load_voices(self):
        try:
            from .audio import voice_info
            self.voices = voice_info()
        except Exception as e:
            self.voices = []
            self.voice_tree.insert("", "end", text="(can't list voices)", values=(str(e)[:60], "", ""))
            return
        for v in self.voices:
            self.voice_tree.insert("", "end", iid=v["description"], text=v["name"],
                                   values=(v["language"], v["gender"], ""))
        self.mark_voice_in_use(select=True)

    def voice_in_use(self):
        """The Windows voice Tiger uses: what a running Tiger reports, otherwise config.json."""
        st = config_store.read_status(self.base_dir)
        if st and st.get("running") and st.get("voice") and tiger_is_running(self.base_dir) \
                and st.get("voice_setting") == get(self.cfg, "voice.name") \
                and not str(st.get("voice")).startswith("Azure"):
            return st["voice"]
        want = (get(self.cfg, "voice.name") or "").lower().strip()
        if not want:
            return None
        for v in self.voices:
            if v["name"].lower() == want or v["description"].lower() == want:
                return v["description"]
        for v in self.voices:
            if want in v["description"].lower():
                return v["description"]
        return None

    def mark_voice_in_use(self, select=False):
        azure_on = get(self.cfg, "voice.engine") == "azure"
        current = None if azure_on else self.voice_in_use()
        for v in self.voices:
            self.voice_tree.set(v["description"], "use", "✓ in use" if v["description"] == current else "")
        if select and current and self.voice_tree.exists(current):
            self.voice_tree.selection_set(current)
            self.voice_tree.see(current)
        az_current = get(self.cfg, "voice.azure_voice") if azure_on else None
        for iid in self.az_tree.get_children():
            self.az_tree.set(iid, "use", "✓ in use" if iid == az_current else "")
        if select and az_current and self.az_tree.exists(az_current):
            self.az_tree.selection_set(az_current)
            self.az_tree.see(az_current)
        name = get(self.cfg, "voice.name")
        if not azure_on and name and current is None and self.voices and \
                getattr(self, "_warned_missing", None) != name:
            self._warned_missing = name
            self.saved_label.configure(
                text=f"config.json asks for '{name}', which isn't installed here, so Tiger uses "
                     "the Windows default. Pick a voice and press Use this voice.")

    def selected_voice(self):
        sel = self.voice_tree.selection()
        return next((v for v in self.voices if sel and v["description"] == sel[0]), None)

    # --- Azure
    def azure_tts(self):
        from .azure_tts import AzureTTS
        return AzureTTS(self.az_key.get(), self.az_region.get())

    def load_azure_voices(self, voices=None):
        from .voice_library import load_voice_list
        self.az_voices = voices if voices is not None else load_voice_list(self.base_dir)
        self.az_tree.delete(*self.az_tree.get_children())
        for v in self.az_voices:
            self.az_tree.insert("", "end", iid=v["id"], text=v["name"],
                                values=(v["accent"], v["gender"], "", ""))
        if not self.az_voices:
            self.dl_label.configure(text="Enter your key and region, then press Connect.")
        self.mark_voice_in_use(select=True)
        if not self.az_tree.selection():
            first = next((i for i in ("en-CA-LiamNeural", "en-CA-ClaraNeural") if self.az_tree.exists(i)),
                         None)
            if first:
                self.az_tree.selection_set(first)
                self.az_tree.see(first)
        self.refresh_library_counts()

    def azure_connect(self):
        tts = self.azure_tts()
        if not tts.configured:
            self.dl_label.configure(text="Enter the key and region first.")
            return
        self.save({"azure.key": tts.key, "azure.region": tts.region}, "Azure key saved")
        self.az_connect_btn.state(["disabled"])
        self.dl_label.configure(text="Connecting to Azure...")

        def done(result):
            from .voice_library import save_voice_list
            self.az_connect_btn.state(["!disabled"])
            if isinstance(result, Exception):
                self.dl_label.configure(text=str(result))
                return
            try:
                save_voice_list(self.base_dir, result)
            except OSError:
                pass
            self.load_azure_voices(result)
            self.dl_label.configure(text=f"Connected: {len(result)} English voices.")
        self.run_in_background(tts.list_voices, done)

    def selected_azure(self):
        sel = self.az_tree.selection()
        return next((v for v in self.az_voices if sel and v["id"] == sel[0]), None)

    def current_lines(self):
        """Every sentence the library needs, for this config and these players."""
        from .lines import repertoire
        names = {n for n in (self.cfg.get("player_names") or {}).values() if n}
        for p in (config_store.read_status(self.base_dir) or {}).get("players") or []:
            names.add((self.cfg.get("player_names") or {}).get(p) or p)
        voice_names = [v["name"] for v in self.az_voices] + [v["name"] for v in self.voices]
        from .spotify_web import SpotifyWeb, speakable
        playlists = [speakable(p["name"]) for p in SpotifyWeb(self.base_dir).cached_playlists()]
        return repertoire(self.cfg, sorted(names), voice_names, playlist_names=playlists)

    def library_for(self, voice_id):
        from .voice_library import VoiceLibrary
        return VoiceLibrary(self.base_dir, voice_id, int(round(self.rate_var.get())))

    def refresh_library_counts(self):
        """Fill the Library column (in the background: it checks a few thousand files)."""
        from .voice_library import downloaded_voices
        have = set(downloaded_voices(self.base_dir))
        ids = [v["id"] for v in self.az_voices if v["id"] in have]
        lines = self.current_lines()

        def work():
            return {i: self.library_for(i).count(lines) for i in ids}

        def done(counts):
            if isinstance(counts, Exception):
                return
            total = len(lines)
            for iid in self.az_tree.get_children():
                n = counts.get(iid, 0)
                text = "" if not n else ("✓ complete" if n >= total else f"{n * 100 // total}%")
                self.az_tree.set(iid, "lib", text)
            self.show_library_count(counts, total)
        self.run_in_background(work, done)

    def show_library_count(self, counts=None, total=None):
        v = self.selected_azure()
        if v is None or self.download_stop is not None:
            return
        if counts is None:
            lines = self.current_lines()
            total, n = len(lines), self.library_for(v["id"]).count(lines)
        else:
            n = counts.get(v["id"], 0)
        speed = int(round(self.rate_var.get()))
        sp = "" if speed == 0 else f" at speed {speed:+d}"
        self.dl_bar["value"] = 100 * n / total if total else 0
        self.dl_label.configure(
            text=f"{v['name']}{sp}: {n:,} of {total:,} lines on this PC." if n < total else
            f"{v['name']}{sp}: all {total:,} lines are on this PC.")

    def start_download(self):
        v = self.selected_azure()
        tts = self.azure_tts()
        if v is None:
            self.dl_label.configure(text="Pick a voice first.")
            return
        if not tts.configured:
            self.dl_label.configure(text="Enter the key and region, and press Connect, first.")
            return
        lib, lines = self.library_for(v["id"]), self.current_lines()
        self.download_stop = threading.Event()
        stop = self.download_stop
        self.dl_btn.state(["disabled"])
        self.dl_stop_btn.state(["!disabled"])

        def progress(done, total, note):
            def ui():
                self.dl_bar["value"] = 100 * done / total if total else 0
                self.dl_label.configure(text=note or f"Downloading {v['name']}: {done:,} of {total:,}")
            self._ui.put(ui)

        def finished(result):
            self.download_stop = None
            self.dl_btn.state(["!disabled"])
            self.dl_stop_btn.state(["disabled"])
            if isinstance(result, Exception):
                self.dl_label.configure(text=f"Download stopped: {result}")
            self.refresh_library_counts()
        self.run_in_background(lambda: lib.download(tts, lines, progress, stop), finished)

    def stop_download(self):
        if self.download_stop is not None:
            self.download_stop.set()
            self.dl_label.configure(text="Stopping after this batch...")

    # --- shared
    def update_slider_labels(self):
        step = int(round(self.rate_var.get()))
        self.rate_label.configure(text="Normal" if step == 0 else f"{step:+d}")
        self.vol_label.configure(text=f"{int(round(self.vol_var.get()))}%")

    def on_rate(self):
        from .audio import step_to_rate
        self.update_slider_labels()
        self.save_later("rate", lambda: {"voice.rate": step_to_rate(int(round(self.rate_var.get())))},
                        "Speed saved")
        if self.engine_var.get() == "azure":
            job = getattr(self, "_count_job", None)
            if job:
                self.root.after_cancel(job)
            self._count_job = self.root.after(700, self.refresh_library_counts)

    def on_volume(self):
        self.update_slider_labels()
        self.save_later("volume", lambda: {"voice.volume": round(self.vol_var.get() / 100, 2)},
                        "Volume saved")

    def preview_speaker(self):
        from .audio import Speaker
        if self._preview is None:
            self._preview = Speaker(True, base_dir=self.base_dir)
        self._preview.stop()
        return self._preview

    def preview(self, text=None):
        from .audio import step_to_rate
        rate = step_to_rate(int(round(self.rate_var.get())))
        text = text or self.preview_var.get().strip() or PREVIEW_TEXT
        if self.engine_var.get() == "azure":
            v = self.selected_azure()
            if v is None:
                self.saved_label.configure(text="Pick an Azure voice first (press Connect if the list is empty).")
                return
            sp = self.preview_speaker()
            sp.configure(rate=rate, volume=self.vol_var.get() / 100, engine="azure",
                         azure={"key": self.az_key.get().strip(), "region": self.az_region.get().strip(),
                                "voice": v["id"]})
        else:
            v = self.selected_voice()
            if v is None:
                self.saved_label.configure(text="Pick a voice in the list first.")
                return
            sp = self.preview_speaker()
            sp.configure(voice_name=v["description"], rate=rate, volume=self.vol_var.get() / 100,
                         engine="windows")
        sp.say(text)

    def stop_preview(self):
        if self._preview is not None:
            self._preview.stop()

    def use_voice(self):
        if self.engine_var.get() == "azure":
            v = self.selected_azure()
            if v is None:
                self.saved_label.configure(text="Pick an Azure voice first.")
                return
            tts = self.azure_tts()
            changes = {"voice.engine": "azure", "voice.azure_voice": v["id"]}
            if tts.configured:
                changes.update({"azure.key": tts.key, "azure.region": tts.region})
            if self.save(changes, f"{v['name']} saved"):
                self.mark_voice_in_use()
            return
        v = self.selected_voice()
        if v is None:
            self.saved_label.configure(text="Pick a voice in the list first.")
            return
        if self.save({"voice.engine": "windows", "voice.name": v["name"]}, f"{v['name']} saved"):
            self.mark_voice_in_use()

    def use_default_voice(self):
        if self.save({"voice.engine": "windows", "voice.name": None}, "Windows default voice saved"):
            self.mark_voice_in_use()

    # ------------------------------------------------------------------ players tab
    def build_players_tab(self):
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Players")
        self.tabs["Players"] = tab
        ttk.Label(tab, text="How Tiger says each player's name. Pureplay names like \"cjmurdock\" "
                            "can be said as a real name (\"Cameron\") in \"you're up\" and the score. "
                            "Players appear here once Tiger has seen them in a round, or add a name "
                            "yourself.", style="Hint.TLabel", wraplength=640, justify="left").pack(anchor="w")
        lf = ttk.Frame(tab)
        lf.pack(fill="both", expand=True, pady=(8, 8))
        self.players_tree = ttk.Treeview(lf, columns=("say",), height=8, selectmode="browse")
        self.players_tree.heading("#0", text="Pureplay name")
        self.players_tree.heading("say", text="Tiger says")
        self.players_tree.column("#0", width=260)
        self.players_tree.column("say", width=260)
        self.players_tree.pack(side="left", fill="both", expand=True)
        self.players_tree.bind("<<TreeviewSelect>>", lambda e: self.player_selected())
        form = ttk.Frame(tab)
        form.pack(fill="x")
        ttk.Label(form, text="Pureplay name").grid(row=0, column=0, sticky="w")
        self.pp_name = tk.StringVar()
        ttk.Entry(form, textvariable=self.pp_name, width=26).grid(row=1, column=0, sticky="w", padx=(0, 12))
        ttk.Label(form, text="Say it as").grid(row=0, column=1, sticky="w")
        self.pp_say = tk.StringVar()
        ttk.Entry(form, textvariable=self.pp_say, width=26).grid(row=1, column=1, sticky="w", padx=(0, 12))
        b = ttk.Frame(form)
        b.grid(row=1, column=2, sticky="w")
        ttk.Button(b, text="Save", command=self.save_player).pack(side="left")
        ttk.Button(b, text="Remove", command=self.remove_player).pack(side="left", padx=(6, 0))
        ttk.Button(b, text="Test", command=self.test_player).pack(side="left", padx=(6, 0))
        self.refresh_players()

    def refresh_players(self):
        names = dict(self.cfg.get("player_names") or {})
        seen = (config_store.read_status(self.base_dir) or {}).get("players") or []
        keys = list(names) + [p for p in seen if p not in names]
        sel = self.players_tree.selection()
        self.players_tree.delete(*self.players_tree.get_children())
        for k in keys:
            self.players_tree.insert("", "end", iid=k, text=k, values=(names.get(k) or k,))
        if sel and self.players_tree.exists(sel[0]):
            self.players_tree.selection_set(sel[0])

    def player_selected(self):
        sel = self.players_tree.selection()
        if sel:
            self.pp_name.set(sel[0])
            self.pp_say.set((self.cfg.get("player_names") or {}).get(sel[0], ""))

    def save_player(self):
        pp, say = self.pp_name.get().strip(), self.pp_say.get().strip()
        if not pp:
            self.saved_label.configure(text="Type the name exactly as Pureplay shows it.")
            return
        names = dict(self.cfg.get("player_names") or {})
        names[pp] = say or pp
        if self.save({"player_names": names}, f"{pp} will be called {say or pp}"):
            self.refresh_players()

    def remove_player(self):
        pp = self.pp_name.get().strip()
        names = dict(self.cfg.get("player_names") or {})
        if pp in names:
            del names[pp]
            if self.save({"player_names": names}, f"{pp} removed"):
                self.pp_say.set("")
                self.refresh_players()

    def test_player(self):
        say = self.pp_say.get().strip() or self.pp_name.get().strip()
        if not say:
            return
        engine = get(self.cfg, "voice.engine") or "windows"
        from .audio import step_to_rate
        sp = self.preview_speaker()
        v = self.cfg.get("voice", {})
        az = self.cfg.get("azure") or {}
        sp.configure(voice_name=v.get("name") or "", rate=v.get("rate", step_to_rate(0)),
                     volume=v.get("volume", 1.0), engine=engine,
                     azure={"key": az.get("key", ""), "region": az.get("region", ""),
                            "voice": v.get("azure_voice", "")})
        sp.say(f"{say}, you're up.")

    # ------------------------------------------------------------------ answers tab
    def answers(self):
        from .app import answers_settings
        return answers_settings(self.cfg)

    def save_answers(self, **changes):
        a = dict(self.cfg.get("answers") or {})
        a.update(changes)
        self.save({"answers": a}, "Saved")

    def build_answers_tab(self):
        from . import manual, screens, ai
        a = self.answers()
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Answers")
        self.tabs["Answers"] = tab
        self.ans_on = tk.BooleanVar(value=bool(a["enabled"]))
        ttk.Checkbutton(tab, text="Answer questions, like \"Tiger, how do I change the green speed?\"",
                        variable=self.ans_on,
                        command=lambda: self.save_answers(enabled=bool(self.ans_on.get()))).pack(anchor="w")
        ttk.Label(tab, text="Tiger looks the answer up in its own copy of the manuals, with no AI "
                            "and no internet needed. It checks for new versions when it starts and "
                            "once a day.", style="Hint.TLabel", wraplength=640, justify="left").pack(anchor="w")

        src = ttk.Frame(tab)
        src.pack(fill="x", pady=(8, 0))
        src.columnconfigure(1, weight=1)
        self.ans_src, self.ans_src_info = {}, {}
        for r, (key, info) in enumerate(manual.SOURCES.items()):
            var = tk.BooleanVar(value=bool(a["sources"].get(key)))
            self.ans_src[key] = var
            ttk.Checkbutton(src, text=info["label"], variable=var,
                            command=lambda: self.save_answers(
                                sources={k: bool(v.get()) for k, v in self.ans_src.items()})).grid(
                row=r, column=0, sticky="w")
            lab = ttk.Label(src, style="Hint.TLabel")
            lab.grid(row=r, column=1, sticky="w", padx=(12, 0))
            self.ans_src_info[key] = lab
        upd = ttk.Frame(tab)
        upd.pack(fill="x", pady=(4, 0))
        ttk.Button(upd, text="Check for new versions now", command=self.update_manuals_now).pack(side="left")
        ttk.Button(upd, text="Add release notes...", command=self.add_release_notes).pack(
            side="left", padx=(6, 0))
        self.ans_upd_label = ttk.Label(upd, style="Hint.TLabel")
        self.ans_upd_label.pack(side="left", padx=(10, 0))
        self.ans_announce = tk.BooleanVar(value=bool(a["announce_updates"]))
        ttk.Checkbutton(tab, text="Tell me when a manual changes (then say \"Tiger, what's new\")",
                        variable=self.ans_announce,
                        command=lambda: self.save_answers(announce_updates=bool(self.ans_announce.get()))
                        ).pack(anchor="w", pady=(4, 0))

        ttk.Separator(tab).pack(fill="x", pady=10)
        ttk.Label(tab, text="The full steps", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Tiger says the first steps. For the rest it can put them on a screen, or "
                            "you can say \"Tiger, next step\".", style="Hint.TLabel", wraplength=640,
                  justify="left").pack(anchor="w")
        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(4, 0))
        self.ans_show = tk.StringVar(value=a["show_steps"])
        ttk.Label(row, text="Show them:").pack(side="left")
        for val, text in (("ask", "Ask me each time"), ("always", "Always"), ("never", "Never")):
            ttk.Radiobutton(row, text=text, value=val, variable=self.ans_show,
                            command=lambda: self.save_answers(show_steps=self.ans_show.get())).pack(
                side="left", padx=(8, 0))
        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(4, 0))
        self.ans_screen = tk.StringVar(value=a["screen"])
        ttk.Label(row, text="On:").pack(side="left")
        ttk.Radiobutton(row, text="Main screen (beside the game)", value="main",
                        variable=self.ans_screen, command=self.save_screen).pack(side="left", padx=(8, 0))
        ttk.Radiobutton(row, text="Side screen:", value="side", variable=self.ans_screen,
                        command=self.save_screen).pack(side="left", padx=(8, 0))
        self.monitors = screens.monitors()
        labels = [m["label"] for m in self.monitors] or ["(only one screen found)"]
        self.ans_mon = tk.StringVar(value=next((m["label"] for m in self.monitors
                                                if m["name"] == a["side_monitor"]), "Any screen but the game's"))
        cb = ttk.Combobox(row, textvariable=self.ans_mon, values=["Any screen but the game's"] + labels,
                          state="readonly", width=26)
        cb.pack(side="left", padx=(6, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.save_screen())
        ttk.Button(row, text="Test", command=self.test_steps_window).pack(side="left", padx=(6, 0))

        ttk.Separator(tab).pack(fill="x", pady=10)
        ai_cfg = self.cfg.get("ai") or {}
        ttk.Label(tab, text="AI add-on (optional)", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Better answers in Tiger's own words, using your own free API key, so it "
                            "costs you nothing and nobody else's use counts against you. Only your "
                            "question and the bits of the manual Tiger found are sent. With no key, or "
                            "once the free limit runs out for the day, Tiger goes back to reading the "
                            "manual itself.", style="Hint.TLabel", wraplength=640, justify="left").pack(anchor="w")
        self.ai_on = tk.BooleanVar(value=bool(ai_cfg.get("enabled")))
        ttk.Checkbutton(tab, text="Use the AI add-on", variable=self.ai_on,
                        command=self.save_ai).pack(anchor="w", pady=(4, 0))
        form = ttk.Frame(tab)
        form.pack(fill="x", pady=(2, 0))
        self.ai_provider = tk.StringVar(value=ai.PROVIDERS.get(ai_cfg.get("provider", "gemini"),
                                                               ai.PROVIDERS["gemini"]))
        self.ai_key = tk.StringVar(value=ai_cfg.get("api_key", ""))
        self.ai_model = tk.StringVar(value=ai_cfg.get("model", "") or ai.AUTO_MODEL)
        self.ai_base = tk.StringVar(value=ai_cfg.get("base_url", ""))
        ttk.Label(form, text="Service").grid(row=0, column=0, sticky="w")
        pc = ttk.Combobox(form, textvariable=self.ai_provider, values=list(ai.PROVIDERS.values()),
                          state="readonly", width=44)
        pc.grid(row=0, column=1, sticky="w", columnspan=2)
        pc.bind("<<ComboboxSelected>>", lambda e: self.save_ai())
        ttk.Label(form, text="API key").grid(row=1, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.ai_key, show="•", width=46).grid(row=1, column=1, sticky="w")
        ttk.Button(form, text="Get a free key", command=lambda: self.open_url(ai.GEMINI_KEY_PAGE)).grid(
            row=1, column=2, sticky="w", padx=(6, 0))
        ttk.Label(form, text="Model").grid(row=2, column=0, sticky="w")
        self.ai_model_box = ttk.Combobox(form, textvariable=self.ai_model, values=[ai.AUTO_MODEL], width=43)
        self.ai_model_box.grid(row=2, column=1, sticky="w")
        self.ai_model_box.bind("<<ComboboxSelected>>", lambda e: self.save_ai())
        ttk.Button(form, text="List models", command=self.load_ai_models).grid(
            row=2, column=2, sticky="w", padx=(6, 0))
        self.ai_base_label = ttk.Label(form, text="Address")
        self.ai_base_entry = ttk.Entry(form, textvariable=self.ai_base, width=46)
        for v in (self.ai_key, self.ai_model, self.ai_base):
            v.trace_add("write", lambda *_: self.save_later("ai", self.ai_changes, "AI add-on saved"))
        b = ttk.Frame(tab)
        b.pack(fill="x", pady=(4, 0))
        ttk.Button(b, text="Test", command=self.test_ai).pack(side="left")
        self.ai_test_label = ttk.Label(b, style="Hint.TLabel", wraplength=560, justify="left")
        self.ai_test_label.pack(side="left", padx=(10, 0))
        self.show_ai_fields()
        self.refresh_answers()

    def provider_key(self):
        from . import ai
        return next((k for k, v in ai.PROVIDERS.items() if v == self.ai_provider.get()), "gemini")

    def show_ai_fields(self):
        if self.provider_key() == "openai":
            self.ai_base_label.grid(row=3, column=0, sticky="w")
            self.ai_base_entry.grid(row=3, column=1, sticky="w")
        else:
            self.ai_base_label.grid_remove()
            self.ai_base_entry.grid_remove()

    def ai_changes(self):
        from . import ai
        return {"ai": {"enabled": bool(self.ai_on.get()), "provider": self.provider_key(),
                       "api_key": self.ai_key.get().strip(),
                       "model": ai.clean_model(self.ai_model.get()) if self.provider_key() == "gemini"
                       else self.ai_model.get().strip(),
                       "base_url": self.ai_base.get().strip()}}

    def load_ai_models(self):
        """Fill the Model list with what the key can use (Gemini)."""
        from . import ai
        cfg = dict(self.cfg)
        cfg.update(self.ai_changes())
        cfg["ai"]["enabled"] = True
        helper = ai.Helper()
        helper.configure(cfg)
        if helper.client is None:
            self.ai_test_label.configure(text="Paste your API key first.", style="Bad.TLabel")
            return
        if self.provider_key() != "gemini":
            self.ai_test_label.configure(text="Type the model name your service gives you.",
                                         style="Hint.TLabel")
            return
        self.ai_test_label.configure(text="Getting the list of models...", style="Hint.TLabel")

        def work():
            names = helper.models()

            def ui():
                if names:
                    self.ai_model_box.configure(values=[ai.AUTO_MODEL] + names)
                    self.ai_test_label.configure(text=f"{len(names)} models. Automatic picks "
                                                 f"{names[0]}.", style="Good.TLabel")
                else:
                    self.ai_test_label.configure(text="Couldn't get the list. Check the key, then "
                                                 "press Test.", style="Bad.TLabel")
            self._ui.put(ui)
        threading.Thread(target=work, daemon=True).start()

    def save_ai(self):
        self.show_ai_fields()
        self.save(self.ai_changes(), "AI add-on saved")

    def test_ai(self):
        from . import ai
        cfg = dict(self.cfg)
        cfg.update(self.ai_changes())
        cfg["ai"]["enabled"] = True
        helper = ai.Helper()
        helper.configure(cfg)
        self.ai_test_label.configure(text="Testing...", style="Hint.TLabel")

        def work():
            ok, msg = helper.test()
            fixed = ok and bool(getattr(helper.client, "note", "")) and self.provider_key() == "gemini"

            def ui():
                self.ai_test_label.configure(text=msg, style="Good.TLabel" if ok else "Bad.TLabel")
                if fixed:                      # the typed model didn't exist: go back to automatic
                    self.ai_model.set(ai.AUTO_MODEL)
                    self.save_ai()
            self._ui.put(ui)
        threading.Thread(target=work, daemon=True).start()

    def save_screen(self):
        label = self.ans_mon.get()
        name = next((m["name"] for m in self.monitors if m["label"] == label), "")
        self.save_answers(screen=self.ans_screen.get(), side_monitor=name)

    def test_steps_window(self):
        from . import screens, manual
        a = self.answers()
        mon, where = screens.pick(a["screen"], a["side_monitor"], self.cfg.get("game_window_title", "Pureplay"))
        data = {"question": "Where will the steps show", "where": where, "monitor": mon, "close_after_s": 20,
                "items": [{"title": "Tiger", "heading": "Test", "text": "This is where Tiger shows the "
                           "full steps of an answer. It closes by itself in 20 seconds, or say "
                           "\"Tiger, close the steps\".", "steps": ["Ask Tiger a question.",
                           "Say yes when Tiger offers the full steps.", "Read them here."],
                           "url": "", "source": manual.SOURCES["tiger"]["label"]}]}
        path = os.path.join(self.base_dir, manual.MANUALS_DIR, "steps_test.json")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            import json
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            python = sys.executable
            pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
            if sys.platform == "win32" and os.path.exists(pythonw):
                python = pythonw
            subprocess.Popen([python, os.path.join(self.base_dir, "tiger.py"), "--steps", path],
                             cwd=self.base_dir)
        except OSError as e:
            self.saved_label.configure(text=f"Couldn't open the test window: {e}")

    def add_release_notes(self):
        """Paste Pureplay's release notes from Discord so "Tiger, what's new" can read them."""
        from . import manual
        win = tk.Toplevel(self.root)
        win.title("Add Pureplay release notes")
        win.minsize(560, 420)
        win.transient(self.root)
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="Copy the release notes from Pureplay's Discord and paste them below. "
                            "Or take a screenshot of the launcher's Release Notes tab (Windows+Shift+S, "
                            "then drag over the notes) and press Ctrl+V here or click Paste screenshot; do it again for each "
                            "part if they're long. Check the words, then Save. Tiger reads them when you "
                            "ask \u201cTiger, what's new?\u201d", style="Hint.TLabel", wraplength=580,
                  justify="left").pack(anchor="w")
        ttk.Label(frm, text="Name (optional, e.g. \u201cPureplay 1.0\u201d)").pack(anchor="w", pady=(8, 0))
        title = tk.StringVar()
        ttk.Entry(frm, textvariable=title, width=50).pack(anchor="w")
        # Buttons and status are packed at the bottom first so they always show, even with
        # Windows display scaling; the text box takes whatever room is left.
        btns = ttk.Frame(frm)
        btns.pack(side="bottom", fill="x", pady=(8, 0))
        m = manual.Manuals(self.base_dir, [])
        existing = m.releases()
        status = ttk.Label(frm, style="Hint.TLabel", wraplength=580, justify="left",
                           text=("Already added: " + "; ".join(d["title"] for d in existing[:5]))
                           if existing else "")
        status.pack(side="bottom", anchor="w")
        box = tk.Text(frm, wrap="word", height=12)
        box.pack(fill="both", expand=True, pady=(8, 8))

        def save():
            try:
                doc = m.add_release(title.get(), box.get("1.0", "end"))
            except ValueError as e:
                status.configure(text=str(e), style="Bad.TLabel")
                return
            self.saved_label.configure(text=f"Added {doc['title']}. Say \u201cTiger, what's new\u201d to hear it.")
            self.refresh_answers()
            win.destroy()

        def remove_newest():
            rel = [d for d in m.releases() if d["id"].startswith("rel-")]   # pasted ones only
            if rel and messagebox.askyesno("Tiger Settings", f"Remove {rel[0]['title']}?", parent=win):
                m.remove_release(rel[0]["id"])
                rest = m.releases()
                status.configure(text=("Already added: " + "; ".join(d["title"] for d in rest[:5]))
                                 if rest else "None added.", style="Hint.TLabel")
                self.refresh_answers()
        def paste_screenshot():
            from . import ocr
            status.configure(text="Reading the screenshot...", style="Hint.TLabel")
            shot_btn.state(["disabled"])

            def work():
                try:
                    text, err = ocr.clipboard_text(), ""
                except ocr.OcrError as e:
                    text, err = "", str(e)

                def done():
                    if not win.winfo_exists():
                        return
                    shot_btn.state(["!disabled"])
                    if err:
                        status.configure(text=err, style="Bad.TLabel")
                        return
                    if box.get("1.0", "end").strip():
                        box.insert("end", "\n")
                    box.insert("end", text + "\n")
                    box.see("end")
                    status.configure(text="Added the words from the screenshot. Check them, then Save "
                                          "(or add another screenshot).", style="Hint.TLabel")
                self.root.after(0, done)
            threading.Thread(target=work, daemon=True).start()

        def on_paste(_event=None):
            """Ctrl+V: text goes in as usual; a screenshot is read with Windows' OCR."""
            try:
                text = win.clipboard_get()
            except tk.TclError:
                text = ""
            if text:
                box.insert("insert", text)
            else:
                paste_screenshot()
            return "break"
        box.bind("<<Paste>>", on_paste)
        box.bind("<Control-v>", on_paste)
        box.bind("<Control-V>", on_paste)

        ttk.Button(btns, text="Save", command=save).pack(side="left")
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="Remove the newest", command=remove_newest).pack(side="right")
        shot_btn = ttk.Button(btns, text="Paste screenshot", command=paste_screenshot)
        shot_btn.pack(side="left", padx=(18, 0))
        box.focus_set()

    def update_manuals_now(self):
        if tiger_is_running(self.base_dir):
            config_store.send_request(self.base_dir, "manual_update")
            self.ans_upd_label.configure(text="Tiger is checking...")
            return
        from . import manual
        from .app import enabled_sources
        self.ans_upd_label.configure(text="Checking...")

        def work():
            m = manual.Manuals(self.base_dir, enabled_sources(self.cfg))
            changes = m.update_all(force=True)
            errs = [manual.SOURCES[s]["short"] for s in m.enabled if m.info(s)["error"]]
            msg = ("Couldn't reach " + ", ".join(errs) + "; kept the copy I have." if errs else
                   "Updated: " + ", ".join(manual.SOURCES[s]["short"] for s in changes) if changes
                   else "Up to date.")
            self._ui.put(lambda: (self.ans_upd_label.configure(text=msg), self.refresh_answers()))
        threading.Thread(target=work, daemon=True).start()

    def refresh_answers(self):
        from . import manual
        st = config_store.read_status(self.base_dir) or {}
        info = st.get("manuals") if tiger_is_running(self.base_dir) else None
        if not info:
            m = manual.Manuals(self.base_dir, [])
            info = {s: m.info(s) for s in manual.SOURCES}
        for key, lab in self.ans_src_info.items():
            i = info.get(key) or {}
            if key == "tiger":
                text = f"{i.get('sections', 0)} sections, from this copy of Tiger"
            elif key == manual.RELEASES:
                text = (f"{i['docs']} added" if i.get("docs") else "none yet") + \
                    " (copy them from Pureplay's Discord: Add release notes...)"
            elif not i.get("docs"):
                text = "not downloaded yet" + (f" ({i['error']})" if i.get("error") else "")
            else:
                when = (i.get("checked_at") or "")[:16].replace("T", " ")
                text = (f"{i['docs']} articles, {i['sections']} sections; "
                        + (f"checked {when} UTC" if i.get("downloaded") else "the copy that came with Tiger"))
                if i.get("error"):
                    text += f"; last check failed ({i['error'][:60]})"
            lab.configure(text=text)
        if st.get("manuals_updating"):
            self.ans_upd_label.configure(text="Tiger is checking...")
        ai_st = st.get("ai") or {}
        if ai_st.get("error") and self.ai_test_label.cget("text") in ("", "Testing..."):
            self.ai_test_label.configure(text=f"Last try: {ai_st['error']}", style="Bad.TLabel")

    # ------------------------------------------------------------------ music tab
    def build_music_tab(self):
        from . import music
        from .spotify_web import REDIRECT_URI
        m = music.settings(self.cfg)
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Music")
        self.tabs["Music"] = tab
        wrap = 640

        self.music_on = tk.BooleanVar(value=bool(m["enabled"]))
        ttk.Checkbutton(tab, text="Let Tiger control Spotify on this PC", variable=self.music_on,
                        command=self.save_music_switches).pack(anchor="w")
        ttk.Label(tab, text="Say \"Tiger, play music\", \"pause\", \"next song\", \"what's playing\", "
                            "\"music louder\". Tiger also turns the music down whenever someone "
                            "needs to be heard, then brings it back. Only Spotify's volume changes, "
                            "never Pureplay's.", style="Hint.TLabel", wraplength=wrap,
                  justify="left").pack(anchor="w", pady=(2, 8))

        grid = ttk.Frame(tab)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        ttk.Label(grid, text="Music volume").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.music_vol = tk.IntVar(value=int(m["volume"]))
        ttk.Scale(grid, from_=0, to=100, variable=self.music_vol,
                  command=lambda _: self.on_music_slider()).grid(row=0, column=1, sticky="ew")
        self.music_vol_lbl = ttk.Label(grid, width=6)
        self.music_vol_lbl.grid(row=0, column=2, padx=(8, 0))
        ttk.Label(grid, text="Turn it down to").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        self.music_duck = tk.IntVar(value=int(m["duck_to"]))
        ttk.Scale(grid, from_=0, to=80, variable=self.music_duck,
                  command=lambda _: self.on_music_slider()).grid(row=1, column=1, sticky="ew", pady=(6, 0))
        self.music_duck_lbl = ttk.Label(grid, width=6)
        self.music_duck_lbl.grid(row=1, column=2, padx=(8, 0), pady=(6, 0))
        ttk.Label(grid, text="(of the music volume)", style="Hint.TLabel").grid(
            row=1, column=3, sticky="w", padx=(4, 0), pady=(6, 0))

        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Turn it down:").pack(side="left", padx=(0, 8))
        self.duck_wake = tk.BooleanVar(value=bool(m["duck_on_wake_word"]))
        self.duck_tiger = tk.BooleanVar(value=bool(m["duck_while_tiger_talks"]))
        self.duck_chat = tk.BooleanVar(value=bool(m["duck_for_chat"]))
        for text, var in (("when I say the wake word", self.duck_wake),
                          ("while Tiger talks", self.duck_tiger),
                          ("for Pureplay voice chat", self.duck_chat)):
            ttk.Checkbutton(row, text=text, variable=var,
                            command=self.save_music_switches).pack(side="left", padx=(0, 10))
        ttk.Button(row, text="Test", command=self.test_duck).pack(side="right")
        self.update_music_labels()

        ttk.Separator(tab).pack(fill="x", pady=12)
        ttk.Label(tab, text="Pureplay voice chat", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="These are the programs making sound right now. While someone in your "
                            "party talks, watch for the line that jumps, select it and press "
                            "\"This is voice chat\". Tiger then turns the music down whenever it "
                            "has sound.", style="Hint.TLabel", wraplength=wrap,
                  justify="left").pack(anchor="w", pady=(2, 6))
        cf = ttk.Frame(tab)
        cf.pack(fill="x")
        self.chan_tree = ttk.Treeview(cf, columns=("level",), height=4, selectmode="browse")
        self.chan_tree.heading("#0", text="Sound from")
        self.chan_tree.heading("level", text="Level")
        self.chan_tree.column("#0", width=300)
        self.chan_tree.column("level", width=300)
        self.chan_tree.pack(side="left", fill="x", expand=True)
        cb = ttk.Frame(tab)
        cb.pack(fill="x", pady=(6, 0))
        ttk.Button(cb, text="This is voice chat", command=self.pick_chat_channel).pack(side="left")
        ttk.Button(cb, text="Clear", command=lambda: self.set_chat_channel("")).pack(
            side="left", padx=(6, 0))
        self.chat_msg = ttk.Label(cb, style="Hint.TLabel", wraplength=440)
        self.chat_msg.pack(side="left", padx=(10, 0))
        self.show_chat_choice()

        ttk.Separator(tab).pack(fill="x", pady=12)
        ttk.Label(tab, text="Playlists, shuffle and liked songs (Spotify Premium)",
                  style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="1. Open the Spotify dashboard, sign in and press Create app. Any name "
                            "and description. Redirect URI: " + REDIRECT_URI + " (Copy puts it on "
                            "the clipboard). Tick Web API, then Save.\n"
                            "2. Open the app's Settings, copy its Client ID, paste it below and "
                            "press Connect. Approve Tiger in the browser.\n"
                            "Then say \"Tiger, play my <playlist name>\", \"shuffle\", "
                            "\"like this song\".", style="Hint.TLabel", wraplength=wrap,
                  justify="left").pack(anchor="w", pady=(2, 6))
        sp = ttk.Frame(tab)
        sp.pack(fill="x")
        ttk.Button(sp, text="Open Spotify dashboard", command=lambda: self.open_url(
            "https://developer.spotify.com/dashboard")).pack(side="left")
        ttk.Button(sp, text="Copy redirect URI", command=lambda: self.copy_text(REDIRECT_URI)).pack(
            side="left", padx=(6, 0))
        sp2 = ttk.Frame(tab)
        sp2.pack(fill="x", pady=(6, 0))
        ttk.Label(sp2, text="Client ID").pack(side="left", padx=(0, 8))
        self.sp_client = tk.StringVar(value=m["spotify_client_id"])
        ttk.Entry(sp2, textvariable=self.sp_client, width=40).pack(side="left")
        self.sp_connect_btn = ttk.Button(sp2, text="Connect", command=self.spotify_connect)
        self.sp_connect_btn.pack(side="left", padx=(6, 0))
        ttk.Button(sp2, text="Disconnect", command=self.spotify_disconnect).pack(side="left", padx=(6, 0))
        self.sp_msg = ttk.Label(tab, wraplength=wrap, justify="left")
        self.sp_msg.pack(anchor="w", pady=(6, 0))
        self.show_spotify()

    def update_music_labels(self):
        self.music_vol_lbl.configure(text=f"{int(self.music_vol.get())}%")
        self.music_duck_lbl.configure(text=f"{int(self.music_duck.get())}%")

    def on_music_slider(self):
        self.update_music_labels()
        self.save_later("music_sliders", lambda: {"music.volume": int(self.music_vol.get()),
                                                  "music.duck_to": int(self.music_duck.get())},
                        "Music volume saved")

    def save_music_switches(self):
        self.save({"music.enabled": bool(self.music_on.get()),
                   "music.duck_on_wake_word": bool(self.duck_wake.get()),
                   "music.duck_while_tiger_talks": bool(self.duck_tiger.get()),
                   "music.duck_for_chat": bool(self.duck_chat.get())}, "Music settings saved")

    def test_duck(self):
        if not tiger_is_running(self.base_dir):
            self.saved_label.configure(text="Start Tiger first. It does the turning down.")
            return
        config_store.send_request(self.base_dir, "say",
                                  text="Testing. The music should dip while I talk, then come back.")
        self.saved_label.configure(text="Tiger is talking. Listen for the music to dip.")

    def start_channel_meter(self):
        self.stop_channel_meter()
        from . import music
        if not music.IS_WINDOWS:
            self.chat_msg.configure(text="Only works on Windows.")
            return
        stop = self._channels_stop = threading.Event()

        def run():
            music._com_init()
            peaks = {}
            while not stop.is_set():
                try:
                    chans = music.sound_channels()
                    for c in chans:
                        peaks[c["key"]] = max(c["level"], peaks.get(c["key"], 0) * 0.8)
                    rows = [(c["key"], c, peaks[c["key"]]) for c in chans]
                    self._ui.put(lambda rows=rows: self.show_channels(rows))
                except Exception as e:
                    self._ui.put(lambda e=e: self.chat_msg.configure(
                        text=f"Can't read the sound channels ({e}). Run setup.bat again."))
                    return
                stop.wait(0.15)
        threading.Thread(target=run, daemon=True).start()

    def stop_channel_meter(self):
        if self._channels_stop is not None:
            self._channels_stop.set()
            self._channels_stop = None

    def show_channels(self, rows):
        if self._channels_stop is None:
            return
        from .music import describe_channel
        chosen = get(self.cfg, "music.chat_channel") or ""
        counts = {}
        keys = []
        for key, c, peak in rows:
            if c["app"] == "spotify.exe":
                continue
            app = c["app"]
            counts[app] = counts.get(app, 0) + 1
            several = sum(1 for _, x, _ in rows if x["app"] == app) > 1
            name = describe_channel(c, counts[app] if several else None)
            if key == chosen:
                name = "✔ " + name + "  (voice chat)"
            bar = "█" * int(round(min(1.0, peak) * 30))
            keys.append(key)
            if self.chan_tree.exists(key):
                self.chan_tree.item(key, text=name, values=(bar,))
            else:
                self.chan_tree.insert("", "end", iid=key, text=name, values=(bar,))
        for iid in self.chan_tree.get_children():
            if iid not in keys:
                self.chan_tree.delete(iid)
        self.channels = rows

    def pick_chat_channel(self):
        sel = self.chan_tree.selection()
        if not sel:
            self.chat_msg.configure(text="Select the line that jumps when someone talks.")
            return
        self.set_chat_channel(sel[0])

    def set_chat_channel(self, key):
        if self.save({"music.chat_channel": key},
                     "Voice chat channel saved" if key else "Voice chat channel cleared"):
            self.show_chat_choice()

    def show_chat_choice(self):
        key = get(self.cfg, "music.chat_channel") or ""
        if not key:
            self.chat_msg.configure(text="No voice chat channel chosen yet.")
        else:
            self.chat_msg.configure(text="Voice chat: " + key.split("|")[0].removesuffix(".exe") +
                                    " (marked ✔ when it's playing).")

    def show_spotify(self):
        from .spotify_web import saved_login, SpotifyWeb
        tok = saved_login(self.base_dir)
        if tok and tok.get("refresh_token"):
            n = len(SpotifyWeb(self.base_dir).cached_playlists())
            prod = tok.get("product") or ""
            warn = "" if prod in ("premium", "") else \
                f" This account is {prod}, but Spotify only allows this with Premium."
            self.sp_msg.configure(text=f"Connected as {tok.get('user') or 'you'}. "
                                       f"{n} playlists known (Tiger checks again every 30 minutes)."
                                       + warn, style="Bad.TLabel" if warn else "Good.TLabel")
        else:
            self.sp_msg.configure(text="Not connected. Play, pause, next song and what's playing "
                                       "still work without this.", style="TLabel")

    def spotify_connect(self):
        from .spotify_web import login
        cid = self.sp_client.get().strip()
        if not cid:
            self.sp_msg.configure(text="Paste the Client ID from your Spotify app first.",
                                  style="Bad.TLabel")
            return
        self.save({"music.spotify_client_id": cid}, "Client ID saved")
        self.sp_connect_btn.state(["disabled"])
        self.sp_msg.configure(text="Waiting for you to approve Tiger in the browser...", style="TLabel")

        def done(result):
            self.sp_connect_btn.state(["!disabled"])
            if isinstance(result, Exception):
                self.sp_msg.configure(text=f"Couldn't connect: {result}", style="Bad.TLabel")
                return
            self.show_spotify()
            self.saved_label.configure(text=f"Spotify connected as {result}. Tiger will load your "
                                            "playlists in a few seconds.")
        self.run_in_background(lambda: login(self.base_dir, cid), done)

    def spotify_disconnect(self):
        from .spotify_web import logout
        logout(self.base_dir)
        self.show_spotify()
        self.saved_label.configure(text="Spotify disconnected from Tiger.")

    def open_url(self, url):
        import webbrowser
        webbrowser.open(url)

    def copy_text(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.saved_label.configure(text=f"Copied {text}")

    # ------------------------------------------------------------------ microphone tab
    def build_mic_tab(self):
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Microphone")
        self.tabs["Microphone"] = tab
        ttk.Label(tab, text="Pick the mic Tiger listens on, then talk from where you stand to hit. "
                            "The bar should jump well into the middle when you speak.",
                  style="Hint.TLabel", wraplength=590).pack(anchor="w")

        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(10, 0))
        ttk.Label(row, text="Microphone").pack(side="left", padx=(0, 10))
        self.mic_var = tk.StringVar()
        self.mic_combo = ttk.Combobox(row, textvariable=self.mic_var, state="readonly")
        self.mic_combo.pack(side="left", fill="x", expand=True)
        self.mic_combo.bind("<<ComboboxSelected>>", lambda e: self.start_meter())
        ttk.Button(row, text="Refresh", command=self.load_mics).pack(side="left", padx=(6, 0))

        meter = ttk.Frame(tab)
        meter.pack(fill="x", pady=(14, 0))
        ttk.Label(meter, text="Level").pack(side="left", padx=(0, 10))
        self.level_bar = ttk.Progressbar(meter, maximum=100)
        self.level_bar.pack(side="left", fill="x", expand=True)
        self.mic_msg = ttk.Label(tab, style="Hint.TLabel", wraplength=590)
        self.mic_msg.pack(anchor="w", pady=(6, 0))

        btns = ttk.Frame(tab)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Use this microphone", command=self.use_mic).pack(side="right")

        ttk.Separator(tab).pack(fill="x", pady=16)
        ttk.Label(tab, text="How sure Tiger must be before acting", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Move right if Tiger acts on things you didn't say. Move left if it "
                            "ignores you. 0.85 suits most rooms.",
                  style="Hint.TLabel", wraplength=590).pack(anchor="w", pady=(2, 6))
        conf = ttk.Frame(tab)
        conf.pack(fill="x")
        self.conf_var = tk.DoubleVar(value=float(self.cfg.get("min_confidence", 0.85)))
        ttk.Label(conf, text="Relaxed").pack(side="left")
        ttk.Scale(conf, from_=0.30, to=0.90, variable=self.conf_var,
                  command=lambda _: self.on_conf()).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Label(conf, text="Strict").pack(side="left")
        self.conf_label = ttk.Label(conf, width=6)
        self.conf_label.pack(side="left", padx=(10, 0))
        self.conf_label.configure(text=f"{self.conf_var.get():.2f}")

        ttk.Separator(tab).pack(fill="x", pady=16)
        ttk.Label(tab, text="Wake word", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="The word you say before every command. Pick one you won't say by "
                            "accident, ideally two or three syllables, and not a golf word you'd use when "
                            "talking (for example jarvis or jeeves). Tiger restarts to use it.",
                  style="Hint.TLabel", wraplength=640).pack(anchor="w", pady=(2, 6))
        wrow = ttk.Frame(tab)
        wrow.pack(fill="x")
        self.wake_var = tk.StringVar(value=self.cfg.get("wake_word", "tiger"))
        ttk.Entry(wrow, textvariable=self.wake_var, width=20).pack(side="left")
        self.wake_btn = ttk.Button(wrow, text="Check and use", command=self.change_wake_word)
        self.wake_btn.pack(side="left", padx=(8, 0))
        self.wake_msg = ttk.Label(wrow, style="Hint.TLabel", wraplength=420)
        self.wake_msg.pack(side="left", padx=(10, 0))
        self.load_mics()

    def load_mics(self):
        try:
            from .audio import input_devices
            self.mic_devices = input_devices()
            self.mic_error = None
        except Exception as e:
            self.mic_devices = []
            self.mic_error = f"Can't list microphones ({e})."
        names = ["Windows default microphone"] + [n for _, n in self.mic_devices]
        self.mic_combo["values"] = names
        want = get(self.cfg, "mic.device")
        current = "Windows default microphone"
        if want is not None:
            frag = str(want).lower()
            match = next((n for i, n in self.mic_devices
                          if (isinstance(want, int) and i == want) or frag in n.lower()), None)
            current = match or f"{want} (not plugged in?)"
        self.mic_var.set(current)
        self.mic_msg.configure(text=self.mic_error or "")

    def selected_mic(self):
        """(sounddevice index or None, name or None)"""
        name = self.mic_var.get()
        for i, n in self.mic_devices:
            if n == name:
                return i, n
        return None, None

    def start_meter(self):
        self.stop_meter()
        if self.current_tab() != "Microphone":
            return
        try:
            import sounddevice as sd
            idx, _ = self.selected_mic()
            if idx is None and self.mic_var.get() != "Windows default microphone":
                self.mic_msg.configure(text="That microphone isn't connected right now.")
                return
            info = sd.query_devices(idx, "input")

            def callback(indata, frames, t, status):
                samples = array.array("h", bytes(indata))
                peak = max(map(abs, samples)) if samples else 0
                self.mic_level = max(self.mic_level * 0.6, peak / 32768.0)

            self.mic_stream = sd.RawInputStream(device=idx, channels=1, dtype="int16",
                                                samplerate=int(info["default_samplerate"]),
                                                blocksize=1024, callback=callback)
            self.mic_stream.start()
            self.mic_msg.configure(text=self.mic_error or "Listening. Say \"seven iron\" from the tee.")
        except Exception as e:
            self.mic_stream = None
            self.mic_msg.configure(text=f"Can't open that microphone ({e}).")

    def stop_meter(self):
        if self.mic_stream is not None:
            try:
                self.mic_stream.stop()
                self.mic_stream.close()
            except Exception:
                pass
            self.mic_stream = None
        self.mic_level = 0.0
        self.level_bar["value"] = 0

    def update_meter(self):
        if self.mic_stream is None:
            return
        lvl = self.mic_level
        db = 20 * math.log10(lvl) if lvl > 0 else -60
        self.level_bar["value"] = max(0, min(100, (db + 60) / 60 * 100))
        self.mic_level *= 0.85

    def use_mic(self):
        idx, name = self.selected_mic()
        if name is None and self.mic_var.get() != "Windows default microphone":
            self.saved_label.configure(text="Pick a microphone that's plugged in.")
            return
        self.save({"mic.device": name}, f"{name or 'Windows default microphone'} saved")

    def change_wake_word(self):
        from .commands import check_wake_word
        from .speech_check import word_known
        word = self.wake_var.get().strip().lower()
        if word == (self.cfg.get("wake_word") or "tiger"):
            self.wake_msg.configure(text=f"\"{word}\" is already the wake word.", style="Hint.TLabel")
            return
        error, warning = check_wake_word(word)
        if error:
            self.wake_msg.configure(text=error, style="Bad.TLabel")
            return
        if warning and not messagebox.askyesno("Wake word", f"{warning}\n\nUse \"{word}\" anyway?"):
            return
        self.wake_btn.state(["disabled"])
        self.wake_msg.configure(text="Checking the speech model knows that word...", style="Hint.TLabel")
        base, cfg = self.base_dir, dict(self.cfg)

        def work():
            known = word_known(base, cfg, word)
            if known is False:
                return "unknown"
            self._ui.put(lambda: self.wake_msg.configure(text="Saving..."))
            restart = tiger_is_running(base)
            if restart:
                config_store.send_request(base, "quit")
                for _ in range(40):
                    time.sleep(0.5)
                    if not tiger_is_running(base):
                        break
            return ("saved", restart, known)

        def done(result):
            self.wake_btn.state(["!disabled"])
            if isinstance(result, Exception):
                self.wake_msg.configure(text=f"Couldn't change it: {result}", style="Bad.TLabel")
                return
            if result == "unknown":
                self.wake_msg.configure(text=f"The speech model doesn't know \"{word}\", so Tiger "
                                             "couldn't hear it. Try another word.", style="Bad.TLabel")
                return
            _, restarted, known = result
            if not self.save({"wake_word": word}, f"Wake word is now \"{word}\""):
                return
            if restarted:
                self._launch_tiger()
                self.saved_label.configure(text=f"Wake word is now \"{word}\". Tiger has been restarted.")
            note = "" if known else " (Couldn't check the speech model, so test it.)"
            self.wake_msg.configure(
                text=(f"Done. Tiger restarted: say \"{word}, seven iron\"." if restarted else
                      f"Done. Say \"{word}\" the next time Tiger starts.") + note,
                style="Good.TLabel")
        self.run_in_background(work, done)

    def on_conf(self):
        val = round(self.conf_var.get(), 2)
        self.conf_label.configure(text=f"{val:.2f}")
        self.save_later("conf", lambda: {"min_confidence": round(self.conf_var.get(), 2)},
                        "Sensitivity saved")

    # ------------------------------------------------------------------ bag tab
    def build_distance_tab(self):
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Bag")
        self.tabs["Bag"] = tab
        ttk.Label(tab, text="Clubs for each player: pick a player under \"Bag for\" to give them "
                            "their own bag; everyone else uses the default bag. Carry is in yards: Tiger uses it for \"what should I hit "
                            "from one fifty\" and when Pureplay's club suggestion is off (with it on, "
                            "Pureplay picks from your Pureplay bag). Leave a carry blank for a club "
                            "you don't carry.\nWedges by loft (\"Tiger, the 56\", \"sixty degree\") "
                            "work without setup: Tiger finds the loft in your Pureplay club names "
                            "(like 56°), or uses the usual wedge for it. \"Also call it\" adds your "
                            "own names, separated by commas, e.g. rescue for a hybrid, or 60 degree "
                            "on a sand wedge you call your 60. These are your settings: Tiger "
                            "updates never change them.",
                  style="Hint.TLabel", wraplength=700, justify="left").pack(anchor="w")
        who = ttk.Frame(tab)
        who.pack(fill="x", pady=(10, 0))
        ttk.Label(who, text="Bag for").pack(side="left", padx=(0, 6))
        self.bag_owner = tk.StringVar(value=self.DEFAULT_BAG)
        self.bag_owner_box = ttk.Combobox(who, textvariable=self.bag_owner, state="readonly",
                                          width=28, postcommand=self.update_bag_owners)
        self.bag_owner_box.pack(side="left")
        self.bag_owner_box.bind("<<ComboboxSelected>>", lambda _: self.load_bag())
        self.bag_own_btn = ttk.Button(who, text="Use the default bag", command=self.drop_player_bag)
        self.bag_owner_msg = ttk.Label(who, style="Hint.TLabel")
        self.bag_owner_msg.pack(side="left", padx=(10, 0))
        self.bag_grid = ttk.Frame(tab)
        self.bag_grid.pack(fill="x", pady=(10, 0))
        self.carry_vars = {c: tk.StringVar() for c in ALL_CLUB_TYPES}
        self.name_vars = {c: tk.StringVar() for c in ALL_CLUB_TYPES}
        self.update_bag_owners()

        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(10, 0))
        ttk.Label(row, text="Add a club").pack(side="left", padx=(0, 6))
        self.add_club_var = tk.StringVar()
        self.add_club_box = ttk.Combobox(row, textvariable=self.add_club_var, state="readonly",
                                         width=16)
        self.add_club_box.pack(side="left")
        ttk.Button(row, text="Add", command=self.add_bag_club).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="Reset to Tiger's bag", command=self.reset_bag).pack(side="right")
        ttk.Button(row, text="Save bag", command=self.save_distances).pack(side="right", padx=(0, 6))
        self.carry_msg = ttk.Label(tab, style="Bad.TLabel", wraplength=700, justify="left")
        self.carry_msg.pack(anchor="w", pady=(8, 0))
        self.load_bag()

    DEFAULT_BAG = "Everyone (default bag)"

    def update_bag_owners(self):
        """Players to choose from: names with a bag, a "say it as" name, or seen in Pureplay."""
        seen = (config_store.read_status(self.base_dir) or {}).get("players") or []
        names = []
        for n in list(self.cfg.get("player_bags") or {}) + list(self.cfg.get("player_names") or {}) + seen:
            if n and n.lower() not in {x.lower() for x in names}:
                names.append(n)
        self.bag_owner_box.configure(values=[self.DEFAULT_BAG] + names)

    def _player_bag_key(self, owner):
        for key in self.cfg.get("player_bags") or {}:
            if key.strip().lower() == owner.strip().lower():
                return key
        return None

    def current_bag(self):
        """(carry_yards, club_names, has_own_bag) for the bag owner picked at the top."""
        owner = self.bag_owner.get()
        key = None if owner == self.DEFAULT_BAG else self._player_bag_key(owner)
        if key:
            bag = (self.cfg.get("player_bags") or {})[key]
            return bag.get("carry_yards") or {}, bag.get("club_names") or {}, True
        return self.cfg.get("carry_yards") or {}, self.cfg.get("club_names") or {}, False

    def load_bag(self):
        carries, names, own = self.current_bag()
        for c in ALL_CLUB_TYPES:
            self.carry_vars[c].set(str(carries[c]) if carries.get(c) is not None else "")
            self.name_vars[c].set(", ".join(names.get(c) or []))
        self.bag_clubs = [c for c in ALL_CLUB_TYPES
                          if c in CLUB_ORDER or c == "Putter" or c in carries or names.get(c)]
        owner = self.bag_owner.get()
        if owner == self.DEFAULT_BAG:
            text = "Used for every player who doesn't have a bag of their own."
        elif own:
            text = f"{owner} has their own bag."
        else:
            text = f"{owner} uses the default bag. Change it and Save to give {owner} their own."
        self.bag_owner_msg.configure(text=text)
        if own:
            self.bag_own_btn.pack(side="left", padx=(6, 0), before=self.bag_owner_msg)
        else:
            self.bag_own_btn.pack_forget()
        self.carry_msg.configure(text="")
        self.draw_bag()
        self.update_add_list()

    def drop_player_bag(self):
        owner = self.bag_owner.get()
        key = self._player_bag_key(owner)
        if not key or not messagebox.askyesno(
                "Use the default bag", f"Remove {owner}'s own bag? {owner} will use the default "
                                       "bag again."):
            return
        bags = dict(self.cfg.get("player_bags") or {})
        bags.pop(key, None)
        if self.save({"player_bags": bags}, f"{owner} now uses the default bag"):
            self.load_bag()

    def draw_bag(self):
        for w in self.bag_grid.winfo_children():
            w.destroy()
        vcmd = (self.root.register(lambda s: s == "" or (s.isdigit() and len(s) <= 3)), "%P")
        clubs = [c for c in ALL_CLUB_TYPES if c in self.bag_clubs]
        per_col = (len(clubs) + 1) // 2
        for col in range(2):
            base = col * 4
            pad = (0 if col == 0 else 24, 6)
            ttk.Label(self.bag_grid, text="Club", style="Hint.TLabel").grid(
                row=0, column=base, sticky="w", padx=pad)
            ttk.Label(self.bag_grid, text="Carry", style="Hint.TLabel").grid(
                row=0, column=base + 1, sticky="w")
            ttk.Label(self.bag_grid, text="Also call it", style="Hint.TLabel").grid(
                row=0, column=base + 3, sticky="w")
        for n, club in enumerate(clubs):
            col, r = divmod(n, per_col)
            base, r = col * 4, r + 1
            ttk.Label(self.bag_grid, text=club_label(club)).grid(
                row=r, column=base, sticky="w", padx=(0 if col == 0 else 24, 6), pady=2)
            if club == "Putter":
                ttk.Label(self.bag_grid, text="").grid(row=r, column=base + 1)
            else:
                ttk.Entry(self.bag_grid, textvariable=self.carry_vars[club], width=5,
                          validate="key", validatecommand=vcmd).grid(row=r, column=base + 1, pady=2)
                ttk.Label(self.bag_grid, text="yd", style="Hint.TLabel").grid(
                    row=r, column=base + 2, sticky="w", padx=(3, 6))
            ttk.Entry(self.bag_grid, textvariable=self.name_vars[club], width=18).grid(
                row=r, column=base + 3, sticky="w", pady=2)

    def update_add_list(self):
        rest = [c for c in ALL_CLUB_TYPES if c not in self.bag_clubs]
        self._add_types = {club_label(c): c for c in rest}
        self.add_club_box.configure(values=list(self._add_types))
        self.add_club_var.set("")

    def add_bag_club(self):
        club = self._add_types.get(self.add_club_var.get())
        if not club:
            self.carry_msg.configure(text="Pick a club to add.")
            return
        self.bag_clubs.append(club)
        self.draw_bag()
        self.update_add_list()
        self.carry_msg.configure(text=f"{club_label(club)} added. Type its carry, then Save bag.",
                                 style="TLabel")

    def reset_bag(self):
        owner = self.bag_owner.get()
        whose = "the default bag" if owner == self.DEFAULT_BAG else f"{owner}'s bag"
        if not messagebox.askyesno("Reset the bag",
                                   f"Put Tiger's standard clubs and distances in {whose}, and "
                                   "remove its own club names?"):
            return
        from .commands import DEFAULT_CARRY_YARDS
        for c in ALL_CLUB_TYPES:
            self.carry_vars[c].set(str(DEFAULT_CARRY_YARDS[c]) if c in DEFAULT_CARRY_YARDS else "")
            self.name_vars[c].set("")
        self.bag_clubs = [c for c in ALL_CLUB_TYPES if c in CLUB_ORDER or c == "Putter"]
        self.draw_bag()
        self.update_add_list()
        self.save_distances()

    def save_distances(self):
        from .commands import check_club_names
        carries = {c: int(v.get()) for c, v in self.carry_vars.items()
                   if c != "Putter" and v.get().strip()}
        names = {}
        for c, v in self.name_vars.items():
            parts = [p.strip() for p in v.get().replace(";", ",").split(",") if p.strip()]
            if parts:
                names[c] = parts
        if not carries:
            self.carry_msg.configure(text="Enter at least one carry distance.", style="Bad.TLabel")
            return
        problems = check_club_names(names)
        if problems:
            self.carry_msg.configure(text="Not saved. " + " ".join(problems[:3]), style="Bad.TLabel")
            return
        ordered = [c for c in ALL_CLUB_TYPES if c in carries]
        odd = [(a, b) for a, b in zip(ordered, ordered[1:]) if carries[b] > carries[a]]
        self.carry_msg.configure(
            text="" if not odd else "Saved, but check: " + "; ".join(
                f"{club_label(b)} goes farther than {club_label(a).lower()}" for a, b in odd[:3]) + ".",
            style="Bad.TLabel")
        owner = self.bag_owner.get()
        if owner == self.DEFAULT_BAG:
            self.save({"carry_yards": carries, "club_names": names}, "Default bag saved")
            return
        bags = dict(self.cfg.get("player_bags") or {})
        key = self._player_bag_key(owner) or owner
        bags[key] = {"carry_yards": carries, "club_names": names}
        if self.save({"player_bags": bags}, f"{owner}'s bag saved"):
            self.load_bag()

    # ------------------------------------------------------------------ status tab
    def build_status_tab(self):
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Status")
        self.tabs["Status"] = tab
        info = ttk.Frame(tab)
        info.pack(fill="x")
        info.columnconfigure(1, weight=1)
        self.status_rows = {}
        for r, (key, label) in enumerate([("tiger", "Tiger"), ("pureplay", "Pureplay"),
                                          ("voice", "Voice"), ("mic", "Microphone"),
                                          ("music", "Music"), ("message", "Last message")]):
            ttk.Label(info, text=label, style="Big.TLabel" if r < 2 else "TLabel").grid(
                row=r, column=0, sticky="nw", padx=(0, 16), pady=4)
            val = ttk.Label(info, wraplength=460, justify="left")
            val.grid(row=r, column=1, sticky="w", pady=4)
            self.status_rows[key] = val
        self.start_btn = ttk.Button(info, text="Start Tiger", command=self.start_tiger)
        self.start_btn.grid(row=0, column=2, sticky="e")

        opts = ttk.Frame(tab)
        opts.pack(fill="x", pady=(10, 0))
        self.opt_settings_start = tk.BooleanVar(value=bool(self.cfg.get("settings_on_start", True)))
        self.opt_bag_offer = tk.BooleanVar(value=bool(self.cfg.get("bag_offer", True)))
        ttk.Checkbutton(opts, text="Open Tiger Settings whenever Tiger starts",
                        variable=self.opt_settings_start,
                        command=lambda: self.save({"settings_on_start": bool(self.opt_settings_start.get())},
                                                  "Saved")).pack(anchor="w")
        ttk.Checkbutton(opts, text="Offer to save a new player's bag the first time they're up",
                        variable=self.opt_bag_offer,
                        command=lambda: self.save({"bag_offer": bool(self.opt_bag_offer.get())},
                                                  "Saved")).pack(anchor="w")
        ttk.Separator(tab).pack(fill="x", pady=16)
        ttk.Label(tab, text="Re-pair with Pureplay", style="Big.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Use this if Pureplay shows a \"Read only\" tag next to Tiger, or Tiger "
                            "says it has no permission to change club or aim.\n"
                            "1. In Pureplay, open Settings > Accessories and click Remove next to "
                            "Tiger Voice Control.\n"
                            "2. Press the button below. Tiger forgets its old pairing and asks again.\n"
                            "3. In Pureplay, choose Aim and club (not Read only), then Allow.",
                  style="Hint.TLabel", wraplength=590, justify="left").pack(anchor="w", pady=(2, 8))
        ttk.Button(tab, text="Re-pair Tiger", command=self.repair).pack(anchor="w")

        ttk.Separator(tab).pack(fill="x", pady=16)
        files = ttk.Frame(tab)
        files.pack(fill="x")
        ttk.Button(files, text="Open Tiger folder",
                   command=lambda: self.open_path(self.base_dir)).pack(side="left")
        ttk.Button(files, text="Open config.json",
                   command=lambda: self.open_path(config_store.config_path(self.base_dir))).pack(
            side="left", padx=(6, 0))

    def refresh_status(self):
        running = tiger_is_running(self.base_dir)
        st = config_store.read_status(self.base_dir) or {}
        fresh = running and time.time() - st.get("updated", 0) < 8
        rows = self.status_rows
        if running:
            rows["tiger"].configure(text="Running", style="Good.TLabel")
            self.start_btn.state(["disabled"])
        else:
            rows["tiger"].configure(text="Not running", style="Bad.TLabel")
            self.start_btn.state(["!disabled"])
        if not fresh:
            rows["pureplay"].configure(text="Unknown (Tiger isn't running)" if not running
                                       else "Checking...", style="TLabel")
            for k in ("voice", "mic", "music", "message"):
                rows[k].configure(text="")
            return
        if st.get("control"):
            rows["pureplay"].configure(text="Connected, with aim and club control", style="Good.TLabel")
        elif st.get("read_only"):
            rows["pureplay"].configure(text="Connected READ ONLY, so Tiger can't change club or aim. "
                                            "Re-pair below.", style="Bad.TLabel")
        elif st.get("pairing_pending"):
            rows["pureplay"].configure(text="Waiting for you to approve Tiger on the Pureplay screen "
                                            "(choose Aim and club)", style="Bad.TLabel")
        else:
            rows["pureplay"].configure(text="Not connected. Is Pureplay running, with the Accessory "
                                            "API on?", style="Bad.TLabel")
        rows["voice"].configure(text=st.get("voice") or "")
        rows["mic"].configure(text=st.get("mic") or "")
        rows["music"].configure(text=self.music_status_text(st.get("music") or {}))
        msg = st.get("config_error") or st.get("message") or ""
        rows["message"].configure(text=msg.replace("\n", " ").replace("        ", " "))

    @staticmethod
    def music_status_text(ms):
        if not ms.get("enabled"):
            return "Off (turn it on in the Music tab)"
        d = ms.get("ducker") or {}
        if d.get("error"):
            return d["error"]
        if ms.get("installed") is False:
            return ("The Spotify app isn't installed on this PC. Get it from spotify.com/download "
                    "or the Microsoft Store, then sign in.")
        parts = ["Spotify is open" if d.get("spotify_found") else "Spotify isn't playing on this PC"]
        if d.get("chat_watched"):
            parts.append("watching voice chat")
        if d.get("ducked"):
            parts.append("turned down right now")
        parts.append(f"signed in as {ms['spotify_user']}, {ms.get('playlists', 0)} playlists"
                     if ms.get("spotify_user") else "not signed in to Spotify")
        return "; ".join(parts) + "."

    def start_tiger(self):
        bat = os.path.join(self.base_dir, "run_tiger.bat")
        if sys.platform != "win32" or not os.path.exists(bat):
            messagebox.showinfo("Tiger Settings", "Start Tiger with run_tiger.bat.")
            return
        if not config_store.has_speech_model(self.base_dir, self.cfg):
            messagebox.showinfo("Tiger Settings", f"This copy of Tiger ({self.base_dir}) has no "
                                "speech model yet. Run setup.bat in this folder first.")
            return
        other = config_store.tiger_running_elsewhere(self.base_dir)
        if other is not None:
            messagebox.showinfo("Tiger Settings", f"Tiger is already running from "
                                f"{other or 'another folder'}.")
            return
        self._launch_tiger()
        self.saved_label.configure(text="Starting Tiger...")

    def repair(self):
        if not messagebox.askyesno(
                "Re-pair Tiger",
                "Have you already clicked Remove next to Tiger Voice Control in Pureplay's "
                "Settings > Accessories?\n\nIf not, do that first, then press Yes."):
            return
        if tiger_is_running(self.base_dir):
            config_store.send_request(self.base_dir, "repair")
            self.saved_label.configure(text="Re-pairing. In Pureplay, choose Aim and club, then Allow.")
        else:
            try:
                os.remove(os.path.join(self.base_dir, "token.json"))
            except FileNotFoundError:
                pass
            except OSError as e:
                messagebox.showerror("Re-pair Tiger", f"Couldn't delete token.json: {e}")
                return
            self.saved_label.configure(text="Old pairing deleted. Start Tiger, then in Pureplay "
                                            "choose Aim and club, then Allow.")

    def open_path(self, path):
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])

    # ------------------------------------------------------------------ updates tab
    def build_update_tab(self):
        tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(tab, text="Updates")
        self.tabs["Updates"] = tab
        self.update_headline = ttk.Label(tab, text="Checking GitHub for updates...", style="Big.TLabel")
        self.update_headline.pack(anchor="w")
        info = ttk.Frame(tab)
        info.pack(fill="x", pady=(10, 0))
        info.columnconfigure(1, weight=1)
        ttk.Label(info, text="You have").grid(row=0, column=0, sticky="nw", padx=(0, 16), pady=3)
        self.update_mine = ttk.Label(info, wraplength=480, justify="left")
        self.update_mine.grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(info, text="Newest").grid(row=1, column=0, sticky="nw", padx=(0, 16), pady=3)
        self.update_latest = ttk.Label(info, wraplength=480, justify="left")
        self.update_latest.grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(tab, text="Updating keeps your settings (voice, microphone, distances and everything "
                            "else in config.json), your Pureplay pairing and the speech model. If Tiger "
                            "is running, it's closed for the update and started again afterwards. "
                            "The files that get replaced are saved in the backups folder.",
                  style="Hint.TLabel", wraplength=590, justify="left").pack(anchor="w", pady=(12, 10))
        btns = ttk.Frame(tab)
        btns.pack(fill="x")
        self.update_btn = ttk.Button(btns, text="Update now", command=self.start_update)
        self.update_btn.pack(side="left")
        self.check_btn = ttk.Button(btns, text="Check again", command=self.check_updates)
        self.check_btn.pack(side="left", padx=(6, 0))
        self.reopen_btn = ttk.Button(btns, text="Restart Tiger Settings", command=self.reopen)
        self.update_log = ttk.Label(tab, wraplength=590, justify="left")
        self.update_log.pack(anchor="w", pady=(12, 0))
        self.show_installed()
        self.update_btn.state(["disabled"])
        self.root.after(800, self.check_updates)

    def show_installed(self):
        from .updater import installed_version
        mine = installed_version(self.base_dir)
        self.update_mine.configure(
            text=f"{mine['date']}  {mine['message']}" if mine else
            "Not recorded (Tiger was installed or updated by hand)")

    def run_in_background(self, work, done):
        """Run work() on a thread, then done(result or exception) on the UI thread."""
        def go():
            try:
                result = work()
            except Exception as e:
                result = e
            self._ui.put(lambda: done(result))
        threading.Thread(target=go, daemon=True).start()

    def check_updates(self):
        from .updater import latest_commit
        if self.updating:
            return
        self.check_btn.state(["disabled"])
        self.update_headline.configure(text="Checking GitHub for updates...", style="Big.TLabel")
        self.run_in_background(latest_commit, self.show_check)

    def show_check(self, latest):
        from .updater import is_current, installed_version
        self.check_btn.state(["!disabled"])
        if not isinstance(latest, dict):
            self.latest = None
            self.update_headline.configure(text="Couldn't reach GitHub. Check the internet connection.",
                                           style="Bad.TLabel")
            self.update_latest.configure(text="Unknown")
            self.update_btn.state(["disabled"])
            return
        self.latest = latest
        self.update_latest.configure(text=f"{latest['date']}  {latest['message']}")
        if is_current(self.base_dir, latest):
            self.update_headline.configure(text="You have the newest version.", style="Good.TLabel")
            self.update_btn.state(["disabled"])
            self.nb.tab(self.tabs["Updates"], text="Updates")
        else:
            known = installed_version(self.base_dir) is not None
            self.update_headline.configure(
                text="An update is available." if known else
                "Update to make sure you have the newest version.", style="Bad.TLabel")
            self.update_btn.state(["!disabled"])
            self.nb.tab(self.tabs["Updates"], text="Updates (new)")

    def start_update(self):
        if self.updating or not self.latest:
            return
        self.updating = True
        self.update_btn.state(["disabled"])
        self.check_btn.state(["disabled"])
        base, latest = self.base_dir, self.latest
        say = lambda text: self._ui.put(lambda: self.update_log.configure(text=text))

        other = config_store.tiger_running_elsewhere(base)
        if other is not None and not messagebox.askyesno(
                "Update this copy?",
                f"The Tiger you're using runs from {other or 'another folder'}, not from this "
                f"folder ({base}).\n\nUpdate this copy anyway? The Tiger that's running won't be "
                f"closed or updated. To update it, open Tiger Settings from "
                f"{other or 'its folder'} instead."):
            self.updating = False
            self.update_btn.state(["!disabled"])
            self.check_btn.state(["!disabled"])
            return

        def work():
            from .updater import download_and_install
            was_running = other is None and tiger_is_running(base)
            if was_running:
                say("Closing Tiger...")
                config_store.send_request(base, "quit")
                for _ in range(40):
                    time.sleep(0.5)
                    if not tiger_is_running(base):
                        break
                else:
                    raise RuntimeError("Tiger didn't close. Close its window yourself, then press "
                                       "Update now again.")
                time.sleep(0.5)
            say("Downloading and installing the update...")
            summary = download_and_install(base, latest)
            if was_running and config_store.has_speech_model(base, self.cfg):
                say("Starting Tiger again...")
                self._launch_tiger()
            elif was_running:
                was_running = "no_model"
            summary["was_running"] = was_running
            return summary

        self.run_in_background(work, self.update_finished)

    def update_finished(self, result):
        self.updating = False
        self.check_btn.state(["!disabled"])
        if isinstance(result, Exception):
            self.update_log.configure(text=f"The update didn't finish: {result}\nYour settings and pairing "
                                           "weren't touched.", style="Bad.TLabel")
            self.update_btn.state(["!disabled"])
            return
        n = len(result["changed"])
        lines = [f"Updated {n} file{'s' if n != 1 else ''}." if n else "Your files were already current."]
        if result["new_settings"]:
            lines.append("New settings added with their defaults: " + ", ".join(result["new_settings"]) + ".")
        if result.get("packages") and not result.get("packages_ok"):
            lines.append("Some Python packages couldn't be installed. Run setup.bat once.")
        if result["was_running"] == "no_model":
            lines.append("Tiger wasn't started again: this copy has no speech model. "
                         "Run setup.bat here first.")
        elif result["was_running"]:
            lines.append("Tiger has been started again.")
        lines.append("Restart Tiger Settings to use the new version of this window.")
        self.update_log.configure(text="\n".join(lines), style="Good.TLabel")
        self.show_installed()
        self.show_check(self.latest)
        self.reopen_btn.pack(side="left", padx=(6, 0))

    def reopen(self):
        script = os.path.join(self.base_dir, "tiger.py")
        flags = 0x00000008 if sys.platform == "win32" else 0      # DETACHED_PROCESS
        subprocess.Popen([sys.executable, script, "--settings"], cwd=self.base_dir, creationflags=flags)
        self.on_close()

    def _launch_tiger(self):
        bat = os.path.join(self.base_dir, "run_tiger.bat")
        if sys.platform == "win32" and os.path.exists(bat):
            config_store.launch_tiger(self.base_dir)

    # ------------------------------------------------------------------ housekeeping
    def on_tab_changed(self, _):
        if self.current_tab() == "Microphone":
            self.start_meter()
        else:
            self.stop_meter()
        if self.current_tab() == "Status":
            self.refresh_status()
        if self.current_tab() == "Players":
            self.refresh_players()
        if self.current_tab() == "Answers":
            self.refresh_answers()
        if self.current_tab() == "Music":
            self.start_channel_meter()
            self.show_spotify()
        else:
            self.stop_channel_meter()

    def tick(self):
        """Keep up with changes made elsewhere (e.g. "Tiger, switch to Linda")."""
        try:
            while True:
                try:
                    self._ui.get_nowait()()
                except queue.Empty:
                    break
            self.update_meter()
            now = time.monotonic()
            if now - getattr(self, "_last_slow", 0) > 1.5:
                self._last_slow = now
                if now - getattr(self, "_last_where", 0) > 5:
                    self._last_where = now          # is the running Tiger this copy?
                    self.show_config_error()
                mtime = config_store.config_mtime(self.base_dir)
                if mtime != self._cfg_mtime:
                    self.load_config()
                    self.show_config_error()
                    if not self.cfg_error and not self._save_jobs:
                        from .audio import rate_to_step
                        v = self.cfg.get("voice", {})
                        self.rate_var.set(rate_to_step(v.get("rate", 190)))
                        self.vol_var.set(int(round(float(v.get("volume", 1.0)) * 100)))
                        self.update_slider_labels()
                        from .music import settings as music_settings
                        mm = music_settings(self.cfg)
                        self.music_vol.set(int(mm["volume"]))
                        self.music_duck.set(int(mm["duck_to"]))
                        self.update_music_labels()
                self.mark_voice_in_use()
                if self.current_tab() == "Status":
                    self.refresh_status()
                if self.current_tab() == "Answers" and now - getattr(self, "_last_ans", 0) > 5:
                    self._last_ans = now
                    self.refresh_answers()
        finally:
            self.root.after(80, self.tick)

    def on_close(self):
        if self.updating and not messagebox.askyesno(
                "Tiger Settings", "An update is still running. Close anyway?"):
            return
        for job, run in list(self._save_jobs.values()):   # finish saves still waiting
            self.root.after_cancel(job)
            run()
        self.stop_meter()
        self.stop_channel_meter()
        self.stop_preview()
        self.root.destroy()


def main(base_dir):
    try:
        from . import keys
        hwnd = keys.find_exact_window("Tiger Settings")
        if hwnd:                                    # already open: just show it
            keys.bring_to_front(hwnd)
            return
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)    # crisp text on high-DPI screens
    except Exception:
        pass
    try:
        root = tk.Tk()
    except tk.TclError as e:
        print(f"Can't open a window: {e}")
        return

    def report(exc, val, tb):
        import traceback
        text = "".join(traceback.format_exception(exc, val, tb))
        try:
            with open(os.path.join(base_dir, "settings_log.txt"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
        except OSError:
            pass
        messagebox.showerror("Tiger Settings", f"Something went wrong:\n{val}\n\n"
                                               "Details are in settings_log.txt.")
    root.report_callback_exception = report
    try:
        SettingsWindow(root, base_dir)
    except Exception:
        report(*sys.exc_info())
        root.destroy()
        return
    root.mainloop()
