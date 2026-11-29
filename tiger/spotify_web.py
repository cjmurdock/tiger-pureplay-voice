"""Spotify's Web API: playlists by name, shuffle, "like this song", and making sure the music
plays on this PC. Optional. Play/pause/next work without it (see music.py).

Needs a Spotify Premium account (Spotify's rule since February 2026) and a free "app" made on
https://developer.spotify.com/dashboard, which gives a Client ID:
  1. Create app. Any name (e.g. Tiger). Redirect URI: http://127.0.0.1:8898/callback
     Tick "Web API". Save.
  2. Copy the Client ID into Tiger Settings > Music and press Connect to Spotify.
Sign-in uses PKCE, so there is no client secret to keep. The sign-in is saved in
spotify_token.json (never shared or uploaded).
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

log = logging.getLogger("tiger.spotify")

TOKEN_FILE = "spotify_token.json"
PLAYLIST_FILE = "spotify_playlists.json"
REDIRECT_PORT = 8898
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "playlist-read-private playlist-read-collaborative user-library-read user-library-modify")
ACCOUNTS = os.environ.get("TIGER_SPOTIFY_ACCOUNTS", "https://accounts.spotify.com")   # tests only
API = os.environ.get("TIGER_SPOTIFY_API", "https://api.spotify.com/v1")              # tests only


def speakable(name):
    """A playlist name without emoji and symbols, for Tiger to say."""
    keep = "".join(ch if ch.isalnum() or ch in " '&-" else " " for ch in name)
    return " ".join(keep.split()) or "that playlist"


class SpotifyError(Exception):
    def __init__(self, message, status=None, reason=None):
        super().__init__(message)
        self.status = status
        self.reason = reason            # Spotify's reason code, e.g. NO_ACTIVE_DEVICE


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _post_form(url, fields, timeout=10):
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}")
        except ValueError:
            detail = {}
        raise SpotifyError(detail.get("error_description") or detail.get("error") or
                           f"Spotify sign-in answered {e.code}.", e.code) from None


# ----------------------------------------------------------------------------- sign-in (PKCE)
def login(base_dir, client_id, timeout=180, open_browser=webbrowser.open):
    """Open Spotify's sign-in page and wait for the person to approve Tiger. Blocking.
    Returns the account's display name. Raises SpotifyError."""
    client_id = (client_id or "").strip()
    if not client_id:
        raise SpotifyError("Paste your Spotify Client ID first.")
    verifier = secrets.token_urlsafe(64)[:100]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    result = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if not self.path.startswith("/callback"):
                self.send_response(404)
                self.end_headers()
                return
            if q.get("state", [""])[0] != state:
                result["error"] = "The sign-in didn't match. Try Connect again."
            elif "error" in q:
                result["error"] = ("You didn't allow Tiger." if q["error"][0] == "access_denied"
                                   else f"Spotify said: {q['error'][0]}")
            else:
                result["code"] = q.get("code", [""])[0]
            ok = "code" in result
            page = ("<h2>Tiger is connected to Spotify.</h2><p>You can close this tab.</p>" if ok else
                    f"<h2>Tiger couldn't connect.</h2><p>{result.get('error', '')}</p>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<html><body style='font-family:Segoe UI,sans-serif'>{page}"
                             "</body></html>".encode())
            done.set()

        def log_message(self, *a):
            pass

    try:
        server = HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    except OSError:
        raise SpotifyError(f"Port {REDIRECT_PORT} is busy. Close other Tiger Settings windows "
                           "and try again.") from None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
            "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
            "scope": SCOPES})
        open_browser(url)
        if not done.wait(timeout):
            raise SpotifyError("Spotify sign-in timed out. Press Connect to try again.")
    finally:
        server.shutdown()
        server.server_close()
    if "error" in result:
        raise SpotifyError(result["error"])
    tok = _post_form(f"{ACCOUNTS}/api/token", {
        "grant_type": "authorization_code", "code": result["code"], "redirect_uri": REDIRECT_URI,
        "client_id": client_id, "code_verifier": verifier})
    data = {"client_id": client_id, "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token", ""),
            "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60}
    _write_json(os.path.join(base_dir, TOKEN_FILE), data)
    web = SpotifyWeb(base_dir, client_id)
    me = web.me()
    data["user"] = me.get("display_name") or me.get("id") or ""
    data["product"] = me.get("product") or ""
    _write_json(os.path.join(base_dir, TOKEN_FILE), data)
    return data["user"]


def logout(base_dir):
    for name in (TOKEN_FILE, PLAYLIST_FILE):
        try:
            os.remove(os.path.join(base_dir, name))
        except OSError:
            pass


def saved_login(base_dir):
    """The saved sign-in (user, product, client_id), or None."""
    return _read_json(os.path.join(base_dir, TOKEN_FILE))


