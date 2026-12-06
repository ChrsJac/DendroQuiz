// Runtime configuration. Paths are relative to site/ (where index.html lives),
// so the site works under a GitHub Pages subpath.
const params = new URLSearchParams(window.location.search);

export const useFixtures = params.get('fixtures') === '1';
// Unreviewed photos are hidden unless the URL carries ?unreviewed=1.
export const showUnreviewed = params.get('unreviewed') === '1';

export const config = {
  imageBase: useFixtures ? 'dev/fixtures/images/' : 'images/',
  dataBase: useFixtures ? 'dev/fixtures/' : 'data/',
  storageKeys: { settings: 'dendroquiz.settings.v1', progress: 'dendroquiz.progress.v1' },
};

export const FEATURES = [
  { key: 'foliage', label: 'Foliage' },
  { key: 'bark', label: 'Bark' },
  { key: 'twig', label: 'Twig' },
  { key: 'bud', label: 'Bud' },
  { key: 'flower', label: 'Flower' },
  { key: 'fruit', label: 'Fruit' },
  { key: 'form', label: 'Growth form' },
];

export const FEATURE_LABELS = Object.fromEntries(FEATURES.map(f => [f.key, f.label]));

export const MAX_PHOTOS_PER_FEATURE = 4;
