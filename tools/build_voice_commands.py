"""Builds docs/Tiger_Voice_Commands.pdf, the printable command card. Run from the Tiger folder:

    pip install reportlab
    python tools/build_voice_commands.py

Edit the tables below and run it again whenever commands change. Every example here should parse:
the bottom of this file checks them against tiger/commands.py before writing the PDF.
"""
import os
import sys

from reportlab.lib.colors import Color, white
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Table, TableStyle

GREEN = Color(0.121569, 0.435294, 0.262745)
LIGHT = Color(0.917647, 0.956863, 0.933333)
GRID = Color(0.82, 0.86, 0.84)
GREY = Color(0.333333, 0.333333, 0.333333)

TITLE = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=24, leading=26,
                       textColor=GREEN, alignment=TA_CENTER, spaceAfter=10)
INTRO = ParagraphStyle("intro", fontName="Helvetica", fontSize=10.5, leading=14, textColor=GREY,
                       spaceAfter=8)
H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=13.5, leading=17, textColor=GREEN,
                   spaceBefore=10, spaceAfter=4)
CELL = ParagraphStyle("cell", fontName="Helvetica", fontSize=9, leading=11.5)
CELL_B = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold")
HEAD = ParagraphStyle("head", parent=CELL_B, textColor=white)
FOOTER = "Tiger voice control for Pureplay ·  Settings: say “Tiger, open settings” or " \
         "run Tiger Settings.bat"
COLS = [113, 269, 144]
SEP = " · "

HOW = [
    ("Say “Tiger” first", "Nothing happens without it, so talking about your 7 iron with friends is safe."),
    ("Ask your way", "Polite words are ignored. “Tiger, seven iron”, “Tiger, give me a seven "
                     "iron” and “Tiger, could you give me a seven iron please” all work."),
    ("Numbers", "Say them the golf way (“one fifty”, “one oh five”) or in full "
                "(“a hundred and fifty”)."),
    ("Mid-sentence works", "“Nice shot. Tiger, eight iron.” Tiger acts on what follows its name."),
    ("When it says no", "Aim and club can't change while the ball is in flight or it's not anyone's turn. "
                        "Tiger tells you why."),
]

