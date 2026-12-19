"""Answers from the manuals: "Tiger, how do I change the tee height?"

Tiger keeps a small text copy of each manual it knows (the Pureplay User's Guide and the
other Pureplay help articles, Tiger's own help, and optionally the Spectrum Element launch
monitor docs), splits it into short sections, and finds the best section for a question
with a plain keyword search (BM25). No AI, no GPU, nothing running while it's idle: the
whole index is a few hundred KB and a search takes a few milliseconds.

Manual copies live in <Tiger folder>/manuals/<source>.json (kept by updates), so answers work
offline once the first download is done. A copy in docs/manuals/ (made by
tools/build_manual_snapshot.py, not in the repository, since the text is Pureplay's) is used
if there's no download yet. update_all() (run in the background at start and once a day)
checks each source for changes, downloads only what changed, and records what's new.
"""
import hashlib
import html
import io
import json
import logging
import math
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

log = logging.getLogger("tiger.manual")

USER_AGENT = "TigerVoiceControl/1.0 (+https://github.com/cjmurdock/tiger-pureplay-voice)"

ZENDESK = "https://pureplay.zendesk.com/api/v2/help_center/en-us"
GUIDE_ARTICLE = 17996583543951          # "Pureplay User's Guide" (links to every chapter)
SPECTRUM = "https://help.spectrumgolftech.com"
SPECTRUM_START = ["/guide/"]
SPECTRUM_MAX_PAGES = 30

SOURCES = {
    "pureplay": {"label": "Pureplay User's Guide and help articles", "short": "the Pureplay guide",
                 "default": True},
    "tiger": {"label": "Tiger's own help", "short": "Tiger's help", "default": True},
    "spectrum": {"label": "Spectrum Element launch monitor docs", "short": "the Element docs",
                 "default": False},
    "releases": {"label": "Pureplay release notes", "short": "the release notes",
                 "default": True},
}
RELEASES = "releases"           # from Pureplay's Discord: the feed below, or pasted in Tiger Settings
# Release notes copied from Pureplay's Discord by the repo's GitHub Action
# (.github/workflows/release-notes.yml), kept on the release-notes branch.
RELEASE_FEED = ("https://raw.githubusercontent.com/cjmurdock/tiger-pureplay-voice/"
                "release-notes/release_notes.json")

