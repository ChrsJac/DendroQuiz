#!/usr/bin/env python3
"""Collect license-clean candidate photos from the Vanderbilt Bioimages collection.

Run:  /private/tmp/claude-503/s/458414975817/scratchpad/v/bin/python -I scripts/fetch_bioimages.py [--no-download]

Sources
  Metadata: github.com/baskaufs/Bioimages (images.csv, stdview.xml, license.xml; pipe-delimited CSV).
            Zenodo release 11075516 (2024-04-26) carries the same metadata under CC0.
  Photos:   http://bioimages.vanderbilt.edu/gq/<folder>/g<fileName>  (~1024 px long edge; the
            site's own full-size link). Downloaded at max 1 request/second.

License test (per image, column usageTermsIndex, codes from license.xml):
  0 = CC0 1.0           -> allowed
  1 = CC BY 4.0         -> allowed
  2 = CC BY-SA, 3 = CC BY-NC, 4 = CC BY-NC-SA -> rejected
Also rejected: suppress flag set, no creator (xmpRights_Owner / photoshop_Credit / dc_rights), no page URL.

View -> feature (stdview.xml viewCategory name; subitem name checked for 'bud'):
  foliage       leaf                                   (leaf surfaces, whole leaf, leaf margin)
  bark          bark
  twig          twig, stem                             (winter twig, leaf scar, stem)
  bud           any twig subitem whose name contains 'bud' (terminal bud, leaf scar/bud close-up)
  flower        inflorescence                          (flowers, inflorescence)
  fruit         fruit, seed, cone                      (fruits, seeds, cones, nuts)
  form          whole tree, whole tree (or vine), whole plant, whole organism, whole gametophyte
  unclassified  unspecified and anything else (metadata kept in the report counts; never downloaded)

Species matching
  Taxon = title text before ' (' (e.g. "Lagotis glauca (Scrophulariaceae) - ...").
  Species-level: genus + epithet (infraspecific 'var./subsp.' dropped) matched to species.json
  scientific_name and synonyms. Hybrids 'Genus x epithet' supported.
  Genus-level species (genus_level true, e.g. 'Quercus spp.'): any image of that genus, incl.
  genus-only titles ('Quercus [unknown]'); up to 4 per feature instead of 3.

Selection (deterministic)
  Species are processed in order: non-'listed' species-level, non-'listed' genus-level, then the rest.
  Each image is used at most once across all species (keeps candidate_id unique).
  Per species: <=3 per feature (<=4 for genus-level), <=15 total; round-robin across features;
  within a feature, prefers creators not yet picked for that species, then larger originals.

Outputs
  data/photos/bioimages/images/<species_id>/bio-<slug>.jpg   1200 px max edge, JPEG q85, EXIF stripped
  data/photos/bioimages/manifest_bioimages.jsonl           same keys as data/photos/candidates/manifest.jsonl
                                                            (+ species_id, local_path)
  data/reports/bioimages_fetch.md
Resumable: existing .jpg files are not re-downloaded; metadata files are fetched only if missing.
"""
import argparse
import collections
import csv
import datetime as dt
import html
import io
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
BIO = ROOT / "data" / "photos" / "bioimages"
IMG_DIR = BIO / "images"
MANIFEST = BIO / "manifest_bioimages.jsonl"
REPORT = ROOT / "data" / "reports" / "bioimages_fetch.md"
SPECIES = ROOT / "docs" / "data" / "species.json"
REF_MANIFEST = ROOT / "data" / "photos" / "candidates" / "manifest.jsonl"

RAW = "https://raw.githubusercontent.com/baskaufs/Bioimages/master/"
META_FILES = {"images.csv": RAW + "images.csv", "stdview.xml": RAW + "stdview.xml",
              "license.xml": RAW + "license.xml"}
UA = "DendroQuiz-fetch/0.1 (educational)"
SITE = "http://bioimages.vanderbilt.edu/"

FEATURES = ["foliage", "bark", "twig", "bud", "flower", "fruit", "form"]
MAX_TOTAL = 15
MAX_PER_FEATURE = 3
MAX_PER_FEATURE_GENUS = 4
MIN_INTERVAL = 1.0
MAX_EDGE = 1200
JPEG_QUALITY = 85
COURSE_RANK = {"bold": 0, "taught": 1, "listed": 2, "extra": 3}

SESSION = requests.Session()
SESSION.headers["User-Agent"] = UA
_last_request = [0.0]


