#!/usr/bin/env python3
"""Polite, resumable collection of license-clean research-grade photos from iNaturalist.

Examples
  python -I scripts/fetch_inat.py --ids sp001,sp002,sp003     # test run
  python -I scripts/fetch_inat.py                             # all species (non-'listed' first)
  python -I scripts/fetch_inat.py --report-only               # rebuild data/reports/inat_fetch.md

Outputs
  data/photos/inat/cache/                     raw API JSON (reruns make no API calls)
  data/photos/inat/images/<species_id>/<photo_id>.jpg   long edge <= 1200px, JPEG q85
  data/photos/inat/manifest_inat.jsonl        one JSON object per photo (append-only, deduped)
  data/reports/inat_fetch.md                  per-species counts, totals, species with < 5 photos

Licence policy: only cc0, cc-by, cc-by-sa. Research-grade observations only.
Max one photo per observer and 12 photos per species. No coordinates, places or user ids are stored.
Requests: max 1 per second (API and image downloads), User-Agent 'DendroQuiz-fetch/0.1 (educational)',
exponential backoff on 429/5xx.
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
import time
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SPECIES_JSON = ROOT / "docs" / "data" / "species.json"
INAT = ROOT / "data" / "photos" / "inat"
CACHE = INAT / "cache"
IMAGES = INAT / "images"
MANIFEST = INAT / "manifest_inat.jsonl"
REPORT = ROOT / "data" / "reports" / "inat_fetch.md"

API = "https://api.inaturalist.org/v1/observations"
UA = "DendroQuiz-fetch/0.1 (educational)"
MIN_INTERVAL = 1.0  # seconds between any two requests
MAX_RETRIES = 5
PER_SPECIES = 12
MAX_EDGE = 1200
ALLOWED_LICENSES = ["cc0", "cc-by", "cc-by-sa"]
LICENSES = {
    "cc0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/", False),
    "cc-by": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/", True),
    "cc-by-sa": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/", True),
}

session = requests.Session()
session.headers["User-Agent"] = UA
_last_request = [0.0]


def log(msg):
    print(msg, flush=True)


def throttle():
    wait = MIN_INTERVAL - (time.monotonic() - _last_request[0])
    if wait > 0:
        time.sleep(wait)
    _last_request[0] = time.monotonic()


def get(url, **kw):
    """GET with rate limiting and exponential backoff on 429/5xx. Returns a Response or None."""
    for attempt in range(MAX_RETRIES + 1):
        throttle()
        retry_after = 0.0
        try:
            r = session.get(url, timeout=60, **kw)
        except requests.RequestException as exc:
            problem = f"network error ({exc.__class__.__name__})"
        else:
            if r.status_code != 429 and r.status_code < 500:
                return r
            problem = f"HTTP {r.status_code}"
            try:
                retry_after = float(r.headers.get("Retry-After", 0))
            except ValueError:
                retry_after = 0.0
        if attempt == MAX_RETRIES:
            log(f"  giving up on {url}: {problem}")
            return None
        delay = max(5 * 2 ** attempt, retry_after)  # 5, 10, 20, 40, 80 s
        log(f"  {problem}; retry {attempt + 1} in {delay:.0f}s")
        time.sleep(delay)
    return None


def search(params):
    """Cached observation search. Only successful responses are cached."""
    key = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()
    path = CACHE / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())["response"]
    r = get(API, params=params, headers={"Accept": "application/json"})
    if r is None or r.status_code != 200:
        log(f"  search failed: HTTP {getattr(r, 'status_code', 'none')}")
        return None
    data = r.json()
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"params": params, "response": data}))
    tmp.replace(path)
    return data


VARIETY_MARKERS = re.compile(r"\s+(?:var\.|subsp\.|ssp\.|f\.)\s*")


def norm(name):
    """'Acer rubrum var. drummondii' and iNat's 'Acer rubrum drummondii' -> 'Acer rubrum drummondii'."""
    return " ".join(VARIETY_MARKERS.sub(" ", name).split())


def base_name(name):
    """'Acer rubrum var. drummondii' -> 'Acer rubrum'."""
    return re.split(r"\s+(?:var\.|subsp\.|ssp\.|f\.)\s*", name)[0].strip()


def query_names(sp):
    """Names to try in order. Genus for genus-level; for varieties the base binomial, then the full name."""
    if sp["genus_level"]:
        return [sp["genus"]]
    full = sp["scientific_name"]
    base = base_name(full)
    names = [base] if base == full else [base, full]
    names += [n for n in sp.get("manual_syn", []) if n not in names]
    return names


