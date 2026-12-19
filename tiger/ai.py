"""Optional AI add-on for manual answers.

Off unless the person turns it on in Tiger Settings and pastes their own API key, so each
person stays inside their own (free) limits. Tiger sends only the question and the few
manual sections the keyword search found, and gets back a short answer to speak. If there
is no key, the service can't be reached or the free limit is used up, Tiger falls back to
reading the best section itself.

Providers are swappable: "gemini" (Google AI Studio's free tier, the default) and
"openai" (any OpenAI-compatible chat API: a base URL, a key and a model name).
"""
import json
import logging
import re
import time
import urllib.error
import urllib.request

log = logging.getLogger("tiger.ai")

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_KEY_PAGE = "https://aistudio.google.com/apikey"
TIMEOUT_S = 10
BACKOFF_S = {"quota": 15 * 60, "auth": 6 * 3600, "model": 6 * 3600, "error": 60}

PROVIDERS = {
    "gemini": "Google Gemini (free key from Google AI Studio)",
    "openai": "Other (OpenAI-compatible API)",
}

ANSWER_PROMPT = """You are Tiger, the voice assistant in a home golf simulator that runs Pureplay.
Someone asked a question out loud. Answer it using ONLY the manual sections below.
Your answer is read aloud, so:
- one to three short sentences, at most 45 words;
- plain words, no markdown, no lists, no URLs, no section numbers;
- for "how do I" questions, say the first steps in order (for example "Open Settings, then the Game tab, then...").
If the sections don't answer the question, say so in one sentence and set found to false.
Reply with JSON only: {"answer": "...", "found": true or false, "sections": [numbers of the sections you used]}"""

WHATS_NEW_PROMPT = """You are Tiger, the voice assistant in a home golf simulator.
Below are the parts of a manual that changed. Say what's new in two or three short spoken
sentences (at most 50 words): what changed and why a player might care. No markdown, no URLs.
Reply with JSON only: {"answer": "..."}"""


class AIError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind          # "quota", "auth", "error"


def _post(url, body, headers, timeout=TIMEOUT_S):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    return _open(req, timeout)


def _get(url, headers, timeout=TIMEOUT_S):
    return _open(urllib.request.Request(url, headers=headers), timeout)


