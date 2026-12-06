// Quiz session logic. No DOM.
import { FEATURES, MAX_PHOTOS_PER_FEATURE } from './config.js';
import { FIELDS, FIELD_LABELS, effectiveFields, preferredFor, candidatesFor, genusOf, gradeField } from './grade.js';
import { normalizeText, sciKey } from './normalize.js';

const DISTRACTORS = 3;

export function shuffle(arr) {
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export function defaultSettings(data) {
  return {
    pool: 'bold',
    family: '',
    genus: '',
    customIds: [],
    features: ['foliage', 'bark'],
    fields: [...FIELDS],
    qtype: 'written',
    order: 'sequential',
    length: 'all',
    customLength: 10,
    textOnly: false,
    prompt: 'common',
    strict: false,
  };
}

export function familyList(data) {
  return [...new Set(data.species.map(s => s.family).filter(Boolean))].sort();
}

export function genusList(data) {
  return [...new Set(data.species.map(s => s.genus).filter(Boolean))].sort();
}

// Course collection = bold species, plus species the instructor teaches that are not bold or not on the master list.
export function poolFor(settings, data) {
  const { species } = data;
  switch (settings.pool) {
    case 'bold':
      return species.filter(s => s.in_course !== 'listed');
    case 'family':
      return species.filter(s => s.family === settings.family);
    case 'genus':
      return species.filter(s => s.genus === settings.genus);
    case 'custom': {
      const ids = new Set(settings.customIds || []);
      return species.filter(s => ids.has(s.id));
    }
    default:
      return species.slice();
  }
}

// Up to MAX_PHOTOS_PER_FEATURE photos per ticked feature, distinct photo ids, random order.
export function galleryFor(s, features, data) {
  const byFeature = data.photos[s.id] || {};
  const groups = [];
  for (const f of FEATURES) {
    if (!features.includes(f.key)) continue;
    const list = byFeature[f.key];
    if (!list || !list.length) continue;
    const seen = new Set();
    const unique = list.filter(p => {
      if (seen.has(p.id)) return false;
      seen.add(p.id);
      return true;
    });
    groups.push({ key: f.key, label: f.label, items: shuffle(unique).slice(0, MAX_PHOTOS_PER_FEATURE) });
  }
  return groups;
}

// Custom species lists: CSV with the master-list scientific name first. Matches names, accepted synonyms or ids.
export function listToCsv(ids, data) {
  const q = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const chosen = new Set(ids);
  const rows = data.species.filter(s => chosen.has(s.id))
    .map(s => [q(s.scientific_name), q((s.common_names || [])[0] || '')].join(','));
  return ['scientific_name,common_name', ...rows].join('\r\n') + '\r\n';
}

function csvCells(line) {
  const out = [];
  let cur = '', inQ = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (inQ) {
      if (c === '"' && line[i + 1] === '"') { cur += '"'; i++; }
      else if (c === '"') inQ = false;
      else cur += c;
    } else if (c === '"') inQ = true;
    else if (c === ',' || c === '\t') { out.push(cur); cur = ''; }
    else cur += c;
  }
  out.push(cur);
  return out.map(x => x.trim());
}

export function csvToList(text, data) {
  const index = new Map();
  const add = (k, id) => { k = String(k || '').trim().toLowerCase(); if (k && !index.has(k)) index.set(k, id); };
  for (const s of data.species) add(s.scientific_name, s.id);
  for (const s of data.species) {
    add(s.id, s.id);
    for (const syn of s.synonyms || []) add(typeof syn === 'string' ? syn : syn.name, s.id);
  }
  const ids = new Set();
  const unmatched = [];
  const lines = String(text).replace(/^\uFEFF/, '').split(/\r?\n/).filter(l => l.trim());
  lines.forEach((line, i) => {
    const cells = csvCells(line);
    if (i === 0 && /^scientific[_ ]?name$/i.test(cells[0])) return;
    const hit = cells.map(c => index.get(c.toLowerCase())).find(Boolean);
    if (hit) ids.add(hit);
    else if (cells[0]) unmatched.push(cells[0]);
  });
  return { ids: [...ids], unmatched };
}

