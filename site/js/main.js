import { loadData } from './data.js';
import { loadSettings, saveSettings, loadProgress, saveProgress, clearAll } from './storage.js';
import { defaultSettings, buildSession, gradeQuestion, recordResult } from './quiz.js';
import { renderHome } from './home.js';
import { renderConfigure, renderQuestion, renderSummary, renderGallery, renderAbout, renderError } from './ui.js';

const mainEl = document.getElementById('main');
const state = { heroIds: [], data: null, settings: null, progress: {}, session: null };

// Move focus to the first element marked data-focus (or to <main>), so screen readers announce the change.
function mount(el) {
  mainEl.replaceChildren(el);
  const target = el.querySelector('[data-focus]') || mainEl;
  target.focus({ preventScroll: false });
}

function renderQuiz() {
  if (state.session) return renderSession();
  mount(renderConfigure(state.settings, state.data, state.progress, {
    onChange: s => {
      state.settings = s;
      saveSettings(s);
    },
    onStart: s => startSession(s),
    onClear: () => {
      if (!window.confirm('Clear your saved settings and progress in this browser?')) return;
      clearAll();
      state.progress = {};
      state.settings = defaultSettings(state.data);
      renderQuiz();
    },
  }));
}

function startSession(settings) {
  state.settings = settings;
  saveSettings(settings);
  const session = buildSession(settings, state.data, state.progress);
  if (!session.questions.length) {
    return session.skipped
      ? `No questions: ${session.skipped} species skipped for lacking photos in the chosen features.`
      : 'No questions could be built from this pool.';
  }
  state.session = session;
  renderQuiz();
  return '';
}

function renderSession() {
  const s = state.session;
  if (s.phase === 'summary') {
    mount(renderSummary(s, {
      onRetry: ids => retry(ids),
      onNew: () => {
        state.session = null;
        renderQuiz();
      },
    }));
    return;
  }
  mount(renderQuestion({
    question: s.questions[s.index],
    number: s.index + 1,
    total: s.questions.length,
    current: s.current,
    onSubmit: answers => submit(answers),
    onNext: () => next(),
    onEnd: () => {
      s.phase = 'summary';
      renderSession();
    },
  }));
}

function submit(answers) {
  const s = state.session;
  if (s.current) return;
  const q = s.questions[s.index];
  const graded = gradeQuestion(q, answers, s.settings.strict);
  s.current = { answers, graded };
  s.results.push({ species: q.species, fields: graded.results, correct: graded.correct });
  state.progress = recordResult(state.progress, q.species.id, graded.correct);
  saveProgress(state.progress);
  renderSession();
}

function next() {
  const s = state.session;
  s.current = null;
  s.index++;
  if (s.index >= s.questions.length) s.phase = 'summary';
  renderSession();
}

function retry(ids) {
  const prev = state.session;
  const session = buildSession(prev.settings, state.data, state.progress, { ids });
  if (!session.questions.length) return;
  state.session = session;
  renderSession();
}

function route() {
  const name = decodeURIComponent(window.location.hash.replace(/^#\/?/, ''));
  if (name === '' || name === 'home') {
    mount(renderHome(state.data, feature => {
      state.settings = { ...state.settings, features: [feature] };
      saveSettings(state.settings);
    }, state.heroIds));
  } else if (name === 'about') {
    mount(renderAbout());
  } else if (name === 'gallery' || name.startsWith('gallery/')) {
    mount(renderGallery(state.data, name.split('/')[1] || ''));
  } else {
    renderQuiz();
  }
}

async function init() {
  try {
    state.data = await loadData();
  } catch (err) {
    mainEl.replaceChildren(renderError(err));
    return;
  }
  try { state.heroIds = (await (await fetch('data/hero.json')).json()).ids || []; } catch { state.heroIds = []; }
  state.progress = loadProgress();
  state.settings = { ...defaultSettings(state.data), ...loadSettings() };
  // Older saved settings listed genus and epithet separately; they are now part of the scientific name.
  state.settings.fields = [...new Set(state.settings.fields.map(f => (f === 'genus' || f === 'epithet' ? 'sci' : f)))];
  if (state.data.fixtures) {
    document.body.dataset.fixtures = 'true';
  }
  window.addEventListener('hashchange', route);
  route();
}

init();
