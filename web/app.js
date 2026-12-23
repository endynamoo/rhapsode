import { createSettingsView } from './views/settings.js';
import { createLibrarianView } from './views/librarian.js';

/* Rhapsode — local read-aloud
   Kokoro-82M in the backend, karaoke timing from phoneme alignments. */

'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

// Shortcut hints follow the keyboard the window is on: ⌘ on an Apple one, Ctrl everywhere
// else. Both modifiers stay bound, because a Mac with a PC keyboard is a real setup.
const IS_APPLE = /Mac|iPhone|iPad|iPod/.test(`${navigator.platform || ''} ${navigator.userAgent || ''}`);
const MOD_LABEL = IS_APPLE ? '⌘' : 'Ctrl+';

const DEFAULT_SETTINGS = {
  voice: 'af_heart',
  speed: 1.0,
  theme: 'ink',
  font: 'sans',
  fontSize: 19,
  autoScroll: true,
  remoteAccess: false,
  translateToVoice: true,
  translateUrl: '',
  translateVariant: '7b',
  translateServerOnly: [],
  filmQuality: 'high',
  autoScenes: true,
  autoFilms: false,
};

const LANG_NAMES = {
  en: 'English', es: 'Spanish', fr: 'French', it: 'Italian',
  pt: 'Portuguese', hi: 'Hindi', ja: 'Japanese', zh: 'Chinese',
};

const SPEEDS = [0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0];
const PREFETCH = 3;
const AVG_CHARS_PER_SEC = 15.5;

const SAMPLE = `The Time Traveller (for so it will be convenient to speak of him) was expounding a recondite matter to us. His grey eyes shone and twinkled, and his usually pale face was flushed and animated. The fire burned brightly, and the soft radiance of the incandescent lights in the lilies of silver caught the bubbles that flashed and passed in our glasses.

Our chairs, being his patents, embraced and caressed us rather than submitted to be sat upon, and there was that luxurious after-dinner atmosphere when thought roams gracefully free of the trammels of precision. And he put it to us in this way — marking the points with a lean forefinger — as we sat and lazily admired his earnestness over this new paradox (as we thought it) and his fecundity.

"You must follow me carefully. I shall have to controvert one or two ideas that are almost universally accepted. The geometry, for instance, they taught you at school is founded on a misconception."

"Is not that rather a large thing to expect us to begin upon?" said Filby, an argumentative person with red hair.`;

const state = {
  settings: { ...DEFAULT_SETTINGS },
  firstRunDone: false,
  docs: [],
  doc: null,
  units: [],
  index: 0,
  audioIndex: -1,
  words: [],
  wordIdx: -1,
  playing: false,
  loading: false,
  finished: false,
  voice: DEFAULT_SETTINGS.voice,
  speed: DEFAULT_SETTINGS.speed,
  autoScroll: true,
  clips: new Map(),
  pending: new Map(),
  // Bumped whenever cached clips stop being valid (another document, voice or
  // translation setting). A request started before the bump must not write back.
  clipEpoch: 0,
  openSeq: 0,
  durations: new Map(),
  wordTimes: new Map(),
  gen: 0,
  raf: 0,
  saveTimer: 0,
  lastScroll: 0,
  docChars: [],
  totalChars: 1,
  activeUnitEl: null,
  activeWordEl: null,
  mediaTitle: null,
  view: 'text',
  page: 0,
  sidePanel: 'library',
  chapter: null,
  translated: false,
  spoken: '',
  targetLang: '',
  translateWarned: false,
  translationSpans: [],
  pageCaptionSpans: [],
  pageWordEl: null,
  pdfWords: null,
  pdfPage: -1,
  pdfUnitText: '',
  pdfUnitMap: null,
  pdfLastPos: 0,
  pseudoKey: '',
  pseudoTimes: [],
  pseudoIdx: -1,
  cinema: {
    planKey: '',
    chapter: -1,
    scenes: [],
    index: -1,
    cache: new Map(),
    pending: new Map(),
    token: 0,
    sceneToken: 0,
    prefetchedKey: '',
    ready: new Set(),
    preparing: false,
    prepareToken: 0,
    jobs: new Map(),
    filmTimer: 0,
  },
};

const sceneReview = {
  chapter: 0,
  scenes: [],
  images: [],
  marked: new Set(),
  current: null,
  rect: null,
  busy: false,
  drag: null,
};

const audio = new Audio();
audio.preload = 'auto';
audio.preservesPitch = true;
audio.webkitPreservesPitch = true;
audio.style.display = 'none';
document.body.appendChild(audio);

/* ─────────────────────────── utils ─────────────────────────── */

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText || 'Request failed';
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  const type = res.headers.get('content-type') || '';
  return type.includes('application/json') ? res.json() : res.text();
}

function fmtTime(seconds) {
  if (!isFinite(seconds) || seconds < 0) seconds = 0;
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  return `${m}:${String(r).padStart(2, '0')}`;
}

function readTime(words) {
  const mins = words / 190;
  if (mins < 1) return 'under a minute';
  if (mins < 60) return `${Math.round(mins)} min`;
  return `${Math.floor(mins / 60)}h ${Math.round(mins % 60)}m`;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function toast(message, kind = 'info', ms = 3600) {
  const el = document.createElement('div');
  el.className = `toast${kind === 'error' ? ' is-error' : ''}`;
  el.innerHTML = '<span class="toast-dot"></span><span class="toast-text"></span>';
  el.querySelector('.toast-text').textContent = message;
  $('#toasts').appendChild(el);
  if (ms > 0) {
    setTimeout(() => {
      el.classList.add('is-out');
      setTimeout(() => el.remove(), 200);
    }, ms);
  }
  return el;
}

/* ─────────────────────────── boot ─────────────────────────── */

// The Settings view owns the appearance, engine and remote-access panel. Its
// functions are aliased here so the rest of the module reads as it always did.
const settingsView = createSettingsView({
  $, $$, api, state, toast, syncVoiceSelects, renderPage, sceneActivityLabel,
});
const {
  applySettings, renderThemeOptions, updateThemePreview, loadFonts, saveSettings,
  toggleTheme, bumpFont, openSettings, refreshEngine, setEngineProfile,
  wireEngine, loadNetwork,
} = settingsView;

// The Librarian panel (off until Settings > Librarian is on). openDoc and closeModals
// are function declarations below, so they can be handed over here.
const librarianView = createLibrarianView({ $, api, toast, openDoc, closeModals, saveSettings });

document.addEventListener('DOMContentLoaded', init);

async function init() {
  bindUI();
  buildSpeedOptions();

  try {
    const saved = await api('/api/settings');
    state.settings = { ...DEFAULT_SETTINGS, ...saved };
  } catch (_) {}
  renderThemeOptions();
  applySettings();
  librarianView.refresh();

  try {
    state.view = localStorage.getItem('murmur.view2') === 'cinema' ? 'cinema' : 'book';
  } catch (_) {}

  await Promise.all([loadVoices(), refreshLibrary()]);
  checkEngine();
  // A fresh install has no voice. Prepare it now, with progress, instead of letting the
  // first press of Listen fail: that was the first thing a new user met.
  prepareFirstRun()
    .then(() => prepareTranslation())
    .then(() => {
      const box = $('#translateSetup');
      if (!box || box.hidden) return prepareEngine(true);
      return undefined;
    })
    .catch(() => {})
    // Which first-run cards open is decided once the translation and stills checks have
    // answered. UI tests wait for this before dismissing them, instead of racing the
    // server probes that decide them.
    .finally(() => { document.documentElement.dataset.cardsDecided = '1'; });

  const raw = decodeURIComponent(location.hash.replace(/^#/, ''));
  if (raw) {
    const [id, query] = raw.split('?');
    const params = new URLSearchParams(query || '');
    try {
      await openDoc(id, { autoplay: params.get('play') === '1' });
    } catch (_) {}
  }

  connectEvents();
}

/* ─────────────────────── first run: the voice ─────────────────────── */

let firstRunTimer = 0;

async function prepareFirstRun(force = false) {
  if (!force && state.firstRunDone) return;
  try {
    const health = await api('/api/health');
    const gate = health.firstRun || {};
    paintLicence('voice', health.modelLicence);
    if (health.modelReady) {
      state.firstRunDone = true;
      hideFirstRun();
      return;
    }
    if (!gate.auto && !force) return;
  } catch (_) {
    return;
  }
  const box = $('#firstRun');
  if (!box) return;
  if (sessionStorage.getItem('murmur.firstRun.skip') === '1' && !force) return;

  box.hidden = false;
  $('#firstRunRetry').hidden = true;
  $('#firstRunSkip').hidden = false;
  $('#firstRunDetail').textContent = 'Starting the download…';
  setFirstRunProgress(0);

  try {
    await api('/api/voice-model', { method: 'POST' });
  } catch (err) {
    // 409 means one is already running; anything else is worth showing.
    if (!/already downloading/i.test(err.message || '')) {
      firstRunFailed(err.message || 'The download could not start.');
      return;
    }
  }
  pollFirstRun();
}

function pollFirstRun() {
  clearTimeout(firstRunTimer);
  firstRunTimer = setTimeout(async () => {
    let status;
    try {
      status = await api('/api/voice-model');
    } catch (_) {
      firstRunTimer = setTimeout(pollFirstRun, 2000);
      return;
    }
    const download = status.state || {};
    paintLicence('voice', status.licence);
    // An error first: the licence is fetched before the weights, and a download whose
    // licence failed is a failed download, not "ready".
    if (download.error) {
      firstRunFailed(download.error);
      return;
    }
    if (status.ready) {
      setFirstRunProgress(100);
      $('#firstRunDetail').textContent = 'Ready.';
      state.firstRunDone = true;
      await loadVoices();
      toast('Your voice is ready');
      setTimeout(hideFirstRun, 600);
      return;
    }
    const progress = download.progress || {};
    setFirstRunProgress(progress.percent || 0);
    if (progress.total) {
      const mb = (progress.downloaded / 1e6).toFixed(0);
      const total = (progress.total / 1e6).toFixed(0);
      const rate = progress.mbPerSecond ? ` · ${progress.mbPerSecond} MB/s` : '';
      $('#firstRunDetail').textContent = `${progress.label || 'Downloading'} — ${mb} of ${total} MB${rate}`;
    } else {
      $('#firstRunDetail').textContent = 'Connecting…';
    }
    pollFirstRun();
  }, 900);
}

function setFirstRunProgress(percent) {
  const bar = $('#firstRunBar');
  const fill = $('#firstRunFill');
  if (!bar || !fill) return;
  const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
  fill.style.width = `${clamped}%`;
  bar.setAttribute('aria-valuenow', String(Math.round(clamped)));
}

/* ──────────────────── first run: translation ──────────────────────── */

async function prepareTranslation(force = false) {
  const box = $('#translateSetup');
  if (!box) return;
  if (sessionStorage.getItem('murmur.translate.skip') === '1' && !force) return;
  if (state.settings.translateToVoice === false) return;
  if (state.settings.translateAsked && !force) return;
  let status;
  try {
    status = await api('/api/translate?probe=true');
  } catch (_) {
    return;
  }
  // Apple's framework needs no server, so there is nothing to ask there.
  if (status.apple) return;
  box.hidden = false;
  renderTranslationServers(status);
}

function renderTranslationServers(status) {
  const list = $('#translateServers');
  list.innerHTML = '';
  const servers = status.servers || [];
  if (!servers.length) {
    $('#translateStatus').textContent =
      'Nothing answered on the usual ports. Start a server, or paste its address below.';
  } else {
    $('#translateStatus').textContent = 'Found on this machine:';
    for (const server of servers) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = server.url;
      const model = document.createElement('small');
      model.textContent = server.model || 'model name unknown';
      button.appendChild(model);
      button.addEventListener('click', () => connectTranslation(server.url));
      list.appendChild(button);
    }
  }
  if (!servers.length) list.innerHTML = '';
}

async function connectTranslation(url) {
  const target = url || $('#translateUrl').value.trim();
  $('#translateStatus').textContent = 'Checking…';
  try {
    const status = await api('/api/translate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: target }),
    });
    const connected = status.connected || {};
    state.settings.translateAsked = true;
    api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ translateAsked: true }),
    }).catch(() => {});
    hideTranslation();
    toast(`Translation ready — ${connected.model || connected.url || 'connected'}`);
  } catch (err) {
    $('#translateStatus').textContent = err.message || 'That address did not answer.';
  }
}

function hideTranslation() {
  const box = $('#translateSetup');
  if (box) box.hidden = true;
  // The engine offer follows the translation one: both are "do this once" decisions, and
  // two modal cards at the same time is not a first run, it is a form.
  prepareEngine(true);
}

// ---------------------------------------------------------------- stills engine setup

async function engineSetupStatus() {
  try {
    return (await api('/api/engine')).setup || {};
  } catch (_) {
    return {};
  }
}

function paintEngineSetup(setup) {
  const state = $('#engineSetupState');
  const get = $('#engineSetupGet');
  const lines = (setup && setup.run && setup.run.lines) || [];
  const last = lines.length ? lines[lines.length - 1] : '';
  if (state) {
    if (!setup || setup.available === false) {
      state.textContent = (setup && setup.reason) || 'Not available on this platform.';
    } else if (setup.run && setup.run.running) {
      state.textContent = `Setting up - ${last || 'working'}`;
    } else if (setup.installed && setup.textEncoder && setup.textEncoder.ready === false) {
      // An install from before the setup fetched the encoder: the painter is there, the
      // weights that read a prompt are not.
      state.textContent = 'Installed, but the text encoder is missing. Press Set up to fetch it.';
    } else if (setup.installed) {
      state.textContent = 'Installed - Cinema paints on this machine.';
    } else if (setup.run && setup.run.error) {
      state.textContent = last ? `${setup.run.error} - ${last}` : setup.run.error;
    } else if (setup.needed) {
      state.textContent = 'Not set up. Manga shows placeholder cards until it is.';
    } else {
      state.textContent = 'No usable GPU for stills here.';
    }
  }
  if (get) get.hidden = !(setup && setup.available && setup.needed && !setup.installed);
  if (state && setup && setup.cpu && setup.available && !setup.installed
      && !(setup.run && (setup.run.running || setup.run.error))) {
    // Offered, never pushed: the first-run card skips the CPU (see prepareEngine).
    state.textContent = 'Not set up. Stills here paint on the CPU, a few minutes each, '
      + 'after a one-time download of about 11 GB.';
  }
}

function hideEngineSetup() {
  const box = $('#engineSetup');
  if (box) box.hidden = true;
}

/* Give the setup controls back: every way the setup can end has to call this,
   or the button and the tick box stay disabled until the app restarts. */
function releaseEngineSetupControls() {
  const get = $('#engineSetupGet');
  if (get) get.disabled = false;
  const install = $('#engineLocalInstall');
  if (install) {
    install.disabled = false;
    install.checked = false;
  }
}

async function startEngineSetup() {
  const progress = $('#engineSetupProgress');
  const log = $('#engineSetupLog');
  if (progress) progress.hidden = false;
  try {
    await api('/api/engine/setup', { method: 'POST' });
  } catch (err) {
    toast(err.message, 'error');
    if (progress) progress.hidden = true;
    releaseEngineSetupControls();
    return;
  }
  let misses = 0;
  const timer = setInterval(async () => {
    const setup = await engineSetupStatus();
    // engineSetupStatus answers {} when the call failed: one miss is a hiccup,
    // not the end of a setup that takes many minutes.
    if (!setup || setup.run === undefined) {
      misses += 1;
      if (misses >= 20) {
        clearInterval(timer);
        toast('Lost track of the stills setup. Settings shows how it ended.', 'error');
        releaseEngineSetupControls();
      }
      return;
    }
    misses = 0;
    paintEngineSetup(setup);
    if (log) {
      log.textContent = ((setup.run && setup.run.lines) || []).slice(-6).join('\n');
    }
    if (setup.run && setup.run.done) {
      clearInterval(timer);
      toast('Stills engine is ready. Cinema will paint from now on.');
      hideEngineSetup();
      refreshEngine();
    } else if (setup.run && setup.run.error && !setup.run.running) {
      clearInterval(timer);
      toast(`Stills setup stopped: ${setup.run.error}`, 'error');
      releaseEngineSetupControls();
    }
  }, 1500);
}

async function prepareEngine(showCard) {
  const setup = await engineSetupStatus();
  paintEngineSetup(setup);
  // A CPU machine is offered the setup in Settings, not on first run: eleven gigabytes for
  // stills that take minutes each is the reader's decision to go looking for.
  if (showCard && setup.needed && !setup.cpu) {
    const card = $('#engineSetup');
    if (card) card.hidden = false;
  }
}

// ---------------------------------------------------------------- licences

/* Every download card links the licence delivered beside its files (review item S9).
   The status routes describe each one: before anything is downloaded the link opens the
   pinned source; afterwards it opens the copy on this computer (/api/licences/<key>);
   files on disk without their licence say "missing" instead of linking nothing. */
function describeLicence(link, licence) {
  link.href = licence.present ? licence.url : licence.source;
  link.textContent = licence.missing
    ? `${licence.component} licence missing (${licence.name})`
    : `${licence.component} licence (${licence.name})`;
  link.classList.toggle('missing', !!licence.missing);
  link.title = licence.missing
    ? 'The licence text was not downloaded; this opens its source'
    : (licence.present ? licence.path : licence.source);
}

function paintLicence(key, licence) {
  if (!licence || !licence.name) return;  // keep the static link until there is news
  document.querySelectorAll(`.licence-link[data-licence="${key}"]`)
    .forEach((link) => describeLicence(link, licence));
}

/* For cards built in script (the search note). */
function licenceLink(licence) {
  const link = document.createElement('a');
  link.className = 'licence-link';
  link.dataset.licence = licence.key;
  link.target = '_blank';
  link.rel = 'noopener';
  describeLicence(link, licence);
  return link;
}

// ---------------------------------------------------------------- ffmpeg

async function ffmpegStatus() {
  try {
    return await api('/api/ffmpeg');
  } catch (_) {
    return {};
  }
}

function paintFfmpeg(state) {
  const label = $('#ffmpegState');
  const get = $('#ffmpegGet');
  if (label) {
    if (!state || state.available === undefined) {
      label.textContent = 'Checking.';
    } else if (state.running) {
      const pct = (state.progress && state.progress.percent) || 0;
      label.textContent = `Downloading - ${pct}%`;
    } else if (state.error) {
      label.textContent = state.error;
    } else if (state.installed) {
      label.textContent = `Installed (${state.version}, ${state.licence}) - MP3 export and chapter films work.`;
    } else if (state.available) {
      label.textContent = 'Found on this computer.';
    } else {
      label.textContent = 'Not installed. MP3 export falls back to WAV and chapter films cannot be cut.';
    }
  }
  if (get) get.hidden = !!(state && state.available);
  if (state) paintLicence('ffmpeg', state.licenceFile);
}

