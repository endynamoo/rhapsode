// The Librarian panel (docs/LIBRARIAN.md, phase 1): ask a question about your books,
// get a short answer whose citations open the reader at the cited sentence, and see
// what the agent did, step by step, in plain words.
//
// Model output and book text are untrusted: everything here is built with
// textContent and createElement, never innerHTML.
export function createLibrarianView(deps) {
  const { $, api, toast, openDoc, closeModals, saveSettings } = deps;
  const CITATION = /\[([0-9a-f]{12}):(\d+)\]/g;
  let busy = false;

  // ── Settings: local or cloud (docs/LIBRARIAN.md decision 5) ─────────────────────
  // The page only ever learns whether a key is saved. The key field is cleared the
  // moment the key is sent, and the key is never shown again.
  let lastStatus = null;

  function cloudChoice() {
    const value = $('#librarianProvider').value;
    return (lastStatus?.providers || []).find((p) => p.id === value && p.cloud) || null;
  }

  function renderSetup(status) {
    lastStatus = status;
    const select = $('#librarianProvider');
    if (!select) return;
    const current = select.value || status.provider;
    select.replaceChildren();
    (status.providers || []).forEach((p) => {
      const option = document.createElement('option');
      option.value = p.id;
      option.textContent = p.cloud ? `${p.name} (cloud AI, better answers)` : `${p.name} (private, less accurate)`;
      select.append(option);
    });
    const ids = (status.providers || []).map((p) => p.id);
    select.value = ids.includes(current) ? current : (status.provider || 'local');
    renderCloud();
  }

  function renderCloud() {
    const cloud = cloudChoice();
    $('#librarianCloud').hidden = !cloud;
    if (!cloud) return;
    $('#librarianNotice').textContent = cloud.notice;
    $('#librarianKeyState').textContent = cloud.hasKey
      ? `A key is saved in this computer's keychain.${cloud.consented ? '' : ' Accept the notice above to use it.'}`
      : `No key saved. Get one at ${cloud.where}.`;
    $('#librarianConsent').hidden = !(cloud.hasKey && !cloud.consented);
    $('#librarianKeyRemove').hidden = !cloud.hasKey;
  }

  async function chooseProvider() {
    const cloud = cloudChoice();
    if (!cloud) {
      if (await saveSettings({ librarianProvider: 'local' })) toast('The Librarian stays on this computer');
      await refresh();
      return;
    }
    renderCloud();
    if (cloud.hasKey && cloud.consented && (await saveSettings({ librarianProvider: cloud.id }))) {
      toast(`The Librarian now uses ${cloud.name}`);
      await refresh();
    }
  }

  async function saveKey() {
    const cloud = cloudChoice();
    const field = $('#librarianKey');
    const key = field.value.trim();
    field.value = '';  // never left in the page
    if (!cloud || !key) return;
    $('#librarianKeyState').textContent = 'Checking the key…';
    try {
      await api('/api/librarian/key', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: cloud.id, key }),
      });
      toast('Key saved in this computer\'s keychain');
    } catch (err) {
      toast(err.message || 'The key was not saved', 'error');
    }
    await refresh();
  }

  async function consent() {
    const cloud = cloudChoice();
    if (!cloud) return;
    await api('/api/librarian/consent', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider: cloud.id }),
    });
    await saveSettings({ librarianProvider: cloud.id });
    toast(`The Librarian now uses ${cloud.name}`);
    await refresh();
  }

  async function removeKey() {
    const cloud = cloudChoice();
    if (!cloud) return;
    await api(`/api/librarian/key?provider=${encodeURIComponent(cloud.id)}`, { method: 'DELETE' });
    toast('Key removed; the Librarian is back on this computer');
    await refresh();
  }

  async function refresh() {
    const button = $('#librarianBtn');
    if (!button) return;
    try {
      const status = await api('/api/librarian');
      renderSetup(status);
      button.hidden = !status.enabled;
      const note = $('#librarianNote');
      if (note) {
        note.textContent = status.enabled && !status.ready ? status.reason
          : status.developerMode ? 'Developer mode (MURMUR_DEV_CLAUDE=1): answers come from Claude, in the cloud.'
          : '';
        note.hidden = !note.textContent;
      }
    } catch (_) {
      button.hidden = true;
    }
  }

  function open() {
    $('#librarianModal').hidden = false;
    refresh();
    setTimeout(() => $('#librarianInput').focus(), 0);
  }

  function node(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text != null) el.textContent = text;
    return el;
  }

  function jump(citation) {
    closeModals();
    openDoc(citation.docId, { position: citation.unit }).catch(() => toast('That book could not be opened', 'error'));
  }

  function renderAnswer(result) {
    const grounded = new Map(result.citations.map((c) => [c.cite, c]));
    const answer = $('#librarianAnswer');
    answer.replaceChildren();
    const para = node('p', 'librarian-text');
    let last = 0;
    let n = 0;
    const numbers = new Map();
    for (const match of result.answer.matchAll(CITATION)) {
      para.append(document.createTextNode(result.answer.slice(last, match.index)));
      const key = `${match[1]}:${Number(match[2])}`;
      const citation = grounded.get(key);
      if (!numbers.has(key)) numbers.set(key, ++n);
      const chip = node('button', citation ? 'cite-chip' : 'cite-chip is-ungrounded', String(numbers.get(key)));
      chip.type = 'button';
      if (citation) {
        chip.title = `${citation.title}: ${citation.text}`;
        chip.addEventListener('click', () => jump(citation));
      } else {
        chip.title = 'Not from a passage the Librarian read: treat this claim with care';
        chip.disabled = true;
      }
      para.append(chip);
      last = match.index + match[0].length;
    }
    para.append(document.createTextNode(result.answer.slice(last)));
    answer.append(para);

    if (result.stillIndexing && result.stillIndexing.length) {
      answer.append(node('p', 'librarian-warning',
        `Not searched yet, still being indexed: ${result.stillIndexing.join(', ')}. Ask again in a minute.`));
    }
    if (result.ungrounded.length) {
      answer.append(node('p', 'librarian-warning',
        'Some citations do not match a passage the Librarian read; they are greyed out.'));
    }
    const sources = $('#librarianSources');
    sources.replaceChildren();
    result.citations.forEach((citation) => {
      const item = node('li');
      const link = node('button', 'librarian-source');
      link.type = 'button';
      link.append(node('strong', null, `${numbers.get(citation.cite) || ''} ${citation.title}`));
      link.append(node('span', null, citation.text));
      link.addEventListener('click', () => jump(citation));
      item.append(link);
      sources.append(item);
    });
    const steps = $('#librarianSteps');
    steps.replaceChildren();
    result.steps.forEach((step) => {
      steps.append(node('li', step.error ? 'is-error' : '', step.summary));
    });
    steps.append(node('li', 'librarian-time', `Answered in ${result.seconds} s`));
    $('#librarianResult').hidden = false;
  }

  async function ask() {
    const input = $('#librarianInput');
    const question = input.value.trim();
    if (!question || busy) return;
    busy = true;
    const button = $('#librarianAsk');
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    $('#librarianResult').hidden = true;
    $('#librarianState').textContent = 'Reading your books…';
    try {
      const result = await api('/api/librarian/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
      });
      $('#librarianState').textContent = '';
      renderAnswer(result);
    } catch (err) {
      $('#librarianState').textContent = err.message || 'The Librarian could not answer.';
    } finally {
      busy = false;
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  }

  function wire() {
    const button = $('#librarianBtn');
    if (button) button.addEventListener('click', open);
    $('#librarianProvider').addEventListener('change', chooseProvider);
    $('#librarianKeySave').addEventListener('click', saveKey);
    $('#librarianKey').addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); saveKey(); }
    });
    $('#librarianConsent').addEventListener('click', consent);
    $('#librarianKeyRemove').addEventListener('click', removeKey);
    $('#librarianAsk').addEventListener('click', ask);
    $('#librarianInput').addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        ask();
      }
    });
  }

  return { refresh, open, ask, wire };
}
