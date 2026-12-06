// Rendering. All text goes in through h() (textContent), so data never becomes markup.
import { FEATURES, FEATURE_LABELS, config } from './config.js';
import { h } from './dom.js';
import { FIELDS, FIELD_LABELS, candidatesFor } from './grade.js';
import { familyList, genusList, poolInfo, validate, summarize, textAllowed, listToCsv, csvToList } from './quiz.js';
import { createGallery } from './gallery.js';

const POOLS = [
  ['bold', 'Course collection'],
  ['everything', 'All species on the master list'],
  ['family', 'One family'],
  ['genus', 'One genus'],
  ['custom', 'My own list'],
];
const QTYPES = [['written', 'Written answers'], ['mc', 'Multiple choice (4 options per field)']];
const ORDERS = [
  ['sequential', 'Sequential (as listed)'],
  ['shuffled', 'Shuffled'],
  ['missed', 'Prioritize missed (weighted by your history)'],
];
const LENGTHS = [['all', 'All in pool'], ['10', '10 questions'], ['20', '20 questions'], ['50', '50 questions'], ['custom', 'Custom']];
const PROMPTS = [['common', 'a common name (answer with the scientific name)'], ['sci', 'a scientific name (answer with the common name)']];

function heading(text) {
  return h('h2', { tabindex: '-1', 'data-focus': true, text });
}

export function renderError(err) {
  return h('div', { class: 'msg', role: 'alert' },
    h('p', { text: 'The species data could not be loaded.' }),
    h('p', { class: 'note', text: err && err.message ? err.message : String(err) }),
    h('p', { class: 'note', text: 'This page needs to be served over http, for example: python3 -m http.server from the site folder. Opening the file directly will not load the data.' }),
  );
}