MANUALS_DIR = "manuals"
SHIPPED_DIR = os.path.join("docs", "manuals")
WHATS_NEW_FILE = "whats_new.json"
UPDATE_EVERY_S = 24 * 3600
UPDATE_EVERY = {RELEASES: 3 * 3600}    # release notes are checked more often


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# HTML -> sections
# ---------------------------------------------------------------------------
BLOCK_TAGS = {"p", "div", "figure", "blockquote", "pre", "section", "article", "main", "br"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
SKIP_TAGS = {"script", "style", "noscript", "svg", "button", "nav", "header", "footer"}


class _Blocks(HTMLParser):
    """Turns article HTML into a flat list of blocks:
    ("h", level, text) · ("p", text) · ("li", ordered, depth, text) · ("row", [cells], is_header)
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.buf = []
        self.lists = []          # stack of "ol"/"ul"
        self.in_li = 0
        self.heading = None
        self.skip = 0
        self.row = None
        self.cell = None
        self.cell_is_th = False
        self.row_has_th = False

    # text collection
    def _flush(self):
        text = _clean(" ".join(self.buf))
        self.buf = []
        if not text:
            return
        if self.lists and self.in_li:
            self.blocks.append(("li", self.lists[-1] == "ol", len(self.lists), text))
        else:
            self.blocks.append(("p", text))

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS or (tag == "a" and dict(attrs).get("class") == "header-anchor"):
            self.skip += 1
            return
        if self.skip:
            return
        if tag in HEADINGS:
            self._flush()
            self.heading = (HEADINGS[tag], [])
        elif tag in ("ul", "ol"):
            self._flush()
            self.lists.append(tag)
        elif tag == "li":
            self._flush()
            self.in_li += 1
        elif tag == "tr":
            self._flush()
            self.row, self.row_has_th = [], False
        elif tag in ("td", "th"):
            self.cell, self.cell_is_th = [], tag == "th"
        elif tag == "br" and self.cell is not None:
            self.cell.append(" · ")
        elif tag == "img":
            pass
        elif tag in BLOCK_TAGS and self.cell is None and self.heading is None:
            if not self.in_li:
                self._flush()

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS or (tag == "a" and self.skip):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in HEADINGS and self.heading:
            level, parts = self.heading
            self.heading = None
            text = _clean(" ".join(parts))
            if text:
                self.blocks.append(("h", level, text))
        elif tag in ("ul", "ol"):
            self._flush()
            if self.lists:
                self.lists.pop()
        elif tag == "li":
            self._flush()
            self.in_li = max(0, self.in_li - 1)
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(_clean(" ".join(self.cell)))
            self.row_has_th = self.row_has_th or self.cell_is_th
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if any(self.row):
                self.blocks.append(("row", self.row, self.row_has_th))
            self.row = None
        elif tag in BLOCK_TAGS and self.cell is None and not self.in_li:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.heading is not None:
            self.heading[1].append(data)
        elif self.cell is not None:
            self.cell.append(data)
        else:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def _clean(text):
    text = text.replace("\u200b", "").replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?)])", r"\1", text)
    return text.strip(" ·")


def html_blocks(body):
    p = _Blocks()
    p.feed(body or "")
    p.close()
    return p.blocks


def _is_placeholder(text):
    """Draft docs say "TODO: fill this in" - not worth answering with."""
    return bool(re.match(r"^(todo|tbd|coming soon)\b", text.strip().lower()))


MAX_SECTION_CHARS = 1400


def sections_from_html(body, title=""):
    """[{heading, text, steps}] - one per heading, one per table row, long ones split."""
    out = []
    heads = {}                   # level -> heading text
    cur = {"heading": "", "paras": [], "steps": []}
    header_row = None

    def heading_path():
        return " - ".join(heads[k] for k in sorted(heads))

    def push():
        paras = [p for p in cur["paras"] if not _is_placeholder(p)]
        steps = [s for s in cur["steps"] if not _is_placeholder(s)]
        if not paras and not steps:
            return
        text = " ".join(paras)
        if len(text) > MAX_SECTION_CHARS and not steps:
            chunk = []
            for p in paras:
                if chunk and len(" ".join(chunk + [p])) > MAX_SECTION_CHARS:
                    out.append({"heading": cur["heading"], "text": " ".join(chunk), "steps": []})
                    chunk = []
                chunk.append(p)
            if chunk:
                out.append({"heading": cur["heading"], "text": " ".join(chunk), "steps": []})
        else:
            sec = {"heading": cur["heading"], "text": text, "steps": steps}
            if steps and cur.get("intro") is not None:
                sec["intro"] = " ".join(p for p in cur["paras"][:cur["intro"]] if not _is_placeholder(p))
            out.append(sec)

    for b in html_blocks(body):
        kind = b[0]
        if kind == "h":
            push()
            level, text = b[1], b[2]
            if level == 1 and text.lower() == (title or "").lower():
                cur = {"heading": "", "paras": [], "steps": []}
                continue
            for k in [k for k in heads if k >= level]:
                del heads[k]
            heads[level] = text
            cur = {"heading": heading_path(), "paras": [], "steps": []}
            header_row = None
        elif kind == "p":
            cur["paras"].append(b[1])
        elif kind == "li":
            ordered, depth, text = b[1], b[2], b[3]
            if depth > 1 and cur["steps"]:
                cur["steps"][-1] += (" " if cur["steps"][-1].endswith((".", ":")) else ": ") + text
            elif ordered:
                if not cur["steps"]:
                    cur["intro"] = len(cur["paras"])
                cur["steps"].append(text)
            elif re.match(r"^[^:.]{1,30}: \S", text) and depth == 1:
                # "F7: Player Skip" - a list of named things; each is its own section
                name = text.split(":", 1)[0]
                out.append({"heading": " - ".join(x for x in (cur["heading"], name) if x),
                            "text": text if text.endswith((".", "!", "?")) else text + ".",
                            "steps": [], "row": True})
            else:
                cur["paras"].append(text if text.endswith((".", "!", "?", ":")) else text + ".")
        elif kind == "row":
            cells, is_header = b[1], b[2]
            if is_header:
                header_row = cells
                continue
            cells = [c for c in cells]
            name = cells[0]
            rest = [c for c in cells[1:] if c and c != "—"]
            if header_row and len(header_row) == len(cells) and len(cells) > 2:
                rest = [f"{h}: {c}" for h, c in zip(header_row[1:], cells[1:]) if h and c and c != "—"]
            if not name or not rest or all(_is_placeholder(c) for c in rest):
                continue
            desc = " ".join(r if r.endswith((".", "!", "?")) else r + "." for r in rest)
            out.append({"heading": " - ".join(x for x in (cur["heading"], name) if x),
                        "text": f"{name}: {desc}", "steps": [], "row": True})
    push()
    return out


# ---------------------------------------------------------------------------
# Markdown (Tiger's own REFERENCE.md) -> sections
# ---------------------------------------------------------------------------
def _md_inline(text):
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("`", "").replace("*", "")
    return _clean(html.unescape(text))


def sections_from_markdown(md):
    out, heads = [], {}
    cur = {"heading": "", "paras": [], "steps": []}
    header = None

    def push():
        if cur["paras"] or cur["steps"]:
            out.append({"heading": cur["heading"], "text": " ".join(cur["paras"]),
                        "steps": cur["steps"]})

    in_code = False
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s or s.startswith("<details") and not _md_inline(s):
            continue
        if re.fullmatch(r"\*\*[^*]{1,60}\*\*:?", s):
            s = "### " + s.strip("*:")                       # a bold line on its own is a heading
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            push()
            level = len(m.group(1))
            for k in [k for k in heads if k >= level]:
                del heads[k]
            if level > 1:
                heads[level] = _md_inline(m.group(2))
            cur = {"heading": " - ".join(heads[k] for k in sorted(heads)), "paras": [], "steps": []}
            header = None
            continue
        if s.startswith("|"):
            cells = [_md_inline(c) for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c.replace(" ", "")) for c in cells if c):
                continue
            if header is None:
                header = cells
                continue
            if cells and cells[0] and len(cells) > 1:
                out.append({"heading": " - ".join(x for x in (cur["heading"], cells[0]) if x),
                            "text": f"{cells[0]}: " + " ".join(c for c in cells[1:] if c),
                            "steps": [], "row": True})
            continue
        header = None
        m = re.match(r"^\d+[.)]\s+(.*)", s)
        if m:
            cur["steps"].append(_md_inline(m.group(1)))
            continue
        if cur["steps"] and line.startswith(("   ", "\t")):
            cur["steps"][-1] += " " + _md_inline(s.lstrip("-* "))
            continue
        para = _md_inline(s.lstrip(">-* "))
        if s[:1] in "-*" and para and not para.endswith((".", "!", "?", ":")):
            para += "."                                      # bullet points read as sentences
        cur["paras"].append(para)
    push()
    return out


# ---------------------------------------------------------------------------
# The guide PDF (chapters that aren't their own help article yet)
# ---------------------------------------------------------------------------
def pdf_text_pages(data):
    """Text of each page, or None if pypdf isn't installed."""
    try:
        import pypdf
    except ImportError:
        log.info("pypdf isn't installed, so the guide PDF can't be read.")
        return None
    reader = pypdf.PdfReader(io.BytesIO(data))
    return [p.extract_text() or "" for p in reader.pages]


_PAGE_HEADER = re.compile(r"^\d*\s*Pureplay User's Guide · .*$")


def pdf_chapters(pages, titles, all_titles):
    """{title: [sections]} for the chapters named in titles (e.g. "Courses", "Practice").
    all_titles: every chapter title, so each chapter ends where the next one starts."""
    lines = []
    for page in pages:
        for ln in page.splitlines():
            ln = ln.strip()
            if ln and not _PAGE_HEADER.match(ln):
                lines.append(ln)
    # chapter starts: "8 Courses" on its own line, after the contents pages (which also list
    # it with a description on the same line)
    starts = []
    for i, ln in enumerate(lines):
        m = re.match(r"^(\d{1,2}) (.+)$", ln)
        if m and i + 1 < len(lines) and m.group(2).strip() in all_titles:
            starts.append((i, m.group(2).strip()))
    # keep the last occurrence of each title (the contents come first)
    last = {}
    for i, t in starts:
        last[t] = i
    order = sorted((i, t) for t, i in last.items())
    out = {}
    for n, (i, t) in enumerate(order):
        if t not in titles:
            continue
        end = order[n + 1][0] if n + 1 < len(order) else len(lines)
        out[t] = _pdf_sections(lines[i + 1:end])
    return out


def _pdf_sections(lines):
    """Split a chapter's lines into ~700 character sections, keeping numbered steps."""
    out, paras, steps = [], [], []
    size = 0

    def push():
        nonlocal paras, steps, size
        if paras or steps:
            out.append({"heading": "", "text": " ".join(paras), "steps": steps})
        paras, steps, size = [], [], 0

    for ln in lines:
        ln = re.sub(r"([.!?:\"”)])(\d{1,2})$", r"\1", ln)    # "click PLAY.3" -> "click PLAY."
        ws = ln.split()
        if len(ws) >= 4 and sum(len(w) <= 2 for w in ws) / len(ws) > 0.6:
            continue                                         # "I T E M W H AT I T D O E S"
        if not ln:
            continue
        m = re.match(r"^(\d{1,2})\. (.*)", ln)
        if m:
            steps.append(m.group(2))
        elif steps and not ln[0].isupper():
            steps[-1] += " " + ln
        elif paras and not paras[-1].endswith((".", "!", "?", ":")):
            paras[-1] += " " + ln
        else:
            paras.append(ln)
        size += len(ln)
        if size > 700 and (ln.endswith((".", "!", "?")) or m):
            push()
    push()
    return [s for s in out if len(s["text"]) + sum(map(len, s["steps"])) > 40]


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------
def http_get(url, timeout=20, as_json=True):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json" if as_json else "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return json.loads(data.decode("utf-8")) if as_json else data


def fetch_pureplay(old=None, get=http_get, read_pdf=pdf_text_pages):
    """The whole Pureplay help center (the guide is a page of links to its chapters, and
    release notes are articles too), plus the guide PDF's chapters that have no article.
    The PDF (~15 MB) is only downloaded when its attachment changes."""
    articles, url = [], f"{ZENDESK}/articles.json?per_page=100&sort_by=position"
    while url and len(articles) < 1000:
        page = get(url)
        articles += page.get("articles") or []
        url = page.get("next_page")
    articles = [a for a in articles if not a.get("draft")]
    guide = next((a for a in articles if a.get("id") == GUIDE_ARTICLE), None)
    old_docs = {d["id"]: d for d in (old or {}).get("docs", [])}
    docs = []
    for a in articles:
        if a.get("id") == GUIDE_ARTICLE:
            continue
        key = f"zd-{a['id']}"
        prev = old_docs.get(key)
        if prev and prev.get("updated_at") == a.get("updated_at"):
            docs.append(prev)
            continue
        docs.append({"id": key, "title": a.get("title") or "", "url": a.get("html_url") or "",
                     "updated_at": a.get("updated_at") or "",
                     "sections": sections_from_html(a.get("body") or "", a.get("title") or "")})
    version = {"articles": {str(a["id"]): a.get("updated_at") for a in articles}}

    # Chapters listed in the guide without a link only exist in the PDF.
    pdf_docs = [d for d in (old or {}).get("docs", []) if d["id"].startswith("pdf-")]
    pdf_version = (old or {}).get("version", {}).get("pdf")
    if guide:
        chapters = guide_chapters(guide.get("body") or "")
        missing = [t for t, linked in chapters if not linked]
        try:
            atts = get(f"{ZENDESK}/articles/{GUIDE_ARTICLE}/attachments.json").get(
                "article_attachments") or []
        except Exception as e:
            log.info("Couldn't list the guide's attachments: %s", e)
            atts = []
        pdf = next((x for x in atts if (x.get("file_name") or "").lower().endswith(".pdf")), None)
        if pdf and missing and pdf.get("updated_at") != pdf_version:
            try:
                pages = read_pdf(get(pdf["content_url"], timeout=120, as_json=False))
                if pages:
                    found = pdf_chapters(pages, set(missing), {t for t, _ in chapters})
                    pdf_docs = [{"id": "pdf-" + _slug(t), "title": t, "url": guide.get("html_url") or "",
                                 "updated_at": pdf.get("updated_at") or "", "sections": s}
                                for t, s in found.items() if s]
                    pdf_version = pdf.get("updated_at")
            except Exception as e:
                log.info("Couldn't read the guide PDF: %s", e)
        linked_titles = {t.lower() for t, linked in chapters if linked}
        pdf_docs = [d for d in pdf_docs if d["title"].lower() not in linked_titles]
    version["pdf"] = pdf_version
    return {"source": "pureplay", "version": version, "docs": docs + pdf_docs}


def guide_chapters(body):
    """[(title, has_its_own_article)] from the guide article's list of chapters."""
    out = []
    for m in re.finditer(r"<li[^>]*>(.*?)</li>", body, re.S):
        inner = m.group(1)
        title = _clean(html.unescape(re.sub(r"<[^>]+>", " ", inner)))
        if title:
            out.append((title, "<a " in inner))
    return out


def _slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.title, self._in_title = [], "", False

    def handle_starttag(self, tag, attrs):
        if tag == "a" and dict(attrs).get("href"):
            self.links.append(dict(attrs)["href"])
        self._in_title = tag == "title"

    def handle_data(self, data):
        if self._in_title:
            self.title += data

    def handle_endtag(self, tag):
        self._in_title = False


def _main_html(page):
    """The article part of a docs page (VitePress keeps it in .vp-doc, others in <main>)."""
    for pat in (r'<div[^>]*class="[^"]*vp-doc[^"]*"[^>]*>(.*)</main>', r"<main[^>]*>(.*)</main>",
                r"<article[^>]*>(.*)</article>", r"<body[^>]*>(.*)</body>"):
        m = re.search(pat, page, re.S | re.I)
        if m:
            return m.group(1)
    return page


def fetch_site(base, start, prefixes, max_pages=SPECTRUM_MAX_PAGES, get=http_get, source="spectrum"):
    """A small static docs site: follow links under the given path prefixes."""
    todo, seen, docs = list(start), set(), []
    while todo and len(seen) < max_pages:
        path = todo.pop(0).split("#")[0]
        if path in seen:
            continue
        seen.add(path)
        try:
            page = get(base + path, as_json=False).decode("utf-8", "replace")
        except Exception as e:
            log.info("Couldn't get %s%s: %s", base, path, e)
            continue
        lp = _Links()
        lp.feed(page)
        for href in lp.links:
            href = urllib.parse.urljoin(path, href).split("#")[0]
            if href.startswith(tuple(prefixes)) and href not in seen and href not in todo:
                todo.append(href)
        title = _clean(html.unescape(lp.title.split("|")[0]))
        secs = sections_from_html(_main_html(page), title)
        if secs:
            docs.append({"id": source + ":" + path, "title": title, "url": base + path,
                         "updated_at": hashlib.sha1(json.dumps(secs).encode()).hexdigest()[:12],
                         "sections": secs})
    if not docs:
        raise IOError(f"nothing could be read from {base}")
    return {"source": source, "version": {d["id"]: d["updated_at"] for d in docs}, "docs": docs}


def fetch_spectrum(old=None, get=http_get):
    return fetch_site(SPECTRUM, SPECTRUM_START, ["/guide/"], get=get)


def tiger_help(base_dir):
    """Tiger's own help, from docs/REFERENCE.md (always current with the installed Tiger)."""
    path = os.path.join(base_dir, "docs", "REFERENCE.md")
    try:
        with open(path, encoding="utf-8") as f:
            md = f.read()
    except OSError:
        return None
    return {"source": "tiger", "version": {}, "docs": [
        {"id": "tiger-reference", "title": "Tiger", "url": "", "updated_at": "",
         "sections": sections_from_markdown(md)}]}


# ---------------------------------------------------------------------------
# Search (BM25)
# ---------------------------------------------------------------------------
STOP = set("""a an the and or but if of to in on at for from by with about into over under is are
was were be been being do does did doing done how what which who whom whose why when where
can could would should will shall may might must i me my mine you your yours we us our they them
their it its this that these those there here then than so as not no yes just also too very
please tell show explain know want need get got make let lets i'm im i'd id i've ive don't dont
tiger pureplay hey ok okay up any some way thing things change set use find work""".split())

SYNONYMS = {"tees": "tee", "teebox": "tee", "box": "tee", "rangefinder": "distance",
            "yardage": "distance", "mulligans": "mulligan", "putts": "putt", "putting": "putt",
            "monitor": "monitor", "lm": "monitor", "hotkey": "shortcut", "hotkeys": "shortcut",
            "key": "shortcut", "keys": "shortcut", "keyboard": "shortcut", "stimp": "stimp",
            "greens": "green", "colour": "color", "colours": "color", "favourite": "favorite",
            "favourites": "favorite", "cancelling": "cancel", "canceling": "cancel",
            "multiplayer": "party", "friends": "friend", "wifi": "wi-fi", "pc": "computer",
            "graphics": "graphic", "gpu": "graphic", "fps": "fps"}


def stem(w):
    w = SYNONYMS.get(w, w)
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if len(w) > len(suf) + 2 and w.endswith(suf) and not w.endswith("ss"):
            return SYNONYMS.get(w[: -len(suf)] + rep, w[: -len(suf)] + rep)
    return w


def tokens(text):
    out = []
    for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", text.lower().replace("'", "").replace("\u2019", "")):
        if w in STOP:
            continue
        w = stem(w)
        if w not in STOP:                         # "whats" stems to "what"
            out.append(w)
    return out


class Index:
    """BM25 over every section of every manual."""

    K1, B = 1.4, 0.7

    def __init__(self, manuals):
        self.items = []
        for m in manuals:
            for d in m.get("docs", []):
                for s in d.get("sections", []):
                    self.items.append({"source": m["source"], "doc": d["title"], "url": d.get("url", ""),
                                       **s})
        self.tfs, self.lens, df = [], [], {}
        for it in self.items:
            head = f"{it['doc']} {it['heading']}"
            toks = tokens(head) * 3 + tokens(it["text"] + " " + " ".join(it["steps"]))
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            self.tfs.append(tf)
            self.lens.append(len(toks))
            for t in tf:
                df[t] = df.get(t, 0) + 1
        n = max(1, len(self.items))
        self.avg = sum(self.lens) / n if self.lens else 1
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, question, k=5, sources=None):
        q = list(dict.fromkeys(tokens(question)))
        how = bool(re.match(r"\s*(how|where|walk me|steps)", question.lower()))
        if not q:
            return []
        scored = []
        for i, tf in enumerate(self.tfs):
            if sources and self.items[i]["source"] not in sources:
                continue
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (self.K1 + 1) / (
                        f + self.K1 * (1 - self.B + self.B * self.lens[i] / self.avg))
            if s > 0:
                if how and self.items[i]["steps"]:
                    s *= 1.3                  # "how do I..." wants steps
                scored.append((s, i))
        scored.sort(reverse=True)
        # coverage: how many of the question's words a section has (used to judge "no match")
        out = []
        for s, i in scored[:k]:
            it = dict(self.items[i])
            it["score"] = round(s, 3)
            it["coverage"] = sum(1 for t in q if t in self.tfs[i]) / len(q)
            out.append(it)
        return out

    def __len__(self):
        return len(self.items)


