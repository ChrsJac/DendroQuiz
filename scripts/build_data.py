#!/usr/bin/env python3
"""Merge the master species list with the fall 2026 lab schedule.

Writes:
  site/data/species.json      one record per species
  site/data/labs.json         one record per lab
  data/reports/lab_match.md   counts and review lists

Run:  python -I scripts/build_data.py
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MASTER_CSV = ROOT / "data" / "species" / "course_list.csv"
LAB_CSV = ROOT / "data" / "courses" / "fall2026_lab_schedule.csv"
OUT_SPECIES = ROOT / "site" / "data" / "species.json"
OUT_LABS = ROOT / "data" / "courses" / "labs.json"
OUT_REPORT = ROOT / "data" / "reports" / "lab_match.md"

INFRA_RE = re.compile(r"\b(var\.|subsp\.)\s*(\S+)")
ABBR_RE = re.compile(r"^([A-Z])\.\s+([a-z][a-z-]*)")
BINOMIAL_RE = re.compile(r"^([A-Z][a-z-]+)\s+([a-z][a-z-]*)")


# ---------------------------------------------------------------- text helpers
def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def key(s):
    """Comparison key: whitespace collapsed, curly apostrophes straightened, lowercase."""
    return clean(s).replace("’", "'").lower()


def strip_parens(s):
    return clean(re.sub(r"\([^)]*\)", " ", s))


def paren_names(s):
    return [clean(x) for x in re.findall(r"\(([^)]*)\)", s)]


def parse_name(full):
    """Split a scientific name into genus, epithet, infraspecific part and a base name."""
    s = clean(full)
    m = INFRA_RE.search(s)
    infra = f"{m.group(1)} {m.group(2)}" if m else ""
    stem = clean(INFRA_RE.sub(" ", s))
    parts = stem.split(" ")
    genus = parts[0]
    rest = parts[1:]
    genus_level = bool(rest) and rest[0].lower() in ("spp.", "sp.")
    epithet = "" if (genus_level or not rest) else " ".join(rest)
    if genus_level:
        base = f"{genus} spp."
    else:
        base = f"{genus} {epithet}" if epithet else genus
    return {"genus": genus, "epithet": epithet, "infra": infra,
            "genus_level": genus_level, "base": base}


def expand_note(note, genus):
    """Expand name_notes such as 'G. dioicus' or 'C. ovalis' using the row's genus."""
    out = []
    for item in re.split(r"[,;]", note or ""):
        item = clean(item)
        m = ABBR_RE.match(item)
        if m:
            out.append(f"{genus} {m.group(2)}")
        elif BINOMIAL_RE.match(item):
            out.append(item)
    return out


def split_alts(genus_species):
    """Lab rows may name two taxa: 'A or B' or 'A/B'."""
    return [clean(a) for a in re.split(r"\s+or\s+|/", clean(genus_species)) if clean(a)]


def split_common(text, pattern):
    return [clean(p) for p in re.split(pattern, text or "") if clean(p)]


def parse_families(text, sep_pattern):
    """Return (families, dropped). Keeps names ending in -aceae, title-cased."""
    fams, dropped = [], []
    for part in re.split(sep_pattern, text or ""):
        p = clean(part.replace("*", ""))
        p = re.sub(r"^Or\s+", "", p)
        if not p:
            continue
        if re.fullmatch(r"[A-Za-z]+aceae", p):
            fams.append(p[:1].upper() + p[1:].lower())
        else:
            dropped.append(p)
    return fams, dropped


def symbols_of(text):
    out = []
    for c in (text or ""):
        if not c.isspace() and c not in out:
            out.append(c)
    return out


def add_unique(lst, values, exclude=()):
    seen = {key(x) for x in lst} | {key(x) for x in exclude}
    for v in values:
        v = clean(v)
        if v and key(v) not in seen:
            lst.append(v)
            seen.add(key(v))


def add_families(rec, fams):
    for f in fams:
        if not rec["family"]:
            rec["family"] = f
        else:
            add_unique(rec["family_alt"], [f], exclude=[rec["family"]])


