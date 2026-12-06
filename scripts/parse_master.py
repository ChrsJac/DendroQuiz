"""Parse the master species list PDF into data/species/course_list.csv.
Usage: python parse_master.py "<pdf>" <out.csv>
Bold is read from font flags (bold = species allowed in collections)."""
import csv, re, sys, fitz

pdf, out = sys.argv[1], sys.argv[2]
FAM = re.compile(r'^[A-Z]{4,}[A-Z]*\b')
TAX = re.compile(r'^(?:[A-Z][a-z]+|Cupressocyparis) (?:X |×)?[a-z]')
LEGEND = re.compile(r'^(#|\*|@|Species in bold|Family and species|name given|names based|\(note these|Page \d|Updated|FO 2113|MASTER|PLANTS IN|Fall 20|can be keyed)')

TYPOS = {'Castenea': 'Castanea', 'macrophylly': 'macrophylla'}  # typos in the source PDF
MID = re.compile(r'(?<=[a-z\)]) (?=[A-Z][a-z]+ [a-z]{3,},)')
def lines(page):
    for b in page.get_text('dict')['blocks']:
        for l in b.get('lines', []):
            text = ''.join(s['text'] for s in l['spans']).strip()
            parts = MID.split(text)
            if len(parts) == 1:
                yield text, any(s['flags'] & 16 for s in l['spans'])
            else:  # two entries on one line: bold is judged per part from its spans
                for part in parts:
                    key = part.split(',')[0][:12]
                    yield part, any(s['flags'] & 16 for s in l['spans'] if key in s['text'] or s['text'] in part and s['text'].strip())

entries, fam, fam_alt = [], '', ''
cur = None
for pno, page in enumerate(fitz.open(pdf), 1):
    if True:
        if True:
          for text, bold in lines(page):
            if not text: continue
            text = text.replace('Persea palustris swampbay', 'Persea palustris, swampbay')  # missing comma in source
            for a, b in TYPOS.items(): text = text.replace(a, b)
            if LEGEND.match(text): cur = None; continue
            if FAM.match(text) and not TAX.match(text):
                m = re.match(r'^([A-Z]+)(\*\*)?\s*(?:\((.*?)\))?', text)
                fam, fam_alt = m.group(1).title(), (m.group(3) or '').title()
                cur = None; continue
            prev_no_common = bool(cur) and not re.sub(r'\([^)]*\)', '', cur['raw']).partition(',')[2].strip(' ,')
            if TAX.match(text) and not prev_no_common:
                cur = {'family': fam, 'family_alt': fam_alt, 'raw': text, 'bold': bold, 'page': pno}
                entries.append(cur)
            elif cur is not None:
                cur['raw'] += ' ' + text; cur['bold'] = cur['bold'] or bold
            elif text.startswith('(') and entries:
                entries[-1]['raw'] += ' ' + text

rows = []
for i, e in enumerate(entries, 1):
    raw = re.sub(r'\s+', ' ', e['raw']).strip()
    raw = raw.replace('Persea palustris swampbay', 'Persea palustris, swampbay')  # missing comma in source
    symbols = ''.join(c for c in ('#', '*', '@') if re.search(r'(^|\s)\\' + c + r'|' + re.escape(c) + r'\s*$|' + re.escape(c) + r'@?\s*$', raw))
    symbols = ''.join(sorted(set(c for c in raw if c in '#*@')))
    clean = re.sub(r'[#*@]+', '', raw)
    sci, _, rest = clean.partition(',')
    # varieties written as "Acer rubrum, var. drummondii, Drummond red maple"
    if rest.strip().startswith(('var.', 'ssp.', 'subsp.')):
        v, _, rest = rest.strip().partition(',')
        sci = sci + ' ' + v.strip()
    sci = sci.strip()
    fam_note = re.findall(r'\(([A-Z]+ACEAE\*{0,2})\)', clean)
    rest = re.sub(r'\([A-Z]+ACEAE\*{0,2}\)', '', rest)
    syn = re.findall(r'\((?:or\s)?([A-Z]\. [a-z]+[^)]*)\)', rest)
    rest = re.sub(r'\([^)]*\)', '', rest)
    commons = [c.strip() for c in rest.split(',') if c.strip()]
    flag = ''
    if 'spp' in sci or ' X ' in sci or not commons or re.search(r'\b[a-z] [a-z]\b', sci): flag = 'check'
    rows.append({'id': f'sp{i:03d}', 'scientific_name': sci, 'common_names': '; '.join(commons),
                 'family_listed': e['family'], 'family_alt': '; '.join(filter(None, [e['family_alt']] + [f.title().strip('*') for f in fam_note])),
                 'name_notes': '; '.join(syn), 'symbols': symbols, 'bold': int(e['bold']),
                 'source_page': e['page'], 'needs_review': flag, 'raw': raw})
with open(out, 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
print(len(rows), 'rows;', sum(r['bold'] for r in rows), 'bold;', sum(1 for r in rows if r['needs_review']), 'flagged')
