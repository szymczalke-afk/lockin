"""Champion patch history from the League of Legends Wiki (wiki.leagueoflegends.com).

The wiki's text is CC BY-SA, so the UI credits it and links to the page.
Each change line is labelled buff / nerf / change / fix by a simple guess
from its wording ("increased", "reduced", cooldowns and costs flipped);
the original text is always shown next to the label.
"""
import json
import re
import time
from urllib.parse import quote

import httpx

from app.config import CACHE_DIR

API = "https://wiki.leagueoflegends.com/en-us/api.php"
PAGE = "https://wiki.leagueoflegends.com/en-us/{}/Patch_history"
UA = "Lockin/1.0 (local LoL draft helper)"
TTL = 24 * 3600
DIR = CACHE_DIR / "patches"

# lower is better for these, so "increased" is a nerf
INVERTED = ("cooldown", "cost", "mana", "energy", "cast time", "delay", "lockout", "windup", "recharge", "health cost")


def _template(inner: str) -> str:
    parts = inner.split("|")
    pos = [p for p in parts[1:] if not re.match(r"^\s*[\w ]+\s*=", p)]
    return pos[0].strip() if pos else ""


def clean(s: str) -> str:
    s = re.sub(r"<ref[^>]*/>", "", s)
    s = re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    for _ in range(10):  # innermost templates first
        s2 = re.sub(r"\{\{([^{}]*)\}\}", lambda m: _template(m.group(1)), s)
        if s2 == s:
            break
        s = s2
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)
    s = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", s)
    s = re.sub(r"\[https?://\S+\]", "", s)
    s = s.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", s).strip()


def simplify(text: str) -> str | None:
    """'Base damage increased to 50 from 40.' -> 'Base damage: 40 → 50'. None if no pattern fits."""
    t = re.sub(r"^(Undocumented|New effect|Removed|Bug Fix|Undocumented / [\w ]+):\s*", "", text.strip()).rstrip(".")
    m = re.match(r"(.+?) (?:increased|reduced|decreased|lowered|changed) to (.+?) from (.+)$", t, re.I)
    if m:
        rng = lambda v: re.sub(r"(\d[\d.]*%?) to (\d)", r"\1–\2", v)  # noqa: E731
        return f"{m.group(1)}: {rng(m.group(3))} → {rng(m.group(2))}"
    m = re.match(r"(.+?) (?:increased|reduced|decreased|lowered) (?:by|by up to) (.+)$", t, re.I)
    if m:
        return None
    return None


def classify(text: str) -> str:
    t = text.lower()
    if t.startswith(("bug fix", "undocumented / bug fix")) or "bug fix:" in t[:30]:
        return "fix"
    up = bool(re.search(r"\b(increased|now also|additionally|new effect)\b", t))
    down = bool(re.search(r"\b(reduced|decreased|lowered|removed)\b", t))
    if up == down:
        m = re.search(r"changed to (.+) from (.+)", t)
        if not m:
            return "change"
        new, old = (sum(float(x) for x in re.findall(r"\d+(?:\.\d+)?", half)) for half in m.groups())
        if new == old:
            return "change"
        up = new > old
    good = up
    if any(w in t for w in INVERTED):
        good = not good
    return "buff" if good else "nerf"


def parse(wikitext: str) -> list[dict]:
    patches, cur, topic = [], None, None
    for raw in wikitext.splitlines():
        line = raw.rstrip()
        if line.startswith(";"):
            head = clean(line[1:])
            name, _, note = head.partition(" - ")
            cur = {"patch": name.strip(), "note": note.strip(), "topics": []}
            patches.append(cur)
            topic = None
            continue
        if line.startswith("=="):
            cur = None
            continue
        if cur is None or not line.startswith("*"):
            continue
        depth = len(line) - len(line.lstrip("*"))
        text = clean(line[depth:])
        if not text:
            continue
        if depth == 1:
            topic = {"name": text, "lines": []}
            cur["topics"].append(topic)
        else:
            if topic is None:
                topic = {"name": "General", "lines": []}
                cur["topics"].append(topic)
            topic["lines"].append({"text": text, "depth": depth - 1, "kind": classify(text) if depth == 2 else "note",
                                   "simple": simplify(text) if depth == 2 else None})
    for p in patches:
        kinds = [l["kind"] for t in p["topics"] for l in t["lines"]]
        b, n = kinds.count("buff"), kinds.count("nerf")
        p["verdict"] = ("adjusted" if b and n else "buff" if b else "nerf" if n
                        else "fix" if kinds and all(k in ("fix", "note") for k in kinds) else "change")
        p["buffs"], p["nerfs"] = b, n
    return [p for p in patches if p["topics"]]


DATES = CACHE_DIR / "patch_dates.json"


def _release(wikitext: str) -> str | None:
    """'|Release = February {{NumberSup|19}}, 2026' -> '2026-02-19'."""
    from datetime import datetime
    m = re.search(r"\|\s*Release\s*=\s*(.*)", wikitext)
    if not m:
        return None
    text = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", clean(m.group(1)))
    for fmt in ("%B %d, %Y", "%B %d %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def patch_dates(names: list[str]) -> dict:
    """Release date of each patch page (V26.04 -> 2026-02-19), cached for good once known."""
    known = json.loads(DATES.read_text(encoding="utf-8")) if DATES.exists() else {}
    missing = [n for n in dict.fromkeys(names) if n not in known]
    for i in range(0, len(missing), 50):
        batch = missing[i:i + 50]
        try:
            r = httpx.get(API, params={"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                                       "titles": "|".join(batch), "format": "json", "formatversion": 2, "redirects": 1},
                          headers={"User-Agent": UA}, timeout=30).json()
        except Exception:
            break
        for page in (r.get("query") or {}).get("pages") or []:
            revs = page.get("revisions") or []
            if revs:
                known[page["title"]] = _release(revs[0]["slots"]["main"]["content"])
        for n in batch:
            known.setdefault(n, None)
    DATES.parent.mkdir(parents=True, exist_ok=True)
    DATES.write_text(json.dumps(known), encoding="utf-8")
    return known


def history(champ_id: str, name: str) -> dict:
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / f"{champ_id}.json"
    if f.exists():
        data = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - data.get("fetched", 0) < TTL and all("date" in p for p in data["patches"]) and data.get("v") == 2:
            return data
    title = f"{name}/Patch_history"
    r = httpx.get(API, params={"action": "parse", "page": title, "prop": "wikitext", "format": "json", "redirects": 1},
                  headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise LookupError(body["error"].get("info", "page not found"))
    data = {"champion": champ_id, "fetched": time.time(), "v": 2,
            "url": PAGE.format(quote(name.replace(" ", "_"))),
            "patches": parse(body["parse"]["wikitext"]["*"])}
    dates = patch_dates([p["patch"] for p in data["patches"]])
    for p in data["patches"]:
        p["date"] = dates.get(p["patch"])
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data