# (section title, [(what you want, [things to say], what happens)])
SECTIONS = [
    ("Clubs", [
        ("Pick a club", ["give me a seven iron", "can I get the driver", "I'll hit a pitching wedge",
                         "let's go with a three wood", "hand me a sand wedge", "putter please"],
         "Selects that club"),
        ("Wedges by loft", ["give me the fifty six", "the sixty", "fifty two degree"],
         "Finds that loft in your Pureplay bag"),
        ("Your own club names", ["hand me the rescue"],
         "Names you add in Tiger Settings \u2192 Bag"),
        ("Club for a distance", ["what should I hit from one fifty", "club for a hundred and twenty",
                                 "what club for one oh five", "I've got one forty"],
         "Picks from your carry distances"),
        ("Club for this shot", ["what club should I hit", "what should I hit", "club for the pin"],
         "Pureplay's suggested club (putter on the green)"),
        ("Pureplay's suggestion", ["suggest a club", "reset the club"], "Back to Pureplay's pick"),
        ("Step through the bag", ["next club", "previous club"], "One club at a time"),
        ("Club up / down", ["club up", "club down"], "Pureplay keys I / K"),
    ]),
    ("Aim", [
        ("Nudge", ["aim left", "aim right"], "2 degrees"),
        ("Small / big nudge", ["aim a little left", "aim a bit right", "aim a lot left"], "1 degree / 5 degrees"),
        ("Exact degrees", ["aim right three degrees", "aim left ten", "move it right five"], "1 to 45 degrees"),
        ("At the cup", ["aim at the pin", "aim at the flag", "line me up on the flag"], "Aims straight at the hole"),
        ("Reset", ["reset the aim", "aim reset"], "Pureplay's default aim"),
    ]),
    ("Game flow", [
        ("Mulligan", ["take a mulligan", "mulligan", "do over"], "Ctrl + M"),
        ("Skip player", ["skip player", "skip"], "F7"),
        ("Fast forward", ["fast forward", "speed up"], "Space"),
        ("Tee position", ["move the tee left", "tee right"], "C / V"),
        ("Switch hands", ["switch hands", "change hands"], "N"),
    ]),
    ("Camera", [
        ("Flyover", ["do a flyover", "flyover"], "O"),
        ("Fly to ball", ["fly to the ball", "back to the ball"], "6"),
        ("Aim point", ["aim point"], "F3"),
        ("Fly to aim point", ["fly to the aim point"], "J"),
        ("First person", ["first person"], "F6"),
    ]),
    ("Screens", [
        ("Scorecard", ["show me the scorecard", "scorecard"], "T"),
        ("Heat map", ["heat map", "let's see the heat map"], "Y"),
        ("Green grid", ["green grid", "grid"], "G"),
        ("Ball trails", ["ball trails", "tracers"], "F1"),
        ("HUD", ["hud", "hide the hud", "show the hud"], "H"),
        ("Weather", ["weather", "wind"], "L"),
        ("Other", ["show FPS", "frame rate", "full screen", "shortcuts", "mute", "sound on"],
         "F · F11 · Tab · Num minus"),
    ]),
    ("Questions (Tiger answers out loud)", [
        ("Distance", ["how far", "how far is it", "what's the yardage", "distance"],
         "Yards to the pin (feet on the green)"),
        ("Score", ["how am I doing", "what's my score"], "Score to par and the shot you're on"),
        ("Current club", ["what club am I hitting", "current club"], "Says the club in your hands"),
    ]),
    ("Music (Spotify)", [
        ("Play / pause", ["play music", "pause", "stop the music", "resume"],
         "Opens Spotify if needed"),
        ("Change song", ["next song", "skip this song", "previous song"], "“Skip” alone skips the player"),
        ("What's on", ["what's playing", "who is this", "what song is this"], "Song and artist"),
        ("Music volume", ["music louder", "turn the music down", "music volume forty"],
         "Only Spotify; “louder” alone is Tiger"),
        ("Playlists *", ["play my golf mix", "shuffle my chill playlist", "play my liked songs"],
         "Any of your playlists by name"),
        ("Shuffle / like *", ["shuffle on", "shuffle off", "like this song"], "Saved to your Spotify"),
    ]),
    ("Lights and Tiger itself", [
        ("Lights", ["lights on", "lights off", "lights blue", "make the lights warm white",
                    "lights brighter", "lights dimmer"],
         "Home Assistant (needs setting up first)"),
        ("Set brightness", ["dim the lights to thirty percent", "lights at sixty",
                            "set the brightness to forty five percent", "lights to half",
                            "full brightness"], "Any 5% step from 5 to 100%"),
        ("Room presets", ["lights down", "dim the lights", "lights up"], "Dim / full brightness"),
        ("Projector", ["projector on", "turn off the projector"],
         "Runs your on/off commands (needs setting up first)"),
        ("Pause / resume", ["go to sleep", "stop listening", "wake up"], "Only 'wake up' works while asleep"),
        ("Help", ["help", "what can you do"], "Tiger reads a few examples"),
        ("This command list", ["show the commands", "what can I say", "close the commands"],
         "Opens or closes this PDF"),
    ]),
    ("Questions about Pureplay", [
        ("Ask the manual", ["how do I change the green speed", "what does spin axis mean",
                            "how do I connect my launch monitor", "where is focus mode"],
         "Says the answer from the Pureplay guide"),
        ("The full steps", ["show the steps", "show the steps on the side screen", "next step",
                            "close the steps"], "On a screen, or read out a few at a time"),
        ("What's new", ["what's new", "what changed in the guide"],
         "What changed in the guide since you last asked"),
    ]),
    ("Tiger's voice and settings", [
        ("Pick a voice", ["switch to Linda", "use Mark", "change your voice to Richard", "let me hear Zira"],
         "Answers in the new voice and keeps it"),
        ("Try another / list", ["next voice", "different voice", "what voices do you have"],
         "Next installed voice / names them"),
        ("Speed", ["talk faster", "talk slower", "slow down"], "One step at a time, saved"),
        ("Volume", ["speak up", "louder", "quieter", "not so loud"], "10% at a time, saved"),
        ("Settings window", ["open settings", "show me the settings", "close settings"],
         "Opens or closes Tiger Settings"),
    ]),
]
NOTES = {"Questions about Pureplay": "Start with how, what, where, why or can I. Tiger checks the "
                                     "guide for updates every day. Turn on the AI add-on in Tiger "
                                     "Settings → Answers for answers in its own words.",
         "Music (Spotify)": "Turn music on in Tiger Settings → Music. Tiger turns the music down while "
                            "it hears its name, while it talks and during Pureplay voice chat. "
                            "* needs Spotify Premium, connected in the Music tab."}


