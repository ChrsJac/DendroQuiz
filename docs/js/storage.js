// Local-only storage. Nothing here is sent anywhere.
import { config } from './config.js';

const K = config.storageKeys;

function read(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function write(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage unavailable (private mode or full): the session still works in memory.
  }
}

export const loadSettings = () => read(K.settings, {});
export const saveSettings = s => write(K.settings, s);
export const loadProgress = () => read(K.progress, {});
export const saveProgress = p => write(K.progress, p);

export function clearAll() {
  try {
    localStorage.removeItem(K.settings);
    localStorage.removeItem(K.progress);
  } catch {
    // ignore
  }
}