export function renderConfigure(initial, data, progress, handlers) {
  let s = { ...initial };
  const refs = { pool: [], feat: [], fields: [], qtype: [], order: [], length: [] };

  const set = patch => {
    s = { ...s, ...patch };
    handlers.onChange(s);
    refresh();
  };

  const radios = (name, options, key, list) => options.map(([v, label]) => {
    const id = `${name}-${v}`;
    const input = h('input', { type: 'radio', name, id, value: v, checked: s[key] === v || undefined, onchange: () => set({ [key]: v }) });
    list.push(input);
    return h('div', { class: 'choice' }, input, h('label', { for: id, text: label }));
  });

  const checks = (prefix, options, key, list, onChange) => options.map(([v, label]) => {
    const id = `${prefix}-${v}`;
    const input = h('input', { type: 'checkbox', id, value: v, checked: s[key].includes(v) || undefined, onchange: () => onChange(list) });
    list.push(input);
    return h('div', { class: 'choice' }, input, h('label', { for: id, text: label }));
  });

  const opts = (list, cur) => list.map(x => h('option', { value: x, selected: x === cur || undefined, text: x }));
  const families = familyList(data), genera = genusList(data);
  if (!families.includes(s.family)) s.family = families[0] || '';
  if (!genera.includes(s.genus)) s.genus = genera[0] || '';
  refs.family = h('select', { id: 'pick-family', 'aria-label': 'Family', onchange: e => set({ family: e.target.value }) }, opts(families, s.family));
  refs.genus = h('select', { id: 'pick-genus', 'aria-label': 'Genus', onchange: e => set({ genus: e.target.value }) }, opts(genera, s.genus));
  refs.customNum = h('input', {
    type: 'number', id: 'len-custom', min: '1', step: '1', value: String(s.customLength),
    onchange: e => {
      const v = Math.max(1, Math.floor(Number(e.target.value) || 1));
      set({ customLength: v, length: 'custom' });
    },
  });
  refs.promptSel = h('select', { id: 'prompt', onchange: e => {
    const p = e.target.value;
    const f = new Set(s.fields);
    if (p === 'sci') f.add('common');
    else if (![...f].some(x => x === 'genus' || x === 'epithet' || x === 'sci')) { f.add('genus'); f.add('epithet'); }
    set({ prompt: p, fields: [...f] });
  } },
    PROMPTS.map(([v, l]) => h('option', { value: v, selected: v === s.prompt || undefined, text: l })));
  refs.promptWrap = h('div', { class: 'field' }, h('label', { for: 'prompt', text: 'I am given' }), refs.promptSel);
  refs.listEditor = buildListEditor(() => s, data, ids => set({ customIds: ids }));
  refs.count = h('p', { class: 'note', 'aria-live': 'polite' });
  refs.msg = h('p', { class: 'msg-line', role: 'status' });

  const onFeat = list => set({ features: list.filter(i => i.checked).map(i => i.value) });
  const onField = list => set({ fields: list.filter(i => i.checked).map(i => i.value) });

  const form = h('form', {
    class: 'config',
    onsubmit: e => {
      e.preventDefault();
      const err = validate(s, data) || handlers.onStart(s);
      refs.msg.textContent = err || '';
    },
  },
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-1' },
      h('h3', { id: 'cfg-1', text: 'Species pool' }),
      radios('pool', POOLS, 'pool', refs.pool).map((el, i) => {
        const key = POOLS[i][0];
        if (key === 'family') return h('div', {}, el, h('div', { class: 'pick' }, refs.family));
        if (key === 'genus') return h('div', {}, el, h('div', { class: 'pick' }, refs.genus));
        if (key === 'custom') return h('div', {}, el, refs.listEditor);
        return el;
      }),
      refs.count),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-2' },
      h('h3', { id: 'cfg-2', text: 'Mode' }),
      h('div', { class: 'choice' },
        h('input', { type: 'checkbox', id: 'text-only', checked: s.textOnly || undefined, onchange: e => set({ textOnly: e.target.checked }) }),
        h('label', { for: 'text-only', text: 'Text only (no photos)' })),
      refs.promptWrap),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-3' },
      h('h3', { id: 'cfg-3', text: 'Photos of' }),
      checks('feat', FEATURES.map(f => [f.key, f.label]), 'features', refs.feat, onFeat)),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-4' },
      h('h3', { id: 'cfg-4', text: 'Answer with' }),
      checks('field', FIELDS.map(f => [f, FIELD_LABELS[f]]), 'fields', refs.fields, onField),
      h('p', { class: 'note', text: 'Genus-level species (spp.) ask only genus and common name.' })),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-5' },
      h('h3', { id: 'cfg-5', text: 'Question type' }),
      radios('qtype', QTYPES, 'qtype', refs.qtype)),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-6' },
      h('h3', { id: 'cfg-6', text: 'Order' }),
      radios('order', ORDERS, 'order', refs.order)),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-7' },
      h('h3', { id: 'cfg-7', text: 'Session length' }),
      LENGTHS.map(([v, label]) => {
        const id = `length-${v}`;
        const input = h('input', { type: 'radio', name: 'length', id, value: v, checked: s.length === v || undefined, onchange: () => set({ length: v }) });
        refs.length.push(input);
        if (v !== 'custom') return h('div', { class: 'choice' }, input, h('label', { for: id, text: label }));
        return h('div', { class: 'choice' }, input, h('label', { for: id, text: label }), refs.customNum);
      })),
    h('div', { class: 'cfg', role: 'group', 'aria-labelledby': 'cfg-8' },
      h('h3', { id: 'cfg-8', text: 'Spelling' }),
      h('div', { class: 'choice' },
        h('input', { type: 'checkbox', id: 'strict', checked: s.strict || undefined, onchange: e => set({ strict: e.target.checked }) }),
        h('label', { for: 'strict', text: 'Strict spelling (no near-miss matches)' }))),
    h('div', { class: 'row' }, h('button', { type: 'submit', class: 'primary', text: 'Start session' })),
    refs.msg,
  );

  form.querySelectorAll('.cfg').forEach(sec => {
    const body = h('div', { class: 'cfg-body' });
    while (sec.children.length > 1) body.append(sec.children[1]);
    sec.append(body);
  });

  refs.feat.forEach(i => { i.disabled = false; });

  function refresh() {
    const info = poolInfo(s, data);
    let text = `${info.poolSize} species in pool.`;
    if (!s.textOnly && info.skippable) text += ` ${info.skippable} with no photos for the chosen features will be skipped.`;
    refs.count.textContent = text;
    refs.family.disabled = s.pool !== 'family';
    refs.genus.disabled = s.pool !== 'genus';
    refs.listEditor.hidden = s.pool !== 'custom';
    refs.listEditor.sync();
    refs.feat.forEach(i => { i.disabled = s.textOnly; });
    refs.promptWrap.hidden = !s.textOnly;
    const allowed = s.textOnly ? textAllowed(s.prompt) : null;
    refs.fields.forEach(i => { i.checked = s.fields.includes(i.value); i.disabled = allowed ? !allowed.includes(i.value) : false; });
    refs.customNum.disabled = s.length !== 'custom';
    refs.length.forEach(i => { i.checked = i.value === s.length; });
    refs.msg.textContent = '';
  }

  const clear = h('button', {
    type: 'button',
    text: 'Clear my data',
    onclick: () => handlers.onClear(),
  });

  const wrap = h('div', {},
    heading('Quiz setup'),
    form,
    h('section', { class: 'mydata' },
      h('h3', { text: 'My data' }),
      h('p', { class: 'note', text: `Progress is stored only in this browser: ${Object.keys(progress).length} species recorded.` }),
      clear));
  refresh();
  return wrap;
}

