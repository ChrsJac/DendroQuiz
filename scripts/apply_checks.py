"""Turn the automated image checks into review decisions.
Reads data/photos/all_candidates.jsonl and data/photos/checks/*.jsonl, keeps non-rejected photos with an allowed
licence and an author, picks up to --per-feature per species and feature (mixing sources and photographers),
and writes data/photos/review.json for build_photos.py."""
import argparse, collections, glob, json, os, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(ROOT)
ap = argparse.ArgumentParser(); ap.add_argument('--per-feature', type=int, default=5); ap.add_argument('--per-species', type=int, default=28)
a = ap.parse_args()
ALLOWED = ('cc0', 'cc by', 'cc by-sa', 'public domain')
cands = {}
for l in open('data/photos/all_candidates.jsonl'):
    r = json.loads(l); cands[r['candidate_id']] = r
labels = {}
for f in sorted(glob.glob('data/photos/checks/chunk_*.jsonl') + glob.glob('data/photos/checks3/chunk_*.jsonl') + glob.glob('data/photos/checks4/chunk_*.jsonl')):
    for l in open(f):
        if l.strip():
            r = json.loads(l); labels[r['id']] = r['label']
# Strict second pass: drop / relabel / keep overrides the first pass.
for f in sorted(glob.glob('data/photos/checks2/chunk_*.jsonl')):
    for l in open(f):
        if l.strip():
            r = json.loads(l)
            if r['id'] not in labels: continue
            if r['action'] == 'drop': labels[r['id']] = 'reject'
            elif r['action'] == 'relabel' and r.get('label'): labels[r['id']] = r['label']
def ok(r):
    lic = (r.get('license_short') or '').lower()
    return bool((r.get('author') or '').strip()) and any(lic.startswith(x) for x in ALLOWED) and 'nc' not in lic.split() and '-nc' not in lic and '-nd' not in lic
groups = collections.defaultdict(list)
dropped = collections.Counter()
for cid, lab in labels.items():
    r = cands.get(cid)
    if not r: dropped['unknown id'] += 1; continue
    if lab == 'reject': dropped['rejected by check'] += 1; continue
    if not ok(r): dropped['licence/author'] += 1; continue
    groups[(r['species_id'], lab)].append(r)
review, now = {}, datetime.datetime.now().isoformat(timespec='seconds')
per_species = collections.Counter()
# Keep photos already published (unless since rejected) so updates only add images and git history stays small.
prev = json.load(open('data/photos/review.json')) if os.path.exists('data/photos/review.json') else {}
per_feature = collections.Counter()
for cid, d in prev.items():
    r = cands.get(cid)
    if r and labels.get(cid, 'reject') != 'reject' and ok(r):
        review[cid] = d
        per_species[r['species_id']] += 1
        per_feature[(r['species_id'], d['feature'])] += 1
for (sid, lab), items in sorted(groups.items()):
    # round-robin across sources, one photo per photographer first
    by_src = collections.defaultdict(list)
    for r in sorted((r for r in items if r['candidate_id'] not in review), key=lambda r: r['candidate_id']): by_src[r['source_name']].append(r)
    picked, authors = [], set()
    for rnd in range(2):
        for src in sorted(by_src):
            for r in list(by_src[src]):
                if len(picked) >= a.per_feature - per_feature[(sid, lab)]: break
                if rnd == 0 and r['author'] in authors: continue
                picked.append(r); authors.add(r['author']); by_src[src].remove(r); break
    for r in picked:
        if per_species[sid] >= a.per_species: break
        per_species[sid] += 1
        review[r['candidate_id']] = {'decision': 'approved', 'feature': lab, 'reviewer': 'automated image check', 'reviewed_at': now}
json.dump(review, open('data/photos/review.json', 'w'), indent=1)
print(len(review), 'approved;', dict(dropped), '; species with photos:', len(per_species))
