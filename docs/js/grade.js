// Pure grading functions. No DOM.
import { normalizeText, sciKey, sciTokens, editDistance, maxEditDistance, FUZZY_MIN_LENGTH } from './normalize.js';

// FIELDS are the choices shown to students. Genus is asked only for genus-level (spp.) species.
export const FIELDS = ['common', 'family', 'genus', 'epithet'];
export const ALL_FIELDS = ['common', 'family', 'genus', 'epithet', 'sci'];
export const FIELD_LABELS = {
  common: 'Common name',
  family: 'Family',
  genus: 'Genus',
  epithet: 'Specific epithet',
  sci: 'Full scientific name',
};

export function isGenusLevel(s) {
  return Boolean(s.genus_level) || !s.epithet;
}

export function genusOf(s) {
  return s.genus || sciTokens(s.scientific_name)[0] || '';
}

export function synonymsOf(s) {
  return (s.synonyms || [])
    .map(x => (typeof x === 'string' ? x : (x && (x.name || x.scientific_name)) || ''))
    .filter(Boolean);
}

// Genus-level species (spp.) only ask genus and common name.
export function effectiveFields(fields, s) {
  // Saved settings from older versions may hold the full scientific name: ask genus and epithet instead.
  const want = new Set(fields.flatMap(f => (f === 'sci' ? ['genus', 'epithet'] : [f])));
  if (isGenusLevel(s)) {
    const wanted = ['common', 'genus'].filter(f => want.has(f));
    const list = wanted.length ? wanted : ['common', 'genus'];
    return ALL_FIELDS.filter(f => list.includes(f));
  }
  return ALL_FIELDS.filter(f => want.has(f));
}

// The course-preferred answer for a field.
export function preferredFor(field, s) {
  switch (field) {
    case 'common': return (s.common_names || [])[0] || '';
    case 'family': return s.family || '';
    case 'genus': return genusOf(s);
    case 'epithet': return s.epithet || '';
    case 'sci': return s.scientific_name || '';
    default: return '';
  }
}

// Every accepted form for a field. pref marks the course-preferred one.
// optional marks the binomial form accepted when a variety or hybrid part is left out.
export function candidatesFor(field, s) {
  const out = [];
  const add = (display, key, pref = false, optional = false) => {
    if (display && key) out.push({ display, key, pref, optional });
  };
  const syn = synonymsOf(s);
  const g = genusOf(s);
  const ep = s.epithet || '';
  switch (field) {
    case 'common':
      (s.common_names || []).forEach((n, i) => add(n, normalizeText(n), i === 0));
      break;
    case 'family':
      add(s.family, normalizeText(s.family), true);
      (s.family_alt || []).forEach(f => add(f, normalizeText(f)));
      break;
    case 'genus':
      add(g, normalizeText(g), true);
      syn.forEach(x => add(x.trim().split(/\s+/)[0], sciTokens(x)[0]));
      break;
    case 'epithet':
      if (ep) add(ep, normalizeText(ep), true);
      syn.forEach(x => { const t = sciTokens(x)[1]; if (t) add(t, t); });
      break;
    case 'sci': {
      const full = sciKey(s.scientific_name);
      add(s.scientific_name, full, true);
      if (full.split(' ').length > 2 && g && ep) add(`${g} ${ep}`, sciKey(`${g} ${ep}`), false, true);
      for (const x of syn) {
        const k = sciKey(x);
        add(x, k);
        const t = sciTokens(x);
        if (t.length > 2) add(t.slice(0, 2).join(' '), t.slice(0, 2).join(' '), false, true);
      }
      break;
    }
    default:
      break;
  }
  return out;
}

// Grade one written answer.
// status: blank | exact | alternate | fuzzy | incorrect
export function gradeField(field, answer, s, { strict = false } = {}) {
  const preferred = preferredFor(field, s);
  const raw = normalizeText(answer);
  const given = String(answer ?? '').trim();
  if (!raw) return { field, status: 'blank', correct: false, preferred, display: preferred, given: '' };
  const key = field === 'sci' ? sciKey(answer) : raw;
  const cands = candidatesFor(field, s);
  const hit = cands.find(c => c.key === key && c.pref) || cands.find(c => c.key === key);
  if (hit) {
    return { field, status: hit.pref ? 'exact' : 'alternate', correct: true, preferred, display: hit.display, given };
  }
  if (!strict) {
    let best = null;
    for (const c of cands) {
      if (c.key.length < FUZZY_MIN_LENGTH) continue;
      const d = editDistance(key, c.key);
      if (d <= maxEditDistance(c.key.length) && (!best || d < best.d)) best = { c, d };
    }
    if (best) return { field, status: 'fuzzy', correct: true, preferred, display: best.c.display, given };
  }
  return { field, status: 'incorrect', correct: false, preferred, display: preferred, given };
}