def table(rows, header=("What you want", "Say “Tiger, …”", "What happens")):
    data = [[Paragraph(h, HEAD) for h in header]]
    for what, says, happens in rows:
        data.append([Paragraph(what, CELL_B), Paragraph(SEP.join(says), CELL), Paragraph(happens, CELL)])
    t = Table(data, colWidths=COLS, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LINEBELOW", (0, 1), (-1, -1), 0.4, GRID), ("BOX", (0, 0), (-1, -1), 0.4, GRID),
             ("LINEBEFORE", (1, 0), (-1, -1), 0.4, GRID),
             ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
             ("LEFTPADDING", (0, 0), (-1, -1), 6)]
    for i in range(2, len(data), 2):
        style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    t.setStyle(TableStyle(style))
    return t


def how_table():
    data = [[Paragraph("How to talk to Tiger", HEAD), ""]]
    for a, b in HOW:
        data.append([Paragraph(a, CELL_B), Paragraph(b, CELL)])
    t = Table(data, colWidths=[COLS[0], COLS[1] + COLS[2]])
    style = [("BACKGROUND", (0, 0), (-1, 0), GREEN), ("SPAN", (0, 0), (-1, 0)),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3.5),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5), ("LEFTPADDING", (0, 0), (-1, -1), 6)]
    for i in range(1, len(data), 2):
        style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    t.setStyle(TableStyle(style))
    return t


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(GREY)
    canvas.drawString(43.2, 30, FOOTER)
    canvas.drawRightString(568.8, 30, f"Page {doc.page}")
    canvas.restoreState()


def check_examples():
    """Every example must do what its section says (playlists use a stand-in list)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tiger.commands import Vocabulary, manual_question
    v = Vocabulary.build(voice_names=["Linda", "Mark", "Richard",
                                      "Zira"], playlist_names=["Golf Mix", "Chill Vibes"],
                         club_names={"SandWedge": ["56 degree"], "Hybrid4": ["rescue"]})
    bad = []
    for title, rows in SECTIONS:
        for what, says, _ in rows:
            for s in says:
                if what.startswith("Ask the manual"):
                    if not manual_question("tiger " + s.lower(), "tiger", set(v.examples), v.voices,
                                           v.playlists, v.clubs):
                        bad.append(f"{title}: '{s}' isn't taken as a question")
                    continue
                cmd = v.parse("tiger " + s.lower().replace(",", ""))
                if cmd is None or (title.startswith("Music") and cmd.action != "music"):
                    bad.append(f"{title}: '{s}' -> {cmd}")
    return bad


def build(path):
    story = [Paragraph("Tiger Voice Commands", TITLE),
             Paragraph("Voice control for Pureplay. Start every request with <b>“Tiger”</b>, "
                       "then ask naturally.", INTRO), how_table()]
    for title, rows in SECTIONS:
        parts = [Paragraph(title, H), table(rows)]
        if title in NOTES:
            parts.append(Paragraph(NOTES[title], ParagraphStyle("note", parent=CELL, textColor=GREY,
                                                                spaceBefore=3)))
        story.append(KeepTogether(parts))
    doc = SimpleDocTemplate(path, pagesize=letter, leftMargin=43.2, rightMargin=43.2,
                            topMargin=36, bottomMargin=50, title="Tiger Voice Commands",
                            author="Tiger voice control for Pureplay")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    problems = check_examples()
    if problems:
        print("These examples don't parse as expected:\n  " + "\n  ".join(problems))
        sys.exit(1)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(root, "docs", "Tiger_Voice_Commands.pdf")
    build(out)
    print("Wrote", out)
