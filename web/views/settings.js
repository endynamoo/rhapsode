// The Settings panel: appearance (theme, font size, reading font), voice and
// speed, stills and auto-generate, engine profile, remote access.
//
// Extracted from app.js unchanged. Everything it needs arrives through `deps`
// rather than being reached for in the module scope, so the seam is visible: a
// function that needs something new has to ask for it here.
export function createSettingsView(deps) {
  const { $, $$, api, state, toast, syncVoiceSelects, renderPage, sceneActivityLabel } = deps;
  // Whether the active engine profile paints on the CPU; set by refreshEngine.
  let engineOnCpu = false;

  function applySettings() {
    const s = state.settings;
    const theme = window.applyRhapsodeTheme ? window.applyRhapsodeTheme(s.theme) : null;
    if (theme) {
      state.settings.theme = theme.id;
      const current = $('#themeCurrent');
      if (current) current.textContent = `${theme.name} · ${theme.mode}`;
      const select = $('#setThemeSelect');
      if (select && select.value !== theme.id) select.value = theme.id;
      updateThemePreview(theme);
    }
    const stack = window.rhapsodeFontStack ? window.rhapsodeFontStack(s.font) : '';
    if (stack) document.documentElement.style.setProperty('--font-read', stack);
    else document.documentElement.style.removeProperty('--font-read');
    document.documentElement.style.setProperty('--read-size', `${s.fontSize}px`);
    state.autoScroll = s.autoScroll;
    $('#autoBtn').classList.toggle('is-on', state.autoScroll);
    $('#fontSizeLabel').textContent = s.fontSize;
    $('#setFontSize').value = s.fontSize;
    const fontSelect = $('#setFontFamily');
    if (fontSelect && fontSelect.options.length) fontSelect.value = s.font;
    $$('#setFilmQuality button').forEach((b) =>
      b.classList.toggle('is-active', b.dataset.filmQuality === (s.filmQuality || 'high'))
    );
    $('#setAutoScroll').setAttribute('aria-checked', String(s.autoScroll));
    $('#setRemote').setAttribute('aria-checked', String(!!s.remoteAccess));
    $('#setTranslate').setAttribute('aria-checked', String(s.translateToVoice !== false));
    $('#setHighlightWords').setAttribute('aria-checked', String(s.highlightWords !== false));
    const librarian = $('#setLibrarian');
    if (librarian) librarian.setAttribute('aria-checked', String(s.librarianEnabled === true));
    // On the CPU profile both passes are off whatever the saved setting says (issue #81).
    $('#setPolish').setAttribute('aria-checked', String(!engineOnCpu && s.polishStills !== false));
    $('#setWarmStills').setAttribute('aria-checked', String(s.warmStills !== false));
    $('#setPolishFaces').setAttribute('aria-checked', String(!engineOnCpu && s.polishFaces === true));
    $('#setAutoScenes').setAttribute('aria-checked', String(s.autoScenes !== false));
    $('#setAutoFilms').setAttribute('aria-checked', String(!!s.autoFilms));
    syncVoiceSelects();
    $('#speedSel').value = String(state.speed);
    if (state.doc && state.doc.viewer === 'epub' && state.view === 'page' && !$('#pageView').hidden) {
      const frame = $('#chapterFrame');
      frame.dataset.url = '';
      renderPage(state.page);
    }
    try {
      localStorage.setItem('murmur.theme', s.theme);
      localStorage.setItem('murmur.font', s.font);
    } catch (_) {}
  }

  function renderThemeOptions() {
    const select = $('#setThemeSelect');
    if (!select || !window.RHAPSODE_THEMES) return;
    select.innerHTML = '';
    // Two groups rather than one long list: picking a light theme is a different
    // intent from picking a dark one, and the count is 20.
    const groups = { dark: document.createElement('optgroup'), light: document.createElement('optgroup') };
    groups.dark.label = 'Dark';
    groups.light.label = 'Light';
    for (const theme of window.RHAPSODE_THEMES) {
      const option = document.createElement('option');
      option.value = theme.id;
      option.textContent = theme.name;
      if (theme.note) option.title = theme.note;
      (groups[theme.mode] || groups.dark).appendChild(option);
    }
    for (const group of Object.values(groups)) {
      if (group.children.length) select.appendChild(group);
    }
  }

  /* A select cannot show colours, so the selected palette sits beside it: page,
     panel and accent, which is what tells the 20 themes apart at a glance. */
  function updateThemePreview(theme) {
    const preview = $('#themePreview');
    if (!preview || !theme) return;
    const chips = [theme.colors.bg, theme.colors.panel, theme.colors.accent];
    [...preview.children].forEach((chip, index) => {
      chip.style.background = chips[index] || theme.colors.accent;
    });
    preview.title = `${theme.name} — ${theme.mode}${theme.note ? `, ${theme.note}` : ''}`;
  }

  const FONT_LABELS = { sans: 'System sans', serif: 'System serif' };

  let fontsLoaded = false;

  function fontLabel(value) {
    return FONT_LABELS[value] || value;
  }

  function addFontOption(parent, value, label) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    parent.appendChild(option);
  }

  // Enumerating the machine's fonts is a scan, and on a cold start it can take a
  // moment. The control shows the saved font straight away and swaps in the
  // families when the answer lands: an empty <select> reads as "this machine has
  // no fonts" and is what a first-time reader sees if it is left to fill itself
  // only after the request returns.
  async function loadFonts() {
    const select = $('#setFontFamily');
    if (!select) return;
    const current = state.settings.font || 'sans';
    if (!select.options.length) {
      addFontOption(select, current, fontLabel(current));
      select.value = current;
    }
    if (fontsLoaded) {
      select.value = current;
      return;
    }
    select.setAttribute('aria-busy', 'true');
    try {
      const data = await api('/api/fonts');
      fontsLoaded = true;
      const options = document.createDocumentFragment();
      addFontOption(options, 'sans', FONT_LABELS.sans);
      addFontOption(options, 'serif', FONT_LABELS.serif);
      const families = (data.fonts || []).filter(
        (name) => name && name !== 'sans' && name !== 'serif'
      );
      if (families.length) {
        const group = document.createElement('optgroup');
        group.label = 'Installed fonts';
        for (const name of families) addFontOption(group, name, name);
        options.appendChild(group);
      }
      if (![...options.querySelectorAll('option')].some((option) => option.value === current)) {
        addFontOption(options, current, fontLabel(current));
      }
      select.replaceChildren(options);
      select.value = current;
    } catch (_) {
      select.replaceChildren();
      addFontOption(select, 'sans', FONT_LABELS.sans);
      addFontOption(select, 'serif', FONT_LABELS.serif);
      if (current !== 'sans' && current !== 'serif') {
        addFontOption(select, current, fontLabel(current));
      }
      select.value = current;
    } finally {
      select.removeAttribute('aria-busy');
    }
  }

  /* Resolves true when the server stored the patch, false when it did not (the
     reader has been told, and the real values are back on screen). Callers that
     announce or act on the change check it, so a failed save is not followed by
     a "done" toast. */
  async function saveSettings(patch) {
    try {
      state.settings = { ...state.settings, ...(await api('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      })) };
      return true;
    } catch (err) {
      // Callers update state and the switch before this runs, so a failed PUT used to
      // leave the UI describing a preference the server never stored - and it was gone
      // on the next reload. Say so, then put the real values back.
      toast(`That setting was not saved: ${err.message}`, 'error');
      try {
        state.settings = { ...state.settings, ...(await api('/api/settings')) };
        applySettings();
      } catch (_) {}
      return false;
    }
  }

  function toggleTheme() {
    const mode = document.documentElement.dataset.mode === 'light' ? 'dark' : 'light';
    state.settings.theme = mode === 'light' ? 'paper' : 'ink';
    saveSettings({ theme: state.settings.theme });
    applySettings();
  }

  function bumpFont(delta) {
    const size = Math.min(28, Math.max(15, state.settings.fontSize + delta));
    state.settings.fontSize = size;
    applySettings();
    saveSettings({ fontSize: size });
  }

  function openSettings() {
    $('#settingsModal').hidden = false;
    loadNetwork();
    loadFonts();
    refreshEngine();
  }

  async function refreshEngine() {
    let state;
    try {
      state = await api('/api/engine');
    } catch (_) {
      $('#engineSummary').textContent = 'Engine state unavailable.';
      return;
    }
    $('#engineSummary').textContent = state.summary || state.profile || '';
    // One sentence, on the start after an old CPU profile was replaced: otherwise the
    // reader is simply told stills work again, with no explanation of why they stopped.
    const fixed = state.reconciled || {};
    if (fixed.was === 'cpu' && fixed.now) {
      $('#engineSummary').textContent =
        `Still images were turned off by an old CPU setting; now ${fixed.now}.`;
    }
    $$('#setEngineProfile button').forEach((button) => {
      button.classList.toggle('is-active', button.dataset.engineProfile === state.profile);
      button.setAttribute('aria-checked', String(button.dataset.engineProfile === state.profile));
    });
    applyCpuProfile(state);
    const painter = state.painter || {};
    const job = painter.last_job || {};
    const bits = [];
    let act = null;
    try {
      act = await api('/api/film/activity');
    } catch (_) {
      /* the profile summary above is still worth showing */
    }
    // A worker that is still loading its weights is not "idle": the panel used to
    // read "stills engine idle · Loading the stills engine" at the same time.
    const starting = painter.running !== true && act && act.phase && act.phase !== 'idle';
    bits.push(painter.running ? 'stills engine running'
      : starting ? 'stills engine starting' : 'stills engine idle');
    if (act && act.phase && act.phase !== 'idle') {
      // For a placeholder the reason is the useful part: it names the cause and
      // the fix, and Settings is where someone goes looking for it.
      bits.push(act.phase === 'placeholder'
        ? act.detail || sceneActivityLabel(act)
        : sceneActivityLabel(act));
    }
    if (job.seconds) bits.push(`last still ${job.seconds}s (${job.width}x${job.height}, ${job.steps} steps)`);
    if (job.peak_gib) bits.push(`${job.peak_gib} GiB peak`);
    if (job.free_gib) bits.push(`${job.free_gib} GiB VRAM free after`);
    const ram = painter.ram || {};
    if (ram.free_gib) {
      bits.push(`${ram.free_gib} GiB RAM free of ${ram.total_gib}`);
      // The floor is a cold-load guard: fluxgen refuses to *load* the transformer
      // below it. While the worker is resident it holds the model, so free RAM is
      // naturally under the floor and painting is working exactly as intended --
      // saying "painting will refuse" there contradicted the scene on screen.
      if (!painter.running && ram.free_gib * 1024 < (ram.floor_mib || 0)) {
        bits.push('below the RAM floor - the next cold load will refuse');
      }
    }
    $('#engineStatus').textContent = bits.join(' · ');
  }

  /* The CPU profile (issue #81): one still size, no second passes, and the time a
     still takes said here, before the first scene starts. */
  function applyCpuProfile(engine) {
    const cpu = !!engine.cpu;
    engineOnCpu = cpu;
    const note = $('#engineCpuNote');
    const estimate = engine.cpuEstimate || {};
    if (note && estimate.seconds) {
      const minutes = Math.max(1, Math.round(estimate.seconds / 60));
      const size = `${estimate.width}x${estimate.height}`;
      const whose = estimate.source === 'this machine'
        ? 'on this machine, last time'
        : `measured on ${estimate.source}; slower processors take longer`;
      note.textContent = cpu
        ? `Painting on the CPU: ${size} stills, about ${minutes} min each (${whose}). `
          + 'The first still of a session also loads the model. Polish, face repair and '
          + 'painting ahead are off.'
        : `No usable GPU? CPU paints ${size} stills on the processor, about ${minutes} min `
          + `each (${whose}). Reading, narration and export never need a GPU.`;
    }
    const why = cpu ? 'Off on the CPU profile: each pass is another paint of several minutes' : '';
    ['#setPolish', '#setPolishFaces'].forEach((id) => {
      const control = $(id);
      if (!control) return;
      control.disabled = cpu;
      control.title = why;
      if (cpu) control.setAttribute('aria-checked', 'false');
    });
    $$('#setFilmQuality button').forEach((button) => {
      button.disabled = cpu;
      button.title = cpu ? 'The CPU profile paints one size' : '';
    });
  }

  async function setEngineProfile(name) {
    try {
      await api('/api/engine/profile', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ profile: name }),
      });
      toast(`Engine switched to ${name}`);
      // Switching seeds reading defaults on the server (the CPU profile turns Scenes
      // and both polish passes off), so the copy here has to be read back.
      try {
        Object.assign(state.settings, await api('/api/settings'));
        applySettings();
      } catch (_) { /* the next open of Settings reads them */ }
    } catch (err) {
      toast(`Could not switch engine: ${String(err && err.message || err)}`, 'error');
    }
    refreshEngine();
  }

  function wireEngine() {
    $$('#setEngineProfile button').forEach((button) =>
      button.addEventListener('click', () => setEngineProfile(button.dataset.engineProfile)));
    $('#restartEngine')?.addEventListener('click', async () => {
      try {
        await api('/api/engine/restart', { method: 'POST' });
        toast('Engine restarted - the next still loads the active profile');
      } catch (err) {
        toast(`Restart failed: ${err.message}`, 'error');
      }
      refreshEngine();
    });
  }

  async function loadNetwork() {
    const status = $('#remoteStatus');
    const links = $('#remoteLinks');
    let info;
    try {
      info = await api('/api/network');
    } catch (_) {
      status.textContent = 'Network status unavailable';
      return;
    }

    const wantsRemote = !!info.remoteAccess;
    if (info.enabled && wantsRemote) {
      status.textContent = `Available on the network · port ${info.port}`;
    } else if (!info.enabled && wantsRemote) {
      status.textContent = 'Restart Rhapsode to turn on remote access';
    } else if (info.enabled && !wantsRemote) {
      status.textContent = 'Restart Rhapsode to turn off remote access';
    } else {
      status.textContent = 'Off — this computer only';
    }
    $('#setRemote').setAttribute('aria-checked', String(wantsRemote));

    links.innerHTML = '';
    if (!info.enabled || !wantsRemote) {
      links.hidden = true;
      return;
    }

    const entries = (info.urls || []).filter((entry) => entry.label !== 'This computer');
    if (!entries.length) {
      links.hidden = true;
      return;
    }

    for (const entry of entries) {
      const row = document.createElement('div');
      row.className = 'remote-link';
      const label = document.createElement('span');
      label.className = 'remote-label';
      label.textContent = entry.label;
      const code = document.createElement('code');
      code.textContent = entry.url;
      code.title = entry.url;
      const copy = document.createElement('button');
      copy.className = 'chip';
      copy.textContent = 'Copy';
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(entry.url);
          toast('Link copied');
        } catch (_) {
          toast('Could not copy the link', 'error');
        }
      });
      row.append(label, code, copy);
      links.appendChild(row);
    }

    const note = document.createElement('p');
    note.className = 'remote-note';
    const tailscaleOff = info.tailscale && !['Running', 'unknown'].includes(info.tailscale);
    note.textContent = tailscaleOff
      ? 'Tailscale is stopped on this computer. Start it, then reopen Settings to get the tailnet links.'
      : 'Open these once on another device; the token is remembered. The key lives in the app\'s data folder as access_token.';
    links.appendChild(note);
    links.hidden = false;
  }

  return {
    applySettings,
    renderThemeOptions,
    updateThemePreview,
    loadFonts,
    saveSettings,
    toggleTheme,
    bumpFont,
    openSettings,
    refreshEngine,
    setEngineProfile,
    wireEngine,
    loadNetwork,
  };
}