async function startFfmpegDownload() {
  const get = $('#ffmpegGet');
  const release = () => {
    if (get) get.disabled = false;
  };
  try {
    await api('/api/ffmpeg', { method: 'POST' });
  } catch (err) {
    toast(err.message, 'error');
    release();
    return;
  }
  let misses = 0;
  const timer = setInterval(async () => {
    const state = await ffmpegStatus();
    // ffmpegStatus answers {} when the call failed; that is not "stopped running".
    if (state.available === undefined) {
      misses += 1;
      if (misses >= 10) {
        clearInterval(timer);
        toast('Lost track of the ffmpeg download. Try again from Settings.', 'error');
        release();
      }
      return;
    }
    misses = 0;
    paintFfmpeg(state);
    if (!state.running) {
      clearInterval(timer);
      release();
      if (state.done || state.available) toast('ffmpeg is ready. MP3 export and films work now.');
      else if (state.error) toast(`ffmpeg download failed: ${state.error}`, 'error');
    }
  }, 900);
}

function wireFfmpeg() {
  const get = $('#ffmpegGet');
  if (get) get.addEventListener('click', () => { get.disabled = true; startFfmpegDownload(); });
  ffmpegStatus().then(paintFfmpeg);
}

function wireEngineSetup() {
  const install = $('#engineLocalInstall');
  if (install) {
    install.addEventListener('change', () => {
      if (!install.checked) return;
      install.disabled = true;
      startEngineSetup();
    });
  }
  const skip = $('#engineSetupSkip');
  if (skip) skip.addEventListener('click', hideEngineSetup);
  const get = $('#engineSetupGet');
  if (get) {
    get.addEventListener('click', () => {
      get.disabled = true;
      startEngineSetup();
    });
  }
  engineSetupStatus().then(paintEngineSetup);
}

// The bundled translator, and the languages it cannot do. Hindi was measured: 0.5B, 1.5B
// and 3B all produced garbage or a repetition loop, and 3B is not even licensable here.
const LOCAL_UNSUPPORTED = ['hi'];

async function localTranslationStatus() {
  try {
    return (await api('/api/translate')).local || {};
  } catch (_) {
    return {};
  }
}

function gigabytes(bytes) {
  return `${Math.round((bytes || 0) / 1e9 * 10) / 10} GB`;
}

function paintLocalTranslation(local) {
  const state = $('#translateModelState');
  const get = $('#translateModelGet');
  const variant = (local && local.variants && local.variants[local.variant]) || null;
  if (state) {
    if (!local || local.enabled === false) {
      state.textContent = 'Off in this build.';
    } else if (local.download && local.download.running) {
      const pct = (local.download.progress && local.download.progress.percent) || 0;
      state.textContent = `Downloading - ${pct}%`;
    } else if (local.installed && licenceMissing(local)) {
      state.textContent = `Installed (${variant ? variant.label : 'local'}), but its licence file is missing`
        + (local.download && local.download.error ? `: ${local.download.error}` : '. Download fetches it.');
    } else if (local.installed) {
      state.textContent = `Installed (${variant ? variant.label : 'local'}) - works offline.`;
    } else if (local.download && local.download.error) {
      state.textContent = `Download failed: ${local.download.error}`;
    } else if (variant) {
      state.textContent = `Not downloaded (${gigabytes(variant.bytes)}). ${variant.note}`;
    } else {
      state.textContent = 'Not downloaded.';
    }
  }
  if (get) get.hidden = !!(local && local.installed && !licenceMissing(local));
  if (local) {
    paintLicence('translator', local.licence);
    paintLicence('translator-engine', local.engineLicence);
  }
}

function licenceMissing(local) {
  return !!((local.licence && local.licence.missing)
    || (local.engineLicence && local.engineLicence.missing));
}

/* Checking the box is the whole gesture: it fetches the runtime and the weights, shows
   the same progress the voice download uses, and then translation simply works. */
async function startLocalDownload(variantName) {
  const progress = $('#translateLocalProgress');
  const installBox = $('#translateLocalInstall');
  const smallBox = $('#translateLocalSmall');
  if (progress) progress.hidden = false;
  try {
    await api('/api/translate/model', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ download: true, variant: variantName || null }),
    });
  } catch (err) {
    toast(err.message, 'error');
    if (progress) progress.hidden = true;
    if (installBox) installBox.disabled = false;
    if (smallBox) smallBox.disabled = false;
    return;
  }
  const timer = setInterval(async () => {
    const local = await localTranslationStatus();
    paintLocalTranslation(local);
    const download = local.download || {};
    const pct = (download.progress && download.progress.percent) ?? (download.done ? 100 : 0);
    const bar = $('#translateLocalBar');
    if (bar) bar.style.width = `${pct}%`;
    const line = $('#translateLocalStatus');
    if (line) {
      line.textContent = download.running
        ? `${(download.progress && download.progress.label) || 'Downloading'} - ${pct}%`
        : (download.error || 'Installed.');
    }
    if (download.done) {
      clearInterval(timer);
      toast('Translation is ready. It works offline from here.');
      hideTranslation();
    } else if (download.error) {
      clearInterval(timer);
      const box = $('#translateLocalInstall');
      if (box) {
        box.checked = false;
        box.disabled = false;
      }
      const alternative = $('#translateLocalSmall');
      if (alternative) alternative.disabled = false;
      toast(`Translation download failed: ${download.error}`, 'error');
    }
  }, 900);
}

function wireLocalTranslation() {
  const install = $('#translateLocalInstall');
  const small = $('#translateLocalSmall');

  // One starter for both boxes. Ticking "Smaller download" used to do nothing at all - it
  // only relabelled the size, while the other checkbox was silently the start button
  // (issue #165). Either box now starts the variant it describes.
  function startLocal(variant) {
    if (install && install.disabled) return;  // a download is already under way
    if (small) small.disabled = true;
    if (install) {
      install.checked = true;
      install.disabled = true;
    }
    const label = $('#translateLocalSize');
    if (label) label.textContent = variant === '1.5b' ? '1.1 GB' : '4.5 GB';
    startLocalDownload(variant);
  }

  if (small) {
    small.addEventListener('change', () => {
      if (small.checked) {
        startLocal('1.5b');
        return;
      }
      const label = $('#translateLocalSize');
      if (label) label.textContent = install && install.checked ? '1.1 GB' : '4.5 GB';
    });
  }
  if (install) {
    install.addEventListener('change', () => {
      if (!install.checked) return;
      startLocal(small && small.checked ? '1.5b' : '7b');
    });
  }
  const get = $('#translateModelGet');
  if (get) {
    get.addEventListener('click', () => {
      get.disabled = true;
      startLocalDownload(null);
    });
  }
  LOCAL_UNSUPPORTED.forEach((lang) => {
    const box = lang === 'hi' ? $('#routeHi') : null;
    if (!box) return;
    box.checked = (state.settings.translateServerOnly || []).includes(lang);
    box.addEventListener('change', async () => {
      const chosen = new Set(state.settings.translateServerOnly || []);
      if (box.checked) chosen.add(lang);
      else chosen.delete(lang);
      state.settings.translateServerOnly = [...chosen];
      await saveSettings({ translateServerOnly: [...chosen] });
    });
  });
  localTranslationStatus().then(paintLocalTranslation);
}

function firstRunFailed(message) {
  clearTimeout(firstRunTimer);
  $('#firstRunDetail').textContent = message;
  $('#firstRunRetry').hidden = false;
  $('#firstRunSkip').hidden = false;
  setFirstRunProgress(0);
}

function hideFirstRun() {
  clearTimeout(firstRunTimer);
  const box = $('#firstRun');
  if (box) box.hidden = true;
}

function connectEvents() {
  if (!('EventSource' in window)) return;
  try {
    const source = new EventSource('/api/events');
    source.onmessage = (event) => {
      try {
        const message = JSON.parse(event.data);
        if (message.type === 'quick' && message.id) {
          openDoc(message.id, { autoplay: true });
        }
      } catch (_) {}
    };
  } catch (_) {}
}

function bindFirstRun() {
  const retry = $('#firstRunRetry');
  if (retry) {
    retry.addEventListener('click', () => {
      retry.hidden = true;
      prepareFirstRun(true);
    });
  }
  const skip = $('#firstRunSkip');
  if (skip) {
    skip.addEventListener('click', () => {
      sessionStorage.setItem('murmur.firstRun.skip', '1');
      state.firstRunDone = true;
      hideFirstRun();
      toast('You can download the voice later in Settings');
    });
  }
  const connect = $('#translateConnect');
  if (connect) connect.addEventListener('click', () => connectTranslation());
  const scan = $('#translateScan');
  if (scan) scan.addEventListener('click', () => prepareTranslation(true));
  const later = $('#translateSkip');
  if (later) {
    later.addEventListener('click', async () => {
      sessionStorage.setItem('murmur.translate.skip', '1');
      hideTranslation();
      // Not now must not leave a promise the app cannot keep: turn the setting off, and
      // the voice reads the original text in its own accent without a toast every sentence.
      state.settings.translateToVoice = false;
      state.settings.translateAsked = true;
      try {
        await api('/api/settings', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ translateToVoice: false, translateAsked: true }),
        });
        toast('Translation is off — turn it on in Settings when you have a server');
      } catch (_) {}
    });
  }
}

// The two hints that name a modifier are written per platform rather than baked into
// index.html, which said ⌘ on every operating system.
function applyShortcutHints() {
  const kbd = $('#addKbd');
  if (kbd) kbd.textContent = `${MOD_LABEL}N`;
  const settings = $('#settingsBtn');
  if (settings) settings.title = `Settings (${MOD_LABEL},)`;
}