def throttle():
    wait = MIN_INTERVAL - (time.time() - _last_request[0])
    if wait > 0:
        time.sleep(wait)
    _last_request[0] = time.time()


def polite_get(url, tries=5):
    """GET with 1 req/s throttle and exponential backoff on 429/5xx/network errors."""
    err = "unknown"
    for i in range(tries):
        throttle()
        try:
            r = SESSION.get(url, timeout=90)
        except requests.RequestException as e:
            err = type(e).__name__
        else:
            if r.status_code == 200:
                return r.content, None
            err = f"http {r.status_code}"
            if r.status_code not in (429, 500, 502, 503, 504):
                return None, err
        time.sleep(min(60, 2 ** (i + 1)))
    return None, err


def ensure_metadata():
    BIO.mkdir(parents=True, exist_ok=True)
    for name, url in META_FILES.items():
        p = BIO / name
        if not p.exists() or p.stat().st_size == 0:
            content, err = polite_get(url)
            if content is None:
                sys.exit(f"could not fetch {name}: {err}")
            p.write_bytes(content)


def license_table():
    """Map usageTermsIndex -> (license_short, license_url, attribution_required)."""
    table = {}
    root = ET.parse(BIO / "license.xml").getroot()
    for cat in root.findall("category"):
        idx = cat.get("id")
        iri = (cat.findtext("IRI") or "").strip()
        m = re.search(r"creativecommons\.org/publicdomain/zero/([\d.]+)", iri)
        if m:
            v = m.group(1)
            table[idx] = (f"CC0 {v}", f"https://creativecommons.org/publicdomain/zero/{v}/", False)
            continue
        m = re.search(r"creativecommons\.org/licenses/by/([\d.]+)", iri)
        if m:
            v = m.group(1)
            table[idx] = (f"CC BY {v}", f"https://creativecommons.org/licenses/by/{v}/", True)
            continue
        table[idx] = None  # SA, NC, NC-SA, ND etc.: rejected
    return table


def stdview_map():
    """stdview id (6 digits) -> (group name, category name, subitem name)."""
    out = {}
    root = ET.parse(BIO / "stdview.xml").getroot()
    for g in root.findall("viewGroup"):
        for c in g.findall("viewCategory"):
            for s in c.findall("stdview"):
                out[s.get("id")] = (g.get("name"), c.get("name"), s.get("name"))
    return out


def feature_for(cat, sub):
    c = cat.lower()
    if c == "bark":
        return "bark"
    if c in ("twig", "stem"):
        return "bud" if "bud" in sub.lower() else "twig"
    if c == "leaf":
        return "foliage"
    if c == "inflorescence":
        return "flower"
    if c in ("fruit", "seed", "cone"):
        return "fruit"
    if c in ("whole tree (or vine)", "whole tree", "whole plant", "whole organism", "whole gametophyte"):
        return "form"
    return "unclassified"


def parse_taxon(text):
    """Return (genus, binomial-key or None). Key None means genus-level or unparseable."""
    s = text.replace("×", " x ").replace("[unknown]", " ")
    toks = [t for t in re.split(r"\s+", s.strip()) if t]
    if not toks or not re.fullmatch(r"[A-Z][a-z-]+", toks[0]):
        return None, None
    genus = toks[0]
    if len(toks) == 1 or toks[1].lower() in ("sp.", "spp.", "sp", "spp"):
        return genus, None
    if toks[1].lower() == "x" and len(toks) > 2 and re.fullmatch(r"[a-z-]+", toks[2]):
        return genus, f"{genus} x {toks[2].lower()}"
    if re.fullmatch(r"[a-z-]+", toks[1]):
        return genus, f"{genus} {toks[1].lower()}"
    return genus, None


