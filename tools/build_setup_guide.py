"""Builds docs/Tiger_Setup_Guide.pdf. Run from the Tiger folder:

    pip install reportlab
    python tools/build_setup_guide.py

Edit the text below and run it again whenever setup changes.
"""
import os

from reportlab.lib.colors import Color, white
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

GREEN = Color(0.121569, 0.435294, 0.262745)
LIGHT = Color(0.917647, 0.956863, 0.933333)
CODE_BG = Color(0.94902, 0.94902, 0.94902)
GREY = Color(0.333333, 0.333333, 0.333333)

TITLE = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=24, leading=28,
                       textColor=GREEN, alignment=TA_CENTER, spaceAfter=4)
INTRO = ParagraphStyle("intro", fontName="Helvetica", fontSize=10.5, leading=14, textColor=GREY)
H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=13.5, leading=17, textColor=GREEN,
                   spaceBefore=12, spaceAfter=5, keepWithNext=1)
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=12.5)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=9, bulletIndent=0, spaceAfter=2.5)
STEP_TITLE = ParagraphStyle("st", parent=BODY, fontName="Helvetica-Bold", spaceAfter=2)
STEP_NUM = ParagraphStyle("sn", fontName="Helvetica-Bold", fontSize=12, leading=14,
                          textColor=white, alignment=TA_CENTER)
CODE = ParagraphStyle("code", fontName="Courier", fontSize=8.8, leading=11, backColor=CODE_BG,
                      borderPadding=(4, 4, 4, 4), spaceBefore=5, spaceAfter=7, leftIndent=4)
FOOTER = "Tiger voice control for Pureplay \u00b7 Windows \u00b7 Uses the Pureplay Accessory API and " \
         "Vosk offline speech recognition"


def bullets(items):
    return [Paragraph(t, BULLET, bulletText="\u2022") for t in items]


def code(text):
    return Paragraph(text.replace(" ", "&nbsp;"), CODE)


def step(n, title, *parts):
    cell = [Paragraph(title, STEP_TITLE)]
    for p in parts:
        cell.append(p if not isinstance(p, str) else Paragraph(p, BODY))
    t = Table([[Paragraph(str(n), STEP_NUM), cell]], colWidths=[28.8, 493.2])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), GREEN), ("BACKGROUND", (1, 0), (1, 0), LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (1, 0), (1, 0), 8), ("RIGHTPADDING", (1, 0), (1, 0), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return KeepTogether([t, Spacer(1, 6)])


def update_box():
    """'Already using Tiger?' note at the top, for people updating rather than installing."""
    text = [Paragraph("Already using Tiger? To update", STEP_TITLE),
            Paragraph("Open <b>Tiger Settings</b>, go to the <b>Updates</b> tab and press <b>Update "
                      "now</b> (or double-click <b>update.bat</b> in your Tiger folder). It downloads the "
                      "latest version, closes and restarts Tiger for you, and keeps your settings "
                      "(config.json), your Pureplay pairing (token.json) and the speech model. You don't "
                      "need anything else in this guide.", BODY),
            Spacer(1, 4),
            Paragraph("<b>No Updates tab yet</b> (copies from before 24 November 2026)? Download "
                      "<b>Tiger_Update.bat</b> from the Releases page "
                      "(github.com/cjmurdock/tiger-pureplay-voice/releases) and double-click it. It finds "
                      "your Tiger folder, closes Tiger, updates it the same way and starts it again. "
                      "If Windows warns about an unknown app, choose More info, then Run anyway. "
                      "After that, use the Updates tab.", BODY)]
    t = Table([[text]], colWidths=[522])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.2, GREEN), ("BACKGROUND", (0, 0), (-1, -1), white),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    return t


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(GREY)
    canvas.drawString(43.2, 32.36, FOOTER)
    canvas.drawRightString(612 - 43.2, 32.36, f"Page {doc.page}")
    canvas.restoreState()