def _open(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            detail = ""
        if e.code == 429:
            raise AIError("quota", "the free limit is used up for now")
        if e.code in (401, 403):
            raise AIError("auth", "the API key wasn't accepted")
        if e.code == 400 and re.search(r"api[ _]?key", detail, re.I):
            raise AIError("auth", "the API key wasn't accepted")
        msg = _error_message(detail)
        if e.code in (400, 404) and re.search(r"model", msg, re.I):
            raise AIError("model", f"the service doesn't know that model ({msg})")
        raise AIError("error", f"the service said: {msg} (HTTP {e.code})")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError("error", f"can't reach the AI service ({getattr(e, 'reason', e)})")
    except ValueError:
        raise AIError("error", "the AI service sent something that isn't JSON")


def _error_message(detail):
    """Just the human part of an API error ("unexpected model name format"), not the JSON."""
    try:
        err = json.loads(detail).get("error")
        if isinstance(err, dict):
            detail = err.get("message") or err.get("status") or detail
        elif isinstance(err, str):
            detail = err
    except (ValueError, AttributeError):
        pass
    detail = re.sub(r"^[*\s]+", "", str(detail)).strip()
    return re.sub(r"\s+", " ", detail)[:160] or "no details"


def parse_json_reply(text):
    """The model's JSON, even if it wrapped it in ``` fences or added words around it."""
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except ValueError:
            pass
    return {"answer": re.sub(r"[`*#]", "", text).strip(), "found": bool(text)}


# ---------------------------------------------------------------------------
AUTO_MODEL = "Automatic (newest free model)"


def clean_model(name):
    """What someone typed or picked in the Model box -> a model id, or "" for automatic."""
    name = (name or "").strip()
    if not name or name.lower().startswith("automatic") or name.lower() in ("auto", "default", "gemini"):
        return ""
    return name.split("/")[-1].strip()


class Gemini:
    def __init__(self, key, model="", base=GEMINI):
        self.key, self.base = key.strip(), base
        self.wanted = clean_model(model)       # what the person asked for ("" = automatic)
        self.model = ""                        # what's actually used, once checked
        self.note = ""                         # e.g. "No model called X; using Y."

    def _headers(self):
        return {"x-goog-api-key": self.key}

    def list_models(self):
        out, token = [], ""
        for _ in range(5):
            url = f"{self.base}/models?pageSize=200" + (f"&pageToken={token}" if token else "")
            page = _get(url, self._headers())
            out += page.get("models") or []
            token = page.get("nextPageToken")
            if not token:
                break
        return out

    @staticmethod
    def usable(models):
        """Model ids that can answer text questions, newest/most suitable first."""
        names = []
        for m in models:
            name = (m.get("name") or "").split("/")[-1]
            if "generateContent" in (m.get("supportedGenerationMethods") or []) and \
                    name.lower().startswith("gemini") and not re.search(
                        r"image|tts|audio|live|embed|vision|robotics|computer", name.lower()):
                names.append(name)
        best = Gemini.pick_model(models)
        return ([best] if best else []) + sorted((n for n in names if n != best), reverse=True)

    @staticmethod
    def pick_model(models):
        """Newest fast text model: Flash-Lite first (quickest, biggest free limits), then Flash."""
        best = []
        for m in models:
            name = (m.get("name") or "").split("/")[-1]
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            low = name.lower()
            if not low.startswith("gemini") or "flash" not in low or re.search(
                    r"image|tts|audio|live|embed|vision|thinking|exp|robotics|computer", low):
                continue
            ver = tuple(int(x) for x in re.findall(r"\d+", low.split("flash")[0])[:2]) or (0,)
            rank = (2 if "lite" in low else 1, 0 if "preview" in low else 1, ver, -len(low))
            best.append((rank, name))
        best.sort(reverse=True)
        return best[0][1] if best else ""

    def model_name(self):
        if self.model:
            return self.model
        models = self.list_models()
        if self.wanted:
            ids = {(m.get("name") or "").split("/")[-1]: m for m in models}
            match = next((i for i in ids if i.lower() == self.wanted.lower()), None)
            if match:
                self.model = match
                return match
        self.model = self.pick_model(models)
        if not self.model:
            raise AIError("model", "no suitable Gemini model is offered to this key")
        if self.wanted:
            self.note = f"There's no model called \"{self.wanted}\", so Tiger uses {self.model}."
            log.info(self.note)
        return self.model

    def ask(self, system, user, max_tokens=1024):
        try:
            return self._ask(system, user, max_tokens)
        except AIError as e:
            if e.kind != "model" or not self.wanted:
                raise
            # the model the person picked was refused: go back to automatic once
            self.note = f"{self.wanted} didn't work, so Tiger uses the newest free model."
            self.wanted, self.model = "", ""
            return self._ask(system, user, max_tokens)

    def _ask(self, system, user, max_tokens):
        model = self.model_name()
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens,
                                     "responseMimeType": "application/json"}}
        try:
            r = _post(f"{self.base}/models/{model}:generateContent", body, self._headers())
        except AIError as e:
            if e.kind != "error" or "HTTP 400" not in str(e):
                raise
            body.pop("systemInstruction")          # an older/odd model: the plainest request
            body["generationConfig"] = {"temperature": 0.2, "maxOutputTokens": max_tokens}
            body["contents"][0]["parts"][0]["text"] = system + "\n\n" + user
            r = _post(f"{self.base}/models/{model}:generateContent", body, self._headers())
        try:
            parts = r["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            raise AIError("error", "the AI gave no answer")
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


class OpenAICompatible:
    def __init__(self, key, model, base):
        self.key, self.model, self.base = key.strip(), clean_model(model), (base or "").rstrip("/")
        self.note = ""

    def model_name(self):
        if not self.base or not self.model:
            raise AIError("error", "set the API address and model name in Tiger Settings")
        return self.model

    def ask(self, system, user, max_tokens=600):
        body = {"model": self.model_name(), "temperature": 0.2, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = _post(f"{self.base}/chat/completions", body, {"Authorization": f"Bearer {self.key}"})
        try:
            return r["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise AIError("error", "the AI gave no answer")


def make_client(cfg):
    """A client for config["ai"], or None if the add-on is off or has no key."""
    ai = (cfg or {}).get("ai") or {}
    if not ai.get("enabled") or not (ai.get("api_key") or "").strip():
        return None
    if ai.get("provider", "gemini") == "openai":
        return OpenAICompatible(ai["api_key"], ai.get("model"), ai.get("base_url"))
    return Gemini(ai["api_key"], ai.get("model"))


def sections_prompt(question, hits, max_chars=6000):
    parts, used = [], 0
    for i, h in enumerate(hits, 1):
        steps = "".join(f"\n  {n}. {s}" for n, s in enumerate(h.get("steps") or [], 1))
        block = f"[{i}] {h['doc']}" + (f" - {h['heading']}" if h.get("heading") else "") + \
            f"\n{h.get('intro') or ''} {h.get('text') or ''}{steps}".rstrip()
        if used + len(block) > max_chars and parts:
            break
        parts.append(block)
        used += len(block)
    return f"Question: {question}\n\nManual sections:\n\n" + "\n\n".join(parts)


class Helper:
    """Wraps the client with a back-off so a used-up quota doesn't slow every question."""

    def __init__(self):
        self._client_key = None
        self.client = None
        self.paused_until = 0
        self.last_error = ""

    def configure(self, cfg):
        ai = (cfg or {}).get("ai") or {}
        key = (ai.get("enabled"), ai.get("provider"), ai.get("api_key"), ai.get("model"), ai.get("base_url"))
        if key != self._client_key:
            self._client_key = key
            self.client = make_client(cfg)
            self.paused_until = 0
            self.last_error = ""

    def available(self):
        return self.client is not None and time.monotonic() >= self.paused_until

    def _call(self, system, user):
        try:
            text = self.client.ask(system, user)
        except AIError as e:
            self.last_error = str(e)
            self.paused_until = time.monotonic() + BACKOFF_S.get(e.kind, 60)
            log.info("AI add-on: %s; using the plain manual search for a while.", e)
            return None
        self.last_error = ""
        return parse_json_reply(text)

    def answer(self, question, hits):
        """{"answer", "found", "sections"} or None to fall back."""
        if not self.available() or not hits:
            return None
        return self._call(ANSWER_PROMPT, sections_prompt(question, hits))

    def whats_new(self, changes_text):
        if not self.available():
            return None
        r = self._call(WHATS_NEW_PROMPT, changes_text[:6000])
        return (r or {}).get("answer") or None

    def test(self):
        """(ok, message) for the Test button in Tiger Settings."""
        if self.client is None:
            return False, "Turn the add-on on and paste a key first."
        try:
            r = parse_json_reply(self.client.ask(
                'Reply with JSON only: {"answer": "..."}', "Say: Tiger is ready."))
            model = self.client.model_name()
            note = getattr(self.client, "note", "")
            return True, (f"{note} " if note else "") + \
                f"Working, using {model}. It said: {r.get('answer', '')[:80]}"
        except AIError as e:
            return False, f"Not working: {e}."

    def models(self):
        """Model ids to offer in Tiger Settings (Gemini only), or []."""
        if not isinstance(self.client, Gemini):
            return []
        try:
            return Gemini.usable(self.client.list_models())
        except AIError:
            return []
