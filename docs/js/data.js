import { config, showUnreviewed, useFixtures } from './config.js';

async function fetchJson(name, { optional = false } = {}) {
  try {
    const res = await fetch(config.dataBase + name, { cache: 'no-cache' });
    if (!res.ok) throw new Error(`${config.dataBase}${name} returned HTTP ${res.status}`);
    return await res.json();
  } catch (err) {
    if (optional) {
      console.warn(err.message);
      return null;
    }
    throw err;
  }
}

const str = v => (v === null || v === undefined ? '' : String(v).trim());
const strList = v => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);

export function normalizeSpecies(raw) {
  const list = Array.isArray(raw) ? raw : (raw && Array.isArray(raw.species) ? raw.species : []);
  return list
    .filter(r => r && str(r.scientific_name))
    .map(r => {
      const epithet = str(r.epithet);
      const synonyms = (Array.isArray(r.synonyms) ? r.synonyms : [])
        .map(x => (typeof x === 'string' ? x : (x && (x.name || x.scientific_name)) || ''))
        .map(str)
        .filter(Boolean);
      return {
        id: str(r.id) || str(r.scientific_name),
        scientific_name: str(r.scientific_name),
        genus: str(r.genus),
        epithet,
        infraspecific: str(r.infraspecific),
        genus_level: Boolean(r.genus_level) || !epithet,
        common_names: strList(r.common_names),
        family: str(r.family),
        family_alt: strList(r.family_alt),
        synonyms,
        in_course: ['bold', 'taught', 'listed', 'extra'].includes(r.in_course) ? r.in_course : 'listed',
        symbols: r.symbols ?? '',
      };
    });
}

// Only approved photos are used. Unreviewed ones need ?unreviewed=1.
// Missing optional fields are left out of the object (never 'undefined').
export function photoAllowed(p) {
  return p.status === 'approved' || (showUnreviewed && p.status === 'unreviewed');
}

const PHOTO_TEXT_FIELDS = ['title', 'description', 'author', 'credit', 'organization', 'license',
  'license_url', 'source_name', 'source_url', 'date_taken', 'acquired', 'status'];

export function normalizePhotos(raw) {
  const out = {};
  if (!raw || typeof raw !== 'object') return out;
  for (const [sid, byFeature] of Object.entries(raw)) {
    if (!byFeature || typeof byFeature !== 'object') continue;
    for (const [feature, list] of Object.entries(byFeature)) {
      if (!Array.isArray(list)) continue;
      const items = [];
      for (const p of list) {
        if (!p || !str(p.file) || !str(p.id)) continue;
        const item = { id: str(p.id), file: str(p.file), feature: str(p.feature) || feature, species_id: String(sid) };
        for (const k of PHOTO_TEXT_FIELDS) {
          const v = str(p[k]);
          if (v) item[k] = v;
        }
        if (!item.license) continue;
        if (!item.author) continue;
        if (!photoAllowed(item)) continue;
        items.push(item);
      }
      if (items.length) (out[sid] ??= {})[feature] = items;
    }
  }
  return out;
}

export async function loadData() {
  const [speciesRaw, photosRaw] = await Promise.all([
    fetchJson('species.json'),
    fetchJson('photos.json', { optional: true }),
  ]);
  const species = normalizeSpecies(speciesRaw);
  return { species, photos: normalizePhotos(photosRaw), fixtures: useFixtures };
}
