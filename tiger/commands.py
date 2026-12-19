"""Voice command understanding: builds the Vosk grammar and turns recognised text into actions.

Commands are matched by intent, not exact wording: after the wake word Tiger looks for the
words that matter ("seven iron", "aim", "left", "flyover"...) and ignores polite filler, so
"tiger seven iron", "tiger give me a seven iron" and "tiger could you give me a seven iron
please" all do the same thing.

Pure Python with no Windows or audio dependencies, so it can be tested anywhere.
"""
from dataclasses import dataclass, field

from .home_assistant import COLOURS

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
ONES_VAL = {w: i for i, w in enumerate(ONES)}
TENS_VAL = {w: i * 10 for i, w in enumerate(TENS) if w}
NUMBER_WORDS = set(ONES_VAL) | set(TENS_VAL) | {"hundred", "oh"}


def _under_100(n):
    if n < 20:
        return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] if o == 0 else f"{TENS[t]} {ONES[o]}"


def number_phrases(n):
    """All the ways a golfer might say n (1..399)."""
    if n < 100:
        return [_under_100(n)]
    h, rest = divmod(n, 100)
    out = []
    if rest == 0:
        out += [f"{ONES[h]} hundred"]
        if h == 1:
            out += ["a hundred"]
    else:
        r = _under_100(rest)
        out += [f"{ONES[h]} hundred {r}", f"{ONES[h]} hundred and {r}"]
        if h == 1:
            out += [f"a hundred {r}", f"a hundred and {r}"]
        # "one fifty", "two ten", "one oh five"
        out += [f"{ONES[h]} {r}"] if rest >= 10 else [f"{ONES[h]} oh {r}"]
    return out


def spoken_number(n):
    """How Tiger says a number: "one hundred fifty"; digits from 400 up."""
    n = int(round(n))
    return number_phrases(n)[0] if 0 < n < 400 else str(n)


def _small(tokens):
    """Value of a run like ["ninety", "five"] or ["twelve"]; None if not a valid < 100 number."""
    if not tokens:
        return 0
    if len(tokens) == 1:
        t = tokens[0]
        return ONES_VAL.get(t, TENS_VAL.get(t))
    if len(tokens) == 2 and tokens[0] in TENS_VAL and tokens[1] in ONES_VAL and 0 < ONES_VAL[tokens[1]] < 10:
        return TENS_VAL[tokens[0]] + ONES_VAL[tokens[1]]
    return None


def words_to_number(tokens):
    """Parse spoken numbers: "seven", "ninety five", "one fifty", "one oh five",
    "a hundred and twenty", "two hundred ten". Returns int or None."""
    toks = [t for t in tokens if t != "and"]
    if not toks:
        return None
    if "hundred" in toks:
        i = toks.index("hundred")
        head = toks[:i]
        h = 1 if head in ([], ["a"]) else _small(head)
        rest = _small(toks[i + 1:])
        if h is None or rest is None or not 0 < h < 10:
            return None
        return h * 100 + rest
    if len(toks) >= 2 and toks[0] in ONES_VAL and 0 < ONES_VAL[toks[0]] < 10:
        tail = toks[1:]
        if tail[0] == "oh" and len(tail) == 2 and tail[1] in ONES_VAL and ONES_VAL[tail[1]] < 10:
            return ONES_VAL[toks[0]] * 100 + ONES_VAL[tail[1]]
        rest = _small(tail)
        if rest is not None and rest >= 10:
            return ONES_VAL[toks[0]] * 100 + rest      # "one fifty"
    return _small(toks)


def find_number(tokens):
    """First spoken number in a token list (allows "a hundred")."""
    i = 0
    while i < len(tokens):
        start = i
        if tokens[i] == "a" and i + 1 < len(tokens) and tokens[i + 1] == "hundred":
            i += 1
        if tokens[i] in NUMBER_WORDS:
            j = i
            while j < len(tokens) and (tokens[j] in NUMBER_WORDS or
                                       (tokens[j] == "and" and j + 1 < len(tokens) and tokens[j + 1] in NUMBER_WORDS)):
                j += 1
            n = words_to_number(tokens[start:j])
            if n is not None:
                return n
            i = j
        else:
            i = start + 1
    return None


# Club types used by the Pureplay Accessory API, mapped to how they are spoken.
CLUB_WORDS = {"Driver": ["driver"], "Putter": ["putter"],
              "PitchingWedge": ["pitching wedge", "pitch wedge"],
              "GapWedge": ["gap wedge", "approach wedge"],
              "SandWedge": ["sand wedge"], "LobWedge": ["lob wedge"]}
for _n in range(2, 10):
    CLUB_WORDS[f"Wood{_n}"] = [f"{ONES[_n]} wood"]
    CLUB_WORDS[f"Hybrid{_n}"] = [f"{ONES[_n]} hybrid"]
for _n in range(1, 10):
    CLUB_WORDS[f"Iron{_n}"] = [f"{ONES[_n]} iron"]
CLUB_LOOKUP = {w: t for t, ws in CLUB_WORDS.items() for w in ws}


def club_spoken(club_type):
    words = CLUB_WORDS.get(club_type)
    return words[0] if words else (club_type or "unknown club")


# The bag Tiger ships with (Tiger Settings > Bag > Reset puts this back). Carry in yards.
DEFAULT_CARRY_YARDS = {"Driver": 240, "Wood3": 220, "Wood5": 205, "Hybrid4": 190, "Iron4": 185,
                       "Iron5": 175, "Iron6": 165, "Iron7": 155, "Iron8": 145, "Iron9": 135,
                       "PitchingWedge": 125, "GapWedge": 110, "SandWedge": 95, "LobWedge": 80}

# Every club type the Accessory API knows, longest first (for lists and sorting).
ALL_CLUB_TYPES = (["Driver"] + [f"Wood{n}" for n in range(2, 10)] +
                  [f"Hybrid{n}" for n in range(2, 10)] + [f"Iron{n}" for n in range(1, 10)] +
                  ["PitchingWedge", "GapWedge", "SandWedge", "LobWedge", "Putter"])

# Words a club name may use even though commands use them too.
CLUB_NAME_OK = {"degree", "degrees", "wedge", "iron", "wood", "hybrid", "rescue", "my", "the",
                "big", "stick", "flat", "stick", "lob", "sand", "gap", "pitching", "approach"}


def club_name_words(name):
    """How a club name someone typed is spoken: "56°" -> "fifty six degree"."""
    text = (name or "").replace("\u00b0", " degree ").replace("*", " degree ")
    return " ".join(playlist_words(text))


