#!/usr/bin/env python3
"""Polite, resumable search of Wikimedia Commons for licence-checked candidate photos.

Examples
  python -I scripts/fetch_wikimedia.py --species "Quercus alba" --max-per-feature 3 --download
  python -I scripts/fetch_wikimedia.py --from-json docs/data/species.json --ids sp001,sp002

Outputs
  data/photos/cache/                      raw Action API JSON (reruns make no network calls)
  data/photos/candidates/manifest.jsonl   one JSON object per candidate (append-only, deduped)
  data/photos/candidates/<slug>/<feature>/<pageid>.<ext>   1200px thumbnails (with --download)
  data/photos/rejected.jsonl              rejected files with reason and licence string

Licence policy: only CC0, Public Domain (incl. PD-mark), CC BY and CC BY-SA (any version).
Anything NC, ND, GFDL-only, all-rights-reserved, unknown or missing is rejected.
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PHOTOS = ROOT / "data" / "photos"
CACHE = PHOTOS / "cache"
CANDIDATES = PHOTOS / "candidates"
MANIFEST = CANDIDATES / "manifest.jsonl"
REJECTED = PHOTOS / "rejected.jsonl"

API = "https://commons.wikimedia.org/w/api.php"
UA = "DendroQuiz-prototype/0.1 (educational; contact: project maintainer)"
MIN_INTERVAL = 1.0  # seconds between requests (API and file downloads)
MAX_RETRIES = 5
TRANSIENT_API_ERRORS = {"maxlag", "cirrussearch-too-busy-error", "ratelimited", "internal_api_error_DBQueryError"}

FEATURES = ["foliage", "bark", "twig", "bud", "flower", "fruit", "form"]
ALL_FEATURES = FEATURES + ["unclassified"]
SEARCH_WORDS = {"foliage": "leaf", "bark": "bark", "twig": "twig", "bud": "bud",
                "flower": "flower", "fruit": "fruit", "form": "tree"}
# Used only to break ties between equal keyword scores (more specific first).
PRIORITY = ["flower", "fruit", "bud", "twig", "bark", "foliage", "form"]
KEYWORDS = {
    "foliage": r"\bleaf|\bleaves\b|\bfoliage\b|\bleaflets?\b",
    "bark": r"\bbarks?\b",
    "twig": r"\btwigs?\b|\bbranchlets?\b",
    "bud": r"\bbuds?\b",
    "flower": r"\bflowers?\b|\bflowering\b|\bblossoms?\b|\bblooms?\b|\bblooming\b|\binflorescences?\b|\bcatkins?\b",
    "fruit": (r"\bfruits?\b|\bfruiting\b|\bacorns?\b|\bcones?\b|\bseeds?\b|\bberry\b|"
              r"\bberries\b|\bnuts?\b|\bsamaras?\b|\bdrupes?\b"),
    "form": r"\btrees?\b|\bhabit\b|\bhabitus\b|\bshrubs?\b|\bgrowth form\b",
}
TEXT_WEIGHTS = (3, 2, 1)  # title, description, categories
UNKNOWN_AUTHORS = {"", "unknown", "anonymous", "unspecified", "?", "not specified", "n/a", "none"}
TODAY = dt.date.today().isoformat()


# ---------------------------------------------------------------- HTTP layer
class Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA})
        self.last = 0.0

    def _pace(self):
        wait = self.last + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()

    def post(self, url, form):
        return self._request("POST", url, form)

    def get(self, url):
        return self._request("GET", url, None)

    def _request(self, method, url, form):
        for attempt in range(MAX_RETRIES + 1):
            self._pace()
            try:
                r = self.s.request(method, url, data=form, timeout=60)
                if r.status_code == 200:
                    return r
                if r.status_code != 429 and r.status_code < 500:
                    raise RuntimeError(f"HTTP {r.status_code} from {url}")
                reason = f"HTTP {r.status_code}"
                ra = r.headers.get("Retry-After", "")
                delay = float(ra) if ra.isdigit() else 2 ** (attempt + 1)
            except requests.RequestException as e:
                reason = repr(e)
                delay = 2 ** (attempt + 1)
            if attempt == MAX_RETRIES:
                raise RuntimeError(f"giving up on {url}: {reason}")
            print(f"  retry {attempt + 1} after {reason}; sleeping {delay:.0f}s", file=sys.stderr)
            time.sleep(delay)


def atomic_write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def cached_api(client, params):
    """GET the Action API, caching the raw JSON response on disk."""
    full = dict(params, format="json", formatversion="2", maxlag="5")
    key = hashlib.sha1(json.dumps(sorted(full.items())).encode("utf-8")).hexdigest()
    path = CACHE / f"api_{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(MAX_RETRIES + 1):
        data = client.post(API, full).json()
        err = data.get("error")
        if err and err.get("code") in TRANSIENT_API_ERRORS:
            if attempt == MAX_RETRIES:
                raise RuntimeError(f"API still busy after retries: {err.get('code')}")
            delay = 10 * 2 ** attempt
            print(f"  API {err.get('code')}; sleeping {delay}s", file=sys.stderr)
            time.sleep(delay)
            continue
        if err:
            raise RuntimeError(f"API error: {err}")
        atomic_write_text(path, json.dumps(data, ensure_ascii=False))
        return data
    raise RuntimeError("API still lagged after retries")


# ---------------------------------------------------------------- Commons queries
def search_titles(client, species, word, pages):
    titles, cont = [], {}
    params = {"action": "query", "list": "search", "srnamespace": 6, "srlimit": 50,
              "srsearch": f'"{species}" {word}'}
    for _ in range(pages):
        data = cached_api(client, {**params, **cont})
        titles += [h["title"] for h in data.get("query", {}).get("search", [])]
        if "continue" not in data:
            break
        cont = data["continue"]
    return titles


def imageinfo(client, titles):
    """Return {title: (pageid_str, imageinfo_dict)} for the given File: titles."""
    out = {}
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        data = cached_api(client, {
            "action": "query", "prop": "imageinfo", "titles": "|".join(batch),
            "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 1200})
        for p in data.get("query", {}).get("pages", []):
            if p.get("missing") or not p.get("imageinfo"):
                continue
            out[p["title"]] = (str(p["pageid"]), p["imageinfo"][0])
    return out


# ---------------------------------------------------------------- filtering
def ext(md, key):
    raw = str((md.get(key) or {}).get("value") or "")
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", txt).strip()


def license_ok(short, url):
    """Return (True, 'ok') or (False, reason). Conservative: anything unclear is rejected."""
    s, u = short.lower().strip(), url.lower().strip()
    blob = f"{s} {u}"
    if not s and not u:
        return False, "missing"
    if re.search(r"(^|[^a-z])nc([^a-z]|$)", s) or re.search(r"-nc(?![a-z])", u):
        return False, "NC"
    if re.search(r"(^|[^a-z])nd([^a-z]|$)", s) or re.search(r"-nd(?![a-z])", u):
        return False, "ND"
    if "all rights reserved" in s or "copyright" in s:
        return False, "all-rights-reserved"
    cc0 = s.startswith("cc0") or s.startswith("cc-zero") or "publicdomain/zero/" in u
    pdm = s.startswith("public domain") or s.startswith("pd-") or s == "pd" or "publicdomain/mark/" in u
    by = re.search(r"cc[ -]by[ -]\d", s) or re.search(r"licenses/by/\d", u)
    bysa = re.search(r"cc[ -]by[ -]sa[ -]\d", s) or re.search(r"licenses/by-sa/\d", u)
    if cc0 or pdm or by or bysa:
        return True, "ok"
    if "gfdl" in blob or "free documentation" in blob:
        return False, "GFDL-only"
    return False, "unknown"


def name_match(sci, *texts):
    genus, epithet = sci.split()[:2]
    rx = re.compile(r"\b" + re.escape(genus) + r"\s+" + re.escape(epithet) + r"\b", re.I)
    return any(rx.search(t.replace("_", " ")) for t in texts if t)


def classify(title, desc, cats):
    texts = (title.replace("_", " "), desc, cats)
    scores = {}
    for f in FEATURES:
        rx = re.compile(KEYWORDS[f], re.I)
        scores[f] = sum(w for t, w in zip(texts, TEXT_WEIGHTS) if rx.search(t))
    best = max(scores.values())
    if best == 0:
        return "unclassified", 0
    for f in PRIORITY:
        if scores[f] == best:
            return f, best


def evaluate(sci, title, pageid, info):
    """Return (record, None) if accepted or (None, rejection_dict)."""
    md = info.get("extmetadata") or {}
    short = ext(md, "LicenseShortName")
    lurl = ext(md, "LicenseUrl")
    rej = {"candidate_id": pageid, "species": sci, "commons_title": title, "license_short": short}
    ok, why = license_ok(short, lurl)
    if not ok:
        return None, {**rej, "reason": f"license:{why}"}
    mime = info.get("mime")
    if mime not in ("image/jpeg", "image/png"):
        return None, {**rej, "reason": f"mime:{mime}"}
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    if w < 800 or h < 600:
        return None, {**rej, "reason": f"size:{w}x{h}"}
    desc, cats = ext(md, "ImageDescription"), ext(md, "Categories")
    artist, credit = ext(md, "Artist"), ext(md, "Credit")
    if not name_match(sci, title, desc, cats):
        return None, {**rej, "reason": "name_not_in_text"}
    feature, score = classify(title, desc, cats)
    clean_title = re.sub(r"\.(jpe?g|png)$", "", re.sub(r"^File:", "", title.replace("_", " ")), flags=re.I)
    org = None
    m = re.search(r"(?:courtesy|provided|supplied|published|with permission)\s+(?:of|by)\s+([^.;,]+)", credit, re.I)
    if m:
        org = m.group(1).strip()
    cc0_or_pd = bool(re.search(r"cc0|public domain|publicdomain/(zero|mark)|^pd-", f"{short} {lurl}", re.I))
    usable_author = bool(artist) and artist.lower() not in UNKNOWN_AUTHORS
    rec = {
        "candidate_id": pageid, "species": sci, "feature": feature,
        "commons_title": title, "title": clean_title,
        "file_url": info.get("url"),
        "thumb_url": info.get("thumburl") or info.get("url"),
        "width": w, "height": h,
        "author": artist, "credit": credit, "organization": org,
        "license_short": short, "license_url": lurl,
        "attribution_required": not cc0_or_pd,
        "source_name": "Wikimedia Commons",
        "source_url": info.get("descriptionurl")
                      or "https://commons.wikimedia.org/wiki/" + quote(title.replace(" ", "_")),
        "description": desc[:499], "date_taken": ext(md, "DateTimeOriginal"),
        "acquired": TODAY,
        "status": "unreviewed" if usable_author else "rejected_no_author",
        "_score": score,
    }
    return rec, None


# ---------------------------------------------------------------- files
def load_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path, recs):
    if not recs:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def slug(sci):
    return sci.lower().replace(" ", "_")


def thumb_path(rec):
    suffix = Path(urlparse(rec["thumb_url"]).path).suffix.lower()
    if suffix not in (".jpg", ".jpeg", ".png"):
        suffix = ".jpg"
    return CANDIDATES / slug(rec["species"]) / rec["feature"] / f"{rec['candidate_id']}{suffix}"


def download_one(client, rec, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    try:
        tmp.write_bytes(client.get(rec["thumb_url"]).content)
        with Image.open(tmp) as im:
            im.verify()
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


# ---------------------------------------------------------------- per species
def process_species(client, sci, pages):
    titles, seen = [], set()
    for f in FEATURES:
        for t in search_titles(client, sci, SEARCH_WORDS[f], pages):
            if t not in seen:
                seen.add(t)
                titles.append(t)
    infos = imageinfo(client, titles)
    stats = {"species": sci, "search_unique_titles": len(titles), "imageinfo_found": len(infos),
             "rejected": {}, "accepted": {f: 0 for f in ALL_FEATURES}}
    accepted = {f: [] for f in ALL_FEATURES}
    rejections, no_author, seen_ids = [], [], set()
    for title in titles:
        if title not in infos:
            continue
        pageid, info = infos[title]
        if pageid in seen_ids:
            continue
        seen_ids.add(pageid)
        rec, rej = evaluate(sci, title, pageid, info)
        if rej:
            key = rej["reason"].split(":")[0]
            stats["rejected"][key] = stats["rejected"].get(key, 0) + 1
            rejections.append(rej)
            continue
        if rec["status"] != "unreviewed":
            stats["rejected"]["no_author"] = stats["rejected"].get("no_author", 0) + 1
            no_author.append(rec)
            continue
        accepted[rec["feature"]].append(rec)
    for f in ALL_FEATURES:
        accepted[f].sort(key=lambda r: -r["_score"])  # stable: Commons relevance within score
        stats["accepted"][f] = len(accepted[f])
    return stats, accepted, rejections, no_author


def species_from_json(path, ids):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        pairs = [(str(k), v) for k, v in data.items()]
    else:
        pairs = [(str(v.get("id", "")), v) for v in data]
    wanted = set(ids.split(",")) if ids else None
    out = []
    for sid, obj in pairs:
        if wanted and sid not in wanted:
            continue
        name = next((obj.get(k) for k in ("scientific_name", "scientificName", "latin_name",
                                          "binomial") if isinstance(obj, dict) and obj.get(k)), None)
        if not name:
            raise SystemExit(f"no scientific_name field for id {sid} in {path}")
        out.append(name)
    if wanted and len(out) < len(wanted):
        print(f"warning: only {len(out)} of {len(wanted)} requested ids found", file=sys.stderr)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--species", action="append", default=[], help="scientific name (repeatable)")
    ap.add_argument("--from-json", help="species.json with scientific_name per species")
    ap.add_argument("--ids", help="comma-separated species ids to take from --from-json")
    ap.add_argument("--max-per-feature", type=int, default=6)
    ap.add_argument("--search-pages", type=int, default=2, help="search result pages (50 each) per query")
    ap.add_argument("--download", action="store_true", help="also save 1200px thumbnails")
    args = ap.parse_args()

    species = list(args.species)
    if args.from_json:
        species += species_from_json(args.from_json, args.ids)
    elif args.ids:
        ap.error("--ids needs --from-json")
    species = list(dict.fromkeys(s.strip() for s in species if s.strip()))
    if not species:
        ap.error("no species given")
    for s in species:
        if len(s.split()) < 2:
            ap.error(f"'{s}' is not a binomial name")

    existing = {(r["candidate_id"], r["species"]): r for r in load_jsonl(MANIFEST)}
    rej_keys = {(r["candidate_id"], r["species"], r["reason"]) for r in load_jsonl(REJECTED)}
    client = Client()
    all_stats, errors = [], 0

    for sci in species:
        print(f"== {sci}", file=sys.stderr)
        try:
            stats, accepted, rejections, no_author = process_species(client, sci, args.search_pages)
        except Exception as e:  # keep going with other species
            errors += 1
            print(f"  ERROR {sci}: {e}", file=sys.stderr)
            all_stats.append({"species": sci, "error": str(e)})
            continue

        new_rej = []
        for rej in rejections:
            k = (rej["candidate_id"], rej["species"], rej["reason"])
            if k not in rej_keys:
                rej_keys.add(k)
                new_rej.append(rej)
        append_jsonl(REJECTED, new_rej)

        new_manifest, selected = [], []
        for c in no_author:  # recorded for audit only, never selected or downloaded
            key = (c["candidate_id"], sci)
            if key not in existing:
                c.pop("_score", None)
                existing[key] = c
                new_manifest.append(c)
        stats["selected"] = {}
        for feat in ALL_FEATURES:
            picked = []
            for c in accepted[feat][:args.max_per_feature]:
                key = (c["candidate_id"], sci)
                if key in existing:
                    picked.append(existing[key])
                else:
                    c.pop("_score", None)
                    existing[key] = c
                    new_manifest.append(c)
                    picked.append(c)
            stats["selected"][feat] = len(picked)
            selected += picked
        append_jsonl(MANIFEST, new_manifest)
        stats["new_manifest_rows"] = len(new_manifest)

        downloaded = 0
        if args.download:
            for rec in selected:
                path = thumb_path(rec)
                if path.exists():
                    continue
                try:
                    download_one(client, rec, path)
                    downloaded += 1
                except Exception as e:
                    errors += 1
                    print(f"  download failed {rec['candidate_id']}: {e}", file=sys.stderr)
        stats["downloaded_now"] = downloaded
        all_stats.append(stats)
        print(json.dumps(stats, ensure_ascii=False), file=sys.stderr)

    print(json.dumps(all_stats, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