function bindUI() {
  bindFirstRun();
  applyShortcutHints();
  wireLocalTranslation();
  wireEngineSetup();
  wireFfmpeg();
  $('#addBtn').addEventListener('click', openAdd);
  $('#emptyAdd').addEventListener('click', openAdd);
  $('#sampleBtn').addEventListener('click', addSample);
  $$('#sideTabs button').forEach((button) =>
    button.addEventListener('click', () => {
      if (!button.disabled) setSidePanel(button.dataset.panel);
    })
  );
  $('#themeBtn').addEventListener('click', toggleTheme);
  $('#engineState').addEventListener('click', () => checkEngine());
  $('#settingsBtn').addEventListener('click', openSettings);
  $('#searchBtn').addEventListener('click', openSearch);
  wireEngine();
  $('#focusBtn').addEventListener('click', toggleFocus);
  $('#focusExit').addEventListener('click', () => setFocus(false));
  $('#menuBtn').addEventListener('click', (e) => {
    e.stopPropagation();
    document.body.classList.toggle('sidebar-open');
  });
  $('.main').addEventListener('click', () => {
    if (document.body.classList.contains('sidebar-open') && window.innerWidth <= 700) {
      document.body.classList.remove('sidebar-open');
    }
  });

  $('#playBtn').addEventListener('click', togglePlay);
  $('#prevBtn').addEventListener('click', prevSentence);
  $('#nextBtn').addEventListener('click', nextSentence);
  $('#gestureBtn').addEventListener('click', () => {
    $('#gestureBtn').hidden = true;
    playUnit(state.index, { restart: true });
  });

  $('#speedSel').addEventListener('change', (e) => setSpeed(parseFloat(e.target.value)));
  $('#voiceSel').addEventListener('change', (e) => setVoice(e.target.value));
  $('#autoBtn').addEventListener('click', () => {
    state.autoScroll = !state.autoScroll;
    state.settings.autoScroll = state.autoScroll;
    $('#autoBtn').classList.toggle('is-on', state.autoScroll);
    saveSettings({ autoScroll: state.autoScroll });
    if (state.autoScroll) scrollToUnit(state.index);
  });

  $('#progressTrack').addEventListener('click', seekToFraction);
  $('#chapterFrame').addEventListener('load', onChapterLoad);
  $('#cinemaMake').addEventListener('click', makeFilm);
  $('#cinemaReview').addEventListener('click', openSceneReview);
  $('#cinemaQueue').addEventListener('click', onFilmQueueClick);
  $('#sceneBack').addEventListener('click', closeSceneEditor);
  $('#sceneRegenWhole').addEventListener('click', () => regenerateScene('whole'));
  $('#sceneRegenArea').addEventListener('click', () => regenerateScene('region'));
  $('#sceneBatch').addEventListener('click', regenerateMarked);
  $('#sceneCanvas').addEventListener('pointerdown', startSceneRect);
  window.addEventListener('pointermove', moveSceneRect);
  window.addEventListener('pointerup', endSceneRect);
  $$('#sceneModal [data-close]').forEach((b) => b.addEventListener('click', closeModals));
  $('#sceneModal').addEventListener('mousedown', (e) => {
    if (e.target.id === 'sceneModal') closeModals();
  });

  $$('#viewToggle button').forEach((button) =>
    button.addEventListener('click', () => setView(button.dataset.view))
  );
  $('#pagePrev').addEventListener('click', () => goToPage(state.page - 1));
  $('#pageNext').addEventListener('click', () => goToPage(state.page + 1));

  $('#exportBtn').addEventListener('click', exportDoc);

  // add modal
  $$('#addModal [data-close]').forEach((b) => b.addEventListener('click', closeModals));
  $('#addModal').addEventListener('mousedown', (e) => {
    if (e.target.id === 'addModal') closeModals();
  });
  $$('.tab').forEach((tab) => tab.addEventListener('click', () => switchTab(tab.dataset.tab)));
  $('#pasteText').addEventListener('input', updatePasteCount);
  $('#pasteAdd').addEventListener('click', addPasted);
  $('#urlAdd').addEventListener('click', addUrl);
  $('#urlInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') addUrl();
  });
  $('#fileInput').addEventListener('change', (e) => {
    if (e.target.files[0]) addFile(e.target.files[0]);
    e.target.value = '';
  });

  // settings modal
  $$('#settingsModal [data-close]').forEach((b) => b.addEventListener('click', closeModals));
  $('#settingsModal').addEventListener('mousedown', (e) => {
    if (e.target.id === 'settingsModal') closeModals();
  });

  // search modal
  $$('#searchModal [data-close]').forEach((b) => b.addEventListener('click', closeModals));
  $$('#librarianModal [data-close]').forEach((b) => b.addEventListener('click', closeModals));
  librarianView.wire();
  $('#setLibrarian').addEventListener('click', async () => {
    const next = $('#setLibrarian').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ librarianEnabled: next }))) return;
    applySettings();
    await librarianView.refresh();
    toast(next ? 'The Librarian is on: look for the book icon at the top' : 'The Librarian is off');
  });
  $('#searchModal').addEventListener('mousedown', (e) => {
    if (e.target.id === 'searchModal') closeModals();
  });
  $('#searchInput').addEventListener('input', () => {
    clearTimeout(searchView.timer);
    searchView.timer = setTimeout(runSearch, 180);
  });
  $('#searchInput').addEventListener('keydown', onSearchKey);
  $$('.search-filters button').forEach((button) =>
    button.addEventListener('click', () => {
      searchView.recent = button.dataset.recent || '';
      $$('.search-filters button').forEach((other) =>
        other.classList.toggle('is-active', other === button)
      );
      if (searchView.query.trim()) runSearch();
    })
  );
  $('#searchIndexBtn').addEventListener('click', () => startReindex(false));
  $('#setVoice').addEventListener('change', (e) => {
    state.settings.voice = e.target.value;
    saveSettings({ voice: e.target.value });
  });
  $('#setFontSize').addEventListener('input', (e) => {
    const size = parseInt(e.target.value, 10);
    state.settings.fontSize = size;
    applySettings();
  });
  $('#setFontSize').addEventListener('change', (e) => {
    saveSettings({ fontSize: parseInt(e.target.value, 10) });
  });
  $('#setFontFamily').addEventListener('change', (e) => {
    state.settings.font = e.target.value;
    saveSettings({ font: e.target.value });
    applySettings();
  });
  $('#setThemeSelect').addEventListener('change', (e) => {
    state.settings.theme = e.target.value;
    saveSettings({ theme: e.target.value });
    applySettings();
  });
  $$('#setFilmQuality button').forEach((b) =>
    b.addEventListener('click', () => {
      const quality = b.dataset.filmQuality === 'fast' ? 'fast' : 'high';
      if (quality === state.settings.filmQuality) return;
      state.settings.filmQuality = quality;
      saveSettings({ filmQuality: quality });
      applySettings();
      resetCinemaQuality();
      toast(quality === 'high'
        ? 'Manga quality: High - 1080p FLUX.2 [klein], four steps'
        : 'Manga quality: Fast - 720p FLUX.2 [klein], two steps');
    })
  );
  $('#setPolish').addEventListener('click', async () => {
    const next = $('#setPolish').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ polishStills: next }))) return;
    applySettings();
    toast(next ? 'Polish pass on - each still is re-drawn once' : 'Polish pass off - stills are painted once');
  });
  $('#setWarmStills').addEventListener('click', async () => {
    const next = $('#setWarmStills').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ warmStills: next }))) return;
    applySettings();
    toast(next
      ? 'The stills engine will load when Cinema opens'
      : 'The stills engine will load on the first scene');
  });
  $('#setPolishFaces').addEventListener('click', async () => {
    const next = $('#setPolishFaces').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ polishFaces: next }))) return;
    applySettings();
    toast(next
      ? 'Face repair on - up to two faces per still are re-painted from a crop'
      : 'Face repair off - faces are only sharpened by the whole-frame pass');
  });
  $('#setAutoScenes').addEventListener('click', async () => {
    const next = $('#setAutoScenes').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ autoScenes: next }))) return;
    applySettings();
    toast(next
      ? 'Scenes on - stills are painted ahead while you read'
      : 'Scenes off - only the scene on screen is painted');
  });
  $('#setAutoFilms').addEventListener('click', async () => {
    const next = $('#setAutoFilms').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ autoFilms: next }))) return;
    // Turning it off stops new auto work; the running chapter keeps painting
    // and its own Cancel stays the way to stop it.
    if (!next) state.cinema.autoRun = null;
    applySettings();
    toast(next
      ? 'Chapter films on - the remaining chapters queue after the one you start'
      : 'Chapter films off - each chapter asks before it queues');
  });
  $('#setAutoScroll').addEventListener('click', () => {
    state.settings.autoScroll = !state.settings.autoScroll;
    state.autoScroll = state.settings.autoScroll;
    saveSettings({ autoScroll: state.autoScroll });
    applySettings();
  });
  $('#setRemote').addEventListener('click', async () => {
    const next = $('#setRemote').getAttribute('aria-checked') !== 'true';
    if (next) {
      const ok = window.confirm(
        'Remote access lets other devices on your network or Tailscale open Rhapsode with a private link.\n\nTurn it on?'
      );
      if (!ok) return;
    }
    if (!(await saveSettings({ remoteAccess: next }))) return;
    applySettings();
    loadNetwork();
    toast(next ? 'Remote access will be on after restarting Rhapsode' : 'Remote access will be off after restarting Rhapsode');
  });
  $('#setTranslate').addEventListener('click', async () => {
    const next = $('#setTranslate').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ translateToVoice: next }))) return;
    applySettings();
    resetClips();
    state.gen++;
    toast(next ? 'Voices will translate text into their language' : 'Voices will read the original text');
    if (state.doc) playUnit(state.index, { restart: true });
  });
  $('#setHighlightWords').addEventListener('click', async () => {
    const next = $('#setHighlightWords').getAttribute('aria-checked') !== 'true';
    if (!(await saveSettings({ highlightWords: next }))) return;
    applySettings();
    if (!next) clearWordHighlight();
    else if (state.playing) updateWordHighlight(audio.currentTime);
    toast(next ? 'The spoken word is highlighted' : 'Highlighting off - the text stays still');
  });
  // Browser mode has no window to close, so quitting has to be a control. Two
  // clicks, because the tab going dead is not something to do by accident.
  let quitArmed = false;
  $('#quitBtn').addEventListener('click', async () => {
    if (!quitArmed) {
      quitArmed = true;
      $('#quitBtn').textContent = 'Quit Rhapsode?';
      setTimeout(() => {
        if (!quitArmed) return;
        quitArmed = false;
        $('#quitBtn').textContent = 'Quit Rhapsode';
      }, 5000);
      return;
    }
    quitArmed = false;
    $('#quitBtn').textContent = 'Quit Rhapsode';
    try {
      await api('/api/quit', { method: 'POST' });
      state.playing = false;
      toast('Rhapsode is stopping - you can close this tab', 'info', 12000);
    } catch (err) {
      toast(err.message, 'error');
    }
  });
  $('#clearCacheBtn').addEventListener('click', async () => {
    try {
      const res = await api('/api/cache/prune', { method: 'POST' });
      toast(`Cache trimmed · ${(res.bytes / 1e6).toFixed(0)} MB in use`);
      $('#cacheInfo').textContent = cacheLabel(res);
    } catch (err) {
      toast(err.message, 'error');
    }
  });

  // reader clicks
  $('#reader').addEventListener('click', (e) => {
    const unit = e.target.closest('.unit');
    if (!unit) return;
    const i = parseInt(unit.dataset.i, 10);
    if (Number.isNaN(i)) return;
    if (i === state.audioIndex && !audio.paused) return;
    playUnit(i, { restart: true });
  });

  // keyboard
  document.addEventListener('keydown', onKeyDown);
  setupMediaSession();

  // audio events
  audio.addEventListener('ended', onAudioEnded);
  audio.addEventListener('play', () => {
    state.playing = true;
    state.finished = false;
    updatePlayerUI();
  });
  audio.addEventListener('pause', () => {
    if (!audio.paused) return; // a new clip already took over
    if (!state.loading) {
      state.playing = false;
      updatePlayerUI();
      savePosition();
    }
  });
  audio.addEventListener('error', () => {
    if (!audio.src) return;
    setLoading(false);
    toast('Audio could not be loaded', 'error');
  });
  // Background tabs pause requestAnimationFrame, so keep progress honest.
  audio.addEventListener('timeupdate', () => {
    if (state.playing) tick();
  });

  // drag & drop anywhere
  let dragDepth = 0;
  window.addEventListener('dragenter', (e) => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    dragDepth++;
    $('#dropOverlay').classList.add('is-on');
  });
  window.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) $('#dropOverlay').classList.remove('is-on');
  });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    $('#dropOverlay').classList.remove('is-on');
    const file = e.dataTransfer?.files?.[0];
    if (file) addFile(file);
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) savePosition(true);
  });
  let pdfLayoutFrame = 0;
  window.addEventListener('resize', () => {
    if (pdfLayoutFrame) cancelAnimationFrame(pdfLayoutFrame);
    pdfLayoutFrame = requestAnimationFrame(() => {
      pdfLayoutFrame = 0;
      if (state.doc && state.doc.viewer === 'pdf' && state.view === 'page') {
        highlightPdfWord(pdfBoxIndex());
      }
    });
  });
  window.addEventListener('beforeunload', () => {
    if (!state.doc) return;
    try {
      fetch(`/api/docs/${state.doc.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ position: state.index }),
        keepalive: true,
      });
    } catch (_) {}
  });
}

/* ─────────────────────────── engine + voices ─────────────────────────── */

async function checkEngine() {
  const el = $('#engineState');
  try {
    const health = await api('/api/health');
    // Unconditional: the row has to disappear again once a repair succeeds.
    applyVoiceModel(health);
    ((health.polish && health.polish.licences) || []).forEach((licence) => paintLicence(licence.key, licence));
    if (health.modelReady) {
      el.classList.remove('is-loading', 'is-error');
      const ocr = health.ocr ? ' · OCR' : '';
      el.querySelector('span').textContent = `Kokoro-82M${ocr}`;
      el.title = `${health.voices} voices · on-device`;
      $('#cacheInfo').textContent = cacheLabel(health.cache);
    } else if (health.modelError) {
      // Say what is wrong instead of loading forever: the pill used to spin on a
      // voice model that was never going to appear. Keep a slow poll going so a
      // bootstrap that finishes while the app is open heals it by itself.
      el.classList.remove('is-loading');
      el.classList.add('is-error');
      el.querySelector('span').textContent = 'Voice model missing';
      el.title = `${health.modelError} Click to retry.`;
      setTimeout(checkEngine, 5000);
    } else {
      el.classList.add('is-loading');
      el.querySelector('span').textContent = 'Loading voice model…';
      setTimeout(checkEngine, 1500);
    }
  } catch (_) {
    el.classList.add('is-error');
    el.querySelector('span').textContent = 'Engine offline';
  }
}

/* The Voice model row appears only when the weights cannot be used, and it says
   what the repair is doing: a 4-byte file and a slow download used to look the
   same. */
function applyVoiceModel(health) {
  const row = $('#voiceModelRow');
  const problem = $('#voiceModelProblem');
  const button = $('#voiceModelRepair');
  if (!row || !problem || !button) return;
  const download = health.modelDownload || {};
  const broken = !!health.modelProblem && !health.modelReady;
  const licence = health.modelLicence || {};
  paintLicence('voice', licence);
  row.hidden = !broken && !download.running && !licence.missing;
  if (row.hidden) return;
  if (!broken && licence.missing && !download.running) {
    // The weights work; the terms they came with are not beside them. Say so.
    problem.textContent = download.error
      ? `The licence file could not be downloaded: ${download.error}`
      : 'The weights are fine, but their licence file is missing.';
    button.disabled = false;
    button.textContent = 'Download the licence';
    return;
  }
  if (download.running) {
    problem.textContent = broken ? 'Downloading about 340 MB\u2026' : 'Downloading the licence\u2026';
    button.disabled = true;
    button.textContent = 'Downloading\u2026';
    return;
  }
  problem.textContent = download.error
    ? `The download failed: ${download.error}`
    : `${health.modelProblem}. Playback needs it.`;
  button.disabled = false;
  button.textContent = 'Download it again';
}

async function repairVoiceModel() {
  try {
    await api('/api/voice-model', { method: 'POST' });
    toast('Downloading the voice model\u2026', 'info', 4000);
    checkEngine();
  } catch (err) {
    toast(err.message, 'error');
  }
}

$('#voiceModelRepair')?.addEventListener('click', repairVoiceModel);

function cacheLabel(cache) {
  if (!cache) return '';
  const mb = (cache.bytes || 0) / 1e6;
  return `${cache.clips} clips cached · ${mb < 1 ? '0' : mb.toFixed(0)} MB`;
}

async function loadVoices() {
  try {
    const data = await api('/api/voices');
    fillVoiceSelect($('#voiceSel'), data.groups);
    fillVoiceSelect($('#setVoice'), data.groups);
    state.voice = state.settings.voice || data.default;
    syncVoiceSelects();
  } catch (_) {}
}

function fillVoiceSelect(select, groups) {
  select.innerHTML = '';
  for (const group of groups) {
    const og = document.createElement('optgroup');
    // A voice list is a promise. When this install cannot speak a language - a source
    // checkout that skipped requirements-lang.txt - say so here, not at the first
    // sentence, and make the options unselectable rather than mysterious.
    const usable = group.available !== false;
    og.label = `${group.flag}  ${group.label}${usable ? '' : '  (not installed)'}`;
    if (!usable) {
      og.title = group.reason || 'This voice needs an extra component.';
      og.disabled = true;
    }
    for (const v of group.voices) {
      const option = document.createElement('option');
      option.value = v.id;
      option.textContent = `${v.name}${v.recommended ? '  ★' : ''}`;
      option.title = usable
        ? `${v.gender === 'F' ? 'Female' : 'Male'} · grade ${v.grade}`
        : (group.reason || 'This voice needs an extra component.');
      option.disabled = !usable;
      og.appendChild(option);
    }
    select.appendChild(og);
  }
}

function syncVoiceSelects() {
  $('#voiceSel').value = state.voice;
  $('#setVoice').value = state.settings.voice;
}

function buildSpeedOptions() {
  const select = $('#speedSel');
  select.innerHTML = '';
  for (const s of SPEEDS) {
    const option = document.createElement('option');
    option.value = String(s);
    option.textContent = `${s % 1 === 0 ? s.toFixed(1) : s}×`;
    select.appendChild(option);
  }
  select.value = String(state.speed);
}


/* ─────────────────────────── library ─────────────────────────── */

async function refreshLibrary() {
  try {
    const data = await api('/api/docs');
    state.docs = data.docs || [];
  } catch (_) {
    state.docs = [];
  }
  renderLibrary();
}

function renderLibrary() {
  const library = $('#library');
  library.innerHTML = '';
  $('#libCount').textContent = state.docs.length ? String(state.docs.length) : '';
  if (!state.docs.length) {
    const empty = document.createElement('div');
    empty.className = 'toc-empty';
    empty.textContent = 'No documents yet. Add one to start listening.';
    library.appendChild(empty);
  }
  for (const doc of state.docs) {
    const item = document.createElement('div');
    item.className = 'lib-item' + (state.doc && state.doc.id === doc.id ? ' is-active' : '');
    item.tabIndex = 0;
    item.dataset.id = doc.id;
    item.setAttribute('role', 'button');
    item.setAttribute('aria-current', state.doc && state.doc.id === doc.id ? 'true' : 'false');

    const title = document.createElement('div');
    title.className = 'lib-title';
    title.textContent = doc.title;

    const meta = document.createElement('div');
    meta.className = 'lib-meta';
    meta.textContent = `${doc.words.toLocaleString()} words · ${readTime(doc.words)}`;

    const bar = document.createElement('div');
    bar.className = 'lib-progress';
    const fill = document.createElement('i');
    const pct = doc.unitCount ? (doc.position / doc.unitCount) * 100 : 0;
    fill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
    bar.appendChild(fill);

    const del = document.createElement('button');
    del.className = 'lib-del';
    del.title = 'Remove';
    del.setAttribute('aria-label', `Remove ${doc.title}`);
    del.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
    del.addEventListener('click', (e) => {
      e.stopPropagation();
      removeDoc(doc);
    });

    item.append(title, meta, bar, del);
    item.addEventListener('click', () => openDoc(doc.id));
    item.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openDoc(doc.id);
      }
    });
    library.appendChild(item);
  }
}

/* ─────────────────────────── contents ─────────────────────────── */

function setSidePanel(panel) {
  state.sidePanel = panel === 'contents' ? 'contents' : 'library';
  $('#libraryPanel').hidden = state.sidePanel !== 'library';
  $('#contentsPanel').hidden = state.sidePanel !== 'contents';
  $$('#sideTabs button').forEach((button) =>
    button.classList.toggle('is-active', button.dataset.panel === state.sidePanel)
  );
  if (state.sidePanel === 'contents') updateTocActive();
}

function renderContents() {
  const list = $('#contents');
  const toc = (state.doc && state.doc.toc) || [];
  const tab = $('#contentsTab');
  tab.disabled = toc.length === 0;
  list.innerHTML = '';

  if (!toc.length) {
    const empty = document.createElement('div');
    empty.className = 'toc-empty';
    empty.textContent = state.doc
      ? 'No chapters were detected in this document.'
      : 'Open a book or PDF to see its chapters here.';
    list.appendChild(empty);
    return;
  }

  toc.forEach((entry, i) => {
    const button = document.createElement('button');
    button.className = 'toc-item';
    button.dataset.index = String(i);
    button.style.paddingLeft = `${10 + Math.max(0, entry.level || 0) * 12}px`;
    button.textContent = entry.title || `Section ${i + 1}`;
    button.title = entry.title || '';
    button.addEventListener('click', () => jumpToToc(i));
    list.appendChild(button);
  });

  updateTocActive();
}

function updateTocActive() {
  const toc = (state.doc && state.doc.toc) || [];
  if (!toc.length) return;
  let active = 0;
  for (let i = 0; i < toc.length; i++) {
    if (toc[i].unit <= state.index) active = i;
  }
  $$('#contents .toc-item').forEach((el, i) => el.classList.toggle('is-active', i === active));
  const element = $(`#contents .toc-item[data-index="${active}"]`);
  if (element && state.sidePanel === 'contents') {
    element.scrollIntoView({ block: 'nearest' });
  }
}

function jumpToToc(index) {
  const entry = state.doc && state.doc.toc && state.doc.toc[index];
  if (!entry) return;
  playUnit(entry.unit, { restart: true });
  savePosition(true);
  document.body.classList.remove('sidebar-open');
}

async function removeDoc(doc) {
  if (!confirm(`Remove “${doc.title}” from your library?`)) return;
  try {
    await api(`/api/docs/${doc.id}`, { method: 'DELETE' });
    if (state.doc && state.doc.id === doc.id) {
      stopAudio();
      state.doc = null;
      state.units = [];
      $('#reader').innerHTML = '';
      $('#exportBtn').hidden = true;
      history.replaceState(null, '', location.pathname);
      showEmpty();
    }
    await refreshLibrary();
    toast('Removed from library');
  } catch (err) {
    toast(err.message, 'error');
  }
}

function idleSubtitle() {
  // The bar's second line was written once at startup and replaced only when a
  // clip started, so an open book that had never been played read "Add a
  // document to begin". These three states are different, and all of them are
  // visible in a screen recording of the reader.
  if (!state.doc) return 'Add a document to begin';
  if (state.finished) return 'Finished - press play to start again';
  return 'Press play, or click any paragraph to start there';
}

function showEmpty() {
  $('#empty').hidden = false;
  $('#pageView').hidden = true;
  $('#cinemaView').hidden = true;
  $('#readerScroll').hidden = false;
  $('#viewToggle').hidden = true;
  renderContents();
  setSidePanel('library');
  $('#docTitle').textContent = 'Library';
  $('#docMeta').textContent = 'Pick something to listen to';
  $('#nowTitle').textContent = 'Nothing playing';
  $('#nowSub').textContent = 'Add a document to begin';
  $('#clauseInfo').textContent = '—';
  $('#progressFill').style.width = '0%';
  $('#reader').classList.remove('is-playing');
  updatePlayerUI();
}

/* ─────────────────────────── documents ─────────────────────────── */

async function openDoc(id, { autoplay = false, position = null } = {}) {
  if (state.doc && state.doc.id === id && state.units.length) {
    // A search hit can point into the book that is already open.
    if (position != null) {
      const target = Math.min(Math.max(0, position), state.units.length - 1);
      if (state.playing) {
        // Jump the voice too. Moving only the highlight left the old sentence
        // playing, its word times marked across the new sentence, and the
        // sentence after it - not this one - played next.
        playUnit(target, { restart: true });
        savePosition(true);
        return;
      }
      if (state.audioIndex !== target) stopAudio();
      state.index = target;
      setCurrentUnit(state.index, { reveal: true });
      updatePlayerUI();
      savePosition(true);
      warmAudioAhead(state.index);
    }
    if (autoplay) togglePlay();
    return;
  }
  stopAudio();
  const seq = ++state.openSeq;
  let doc;
  try {
    doc = await api(`/api/docs/${id}`);
  } catch (err) {
    if (seq === state.openSeq) toast(err.message, 'error');
    return;
  }
  // Two books clicked in quick succession: the one clicked last wins, even when
  // the first is larger and answers later.
  if (seq !== state.openSeq) return;

  state.gen++;
  state.doc = doc;
  state.units = doc.units.map((text) => ({ text, el: null, spans: [] }));
  state.docChars = doc.units.map((t) => t.length);
  state.totalChars = state.docChars.reduce((a, b) => a + b, 0) || 1;
  resetClips();
  state.chapter = null;
  state.translated = false;
  state.spoken = '';
  state.translateWarned = false;
  state.cinema = {
    planKey: '',
    chapter: -1,
    scenes: [],
    index: -1,
    cache: new Map(),
    pending: new Map(),
    token: (state.cinema.token || 0) + 1,
    sceneToken: (state.cinema.sceneToken || 0) + 1,
    prefetchedKey: '',
    ready: new Set(),
    preparing: false,
    prepareToken: (state.cinema.prepareToken || 0) + 1,
    jobs: state.cinema.jobs || new Map(),
    filmTimer: state.cinema.filmTimer || 0,
  };
  state.pdfWords = null;
  state.pdfPage = -1;
  state.pdfUnitText = '';
  state.pdfUnitMap = null;
  state.pdfLastPos = 0;
  hidePdfWord();
  const chapterFrame = $('#chapterFrame');
  chapterFrame.dataset.url = '';
  chapterFrame.dataset.chapter = '';
  state.index = Math.min(Math.max(0, position ?? doc.position ?? 0), state.units.length - 1);
  state.audioIndex = -1;
  state.words = [];
  state.finished = false;
  state.voice = doc.voice || state.settings.voice;
  state.speed = doc.speed || state.settings.speed;
  if (state.view !== 'cinema') {
    state.view = doc.viewer ? 'page' : 'text';
  }

  renderDoc();
  syncVoiceSelects();
  $('#speedSel').value = String(state.speed);

  $('#empty').hidden = true;
  $('#exportBtn').hidden = false;
  document.body.classList.remove('sidebar-open');
  $('#docTitle').textContent = doc.title;
  $('#docMeta').textContent = `${doc.words.toLocaleString()} words · about ${readTime(doc.words)}`;
  $('#nowTitle').textContent = doc.title;
  $('#nowSub').textContent = idleSubtitle();
  history.replaceState(null, '', `#${doc.id}`);

  setCurrentUnit(state.index, { reveal: true });
  applyView();
  updatePlayerUI();
  renderContents();
  warmAudioAhead(state.index);
  setSidePanel(doc.toc && doc.toc.length ? 'contents' : 'library');
  refreshLibrary();

  if (autoplay) playUnit(state.index, { restart: true });
}

function renderDoc() {
  const reader = $('#reader');
  reader.innerHTML = '';
  const frag = document.createDocumentFragment();

  state.units.forEach((unit, i) => {
    const p = document.createElement('p');
    p.className = 'unit';
    p.dataset.i = String(i);
    p.textContent = unit.text;
    unit.el = p;
    unit.spans = [];
    frag.appendChild(p);
  });

  reader.appendChild(frag);
}

// Word spans are only materialized for sentences that are actually spoken,
// which keeps very long books cheap to render.
function ensureSpans(unit) {
  if (!unit || !unit.el || unit.spans.length) return;
  const tokens = unit.text.match(/\S+\s*/g) || [];
  unit.el.textContent = '';
  const frag = document.createDocumentFragment();
  for (const token of tokens) {
    const parts = token.match(/^(\S+)([\s\S]*)$/);
    if (!parts) continue;
    const span = document.createElement('span');
    span.className = 'w';
    span.textContent = parts[1];
    frag.appendChild(span);
    unit.spans.push(span);
    if (parts[2]) frag.appendChild(document.createTextNode(parts[2]));
  }
  unit.el.appendChild(frag);
}

/* ─────────────────────────── audio pipeline ─────────────────────────── */

/* Forget every clip: the document, voice or translation setting changed. */
function resetClips() {
  state.clipEpoch++;
  state.clips.clear();
  state.pending.clear();
  state.durations.clear();
  state.wordTimes.clear();
}

async function getClip(i) {
  if (state.clips.has(i)) return state.clips.get(i);
  if (state.pending.has(i)) return state.pending.get(i);

  const voice = state.voice;
  const epoch = state.clipEpoch;
  let promise;
  promise = (async () => {
    const data = await api('/api/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: state.units[i].text, voice }),
    });
    const clip = {
      url: data.url,
      words: data.words,
      duration: data.duration,
      spoken: data.spoken || state.units[i].text,
      translated: !!data.translated,
      targetLang: data.targetLang || '',
      error: data.translateError || null,
    };
    // Sentence i of the document that asked, not of whatever is open now: a
    // prefetch still running when another book opened used to cache its audio
    // and word times as that book's sentence i.
    if (epoch === state.clipEpoch && voice === state.voice) {
      state.clips.set(i, clip);
      state.durations.set(i, clip.duration);
    }
    if (state.pending.get(i) === promise) state.pending.delete(i);
    return clip;
  })().catch((err) => {
    if (state.pending.get(i) === promise) state.pending.delete(i);
    // No voice yet is not a playback failure: offer the download where the reader is.
    if (/voice model/i.test(err.message || '')) prepareFirstRun(true);
    throw err;
  });

  state.pending.set(i, promise);
  return promise;
}

// Make the sentences around the reader now, so pressing play is instant. Same
// path as prefetch(): identical requests share one promise through state.pending,
// so warming and then playing never synthesises twice.
function warmAudioAhead(from = state.index) {
  if (!state.doc || !state.units.length) return;
  prefetch(from - 1, state.gen);
}

async function prefetch(from, gen) {
  for (let step = 1; step <= PREFETCH; step++) {
    const i = from + step;
    if (i >= state.units.length) break;
    if (gen !== state.gen) return;
    if (state.clips.has(i) || state.pending.has(i)) continue;
    try {
      await getClip(i);
    } catch (_) {}
  }
  pruneClips();
}

function pruneClips() {
  if (state.clips.size <= 24) return;
  for (const key of [...state.clips.keys()]) {
    if (Math.abs(key - state.index) > 10 && key !== state.audioIndex) {
      state.clips.delete(key);
    }
  }
}

function cinemaChapterKey(chapter) {
  return `${state.doc.id}|${chapter}`;
}

function resetCinemaQuality() {
  const c = state.cinema;
  c.planKey = '';
  c.chapter = -1;
  c.scenes = [];
  c.index = -1;
  c.cache.clear();
  c.pending.clear();
  c.ready.clear();
  c.prefetchedKey = '';
  c.token++;
  c.sceneToken++;
  c.prepareToken++;
  c.preparing = false;
  $('#cinemaLoading').hidden = true;

  if (!state.doc || state.view !== 'cinema') return;
  const index = state.index;
  if (state.playing || state.loading) {
    pause();
    playUnit(index);
  } else {
    updateCinema(index);
  }
}

async function prepareThenPlay(index) {
  if (!state.doc || state.cinema.preparing) return;
  const token = ++state.cinema.prepareToken;
  state.cinema.preparing = true;
  state.index = index;
  state.translated = false;
  state.spoken = '';
  state.targetLang = '';
  state.wordIdx = -1;
  setCurrentUnit(index, { reveal: true });
  pause();
  setLoading(true);

  const chapter = cinemaChapterForUnit(index);
  const key = cinemaChapterKey(chapter);
  const loading = $('#cinemaLoading');
  const label = $('#cinemaLoadingText');
  const fill = $('#cinemaProgressFill');

  try {
    await ensureCinemaPlan(chapter, index);
    if (token !== state.cinema.prepareToken) return;
    const scene = sceneForUnit(state.cinema.scenes, index);

    await api('/api/film/prefetch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        doc: state.doc.id,
        chapter,
        index: scene ? scene.index : 0,
        count: 0,
      }),
    });

    loading.hidden = false;
    while (token === state.cinema.prepareToken) {
      const progress = await api(
        `/api/film/progress?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`
      );
      const finishedCount = (progress.done || 0) + (progress.failed || 0);
      const total = Math.max(1, progress.total || 1);
      label.textContent = `Preparing chapter — ${finishedCount}/${progress.total} scenes`;
      fill.style.width = `${Math.min(100, Math.round((finishedCount / total) * 100))}%`;
      if (finishedCount >= progress.total) {
        state.cinema.ready.add(key);
        loading.hidden = true;
        break;
      }
      await sleep(1500);
    }
    if (token !== state.cinema.prepareToken) return;

    setLoading(false);
    playUnit(index, { restart: true });
  } catch (err) {
    loading.hidden = true;
    setLoading(false);
    toast(err.message || 'Could not prepare the chapter', 'error');
  } finally {
    if (token === state.cinema.prepareToken) state.cinema.preparing = false;
  }
}