NAMED = "name:"     # a club_set argument that is someone's own club name, resolved per player


def club_lookup(club_names=None, more_names=()):
    """{spoken phrase: club}: Tiger's own names (-> club type) plus people's own names from
    Tiger Settings > Bag (-> "name:<phrase>"). Own names are resolved against the bag of the
    player who's up (see Tiger.resolve_club_name), since each player can have their own."""
    lookup = dict(CLUB_LOOKUP)
    for names_by_type in [club_names or {}] + list(more_names or []):
        for names in (names_by_type or {}).values():
            for name in names or []:
                spoken = club_name_words(name)
                if spoken and spoken not in lookup:
                    lookup[spoken] = NAMED + spoken
    return lookup


def named_club(club_names, spoken):
    """The club type that a bag's own names give this spoken phrase, or None."""
    for ctype, names in (club_names or {}).items():
        if any(club_name_words(n) == spoken for n in names or []):
            return ctype
    return None


def _number_only(phrase):
    return all(w in NUMBER_WORDS for w in phrase.split())


def find_club(text, lookup=None):
    """Club type named in the text, or None. text is space-joined lowercase words.

    Longer names win ("fifty six degree" over "fifty six"). A name that is only a number
    ("fifty six") doesn't count next to other numbers ("one fifty six") or in a distance
    question ("what should I hit from fifty six"), so it can't steal a yardage.
    """
    words = text.split()
    toks = set(words)
    for phrase, ctype in sorted((lookup or CLUB_LOOKUP).items(), key=lambda kv: -len(kv[0])):
        pw = phrase.split()
        for i in range(len(words) - len(pw) + 1):
            if words[i:i + len(pw)] != pw:
                continue
            if _number_only(phrase):
                before = words[i - 1] if i else ""
                after = words[i + len(pw)] if i + len(pw) < len(words) else ""
                if before in NUMBER_WORDS or after in NUMBER_WORDS or before == "oh" or \
                        after in ("yards", "yard", "degrees", "degree") or \
                        toks & {"from", "for", "yards", "yard", "got", "have", "left", "right"}:
                    continue
            return ctype
    return None


# Wedges by loft: "Tiger, give me the fifty six" / "sixty degree" / "the fifty two wedge".
LOFTS = range(44, 65)
LOFT_WORDS = {"degree", "degrees", "wedge"}
# Words that may go with a bare loft number; anything else (like "from", "yards") means the
# number is something else, e.g. a distance.
LOFT_OK = LOFT_WORDS | {"give", "me", "the", "my", "a", "hand", "grab", "get", "i'll", "ill",
                        "i", "hit", "use", "go", "with", "let's", "lets", "can", "could", "you",
                        "please", "take", "switch", "to", "pass", "want", "need", "gimme",
                        "i'd", "like", "how", "about", "try", "it's", "its", "time", "for",
                        "that", "one", "now"}
LOFT_NOT = {"from", "yards", "yard", "got", "have", "left", "right", "aim", "percent", "lights",
            "light", "music", "volume", "brightness", "feet", "metres", "meters", "pin", "away"}


def find_loft(tokens):
    """A wedge loft (44-64) named on its own, or None. "fifty six degree", "the sixty",
    "give me the fifty two wedge" count; "what should I hit from fifty six" doesn't."""
    toks = set(tokens)
    if toks & LOFT_NOT:
        return None
    n = find_number(tokens)
    if n is None or n not in LOFTS:
        return None
    nums = set(number_phrases(n)[0].split()) | {"oh"}
    extra = [t for t in tokens if t not in nums and t not in LOFT_OK]
    if extra:
        return None
    if "for" in toks and not toks & LOFT_WORDS:
        return None                     # "club for fifty six" is a distance
    return n


# A loft that isn't written in any club's Pureplay name: the usual wedge for it.
def standard_wedge(loft):
    if loft <= 49:
        return "PitchingWedge"
    if loft <= 53:
        return "GapWedge"
    if loft <= 57:
        return "SandWedge"
    return "LobWedge"


def loft_in_name(name):
    """The wedge loft written in a Pureplay club name ("56°", "SW 56", "Vokey 58.08"), or None."""
    import re
    for m in re.findall(r"(?<!\d)(\d{2})(?!\d)", name or ""):
        if int(m) in LOFTS:
            return int(m)
    return None


def loft_spoken(loft):
    return f"{spoken_number(loft)} degree"


def loft_examples():
    ex = []
    for n in LOFTS:
        w = number_phrases(n)[0]
        ex += [f"{w} degree", f"the {w}", f"give me the {w}", f"give me the {w} degree",
               f"the {w} wedge", f"hand me the {w}", f"i'll hit the {w}", f"my {w}",
               f"{w} degree wedge", f"grab the {w}"]
    return ex


def check_club_names(club_names):
    """Problems with the names someone gave their clubs, as sentences ([] if none)."""
    problems = []
    seen = {w: t for w, t in CLUB_LOOKUP.items()}
    reserved = reserved_words() - NUMBER_WORDS - CLUB_NAME_OK - \
        {w for c in CLUB_LOOKUP for w in c.split()}
    for ctype, names in (club_names or {}).items():
        for name in names or []:
            spoken = club_name_words(name)
            if not spoken:
                problems.append(f"\"{name}\" has nothing Tiger can say.")
                continue
            other = seen.get(spoken)
            if other is not None and other != ctype:
                problems.append(f"\"{name}\" is already the {club_spoken(other)}.")
                continue
            clash = [w for w in spoken.split() if w in reserved]
            if clash:
                problems.append(f"\"{name}\" uses \"{clash[0]}\", which is part of another command.")
                continue
            seen[spoken] = ctype
    return problems


# Hotkey intents: (phrases any of which triggers it, hotkey name from config.json).
# Checked in order, so longer / more specific phrases come first.
HOTKEY_INTENTS = [
    (["mulligan", "do over", "redo", "replay that"], "mulligan"),
    (["skip"], "skip_player"),
    (["fast forward", "speed up", "hurry up"], "fast_forward"),
    (["tee left", "tee to the left", "tee box left"], "tee_left"),
    (["tee right", "tee to the right", "tee box right"], "tee_right"),
    (["club up"], "club_up"),
    (["club down"], "club_down"),
    (["fly to aim point", "fly to the aim point"], "fly_to_aim_point"),
    (["aim point"], "aim_point"),
    (["fly to ball", "fly to the ball", "back to the ball", "go to the ball"], "fly_to_ball"),
    (["flyover", "fly over"], "flyover"),
    (["first person"], "first_person"),
    (["scorecard", "score card"], "scorecard"),
    (["green grid", "grid"], "green_grid"),
    (["heat map"], "heat_map"),
    (["trails", "tracer", "tracers"], "ball_trails"),
    (["hud", "heads up"], "hud"),
    (["weather", "wind"], "weather"),
    (["switch hands", "change hands", "left handed", "right handed"], "switch_hands"),
    (["mute", "sound on", "sound off", "turn the sound"], "mute"),
    (["fps", "frame rate"], "fps"),
    (["full screen"], "fullscreen"),
    (["shortcuts", "keyboard"], "keyboard_overlay"),
]