def clean_text(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def load_records(stats):
    lic = license_table()
    sv = stdview_map()
    recs = []
    with open(BIO / "images.csv", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="|"):
            stats["rows"] += 1
            code = r["usageTermsIndex"].strip()
            stats[f"license_code_{code or 'blank'}"] += 1
            lic_info = lic.get(code)
            if lic_info is None:
                stats["rejected_license"] += 1
                continue
            if r["suppress"].strip():
                stats["rejected_suppressed"] += 1
                continue
            creator = (r["xmpRights_Owner"] or "").strip()
            if not creator:
                creator = re.sub(r"\s*https?://\S+", "", r["photoshop_Credit"] or "").strip()
            if not creator:
                creator = re.sub(r"^\(c\)\s*\d{4}\s*", "", r["dc_rights"] or "").strip()
            if not creator:
                stats["rejected_no_creator"] += 1
                continue
            page = (r["ac_attributionLinkURL"] or "").strip()
            m = re.match(r"https?://bioimages\.vanderbilt\.edu/([^/]+)/([^/]+?)\.htm", page)
            if not m or not r["fileName"].strip():
                stats["rejected_no_source"] += 1
                continue
            folder, page_stem = m.group(1), m.group(2)
            view_id = r["view"].strip().lstrip("#")
            group, cat, sub = sv.get(view_id, ("?", "unspecified", ""))
            feature = feature_for(cat, sub)
            title = clean_text(r["dcterms_title"])
            head = re.split(r" \(| - ", title, maxsplit=1)[0]
            genus, key = parse_taxon(head)
            if not genus:
                stats["rejected_no_taxon"] += 1
                continue
            caption = clean_text(r["ac_caption"]) or clean_text(r["dcterms_description"])
            loc = (r["dwc_locality"] or "").strip()
            if loc and loc in caption:
                caption = caption.replace(loc, "").strip(" ,;.-")
            try:
                px = int(float(r["exif_PixelXDimension"] or 0)) * int(float(r["exif_PixelYDimension"] or 0))
            except ValueError:
                px = 0
            slug = f"{folder}-{page_stem}"
            stats["license_ok"] += 1
            stats[f"feature_{feature}"] += 1
            recs.append({
                "cid": f"bio-{slug}",
                "folder": folder,
                "file_name": r["fileName"].strip(),
                "page_url": page,
                "title": title,
                "caption": caption,
                "creator": creator,
                "date": (r["dcterms_created"] or "").strip(),
                "lic": lic_info,
                "feature": feature,
                "view": sub and f"{cat} / {sub}",
                "genus": genus,
                "key": key,
                "px": px,
            })
    return recs


def keys_for(sp):
    keys = set()
    for name in [sp["scientific_name"]] + list(sp.get("synonyms") or []):
        _, k = parse_taxon(name)
        if k:
            keys.add(k)
    return keys


def select(species, recs):
    by_key = collections.defaultdict(list)
    by_genus = collections.defaultdict(list)
    for r in recs:
        if r["key"]:
            by_key[r["key"]].append(r)
        by_genus[r["genus"]].append(r)
    order = sorted(species, key=lambda s: (s["in_course"] == "listed", bool(s["genus_level"]), s["id"]))
    used = set()
    picks = {}
    for sp in order:
        cap = MAX_PER_FEATURE_GENUS if sp["genus_level"] else MAX_PER_FEATURE
        if sp["genus_level"]:
            pool = by_genus.get(sp["genus"], [])
        else:
            pool, seen = [], set()
            for k in sorted(keys_for(sp)):
                for r in by_key.get(k, []):
                    if r["cid"] not in seen:
                        seen.add(r["cid"])
                        pool.append(r)
        cands = [r for r in pool if r["cid"] not in used and r["feature"] in FEATURES]
        cands.sort(key=lambda r: (-r["px"], r["cid"]))
        buckets = {f: [] for f in FEATURES}
        for r in cands:
            buckets[r["feature"]].append(r)
        chosen = []
        creators = collections.Counter()
        dated = set()
        counts = collections.Counter()
        for _ in range(cap):
            for f in FEATURES:
                if len(chosen) >= MAX_TOTAL:
                    break
                if counts[f] >= cap:
                    continue
                avail = [r for r in buckets[f] if r["cid"] not in {c["cid"] for c in chosen}]
                if not avail:
                    continue
                best = min(avail, key=lambda r: (creators[r["creator"]],
                                                 (r["creator"], r["date"]) in dated,
                                                 avail.index(r)))
                chosen.append(best)
                counts[f] += 1
                creators[best["creator"]] += 1
                dated.add((best["creator"], best["date"]))
        for r in chosen:
            used.add(r["cid"])
        picks[sp["id"]] = chosen
    return picks, by_key, by_genus


def dest_for(sp, rec):
    return IMG_DIR / sp["id"] / f"{rec['cid']}.jpg"


def to_jpeg(raw, dest):
    im = Image.open(io.BytesIO(raw))
    im.load()
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)  # never upscales
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    im.save(tmp, "JPEG", quality=JPEG_QUALITY, optimize=True)  # no exif argument: metadata dropped
    os.replace(tmp, dest)
    return im.size


