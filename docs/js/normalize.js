// Pure text helpers. No DOM.
export const FUZZY_MIN_LENGTH = 4;

// Rank and hybrid markers that are optional in scientific-name matching.
const RANK_MARKERS = new Set(['var', 'subsp', 'ssp', 'subspecies', 'f', 'fo', 'forma', 'cv', 'x']);

// Lowercase, strip diacritics and apostrophes, turn hyphens and punctuation into single spaces.
export function normalizeText(input) {
  if (input === null || input === undefined) return '';
  return String(input)
    .replace(/×/g, ' x ')
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/['‘’ʼ`´]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

export function sciTokens(input) {
  return normalizeText(input).split(' ').filter(t => t && !RANK_MARKERS.has(t));
}

// Canonical key for a scientific name: no var./subsp./hybrid x markers.
export function sciKey(input) {
  return sciTokens(input).join(' ');
}

// Levenshtein distance.
export function editDistance(a, b) {
  if (a === b) return 0;
  const m = a.length;
  const n = b.length;
  if (!m) return n;
  if (!n) return m;
  let prev = Array.from({ length: n + 1 }, (_, j) => j);
  for (let i = 1; i <= m; i++) {
    const cur = [i];
    for (let j = 1; j <= n; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
    prev = cur;
  }
  return prev[n];
}

// Allowed edits for a lenient match, based on the length of the correct form.
export function maxEditDistance(len) {
  return len <= 7 ? 1 : 2;
}