/* Wait until the element can decode far enough to play, never longer than a
   moment: a cached clip is already ready, and a stalled one must not block. */
function whenPlayable(element, timeout = 400) {
  if (element.readyState >= 2) return Promise.resolve();
  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      element.removeEventListener('loadeddata', finish);
      element.removeEventListener('canplay', finish);
      element.removeEventListener('error', finish);
      resolve();
    };
    element.addEventListener('loadeddata', finish);
    element.addEventListener('canplay', finish);
    element.addEventListener('error', finish);
    setTimeout(finish, timeout);
  });
}

/* Let the browser paint what has just been written to the page. */
function afterPaint(frames = 1) {
  return new Promise((resolve) => {
    const step = (left) => {
      if (left <= 0) {
        resolve();
        return;
      }
      requestAnimationFrame(() => step(left - 1));
    };
    step(frames);
  });
}

async function playUnit(i, { restart = false } = {}) {
  if (!state.doc || !state.units.length) return;
  if (i < 0) i = 0;
  if (i >= state.units.length) i = state.units.length - 1;

  const gen = ++state.gen;
  state.index = i;
  state.finished = false;
  state.translated = false;
  state.spoken = '';
  setLoading(true);
  audio.pause();
  cancelAnimationFrame(state.raf);
  clearWordHighlight();
  state.wordIdx = -1;
  setCurrentUnit(i);

  try {
    const clip = await getClip(i);
    if (gen !== state.gen) return;

    const canResume =
      !restart &&
      state.audioIndex === i &&
      audio.src &&
      audio.currentTime > 0.02 &&
      !audio.ended;

    if (!canResume) {
      audio.src = clip.url;
      audio.currentTime = 0;
      state.audioIndex = i;
      state.words = clip.words;
      // Pin the timings to the clip they were made for. A sentence that is
      // still synthesising while the previous one finishes must not lend its
      // word times to the next sentence.
      state.wordTimes.set(i, clip.words || []);
      state.wordIdx = -1;
      clearWordHighlight();
      // Hold the voice until the clip can decode. On a sentence the reader
      // reached by finishing the one before it, the mark used to appear a
      // frame or two after the sound had already started; a locally cached
      // clip answers this immediately, so nothing is added when it is ready.
      await whenPlayable(audio);
      if (gen !== state.gen) return;
    }

    audio.playbackRate = state.speed;
    audio.preservesPitch = true;

    state.translated = clip.translated;
    state.spoken = clip.spoken;
    state.targetLang = clip.targetLang || '';
    resetPseudo();
    if (clip.error && !state.translateWarned) {
      toast(clip.error, 'error', 7000);
      state.translateWarned = true;
    }
    updatePageCaption(state.index);

    if (!canResume) {
      // Paint the first word of the sentence, then give the browser two frames
      // to put it on screen, before any sound comes out. The mark can then
      // never trail the voice at the start of a sentence.
      state.wordIdx = -1;
      updateWordHighlight(0);
      await afterPaint(2);
      if (gen !== state.gen) return;
    }

    await audio.play();

    if (gen !== state.gen) return;
    setLoading(false);
    state.playing = true;
    $('#gestureBtn').hidden = true;
    updatePlayerUI();
    startTicker();
    prefetch(i, gen);
    savePosition();
  } catch (err) {
    if (gen !== state.gen) return;
    setLoading(false);
    state.playing = false;
    updatePlayerUI();
    if (err && err.name === 'NotAllowedError') {
      $('#gestureBtn').hidden = false;
      toast('Click “Listen” to start — the browser needs a tap first');
    } else if (err) {
      toast(err.message || 'Could not play that sentence', 'error');
    }
  }
}

function resume() {
  if (!audio.src) return playUnit(state.index, { restart: true });
  audio.playbackRate = state.speed;
  audio
    .play()
    .then(() => {
      state.playing = true;
      $('#gestureBtn').hidden = true;
      updatePlayerUI();
      startTicker();
      savePosition();
    })
    .catch(() => playUnit(state.index, { restart: true }));
}

function pause() {
  audio.pause();
  state.playing = false;
  cancelAnimationFrame(state.raf);
  updatePlayerUI();
  savePosition(true);
}

function togglePlay() {
  if (!state.doc) {
    openAdd();
    return;
  }
  $('#playBtn').classList.remove('needs-play');
  if (state.playing) pause();
  else if (state.audioIndex === state.index && audio.src && !audio.ended) resume();
  else playUnit(state.index, { restart: false });
}

function nextSentence() {
  if (!state.doc) return;
  if (state.index + 1 >= state.units.length) {
    pause();
    toast('End of document');
    return;
  }
  playUnit(state.index + 1, { restart: true });
}

function prevSentence() {
  if (!state.doc) return;
  if (state.view === 'cinema') {
    if (state.index === 0) {
      playUnit(0, { restart: true });
    } else {
      playUnit(state.index - 1, { restart: true });
    }
    return;
  }
  if (audio.currentTime > 2 || state.index === 0) {
    playUnit(state.index, { restart: true });
  } else {
    playUnit(state.index - 1, { restart: true });
  }
}

function onAudioEnded() {
  if (!state.doc) return;
  if (state.index + 1 < state.units.length) {
    playUnit(state.index + 1, { restart: true });
  } else {
    state.playing = false;
    state.finished = true;
    cancelAnimationFrame(state.raf);
    updatePlayerUI();
    $('#nowSub').textContent = idleSubtitle();
    clearWordHighlight();
    savePosition(true);
    toast('Finished reading');
  }
}

function stopAudio() {
  state.gen++;
  audio.pause();
  audio.removeAttribute('src');
  try {
    audio.load();
  } catch (_) {}
  cancelAnimationFrame(state.raf);
  state.playing = false;
  state.loading = false;
  state.audioIndex = -1;
  state.words = [];
  state.wordIdx = -1;
  state.translated = false;
  state.spoken = '';
  updateTranslationBar();
  resetPseudo();
  clearWordHighlight();
  setLoading(false);
  updatePlayerUI();
}

/* ─────────────────────────── playback UI ─────────────────────────── */

function startTicker() {
  cancelAnimationFrame(state.raf);
  const loop = () => {
    tick();
    if (state.playing) state.raf = requestAnimationFrame(loop);
  };
  state.raf = requestAnimationFrame(loop);
}

function tick() {
  if (state.audioIndex < 0 || !audio.src) return;
  const t = audio.currentTime;
  updateWordHighlight(t);
  updateProgress(t);
  maybeAutoScroll(t);
}

function updateWordHighlight(t) {
  if (state.settings.highlightWords === false) {
    if (state.activeWordEl) clearWordHighlight();
    return;
  }
  const words = state.wordTimes.get(state.audioIndex);
  if (!words || !words.length) return;
  let lo = 0;
  let hi = words.length - 1;
  let idx = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].start <= t) {
      idx = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  if (idx < 0) idx = 0;
  const changed = idx !== state.wordIdx;
  state.wordIdx = idx;

  if (state.view === 'cinema') return;

  if (state.translated) {
    if (changed) {
      highlightTranslationWord(idx);
      // The page caption shows the translation (updatePageCaption builds it
      // from state.spoken), so it takes the translated word's index; the word
      // box on the page image is the original's, and highlightRenderedWord
      // moves that one by its estimate.
      if (state.view === 'page' && state.doc && state.doc.viewer && state.doc.viewer !== 'epub') {
        highlightPageCaptionWord(idx);
      }
    }
    highlightRenderedWord(t);
    return;
  }

  if (!changed) return;

  if (state.view === 'page' && state.doc && state.doc.viewer === 'epub') {
    highlightChapterWord(idx);
    return;
  }
  if (state.view === 'page' && state.doc && state.doc.viewer) {
    highlightPageCaptionWord(idx);
    highlightPdfWord(idx);
    return;
  }

  const unit = state.units[state.index];
  if (!unit) return;
  ensureSpans(unit);
  if (!unit.spans.length) return;
  const span = unit.spans[Math.min(idx, unit.spans.length - 1)];
  if (state.activeWordEl && state.activeWordEl !== span) {
    state.activeWordEl.classList.remove('is-active');
  }
  if (span) {
    span.classList.add('is-active');
    state.activeWordEl = span;
  }
}

/* Translated audio has different words, so map its duration onto the original
   sentence's words by speech weight and keep a cursor moving on the page. */
function resetPseudo() {
  state.pseudoKey = '';
  state.pseudoTimes = [];
  state.pseudoIdx = -1;
}

function speechWeight(text) {
  const core = (text.match(/[\p{L}\p{N}]/gu) || []).length;
  const vowels = (text.match(/[aeiouyAEIOUY]/g) || []).length;
  let weight = 0.75 * Math.max(1, core) + 1.1 * vowels;
  const last = text.trim().slice(-1);
  const pauses = { ',': 0.35, ';': 0.6, ':': 0.55, '—': 0.6, '.': 0.9, '!': 0.9, '?': 0.9, '…': 1.1 };
  if (pauses[last]) weight += pauses[last];
  return Math.max(1, weight);
}

function pseudoTokens() {
  const unit = state.units[state.index];
  if (!unit) return null;

  if (state.view === 'page' && state.doc && state.doc.viewer === 'epub') {
    const chapter = state.chapter;
    if (!chapter) return null;
    const range = chapter.ranges[state.index - chapter.first];
    if (!range) return null;
    if (!range.tokens) {
      range.tokens = [];
      const regex = /\S+\s*/g;
      let match;
      while ((match = regex.exec(range.text))) {
        range.tokens.push({ start: match.index, end: match.index + match[0].length });
      }
    }
    return {
      book: true,
      texts: range.tokens.map((token) => range.text.slice(token.start, token.end)),
    };
  }

  if (!unit.spans.length) return null;
  return { book: false, texts: unit.spans.map((span) => span.textContent) };
}

function ensurePseudo(duration) {
  const source = pseudoTokens();
  if (!source || !source.texts.length) return null;

  const key = `${state.index}|${source.book ? 'b' : 't'}|${duration.toFixed(2)}|${source.texts.length}`;
  if (state.pseudoKey === key) return state.pseudoTimes;

  const start = 0.06;
  const end = Math.max(start + 0.1, duration - 0.12);
  const weights = source.texts.map(speechWeight);
  const total = weights.reduce((sum, value) => sum + value, 0) || 1;

  let accumulated = 0;
  state.pseudoTimes = weights.map((weight) => {
    const from = start + ((end - start) * accumulated) / total;
    accumulated += weight;
    const to = start + ((end - start) * accumulated) / total;
    return { start: from, end: to };
  });
  state.pseudoKey = key;
  state.pseudoIdx = -1;
  return state.pseudoTimes;
}