def story():
    s = [Paragraph("Tiger Setup Guide", TITLE),
         Paragraph("Voice control for Pureplay golf. Say <b>\u201cTiger\u201d</b> and ask naturally: "
                   "\u201cTiger, give me a seven iron.\u201d Runs offline on the sim PC and doesn't use "
                   "the graphics card.", INTRO),
         Spacer(1, 8), update_box(),
         Paragraph("What you need", H)]
    s += bullets(["A Windows PC running Pureplay.",
                  "A USB microphone near the hitting area. A 360\u00b0 conference mic (for example TONOR "
                  "G11 or TONOR TM20) works well in a sim room.",
                  "Speakers (Tiger talks back).",
                  "Internet for setup and updates (Tiger itself runs offline)."])
    s.append(Paragraph("Install", H))
    s += [
        step(1, "Install Python",
             "Download Python 3.10 or newer from <b>python.org</b> and run the installer. On the first "
             "screen, tick <b>Add python.exe to PATH</b>, then Install Now."),
        step(2, "Put Tiger in its own folder",
             "Unzip the Tiger folder somewhere permanent. These instructions assume <b>C:\\Tiger</b>."),
        step(3, "Run setup",
             "Double-click <b>setup.bat</b>. It installs what Tiger needs, downloads the speech model "
             "(about 40 MB) and lists your microphones. If Windows warns about an unknown app, choose "
             "More info, then Run anyway."),
        step(4, "Pick your microphone in Tiger Settings",
             "Double-click <b>Tiger Settings.bat</b>. On the <b>Microphone</b> tab, choose your mic, "
             "talk from where you stand to hit and watch the level bar move, then press <b>Use this "
             "microphone</b>. While you're there, pick a voice on the <b>Voice</b> tab and enter your "
             "clubs and carry distances on the <b>Bag</b> tab, or come back to them later."),
        step(5, "Turn on Pureplay's accessory settings",
             "In Pureplay, open <b>Settings &gt; Accessories</b> and set: <b>Allow apps from: This PC</b> "
             "\u00b7 <b>Ask about new apps: on</b> \u00b7 <b>Let Apps Change Aim and Club: on</b>. "
             "Press Apply."),
        step(6, "Start Tiger and approve it",
             "With Pureplay open, double-click <b>run_tiger.bat</b>. Pureplay shows <b>Allow \u201cTiger "
             "Voice Control\u201d?</b> Click <b>Aim and club</b> first, then <b>Allow</b>. If you pick "
             "Read only, Tiger can't change clubs or aim: open Tiger Settings, go to the <b>Status</b> "
             "tab and follow <b>Re-pair with Pureplay</b>."),
        step(7, "Try it",
             "Stand at the tee and say <b>\u201cTiger, give me a seven iron.\u201d</b> Tiger switches the "
             "club and says it back. See <b>Tiger_Voice_Commands.pdf</b> for everything you can say."),
    ]
    s.append(Paragraph("Tiger Settings", H))
    s.append(Paragraph("Say <b>\u201cTiger, open settings\u201d</b> or double-click <b>Tiger Settings.bat</b> "
                       "any time (\u201cTiger, close settings\u201d closes it). Changes are saved to config.json "
                       "straight away and a running Tiger uses them within a second, so there's no need "
                       "to restart it.", BODY))
    s.append(Spacer(1, 4))
    s += bullets([
        "<b>Voice</b>: choose <b>Windows voices</b> (built in) or <b>Azure voices</b> (Microsoft's natural "
        "neural voices; see <i>Natural voices with Azure</i> below). Double-click a voice to hear it, then "
        "press <b>Use this voice</b>. The <b>Speed</b> and <b>Volume</b> sliders save as you move them. You can also say "
        "\u201cTiger, switch to Linda\u201d, \u201cTiger, next voice\u201d, \u201cTiger, talk "
        "faster\u201d or \u201cTiger, speak up\u201d.",
        "<b>Microphone</b>: the mic Tiger listens on, a live level meter, and how sure Tiger must be "
        "before acting. Move that slider toward Strict if Tiger acts on things you didn't say, or toward "
        "Relaxed if it ignores you. You can also change the <b>wake word</b> from \u201cTiger\u201d to "
        "another word here (one you won't say by accident, like jarvis); Tiger restarts to use it.",
        "<b>Bag</b>: your clubs, a backup carry for each, and your own names for them. Pick a "
        "player under <b>Bag for</b> to give them a bag of their own; everyone else uses the default. When club "
        "suggestion is on in Pureplay, Tiger uses Pureplay's suggested club from the player's own bag "
        "instead; these carries are used when suggestion is off, or for \u201cwhat should I hit from "
        "one fifty\u201d when that isn't your distance. <b>Also call it</b> takes your own names, "
        "separated by commas (\u201crescue\u201d for a hybrid). Wedges work by loft with no setup "
        "(\u201cTiger, the fifty six\u201d): Tiger finds the loft in your Pureplay club names, so "
        "put it in each wedge's name in Pureplay (for example 56\u00b0). <b>Add a club</b> adds one that isn't listed; <b>Reset to Tiger's bag</b> puts "
        "back the standard set. Updates never change your bag.",
        "<b>Players</b>: how Tiger says each player's name. Pureplay names like \u201ccjmurdock\u201d can "
        "be said as a real name (\u201cCameron, you're up\u201d). Players appear once Tiger has seen "
        "them in a round, or type a name in yourself.",
        "<b>Music</b>: let Tiger control Spotify, set the music volume and how far it's turned down "
        "while someone talks, pick Pureplay's voice-chat channel, and connect Spotify for playlists "
        "(see <i>Music with Spotify</i> below).",
        "<b>Answers</b>: which manuals Tiger answers questions from, where the full steps go (main "
        "or side screen), and the optional AI add-on (see <i>Questions about Pureplay</i> below).",
        "<b>Status</b>: whether Tiger is running and how it's paired with Pureplay, a <b>Re-pair</b> "
        "button, and shortcuts to the Tiger folder and config.json.",
        "<b>Updates</b>: checks for a new version when the window opens. <b>Update now</b> installs it "
        "and restarts Tiger, keeping all your settings."])
    s.append(Paragraph("Natural voices with Azure (optional)", H))
    s.append(Paragraph("Microsoft's Azure neural voices sound far more natural than the built-in Windows "
                       "voices. They need a free Azure account and key. Tiger downloads every line it "
                       "can say into a <b>voice library</b> on your PC, so during a round they play "
                       "instantly and without internet. A library is about 90,000 characters; Azure's "
                       "free tier allows 500,000 characters a month of its regular neural voices (the "
                       "\u201cHD\u201d voices are not free).", BODY))
    s.append(Spacer(1, 4))
    s += bullets([
        "<b>1.</b> Create a free account at <b>azure.microsoft.com</b> (it asks for a card to verify you; "
        "the free tier doesn't charge).",
        "<b>2.</b> In the Azure portal (<b>portal.azure.com</b>), choose <b>Create a resource</b>, search "
        "for <b>Speech</b>, and create a Speech resource: pick any resource group name, a region near you "
        "(for example Canada Central or West US 2), and the <b>Free F0</b> pricing tier.",
        "<b>3.</b> Open the new resource and go to <b>Keys and Endpoint</b>. Copy <b>KEY 1</b> and the "
        "<b>Location/Region</b> (for example canadacentral).",
        "<b>4.</b> In Tiger Settings, on the Voice tab, choose <b>Azure voices</b>, paste the key and region, "
        "and press <b>Connect</b>.",
        "<b>5.</b> Pick a voice, press <b>Preview</b>, then <b>Download voice library</b> (it runs in the "
        "background; you can keep playing), and <b>Use this voice</b>.",
        "Each voice and speed has its own library, so changing the speed asks for another download. "
        "Volume can change freely. Any line not in the library is fetched the first time it's said and "
        "kept; with no internet, Tiger uses the Windows voice for it instead. Your key is saved only in "
        "your own config.json: don't share that file."])
    s.append(Paragraph("Questions about Pureplay", H))
    s.append(Paragraph("Ask \u201cTiger, how do I change the green speed?\u201d or \u201cTiger, what does "
                       "spin axis mean?\u201d and Tiger answers from the Pureplay User's Guide. It keeps "
                       "its own copy (no AI, no graphics card, works offline) and checks for a new version "
                       "every day. If there are more steps, it offers to show them on screen: say "
                       "<b>yes</b>, then \u201cTiger, close the steps\u201d when you're done, or say "
                       "\u201cTiger, next step\u201d to hear them. \u201cTiger, what's new\u201d reads "
                       "the newest Pureplay release notes, or what changed in the guide.", BODY))
    s.append(Spacer(1, 4))
    s += bullets([
        "<b>Release notes:</b> in Tiger Settings \u2192 <b>Answers</b> click <b>Add release notes...</b>. "
        "Screenshot the launcher's Release Notes tab (Windows+Shift+S) and click <b>Paste screenshot</b>, "
        "or paste a post copied from Pureplay's Discord. Check the words, then <b>Save</b>.",
        "<b>Side screen:</b> in Tiger Settings \u2192 <b>Answers</b>, choose where the steps go: the main "
        "screen (beside the game) or a side screen. <b>Test</b> shows where.",
        "<b>AI add-on (optional):</b> for answers in Tiger's own words, get a free key at "
        "<b>aistudio.google.com/apikey</b>, paste it on the Answers tab, tick <b>Use the AI add-on</b> "
        "and press <b>Test</b>. Your key, your free limit; if it runs out, Tiger goes back to reading "
        "the manual."])
    s.append(Paragraph("Music with Spotify (optional)", H))
    s.append(Paragraph("Tiger plays Spotify on the sim PC and turns it down whenever someone needs to be "
                       "heard: the moment it hears \u201cTiger\u201d, while it talks, and during Pureplay "
                       "party voice chat. Then it fades the music back up. Only Spotify's volume changes, "
                       "never Pureplay's. Say \u201cTiger, play music\u201d, \u201cpause\u201d, "
                       "\u201cnext song\u201d, \u201cwhat's playing\u201d or \u201cmusic louder\u201d.",
                       BODY))
    s.append(Spacer(1, 4))
    s += bullets([
        "<b>1.</b> Install the Spotify app on the sim PC and sign in. In Tiger Settings, open the "
        "<b>Music</b> tab and tick <b>Let Tiger control Spotify on this PC</b>. Set the two sliders.",
        "<b>2.</b> Voice chat: while someone in your party is talking, watch the list on the Music tab. "
        "Select the Pureplay line that jumps with their voice and press <b>This is voice chat</b>.",
        "<b>3.</b> Playlists by name, shuffle and \u201clike this song\u201d need <b>Spotify Premium</b>. "
        "At <b>developer.spotify.com/dashboard</b> press <b>Create app</b> (any name), set the Redirect "
        "URI to <b>http://127.0.0.1:8898/callback</b>, tick <b>Web API</b> and save. Copy the app's "
        "<b>Client ID</b> into the Music tab and press <b>Connect</b>, then approve Tiger in the browser.",
        "Then say \u201cTiger, play my &lt;playlist name&gt;\u201d, \u201cshuffle my &lt;playlist&gt;\u201d or "
        "\u201cplay my liked songs\u201d. Tiger learns your playlist names when you connect and every "
        "30 minutes after."])
    s.append(Paragraph("Other settings (config.json)", H))
    s += bullets([
        "<b>Callouts</b>: <b>\"announce\"</b> controls the \u201cyou're up, 150 to the pin\u201d callouts. "
        "Set <b>\"shot_result\"</b> to true to hear carry after each shot.",
        "<b>Hotkeys</b>: if you've changed Pureplay's keyboard shortcuts, update <b>\"hotkeys\"</b> to "
        "match.",
        "<b>Units</b>: \"yards\" or \"metres\".",
        "<b>Lights</b>: Home Assistant users can enable <b>\"home_assistant\"</b> for \u201cTiger, lights "
        "down\u201d.",
        "If config.json gets a typo, Tiger keeps its last good settings and says where the mistake is. "
        "The previous version is saved as <b>config.backup.json</b>."])
    s.append(Paragraph("Start Tiger with your sim (optional)", H))
    s.append(Paragraph("If you start your sim with a .bat file, add this line after the line that starts "
                       "Pureplay. Tiger opens minimized and waits for Pureplay. Only one copy of Tiger "
                       "runs at a time, so it's safe if the .bat is run twice.", BODY))
    s.append(code('start "Tiger" /min "C:\\Tiger\\run_tiger.bat"'))
    s.append(Paragraph("Troubleshooting", H))
    s += bullets([
        "<b>Test without a mic</b>: <b>run_tiger.bat --type</b> lets you type commands (like \u201cseven "
        "iron\u201d) instead of speaking.",
        "<b>It doesn't hear you</b>: check the level bar on the Microphone tab of Tiger Settings, raise the "
        "mic level in Windows Sound settings, move the mic closer, or run <b>run_tiger.bat --debug</b> to "
        "see what it hears.",
        "<b>It acts on things you didn't say</b>: move the slider on the Microphone tab toward Strict "
        "(for example 0.7).",
        "<b>Tiger Settings doesn't open</b>: run the Python installer again, choose <b>Modify</b> and tick "
        "<b>tcl/tk and IDLE</b>.",
        "<b>Club and aim work, but keys like mulligan don't</b>: run <b>python tiger.py --list-windows</b> "
        "and put part of Pureplay's window title in <b>\"game_window_title\"</b>.",
        "<b>\u201cI'm not connected to Pureplay\u201d</b>: check step 5, and that Pureplay is running on the "
        "same PC.",
        "<b>Careful when clicking Pureplay</b>: clicking on the course moves your aim. Click the top or "
        "bottom bars instead.",
        "<b>Tiger shows \u201cRead only\u201d in Settings &gt; Accessories, or says it's paired read "
        "only</b>: Tiger was approved without aim and club control. In Pureplay, click <b>Remove</b> next "
        "to Tiger in Settings &gt; Accessories. Then in Tiger Settings, press <b>Re-pair Tiger</b> on the "
        "Status tab and choose <b>Aim and club</b> before <b>Allow</b>. Nothing extra needs installing."])
    s.append(Paragraph("About Tiger", H))
    s.append(Paragraph("Copyright \u00a9 2026 Cameron Murdock. All rights reserved. You may download and "
                       "use Tiger for your own personal use; please don't copy, change or redistribute "
                       "it without permission. Tiger is an independent project and is not made, "
                       "sponsored or endorsed by Pureplay. The Pureplay User's Guide and help articles "
                       "that Tiger downloads belong to Pureplay.", BODY))
    return s


def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(here, "docs", "Tiger_Setup_Guide.pdf")
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=43.2, rightMargin=43.2,
                            topMargin=36, bottomMargin=54, title="Tiger Setup Guide",
                            author="", subject="", creator="")
    doc.build(story(), onFirstPage=footer, onLaterPages=footer)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