def taxon_matches(obs_name, sp):
    """Exact taxon match only (the API's taxon_name filter also returns related taxa)."""
    if sp["genus_level"]:
        return obs_name.split()[0] == sp["genus"]
    return norm(obs_name) in {norm(sp["scientific_name"])} | {norm(n) for n in sp.get("manual_syn", [])}


def fetch_observations(sp):
    """Return (query_name, response_data, picks) for the first name that yields at least one pick."""
    last = (None, None, [])
    pooled = []
    for name in query_names(sp):
        params = {
            "taxon_name": name,
            "quality_grade": "research",
            "photos": "true",
            "photo_license": ",".join(ALLOWED_LICENSES),
            "order_by": "votes",
            "per_page": 60,
        }
        data = search(params)
        if data is None:
            return name, None, []
        picks = select(sp, data)
        last = (name, data, picks)
        if sp.get("manual_syn"):  # query every accepted name and pool the results
            pooled.extend(data.get("results", []))
            continue
        if picks:
            return last
    if sp.get("manual_syn"):
        data = {"results": pooled}
        return sp["scientific_name"], data, select(sp, data)
    return last


def select(sp, data):
    """Pick at most one allowed photo per observer, up to PER_SPECIES, from matching research-grade obs."""
    picks, seen_observers = [], set()
    for obs in data.get("results", []):
        taxon_name = (obs.get("taxon") or {}).get("name", "")
        if not taxon_name or not taxon_matches(taxon_name, sp):
            continue
        if obs.get("quality_grade") != "research":
            continue
        user = obs.get("user") or {}
        observer = str(user.get("login") or user.get("id") or "")
        if not observer or observer in seen_observers:
            continue
        photo = next((p for p in obs.get("photos", [])
                      if p.get("license_code") in LICENSES and p.get("url")), None)
        if photo is None:
            continue
        seen_observers.add(observer)
        picks.append((obs, photo))
        if len(picks) >= PER_SPECIES:
            break
    return picks


def large_urls(url):
    """Preferred 'large' variant, then 'medium' as fallback."""
    large = re.sub(r"/(square|medium|small|thumb)\.", "/large.", url)
    medium = re.sub(r"/(square|small|thumb)\.", "/medium.", url)
    out = []
    for u in (large, medium):
        if u not in out:
            out.append(u)
    return out


def download_image(photo):
    """Return (url_used, bytes) or (None, None)."""
    for url in large_urls(photo["url"]):
        r = get(url)
        if r is not None and r.status_code == 200 and r.content:
            return url, r.content
        log(f"  {url} unavailable, trying fallback")
    return None, None


def clean_text(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:300]


def author_name(attribution, user):
    m = re.match(r"^\(c\)\s+(.+?),\s+(?:some|no|all) rights reserved", attribution or "")
    if m:
        return m.group(1).strip()
    return (user.get("name") or user.get("login") or "").strip()


def load_manifest():
    if not MANIFEST.exists():
        return {}
    rows = {}
    for line in MANIFEST.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["candidate_id"]] = row
    return rows


def append_manifest(row):
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    with MANIFEST.open("a") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def process_species(sp, known, today):
    name, data, picks = fetch_observations(sp)
    if data is None:
        log(f"{sp['id']} {sp['scientific_name']}: search failed, skipped")
        return 0
    added = 0
    for obs, photo in picks:
        pid = str(photo["id"])
        cid = f"inat-{pid}"
        if cid in known:
            continue  # already in manifest (resume) or same photo already under another species
        code = photo["license_code"]
        license_short, license_url, attribution_required = LICENSES[code]
        out = IMAGES / sp["id"] / f"{pid}.jpg"
        if out.exists():
            # image on disk but manifest missing: rebuild dimensions from file, fetch no more
            with Image.open(out) as im:
                width, height = im.size
            used_url = None
        else:
            used_url, content = download_image(photo)
            if content is None:
                log(f"  photo {pid}: download failed, will retry on next run")
                continue
            im = Image.open(BytesIO(content))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp")
            im.save(tmp, "JPEG", quality=85)
            tmp.replace(out)
            width, height = im.size
        attribution = photo.get("attribution") or ""
        user = obs.get("user") or {}
        row = {
            "candidate_id": cid,
            "species": sp["scientific_name"],
            "species_id": sp["id"],
            "feature": "unclassified",
            "commons_title": None,
            "title": f"{sp['scientific_name']} observation",
            "file_url": used_url or large_urls(photo["url"])[0],
            "thumb_url": photo["url"],
            "width": width,
            "height": height,
            "author": author_name(attribution, user),
            "credit": attribution,
            "organization": "",
            "license_short": license_short,
            "license_url": license_url,
            "attribution_required": attribution_required,
            "source_name": "iNaturalist",
            "source_url": f"https://www.inaturalist.org/photos/{pid}",
            "description": clean_text(obs.get("description")),
            "date_taken": obs.get("observed_on") or "",
            "acquired": today,
            "status": "unreviewed",
            "local_path": out.relative_to(ROOT).as_posix(),
        }
        append_manifest(row)
        known[cid] = row
        added += 1
    log(f"{sp['id']} {sp['scientific_name']}: query '{name}', {len(data.get('results', []))} obs, "
        f"{len(picks)} picks, {added} new")
    return added