LITTLE = {"little", "bit", "touch", "hair", "smidge", "tad", "slightly"}
LOTS = {"lot", "way", "lots", "much", "bunch"}

# Polite / filler words Tiger understands but ignores. They are listed so the recogniser
# can hear them (and not mangle them into command words).
FILLERS = ("could you would you can you will you please give me a an the get i i'll i'd let's "
           "let have hand grab use want need like to hit hitting pull out my it now okay ok hey "
           "just thanks thank go with put on switch change set select we us be gonna going "
           "do what which how should is am are from at for this that there here some "
           "of yeah yes alright right left up down club clubs yards yard degrees degree "
           "aim move turn point me more show open close hide see bring").split()

# The LED strip (Home Assistant). Saying one of these words means the strip, not the room lights.
LED_WORDS = {"led", "leds", "strip", "strips", "accent"}
LED_TARGETS = ["led", "leds", "the led", "the leds", "led lights", "the led lights",
               "strip", "the strip", "light strip", "the light strip", "strip lights",
               "the strip lights", "accent lights", "the accent lights",
               "light", "the light", "lights", "the lights"]
# The strip is the sim's only light, so plain "light"/"lights" also means the strip -
# except the room-light presets ("lights up/down", "dim/brighten the lights").
LIGHT_WORDS = {"light", "lights"}
ROOM_PRESET_WORDS = {"up", "down", "dim", "brighten", "bright", "darker"}
LED_PERCENTS = list(range(1, 10)) + list(range(10, 101, 5))
# Brightness levels with the most ways of saying them: every 5% from 5 to 100.
LED_STEPS = list(range(5, 101, 5))
# Words for a set level without a number: "lights to half", "full brightness".
HALF_WORDS = {"half"}
FULL_WORDS = {"full", "max", "maximum"}


def find_colour(text):
    """The LED colour named in text ("warm white" before "white"), or None."""
    padded = f" {text} "
    for name in sorted(COLOURS, key=len, reverse=True):
        if f" {name} " in padded:
            return name
    return None


def led_examples():
    ex = []
    for t in LED_TARGETS:
        ex += [f"{t} on", f"{t} off", f"turn on {t}", f"turn off {t}", f"turn {t} on",
               f"turn {t} off", f"{t} brighter", f"{t} dimmer", f"{t} up", f"{t} down",
               f"make {t} brighter", f"make {t} dimmer", f"dim {t}", f"brighten {t}",
               f"turn {t} up", f"turn {t} down"]
        for c in COLOURS:
            ex += [f"{t} {c}", f"make {t} {c}", f"turn {t} {c}", f"set {t} to {c}",
                   f"change {t} to {c}"]
        for n in LED_PERCENTS:
            for w in number_phrases(n):
                ex += [f"{t} {w} percent", f"{t} to {w} percent", f"{t} brightness {w}",
                       f"set {t} to {w} percent"]
        # A set level, every 5%: "dim the lights to thirty percent", "lights at sixty"
        for n in LED_STEPS:
            for w in number_phrases(n):
                ex += [f"{t} at {w} percent", f"{t} to {w}", f"{t} at {w}",
                       f"set {t} to {w}", f"set {t} at {w} percent",
                       f"dim {t} to {w} percent", f"dim {t} to {w}",
                       f"brighten {t} to {w} percent", f"turn {t} to {w} percent",
                       f"turn {t} down to {w} percent", f"turn {t} up to {w} percent",
                       f"make {t} {w} percent", f"bring {t} to {w} percent",
                       f"bring {t} down to {w} percent", f"bring {t} up to {w} percent",
                       f"put {t} at {w} percent"]
        for lvl in ("half", "full"):
            ex += [f"{t} {lvl}", f"{t} to {lvl}", f"{t} at {lvl}", f"set {t} to {lvl}",
                   f"{t} {lvl} brightness", f"{t} to {lvl} brightness",
                   f"set {t} to {lvl} brightness", f"turn {t} to {lvl}"]
        ex += [f"dim {t} to half", f"{t} to max", f"{t} max",
               f"turn {t} all the way up", f"{t} all the way up", f"brighten {t} all the way"]
    for c in COLOURS:
        ex += [f"lights {c}", f"make the lights {c}", f"turn the lights {c}",
               f"set the lights to {c}"]
    # "brightness" on its own means the lights too
    for n in LED_STEPS:
        for w in number_phrases(n):
            ex += [f"brightness {w} percent", f"brightness {w}", f"brightness to {w} percent",
                   f"set the brightness to {w} percent", f"set the brightness to {w}",
                   f"{w} percent brightness"]
    ex += ["half brightness", "full brightness", "max brightness", "brightness half",
           "brightness full", "brightness to half", "brightness to full",
           "set the brightness to half", "set the brightness to full"]
    return ex

# Music (Spotify on this PC). These words mean a command is about the music.
MUSIC_WORDS = {"music", "song", "songs", "track", "tracks", "tune", "tunes", "spotify",
               "playlist", "playlists", "album", "jams"}
SONG_WORDS = {"song", "track", "tune"}
PLAYLIST_SKIP = {"play", "put", "on", "shuffle", "my", "the", "a", "some", "playlist", "please",
                 "could", "you", "can", "would", "list", "me", "of", "for", "us", "let's", "hey",
                 "now", "music", "queue", "up", "start", "and"}
LIKED_PHRASES = ["liked songs", "my liked songs", "my likes", "my favorites", "my favourites",
                 "liked music"]