def download_all(species, picks):
    """Returns dict cid -> (species_id, width, height) for files present, and failure list."""
    done, failures = {}, []
    net = 0
    for sp in species:
        for rec in picks.get(sp["id"], []):
            dest = dest_for(sp, rec)
            if dest.exists() and dest.stat().st_size > 0:
                with Image.open(dest) as im:
                    done[rec["cid"]] = (sp["id"], im.size[0], im.size[1])
                continue
            if rec["lic"] is None:  # defensive: license test must hold before any download
                failures.append((rec["cid"], "license"))
                continue
            url = f"{SITE}gq/{rec['folder']}/g{rec['file_name']}"
            raw, err = polite_get(url)
            net += 1
            if raw is None:
                failures.append((rec["cid"], err))
                continue
            try:
                w, h = to_jpeg(raw, dest)
            except Exception as e:  # not a decodable image
                failures.append((rec["cid"], f"decode {type(e).__name__}"))
                continue
            done[rec["cid"]] = (sp["id"], w, h)
            if net % 50 == 0:
                print(f"downloaded {net} files so far", flush=True)
    return done, failures


def reference_keys():
    if not REF_MANIFEST.exists():
        return []
    with open(REF_MANIFEST, encoding="utf-8") as fh:
        return list(json.loads(fh.readline()).keys())


def write_manifest(species, picks, done):
    today = dt.date.today().isoformat()
    sp_by_id = {s["id"]: s for s in species}
    keys = reference_keys()
    extra = ["species_id", "local_path"]
    keys = [k for k in keys if k not in extra] + extra
    n = 0
    with open(MANIFEST, "w", encoding="utf-8") as out:
        for sp_id in sorted(picks):
            sp = sp_by_id[sp_id]
            for rec in picks[sp_id]:
                if rec["cid"] not in done:
                    continue
                _, w, h = done[rec["cid"]]
                local = dest_for(sp, rec).relative_to(ROOT).as_posix()
                lic_short, lic_url, attr = rec["lic"]
                row = {
                    "candidate_id": rec["cid"],
                    "species": sp["scientific_name"],
                    "feature": rec["feature"],
                    "commons_title": None,
                    "title": rec["title"],
                    "file_url": f"{SITE}gq/{rec['folder']}/g{rec['file_name']}",
                    "thumb_url": f"{SITE}lq/{rec['folder']}/w{rec['file_name']}",
                    "width": w,
                    "height": h,
                    "author": rec["creator"],
                    "credit": f"{rec['creator']}, Vanderbilt Bioimages",
                    "organization": "Vanderbilt University",
                    "license_short": lic_short,
                    "license_url": lic_url,
                    "attribution_required": attr,
                    "source_name": "Bioimages (Vanderbilt)",
                    "source_url": rec["page_url"],
                    "description": rec["caption"],
                    "date_taken": rec["date"],
                    "acquired": today,
                    "status": "unreviewed",
                    "species_id": sp_id,
                    "local_path": local,
                }
                out.write(json.dumps({k: row[k] for k in keys}, ensure_ascii=False) + "\n")
                n += 1
    return n


def dir_bytes(p):
    return sum(f.stat().st_size for f in p.rglob("*.jpg")) if p.exists() else 0