function highlightRenderedWord(t) {
  const duration = state.durations.get(state.audioIndex) || 0;
  if (!duration) return;
  const times = ensurePseudo(duration);
  if (!times || !times.length) return;

  let low = 0;
  let high = times.length - 1;
  let index = 0;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (times[mid].start <= t) {
      index = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  if (index === state.pseudoIdx) return;
  state.pseudoIdx = index;

  if (state.view === 'page' && state.doc && state.doc.viewer === 'epub') {
    highlightChapterWord(index);
    return;
  }
  if (state.view === 'page' && state.doc && state.doc.viewer) {
    highlightPdfWord(index);
    return;
  }

  const unit = state.units[state.index];
  if (!unit || !unit.spans.length) return;
  const span = unit.spans[Math.min(index, unit.spans.length - 1)];
  if (state.activeWordEl && state.activeWordEl !== span) {
    state.activeWordEl.classList.remove('is-active');
  }
  if (span) {
    span.classList.add('is-active');
    state.activeWordEl = span;
  }
}

function clearWordHighlight() {
  if (state.activeWordEl) {
    state.activeWordEl.classList.remove('is-active');
    state.activeWordEl = null;
  }
  if (state.pageWordEl) {
    state.pageWordEl.classList.remove('is-active');
    state.pageWordEl = null;
  }
  hidePdfWord();
  state.wordIdx = -1;
}

function updateProgress(t) {
  const duration = state.durations.get(state.audioIndex) || 0;
  const frac = duration > 0 ? Math.min(1, t / duration) : 0;

  let charsBefore = 0;
  for (let i = 0; i < state.index; i++) charsBefore += state.docChars[i];
  const unitChars = state.docChars[state.index] || 0;
  const overall = (charsBefore + frac * unitChars) / state.totalChars;
  $('#progressFill').style.width = `${Math.min(100, overall * 100).toFixed(2)}%`;

  let elapsed = 0;
  let total = 0;
  for (let i = 0; i < state.units.length; i++) {
    const known = state.durations.get(i);
    const est = state.docChars[i] / AVG_CHARS_PER_SEC;
    total += known || est;
    if (i < state.index) elapsed += known || est;
  }
  elapsed += t;
  const remaining = Math.max(0, total - elapsed);
  const sentence =
    state.translated && state.spoken
      ? state.spoken
      : state.units[state.index]?.text || '';
  const language = state.translated
    ? `${LANG_NAMES[state.targetLang] || 'Translated'} · `
    : '';
  $('#nowSub').textContent = `${language}${fmtTime(remaining)} left · ${sentence.slice(0, 90)}`;
}

function setCurrentUnit(i, { reveal = false } = {}) {
  const unit = state.units[i];
  if (!unit) return;
  clearSearchMatch();
  if (state.activeUnitEl) state.activeUnitEl.classList.remove('is-current');
  ensureSpans(unit);
  unit.el.classList.add('is-current');
  state.activeUnitEl = unit.el;
  $('#clauseInfo').textContent = `${i + 1} / ${state.units.length}`;
  if (state.view === 'page' && state.doc && state.doc.viewer) {
    renderPageForIndex(i);
  } else {
    scrollToUnit(i, 'smooth', reveal);
  }
  updatePageCaption(i);
  updateTocActive();
  clearChapterHighlight();
  resetPseudo();
  if (state.view === 'cinema') updateCinema(i);
}

/* ─────────────────────────── page view ─────────────────────────── */

function applyView() {
  const hasDoc = !!state.doc;
  const hasViewer = !!(hasDoc && state.doc.viewer);
  let mode = state.view;
  if (!hasDoc) mode = 'text';
  else if (mode === 'book') mode = hasViewer ? 'page' : 'text';
  else if (mode === 'page' && !hasViewer) mode = 'text';

  const isText = mode === 'text';
  const isPage = mode === 'page';
  const isCinema = mode === 'cinema';

  $('#viewToggle').hidden = !hasDoc;
  $('#readerScroll').hidden = !isText;
  $('#pageView').hidden = !isPage;
  $('#cinemaView').hidden = !isCinema;
  $('#pageView').classList.toggle('is-epub', isPage && hasViewer && state.doc.viewer === 'epub');

  const active = isCinema ? 'cinema' : 'book';
  $$('#viewToggle button').forEach((button) =>
    button.classList.toggle('is-active', button.dataset.view === active)
  );

  resetPseudo();
  if (isCinema) {
    updateCinema(state.index);
  } else if (isPage) {
    renderPageForIndex(state.index);
  } else if (hasDoc) {
    requestAnimationFrame(() => scrollToUnit(state.index, 'auto', true));
  }
  updatePageCaption(state.index);
}

function setView(view) {
  if (view === 'book') {
    state.view = state.doc && state.doc.viewer ? 'page' : 'text';
  } else if (view === 'cinema') {
    state.view = 'cinema';
  } else {
    state.view = 'text';
  }
  if (state.view !== 'cinema') {
    state.cinema.prepareToken++;
    state.cinema.preparing = false;
    $('#cinemaLoading').hidden = true;
  }
  try {
    localStorage.setItem(
      'murmur.view2',
      state.view === 'cinema' ? 'cinema' : 'book',
    );
  } catch (_) {}
  applyView();
}

function renderPageForIndex(i) {
  const pages = (state.doc && state.doc.unitPages) || [];
  renderPage(pages[i] != null ? pages[i] : 0);
}

function chapterFrameUrl(doc, n) {
  const computed = getComputedStyle(document.documentElement);
  const color = (name, fallback) => {
    const value = computed.getPropertyValue(name).trim();
    return /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
  };
  const params = new URLSearchParams({
    theme: document.documentElement.dataset.mode || 'dark',
    font: state.settings.font || 'sans',
    size: String(state.settings.fontSize),
    ink: color('--text', '#ece9f8'),
    accent: color('--accent', '#8b7bff'),
    hl: color('--hl', '#8b7bff'),
    hl_ink: color('--hl-ink', '#0d0724'),
  });
  return `/api/docs/${doc.id}/chapter/${n}?${params}`;
}

function renderPage(n) {
  const doc = state.doc;
  if (!doc || !doc.viewer) return;
  const total = Math.max(1, doc.pageCount || 1);
  n = Math.max(0, Math.min(n, total - 1));
  state.page = n;
  if (state.pdfPage !== n) {
    state.pdfPage = n;
    state.pdfWords = null;
    state.pdfUnitText = '';
    state.pdfUnitMap = null;
    state.pdfLastPos = 0;
    hidePdfWord();
  }

  const image = $('#pageImage');
  const frame = $('#chapterFrame');

  if (doc.viewer === 'epub') {
    image.hidden = true;
    frame.hidden = false;
    const url = chapterFrameUrl(doc, n);
    if (frame.dataset.url !== url) {
      state.chapter = null;
      frame.dataset.url = url;
      frame.dataset.chapter = String(n);
      frame.src = url;
    }
    $('#pageLabel').textContent = `${n + 1} / ${total}`;
    $('#pageBar').hidden = total <= 1;
    $('#pagePrev').disabled = n <= 0;
    $('#pageNext').disabled = n >= total - 1;
    return;
  }

  frame.hidden = true;
  image.hidden = false;
  const url =
    doc.viewer === 'pdf'
      ? `/api/docs/${doc.id}/page/${n}?dpi=200`
      : `/api/docs/${doc.id}/image`;
  if (image.getAttribute('src') !== url) {
    $('#pageView').scrollTop = 0;
    image.classList.add('is-loading');
    image.onload = () => {
      image.classList.remove('is-loading');
      highlightPdfWord(pdfBoxIndex());
    };
    image.onerror = () => {
      image.classList.remove('is-loading');
      toast('Could not render that page', 'error');
    };
    image.src = url;
  }

  $('#pageLabel').textContent = `${n + 1} / ${total}`;
  $('#pageBar').hidden = total <= 1;
  $('#pagePrev').disabled = n <= 0;
  $('#pageNext').disabled = n >= total - 1;

  // Warm the next page so page turns feel instant.
  if (doc.viewer === 'pdf' && n + 1 < total) {
    const preload = new Image();
    preload.src = `/api/docs/${doc.id}/page/${n + 1}?dpi=200`;
  }
  if (doc.viewer === 'pdf') loadPdfWords(n);
}

function goToPage(n) {
  const doc = state.doc;
  if (!doc || !doc.viewer) return;
  const total = Math.max(1, doc.pageCount || 1);
  if (n < 0 || n >= total) return;

  renderPage(n);

  const pages = doc.unitPages || [];
  const first = pages.indexOf(n);
  if (first >= 0 && first !== state.index) {
    state.index = first;
    setCurrentUnit(first, { reveal: true });
    savePosition();
    if (state.playing) playUnit(first, { restart: true });
  }
}

function updatePageCaption(i) {
  const caption = $('#pageCaption');
  if (!caption) return;
  if (!state.doc || !state.doc.viewer) {
    caption.textContent = '';
    caption.dataset.text = '';
    state.pageCaptionSpans = [];
    state.pageWordEl = null;
    hidePdfWord();
  } else {
    const text =
      state.translated && state.spoken && i === state.index
        ? state.spoken
        : (state.units[i] && state.units[i].text) || '';
    if (caption.dataset.text !== text) {
      caption.dataset.text = text;
      caption.textContent = '';
      state.pageCaptionSpans = [];
      state.pageWordEl = null;
      if (state.doc.viewer === 'epub') {
        caption.textContent = text.length > 240 ? `${text.slice(0, 240)}…` : text;
      } else {
        const tokens = text.match(/\S+\s*/g) || [];
        for (const token of tokens) {
          const parts = token.match(/^(\S+)([\s\S]*)$/);
          if (!parts) continue;
          const span = document.createElement('span');
          span.className = 'w';
          span.textContent = parts[1];
          caption.appendChild(span);
          state.pageCaptionSpans.push(span);
          if (parts[2]) caption.appendChild(document.createTextNode(parts[2]));
        }
      }
    }
    if (state.doc.viewer !== 'epub') {
      highlightPageCaptionWord(state.wordIdx);
      highlightPdfWord(pdfBoxIndex());
    }
  }
  updateCinemaCaption(i);
  updateTranslationBar();
}

function highlightPageCaptionWord(index) {
  const spans = state.pageCaptionSpans;
  if (!spans.length) return;
  if (index < 0) {
    if (state.pageWordEl) {
      state.pageWordEl.classList.remove('is-active');
      state.pageWordEl = null;
    }
    return;
  }
  const active = spans[Math.min(Math.max(0, index), spans.length - 1)];
  if (state.pageWordEl && state.pageWordEl !== active) {
    state.pageWordEl.classList.remove('is-active');
  }
  if (active) {
    active.classList.add('is-active');
    state.pageWordEl = active;
  }
}

function hidePdfWord() {
  const box = $('#pageWordBox');
  if (box) box.hidden = true;
}

async function loadPdfWords(page) {
  if (!state.doc || state.doc.viewer !== 'pdf') return;
  if (state.pdfWords && state.pdfWords.page === page) return;
  const docId = state.doc.id;
  try {
    const data = await api(`/api/docs/${docId}/page/${page}/words`);
    // Same page number in another PDF is not the same page.
    if (!state.doc || state.doc.id !== docId || state.doc.viewer !== 'pdf' || state.page !== page) return;
    state.pdfWords = data;
    state.pdfUnitText = '';
    state.pdfUnitMap = null;
    state.pdfLastPos = 0;
    highlightPdfWord(pdfBoxIndex());
  } catch (_) {
    state.pdfWords = null;
    hidePdfWord();
  }
}

function normalizeWordToken(text) {
  return (text || '')
    .toLowerCase()
    .replace(/[\u00ad\u200b-\u200d\ufeff\ufffe]/g, '')
    .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
}

/* Where the sentence's words sit among the page's word boxes.

   Returns one page-word index per whitespace token of the sentence (the same
   tokens the server times), or null when the sentence is not on this page.
   Tokens that are only punctuation - a dash, an opening quote, a bullet - have
   no word box of their own on most pages, so the match is made on the words
   that do, and each punctuation token borrows the box of the word it leads
   into. Indexing the page by "start + token index" put every word after such a
   token one box too far for the whole sentence. */
function pdfUnitMap(unitText, words) {
  const raw = unitText.match(/\S+/g) || [];
  const tokens = [];
  raw.forEach((text, rawIndex) => {
    const norm = normalizeWordToken(text);
    if (norm) tokens.push({ norm, rawIndex });
  });
  if (!tokens.length || !words.length) return null;
  const page = [];
  words.forEach((word, pageIndex) => {
    const norm = normalizeWordToken(word.text);
    if (norm) page.push({ norm, pageIndex });
  });

  // Prefer the match closest to where reading left off, so repeated phrases
  // do not jump to the top of the page.
  const anchor = Math.max(0, state.pdfLastPos || 0);
  let start = -1;
  for (const size of [4, 3, 2, 1]) {
    if (tokens.length < size) continue;
    let bestDistance = Infinity;
    for (let at = 0; at + size <= page.length; at++) {
      let match = true;
      for (let offset = 0; offset < size; offset++) {
        if (page[at + offset].norm !== tokens[offset].norm) {
          match = false;
          break;
        }
      }
      if (!match) continue;
      const distance = Math.abs(page[at].pageIndex - anchor);
      if (distance < bestDistance) {
        start = at;
        bestDistance = distance;
      }
    }
    if (start >= 0) break;
  }
  if (start < 0) return null;

  const map = new Array(raw.length).fill(-1);
  tokens.forEach((token, k) => {
    const entry = page[Math.min(start + k, page.length - 1)];
    map[token.rawIndex] = entry.pageIndex;
  });
  // Punctuation-only tokens: the next word's box, or the previous one at the end.
  for (let k = map.length - 2; k >= 0; k--) if (map[k] < 0) map[k] = map[k + 1];
  for (let k = 1; k < map.length; k++) if (map[k] < 0) map[k] = map[k - 1];
  state.pdfLastPos = map[map.length - 1] + 1;
  return map;
}

/* The word of the ORIGINAL sentence being spoken: what the PDF word boxes
   index. With translation on, the timings are the translation's, so the box
   follows the estimate made over the original words instead. */
function pdfBoxIndex() {
  return state.translated ? state.pseudoIdx : state.wordIdx;
}

function highlightPdfWord(index) {
  const box = $('#pageWordBox');
  const image = $('#pageImage');
  if (!box || !image) return;
  if (!state.doc || state.doc.viewer !== 'pdf' || state.view !== 'page' || image.hidden) {
    box.hidden = true;
    return;
  }
  if (!state.pdfWords || !state.pdfWords.words.length) {
    box.hidden = true;
    return;
  }
  if (index < 0) {
    box.hidden = true;
    return;
  }
  const unitText = (state.units[state.index] && state.units[state.index].text) || '';
  if (state.pdfUnitText !== unitText) {
    state.pdfUnitText = unitText;
    state.pdfUnitMap = pdfUnitMap(unitText, state.pdfWords.words);
  }
  const map = state.pdfUnitMap;
  if (!map || !map.length) {
    box.hidden = true;
    return;
  }
  const word = state.pdfWords.words[map[Math.min(index, map.length - 1)]];
  if (!word) {
    box.hidden = true;
    return;
  }
  const stage = image.parentElement;
  const imageRect = image.getBoundingClientRect();
  const stageRect = stage.getBoundingClientRect();
  if (imageRect.width < 10 || imageRect.height < 10) {
    box.hidden = true;
    return;
  }
  box.style.left = `${imageRect.left - stageRect.left + word.x * imageRect.width}px`;
  box.style.top = `${imageRect.top - stageRect.top + word.y * imageRect.height}px`;
  box.style.width = `${Math.max(2, word.w * imageRect.width)}px`;
  box.style.height = `${Math.max(2, word.h * imageRect.height)}px`;
  box.hidden = false;
}

/* ─────────────────────────── cinema view ─────────────────────────── */

function cinemaChapterForUnit(index) {
  const pages = (state.doc && state.doc.unitPages) || [];
  return pages[index] != null ? pages[index] : 0;
}

function updateCinemaCaption(i) {
  const unit = state.units[i];
  const text =
    state.translated && state.spoken && i === state.index
      ? state.spoken
      : (unit && unit.text) || '';
  $('#cinemaCaption').textContent = text;
}

async function ensureCinemaPlan(chapter, unitIndex) {
  const key = `${state.doc.id}|${chapter}`;
  if (state.cinema.planKey === key) return state.cinema.scenes;
  const data = await api(`/api/film/plan?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`);
  state.cinema.planKey = key;
  state.cinema.chapter = chapter;
  state.cinema.scenes = data.scenes || [];
  state.cinema.index = -1;

  return state.cinema.scenes;
}

function sceneForUnit(scenes, unit) {
  for (const scene of scenes) {
    if (unit >= scene.first && unit <= scene.last) return scene;
  }
  return null;
}

async function updateCinema(unitIndex) {
  if (!state.doc || state.view !== 'cinema') return;
  const token = ++state.cinema.token;
  const chapter = cinemaChapterForUnit(unitIndex);
  let scenes;
  try {
    scenes = await ensureCinemaPlan(chapter, unitIndex);
  } catch (_) {
    return;
  }
  if (token !== state.cinema.token) return;

  const scene = sceneForUnit(scenes, unitIndex);
  if (!scene) return;
  $('#cinemaScene').textContent = `Scene ${scene.index + 1} / ${scenes.length}`;

  if (scene.index !== state.cinema.index) {
    state.cinema.index = scene.index;
    showCinemaScene(chapter, scene);
  }
  prefetchCinema(chapter, scenes, scene.index);
}

const CINEMA_PHASES = new Set(['planning', 'reference', 'loading', 'painting', 'cleanup', 'polishing']);

/* The label for one still comes from the server's activity object, never from a
   guess here: a cold model load must not read as painting. */
function sceneActivityLabel(act) {
  const sceneNo = Number.isInteger(act.scene) ? act.scene + 1 : null;
  const where = sceneNo ? `scene ${sceneNo}` : 'the scene';
  let text;
  switch (act.phase) {
    case 'loading':
      text = act.coldStart
        ? 'Loading the stills engine — first still this session'
        : 'Loading the stills engine';
      break;
    case 'planning': text = `Planning ${where}`; break;
    case 'reference': text = 'Painting the character reference'; break;
    case 'painting': text = `Painting ${where}${paintStage(act)}`; break;
    case 'cancelled': text = `Cancelled ${where}`; break;
    case 'cleanup': text = `Cleaning up ${where}`; break;
    case 'polishing': text = `Polishing ${where}`; break;
    case 'placeholder': text = 'No stills engine on this machine — placeholder scene'; break;
    case 'failed': text = `Could not paint ${where}`; break;
    case 'queued': text = 'Waiting for the stills engine'; break;
    default: text = 'Waiting for the stills engine';
  }
  const queued = Math.max(0, (act.queued || 0) - (act.active || 0));
  if (queued && CINEMA_PHASES.has(act.phase)) text += ` · ${queued} queued`;
  const elapsed = stillElapsed(act);
  if (elapsed) text += ` · ${elapsed}`;
  return text;
}

/* What the painter itself reported for the still in hand (issue #81). On a GPU the
   stages pass in a second or two; on the CPU each is minutes, and without them a
   working paint looked exactly like a hung one. */
function paintStage(act) {
  if (act.stage === 'prompt') return ' — reading the prompt';
  if (act.stage === 'step' && act.steps) return ` — step ${act.step} of ${act.steps}`;
  if (act.stage === 'decode') return ' — finishing';
  return '';
}

/* Time on this still, from the server's own clock (startedAt and now come from the
   same machine, so a remote reader's clock cannot skew it). Quiet for the first
   twenty seconds: a GPU still is done before a counter would mean anything. */
function stillElapsed(act) {
  if (!CINEMA_PHASES.has(act.phase) || !act.startedAt || !act.now) return '';
  const seconds = Math.floor(act.now - act.startedAt);
  if (seconds < 20) return '';
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`;
}

function updateCinemaEngine(act) {
  const chip = $('#cinemaEngine');
  const bits = [act.model, act.profile].filter(Boolean);
  if (act.phase === 'placeholder') bits.push('placeholder');
  if (chip) {
    chip.textContent = bits.join(' · ');
    chip.hidden = !bits.length;
    // The chip can explain itself without shifting the layout: the reason is
    // a sentence, so it belongs on hover and in Settings.
    chip.title = act.phase === 'placeholder' ? act.detail || '' : '';
  }
}

function setCinemaBusy(busy) {
  const bar = $('.cinema-progress');
  if (!bar) return;
  bar.classList.toggle('is-busy', !!busy);
  const fill = $('#cinemaProgressFill');
  if (!fill) return;
  // An inline width left by the prepare pass would beat the CSS class.
  fill.style.width = busy ? '' : '0%';
}

/* A real fraction only when the painter counted the steps; otherwise the sliding
   hint, never a percentage the server cannot back up. */
function setCinemaProgress(act) {
  const bar = $('.cinema-progress');
  const fill = $('#cinemaProgressFill');
  if (!act.determinate || !bar || !fill) {
    setCinemaBusy(act.busy !== false);
    return;
  }
  bar.classList.remove('is-busy');
  fill.style.width = `${Math.round((100 * (act.step || 0)) / act.steps)}%`;
}

function showCinemaScene(chapter, scene) {
  const key = `${chapter}:${scene.index}`;
  const loading = $('#cinemaLoading');
  const label = $('#cinemaLoadingText');
  const retry = $('#cinemaRetry');
  const cancel = $('#cinemaCancel');
  const image = $('#cinemaImage');

  const cached = state.cinema.cache.get(key);
  if (cached) {
    setCinemaImage(cached);
    loading.hidden = true;
    setCinemaBusy(false);
    return;
  }

  state.cinema.sceneToken = (state.cinema.sceneToken || 0) + 1;
  const token = state.cinema.sceneToken;
  image.classList.remove('is-ready');
  if (retry) retry.hidden = true;
  const offerRetry = () => {
    if (!retry) return;
    retry.hidden = false;
    retry.onclick = () => {
      state.cinema.sceneToken += 1;
      showCinemaScene(chapter, scene);
    };
  };
  if (cancel) {
    cancel.hidden = false;
    // Cancel stops polling first, so no answer that was already on its way can queue
    // the scene again; then the server drops this book's queue and the still in hand.
    cancel.onclick = async () => {
      state.cinema.sceneToken += 1;
      cancel.hidden = true;
      setCinemaBusy(false);
      label.textContent = 'Cancelled — Retry paints this scene again';
      offerRetry();
      try {
        await api('/api/film/scene/cancel', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ doc: state.doc.id }),
        });
      } catch (err) {
        toast(err.message || 'Could not cancel the scene', 'error');
      }
    };
  }

  const attempt = async () => {
    if (token !== state.cinema.sceneToken) return;
    let data;
    try {
      data = await api('/api/film/scene', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ doc: state.doc.id, chapter, index: scene.index }),
      });
    } catch (err) {
      if (token !== state.cinema.sceneToken) return;
      loading.hidden = true;
      if (cancel) cancel.hidden = true;
      setCinemaBusy(false);
      toast(err.message || 'Could not paint that scene', 'error');
      return;
    }
    if (token !== state.cinema.sceneToken) return;

    const act = data.activity || {};
    updateCinemaEngine(act);

    if (data.ready) {
      state.cinema.cache.set(key, data.url);
      setCinemaImage(data.url);
      loading.hidden = true;
      if (cancel) cancel.hidden = true;
      setCinemaBusy(false);
      if (data.placeholder) {
        const chip = $('#cinemaEngine');
        if (chip) {
          chip.textContent = 'placeholder — no stills engine';
          chip.title = act.detail || '';
          chip.hidden = false;
        }
      }
      return;
    }

    loading.hidden = false;
    if (!state.cinema.preparing) label.textContent = sceneActivityLabel(act);
    setCinemaProgress(act);
    if (act.phase === 'failed') {
      setCinemaBusy(false);
      if (cancel) cancel.hidden = true;
      offerRetry();
      toast(act.error || 'Could not paint that scene', 'error');
      return;
    }
    setTimeout(attempt, 1300);
  };

  loading.hidden = false;
  label.textContent = 'Waiting for the stills engine…';
  setCinemaBusy(true);
  attempt();
}

function setCinemaImage(url) {
  const image = $('#cinemaImage');
  image.classList.remove('is-ready', 'cinema-zoom');
  image.src = url;
  image.onload = () => {
    void image.offsetWidth;
    image.classList.add('is-ready', 'cinema-zoom');
  };
}

function prefetchCinema(chapter, scenes, index) {
  // Scenes off means exactly that: the still on screen is painted, the ones
  // after it wait until you arrive. Chapter films are a separate switch.
  if (state.settings.autoScenes === false) return;
  for (let offset = 1; offset <= 2; offset++) {
    const scene = scenes[index + offset];
    if (!scene) break;
    const key = `${chapter}:${scene.index}`;
    // The Cinema state of the book that asked: opening another book replaces
    // state.cinema, and a late answer must land in the old one, not the new.
    const cinema = state.cinema;
    if (cinema.cache.has(key) || cinema.pending.has(key)) continue;
    const promise = api('/api/film/scene', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc: state.doc.id, chapter, index: scene.index }),
    })
      .then((data) => {
        // Not painted yet: leave it uncached so it is asked for again.
        if (data && data.ready && data.url) cinema.cache.set(key, data.url);
      })
      .catch(() => {})
      .finally(() => cinema.pending.delete(key));
    cinema.pending.set(key, promise);
  }
}

function filmPhaseLabel(job) {
  if (job.state === 'queued' || job.phase === 'queued') return 'Queued';
  if (job.state === 'done') return 'Ready';
  if (job.state === 'error') return 'Failed';
  if (job.state === 'cancelled') return 'Cancelled';
  const phase = job.phase || '';
  if (phase === 'images') return `Painting ${job.done || 0}/${job.total || 0}`;
  if (phase === 'narration') return `Narrating ${job.done || 0}/${job.total || 0}`;
  if (phase === 'video') return `Encoding ${job.done || 0}/${job.total || 0}`;
  return phase || 'Working';
}

function renderFilmQueue() {
  const box = $('#cinemaQueue');
  const jobs = [...state.cinema.jobs.values()].sort(
    (a, b) => (a.created || 0) - (b.created || 0)
  );
  box.hidden = jobs.length === 0;
  box.innerHTML = '';
  for (const job of jobs) {
    const element = document.createElement('div');
    element.className = 'film-job';
    if (job.state === 'done') element.classList.add('is-done');
    if (job.state === 'error') element.classList.add('is-error');
    const percent = job.total
      ? Math.min(100, Math.round(((job.done || 0) / job.total) * 100))
      : (job.state === 'done' ? 100 : 0);

    const head = document.createElement('div');
    head.className = 'film-job-head';
    const title = document.createElement('span');
    title.className = 'film-job-title';
    title.textContent = `Chapter ${(job.chapter || 0) + 1}`;
    const state = document.createElement('span');
    state.className = 'film-job-state';
    state.textContent = filmPhaseLabel(job);
    head.append(title, state);

    const bar = document.createElement('div');
    bar.className = 'film-job-bar';
    const fill = document.createElement('i');
    fill.style.width = `${percent}%`;
    bar.appendChild(fill);

    const actions = document.createElement('div');
    actions.className = 'film-job-actions';
    if (job.state === 'done') {
      const link = document.createElement('a');
      link.href = `/api/film/${job.id}/video`;
      link.download = '';
      link.textContent = 'Download';
      actions.appendChild(link);
    } else if (job.state === 'error') {
      const message = document.createElement('span');
      message.className = 'film-job-state';
      message.textContent = job.error ? job.error.slice(0, 90) : 'Failed';
      actions.appendChild(message);
    } else if (job.state !== 'cancelled') {
      const cancel = document.createElement('button');
      cancel.dataset.cancel = job.id;
      cancel.textContent = 'Cancel';
      actions.appendChild(cancel);
    }
    if (job.state === 'done' || job.state === 'error' || job.state === 'cancelled') {
      const dismiss = document.createElement('button');
      dismiss.dataset.dismiss = job.id;
      dismiss.textContent = 'Dismiss';
      actions.appendChild(dismiss);
    }

    element.append(head, bar, actions);
    box.appendChild(element);
  }

  // One obvious way to stop auto work: only queued auto jobs are drained, the
  // running chapter keeps its own Cancel. It hides once there is nothing left to
  // cancel, so the row does not linger beside a chapter that is still painting.
  const autoActive = jobs.some(
    (job) => job.auto && !['done', 'error', 'cancelled'].includes(job.state)
  );
  const autoQueued = jobs.some((job) => job.auto && job.state === 'queued');
  if (autoQueued || (state.cinema.autoRun && autoActive)) {
    const foot = document.createElement('div');
    foot.className = 'film-job-actions';
    const stop = document.createElement('button');
    stop.dataset.stopAuto = '1';
    stop.textContent = 'Stop auto-generation';
    foot.appendChild(stop);
    box.appendChild(foot);
  }
}

function startFilmPolling() {
  if (state.cinema.filmTimer) return;
  state.cinema.filmTimer = window.setInterval(pollFilms, 1500);
}

async function pollFilms() {
  const active = [...state.cinema.jobs.values()].filter(
    (job) => !['done', 'error', 'cancelled'].includes(job.state)
  );
  if (!active.length) {
    window.clearInterval(state.cinema.filmTimer);
    state.cinema.filmTimer = 0;
    return;
  }
  await Promise.all(active.map(async (job) => {
    try {
      const status = await api(`/api/film/${job.id}`);
      const wasDone = job.state === 'done';
      Object.assign(job, status);
      if (status.state === 'done' && !wasDone) {
        toast(`Chapter ${job.chapter + 1} film ready`);
        continueAutoRun(job);
      } else if (status.state === 'error') {
        toast(status.error || `Chapter ${job.chapter + 1} film failed`, 'error', 6000);
      }
    } catch (err) {
      job.state = 'error';
      job.error = err.message;
    }
  }));
  renderFilmQueue();
}

async function onFilmQueueClick(event) {
  const stopAuto = event.target.closest('[data-stop-auto]');
  if (stopAuto) {
    state.cinema.autoRun = null;
    try {
      const result = await api('/api/film/stop-auto', { method: 'POST' });
      const stopped = result.stopped || 0;
      toast(stopped
        ? `Stopped ${stopped} queued chapter${stopped === 1 ? '' : 's'} — the one painting continues`
        : 'No queued chapters to stop — the current one continues');
    } catch (err) {
      toast(err.message || 'Could not stop auto-generation', 'error');
    }
    renderFilmQueue();
    return;
  }
  const cancel = event.target.closest('[data-cancel]');
  if (cancel) {
    const id = cancel.dataset.cancel;
    try {
      await api(`/api/film/${id}`, { method: 'DELETE' });
    } catch (_) {}
    const job = state.cinema.jobs.get(id);
    if (job) {
      job.state = 'cancelled';
      job.phase = 'cancelled';
    }
    renderFilmQueue();
    return;
  }
  const dismiss = event.target.closest('[data-dismiss]');
  if (dismiss) {
    state.cinema.jobs.delete(dismiss.dataset.dismiss);
    renderFilmQueue();
  }
}

async function openSceneReview() {
  if (!state.doc) return;
  const chapter = cinemaChapterForUnit(state.index);
  let plan;
  let images;
  try {
    [plan, images] = await Promise.all([
      api(`/api/film/plan?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`),
      api(`/api/film/images?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`),
    ]);
  } catch (err) {
    toast(err.message || 'Could not load scenes', 'error');
    return;
  }
  sceneReview.chapter = chapter;
  sceneReview.scenes = plan.scenes || [];
  sceneReview.images = images.images || [];
  sceneReview.marked.clear();
  sceneReview.current = null;
  sceneReview.rect = null;
  sceneReview.busy = false;
  sceneReview.drag = null;
  $('#sceneEditor').hidden = true;
  $('#sceneGrid').hidden = false;
  $('#sceneRect').hidden = true;
  $('#sceneRegenArea').disabled = true;
  $('#scenePrompt').value = '';
  renderSceneGrid();
  $('#sceneStatus').textContent = sceneReview.images.length
    ? 'Click a scene to inspect it. Drag a box to regenerate only that area.'
    : 'No scenes planned for this chapter.';
  $('#sceneModal').hidden = false;
}

function updateSceneBatch() {
  const count = sceneReview.marked.size;
  const button = $('#sceneBatch');
  button.textContent = count ? `Regenerate marked (${count})` : 'Regenerate marked';
  button.disabled = sceneReview.busy || count === 0;
}

function renderSceneGrid() {
  const grid = $('#sceneGrid');
  grid.innerHTML = '';
  for (const item of sceneReview.images) {
    const tile = document.createElement('div');
    tile.className = 'scene-tile';
    tile.dataset.index = String(item.index);
    if (!item.url) tile.classList.add('is-missing');
    if (sceneReview.marked.has(item.index)) tile.classList.add('is-marked');

    if (item.url) {
      const image = document.createElement('img');
      image.src = item.url;
      image.alt = `Scene ${item.index + 1}`;
      image.loading = 'lazy';
      tile.appendChild(image);
    } else {
      tile.textContent = 'Not painted';
    }

    const mark = document.createElement('label');
    mark.className = 'scene-check';
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = sceneReview.marked.has(item.index);
    check.addEventListener('click', (event) => event.stopPropagation());
    check.addEventListener('change', () => {
      if (check.checked) sceneReview.marked.add(item.index);
      else sceneReview.marked.delete(item.index);
      tile.classList.toggle('is-marked', check.checked);
      updateSceneBatch();
    });
    mark.append(check, document.createTextNode(' Mark'));
    mark.addEventListener('click', (event) => event.stopPropagation());
    tile.appendChild(mark);

    const badge = document.createElement('span');
    badge.className = 'scene-index';
    badge.textContent = `Scene ${item.index + 1}`;
    tile.appendChild(badge);
    tile.addEventListener('click', () => openSceneEditor(item.index));
    grid.appendChild(tile);
  }
  updateSceneBatch();
}

function openSceneEditor(index) {
  const item = sceneReview.images.find((entry) => entry.index === index);
  sceneReview.current = index;
  sceneReview.rect = null;
  sceneReview.drag = null;
  $('#sceneGrid').hidden = true;
  $('#sceneEditor').hidden = false;
  $('#sceneEditorTitle').textContent =
    `Scene ${index + 1} / ${sceneReview.images.length}`;
  const image = $('#sceneEditImage');
  image.src = item && item.url ? item.url : '';
  image.alt = `Scene ${index + 1}`;
  $('#scenePrompt').value = '';
  $('#sceneRect').hidden = true;
  $('#sceneRegenArea').disabled = true;
  $('#sceneRegenWhole').disabled = sceneReview.busy;
  $('#sceneStatus').textContent = item && item.url
    ? 'Drag a box over the part to redraw, or regenerate the whole scene.'
    : 'This scene is not painted yet. Use Regenerate whole.';
}

function closeSceneEditor() {
  sceneReview.current = null;
  sceneReview.rect = null;
  sceneReview.drag = null;
  $('#sceneRect').hidden = true;
  $('#sceneEditor').hidden = true;
  $('#sceneGrid').hidden = false;
  $('#sceneStatus').textContent = 'Click a scene to inspect it. Drag a box to regenerate only that area.';
  updateSceneBatch();
}

function sceneImageBox() {
  const image = $('#sceneEditImage');
  const canvas = $('#sceneCanvas');
  if (!image.getAttribute('src')) return null;
  const imageRect = image.getBoundingClientRect();
  const canvasRect = canvas.getBoundingClientRect();
  if (imageRect.width < 10 || imageRect.height < 10) return null;
  return { imageRect, canvasRect };
}

function scenePoint(event) {
  const box = sceneImageBox();
  if (!box) return null;
  const x = (event.clientX - box.imageRect.left) / box.imageRect.width;
  const y = (event.clientY - box.imageRect.top) / box.imageRect.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return null;
  return { x, y };
}

function drawSceneRect() {
  const box = sceneImageBox();
  const overlay = $('#sceneRect');
  const rect = sceneReview.rect;
  if (!box || !rect) {
    overlay.hidden = true;
    return;
  }
  overlay.style.left = `${box.imageRect.left - box.canvasRect.left + rect.x * box.imageRect.width}px`;
  overlay.style.top = `${box.imageRect.top - box.canvasRect.top + rect.y * box.imageRect.height}px`;
  overlay.style.width = `${rect.w * box.imageRect.width}px`;
  overlay.style.height = `${rect.h * box.imageRect.height}px`;
  overlay.hidden = false;
}

function startSceneRect(event) {
  if (sceneReview.busy || sceneReview.current === null) return;
  const point = scenePoint(event);
  if (!point) return;
  event.preventDefault();
  sceneReview.rect = null;
  sceneReview.drag = { start: point };
  $('#sceneRect').hidden = true;
  $('#sceneRegenArea').disabled = true;
}

function moveSceneRect(event) {
  if (!sceneReview.drag) return;
  const point = scenePoint(event);
  if (!point) return;
  const start = sceneReview.drag.start;
  const rect = {
    x: Math.min(start.x, point.x),
    y: Math.min(start.y, point.y),
    w: Math.abs(point.x - start.x),
    h: Math.abs(point.y - start.y),
  };
  if (rect.w < 0.01 || rect.h < 0.01) return;
  sceneReview.rect = rect;
  drawSceneRect();
}

function endSceneRect() {
  if (!sceneReview.drag) return;
  sceneReview.drag = null;
  if (!sceneReview.rect || sceneReview.rect.w < 0.02 || sceneReview.rect.h < 0.02) {
    sceneReview.rect = null;
    $('#sceneRect').hidden = true;
  }
  $('#sceneRegenArea').disabled = sceneReview.busy || !sceneReview.rect;
}

function setSceneBusy(busy, message) {
  sceneReview.busy = busy;
  $('#sceneRegenWhole').disabled = busy || sceneReview.current === null;
  $('#sceneRegenArea').disabled = busy || !sceneReview.rect;
  $('#sceneBack').disabled = false;
  updateSceneBatch();
  if (message) $('#sceneStatus').textContent = message;
}

function applySceneImage(index, url) {
  const item = sceneReview.images.find((entry) => entry.index === index);
  if (item) item.url = url;
  const tile = document.querySelector(`.scene-tile[data-index="${index}"]`);
  if (tile) {
    tile.classList.remove('is-missing');
    const image = tile.querySelector('img');
    if (image) image.src = url;
    else renderSceneGrid();
  }
  if (sceneReview.current === index) $('#sceneEditImage').src = url;
}

function invalidateCinemaScene(chapter, index) {
  state.cinema.cache.delete(`${chapter}:${index}`);
  state.cinema.index = -1;
  if (state.view === 'cinema') {
    state.cinema.sceneToken++;
    updateCinema(state.index);
  }
}

async function regenerateScene(mode) {
  if (!state.doc || sceneReview.current === null || sceneReview.busy) return;
  const index = sceneReview.current;
  const payload = {
    doc: state.doc.id,
    chapter: sceneReview.chapter,
    index,
    mode,
    prompt: $('#scenePrompt').value.trim(),
  };
  if (mode === 'region') {
    if (!sceneReview.rect) return;
    payload.rect = [
      sceneReview.rect.x,
      sceneReview.rect.y,
      sceneReview.rect.w,
      sceneReview.rect.h,
    ];
  }
  setSceneBusy(
    true,
    mode === 'region' ? 'Regenerating selected area…' : 'Regenerating whole scene…',
  );
  try {
    const data = await api('/api/film/scene/regenerate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    applySceneImage(index, data.url);
    sceneReview.rect = null;
    $('#sceneRect').hidden = true;
    invalidateCinemaScene(sceneReview.chapter, index);
    $('#sceneStatus').textContent = `Scene ${index + 1} regenerated.`;
  } catch (err) {
    toast(err.message || 'Regeneration failed', 'error', 6000);
    $('#sceneStatus').textContent = err.message || 'Regeneration failed';
  } finally {
    setSceneBusy(false);
  }
}

async function regenerateMarked() {
  if (!state.doc || sceneReview.busy || !sceneReview.marked.size) return;
  const indices = [...sceneReview.marked];
  sceneReview.busy = true;
  updateSceneBatch();
  let done = 0;
  for (let position = 0; position < indices.length; position++) {
    const index = indices[position];
    $('#sceneStatus').textContent =
      `Regenerating marked scene ${position + 1} of ${indices.length}…`;
    try {
      const data = await api('/api/film/scene/regenerate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          doc: state.doc.id,
          chapter: sceneReview.chapter,
          index,
          mode: 'whole',
          prompt: '',
        }),
      });
      applySceneImage(index, data.url);
      invalidateCinemaScene(sceneReview.chapter, index);
      sceneReview.marked.delete(index);
      done += 1;
    } catch (err) {
      toast(`Scene ${index + 1}: ${err.message || 'regeneration failed'}`, 'error', 5000);
    }
  }
  sceneReview.busy = false;
  renderSceneGrid();
  $('#sceneStatus').textContent = `Regenerated ${done} scene${done === 1 ? '' : 's'}.`;
}

async function makeFilm() {
  if (!state.doc) return;
  const chapter = cinemaChapterForUnit(state.index);
  let plan;
  try {
    plan = await api(`/api/film/plan?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`);
  } catch (err) {
    toast(err.message || 'Could not plan the chapter film', 'error');
    return;
  }
  const auto = !!state.settings.autoFilms;
  if (!auto) {
    let perImage = state.settings.filmQuality === 'fast' ? 35 : 120;
    let quality = state.settings.filmQuality === 'fast' ? 'Fast' : 'High / manga · 1080p';
    try {
      // The CPU profile has one size and its own time per still, measured.
      const engine = await api('/api/engine');
      if (engine.cpu && engine.cpuEstimate) {
        perImage = engine.cpuEstimate.seconds;
        quality = `CPU · ${engine.cpuEstimate.width}x${engine.cpuEstimate.height}`;
      }
    } catch (_) { /* the GPU figures above are the fallback */ }
    const minutes = Math.max(1, Math.round(((plan.scenes || []).length * perImage) / 60));
    if (!confirm(
      `Create a film for chapter ${chapter + 1}?\n\n` +
      `${(plan.scenes || []).length} key images · ${quality}\n` +
      `Estimated ${minutes} min for images, then encoding.`
    )) return;
  }
  try {
    await queueChapterFilm(chapter, plan, auto);
    toast(auto
      ? `Chapter ${chapter + 1} queued — the remaining chapters follow when this one finishes`
      : `Chapter ${chapter + 1} queued — you can keep reading or film another chapter`);
  } catch (err) {
    toast(err.message, 'error');
  }
}

/* One queue, in chapter order. `plan` is passed only to skip a second round-trip
   when the caller already has it; the server clamps the chapter and reuses a
   rendered film, so continuing through finished chapters costs one request each. */
async function queueChapterFilm(chapter, plan = null, auto = false) {
  if (!state.doc) return null;
  if (plan === null) {
    plan = await api(`/api/film/plan?doc=${encodeURIComponent(state.doc.id)}&chapter=${chapter}`);
  }
  const job = await api(`/api/docs/${state.doc.id}/film`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ chapter, voice: state.voice, auto }),
  });
  state.cinema.jobs.set(job.id, { ...job, chapter });
  if (auto) {
    const last = Math.max(0, (plan.chapters || 1) - 1);
    state.cinema.autoRun = { docId: state.doc.id, next: chapter + 1, last };
  }
  renderFilmQueue();
  startFilmPolling();
  return job;
}

/* Auto mode continues only for the book still open and only while the setting
   is on: turning Auto Generate off stops new work without touching the job that
   is already painting. */
function continueAutoRun(job) {
  const run = state.cinema.autoRun;
  if (!run || !job.auto || !state.settings.autoFilms) return false;
  if (!state.doc || run.docId !== state.doc.id) { state.cinema.autoRun = null; return false; }
  if (run.next > run.last) {
    state.cinema.autoRun = null;
    toast('Auto Generate finished the remaining chapters');
    return false;
  }
  const busy = [...state.cinema.jobs.values()].some(
    (queued) => queued.chapter === run.next && !['done', 'error', 'cancelled'].includes(queued.state)
  );
  if (busy) return false;
  const chapter = run.next;
  run.next += 1;
  queueChapterFilm(chapter, null, true).catch((err) => {
    state.cinema.autoRun = null;
    toast(err.message || `Could not queue chapter ${chapter + 1}`, 'error');
  });
  return true;
}

function updateTranslationBar() {
  const bar = $('#translationBar');
  const show = !!(state.translated && state.spoken && state.doc && state.view !== 'cinema');
  bar.hidden = !show;
  if (!show) {
    state.translationSpans = [];
    return;
  }
  $('#translationLang').textContent = state.targetLang || 'tr';

  const text = $('#translationText');
  if (text.dataset.text !== state.spoken) {
    text.dataset.text = state.spoken;
    text.textContent = '';
    state.translationSpans = [];
    const tokens = state.spoken.match(/\S+\s*/g) || [];
    for (const token of tokens) {
      const parts = token.match(/^(\S+)([\s\S]*)$/);
      if (!parts) continue;
      const span = document.createElement('span');
      span.className = 'tw';
      span.textContent = parts[1];
      text.appendChild(span);
      state.translationSpans.push(span);
      if (parts[2]) text.appendChild(document.createTextNode(parts[2]));
    }
  }
  highlightTranslationWord(state.wordIdx >= 0 ? state.wordIdx : 0);
}

function highlightTranslationWord(index) {
  const spans = state.translationSpans;
  if (!spans.length) return;
  const active = spans[Math.min(Math.max(0, index), spans.length - 1)];
  for (const span of spans) {
    if (span !== active) span.classList.remove('is-active');
  }
  if (active) active.classList.add('is-active');
}

/* ─────────────────── word highlighting inside EPUB chapters ─────────────────── */

const BLOCK_TAGS = new Set([
  'P', 'DIV', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'LI', 'BLOCKQUOTE', 'SECTION',
  'ARTICLE', 'TR', 'FIGURE', 'FIGCAPTION', 'PRE', 'UL', 'OL', 'TABLE', 'HR',
]);

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function onChapterLoad() {
  const frame = $('#chapterFrame');
  if (!state.doc || state.doc.viewer !== 'epub' || frame.hidden) return;
  const chapter = parseInt(frame.dataset.chapter || '', 10);
  if (Number.isNaN(chapter)) return;

  const doc = frame.contentDocument;
  if (!doc || !doc.body) return;

  try {
    state.chapter = buildChapter(doc, chapter);
    if (state.chapter) {
      highlightChapterWord(state.wordIdx >= 0 ? state.wordIdx : 0, true);
    }
  } catch (err) {
    state.chapter = null;
  }
}

function buildChapter(doc, chapter) {
  const pages = state.doc.unitPages || [];
  const indices = [];
  for (let i = 0; i < pages.length; i++) {
    if (pages[i] === chapter) indices.push(i);
  }
  if (!indices.length) return null;

  // Flatten the chapter into text with a separator at block boundaries, so our
  // sentences (which were extracted with the same boundaries) can be located.
  const segments = [];
  let flat = '';

  const walk = (node) => {
    if (node.nodeType === 3) {
      const text = node.nodeValue;
      if (text) {
        segments.push({ start: flat.length, node });
        flat += text;
        // The extractor inserted a separator between every text node, so do
        // the same here; otherwise inline styling can split words differently.
        flat += ' ';
      }
      return;
    }
    if (node.nodeType !== 1) return;
    const tag = node.tagName;
    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'HEAD') return;
    if (tag === 'BR') {
      flat += '\n';
      return;
    }
    for (const child of node.childNodes) walk(child);
    if (BLOCK_TAGS.has(tag)) flat += '\n';
  };
  walk(doc.body);

  // Locate every sentence of this chapter, in reading order.
  const ranges = [];
  let cursor = 0;
  for (const index of indices) {
    const text = state.units[index].text;
    const words = text.split(/\s+/).filter(Boolean);
    let found = null;
    if (words.length) {
      try {
        const pattern = words.map(escapeRegExp).join('\\s+');
        const regex = new RegExp(pattern, 'g');
        regex.lastIndex = cursor;
        let match = regex.exec(flat);
        if (!match) {
          regex.lastIndex = 0;
          match = regex.exec(flat);
        }
        if (match) {
          found = { start: match.index, end: match.index + match[0].length, text: match[0] };
        }
      } catch (_) {
        found = null;
      }
    }
    ranges.push(found);
    if (found) cursor = found.end;
  }

  // Highlight styling lives inside the chapter document.
  const highlight = '#8b7bff';
  const ink = '#0d0724';
  const style = doc.createElement('style');
  style.textContent =
    `.mw{border-radius:2px}` +
    `.mw.speaking{background:${highlight};color:${ink};box-shadow:0 0 0 1px ${highlight}}`;
  doc.head.appendChild(style);

  // Wrap every word so highlighting is a class toggle.
  const spans = [];
  for (const segment of segments) {
    wrapSegment(doc, segment, spans);
  }
  spans.sort((a, b) => a.start - b.start);

  return { first: indices[0], ranges, spans, active: [], lastScroll: 0, lastUnit: -1 };
}

function wrapSegment(doc, segment, spans) {
  const node = segment.node;
  const text = node.nodeValue;
  if (!/\S/.test(text)) return;

  const fragment = doc.createDocumentFragment();
  const regex = /\S+\s*/g;
  let match;
  let last = 0;
  while ((match = regex.exec(text))) {
    if (match.index > last) {
      fragment.appendChild(doc.createTextNode(text.slice(last, match.index)));
    }
    const span = doc.createElement('span');
    span.className = 'mw';
    const parts = match[0].match(/^(\S+)([\s\S]*)$/);
    span.textContent = parts[1];
    fragment.appendChild(span);
    if (parts[2]) fragment.appendChild(doc.createTextNode(parts[2]));
    spans.push({
      el: span,
      start: segment.start + match.index,
      end: segment.start + match.index + parts[1].length,
    });
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    fragment.appendChild(doc.createTextNode(text.slice(last)));
  }
  if (node.parentNode) node.parentNode.replaceChild(fragment, node);
}

function highlightChapterWord(wordIndex, force = false) {
  const chapter = state.chapter;
  if (!chapter) return;

  const range = chapter.ranges[state.index - chapter.first];
  if (!range) return;

  if (!range.tokens) {
    range.tokens = [];
    const regex = /\S+\s*/g;
    let match;
    while ((match = regex.exec(range.text))) {
      range.tokens.push({ start: match.index, end: match.index + match[0].length });
    }
  }
  if (!range.tokens.length) return;

  const token = range.tokens[Math.min(Math.max(0, wordIndex), range.tokens.length - 1)];
  if (!token) return;

  const start = range.start + token.start;
  const end = range.start + token.end;

  if (!force && chapter.activeStart === start) return;
  chapter.activeStart = start;

  for (const element of chapter.active) element.classList.remove('speaking');
  chapter.active = [];

  // First span that ends after the token starts.
  let low = 0;
  let high = chapter.spans.length - 1;
  let first = chapter.spans.length;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (chapter.spans[mid].end > start) {
      first = mid;
      high = mid - 1;
    } else {
      low = mid + 1;
    }
  }

  for (let i = first; i < chapter.spans.length && chapter.spans[i].start < end; i++) {
    chapter.spans[i].el.classList.add('speaking');
    chapter.active.push(chapter.spans[i].el);
  }

  if (!chapter.active.length) return;
  // Book view scrolls through here, not through maybeAutoScroll(), so this is
  // where "Follow along" has to be honoured - without this the switch did nothing
  // while reading a chapter.
  if (!state.autoScroll) return;
  const element = chapter.active[0];
  const doc = element.ownerDocument;
  const view = doc.documentElement;
  const rect = element.getBoundingClientRect();
  const outside = rect.top < 90 || rect.bottom > view.clientHeight - 150;
  const now = performance.now();
  if (outside && (chapter.lastUnit !== state.index || now - chapter.lastScroll > 600)) {
    chapter.lastUnit = state.index;
    chapter.lastScroll = now;
    element.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
}

function clearChapterHighlight() {
  if (!state.chapter) return;
  for (const element of state.chapter.active) element.classList.remove('speaking');
  state.chapter.active = [];
  state.chapter.activeStart = null;
}

function scrollToUnit(i, behavior = 'smooth', reveal = false) {
  const unit = state.units[i];
  if (!unit || !unit.el) return;
  // Following the voice is a setting; landing on a sentence the reader chose is
  // not. Playback asks for nothing here, so it obeys the switch.
  if (!reveal && !state.autoScroll) return;
  const scroller = $('#readerScroll');
  const rect = unit.el.getBoundingClientRect();
  const bounds = scroller.getBoundingClientRect();
  const outside = rect.top < bounds.top + 90 || rect.bottom > bounds.bottom - 140;
  if (!outside) return;
  const target = scroller.scrollTop + rect.top - bounds.top - scroller.clientHeight * 0.34;
  scroller.scrollTo({ top: Math.max(0, target), behavior });
}

function maybeAutoScroll(t) {
  if (!state.autoScroll) return;
  const now = performance.now();
  if (now - state.lastScroll < 900) return;
  const el = state.activeWordEl;
  if (!el) return;
  const scroller = $('#readerScroll');
  const rect = el.getBoundingClientRect();
  const bounds = scroller.getBoundingClientRect();
  if (rect.top < bounds.top + 110 || rect.bottom > bounds.bottom - 150) {
    state.lastScroll = now;
    const target = scroller.scrollTop + rect.top - bounds.top - scroller.clientHeight * 0.42;
    scroller.scrollTo({ top: Math.max(0, target), behavior: 'smooth' });
  }
}

function setLoading(value) {
  state.loading = value;
  updatePlayerUI();
}

function updatePlayerUI() {
  const player = $('#player');
  player.classList.toggle('is-playing', state.playing);
  player.classList.toggle('is-loading', state.loading);
  player.classList.toggle('is-idle', !state.doc);
  $('#reader').classList.toggle('is-playing', state.playing);
  $('#playBtn').setAttribute('aria-label', state.playing ? 'Pause' : 'Play');
  $('#playBtn').title = state.playing ? 'Pause (space)' : 'Play (space)';
  updateMediaSession();
}

function setupMediaSession() {
  if (!('mediaSession' in navigator)) return;
  try {
    navigator.mediaSession.setActionHandler('play', () => togglePlay());
    navigator.mediaSession.setActionHandler('pause', () => pause());
    navigator.mediaSession.setActionHandler('previoustrack', () => prevSentence());
    navigator.mediaSession.setActionHandler('nexttrack', () => nextSentence());
    navigator.mediaSession.setActionHandler('seekbackward', () => {
      audio.currentTime = Math.max(0, audio.currentTime - 10);
    });
    navigator.mediaSession.setActionHandler('seekforward', () => {
      audio.currentTime = Math.min(audio.duration || 0, audio.currentTime + 10);
    });
  } catch (_) {}
}

function updateMediaSession() {
  if (!('mediaSession' in navigator)) return;
  try {
    if (state.doc && state.mediaTitle !== state.doc.id + state.voice) {
      state.mediaTitle = state.doc.id + state.voice;
      navigator.mediaSession.metadata = new MediaMetadata({
        title: state.doc.title,
        artist: 'Rhapsode',
        album: `${state.voice} · Kokoro-82M`,
      });
    }
    navigator.mediaSession.playbackState = state.playing ? 'playing' : 'paused';
  } catch (_) {}
}

function seekToFraction(e) {
  if (!state.doc) return;
  const rect = e.currentTarget.getBoundingClientRect();
  const frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
  const targetChars = frac * state.totalChars;
  let acc = 0;
  let i = 0;
  for (; i < state.units.length; i++) {
    if (acc + state.docChars[i] >= targetChars) break;
    acc += state.docChars[i];
  }
  playUnit(Math.min(i, state.units.length - 1), { restart: true });
}

function setSpeed(speed) {
  state.speed = speed;
  audio.playbackRate = speed;
  $('#speedSel').value = String(speed);
  savePosition(true);
}

function cycleSpeed(direction) {
  const current = state.speed;
  const idx = SPEEDS.findIndex((s) => Math.abs(s - current) < 0.001);
  const next = Math.min(SPEEDS.length - 1, Math.max(0, (idx < 0 ? 2 : idx) + direction));
  setSpeed(SPEEDS[next]);
}

function setVoice(voice) {
  if (!voice || voice === state.voice) return;
  const wasPlaying = state.playing;
  state.voice = voice;
  resetClips();
  state.gen++;
  audio.pause();
  audio.removeAttribute('src');
  state.audioIndex = -1;
  state.words = [];
  clearWordHighlight();
  if (state.doc && wasPlaying) {
    playUnit(state.index, { restart: true });
  } else if (state.doc) {
    setCurrentUnit(state.index, { reveal: true });
    updatePlayerUI();
  }
  savePosition(true);
  toast('Voice changed');
}

function savePosition(immediate = false) {
  if (!state.doc) return;
  clearTimeout(state.saveTimer);
  const commit = async () => {
    try {
      await api(`/api/docs/${state.doc.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ position: state.index, voice: state.voice, speed: state.speed }),
      });
      state.doc.position = state.index;
      state.doc.voice = state.voice;
      state.doc.speed = state.speed;
      const doc = state.docs.find((d) => d.id === state.doc.id);
      if (doc) {
        doc.position = state.index;
        doc.voice = state.voice;
        doc.speed = state.speed;
        const fill = document.querySelector(`.lib-item[data-id="${doc.id}"] .lib-progress i`);
        if (fill && state.units.length) {
          fill.style.width = `${Math.min(100, (state.index / state.units.length) * 100)}%`;
        }
      }
    } catch (_) {}
  };
  if (immediate) commit();
  else state.saveTimer = setTimeout(commit, 700);
}