MUSIC_EXAMPLES = [
    "play music", "play some music", "play the music", "start the music", "resume the music",
    "music on", "turn on the music", "turn the music on", "put some music on", "play", "resume",
    "unpause", "unpause the music", "pause", "pause the music", "pause music", "stop the music",
    "music off", "turn off the music", "turn the music off", "kill the music", "mute the music",
    "next song", "skip this song", "skip the song", "skip song", "next track", "skip this track",
    "change the song", "different song", "new song", "another song", "previous song",
    "last song", "go back a song", "previous track", "back a song", "play the last song",
    "what song is this", "what's playing", "what is playing", "who is this", "who's this",
    "who sings this", "what's this song", "what is this song", "which song is this",
    "name this song", "who is singing",
    "like this song", "i like this song", "i love this song", "save this song",
    "like this track", "add this song to my liked songs", "add this to my liked songs",
    "shuffle", "shuffle on", "shuffle off", "turn on shuffle", "turn off shuffle",
    "turn shuffle on", "turn shuffle off", "stop shuffling", "shuffle the music",
    "music louder", "music quieter", "turn the music up", "turn the music down",
    "turn up the music", "turn down the music", "make the music louder",
    "make the music quieter", "music up", "music down", "louder music", "quieter music",
    "lower the music", "raise the music", "crank the music", "music softer",
    "play my liked songs", "play liked songs", "shuffle my liked songs", "play my likes",
    "play my favorites", "shuffle my favorites",
]