export function poolInfo(settings, data) {
  const pool = poolFor(settings, data);
  const skippable = settings.textOnly
    ? 0
    : pool.filter(s => galleryFor(s, settings.features, data).length === 0).length;
  return { pool, poolSize: pool.length, skippable };
}

// Text-only quiz: you are given one name and answer the other. Family can be added either way.
// Given a common name: genus, epithet or full scientific name. Given a scientific name: the common name.
export function textAllowed(given) {
  return given === 'sci' ? ['common', 'family'] : ['family', 'genus', 'epithet', 'sci'];
}

// Returns an error message, or '' when the settings can start a session.
export function validate(settings, data) {
  if (!data.species.length) return 'No species data is loaded yet.';
  if (!settings.textOnly && !settings.features.length) return 'Tick at least one photo feature, or choose Text only.';
  if (!settings.fields.length) return 'Tick at least one answer field.';
  if (settings.textOnly) {
    const picked = settings.fields.filter(f => textAllowed(settings.prompt).includes(f));
    if (settings.prompt === 'sci' && !picked.includes('common')) return 'Given a scientific name, you answer with the common name. Tick Common name.';
    if (settings.prompt === 'common' && !picked.some(f => f === 'genus' || f === 'epithet' || f === 'sci')) {
      return 'Given a common name, tick at least one of genus, specific epithet or full scientific name.';
    }
  }
  if (settings.length === 'custom' && !(Number(settings.customLength) >= 1)) return 'Enter a session length of 1 or more.';
  const info = poolInfo(settings, data);
  if (!info.poolSize) return settings.pool === 'custom' ? 'Your list is empty. Tick species or upload a list.' : 'No species in this pool.';
  if (!settings.textOnly && info.skippable === info.poolSize) {
    return 'None of the species in this pool has photos for the chosen features. Try other features or Text only.';
  }
  return '';
}

export function weightFor(s, progress) {
  const p = progress[s.id];
  if (!p || !p.seen) return 1.5;
  return 1 + 2 * (p.missed || 0) + 3 * (1 - (p.correct || 0) / p.seen);
}

function orderItems(items, order, progress) {
  if (order === 'shuffled') return shuffle(items);
  if (order === 'missed') {
    return items
      .map(it => ({ it, k: -Math.log(Math.max(Math.random(), 1e-9)) / weightFor(it.s, progress) }))
      .sort((a, b) => a.k - b.k)
      .map(x => x.it);
  }
  return items;
}

function lengthLimit(settings) {
  if (settings.length === 'all') return Infinity;
  if (settings.length === 'custom') return Math.max(1, Math.floor(Number(settings.customLength) || 1));
  return Number(settings.length) || Infinity;
}

// Options for a multiple-choice field. Same genus or family first, then the rest.
export function buildOptions(field, target, pool, all) {
  const correct = preferredFor(field, target);
  if (!correct) return null;
  const correctKeys = new Set(candidatesFor(field, target).map(c => c.key));
  const g = genusOf(target);
  const sameGenus = [];
  const sameFamily = [];
  const rest = [];
  for (const x of shuffle(pool)) {
    if (x.id === target.id) continue;
    if (genusOf(x) === g) sameGenus.push(x);
    else if (target.family && x.family === target.family) sameFamily.push(x);
    else rest.push(x);
  }
  const ordered = [...sameGenus, ...sameFamily, ...rest, ...shuffle(all)];
  const valueOf = x => (field === 'common' ? (x.common_names || [])[0] || '' : preferredFor(field, x));
  const keyOf = v => (field === 'sci' ? sciKey(v) : normalizeText(v));
  const seen = new Set(correctKeys);
  const wrong = [];
  for (const x of ordered) {
    if (wrong.length >= DISTRACTORS) break;
    const v = valueOf(x);
    if (!v) continue;
    const k = keyOf(v);
    if (!k || seen.has(k)) continue;
    seen.add(k);
    wrong.push(v);
  }
  return shuffle([{ value: correct, correct: true }, ...wrong.map(v => ({ value: v, correct: false }))]);
}