/* ─────────────────────────── search ─────────────────────────── */

const searchView = {
  seq: 0,
  timer: 0,
  poll: 0,
  query: '',
  recent: '',
  hits: [],
  data: null,
  status: null,
  backfilled: false,
  selected: -1,
};

function openSearch() {
  const modal = $('#searchModal');
  const input = $('#searchInput');
  modal.hidden = false;
  loadSearchStatus();
  setTimeout(() => {
    input.focus();
    input.select();
  }, 40);
  if (input.value.trim()) runSearch();
}

async function loadSearchStatus() {
  let status = null;
  try {
    status = await api('/api/search/status');
  } catch (_) {}
  searchView.status = status;
  renderSearchNote();
  if (!status) return;
  const indexing = status.indexing || {};
  if ((status.pending || 0) > 0 && !indexing.running) startReindex(true);
}

async function startReindex(silent = false) {
  clearTimeout(searchView.poll);
  try {
    const res = await api('/api/search/index', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    if (res && res.status) searchView.status = res.status;
    renderSearchNote();
    if (!silent) toast('Indexing your library in the background');
    scheduleSearchPoll();
  } catch (err) {
    if (!silent) toast(err.message, 'error');
  }
}

async function downloadSearchModel() {
  try {
    await api('/api/search/model', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ download: true }),
    });
    toast('Downloading the search model in the background');
    scheduleSearchPoll();
  } catch (err) {
    toast(err.message, 'error');
  }
}