// Search + checkbox list, with CSV download and upload so a list can be reused.
function buildListEditor(getS, data, onIds) {
  const search = h('input', { type: 'search', id: 'list-search', placeholder: 'Search by common or scientific name', 'aria-label': 'Search species' });
  const status = h('p', { class: 'note', role: 'status', 'aria-live': 'polite' });
  const rows = data.species.map(sp => {
    const box = h('input', { type: 'checkbox', id: `lp-${sp.id}`, value: sp.id });
    const text = `${sp.scientific_name} ${(sp.common_names || []).join(' ')}`.toLowerCase();
    const el = h('div', { class: 'choice' }, box,
      h('label', { for: `lp-${sp.id}` }, h('i', { text: sp.scientific_name }), (sp.common_names || [])[0] ? ` (${sp.common_names[0]})` : ''));
    return { sp, box, el, text };
  });
  const listBox = h('div', { class: 'list-pick', role: 'group', 'aria-label': 'Species' }, rows.map(r => r.el));
  const checked = () => rows.filter(r => r.box.checked).map(r => r.sp.id);
  const commit = () => onIds(checked());
  let note = '';
  rows.forEach(r => r.box.addEventListener('change', () => { note = ''; commit(); }));
  const filter = () => {
    const q = search.value.trim().toLowerCase();
    rows.forEach(r => { r.el.hidden = Boolean(q) && !r.text.includes(q); });
  };
  search.addEventListener('input', filter);
  const visible = () => rows.filter(r => !r.el.hidden);
  const bulk = (rowsToSet, v) => { rowsToSet.forEach(r => { r.box.checked = v; }); commit(); };
  const download = () => {
    const blob = new Blob([listToCsv(checked(), data)], { type: 'text/csv' });
    const a = h('a', { href: URL.createObjectURL(blob), download: 'dendroquiz-species-list.csv' });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const file = h('input', { type: 'file', accept: '.csv,.txt,text/csv,text/plain', hidden: true, 'aria-label': 'Upload a species list' });
  file.addEventListener('change', async () => {
    const f = file.files && file.files[0];
    if (!f) return;
    const { ids, unmatched } = csvToList(await f.text(), data);
    rows.forEach(r => { r.box.checked = ids.includes(r.sp.id); });
    note = `Loaded ${ids.length} species.` + (unmatched.length ? ` Not recognized: ${unmatched.slice(0, 8).join(', ')}${unmatched.length > 8 ? '…' : ''}.` : '');
    commit();
    file.value = '';
  });
  const wrap = h('div', { class: 'list-editor' },
    search,
    h('div', { class: 'row list-tools' },
      h('button', { type: 'button', text: 'Select shown', onclick: () => bulk(visible(), true) }),
      h('button', { type: 'button', text: 'Clear shown', onclick: () => bulk(visible(), false) }),
      h('button', { type: 'button', text: 'Download list', onclick: download }),
      h('button', { type: 'button', text: 'Upload list', onclick: () => file.click() }),
      file),
    listBox, status);
  wrap.sync = () => {
    const chosen = new Set(getS().customIds || []);
    rows.forEach(r => { r.box.checked = chosen.has(r.sp.id); });
    status.textContent = note || `${chosen.size} selected.`;
  };
  return wrap;
}

function answerField(f, given, graded) {
  if (f.mc) {
    return h('fieldset', { class: 'field' },
      h('legend', { text: f.label }),
      f.mc.options.map((o, i) => {
        const id = `mc-${f.field}-${i}`;
        return h('div', { class: 'choice' },
          h('input', { type: 'radio', name: `mc-${f.field}`, id, value: String(i), checked: given === i || undefined, disabled: graded || undefined }),
          h('label', { for: id, text: o.value }));
      }));
  }
  const id = `ans-${f.field}`;
  return h('div', { class: 'field' },
    h('label', { for: id, text: f.label }),
    h('input', {
      type: 'text', id, name: f.field, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
      value: graded ? (given || '') : undefined, disabled: graded || undefined,
    }));
}

const STATUS_TEXT = {
  exact: () => 'Correct.',
  alternate: () => 'Correct (accepted alternate name).',
  fuzzy: r => `Correct, check spelling: ${r.display}`,
  incorrect: () => 'Incorrect.',
  blank: () => 'No answer.',
};

// Correct answer(s). Common names: every name. Other fields: the answer, then any justifiable alternates.
function answerLines(field, species) {
  const seen = new Set();
  const uniq = list => list.filter(x => { const k = x.toLowerCase(); if (seen.has(k)) return false; seen.add(k); return true; });
  const cands = candidatesFor(field, species).filter(c => !c.optional);
  const names = uniq(field === 'common' ? cands.map(c => c.display) : cands.filter(c => c.pref).map(c => c.display));
  const alts = field === 'common' ? [] : uniq(cands.filter(c => !c.pref).map(c => c.display));
  const lines = [h('span', { class: 'fb-pref', text: `${field === 'common' && names.length > 1 ? 'Common names' : 'Answer'}: ${names.join('; ')}` })];
  if (alts.length) lines.push(h('span', { class: 'fb-pref', text: `Alternate: ${alts.join('; ')}` }));
  return lines;
}

export function renderQuestion(view) {
  const { question: q, number, total, current, onSubmit, onNext, onEnd } = view;
  const graded = current ? current.graded : null;
  const answers = current ? current.answers : {};

  const top = h('div', { class: 'q-top' },
    heading(`Question ${number} of ${total}`),
    h('button', { type: 'button', class: 'linkbtn', text: 'End session', onclick: onEnd }));

  const media = q.gallery.length
    ? createGallery(q.gallery)
    : h('p', { class: 'prompt' },
      h('span', { class: 'prompt-label', text: q.prompt ? q.prompt.label : '' }),
      h('span', { class: 'prompt-text', text: q.prompt ? q.prompt.text : '' }));

  const form = h('form', {
    class: 'answers',
    novalidate: true,
    onsubmit: e => {
      e.preventDefault();
      const values = {};
      for (const f of q.fields) {
        if (f.mc) {
          const checked = form.querySelector(`input[name="mc-${f.field}"]:checked`);
          values[f.field] = checked ? Number(checked.value) : -1;
        } else {
          values[f.field] = form.querySelector(`#ans-${f.field}`).value;
        }
      }
      onSubmit(values);
    },
  },
    q.fields.map(f => answerField(f, answers[f.field], graded)),
    graded ? null : h('div', { class: 'row' }, h('button', { type: 'submit', class: 'primary', text: 'Check answer' })));

  const side = [form];

  if (graded) {
    const feedback = h('section', { class: 'feedback', 'aria-label': 'Feedback' },
      h('h3', { tabindex: '-1', 'data-focus': true, text: graded.correct ? 'All fields correct' : 'Check the answers below' }),
      graded.results.map(r => h('div', { class: 'fb-row' },
        h('span', { class: 'fb-field', text: FIELD_LABELS[r.field] }),
        h('span', { class: 'fb-status', text: (STATUS_TEXT[r.status] || STATUS_TEXT.incorrect)(r) }),
        h('span', { class: 'fb-given', text: r.given ? `Your answer: ${r.given}` : 'Your answer: (none)' }),
        answerLines(r.field, q.species))));
    side.push(feedback);

    if (q.gallery.length) {
      side.push(h('p', {}, h('a', { href: `#gallery/${q.species.id}`, target: '_blank', rel: 'noopener', text: 'All photos of this species' })));
    }
    side.push(h('div', { class: 'row' },
      h('button', { type: 'button', class: 'primary', text: number < total ? 'Next question' : 'See summary', onclick: onNext })));
  }
  return h('div', { class: 'question' }, top, h('div', { class: 'q-body' }, media, h('div', { class: 'q-side' }, side)));
}

export function renderSummary(session, handlers) {
  const sum = summarize(session);
  const total = session.questions.length;
  const missedIds = sum.missed.map(r => r.species.id);
  const skipped = session.skipped
    ? h('p', { class: 'note', text: `${session.skipped} species skipped: no photos for the selected features.` })
    : null;
  const table = sum.answered
    ? h('table', {},
      h('thead', {}, h('tr', {}, h('th', { text: 'Field' }), h('th', { text: 'Correct' }), h('th', { text: 'Asked' }))),
      h('tbody', {}, FIELDS.filter(f => sum.asked[f]).map(f => h('tr', {},
        h('td', { text: FIELD_LABELS[f] }),
        h('td', { text: String(sum.correct[f] || 0) }),
        h('td', { text: String(sum.asked[f]) })))))
    : h('p', { text: 'No questions were answered.' });

  return h('div', { class: 'summary' },
    heading('Session summary'),
    h('p', { text: `Answered ${sum.answered} of ${total}. Fully correct: ${sum.fully}.` }),
    sum.answered < total ? h('p', { class: 'note', text: `${total - sum.answered} not answered and not counted.` }) : null,
    skipped,
    table,
    h('h3', { text: `Missed species (${sum.missed.length})` }),
    sum.missed.length
      ? h('ul', { class: 'missed' }, sum.missed.map(r => h('li', {},
        h('em', { text: r.species.scientific_name }),
        r.species.common_names.length ? ` (${r.species.common_names[0]})` : '',
        h('span', { class: 'note', text: `: missed ${r.fields.filter(f => !f.correct).map(f => FIELD_LABELS[f.field]).join(', ')}` }))))
      : h('p', { text: 'None missed.' }),
    h('div', { class: 'row' },
      h('button', { type: 'button', class: 'primary', text: `Retry missed (${missedIds.length})`, disabled: missedIds.length ? undefined : true, onclick: () => handlers.onRetry(missedIds) }),
      h('button', { type: 'button', text: 'New session', onclick: handlers.onNew })));
}

// Species gallery: pick a species, see all of its photos by feature, each with its citation.
function citation(item) {
  const bits = [];
  if (item.author) bits.push(item.author);
  if (item.title) bits.push(`\u201c${item.title}\u201d`);
  const src = item.source_name || 'source';
  const parts = [bits.join(', ')];
  parts.push(item.source_url ? h('a', { href: item.source_url, target: '_blank', rel: 'noopener', text: src }) : src);
  if (item.license) parts.push(item.license_url ? h('a', { href: item.license_url, target: '_blank', rel: 'noopener', text: item.license }) : item.license);
  if (item.date_taken) parts.push(String(item.date_taken).slice(0, 10));
  const out = [];
  parts.filter(Boolean).forEach((p, i) => { if (i) out.push('. '); out.push(p); });
  out.push('.');
  return out;
}

function speciesName(s) {
  return [h('em', { text: s.scientific_name }), s.common_names.length ? `, ${s.common_names[0]}` : ''];
}

export function renderGallery(data, speciesId) {
  const withPhotos = data.species.filter(s => data.photos[s.id] && FEATURES.some(f => (data.photos[s.id][f.key] || []).length));
  const s = speciesId ? data.species.find(x => x.id === speciesId) : null;
  if (s) {
    const byFeature = data.photos[s.id] || {};
    const sections = FEATURES.filter(f => (byFeature[f.key] || []).length).map(f =>
      h('section', { class: 'feature-group' },
        h('h3', { text: f.label }),
        h('div', { class: 'photo-grid' }, byFeature[f.key].map(item =>
          h('figure', { class: 'photo', id: `photo-${item.id}` },
            h('img', { src: config.imageBase + item.file, alt: `${f.label}, ${s.scientific_name}`, loading: 'lazy' }),
            h('figcaption', {}, citation(item)))))));
    const jump = FEATURES.filter(f => (byFeature[f.key] || []).length).map(f =>
      h('a', { href: `#gallery/${s.id}`, onclick: e => { e.preventDefault(); document.getElementById(`feat-${f.key}`).scrollIntoView(); }, text: f.label }));
    sections.forEach((sec, i) => { sec.id = `feat-${FEATURES.filter(f => (byFeature[f.key] || []).length)[i].key}`; });
    return h('div', { class: 'gallery-page' },
      h('p', {}, h('a', { href: '#gallery', text: 'All species' })),
      h('h2', { tabindex: '-1', 'data-focus': true }, speciesName(s)),
      jump.length > 1 ? h('nav', { class: 'jump', 'aria-label': 'Jump to feature' }, jump) : null,
      sections.length ? sections : h('p', { text: 'No photos for this species yet.' }));
  }
  const cover = sp => {
    const by = data.photos[sp.id];
    for (const k of ['foliage', 'form', 'bark', 'flower', 'fruit', 'bud', 'twig']) if (by[k] && by[k].length) return by[k][0];
    return null;
  };
  const list = h('ul', { class: 'species-grid' }, withPhotos.map(sp => {
    const c = cover(sp);
    const li = h('li', {}, h('a', { href: `#gallery/${sp.id}` },
      c ? h('img', { src: config.imageBase + c.file, alt: '', loading: 'lazy' }) : null,
      h('span', { class: 'tile-name' }, speciesName(sp))));
    li.dataset.search = [sp.scientific_name, ...sp.common_names].join(' ').toLowerCase();
    return li;
  }));
  const search = h('input', {
    type: 'search', id: 'gallery-search', autocomplete: 'off',
    oninput: e => {
      const q = e.target.value.trim().toLowerCase();
      list.querySelectorAll('li').forEach(li => { li.hidden = q && !li.dataset.search.includes(q); });
    },
  });
  return h('div', { class: 'gallery-page' },
    heading('Species photos'),
    withPhotos.length
      ? [h('div', { class: 'field' }, h('label', { for: 'gallery-search', text: 'Find a species' }), search), list]
      : h('p', { text: 'No photos are loaded yet.' }));
}

export function renderAbout() {
  return h('div', { class: 'about' },
    heading('About'),
    h('p', {}, 'DendroQuiz is a tool designed for FO 2113. If you would like to submit photos or notice any error, please contact ',
      h('a', { href: 'mailto:jcj479@msstate.edu', text: 'jcj479@msstate.edu' }), '.'),
    h('p', {}, 'Photo credits are listed on the ', h('a', { href: '#gallery', text: 'species photos' }), ' pages.'));
}