function buildQuestion(s, gallery, settings, data, pool) {
  let fields = effectiveFields(settings.fields, s);
  let prompt = null;
  if (settings.textOnly) {
    const p = settings.prompt === 'sci' ? 'sci' : 'common';
    const text = p === 'sci' ? s.scientific_name : (preferredFor('common', s) || s.scientific_name);
    prompt = { label: p === 'sci' ? 'Scientific name' : 'Common name', text };
    fields = fields.filter(f => textAllowed(p).includes(f));
    if (!fields.length) fields = p === 'sci' ? ['common'] : ['sci'];
  }
  return {
    species: s,
    gallery,
    prompt,
    fields: fields.map(field => {
      const options = settings.qtype === 'mc' ? buildOptions(field, s, pool, data.species) : null;
      return { field, label: FIELD_LABELS[field], mc: options ? { options } : null };
    }),
  };
}

// options.ids restricts the pool (used by Retry missed).
export function buildSession(settings, data, progress, options = {}) {
  const pool = options.ids
    ? data.species.filter(s => options.ids.includes(s.id))
    : poolFor(settings, data);
  let skipped = 0;
  let eligible = [];
  for (const s of pool) {
    let gallery = [];
    if (!settings.textOnly) {
      gallery = galleryFor(s, settings.features, data);
      if (!gallery.length) {
        skipped++;
        continue;
      }
    }
    eligible.push({ s, gallery });
  }
  eligible = orderItems(eligible, settings.order, progress);
  const chosen = eligible.slice(0, lengthLimit(settings));
  const questions = chosen.map(({ s, gallery }) => buildQuestion(s, gallery, settings, data, pool));
  return { settings, questions, skipped, poolSize: pool.length, results: [], index: 0, current: null, phase: 'question' };
}

// Grade all fields of one question. answers: field -> text, or option index for multiple choice.
export function gradeQuestion(question, answers, strict) {
  const results = question.fields.map(f => {
    if (f.mc) {
      const idx = Number(answers[f.field]);
      const opt = Number.isInteger(idx) && idx >= 0 ? f.mc.options[idx] : null;
      const right = f.mc.options.find(o => o.correct);
      let status = 'blank';
      if (opt) status = opt.correct ? 'exact' : 'incorrect';
      return {
        field: f.field,
        status,
        correct: Boolean(opt && opt.correct),
        preferred: right.value,
        display: right.value,
        given: opt ? opt.value : '',
      };
    }
    return gradeField(f.field, answers[f.field] ?? '', question.species, { strict });
  });
  return { results, correct: results.every(r => r.correct) };
}

export function recordResult(progress, sid, fully) {
  const p = progress[sid] || { seen: 0, correct: 0, missed: 0 };
  p.seen++;
  if (fully) p.correct++;
  else {
    p.missed++;
    p.lastMissed = new Date().toISOString();
  }
  progress[sid] = p;
  return progress;
}

export function summarize(session) {
  const asked = {};
  const correct = {};
  let fully = 0;
  for (const r of session.results) {
    for (const f of r.fields) {
      asked[f.field] = (asked[f.field] || 0) + 1;
      if (f.correct) correct[f.field] = (correct[f.field] || 0) + 1;
    }
    if (r.correct) fully++;
  }
  return {
    answered: session.results.length,
    fully,
    asked,
    correct,
    missed: session.results.filter(r => !r.correct),
  };
}

export { FIELDS, FIELD_LABELS };
