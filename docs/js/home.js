// Home page: a rotating hero photo and four rotating feature tiles. Every photo shows its credit.
import { config } from './config.js';
import { h } from './dom.js';
import { shuffle } from './quiz.js';

const INTERVAL = 10000;
const TILES = [['foliage', 'Foliage'], ['bark', 'Bark'], ['flower', 'Flowers'], ['fruit', 'Fruit']];

function poolFor(data, feature, minRatio) {
  const out = [];
  for (const sp of data.species) {
    if (sp.in_course === 'listed' || sp.genus_level) continue;
    for (const p of (data.photos[sp.id] || {})[feature] || []) {
      if (p.width < 600 || p.width / p.height < minRatio) continue;
      out.push({ ...p, species: sp });
    }
  }
  return shuffle(out);
}

function creditText(p) {
  return `Photo: ${p.author}${p.license ? `, ${p.license}` : ''}`;
}

// One rotating photo. Two stacked images crossfade; the caption changes with the photo.
function slot(pool, { cls, caption }) {
  let i = -1;
  const a = h('img', { alt: '', class: 'on' });
  const b = h('img', { alt: '' });
  const tag = h('div', { class: 'tag' });
  const root = h('div', { class: `slot ${cls}` }, a, b, tag);
  let front = a, back = b;

  const show = (p, instant) => {
    const apply = () => {
      back.alt = `${p.species.common_names[0] || p.species.scientific_name}`;
      back.classList.add('on');
      front.classList.remove('on');
      [front, back] = [back, front];
      tag.replaceChildren(...caption(p));
    };
    if (instant) { back.onload = apply; } else { back.onload = apply; }
    back.src = config.imageBase + p.file;
  };
  const next = () => {
    if (!pool.length) return;
    i = (i + 1) % pool.length;
    show(pool[i]);
  };
  root.next = next;
  next();
  return root;
}

const sourceLink = p => (p.source_url
  ? h('a', { href: p.source_url, target: '_blank', rel: 'noopener', text: creditText(p) })
  : h('span', { text: creditText(p) }));

export function renderHome(data, onPick, heroIds = []) {
  const all0 = poolFor(data, 'form', 1.0);
  const picked = all0.filter(p => heroIds.includes(p.id));
  const heroPool = picked.length ? picked : all0;
  const hero = slot(heroPool, {
    cls: 'hero-slot',
    caption: p => [
      h('span', { class: 'tag-main' }, p.species.common_names[0] || p.species.scientific_name, ' ', h('i', { text: p.species.scientific_name })),
      h('span', { class: 'tag-sub' }, sourceLink(p)),
    ],
  });

  const tiles = TILES.map(([key, label]) => {
    const el = slot(poolFor(data, key, 0.75), {
      cls: 'tile-slot',
      caption: p => [
        h('span', { class: 'tag-main', text: label }),
        h('span', { class: 'tag-sub' }, `${p.species.common_names[0] || p.species.scientific_name} · `, sourceLink({ ...p, license: '' })),
      ],
    });
    const go = () => { onPick(key); window.location.hash = '#quiz'; };
    const link = h('div', { class: 'tile', role: 'link', tabindex: '0', 'aria-label': `Quiz on ${label.toLowerCase()}`,
      onclick: e => { if (!e.target.closest('.tag a')) go(); },
      onkeydown: e => { if (e.key === 'Enter') go(); } }, el);
    return { link, el };
  });

  const root = h('div', { class: 'home-grid' },
    hero,
    h('div', { class: 'side' },
      h('div', { class: 'btns' },
        h('a', { class: 'btn', href: '#quiz', text: 'Start a quiz' }),
        h('a', { class: 'btn outline', href: '#gallery', text: 'Browse species photos' })),
      h('div', { class: 'by-feature' }, tiles.map(t => t.link))));

  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const all = [hero, ...tiles.map(t => t.el)];
    let tick = 0;
    const timer = setInterval(() => {
      if (!root.isConnected) { clearInterval(timer); return; }
      if (document.hidden) return;
      tick++;
      all.forEach((s, n) => setTimeout(() => s.next(), n * 700));
    }, INTERVAL);
  }
  return root;
}
