// Photo viewer: one tab per ticked feature, previous/next, swipe on touch, n of N counter.
import { h } from './dom.js';
import { config } from './config.js';

export function createGallery(groups) {
  let gi = 0;
  let pi = 0;

  const root = h('div', { class: 'gallery' });
  const img = h('img', { class: 'gallery-img', loading: 'lazy', decoding: 'async' });
  const missing = h('p', { class: 'note gallery-missing', hidden: true, text: 'This photo could not be loaded.' });
  const counter = h('span', { class: 'gallery-count', 'aria-live': 'polite' });
  const prev = h('button', { type: 'button', text: 'Previous photo', onclick: () => step(-1) });
  const next = h('button', { type: 'button', text: 'Next photo', onclick: () => step(1) });
  const stage = h('figure', { class: 'gallery-stage' }, img, missing);
  const nav = h('div', { class: 'gallery-nav' }, prev, counter, next);

  img.addEventListener('load', () => { missing.hidden = true; });
  img.addEventListener('error', () => { missing.hidden = false; });

  const tabButtons = groups.map((g, i) => h('button', {
    type: 'button',
    'aria-pressed': 'false',
    text: `${g.label} (${g.items.length})`,
    onclick: () => select(i),
  }));

  function show() {
    const g = groups[gi];
    const item = g.items[pi];
    const n = g.items.length;
    img.alt = `Photo ${pi + 1} of ${n}, ${g.label.toLowerCase()}`;
    img.src = config.imageBase + encodeURI(item.file);
    counter.textContent = `${pi + 1} of ${n}`;
    prev.disabled = n < 2;
    next.disabled = n < 2;
    tabButtons.forEach((b, i) => b.setAttribute('aria-pressed', String(i === gi)));
  }

  function step(d) {
    const n = groups[gi].items.length;
    pi = (pi + d + n) % n;
    show();
  }

  function select(i) {
    gi = i;
    pi = 0;
    show();
  }

  let x0 = null;
  let y0 = null;
  stage.addEventListener('touchstart', e => {
    x0 = e.touches[0].clientX;
    y0 = e.touches[0].clientY;
  }, { passive: true });
  stage.addEventListener('touchend', e => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0;
    const dy = e.changedTouches[0].clientY - y0;
    x0 = null;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) step(dx < 0 ? 1 : -1);
  }, { passive: true });

  if (groups.length > 1) {
    root.append(h('div', { class: 'gallery-tabs', role: 'group', 'aria-label': 'Photo features' }, tabButtons));
  }
  root.append(stage, nav);
  show();
  return root;
}