# ---------------------------------------------------------------- matching
def find_master(alts, full_idx, syn_idx, base_idx, typical):
    """Return (master_id or None, how, candidates). how is a match type or a reason."""
    for i, a in enumerate(alts):
        ids = full_idx.get(key(a), [])
        if len(ids) == 1:
            return ids[0], ("exact" if i == 0 else "exact (alternate name)"), []
    for a in alts:
        ids = syn_idx.get(key(a), [])
        if len(ids) == 1:
            return ids[0], "synonym", []
    for a in alts:
        ids = base_idx.get(key(parse_name(a)["base"]), [])
        if not ids:
            continue
        pref = [i for i in ids if typical[i]]
        if len(ids) == 1:
            return ids[0], "variety (base name)", []
        if len(pref) == 1:
            return pref[0], "variety (base name, typical variety chosen)", ids
        return None, "ambiguous variety match", ids
    return None, "no match", []


# ---------------------------------------------------------------- main
def main():
    with MASTER_CSV.open(newline="", encoding="utf-8") as f:
        master_rows = list(csv.DictReader(f))
    with LAB_CSV.open(newline="", encoding="utf-8") as f:
        lab_rows = list(csv.DictReader(f))

    species = []        # ordered output records (master first, then lab-only)
    by_id = {}
    master_ids = set()
    full_idx, syn_idx, base_idx = {}, {}, {}
    typical, raw_key = {}, {}
    family_noise = set()
    needs_review = []

    # --- master list
    for r in master_rows:
        sid = r["id"].strip()
        primary = strip_parens(r["scientific_name"])
        p = parse_name(primary)
        fams_p, d1 = parse_families(r["family_listed"], r"[;/]")
        fams_a, d2 = parse_families(r["family_alt"], r"[;/]")
        family_noise.update(d1 + d2)
        if clean(r["needs_review"]):
            needs_review.append(sid)

        rec = {
            "id": sid,
            "scientific_name": primary,
            "genus": p["genus"],
            "epithet": p["epithet"],
            "infraspecific": p["infra"],
            "genus_level": p["genus_level"],
            "common_names": [],
            "family": fams_p[0] if fams_p else "",
            "family_alt": [],
            "synonyms": [],
            "in_course": "bold" if int(r["bold"] or 0) == 1 else "listed",
            "labs": [],
            "symbols": symbols_of(r["symbols"]),
        }
        add_unique(rec["common_names"], split_common(r["common_names"], r";"))
        add_families(rec, fams_p[1:] + fams_a)
        syns = paren_names(r["scientific_name"]) + expand_note(r["name_notes"], p["genus"])
        add_unique(rec["synonyms"], syns, exclude=[primary])

        species.append(rec)
        by_id[sid] = rec
        master_ids.add(sid)

        full_idx.setdefault(key(primary), []).append(sid)
        for s in rec["synonyms"]:
            syn_idx.setdefault(key(s), []).append(sid)
        base_idx.setdefault(key(p["base"]), []).append(sid)
        typical[sid] = (p["infra"] == "" or
                        p["infra"].split()[-1] == (p["epithet"].split() or [""])[-1])
        raw_key[sid] = key(r["raw"])

    # --- lab schedule
    lab_only = {}          # key(first name) -> record
    lab_only_order = []
    lab_meta = {}          # lab_no -> {"dates": [], "locations": [], "recs": []}
    lab_only_notes = {}    # key -> list of notes
    row_results = []       # (lab_no, as_written, alts, master_id or None, how, rec)
    next_lab_only = 1

    for r in lab_rows:
        lab_no = int(r["lab_no"])
        meta = lab_meta.setdefault(lab_no, {"dates": [], "locations": [], "recs": []})
        if clean(r["date_covered"]) and clean(r["date_covered"]) not in meta["dates"]:
            meta["dates"].append(clean(r["date_covered"]))
        if clean(r["location"]) and clean(r["location"]) not in meta["locations"]:
            meta["locations"].append(clean(r["location"]))

        alts = split_alts(r["genus_species"])
        fams, _ = parse_families(r["family_listed"], r"[;/]")
        lab_common = split_common(r["common_names"], r"\s+or\s+|[,;.]")

        mid, how, cands = find_master(alts, full_idx, syn_idx, base_idx, typical)
        if mid is not None:
            rec = by_id[mid]
        else:
            k = key(alts[0])
            if k not in lab_only:
                p = parse_name(alts[0])
                rec = {
                    "id": None,
                    "scientific_name": alts[0],
                    "genus": p["genus"],
                    "epithet": p["epithet"],
                    "infraspecific": p["infra"],
                    "genus_level": p["genus_level"],
                    "common_names": [],
                    "family": "",
                    "family_alt": [],
                    "synonyms": [],
                    "in_course": "lab_only",
                    "labs": [],
                    "symbols": [],
                }
                lab_only[k] = rec
                lab_only_order.append(rec)
                # Search the untouched master text for the name, to catch mis-parsed rows.
                hits = [h for h, raw in raw_key.items() if k in raw]
                notes = []
                if hits:
                    notes.append("name appears in master raw text of " + ", ".join(hits)
                                 + " (possible mis-parse; check)")
                if how.startswith("ambiguous"):
                    notes.append(how + " among " + ", ".join(cands))
                lab_only_notes[k] = notes
            rec = lab_only[k]
            how = "lab_only"

        if lab_no not in rec["labs"]:
            rec["labs"].append(lab_no)
        add_families(rec, fams)
        add_unique(rec["common_names"], lab_common)
        add_unique(rec["synonyms"], alts, exclude=[rec["scientific_name"]])
        if rec not in meta["recs"]:
            meta["recs"].append(rec)
        row_results.append((lab_no, clean(r["genus_species"]), alts, mid, how, rec))

    # --- assign ids to lab-only species
    for rec in lab_only_order:
        if next_lab_only > 99:
            sys.exit("ERROR: more than 99 lab-only species; sp9## id scheme exhausted")
        rec["id"] = f"sp9{next_lab_only:02d}"
        next_lab_only += 1
        species.append(rec)
        by_id[rec["id"]] = rec

    # --- verified taxonomic synonyms (data/species/manual_synonyms.json)
    mpath = ROOT / "data" / "species" / "manual_synonyms.json"
    if mpath.exists():
        manual = json.loads(mpath.read_text(encoding="utf-8"))
        for rec in species:
            add_unique(rec["synonyms"], manual.get(rec["scientific_name"], []), exclude=[rec["scientific_name"]])

    # --- sanity checks
    ids = [s["id"] for s in species]
    if len(ids) != len(set(ids)):
        sys.exit("ERROR: duplicate species ids")
    accounted = 0
    for lab_no, written, alts, mid, how, rec in row_results:
        if rec["id"] not in ids:
            sys.exit(f"ERROR: lab {lab_no} row {written!r} not attached to a species")
        accounted += 1
    if accounted != len(lab_rows):
        sys.exit("ERROR: not every lab row matched or became lab_only")

    for s in species:
        s["labs"] = sorted(set(s["labs"]))

    labs_out = []
    for lab_no in sorted(lab_meta):
        meta = lab_meta[lab_no]
        labs_out.append({
            "lab_no": lab_no,
            "dates": "; ".join(meta["dates"]),
            "location": "; ".join(meta["locations"]),
            "species_ids": [rec["id"] for rec in meta["recs"]],
        })

    # --- write JSON
    OUT_SPECIES.parent.mkdir(parents=True, exist_ok=True)
    # The public site carries species and names only. Lab schedule data stays in data/ (private source).
    public = []
    for rec in species:
        r = {k: v for k, v in rec.items() if k != "labs"}
        if r.get("in_course") == "lab_only":
            r["in_course"] = "extra"   # taught but not on the master list
        elif r.get("in_course") == "listed" and rec.get("labs"):
            r["in_course"] = "taught"  # on the master list, not bold, but taught
        public.append(r)
    OUT_SPECIES.write_text(json.dumps(public, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (ROOT / "data" / "courses" / "labs.json").write_text(
        json.dumps(labs_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # --- report
    bold_master = [s for s in species if s["id"] in master_ids and s["in_course"] == "bold"]
    listed_master = [s for s in species if s["id"] in master_ids and s["in_course"] == "listed"]
    bold_not_in_lab = [s for s in bold_master if not s["labs"]]
    lab_on_master_not_bold = [s for s in listed_master if s["labs"]]
    matched_rows = [x for x in row_results if x[3] is not None]
    lab_only_rows = [x for x in row_results if x[3] is None]
    fuzzy_rows = [x for x in matched_rows if x[4] != "exact"]

    def sci_line(s):
        return f"{s['id']} | {s['scientific_name']} | {'; '.join(s['common_names'])}"

    out = []
    out.append("# Lab match report")
    out.append("")
    out.append("Generated by `scripts/build_data.py`. Do not edit by hand.")
    out.append("")
    out.append("## Counts")
    out.append("")
    out.append(f"- Master species (course_list.csv): {len(master_rows)}")
    out.append(f"- Bold (in course collection): {len(bold_master)}")
    out.append(f"- Lab schedule rows: {len(lab_rows)}")
    out.append(f"- Lab rows matched to master: {len(matched_rows)} "
               f"(exact {sum(1 for x in matched_rows if x[4] == 'exact')}, "
               f"other match types {len(fuzzy_rows)})")
    out.append(f"- Lab rows that became lab_only: {len(lab_only_rows)} "
               f"(distinct new species: {len(lab_only_order)})")
    out.append(f"- Bold species NOT in any lab: {len(bold_not_in_lab)}")
    out.append(f"- Lab species on master list but not bold: {len(lab_on_master_not_bold)}")
    out.append("")
    out.append("## Lab-only species (new, not on master list)")
    out.append("")
    out.append("| id | scientific name | lab(s) | common names | notes |")
    out.append("|---|---|---|---|---|")
    for rec in lab_only_order:
        k = key(rec["scientific_name"])
        out.append(f"| {rec['id']} | {rec['scientific_name']} | "
                   f"{', '.join(str(x) for x in rec['labs'])} | "
                   f"{'; '.join(rec['common_names'])} | "
                   f"{'; '.join(lab_only_notes.get(k, []))} |")
    out.append("")
    out.append("## Unmatched or fuzzy matches (lab row matched by other than exact name)")
    out.append("")
    out.append("| lab | lab row as written | matched id | master scientific name | match type |")
    out.append("|---|---|---|---|---|")
    for lab_no, written, alts, mid, how, rec in fuzzy_rows:
        out.append(f"| {lab_no} | {written} | {mid} | {by_id[mid]['scientific_name']} | {how} |")
    for lab_no, written, alts, mid, how, rec in lab_only_rows:
        if how.startswith("ambiguous"):
            out.append(f"| {lab_no} | {written} | (none) | (none) | {how}; became lab_only |")
    out.append("")
    out.append("## Bold species not in any lab")
    out.append("")
    for s in bold_not_in_lab:
        out.append(f"- {sci_line(s)}")
    out.append("")
    out.append("## Lab species on master list but not bold")
    out.append("")
    for s in lab_on_master_not_bold:
        out.append(f"- {sci_line(s)} (labs {', '.join(str(x) for x in s['labs'])})")
    out.append("")
    out.append("## Other data notes (source files not changed)")
    out.append("")
    out.append("- Master rows with needs_review set: "
               + (", ".join(needs_review) if needs_review else "none"))
    out.append("- family_alt entries dropped as non-family notes: "
               + (", ".join(sorted(family_noise)) if family_noise else "none"))
    out.append("")

    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text("\n".join(out), encoding="utf-8")

    print(f"species: {len(species)} (master {len(master_rows)}, lab_only {len(lab_only_order)})")
    print(f"labs: {len(labs_out)}")
    print(f"lab rows: {len(lab_rows)} matched {len(matched_rows)} lab_only {len(lab_only_rows)}")
    print(f"wrote {OUT_SPECIES}, {OUT_LABS}, {OUT_REPORT}")


if __name__ == "__main__":
    main()