# ----------------------------------------------------------------------------- the Web API
class SpotifyWeb:
    def __init__(self, base_dir, client_id=None, timeout=8):
        self.base_dir = base_dir
        self.client_id = client_id
        self.timeout = timeout
        self._tok = None
        self._tok_mtime = None
        self._lock = threading.Lock()

    @property
    def token_path(self):
        return os.path.join(self.base_dir, TOKEN_FILE)

    def _load(self):
        try:
            mtime = os.path.getmtime(self.token_path)
        except OSError:
            self._tok = None
            return None
        if mtime != self._tok_mtime:
            self._tok, self._tok_mtime = _read_json(self.token_path), mtime
        return self._tok

    @property
    def connected(self):
        tok = self._load()
        return bool(tok and tok.get("refresh_token"))

    def _access_token(self):
        with self._lock:
            tok = self._load()
            if not tok or not tok.get("refresh_token"):
                raise SpotifyError("Spotify isn't connected. Connect it in Tiger Settings, Music.",
                                   reason="NOT_CONNECTED")
            if time.time() < tok.get("expires_at", 0):
                return tok["access_token"]
            new = _post_form(f"{ACCOUNTS}/api/token", {
                "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                "client_id": tok.get("client_id") or self.client_id})
            tok = dict(tok, access_token=new["access_token"],
                       refresh_token=new.get("refresh_token") or tok["refresh_token"],
                       expires_at=time.time() + int(new.get("expires_in", 3600)) - 60)
            _write_json(self.token_path, tok)
            self._tok, self._tok_mtime = tok, os.path.getmtime(self.token_path)
            return tok["access_token"]

    def call(self, method, path, query=None, body=None, retry=True):
        url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
        # Like spotipy: always JSON, and an empty body (Content-Length 0) for PUT/POST without one.
        headers = {"Authorization": f"Bearer {self._access_token()}", "Content-Type": "application/json"}
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                if not raw:
                    return None
                try:
                    return json.loads(raw)
                except ValueError:      # some player commands answer 200 with a non-JSON body
                    return None
        except urllib.error.HTTPError as e:
            try:
                err = (json.loads(e.read() or b"{}") or {}).get("error") or {}
            except ValueError:
                err = {}
            if not isinstance(err, dict):
                err = {"message": str(err)}
            if e.code == 401 and retry:
                with self._lock:
                    if self._tok:
                        self._tok["expires_at"] = 0     # force a refresh, then try once more
                return self.call(method, path, query, body, retry=False)
            if e.code == 429 and retry:
                wait = e.headers.get("Retry-After") if e.headers else None
                time.sleep(min(5, int(wait)) if wait and wait.isdigit() else 1)
                return self.call(method, path, query, body, retry=False)
            reason = err.get("reason")
            msg = err.get("message") or f"Spotify answered {e.code}."
            if e.code == 403 and (reason == "PREMIUM_REQUIRED" or "premium" in msg.lower()):
                reason = "PREMIUM_REQUIRED"
            if e.code == 404 and "device" in msg.lower():
                reason = reason or "NO_ACTIVE_DEVICE"
            raise SpotifyError(msg, e.code, reason) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            raise SpotifyError(f"Can't reach Spotify ({e}).", reason="OFFLINE") from None

    # --- account and library
    def me(self):
        return self.call("GET", "/me") or {}

    def playlists(self):
        """[{name, uri}] for every playlist in the person's library."""
        out, offset = [], 0
        while True:
            page = self.call("GET", "/me/playlists", {"limit": 50, "offset": offset}) or {}
            for p in page.get("items") or []:
                if p and p.get("uri") and p.get("name"):
                    out.append({"name": p["name"], "uri": p["uri"]})
            if not page.get("next") or offset > 1000:
                return out
            offset += 50

    def save_playlists(self, playlists):
        _write_json(os.path.join(self.base_dir, PLAYLIST_FILE),
                    {"updated": time.time(), "playlists": playlists})

    def cached_playlists(self):
        data = _read_json(os.path.join(self.base_dir, PLAYLIST_FILE)) or {}
        return data.get("playlists") or []

    def like(self, uri):
        self.call("PUT", "/me/library", {"uris": uri})

    def liked_track_uris(self, limit=50):
        page = self.call("GET", "/me/tracks", {"limit": limit}) or {}
        return [i["track"]["uri"] for i in page.get("items") or [] if (i.get("track") or {}).get("uri")]

    # --- playback
    def devices(self):
        return (self.call("GET", "/me/player/devices") or {}).get("devices") or []

    def find_device(self, wanted=""):
        """The Spotify device to play on: the one named in settings, else this PC."""
        devs = self.devices()
        names = [(wanted or "").lower()] if wanted else []
        names += [socket.gethostname().lower()]
        for n in names:
            for d in devs:
                if (d.get("name") or "").lower() == n:
                    return d
        computers = [d for d in devs if d.get("type") == "Computer"]
        return computers[0] if len(computers) == 1 and not wanted else None

    def state(self):
        """Playback state, or None if nothing is playing anywhere."""
        return self.call("GET", "/me/player")

    def play(self, device_id=None, context_uri=None, uris=None):
        body = {}
        if context_uri:
            body["context_uri"] = context_uri
        if uris:
            body["uris"] = uris
        q = {"device_id": device_id} if device_id else None
        self.call("PUT", "/me/player/play", q, body or None)

    def pause(self):
        self.call("PUT", "/me/player/pause")

    def next(self):
        self.call("POST", "/me/player/next")

    def previous(self):
        self.call("POST", "/me/player/previous")

    def shuffle(self, on, device_id=None):
        q = {"state": "true" if on else "false"}
        if device_id:
            q["device_id"] = device_id
        self.call("PUT", "/me/player/shuffle", q)

    def transfer(self, device_id, play=True):
        self.call("PUT", "/me/player", body={"device_ids": [device_id], "play": play})