def playlist_words(name):
    """How a playlist name is spoken: lowercase words, digits read out ("Golf 2024" ->
    "golf two thousand twenty four" is too long, so numbers over 999 are dropped)."""
    import re
    text = name.lower().replace("&", " and ").replace("+", " and ")
    words = []
    for w in re.findall(r"[a-z0-9']+", text):
        w = w.strip("'")
        if not w:
            continue
        if w.isdigit():
            if int(w) < 1000:
                words.extend(number_phrases(int(w))[0].split())
            continue
        if w[:-1].isdigit() and w.endswith("s") and int(w[:-1]) % 10 == 0 and 10 < int(w[:-1]) < 100:
            words.append(TENS[int(w[:-1]) // 10][:-1] + "ies")     # "90s" -> "nineties"
            continue
        if any(ch.isdigit() for ch in w):
            continue
        words.append(w)
    return words


def playlist_lookup(names):
    """{spoken form: playlist name} for playlists that have something sayable."""
    out = {}
    for n in names:
        words = playlist_words(n)
        if words:
            out.setdefault(" ".join(words), n)
    return out


def match_playlist(tokens, playlists):
    """The playlist named in tokens (best word overlap), or None. playlists: {spoken: name}."""
    said = {t for t in tokens if t not in PLAYLIST_SKIP}
    if not said or not playlists:
        return None
    best, best_score, hits = None, (0, 0), []
    for spoken, name in playlists.items():
        words = [w for w in spoken.split() if w not in PLAYLIST_SKIP] or spoken.split()
        hit = sum(1 for w in set(words) if w in said)
        if not hit:
            continue
        hits.append(name)
        extra = len(said - set(spoken.split()))
        score = (hit / len(set(words)) - 0.1 * extra, hit)
        if score > best_score:
            best, best_score = name, score
    if best_score[0] >= 0.5 or (len(hits) == 1 and not said - {w for w in best_word_set(best, playlists)}):
        return best
    return None


def best_word_set(name, playlists):
    return {w for spoken, n in playlists.items() if n == name for w in spoken.split()}


def music_examples(playlists):
    ex = list(MUSIC_EXAMPLES)
    for spoken in playlists:
        ex += [f"play {spoken}", f"play my {spoken}", f"play my {spoken} playlist",
               f"play the {spoken} playlist", f"play {spoken} playlist", f"put on {spoken}",
               f"put on my {spoken} playlist", f"shuffle {spoken}", f"shuffle my {spoken}",
               f"shuffle my {spoken} playlist", f"play some {spoken}"]
    for n in range(5, 101, 5):
        for w in number_phrases(n):
            ex += [f"music volume {w}", f"music to {w} percent", f"music volume {w} percent",
                   f"set the music to {w} percent"]
    return ex


# Example sentences fed to the recogniser so it learns natural word orders.
PREFIXES = ["", "give me a", "give me the", "could you give me a", "can you give me a",
            "can i get a", "can i have a", "let me get a", "let me have a", "i'll take a",
            "i'll hit a", "i'll hit the", "hand me a", "hand me the", "i want a", "i need a",
            "go with a", "go with the", "switch to", "change to", "pull out the", "grab the",
            "grab me a", "let's go", "use the", "put me on", "please"]


# Words that mean "this is about Tiger's voice" (so "switch to Linda" changes voice).
VOICE_CUES = {"voice", "voices", "switch", "change", "use", "try", "talk", "speak", "sound",
              "hear", "be", "like", "swap"}
TALK_WORDS = {"talk", "talking", "speak", "speaking", "voice", "speech", "say", "read"}

VOICE_EXAMPLES = ["next voice", "different voice", "another voice", "try another voice",
                  "change your voice", "change voices", "switch voices", "new voice",
                  "what voices do you have", "which voices do you have", "list the voices",
                  "list voices", "what voices are there", "what voice is this",
                  "talk faster", "talk slower", "speak faster", "speak slower",
                  "talk a little faster", "talk a little slower", "talk a bit faster",
                  "talk a bit slower", "slow down", "slow down a bit", "speed up your voice",
                  "speak up", "louder", "talk louder", "speak louder", "a little louder",
                  "quieter", "talk quieter", "speak quieter", "a little quieter", "softer",
                  "speak softer", "not so loud", "volume up", "volume down",
                  "turn your voice up", "turn your voice down", "turn up your voice",
                  "turn down your voice"]
SETTINGS_EXAMPLES = ["settings", "open settings", "open the settings", "open your settings",
                     "show settings", "show the settings", "show me the settings", "show me settings",
                     "bring up the settings", "bring up settings", "pull up the settings",
                     "go to settings", "settings please", "the settings",
                     "close settings", "close the settings", "hide settings", "hide the settings",
                     "close your settings", "shut the settings", "exit settings"]
# Open (or close) the voice commands PDF.
COMMAND_WORDS = {"commands", "command"}
COMMANDS_EXAMPLES = []
for _t in ("the commands", "the voice commands", "the command list", "the list of commands",
           "your commands", "commands", "voice commands", "command list", "the command card"):
    COMMANDS_EXAMPLES += [f"show {_t}", f"show me {_t}", f"open {_t}", f"pull up {_t}",
                          f"bring up {_t}", f"let me see {_t}", f"close {_t}", f"hide {_t}"]
COMMANDS_EXAMPLES += ["commands", "voice commands", "command list", "list of commands",
                      "what are the commands", "what are your commands", "what commands are there",
                      "what can i say", "list the commands", "commands please",
                      "show me what i can say", "shut the commands", "put the commands away"]
CLOSE_WORDS = {"close", "hide", "exit", "shut", "dismiss", "away"}
# Answers from the manuals: the full steps on a screen, more steps, what's new.
STEP_WORDS = {"step", "steps", "instructions"}
SCREEN_WORDS = {"side", "main", "screen", "monitor", "display"}
STEPS_EXAMPLES = []
for _t in ("the steps", "the full steps", "all the steps", "the instructions", "steps"):
    STEPS_EXAMPLES += [f"show {_t}", f"show me {_t}", f"put {_t} up", f"put up {_t}",
                       f"close {_t}", f"hide {_t}", f"put {_t} away",
                       f"show {_t} on the side screen", f"show {_t} on the main screen",
                       f"put {_t} on the side screen", f"put {_t} on the main screen"]
STEPS_EXAMPLES += ["next step", "next steps", "the next step", "what's the next step", "keep going",
                   "read the rest", "read me the rest", "the rest of the steps", "read the steps",
                   "read me the steps"]
SCREEN_ANSWERS = ["side screen", "main screen", "on the side screen", "on the main screen",
                  "yes on the side screen", "yes on the main screen", "the side screen",
                  "the main screen", "yes side screen", "yes main screen", "side", "main"]
WHATS_NEW_EXAMPLES = ["what's new", "what's new in pureplay", "what's new in the guide",
                      "what's new in the manual", "what changed", "what changed in pureplay",
                      "what changed in the guide", "what's changed", "anything new",
                      "is there anything new", "what's new in the update", "tell me what's new"]
for _t in ("the latest release", "the latest update", "the new update", "the new release",
           "the last update", "the update", "the release", "the new version", "the latest version"):
    WHATS_NEW_EXAMPLES += [f"what's in {_t}", f"what's new in {_t}", f"what changed in {_t}",
                           f"tell me about {_t}"]
WHATS_NEW_EXAMPLES += ["release notes", "the release notes", "read the release notes", "patch notes",
                       "the patch notes", "what's in the release notes", "latest release",
                       "what are the release notes", "what are the patch notes"]
RELEASE_WORDS = {"release", "releases", "update", "updates", "patch", "version"}


def release_question(free_text, wake_word):
    """True for "Tiger, what's in the latest Pureplay release?" (asked any way)."""
    words = [w for w in (free_text or "").lower().replace(",", " ").replace("?", " ").split()]
    if wake_word not in words[:MAX_WORDS_BEFORE_WAKE + 1]:
        return False
    rest = words[words.index(wake_word) + 1:]
    text = " ".join(rest)
    if not rest or len(rest) > MAX_QUESTION_WORDS:
        return False
    if _has(text, "release notes", "patch notes", "what's new", "whats new", "what changed",
            "what's changed", "anything new"):
        return True
    return bool(set(rest) & RELEASE_WORDS) and bool(set(rest) & {"what", "what's", "whats", "new",
                                                                 "latest", "last", "recent", "changed",
                                                                 "changes", "tell", "notes"}) \
        and not set(rest) & {"how", "install", "installing", "get", "download", "driver", "drivers",
                             "graphics", "am"}
# "Tiger, how do I ..." questions for the manuals (heard by the open-vocabulary recogniser)
QUESTION_OPENERS = ["how do i", "how do you", "how can i", "how does", "how to", "how would i",
                    "how come", "what is", "what's a", "what's the", "whats", "what are",
                    "what does", "what do", "where is", "where's", "where do", "where can",
                    "why", "when do", "when should", "which setting", "is there", "are there",
                    "can i", "explain", "tell me about", "what happens", "what if", "do i need",
                    "does pureplay", "is it possible"]
# Commands that are questions themselves keep working when said as a question.
QUESTION_INTENTS = {"say_distance", "say_score", "say_club", "club_for_pin", "club_for",
                    "commands_open", "music", "whats_new", "answer", "steps"}
MAX_QUESTION_WORDS = 30


def manual_question(free_text, wake_word, examples=(), voices=None, playlists=None, clubs=None):
    """The question in "Tiger, how do I change the stimp", or None if the sentence is a
    command (or not for Tiger)."""
    words = [w for w in (free_text or "").lower().replace(",", " ").split() if w != "[unk]"]
    if wake_word not in words[:MAX_WORDS_BEFORE_WAKE + 1]:
        return None
    rest = words[words.index(wake_word) + 1:]
    if not rest or len(rest) > MAX_QUESTION_WORDS:
        return None
    text = " ".join(rest)
    if text in examples:
        return None                                   # one of Tiger's own commands
    if not any(text == o or text.startswith(o + " ") for o in QUESTION_OPENERS):
        return None
    cmd = interpret(rest, voices, playlists, clubs)
    if cmd is not None and cmd.action in QUESTION_INTENTS:
        return None                                   # "what's the distance" etc.
    return text


# Projector power (runs the on/off commands set in config.json "projector").
PROJECTOR_WORDS = {"projector"}
PROJECTOR_OFF_WORDS = {"off", "down", "shut", "kill", "stop"}
PROJECTOR_EXAMPLES = []
for _t in ("the projector", "projector"):
    PROJECTOR_EXAMPLES += [f"turn on {_t}", f"turn {_t} on", f"switch on {_t}", f"switch {_t} on",
                           f"power on {_t}", f"power up {_t}", f"start {_t}", f"wake up {_t}",
                           f"turn off {_t}", f"turn {_t} off", f"switch off {_t}", f"switch {_t} off",
                           f"power off {_t}", f"power down {_t}", f"shut down {_t}",
                           f"shut off {_t}", f"kill {_t}"]
PROJECTOR_EXAMPLES += ["projector on", "projector off", "projector please", "projector"]
VOICE_NAME_PREFIXES = ["", "switch to", "switch voice to", "switch the voice to", "change to",
                       "change voice to", "change your voice to", "change the voice to",
                       "use", "use the voice", "try", "let me hear", "talk like", "voice",
                       "be", "switch to the voice", "i want", "give me"]


# Answers to a question Tiger asked ("Want me to save your bag?").
YES_WORDS = {"yes", "yeah", "yep", "sure", "please", "okay", "ok", "save", "yup", "absolutely"}
NO_WORDS = {"no", "nope", "don't", "dont", "not", "nah"}
ANSWER_EXAMPLES = ["yes", "no", "yes please", "no thanks", "yeah", "nope", "sure", "save it",
                   "yes save it", "no don't", "please do", "no thank you", "okay", "not now"]


def answer_in(tokens):
    """True for yes, False for no, None if the words aren't a short yes or no."""
    toks = [t for t in tokens if t not in ("thanks", "thank", "you", "it", "do", "now", "my",
                                          "bag", "the", "save", "please")] or tokens
    if len(tokens) > 5:
        return None
    t = set(toks)
    if t & NO_WORDS:
        return False
    if t & YES_WORDS or set(tokens) & {"save", "please"}:
        return True
    return None


def plain_answer(tokens):
    """A yes/no said on its own (no wake word needed while Tiger waits for an answer)."""
    extra = set(tokens) - YES_WORDS - NO_WORDS - {"thanks", "thank", "you", "it", "do", "save",
                                                  "now", "my", "bag"}
    screen = set(tokens) & {"side", "main"}
    if screen and len(tokens) <= 5 and not (extra - SCREEN_WORDS - {"on", "the", "a"}) \
            and not set(tokens) & NO_WORDS:
        return "side" if "side" in screen else "main"     # "on the side screen"
    return None if extra or not tokens else answer_in(tokens)


def reserved_words():
    """Words Tiger's commands use, so they can't be voice names or the wake word."""
    return set(FILLERS) | set(CLUB_LOOKUP) | NUMBER_WORDS | LITTLE | LOTS | \
        {w for phrases, _ in HOTKEY_INTENTS for p in phrases for w in p.split()} | \
        {w for c in CLUB_LOOKUP for w in c.split()} | VOICE_CUES | TALK_WORDS | \
        {"settings", "setting", "commands", "command", "projector", "voice", "voices", "louder", "quieter", "faster", "slower"} | \
        LED_WORDS | {w for c in COLOURS for w in c.split()} | \
        {"percent", "brightness", "brighter", "dimmer"} | MUSIC_WORDS | \
        {"play", "pause", "unpause", "resume", "shuffle", "playing", "louder", "quieter"} | \
        YES_WORDS | NO_WORDS | STEP_WORDS | {"side", "main", "new", "changed"}


# Everyday words that would wake Tiger by accident if used as the wake word.
COMMON_WORDS = {"hey", "hi", "ok", "okay", "yes", "yeah", "no", "nope", "golf", "shot", "ball",
                "nice", "good", "great", "hit", "swing", "club", "hole", "green", "par", "birdie",
                "bogey", "eagle", "the", "and", "but", "so", "well", "oh", "um", "uh", "man",
                "dude", "guys", "come", "look", "wow", "sorry", "thanks", "thank", "you", "me",
                "computer", "game", "play", "player", "turn", "caddie", "caddy", "pro", "coach", "buddy"}


# Real commands are short: the longest example is 10 words ("bring the led lights down to
# twenty five percent"), plus room for "could you please". Longer sentences are conversation.
MAX_COMMAND_WORDS = 13
# "nice shot tiger ...", "dim the lights tiger dim the lights ..." - but not a whole sentence
# of chatter in front of the wake word.
MAX_WORDS_BEFORE_WAKE = 4


def check_wake_word(word):
    """(error, warning) for a proposed wake word; error means it can't be used."""
    w = (word or "").strip().lower()
    if not w:
        return "Type a word.", None
    if " " in w or not w.isalpha():
        return "Use a single word with letters only (Tiger listens for one word).", None
    if w in reserved_words():
        return f"\"{w}\" is part of Tiger's commands, so it would get mixed up.", None
    if w in COMMON_WORDS:
        return None, f"\"{w}\" comes up a lot in normal talk, so Tiger may wake by accident."
    if len(w) < 4:
        return None, "Very short words are easy to say or hear by accident."
    return None, None


def voice_words(names):
    """{'linda': 'Linda', 'mark': 'Mark', ...} from voice names like those in Tiger Settings.

    Only the first word of each name is listened for; names that clash with command words
    (a voice called "Driver", say) are skipped so they can't steal a command.
    """
    reserved = reserved_words()
    out = {}
    for name in names:
        word = "".join(ch for ch in name.split()[0].lower() if ch.isalpha() or ch == "'") \
            if name.split() else ""
        if word and word not in reserved and word not in out:
            out[word] = name
    return out


@dataclass
class Command:
    action: str
    arg: object = None
    text: str = ""


@dataclass
class Vocabulary:
    wake_word: str = "tiger"
    examples: list = field(default_factory=list)
    voices: dict = field(default_factory=dict)     # spoken word -> voice name
    playlists: dict = field(default_factory=dict)  # spoken form -> Spotify playlist name
    clubs: dict = field(default_factory=dict)      # spoken club name -> club type

    @classmethod
    def build(cls, wake_word="tiger", voice_names=(), playlist_names=(), club_names=None,
              player_bags=None):
        more = [(b or {}).get("club_names") for b in (player_bags or {}).values()]
        v = cls(wake_word=wake_word.lower().strip(), voices=voice_words(voice_names),
                playlists=playlist_lookup(playlist_names), clubs=club_lookup(club_names, more))
        ex = v.examples
        ex += music_examples(v.playlists)
        ex += VOICE_EXAMPLES
        ex += SETTINGS_EXAMPLES
        ex += COMMANDS_EXAMPLES
        ex += PROJECTOR_EXAMPLES
        ex += STEPS_EXAMPLES + SCREEN_ANSWERS + WHATS_NEW_EXAMPLES
        for word in v.voices:
            for p in VOICE_NAME_PREFIXES:
                ex.append(f"{p} {word}".strip())
        ex += loft_examples()
        ex += ANSWER_EXAMPLES
        clubs = list(v.clubs)
        for p in PREFIXES:
            for c in clubs:
                ex.append(f"{p} {c}".strip())
                ex.append(f"{p} {c} please".strip())
        for phrases, _ in HOTKEY_INTENTS:
            for ph in phrases:
                for p in ("", "please", "show me the", "can you", "could you", "let's see the",
                          "turn on the", "turn off the", "open the", "close the", "hide the",
                          "show the", "take a", "give me a", "i'll take a", "do a", "let's do a"):
                    ex.append(f"{p} {ph}".strip())
        for side in ("left", "right"):
            ex += [f"aim {side}", side, f"aim a little {side}", f"aim a bit {side}",
                   f"aim a lot {side}", f"move it {side}", f"move it a little {side}",
                   f"aim more {side}", f"a little more {side}", f"turn {side}", f"go {side}"]
            for n in range(1, 46):
                w = number_phrases(n)[0]
                ex += [f"aim {side} {w}", f"aim {side} {w} degrees", f"{w} degrees {side}",
                       f"aim {w} {side}", f"move it {side} {w}", f"{side} {w}"]
        ex += ["aim at the pin", "aim at the flag", "aim at the hole", "aim at the cup",
               "point me at the pin", "aim for the pin", "line me up on the flag",
               "reset aim", "reset the aim", "aim reset", "reset my aim",
               "next club", "previous club", "last club", "suggested club", "suggest a club",
               "reset club", "reset the club", "what club", "what club should i hit",
               "what should i hit", "which club should i use", "club for the pin",
               "how far", "how far is it", "how far to the pin", "how far is the pin",
               "what's the distance", "distance", "yardage", "what's the yardage",
               "how am i doing", "what's my score", "score", "what am i hitting",
               "what club am i hitting", "current club", "what club do i have",
               "lights down", "lights up", "dim the lights", "turn the lights down",
               "turn the lights up", "lights on", "lights off", "brighten the lights",
               "go to sleep", "stop listening", "wake up", "start listening", "help",
               "what can you do", "thanks", "thank you"]
        ex += led_examples()
        for n in range(20, 351):
            for w in number_phrases(n):
                ex += [f"club for {w}", f"club for {w} yards", f"what should i hit from {w}",
                       f"what club for {w}", f"i've got {w}", f"i have {w}", f"{w} yards"]
        return v

    def grammar(self):
        """Vosk grammar: example sentences behind the wake word, the filler vocabulary, and
        [unk] so ordinary conversation is not forced onto command words."""
        g = {f"{self.wake_word} {e}" for e in self.examples}
        g.update(FILLERS)
        g.update(ANSWER_EXAMPLES + SCREEN_ANSWERS)   # answers to Tiger's questions need no wake word
        g.add(self.wake_word)
        return sorted(g) + ["[unk]"]

    def parse(self, text):
        """Return a Command for recognised text, or None if it is not a wake-word command.
        The wake word may come after a few words of other speech ("nice shot tiger eight
        iron"); the last wake word that is followed by an understandable request wins.

        Room conversation comes out of the recogniser as long strings of Tiger's own words
        ("right tiger what i have a eight light yards ... wedge"), so a wake word with more
        than MAX_WORDS_BEFORE_WAKE words in front of it, or more than MAX_COMMAND_WORDS
        after it, is not taken as a command."""
        words = [w for w in text.lower().split() if w != "[unk]"]
        for i in range(min(len(words) - 1, MAX_WORDS_BEFORE_WAKE), -1, -1):
            if words[i] == self.wake_word:
                rest = words[i + 1:]
                if len(rest) > MAX_COMMAND_WORDS:
                    continue
                cmd = interpret(rest, self.voices, self.playlists, self.clubs)
                if cmd:
                    return cmd
        return None


def _has(text, *phrases):
    padded = f" {text} "
    return any(f" {p} " in padded for p in phrases)


def interpret(tokens, voices=None, playlists=None, clubs=None):
    """Map the words after the wake word to a Command, or None.

    voices: {spoken word: voice name} for the voices installed on this PC.
    playlists: {spoken form: name} for the person's Spotify playlists.
    """
    if not tokens:
        return None
    text = " ".join(tokens)
    toks = set(tokens)
    C = lambda a, arg=None: Command(a, arg, text)

    # An answer to a question Tiger asked ("Tiger, yes")
    if len(tokens) <= 4 and answer_in(tokens) is not None and \
            not toks - YES_WORDS - NO_WORDS - {"thanks", "thank", "you", "it", "do", "save", "now"}:
        return C("answer", answer_in(tokens))

    # The Tiger Settings window
    if toks & {"settings", "setting"}:
        if toks & {"close", "hide", "exit", "shut", "dismiss"}:
            return C("settings_close")
        return C("settings_open")

    # The voice commands PDF
    if toks & COMMAND_WORDS or _has(text, "what can i say", "what i can say"):
        if toks & CLOSE_WORDS:
            return C("commands_close")
        return C("commands_open")

    # Manual answers: the steps on screen, more steps, what's new
    if toks & STEP_WORDS or _has(text, "keep going", "read the rest", "read me the rest"):
        if toks & CLOSE_WORDS:
            return C("steps", ("close", None))
        screen = "side" if "side" in toks else "main" if "main" in toks else None
        if toks & {"show", "put", "up"} or screen:
            return C("steps", ("show", screen))
        return C("steps", ("more", None))
    if _has(text, "what's new", "what changed", "what's changed", "anything new", "release notes",
            "patch notes", "latest release") or \
            (toks & RELEASE_WORDS and toks & {"what's", "latest", "new", "changed", "tell"}
             and not toks & {"how", "install", "installing", "get", "download"}):
        return C("whats_new")
    if len(tokens) <= 5 and toks & {"side", "main"} and \
            not toks - SCREEN_WORDS - YES_WORDS - {"on", "the", "a"}:
        return C("answer", "side" if "side" in toks else "main")

    # Projector power
    if toks & PROJECTOR_WORDS:
        return C("projector", "off" if toks & PROJECTOR_OFF_WORDS else "on")

    # Music (Spotify). Checked before Tiger's own voice so "music louder" isn't Tiger's volume.
    music_cmd = _interpret_music(text, tokens, toks, playlists or {})
    if music_cmd:
        return C(*music_cmd)

    # Tiger's own voice: which one, speed, volume
    voice_cmd = _interpret_voice(text, tokens, toks, voices or {})
    if voice_cmd:
        return C(*voice_cmd)

    # program control
    if _has(text, "go to sleep", "stop listening"):
        return C("sleep")
    if _has(text, "wake up", "start listening"):
        return C("wake")
    if _has(text, "help", "what can you do"):
        return C("help")

    # LED strip (Home Assistant): "strip"/"led" words, or a colour with "lights"
    colour = find_colour(text)
    level_word = toks & (HALF_WORDS | FULL_WORDS) or _has(text, "all the way up") or \
        (_has(text, "all the way") and "brighten" in toks)
    room_preset = (toks & LIGHT_WORDS and toks & ROOM_PRESET_WORDS and not colour
                   and find_number(tokens) is None and not level_word)
    if toks & LED_WORDS or "brightness" in toks or (toks & LIGHT_WORDS and not room_preset):
        led_cmd = _interpret_led(tokens, toks, colour)
        if led_cmd:
            return C("led", led_cmd)

    # lights (Home Assistant)
    if "lights" in toks or "light" in toks:
        if toks & {"down", "dim", "off", "darker"}:
            return C("lights", "dim")
        if toks & {"up", "on", "bright", "brighten", "brighter"}:
            return C("lights", "bright")

    # hotkeys whose words overlap with aim/club words go first
    for phrases, name in HOTKEY_INTENTS[:10]:     # through "aim point" / "fly to ball"
        if _has(text, *phrases):
            return C("hotkey", name)

    # aim
    if _has(text, "reset aim", "reset the aim", "aim reset", "reset my aim"):
        return C("aim_reset")
    if toks & {"pin", "flag", "hole", "cup"} and toks & {"aim", "at", "point", "line", "on"} \
            and not toks & {"far", "distance", "yardage", "club", "hit"}:
        return C("aim_pin")
    side = "left" if "left" in toks else "right" if "right" in toks else None
    if side and not find_club(text, clubs) and not toks & {"handed", "hands", "hand"}:
        sign = -1 if side == "left" else 1
        n = find_number(tokens)
        if n is None or not 1 <= n <= 45:
            n = 1 if toks & LITTLE else 5 if toks & LOTS else 2
        return C("aim_nudge", sign * n)

    # a wedge by its loft ("the fifty six")
    loft = find_loft(tokens)
    if loft is not None:
        return C("club_loft", loft)

    # club for a distance
    n = find_number(tokens)
    club = find_club(text, clubs)
    if n is not None and n >= 20 and not club and \
            (toks & {"club", "hit", "for", "from", "yards", "yard", "got", "have"}):
        return C("club_for", n)

    # questions about the club
    if _has(text, "what am i hitting", "what club am i", "current club", "what club do i have",
            "which club am i"):
        return C("say_club")
    if (toks & {"what", "which"} and toks & {"club", "hit"}) or _has(text, "club for the pin"):
        return C("club_for_pin")
    if _has(text, "next club"):
        return C("club_step", "next")
    if _has(text, "previous club", "last club"):
        return C("club_step", "prev")
    if (toks & {"suggest", "suggested", "recommend", "recommended", "reset"}) and "club" in toks:
        return C("club_reset")

    # pick a club
    if club:
        return C("club_set", club)

    # information
    if _has(text, "how far", "distance", "yardage"):
        return C("say_distance")
    if _has(text, "how am i doing", "my score", "what's the score") or text == "score":
        return C("say_score")

    # remaining hotkeys
    for phrases, name in HOTKEY_INTENTS[10:]:
        if _has(text, *phrases):
            return C("hotkey", name)
    return None


def _interpret_led(tokens, toks, colour):
    """("off"|"on", None), ("colour", name), ("brightness", pct) or ("step", +-pct); or None."""
    if "off" in toks:
        return ("off", None)
    if colour:
        return ("colour", colour)
    n = find_number(tokens)
    if n is not None and 1 <= n <= 100:
        return ("brightness", n)
    if toks & HALF_WORDS:
        return ("brightness", 50)
    text = " ".join(tokens)
    if toks & FULL_WORDS or _has(text, "all the way up") or \
            (_has(text, "all the way") and toks & {"brighten", "brighter"}):
        return ("brightness", 100)
    if toks & {"brighter", "brighten", "up"}:
        return ("step", 25)
    if toks & {"dimmer", "dim", "down", "darker"}:
        return ("step", -25)
    if "on" in toks:
        return ("on", None)
    return None


def _interpret_music(text, tokens, toks, playlists):
    """("music", (action, value)) for a music command, or None."""
    M = lambda action, value=None: ("music", (action, value))
    music = bool(toks & MUSIC_WORDS)
    song = bool(toks & SONG_WORDS) or _has(text, "this song", "the song")
    if _has(text, "what's playing", "what is playing", "who is this", "who's this", "who sings",
            "who is singing", "what song", "which song", "name this song", "song is this",
            "what's this song", "what is this song"):
        return M("what")
    if toks & {"like", "love", "save"} and (song or _has(text, "liked songs", "this")) \
            and not toks & {"play", "shuffle", "put"}:
        return M("like")
    wants_play = bool(toks & {"play", "shuffle"}) or _has(text, "put on", "put some")
    if wants_play:
        shuffle = "shuffle" in toks
        if _has(text, *LIKED_PHRASES):
            return M("liked", shuffle)
        name = match_playlist(tokens, playlists)
        if name:
            return M("playlist", (name, shuffle))
    if "shuffle" in toks or "shuffling" in toks:
        off = bool(toks & {"off", "stop", "no"}) or "shuffling" in toks and "stop" in toks
        return M("shuffle", not off)
    if "pause" in toks or (music and toks & {"stop", "off", "kill", "mute", "cut"}):
        return M("pause")
    if song and toks & {"next", "skip", "different", "another", "new", "change"}:
        return M("next")
    if song and toks & {"previous", "last", "back"}:
        return M("previous")
    if music and (toks & {"volume", "percent"} or find_number(tokens) is not None):
        n = find_number(tokens)
        if n is not None and 0 <= n <= 100:
            return M("volume", n)
    if music and toks & {"louder", "up", "raise", "crank", "higher"}:
        return M("volume_step", 10)
    if music and toks & {"quieter", "down", "softer", "lower"}:
        return M("volume_step", -10)
    if toks & {"resume", "unpause"} or tokens == ["play"] or \
            (music and toks & {"play", "start", "on", "put"}):
        return M("play")
    return None


def _interpret_voice(text, tokens, toks, voices):
    named = [voices[t] for t in tokens if t in voices]
    if named and (toks & VOICE_CUES or len(tokens) == 1):
        return ("voice_set", named[-1])
    if _has(text, "what voices", "which voices", "list voices", "list the voices",
            "what voice is this", "voices do you have", "voices are there"):
        return ("voice_list", None)
    if (toks & {"voice", "voices"}) and toks & {"next", "different", "another", "new", "change",
                                                "switch", "other"} \
            and not toks & {"up", "down", "faster", "slower", "louder", "quieter"}:
        return ("voice_next", None)
    talking = bool(toks & TALK_WORDS)
    if (toks & {"faster", "quicker"} and talking) or _has(text, "speed up your voice"):
        return ("voice_speed", 1)
    if (toks & {"slower"} and talking) or _has(text, "slow down"):
        return ("voice_speed", -1)
    if toks & {"louder"} or _has(text, "speak up", "volume up", "turn your voice up",
                                 "turn up your voice"):
        return ("voice_volume", 1)
    if toks & {"quieter", "softer"} or _has(text, "not so loud", "volume down",
                                            "turn your voice down", "turn down your voice"):
        return ("voice_volume", -1)
    return None


def pick_club_for(distance_yards, carries, bag_types):
    """Choose the club whose carry is closest to the target without being more than 5 yards short.

    carries: {club_type: carry_yards}; bag_types: club types actually in the bag.
    """
    options = [(c, carries[c]) for c in bag_types if c in carries and c != "Putter"]
    if not options:
        return None
    long_enough = [o for o in options if o[1] >= distance_yards - 5]
    if long_enough:
        return min(long_enough, key=lambda o: o[1])[0]
    return max(options, key=lambda o: o[1])[0]
