#!/usr/bin/env python3
"""Read-only licence-clean photo coverage audit. Counts only, downloads no images.

For every species in site/data/species.json:
  * iNaturalist observations count (research grade, CC0/CC BY/CC BY-SA photos),
    via /v1/observations with per_page=0 and total_results.
  * Wikimedia Commons search hits (NOT licence-filtered) via list=search, srnamespace=6.

Resumable: raw API responses are cached in data/photos/audit_cache/ (reruns make
no network call for cached queries) and each species row is appended to
data/reports/source_coverage.csv as it completes; finished species are skipped.

Usage
  /private/tmp/claude-503/s/458414975817/scratchpad/v/bin/python -I scripts/audit_sources.py
"""
import csv
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
SPECIES = ROOT / "site" / "data" / "species.json"
CACHE = ROOT / "data" / "photos" / "audit_cache"
REPORTS = ROOT / "data" / "reports"
OUT_CSV = REPORTS / "source_coverage.csv"

UA = "DendroQuiz-audit/0.1 (educational)"
INAT_URL = "https://api.inaturalist.org/v1/observations"
COMMONS_URL = "https://commons.wikimedia.org/w/api.php"
MIN_INTERVAL = 1.0  # seconds between requests, per host family

FIELDS = [
    "species_id", "scientific_name", "in_course", "inat_taxon_used",
    "inat_cc_research", "commons_query", "commons_search_hits", "bioimages",
]

_last_call = 0.0
session = requests.Session()
session.headers.update({"User-Agent": UA})


def throttle():
    global _last_call
    wait = MIN_INTERVAL - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()


def cache_path(url, params):
    key = url + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    return CACHE / (hashlib.sha1(key.encode()).hexdigest() + ".json")


def get_json(url, params):
    """Cached GET. Only successful responses are cached. Backs off on 429."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = cache_path(url, params)
    if cp.exists():
        return json.loads(cp.read_text())
    delay = 30.0
    for attempt in range(6):
        throttle()
        r = session.get(url, params=params, timeout=60)
        if r.status_code == 429:
            retry = r.headers.get("Retry-After")
            wait = float(retry) if retry and retry.replace(".", "").isdigit() else delay
            print(f"  429 from {url}; sleeping {wait:.0f}s (attempt {attempt + 1})", file=sys.stderr)
            time.sleep(wait)
            delay *= 2
            continue
        r.raise_for_status()
        data = r.json()
        cp.write_text(json.dumps(data, sort_keys=True))
        return data
    raise RuntimeError(f"gave up after repeated 429 for {url}")


def taxon_names(sp):
    """Return (inat_taxon_primary, inat_taxon_fallback, commons_name)."""
    name = sp["scientific_name"].strip()
    if sp.get("genus_level") or name.endswith(" spp."):
        genus = name.split()[0]
        return genus, None, genus
    stripped = re.sub(r"\s+var\.\s+.*$", "", name).strip()
    stripped = re.sub(r"\s+(subsp|ssp|f)\.\s+.*$", "", stripped).strip()
    fallback = name if stripped != name else None
    return stripped, fallback, stripped


def inat_count(taxon):
    data = get_json(INAT_URL, {
        "taxon_name": taxon,
        "quality_grade": "research",
        "photos": "true",
        "photo_license": "cc0,cc-by,cc-by-sa",
        "per_page": 0,
    })
    return int(data.get("total_results", 0))


def commons_hits(query):
    data = get_json(COMMONS_URL, {
        "action": "query", "list": "search", "format": "json",
        "srnamespace": 6, "srsearch": query, "srlimit": 1, "srinfo": "totalhits",
    })
    return int(data.get("query", {}).get("searchinfo", {}).get("totalhits", 0))


BI_IMAGES_URL = "https://raw.githubusercontent.com/baskaufs/Bioimages/master/images.csv"
BI_CLEAN_TERMS = {"0", "1", "2"}  # usageTermsIndex: 0 CC0, 1 CC BY 4.0, 2 CC BY-SA 4.0 (3 BY-NC, 4 BY-NC-SA excluded)
_bi_index = None


def bioimages_index():
    """Count CC0/CC BY/CC BY-SA, unsuppressed Bioimages images per 'Genus epithet' from the
    bulk images.csv metadata (one cached download, no per-taxon queries). Title prefix match."""
    global _bi_index
    if _bi_index is not None:
        return _bi_index
    import csv
    from collections import Counter
    csv.field_size_limit(10**9)
    cp = CACHE / "bioimages" / "images.csv"
    if not cp.exists():
        cp.parent.mkdir(parents=True, exist_ok=True)
        r = session.get(BI_IMAGES_URL, timeout=300)
        r.raise_for_status()
        cp.write_bytes(r.content)
    binom, genus = Counter(), Counter()
    pat = re.compile(r"^([A-Z][a-z]+) ([a-z][a-z-]+)\b")
    with cp.open(encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f, delimiter="|"):
            if row.get("usageTermsIndex") not in BI_CLEAN_TERMS or row.get("suppress"):
                continue
            m = pat.match(row.get("dcterms_title") or "")
            if m:
                binom[f"{m.group(1)} {m.group(2)}"] += 1
                genus[m.group(1)] += 1
    _bi_index = (binom, genus)
    return _bi_index


def bioimages_count(sp, primary):
    binom, genus = bioimages_index()
    if sp.get("genus_level") or sp["scientific_name"].endswith(" spp."):
        return genus.get(primary, 0)
    return binom.get(primary, 0)


def load_done():
    if not OUT_CSV.exists():
        return {}
    with OUT_CSV.open(newline="") as f:
        return {r["species_id"]: r for r in csv.DictReader(f)}


def write_csv(rows):
    """Rewrite the whole (small) CSV atomically after every species, so a crash loses nothing."""
    tmp = OUT_CSV.with_suffix(".csv.tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(OUT_CSV)


def main():
    REPORTS.mkdir(parents=True, exist_ok=True)
    species = json.loads(SPECIES.read_text())
    done = load_done()
    out = []
    for i, sp in enumerate(species, 1):
        primary, fallback, commons_q = taxon_names(sp)
        prev = done.get(sp["id"])
        if prev and prev.get("bioimages", "") != "" and prev.get("inat_taxon_used"):
            row = prev
            row["bioimages"] = bioimages_count(sp, primary)  # local, no network
            out.append(row)
            continue
        n = inat_count(primary)
        used = primary
        if n == 0 and fallback:
            n = inat_count(fallback)
            used = fallback
        hits = commons_hits(commons_q)
        row = {
            "species_id": sp["id"],
            "scientific_name": sp["scientific_name"],
            "in_course": sp["in_course"],
            "inat_taxon_used": used,
            "inat_cc_research": n,
            "commons_query": commons_q,
            "commons_search_hits": hits,
            "bioimages": bioimages_count(sp, primary),
        }
        out.append(row)
        write_csv(out)
        print(f"[{i}/{len(species)}] {sp['id']} {sp['scientific_name']}: inat={n} commons={hits}", flush=True)
    write_csv(out)
    print(f"wrote {len(out)} rows to {OUT_CSV}", flush=True)


if __name__ == "__main__":
    main()