def build_report(species):
    rows = list(load_manifest().values())
    counts = {}
    for r in rows:
        counts[r["species_id"]] = counts.get(r["species_id"], 0) + 1
    total_bytes = 0
    lines = []
    for sp in species:
        sdir = IMAGES / sp["id"]
        size = sum(f.stat().st_size for f in sdir.glob("*.jpg")) if sdir.exists() else 0
        total_bytes += size
        lines.append((sp, counts.get(sp["id"], 0), size))
    total_images = sum(c for _, c, _ in lines)
    under5 = [(sp, c) for sp, c, _ in lines if c < 5]
    lic = {}
    for r in rows:
        lic[r["license_short"]] = lic.get(r["license_short"], 0) + 1
    today = dt.date.today().isoformat()
    out = [
        "# iNaturalist fetch report",
        "",
        f"Generated {today} by `scripts/fetch_inat.py`. Research-grade observations, licences CC0, CC BY, CC BY-SA only.",
        "",
        f"- Species in docs/data/species.json: {len(species)} ({sum(1 for s in species if s['in_course'] != 'listed')} non-'listed' processed first)",
        f"- Species with at least one photo: {sum(1 for _, c, _ in lines if c)}",
        f"- Total images: {total_images}",
        f"- Total image disk size: {total_bytes / 1_048_576:.1f} MB ({total_bytes:,} bytes)",
        f"- Licences: " + ", ".join(f"{k}: {v}" for k, v in sorted(lic.items())),
        f"- Species with fewer than 5 photos: {len(under5)}",
        "",
        "## Species with fewer than 5 photos",
        "",
    ]
    if under5:
        out += ["| id | species | in_course | photos |", "|---|---|---|---|"]
        out += [f"| {sp['id']} | {sp['scientific_name']} | {sp['in_course']} | {c} |" for sp, c in under5]
    else:
        out.append("None.")
    out += ["", "## Per-species counts", "", "| id | species | in_course | photos | disk KB |", "|---|---|---|---|---|"]
    out += [f"| {sp['id']} | {sp['scientific_name']} | {sp['in_course']} | {c} | {size // 1024} |"
            for sp, c, size in lines]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(out) + "\n")
    log(f"report written: {REPORT}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ids", help="comma-separated species ids, e.g. sp001,sp002")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    species = json.loads(SPECIES_JSON.read_text())
    _man = json.loads((ROOT / "data" / "species" / "manual_synonyms.json").read_text())
    for _s in species:
        _s["manual_syn"] = _man.get(_s["scientific_name"], [])
    if args.report_only:
        build_report(species)
        return 0
    if args.ids:
        wanted = set(args.ids.split(","))
        todo = [s for s in species if s["id"] in wanted]
    else:
        todo = list(species)
    # Course species (in_course != 'listed') first; stable order otherwise.
    todo.sort(key=lambda s: s["in_course"] == "listed")

    known = load_manifest()
    today = dt.date.today().isoformat()
    log(f"processing {len(todo)} species; {len(known)} photos already in manifest")
    for i, sp in enumerate(todo, 1):
        log(f"[{i}/{len(todo)}]")
        try:
            process_species(sp, known, today)
        except Exception as exc:  # keep going; the run is resumable
            log(f"{sp['id']} {sp['scientific_name']}: error {exc!r}, skipped")
    if not args.ids:
        build_report(species)
    return 0


if __name__ == "__main__":
    sys.exit(main())
