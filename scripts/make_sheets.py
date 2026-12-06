"""Merge all photo manifests and build numbered contact sheets for the automated image check.
Usage: python make_sheets.py [--course-only] [--per-sheet 12]
Writes data/photos/all_candidates.jsonl and data/photos/sheets/<species_id>_<n>.jpg plus sheets_index.json."""
import argparse, glob, json, os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
ap = argparse.ArgumentParser()
ap.add_argument('--course-only', action='store_true')
ap.add_argument('--per-sheet', type=int, default=12)
ap.add_argument('--review', action='store_true', help='second pass: only photos approved in review.json, labelled with the assigned feature')
ap.add_argument('--out', default='sheets')
ap.add_argument('--unchecked', action='store_true', help='only photos with no first-pass label yet (does not rewrite all_candidates.jsonl)')
args = ap.parse_args()

species = json.load(open('site/data/species.json'))
by_name = {s['scientific_name']: s for s in species}
for s in species:
    for syn in s.get('synonyms', []):
        by_name.setdefault(syn if isinstance(syn, str) else syn.get('name', ''), s)

def local_file(r, base):
    p = r.get('local_path')
    if p:
        for cand in (p, os.path.join(base, p)):
            if os.path.exists(cand): return cand
    g = glob.glob(f"data/photos/candidates/*/*/{r['candidate_id']}.*")
    return g[0] if g else None

rows, skipped = [], {'no_species': 0, 'no_file': 0, 'rejected': 0}
for mf in ['data/photos/candidates/manifest.jsonl', 'data/photos/inat/manifest_inat.jsonl', 'data/photos/bioimages/manifest_bioimages.jsonl']:
    if not os.path.exists(mf): continue
    for line in open(mf):
        r = json.loads(line)
        if str(r.get('status', '')).startswith('rejected'): skipped['rejected'] += 1; continue
        s = by_name.get(r['species']) or by_name.get(r['species'].split(' var.')[0])
        if not s: skipped['no_species'] += 1; continue
        f = local_file(r, os.path.dirname(mf))
        if not f: skipped['no_file'] += 1; continue
        if args.course_only and s['in_course'] == 'listed': continue
        r['species_id'] = s['id']; r['local_file'] = f; r['source_feature'] = r.get('feature')
        rows.append(r)
if args.unchecked:
    done = set()
    for f in glob.glob('data/photos/checks/chunk_*.jsonl') + glob.glob('data/photos/checks3/chunk_*.jsonl') + glob.glob('data/photos/checks4/chunk_*.jsonl'):
        for l in open(f):
            if l.strip(): done.add(json.loads(l)['id'])
    rows = [r for r in rows if r['candidate_id'] not in done]
    merged = {}
    for l in open('data/photos/all_candidates.jsonl'): merged[json.loads(l)['candidate_id']] = l
    for r in rows: merged[r['candidate_id']] = json.dumps(r) + '\n'
    open('data/photos/all_candidates.jsonl', 'w').writelines(merged.values())
elif args.review:
    rev = json.load(open('data/photos/review.json'))
    rows = [dict(r, source_feature=rev[r['candidate_id']]['feature']) for r in rows if r['candidate_id'] in rev]
else:
    with open('data/photos/all_candidates.jsonl', 'w') as out:
        for r in rows: out.write(json.dumps(r) + '\n')
print(len(rows), 'candidates;', skipped)

SD = f'data/photos/{args.out}'
os.makedirs(SD, exist_ok=True)
for old in glob.glob(SD + '/*'): os.remove(old)
try: font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 15); big = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 22)
except Exception: font = big = ImageFont.load_default()
sp_by_id = {s['id']: s for s in species}
groups = {}
for r in rows: groups.setdefault(r['species_id'], []).append(r)
index, W, H, CAP, COLS = [], 330, 250, 22, 4
for sid, items in sorted(groups.items()):
    items.sort(key=lambda r: (r['source_name'], r['candidate_id']))
    for n in range(0, len(items), args.per_sheet):
        chunk = items[n:n + args.per_sheet]
        rws = (len(chunk) + COLS - 1) // COLS
        sheet = Image.new('RGB', (COLS * W, 34 + rws * (H + CAP)), 'white')
        d = ImageDraw.Draw(sheet)
        s = sp_by_id[sid]
        d.text((6, 4), f"{s['scientific_name']} ({(s['common_names'] or [''])[0]})", fill='black', font=big)
        for i, r in enumerate(chunk):
            try: im = Image.open(r['local_file']).convert('RGB'); im.thumbnail((W - 8, H - 8))
            except Exception: continue
            x, y = (i % COLS) * W, 34 + (i // COLS) * (H + CAP)
            sheet.paste(im, (x + 4 + (W - 8 - im.width) // 2, y + 4))
            d.rectangle((x + 4, y + 4, x + 30, y + 24), fill='white', outline='black')
            d.text((x + 9, y + 6), str(i + 1), fill='black', font=font)
            d.text((x + 6, y + H), f"{r['source_name'][:12]} | {r['source_feature']}", fill='#444', font=font)
        name = f"{sid}_{n // args.per_sheet + 1}"
        sheet.save(f'{SD}/{name}.jpg', quality=82)
        index.append({'sheet': f'{SD}/{name}.jpg', 'species_id': sid, 'species': s['scientific_name'],
                      'items': [{'n': i + 1, 'id': r['candidate_id']} for i, r in enumerate(chunk)]})
json.dump(index, open(f'data/photos/{args.out}_index.json', 'w'), indent=1)
print(len(index), 'sheets')