function scheduleSearchPoll() {
  clearTimeout(searchView.poll);
  searchView.poll = setTimeout(pollSearch, 1200);
}

async function pollSearch() {
  if ($('#searchModal').hidden) return;
  let status = null;
  try {
    status = await api('/api/search/status');
  } catch (_) {
    return;
  }
  searchView.status = status;
  renderSearchNote();
  const indexing = status.indexing || {};
  const semantic = status.semantic || {};
  if (semantic.available && !searchView.backfilled) {
    // Books indexed before the model arrived still need their vectors.
    searchView.backfilled = true;
    startReindex(true);
    return;
  }
  const busy = indexing.running || (status.pending || 0) > 0 || semantic.state === 'downloading';
  if (busy && !indexing.lastError) {
    scheduleSearchPoll();
    return;
  }
  if (searchView.query.trim()) runSearch();
}

function clearSearchNote() {
  const note = $('#searchNote');
  if (!note) return;
  // Removing the children rather than only setting `hidden` guarantees no part of
  // the note - the progress bar in particular - can outlive the note itself and be
  // painted in the gap above the results.
  note.textContent = '';
  note.hidden = true;
}

function renderSearchNote() {
  const note = $('#searchNote');
  note.textContent = '';
  const status = searchView.status;
  if (!status) {
    clearSearchNote();
    return;
  }
  const indexing = status.indexing || {};
  const semantic = status.semantic || {};
  const parts = [];

  if (indexing.running) {
    const done = indexing.done || 0;
    const total = indexing.total || 0;
    parts.push(total ? `Indexing your library… ${done} of ${total} books` : 'Indexing your library…');
  } else if (indexing.lastError) {
    const error = document.createElement('span');
    error.className = 'search-error';
    error.textContent = `Indexing stopped: ${indexing.lastError}`;
    parts.push(error);
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = 'Try again';
    retry.addEventListener('click', () => startReindex(false));
    parts.push(retry);
  } else if ((status.pending || 0) > 0) {
    parts.push(`${status.pending} ${status.pending === 1 ? 'book is' : 'books are'} waiting to be indexed`);
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Index now';
    button.addEventListener('click', () => startReindex(false));
    parts.push(button);
  }

  if (semantic.state === 'downloading') {
    const progress = Math.round((semantic.progress || 0) * 100);
    parts.push(`Downloading the meaning model… ${progress}%`);
    const bar = document.createElement('span');
    bar.className = 'search-progress';
    const fill = document.createElement('i');
    fill.style.width = `${progress}%`;
    bar.appendChild(fill);
    parts.push(bar);
    scheduleSearchPoll();
  } else if (!semantic.available && semantic.state !== 'off') {
    parts.push(
      semantic.error
        ? semantic.error
        : 'Keyword search only — the meaning model is not downloaded (23 MB, Apache-2.0, CPU only).'
    );
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = semantic.state === 'error' ? 'Try again' : 'Download';
    button.addEventListener('click', downloadSearchModel);
    parts.push(button);
    if (semantic.licence) parts.push(licenceLink(semantic.licence));
  } else if (semantic.licence && semantic.licence.missing) {
    // The model works; the licence text it came with is not beside it (S9).
    parts.push(semantic.error || 'The meaning model\'s licence file is missing.');
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Download the licence';
    button.addEventListener('click', downloadSearchModel);
    parts.push(button);
    parts.push(licenceLink(semantic.licence));
  }

  if (!parts.length) {
    clearSearchNote();
    return;
  }
  note.hidden = false;
  for (const part of parts) {
    if (typeof part === 'string') {
      const span = document.createElement('span');
      span.textContent = part;
      note.appendChild(span);
    } else {
      note.appendChild(part);
    }
  }
}