def write_report(stats, species, picks, done, failures, matched_species_recs, genus_recs, manifest_n):
    sp_by_id = {s["id"]: s for s in species}
    lines = []
    lines.append("# Bioimages (Vanderbilt) fetch report")
    lines.append("")
    lines.append(f"Generated {dt.date.today().isoformat()} by scripts/fetch_bioimages.py.")
    lines.append("")
    lines.append("## Metadata and license counts")
    lines.append("")
    lines.append(f"- Source: github.com/baskaufs/Bioimages `images.csv` (Zenodo release 11075516, 2024-04-26, CC0 metadata).")
    lines.append(f"- Rows in images.csv: {stats['rows']}")
    for code, label in [("0", "CC0 1.0"), ("1", "CC BY 4.0"), ("2", "CC BY-SA 4.0"),
                        ("3", "CC BY-NC 4.0"), ("4", "CC BY-NC-SA 4.0")]:
        lines.append(f"- usageTermsIndex {code} ({label}): {stats['license_code_' + code]}")
    lines.append(f"- Blank usageTermsIndex: {stats.get('license_code_blank', 0)}")
    lines.append("")
    lines.append("The previous audit said about 12,425 CC BY; the file has 12,417 CC BY (plus 8 CC0 and 3,816 BY-NC-SA, "
                 "which matches the audit). All CC BY rows are CC BY 4.0 in license.xml.")
    lines.append("")
    lines.append("## Rejections (after license test)")
    lines.append("")
    lines.append(f"- Allowed license: {stats['license_ok']}")
    lines.append(f"- Suppressed flag set (rejected): {stats['rejected_suppressed']}")
    lines.append(f"- No creator (rejected): {stats['rejected_no_creator']}")
    lines.append(f"- No page URL (rejected): {stats['rejected_no_source']}")
    lines.append(f"- No parseable taxon (rejected): {stats['rejected_no_taxon']}")
    lines.append("")
    lines.append("## Feature classification of allowed images")
    lines.append("")
    for f in FEATURES + ["unclassified"]:
        lines.append(f"- {f}: {stats['feature_' + f]}")
    lines.append("")
    lines.append("## Species matching")
    lines.append("")
    lines.append(f"- Allowed images matched to a species-level species.json entry: {matched_species_recs}")
    lines.append(f"- Allowed images in genera of genus-level species entries (pool, before de-duplication): {genus_recs}")
    lines.append(f"- Images selected for download (each used once): {sum(len(v) for v in picks.values())}")
    lines.append(f"- Images downloaded or already cached: {len(done)}")
    lines.append(f"- Download failures: {len(failures)}")
    lines.append(f"- Manifest rows written: {manifest_n}")
    lines.append(f"- Total disk size of images/: {dir_bytes(IMG_DIR) / 1048576:.1f} MB")
    lines.append("")
    if failures:
        lines.append("Failures:")
        lines.append("")
        for cid, why in failures[:200]:
            lines.append(f"- {cid}: {why}")
        lines.append("")
    lines.append("## Species coverage")
    lines.append("")
    with_photos = [s for s in species if done and any(cid in done for cid in [r["cid"] for r in picks.get(s["id"], [])])]
    zero = [s for s in species if not any(r["cid"] in done for r in picks.get(s["id"], []))]
    lines.append(f"- Species in species.json: {len(species)}")
    lines.append(f"- Species with at least one Bioimages photo: {len(with_photos)}")
    lines.append(f"- Species with zero Bioimages photos: {len(zero)}")
    lines.append("")
    top_missing = sorted(zero, key=lambda s: (COURSE_RANK.get(s["in_course"], 9), s["id"]))[:20]
    lines.append("Twenty most important course species missing (course rank bold > taught > listed > extra, then id):")
    lines.append("")
    for s in top_missing:
        lines.append(f"- {s['id']} {s['scientific_name']} ({s['in_course']})")
    lines.append("")
    lines.append("## Per-species, per-feature counts (downloaded)")
    lines.append("")
    lines.append("| id | species | in_course | " + " | ".join(FEATURES) + " | total |")
    lines.append("|---|---|---|" + "---|" * len(FEATURES) + "---|")
    for s in species:
        cnt = collections.Counter(r["feature"] for r in picks.get(s["id"], []) if r["cid"] in done)
        tot = sum(cnt.values())
        if tot == 0 and not s["genus_level"]:
            continue
        lines.append(f"| {s['id']} | {s['scientific_name']}{' (genus)' if s['genus_level'] else ''} | {s['in_course']} | "
                     + " | ".join(str(cnt.get(f, 0)) for f in FEATURES) + f" | {tot} |")
    lines.append("")
    lines.append("Species with no row above have zero photos. Genus-level species with zero photos appear in the table with zeros.")
    lines.append("")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-download", action="store_true", help="select and report without fetching photos")
    args = ap.parse_args()

    ensure_metadata()
    species = json.loads(SPECIES.read_text(encoding="utf-8"))
    stats = collections.Counter()
    recs = load_records(stats)
    picks, by_key, by_genus = select(species, recs)

    species_keys = set()
    genus_level_genera = set()
    for s in species:
        if s["genus_level"]:
            genus_level_genera.add(s["genus"])
        else:
            species_keys |= keys_for(s)
    matched_species = sum(1 for r in recs if r["key"] in species_keys)
    genus_pool = sum(1 for r in recs if r["genus"] in genus_level_genera)
    print(f"allowed images: {stats['license_ok']}; selected: {sum(len(v) for v in picks.values())}", flush=True)

    if args.no_download:
        done, failures = {}, []
    else:
        done, failures = download_all(species, picks)
    manifest_n = write_manifest(species, picks, done)
    write_report(stats, species, picks, done, failures, matched_species, genus_pool, manifest_n)
    print(f"done: {len(done)} files, {len(failures)} failures, manifest rows {manifest_n}", flush=True)


if __name__ == "__main__":
    main()
