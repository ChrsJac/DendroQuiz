#!/usr/bin/env python3
"""Build the shipped photo set from reviewed candidates.

Reads data/photos/candidates/manifest.jsonl and data/photos/review.json.
Takes candidates with decision 'approved', an allowed licence and a
non-empty author. Writes site/images/<photo_id>.webp (max 1200 px long
edge, WebP q80, no EXIF or other metadata) and site/data/photos.json.

Usage: python scripts/build_photos.py [--force]
  --force  re-encode images that already exist
"""
import argparse
import glob
import hashlib
import html
import json
import os
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "data" / "photos" / "all_candidates.jsonl"
CANDIDATES = ROOT / "data" / "photos" / "candidates"
REVIEW = ROOT / "data" / "photos" / "review.json"
SPECIES = ROOT / "site" / "data" / "species.json"
IMAGES = ROOT / "site" / "images"
OUT_JSON = ROOT / "site" / "data" / "photos.json"

FEATURES = {"foliage", "bark", "twig", "bud", "flower", "fruit", "form", "unclassified"}
MAX_EDGE = 1200
WEBP_QUALITY = 80
TEXT_MAX = 300
SIZE_WARN_BYTES = 400 * 1024 * 1024
LOCAL_EXT = (".jpg", ".jpeg", ".png")


def clean(text):
    """Strip HTML tags and entities from source metadata, collapse whitespace."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(text))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def license_ok(short):
    s = (short or "").strip()
    if re.fullmatch(r"CC0(\s+1\.0)?|Public domain", s, re.I):
        return True
    return re.fullmatch(r"CC BY(-SA)?(\s+\d+(\.\d+)?)?(\s+[A-Za-z]{2,3})?", s) is not None


def photo_id(species, cid):
    return hashlib.sha256(("%s|%s" % (species, cid)).encode("utf-8")).hexdigest()[:10]


def local_file(row):
    if row.get("local_file") and (ROOT / row["local_file"]).is_file():
        return ROOT / row["local_file"]
    slug = row["species"].lower().replace(" ", "_")
    folder = CANDIDATES / slug / row["feature"]
    matches = sorted(p for p in folder.glob(glob.escape(str(row["candidate_id"])) + ".*")
                     if p.is_file() and p.suffix.lower() in LOCAL_EXT)
    return matches[0] if matches else None


def encode(src, dst):
    """Write dst as WebP with no metadata. Returns (width, height)."""
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)  # apply orientation, then metadata is dropped
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if ("A" in im.mode or "transparency" in im.info) else "RGB")
        im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)  # shrinks only, never upscales
        out = im.copy()
    out.info.clear()
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent), prefix=".tmp-", suffix=".webp")
    os.close(fd)
    try:
        out.save(tmp, "WEBP", quality=WEBP_QUALITY)  # no exif/icc/xmp passed
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return out.size


def existing_size(dst):
    with Image.open(dst) as im:
        return im.size


def dir_bytes(path):
    return sum(p.stat().st_size for p in path.glob("*") if p.is_file())


def main():
    ap = argparse.ArgumentParser(description="Build shipped photos from reviewed candidates.")
    ap.add_argument("--force", action="store_true", help="re-encode existing images")
    args = ap.parse_args()

    species_id = {s["scientific_name"]: s["id"] for s in json.loads(SPECIES.read_text(encoding="utf-8"))}
    names_by_id = {v: k for k, v in species_id.items()}
    manifest = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            manifest[str(row["candidate_id"])] = row
    review = json.loads(REVIEW.read_text(encoding="utf-8")) if REVIEW.exists() else {}

    IMAGES.mkdir(parents=True, exist_ok=True)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    result = defaultdict(lambda: defaultdict(list))
    kept_files = set()
    skipped = Counter()
    encoded = reused = 0

    for cid in sorted(review, key=lambda c: (manifest.get(c, {}).get("species", ""), c)):
        dec = review[cid] or {}
        row = manifest.get(cid)
        if dec.get("decision") != "approved":
            continue
        if row is None:
            skipped["not in manifest"] += 1
            continue
        sci = row["species"]
        if row.get("species_id"):
            sci = names_by_id[row["species_id"]]
        if sci not in species_id:
            skipped["species not in species.json"] += 1
            continue
        if not license_ok(row.get("license_short")):
            skipped["licence not allowed"] += 1
            continue
        author = clean(row.get("author"))
        if not author:
            skipped["no author"] += 1
            continue
        feature = dec.get("feature") or row["feature"]
        if feature not in FEATURES:
            skipped["bad feature"] += 1
            continue
        src = local_file(row)
        if src is None:
            skipped["no local file"] += 1
            continue

        pid = photo_id(sci, cid)
        fname = pid + ".webp"
        dst = IMAGES / fname
        if dst.exists() and not args.force:
            width, height = existing_size(dst)
            reused += 1
        else:
            width, height = encode(src, dst)
            encoded += 1
        kept_files.add(fname)

        result[species_id[sci]][feature].append({
            "id": pid,
            "file": fname,
            "feature": feature,
            "title": clean(row.get("title"))[:TEXT_MAX],
            "description": clean(row.get("description"))[:TEXT_MAX],
            "author": author,
            "credit": clean(row.get("credit")),
            "organization": clean(row.get("organization")) or None,
            "license": row.get("license_short"),
            "license_url": row.get("license_url") or None,
            "source_name": row.get("source_name") or None,
            "source_url": row.get("source_url") or None,
            "date_taken": row.get("date_taken") or None,
            "acquired": row.get("acquired") or None,
            "status": "approved",
            "width": width,
            "height": height,
        })

    # Drop stale images so nothing unapproved ships.
    removed = 0
    for p in IMAGES.glob("*.webp"):
        if p.name not in kept_files:
            p.unlink()
            removed += 1

    out = {sp: {f: sorted(items, key=lambda x: x["id"]) for f, items in feats.items()}
           for sp, feats in sorted(result.items())}
    fd, tmp = tempfile.mkstemp(dir=str(OUT_JSON.parent), prefix=".photos-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT_JSON)

    names = {s["id"]: s["scientific_name"] for s in json.loads(SPECIES.read_text(encoding="utf-8"))}
    total = 0
    print("Photos per species:")
    for sp, feats in out.items():
        n = sum(len(v) for v in feats.values())
        total += n
        detail = ", ".join("%s %d" % (f, len(v)) for f, v in sorted(feats.items()))
        print("  %-6s %-32s %3d  (%s)" % (sp, names.get(sp, "?"), n, detail))
    print("Total approved photos: %d  (encoded %d, reused %d, removed stale %d)"
          % (total, encoded, reused, removed))
    if skipped:
        print("Skipped reviewed-approved candidates:")
        for why, n in skipped.most_common():
            print("  %d  %s" % (n, why))
    size = dir_bytes(IMAGES)
    print("site/images total: %.1f MB" % (size / 1048576))
    if size > SIZE_WARN_BYTES:
        print("WARNING: site/images is over 400 MB (%.1f MB)." % (size / 1048576))


if __name__ == "__main__":
    main()
