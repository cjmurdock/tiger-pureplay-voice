"""Copy Pureplay's release notes from a Discord channel into release_notes.json.

Run by .github/workflows/release-notes.yml every few hours. The channel is one in the
Tiger owner's own Discord server that Follows Pureplay's announcement channels, so
Pureplay's posts are copied into it; a bot invited to that server (with View Channel and
Read Message History, and the Message Content intent turned on) reads them here.
Every Tiger downloads the file from the release-notes branch.

    DISCORD_BOT_TOKEN=... DISCORD_CHANNEL_IDS=123,456 python tools/discord_release_notes.py out.json
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("DISCORD_API", "https://discord.com/api/v10")
KEEP = 30                      # posts kept in the file
JOIN_GAP_S = 15 * 60           # a long post split into several messages gets joined


def get(path, token):
    req = urllib.request.Request(API + path, headers={
        "Authorization": f"Bot {token}",
        "User-Agent": "DiscordBot (https://github.com/cjmurdock/tiger-pureplay-voice, 1.0)"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:              # rate limited: wait as told
                try:
                    wait = float(json.loads(e.read().decode()).get("retry_after", 2))
                except ValueError:
                    wait = 2
                time.sleep(min(wait, 30))
                continue
            raise


def message_text(m):
    """The words of a message: its text, a forwarded message's text, and embeds."""
    parts = [m.get("content") or ""]
    for snap in m.get("message_snapshots") or []:
        parts.append((snap.get("message") or {}).get("content") or "")
    for e in m.get("embeds") or []:
        if e.get("title"):
            parts.append("# " + e["title"])
        if e.get("description"):
            parts.append(e["description"])
        for f in e.get("fields") or []:
            parts.append(f"**{f.get('name', '')}**\n{f.get('value', '')}")
    return "\n".join(p for p in parts if p.strip()).strip()


def ts(m):
    return datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00"))


def posts_from(messages, guild_id, channel_id):
    """Messages (any order) -> posts, joining the pieces of one long announcement."""
    msgs = sorted((m for m in messages if message_text(m)), key=ts)
    posts = []
    for m in msgs:
        text = message_text(m)
        author = (m.get("author") or {}).get("username", "")
        last = posts[-1] if posts else None
        if (last and last["_author"] == author and not text.lstrip().startswith("# ")
                and (ts(m) - last["_t"]).total_seconds() <= JOIN_GAP_S):
            last["text"] += "\n" + text
            last["_t"] = ts(m)
            continue
        ref = m.get("message_reference") or {}
        if ref.get("guild_id") and ref.get("channel_id") and ref.get("message_id"):
            url = f"https://discord.com/channels/{ref['guild_id']}/{ref['channel_id']}/{ref['message_id']}"
        elif guild_id:
            url = f"https://discord.com/channels/{guild_id}/{channel_id}/{m['id']}"
        else:
            url = ""
        posts.append({"id": m["id"], "date": ts(m).strftime("%Y-%m-%dT%H:%M:%SZ"), "text": text,
                      "url": url, "_author": author, "_t": ts(m)})
    for p in posts:
        del p["_author"], p["_t"]
    return posts


def main(out_path):
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    channels = [c.strip() for c in os.environ.get("DISCORD_CHANNEL_IDS", "").split(",") if c.strip()]
    if not token or not channels:
        sys.exit("Set the DISCORD_BOT_TOKEN secret and the DISCORD_CHANNEL_IDS variable first.")
    try:
        with open(out_path, encoding="utf-8") as f:
            old = json.load(f).get("posts", [])
    except (OSError, ValueError):
        old = []
    found, raw = [], 0
    for ch in channels:
        try:
            info = get(f"/channels/{ch}", token)
            msgs = get(f"/channels/{ch}/messages?limit=100", token)
            raw += len(msgs)
            found += posts_from(msgs, info.get("guild_id", ""), ch)
        except urllib.error.HTTPError as e:
            hint = {401: "the bot token is wrong", 403: "the bot can't see that channel",
                    404: "no channel with that ID"}.get(e.code, "")
            sys.exit(f"Discord said {e.code} for channel {ch}" + (f": {hint}" if hint else ""))
    if raw and not found:
        sys.exit(f"Read {raw} messages but none had any text: turn on the bot's "
                 "Message Content Intent (Developer Portal > Bot).")
    by_id = {p["id"]: p for p in old}
    by_id.update({p["id"]: p for p in found})
    posts = sorted(by_id.values(), key=lambda p: p["date"], reverse=True)[:KEEP]
    if posts == old:
        print("No new release notes.")
        return
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "posts": posts}, f, ensure_ascii=False, indent=1)
    print(f"{len(posts)} release posts saved ({len(found)} read from Discord).")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "release_notes.json")