# ---------------------------------------------------------------------------
# Spoken answers without AI
# ---------------------------------------------------------------------------
def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])", text) if s.strip()]


def speakable(text):
    """Things that read badly aloud."""
    text = re.sub(r"https?://\S+", "the link on screen", text)
    text = text.replace("→", ", then").replace(" · ", ". ").replace("&", "and")
    text = re.sub(r"\(see [^)]*\)", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def limit_words(parts, max_words):
    out, n = [], 0
    for p in parts:
        w = len(p.split())
        if out and n + w > max_words:
            break
        out.append(p)
        n += w
    return out


MAX_SPOKEN_STEPS = 3


def short_answer(hit, question="", max_words=40):
    """(what to say, how many steps or sentences were left out)."""
    steps = hit.get("steps") or []
    if hit.get("source") == "tiger" and hit.get("row"):
        name, _, phrases = hit["text"].partition(":")
        ph = [p.strip() for p in re.split(r"\s*[·.]\s+", phrases) if p.strip()][:2]
        return speakable(f"{name.strip()}: say Tiger, " + ", or Tiger, ".join(ph) + "."), 0
    if steps:
        intro = [x for x in sentences(hit.get("intro") or "")[-1:] if len(x.split()) <= 20]
        budget = max_words - sum(len(x.split()) for x in intro)
        said = limit_words([f"{x.rstrip('.')}." for x in steps[:MAX_SPOKEN_STEPS]], budget) or [steps[0]]
        if len(steps) > 1:
            said = [f"Step {i + 1}: {x}" for i, x in enumerate(said)]
        return speakable(" ".join(intro + said)), len(steps) - len(said)
    sents = sentences(hit.get("text") or "")
    start = 0
    q = set(tokens(question))
    if q and len(sents) > 2:
        scores = [len(q & set(tokens(x))) for x in sents]
        if max(scores) > 0:
            start = scores.index(max(scores))
    said = limit_words(sents[start:], max_words)
    return speakable(" ".join(said)), max(0, len(sents) - len(said))


def full_text(hits):
    """The full steps for the screen: [{title, heading, text, steps, url}]."""
    return [{"title": h["doc"], "heading": h.get("heading", ""), "text": h.get("text", ""),
             "steps": h.get("steps") or [], "url": h.get("url", ""),
             "source": SOURCES.get(h["source"], {}).get("label", h["source"])} for h in hits]


def good_enough(hits):
    """Is the best section really about the question?"""
    if not hits:
        return False
    h = hits[0]
    return h["coverage"] >= 0.6 or (h["score"] >= 8 and h["coverage"] >= 0.5)


# ---------------------------------------------------------------------------
# What's new
# ---------------------------------------------------------------------------
def diff(old, new):
    """[{kind: new|changed|removed, title, headings, text}] between two copies of a source."""
    if not old:
        return []
    od = {d["id"]: d for d in old.get("docs", [])}
    nd = {d["id"]: d for d in new.get("docs", [])}
    out = []
    for key, d in nd.items():
        o = od.get(key)
        if o is None:
            out.append({"kind": "new", "title": d["title"], "headings": [],
                        "text": " ".join(s["text"] for s in d["sections"])[:1500]})
            continue
        if o.get("updated_at") == d.get("updated_at") and o.get("sections") == d.get("sections"):
            continue
        before = {json.dumps(s, sort_keys=True) for s in o.get("sections", [])}
        changed = [s for s in d.get("sections", []) if json.dumps(s, sort_keys=True) not in before]
        if not changed and o.get("sections") == d.get("sections"):
            continue
        out.append({"kind": "changed", "title": d["title"],
                    "headings": [s["heading"] for s in changed if s["heading"]][:8],
                    "text": " ".join(f"{s['heading']}: {s['text']} {' '.join(s['steps'])}"
                                     for s in changed)[:1500]})
    for key, o in od.items():
        if key not in nd:
            out.append({"kind": "removed", "title": o["title"], "headings": [], "text": ""})
    return out


def describe_changes(entry, max_items=4):
    """Spoken summary of one whats_new entry, without AI."""
    items = entry.get("changes") or []
    if not items:
        return ""
    src = SOURCES.get(entry.get("source"), {}).get("short", "the manual")
    when = _spoken_date(entry.get("date"))
    parts = []
    for it in items[:max_items]:
        if it["kind"] == "new":
            parts.append(f"a new article, {it['title']}")
        elif it["kind"] == "removed":
            parts.append(f"{it['title']} was removed")
        else:
            hs = [h.split(" - ")[-1] for h in it["headings"][:2]]
            parts.append(f"{it['title']}" + (f", in {' and '.join(hs)}" if hs else "") + " was updated")
    more = len(items) - len(parts)
    text = f"{src[0].upper() + src[1:]} changed {when}: " + "; ".join(parts)
    if more > 0:
        text += f"; and {more} more"
    return text + "."


def _spoken_date(iso):
    try:
        d = datetime.strptime(iso[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return "recently"
    today = datetime.now().date()
    if d.date() == today:
        return "today"
    if (today - d.date()).days == 1:
        return "yesterday"
    return "on " + d.strftime("%B ") + str(d.day)


RELEASE_TITLE = re.compile(r"release notes?|patch notes?|what'?s new|change ?log|\bversion \d|"
                           r"\bupdate \d|\brelease \d|\bv\d+\.\d", re.I)


def release_docs(manual):
    """Release-notes articles, newest first."""
    docs = [d for d in (manual or {}).get("docs", []) if RELEASE_TITLE.search(d.get("title", ""))]
    return sorted(docs, key=lambda d: d.get("updated_at", ""), reverse=True)


def recent_docs(manual, days=14, limit=5):
    """Help articles changed in the last `days` days, newest first (from Pureplay's own dates)."""
    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
    out = []
    for d in (manual or {}).get("docs", []):
        if not d.get("id", "").startswith("zd-"):
            continue
        try:
            t = datetime.strptime(d.get("updated_at", "")[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if t >= cutoff:
            out.append(d)
    out.sort(key=lambda d: d["updated_at"], reverse=True)
    return out[:limit]


def describe_recent(docs):
    if not docs:
        return ""
    parts = [f"{d['title']}, {_spoken_date(d['updated_at'])}" for d in docs]
    return ("Pureplay doesn't post release notes in its help center, but these guide articles were "
            "updated recently: " + "; ".join(parts) + ".")


def _discord_to_markdown(text):
    """Discord posts use markdown already; tidy the bits that read badly (emoji codes, mentions,
    "-#" small text, bullets written as "•")."""
    out = []
    for ln in text.splitlines():
        ln = re.sub(r"<a?:\w+:\d+>|:[a-z0-9_+-]+:|<[@#&!]+\d+>|@everyone|@here", "", ln)
        ln = re.sub(r"^\s*-#\s*", "", ln)
        ln = re.sub(r"^(\s*)[•▪◦●]\s*", r"\1- ", ln)
        ln = ln.replace("__", "").replace("~~", "")
        out.append(ln.rstrip())
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Hotkey check: does the guide still list the keys Tiger presses?
# ---------------------------------------------------------------------------
HOTKEY_LABELS = {
    "keyboard_overlay": "keyboard overlay", "green_grid": "map green grid", "heat_map": "map heat map",
    "scorecard": "score card", "ball_trails": "toggle ball trails", "hud": "toggle hud",
    "weather": "toggle weather settings", "aim_point": "aim point", "fly_to_ball": "camera fly to ball",
    "flyover": "camera flyover", "fly_to_aim_point": "fly to aim point",
    "first_person": "toggle first person", "aim_reset": "aim reset", "mute": "mute all",
    "switch_hands": "player switch hand", "fps": "toggle fps", "fullscreen": "toggle fullscreen",
    "fast_forward": "ball fast forward", "club_down": "club select down", "club_up": "club select up",
    "tee_left": "club tee left", "tee_right": "club tee right", "mulligan": "player mulligan",
    "skip_player": "player skip", "putter": "select putter"}

_KEY_WORDS = {"space bar": "space", "spacebar": "space", "num minus": "num_minus",
              "numpad minus": "num_minus", "escape": "esc"}


def _norm_key(k):
    k = k.strip().lower()
    k = _KEY_WORDS.get(k, k)
    return k.replace(" + ", "+").replace(" ", "_")


def guide_hotkeys(pureplay):
    """{label: key} from the "Keyboard shortcuts" article."""
    out = {}
    for d in (pureplay or {}).get("docs", []):
        if "keyboard shortcut" not in d["title"].lower():
            continue
        for s in d["sections"]:
            for item in sentences(s["text"]) + s["steps"]:
                m = re.match(r"^([^:]{1,20}):\s*([^.]+)", item)
                if m:
                    out[m.group(2).strip().lower()] = _norm_key(m.group(1))
    return out


def hotkey_changes(pureplay, hotkeys):
    """[(tiger name, label, Tiger's key, the guide's key)] where they differ."""
    listed = guide_hotkeys(pureplay)
    if not listed:
        return []
    out = []
    for name, label in HOTKEY_LABELS.items():
        mine = (hotkeys or {}).get(name)
        theirs = listed.get(label)
        if mine and theirs and _norm_key(mine) != theirs:
            out.append((name, label, mine, theirs))
    return out


# ---------------------------------------------------------------------------
# The store: load, update, search
# ---------------------------------------------------------------------------
def release_doc(title, text, date, doc_id=None, url=""):
    """One Discord release post as a manual doc."""
    md = _discord_to_markdown(text)
    h1 = re.search(r"^#\s+(.+)$", md, re.M)
    if not (title or "").strip() and h1 and _md_inline(h1.group(1)):
        title = _md_inline(h1.group(1))
    if not (title or "").strip():
        d = datetime.strptime(date[:10], "%Y-%m-%d")
        title = f"Pureplay release notes, {d.strftime('%B')} {d.day}"
    secs = sections_from_markdown(md)
    if not secs:
        secs = [{"heading": "", "text": _clean(text), "steps": []}]
    return {"id": doc_id or "rel-" + hashlib.sha1((title + text).encode()).hexdigest()[:10],
            "title": title, "url": url, "updated_at": date, "sections": secs}


def fetch_releases(old=None, get=http_get):
    """Release notes the GitHub Action copied from Discord, plus the ones pasted by hand
    (kept as they are). A missing feed (nobody has set the Action up) is not an error."""
    old = old or {"source": RELEASES, "version": {}, "docs": []}
    try:
        feed = get(RELEASE_FEED)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return dict(old)                  # no feed (yet): keep what we have
    keep = [d for d in old.get("docs", []) if not d["id"].startswith("dc-")]
    docs = []
    for p in feed.get("posts", [])[:30]:
        if (p.get("text") or "").strip():
            docs.append(release_doc(p.get("title", ""), p["text"], p.get("date") or now_iso(),
                                    doc_id="dc-" + str(p.get("id", "")), url=p.get("url", "")))
    fed = {json.dumps(d["sections"], sort_keys=True) for d in docs}
    keep = [d for d in keep if json.dumps(d["sections"], sort_keys=True) not in fed]  # pasted twice
    return {"source": RELEASES, "version": {"feed": feed.get("updated_at", "")}, "docs": keep + docs}


FETCHERS = {"pureplay": fetch_pureplay, "spectrum": fetch_spectrum, "releases": fetch_releases}


class Manuals:
    def __init__(self, base_dir, enabled=None, fetchers=None):
        self.base_dir = base_dir
        self.enabled = set(enabled if enabled is not None else
                           [k for k, v in SOURCES.items() if v["default"]])
        self.fetchers = dict(fetchers or FETCHERS)
        self.lock = threading.Lock()
        self.data = {}                    # source -> manual dict
        self.index = Index([])
        self.updating = False
        self.last_error = {}
        self.load()

    # files
    def _path(self, source):
        return os.path.join(self.base_dir, MANUALS_DIR, f"{source}.json")

    def _shipped(self, source):
        return os.path.join(self.base_dir, SHIPPED_DIR, f"{source}.json")

    @staticmethod
    def _read(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _write(self, name, obj):
        d = os.path.join(self.base_dir, MANUALS_DIR)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(d, name))

    def load(self):
        data = {}
        for src in SOURCES:
            if src == "tiger":
                m = tiger_help(self.base_dir)
            else:
                m = self._read(self._path(src)) or self._read(self._shipped(src))
            if m:
                data[src] = m
        with self.lock:
            self.data = data
            self._reindex()

    # release notes pasted in Tiger Settings (Pureplay posts them only on Discord)
    def releases_mtime(self):
        try:
            return os.path.getmtime(self._path(RELEASES))
        except OSError:
            return None

    def reload_if_changed(self):
        """Tiger Settings added or removed release notes: pick them up."""
        mt = self.releases_mtime()
        if mt != getattr(self, "_rel_mtime", None):
            self._rel_mtime = mt
            m = self._read(self._path(RELEASES))
            with self.lock:
                if m:
                    self.data[RELEASES] = m
                else:
                    self.data.pop(RELEASES, None)
                self._reindex()
            return True
        return False

    def releases(self):
        """Pasted release notes, newest first."""
        m = self.data.get(RELEASES) or self._read(self._path(RELEASES)) or {}
        return sorted(m.get("docs", []), key=lambda d: d.get("updated_at", ""), reverse=True)

    def add_release(self, title, text, date=None):
        text = (text or "").strip()
        if not text:
            raise ValueError("Paste the release notes first.")
        doc = release_doc(title, text, date or now_iso())
        m = self._read(self._path(RELEASES)) or {"source": RELEASES, "version": {}, "docs": []}
        m["docs"] = [d for d in m["docs"] if d["id"] != doc["id"]] + [doc]
        m["checked_at"] = m["changed_at"] = now_iso()
        self._write(f"{RELEASES}.json", m)
        self.reload_if_changed()
        return doc

    def remove_release(self, doc_id):
        m = self._read(self._path(RELEASES)) or {"source": RELEASES, "version": {}, "docs": []}
        m["docs"] = [d for d in m["docs"] if d["id"] != doc_id]
        self._write(f"{RELEASES}.json", m)
        self.reload_if_changed()

    def _reindex(self):
        self.index = Index([m for s, m in self.data.items() if s in self.enabled])

    def set_enabled(self, enabled):
        with self.lock:
            self.enabled = set(enabled)
            self._reindex()

    # status
    def info(self, source):
        m = self.data.get(source) or {}
        return {"checked_at": m.get("checked_at", ""), "changed_at": m.get("changed_at", ""),
                "docs": len(m.get("docs", [])),
                "sections": sum(len(d["sections"]) for d in m.get("docs", [])),
                "downloaded": os.path.exists(self._path(source)),
                "error": self.last_error.get(source, "")}

    def due(self, source):
        m = self.data.get(source)
        if not m or not os.path.exists(self._path(source)):
            return True
        try:
            t = datetime.strptime(m.get("checked_at", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        return (datetime.now(timezone.utc) - t).total_seconds() >= UPDATE_EVERY.get(source, UPDATE_EVERY_S)

    # updating
    def update(self, source, force=False):
        """Check one source; returns its list of changes ([] if none). Keeps the last good
        copy if anything goes wrong."""
        if source not in self.fetchers or (not force and not self.due(source)):
            return []
        old = self.data.get(source)
        try:
            new = self.fetchers[source](old)
        except Exception as e:
            self.last_error[source] = str(e)
            log.info("Couldn't check %s for updates (%s); keeping the copy I have.", source, e)
            return []
        self.last_error.pop(source, None)
        new["checked_at"] = now_iso()
        changes = diff(old, new)
        new["changed_at"] = now_iso() if changes or not old else (old or {}).get("changed_at", "")
        self._write(f"{source}.json", new)
        if changes:
            self.add_whats_new(source, changes)
            log.info("%s changed: %s", source, "; ".join(f"{c['kind']} {c['title']}" for c in changes))
        with self.lock:
            self.data[source] = new
            self._reindex()
        return changes

    def update_all(self, force=False):
        """{source: changes} for the enabled sources that changed."""
        self.updating = True
        out = {}
        try:
            for src in sorted(self.enabled):
                ch = self.update(src, force)
                if ch:
                    out[src] = ch
        finally:
            self.updating = False
        return out

    def add_whats_new(self, source, changes):
        entries = self.whats_new()
        entries.insert(0, {"date": now_iso(), "source": source, "changes": changes, "heard": False})
        self._write(WHATS_NEW_FILE, entries[:20])

    def whats_new(self):
        return self._read(os.path.join(self.base_dir, MANUALS_DIR, WHATS_NEW_FILE)) or []

    def mark_heard(self):
        entries = self.whats_new()
        for e in entries:
            e["heard"] = True
        if entries:
            self._write(WHATS_NEW_FILE, entries)

    # searching
    def search(self, question, k=5):
        with self.lock:
            return self.index.search(question, k)