async function runSearch() {
  clearTimeout(searchView.timer);
  const query = $('#searchInput').value.trim();
  searchView.query = query;
  const seq = ++searchView.seq;
  if (!query) {
    searchView.hits = [];
    $('#searchResults').textContent = '';
    $('#searchState').textContent = 'Type to search every book in your library.';
    return;
  }
  $('#searchState').textContent = 'Searching…';
  try {
    const params = new URLSearchParams({ q: query, limit: '30' });
    if (searchView.recent) params.set('recent', searchView.recent);
    const data = await api(`/api/search?${params}`);
    if (seq !== searchView.seq) return;
    searchView.data = data;
    renderSearchResults(data);
  } catch (err) {
    if (seq !== searchView.seq) return;
    $('#searchResults').textContent = '';
    $('#searchState').textContent = err.message;
  }
}

function searchWindowLabel(recent) {
  if (recent === '7d') return 'this week';
  if (recent === '30d') return 'this month';
  return '';
}

function renderSearchResults(data) {
  const results = $('#searchResults');
  results.textContent = '';
  searchView.hits = data.hits || [];
  searchView.selected = -1;
  const windowLabel = searchWindowLabel(searchView.recent);
  const mode = data.mode === 'hybrid' ? 'words and meaning' : 'keywords only';
  const count = data.total || 0;
  if (count) {
    $('#searchState').textContent =
      `${count} ${count === 1 ? 'passage' : 'passages'} · ${data.tookMs} ms · ${mode}` +
      (windowLabel ? ` · read ${windowLabel}` : '');
  } else {
    $('#searchState').textContent =
      `Nothing found${windowLabel ? ` in books you read ${windowLabel}` : ''} — try fewer or different words.`;
  }
  if (!searchView.hits.length) {
    const empty = document.createElement('p');
    empty.className = 'search-empty';
    empty.textContent = data.mode === 'hybrid'
      ? 'Searched the words and the meaning of your query.'
      : 'Searched the words in your library. Meaning search is not available.';
    results.appendChild(empty);
    return;
  }
  const groups = new Map();
  for (const hit of searchView.hits) {
    if (!groups.has(hit.docId)) groups.set(hit.docId, { title: hit.title, hits: [] });
    groups.get(hit.docId).hits.push(hit);
  }
  for (const group of groups.values()) {
    const head = document.createElement('div');
    head.className = 'search-book';
    head.textContent = group.title;
    const tally = document.createElement('span');
    tally.textContent = `${group.hits.length} ${group.hits.length === 1 ? 'passage' : 'passages'}`;
    head.appendChild(tally);
    results.appendChild(head);
    for (const hit of group.hits) results.appendChild(searchHitButton(hit));
  }
}

function searchLocation(hit) {
  const parts = [];
  if (hit.chapterTitle) parts.push(hit.chapterTitle);
  if (hit.page) parts.push(`page ${hit.page + 1}`);
  parts.push(`sentence ${hit.unit + 1}${hit.unitCount ? ` of ${hit.unitCount}` : ''}`);
  return parts.join(' · ');
}

function searchHitButton(hit) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'search-hit';
  button.dataset.chunk = String(hit.chunkId);
  button.setAttribute('aria-label', `${hit.title}: ${hit.snippet ? hit.snippet.text : ''}`);

  const snippet = document.createElement('span');
  const text = (hit.snippet && hit.snippet.text) || '';
  let cursor = 0;
  for (const range of (hit.snippet && hit.snippet.highlights) || []) {
    const start = Math.max(0, Math.min(text.length, range[0]));
    const stop = Math.max(start, Math.min(text.length, range[1]));
    if (start > cursor) snippet.appendChild(document.createTextNode(text.slice(cursor, start)));
    const mark = document.createElement('mark');
    mark.textContent = text.slice(start, stop);
    snippet.appendChild(mark);
    cursor = stop;
  }
  if (cursor < text.length) snippet.appendChild(document.createTextNode(text.slice(cursor)));

  const where = document.createElement('span');
  where.className = 'search-where';
  where.textContent = searchLocation(hit);
  button.append(snippet, where);
  button.addEventListener('click', () => openSearchHit(hit));
  return button;
}

async function openSearchHit(hit) {
  const jump = hit.jump || {};
  closeModals();
  await openDoc(jump.docId || hit.docId, { position: jump.unit != null ? jump.unit : hit.unit });
  requestAnimationFrame(() =>
    flashSearchMatch(jump.unit != null ? jump.unit : hit.unit, jump.terms || [])
  );
}

function flashSearchMatch(unitIndex, terms) {
  if (state.view !== 'text') return; // the page view already turned to the page
  const unit = state.units[unitIndex];
  if (!unit || !unit.el) return;
  ensureSpans(unit);
  const wanted = (terms || []).map((term) => term.toLowerCase());
  if (!wanted.length) return;
  for (const span of unit.spans) {
    const word = span.textContent.replace(/^[^\w]+|[^\w]+$/g, '').toLowerCase();
    if (word && wanted.includes(word)) span.classList.add('is-match');
  }
}

function clearSearchMatch() {
  $$('.w.is-match').forEach((span) => span.classList.remove('is-match'));
}

function onSearchKey(event) {
  if (event.key === 'Escape') {
    closeModals();
    return;
  }
  const hits = $$('#searchResults .search-hit');
  if (event.key === 'Enter') {
    if (!hits.length) {
      runSearch();
      return;
    }
    const inside = hits.includes(document.activeElement);
    const target = inside ? document.activeElement : hits[Math.max(0, searchView.selected)];
    if (target) {
      event.preventDefault();
      target.click();
    }
    return;
  }
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    if (!hits.length) return;
    event.preventDefault();
    const current = hits.indexOf(document.activeElement);
    const next = event.key === 'ArrowDown'
      ? (current < 0 ? 0 : Math.min(hits.length - 1, current + 1))
      : (current <= 0 ? 0 : current - 1);
    searchView.selected = next;
    hits[next].focus();
  }
}

/* ─────────────────────────── add flows ─────────────────────────── */

function openAdd() {
  $('#addModal').hidden = false;
  switchTab('paste');
  focusSoon('#pasteText');
}

function closeModals() {
  $('#addModal').hidden = true;
  $('#settingsModal').hidden = true;
  $('#sceneModal').hidden = true;
  $('#searchModal').hidden = true;
  $('#librarianModal').hidden = true;
  clearTimeout(searchView.poll);
  sceneReview.drag = null;
  sceneReview.rect = null;
}

function switchTab(name) {
  $$('.tab').forEach((t) => {
    const active = t.dataset.tab === name;
    t.classList.toggle('is-active', active);
    t.setAttribute('aria-selected', String(active));
  });
  $$('.panel').forEach((p) => (p.hidden = p.dataset.panel !== name));
  if (name === 'url') focusSoon('#urlInput');
}

/**
 * Move focus into a field without stealing it back from the user.
 *
 * This used to be `setTimeout(..., 40)`, and that timer fired *after* a fast
 * typist had already clicked the title: their first keystrokes were pulled into
 * the text box, the title stayed empty, and the document was saved as
 * "Untitled". The smoke suite caught it on a fast runner for months of nobody
 * looking; the guard keeps the convenience without the theft.
 */
function focusSoon(selector) {
  requestAnimationFrame(() => {
    const active = document.activeElement;
    const onAButton = active && active.tagName === 'BUTTON';
    if (active && active !== document.body && !onAButton) return;  // the user is already typing
    const field = $(selector);
    if (field && field.offsetParent !== null) field.focus();
  });
}

// One rule for "is there something to read here". The button used to disable below three
// words while the handler silently rejected anything under ten characters, so `a b c` looked
// ready and did nothing at all when clicked (issue #148).
const PASTE_MIN_WORDS = 3;

function pasteWords(text) {
  return (text.match(/[A-Za-z0-9\u3040-\u30ff\u4e00-\u9fff]+/g) || []).length;
}

function updatePasteCount() {
  const text = $('#pasteText').value.trim();
  const words = pasteWords(text);
  const count = $('#pasteCount');
  if (count) {
    count.textContent = words >= PASTE_MIN_WORDS
      ? `${words.toLocaleString()} words`
      : `${words.toLocaleString()} of ${PASTE_MIN_WORDS} words - a sentence or two is enough`;
  }
  $('#pasteAdd').disabled = words < PASTE_MIN_WORDS;
}

async function addPasted() {
  const text = $('#pasteText').value.trim();
  if (pasteWords(text) < PASTE_MIN_WORDS) {
    toast(`Add at least ${PASTE_MIN_WORDS} words to read.`);
    updatePasteCount();
    return;
  }
  const title = $('#pasteTitle').value.trim();
  $('#pasteAdd').disabled = true;
  try {
    const doc = await api('/api/docs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, text }),
    });
    $('#pasteText').value = '';
    $('#pasteTitle').value = '';
    updatePasteCount();
    closeModals();
    await refreshLibrary();
    await openDoc(doc.id, { autoplay: true });
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    // Re-derive, do not just re-enable: after a failed request with a short paste the
    // button must not become clickable while the text is still too short.
    updatePasteCount();
  }
}

async function addUrl() {
  const url = $('#urlInput').value.trim();
  if (!url) return;
  const button = $('#urlAdd');
  button.disabled = true;
  button.textContent = 'Fetching…';
  try {
    const doc = await api('/api/docs/url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    $('#urlInput').value = '';
    closeModals();
    await refreshLibrary();
    await openDoc(doc.id, { autoplay: true });
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    button.disabled = false;
    button.textContent = 'Fetch & read';
  }
}

async function addFile(file) {
  const allowed = /\.(pdf|epub|txt|md|markdown|docx|rtf|html?|png|jpe?g|tiff?|bmp|webp|heic|heif)$/i;
  if (!allowed.test(file.name)) {
    toast('Unsupported file type', 'error');
    return;
  }
  closeModals();
  const pending = toast(`Reading ${file.name}…`, 'info', 0);
  try {
    const form = new FormData();
    form.append('file', file);
    const doc = await api('/api/docs/upload', { method: 'POST', body: form });
    pending.remove();
    if (doc.ocr && doc.ocr.ocrPages) {
      if (doc.ocr.images) {
        toast('OCR read the image');
      } else {
        const pages = doc.ocr.ocrPages;
        const note = doc.ocr.truncated ? ' · page limit reached' : '';
        toast(`OCR read ${pages} page${pages === 1 ? '' : 's'}${note}`);
      }
    }
    await refreshLibrary();
    await openDoc(doc.id, { autoplay: true });
  } catch (err) {
    pending.remove();
    toast(err.message, 'error', 5000);
  }
}

async function addSample() {
  try {
    const doc = await api('/api/docs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'The Time Machine — H. G. Wells', text: SAMPLE }),
    });
    await refreshLibrary();
    await openDoc(doc.id, { autoplay: true });
  } catch (err) {
    toast(err.message, 'error');
  }
}

/* ─────────────────────────── export ─────────────────────────── */

function exportFileName(format) {
  const title = (state.doc && state.doc.title) || 'murmur';
  const safe = title.replace(/[^\w\s-]/g, '').trim().slice(0, 80) || 'murmur';
  return `${safe}.${(format && format.ext) || 'mp3'}`;
}

/* Ask where the file should go before any audio is made. Browsers that can write
   to the chosen file directly (Edge, Chrome) get a real save dialog; the rest get
   an ordinary download plus a toast naming the folder, because a page cannot
   choose a path. The format comes from the server: without ffmpeg an export is a
   WAV, and naming it .mp3 put the wrong extension on the bytes. */
async function pickExportHandle(format) {
  if (typeof window.showSaveFilePicker !== 'function') return null;
  const ext = (format && format.ext) || 'mp3';
  const audio = ext === 'wav'
    ? { description: 'WAV audio', accept: { 'audio/wav': ['.wav'] } }
    : { description: 'MP3 audio', accept: { 'audio/mpeg': ['.mp3'] } };
  try {
    return await window.showSaveFilePicker({
      suggestedName: exportFileName(format),
      types: [audio],
    });
  } catch (err) {
    if (err && err.name === 'AbortError') return 'cancelled';
    return null; // a blocked dialog must fall back, not fail the export
  }
}

async function saveExport(job, handle, format) {
  const url = `/api/export/${job.id}/file`;
  if (!handle) {
    download(url);
    toast(`Saved ${job.suggestedName || exportFileName(format)} to your Downloads folder`, 'info', 5000);
    return;
  }
  const response = await fetch(url);
  if (!response.ok) throw new Error('The export file could not be read');
  const blob = await response.blob();
  const writable = await handle.createWritable();
  await writable.write(blob);
  await writable.close();
  toast(`Saved ${handle.name}`, 'info', 4000);
  // The bytes are where the reader asked for them now, so the copy under the data
  // directory is not left behind.
  fetch(`${url}?consume=1`).catch(() => {});
}

async function exportDoc() {
  if (!state.doc) return;
  const format = await api('/api/export/format').catch(() => ({ ext: 'mp3', mime: 'audio/mpeg' }));
  const handle = await pickExportHandle(format);
  if (handle === 'cancelled') return;
  try {
    const job = await api(`/api/docs/${state.doc.id}/export`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice: state.voice }),
    });
    const el = toast(`Exporting 0 of ${job.total} sentences…`, 'info', 0);
    const label = el.querySelector('.toast-text');
    let failures = 0;
    // One poll at a time: a status call slower than the interval let two callbacks
    // both see "done" and save the file twice, the second failing after the first
    // had already taken it.
    let polling = false;
    let finished = false;
    const timer = setInterval(async () => {
      if (polling || finished) return;
      polling = true;
      try {
        const status = await api(`/api/export/${job.id}`);
        if (finished) return;
        failures = 0;
        if (status.state !== 'running' && status.state !== 'queued') finished = true;
        if (status.state === 'running' || status.state === 'queued') {
          label.textContent = `Exporting ${status.done} of ${status.total} sentences…`;
        } else if (status.state === 'done') {
          clearInterval(timer);
          el.remove();
          saveExport(status, handle, format).catch((err) => toast(err.message, 'error'));
        } else if (status.state === 'error') {
          clearInterval(timer);
          el.remove();
          toast(status.error || 'Export failed', 'error');
        } else if (status.state === 'cancelled') {
          clearInterval(timer);
          el.remove();
          toast('Export cancelled', 'info');
        }
      } catch (err) {
        // One failed poll is a hiccup; three in a row means the export is not coming
        // back. Either way the permanent "Exporting…" toast has to go.
        failures += 1;
        if (failures >= 3) {
          finished = true;
          clearInterval(timer);
          el.remove();
          toast(`Export stopped answering: ${err.message}`, 'error');
        }
      } finally {
        polling = false;
      }
    }, 900);
  } catch (err) {
    toast(err.message, 'error');
  }
}

function download(url) {
  const a = document.createElement('a');
  a.href = url;
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/* ─────────────────────────── misc ─────────────────────────── */

function setFocus(on) {
  document.body.classList.toggle('focus', on);
  const button = $('#focusBtn');
  if (button) {
    button.title = on ? 'Show UI (F)' : 'Hide UI (F)';
    button.setAttribute('aria-pressed', String(on));
  }
  if (on) toast('UI hidden — press F or Esc to show it', 'info', 2200);
}

function toggleFocus() {
  setFocus(!document.body.classList.contains('focus'));
}

function onKeyDown(e) {
  const tag = (e.target.tagName || '').toLowerCase();
  const typing = ['input', 'textarea', 'select'].includes(tag) || e.target.isContentEditable;

  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'f') {
    e.preventDefault();
    openSearch();
    return;
  }
  if (e.key === 'Escape') {
    closeModals();
    document.body.classList.remove('sidebar-open');
    if (document.body.classList.contains('focus')) setFocus(false);
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'n') {
    e.preventDefault();
    openAdd();
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key === ',') {
    e.preventDefault();
    openSettings();
    return;
  }
  if (typing) return;
  if ((tag === 'button' || tag === 'a') && (e.key === ' ' || e.key === 'Enter')) return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;

  switch (e.key) {
    case ' ':
      e.preventDefault();
      togglePlay();
      break;
    case 'ArrowRight':
      e.preventDefault();
      nextSentence();
      break;
    case 'ArrowLeft':
      e.preventDefault();
      prevSentence();
      break;
    case ']':
      cycleSpeed(1);
      break;
    case '[':
      cycleSpeed(-1);
      break;
    case '+':
    case '=':
      bumpFont(1);
      break;
    case '-':
      bumpFont(-1);
      break;
    case 'f':
    case 'F':
      toggleFocus();
      break;
    case 'v':
    case 'V': {
      const views = ['book', 'cinema'];
      const active = state.view === 'cinema' ? 'cinema' : 'book';
      const at = views.indexOf(active);
      setView(views[(at + 1) % views.length]);
      break;
    }
    case 'c':
    case 'C':
      if (state.doc && state.doc.toc && state.doc.toc.length) {
        document.body.classList.add('sidebar-open');
        setSidePanel('contents');
      }
      break;
    default:
      break;
  }
}

// Small handle for debugging and local scripting.
window.murmur = { state, audio, openDoc, playUnit, setSpeed, setVoice, pause };
