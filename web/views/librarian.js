// The Librarian panel (docs/LIBRARIAN.md): ask a question about your books, get a short
// answer whose citations open the reader at the cited sentence, and see what the agent
// did, step by step, in plain words. When the Librarian proposes a write (a note,
// flashcards, an export), the run pauses and the panel shows exactly what would be
// written; nothing is saved until the reader approves, possibly after editing it.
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
    renderAutomation();
  }

  async function renderSpend() {
    // Only for a model that bills the reader: what the Librarian spent this week.
    const line = $('#librarianSpend');
    if (!line) return;
    line.hidden = true;
    if (!cloudChoice()) return;
    try {
      const { week } = await api('/api/librarian/runs?limit=1');
      const unpriced = week.unpriced ? `; ${week.unpriced} not estimated (no price for that model)` : '';
      line.textContent = `This week: ${week.questions} question${week.questions === 1 ? '' : 's'}, about $${week.costUsd.toFixed(2)}${unpriced} (an estimate; your provider's console shows the bill).`;
      line.hidden = false;
    } catch (_) { /* another device, or nothing yet */ }
  }

  // ── Automations (n8n): a token shown once; only its hash is kept ────────────────
  function paintAutomation(state) {
    $('#librarianAutomationRevoke').hidden = !state.enabled;
    $('#librarianAutomationCreate').textContent = state.enabled ? 'Replace token' : 'Create token';
    $('#librarianAutomationState').textContent = state.enabled
      ? `A token is active${state.allowCloud ? ' and may use the cloud model' : ' (local model only)'}.`
      : 'No token: automations cannot ask.';
  }

  async function renderAutomation() {
    // A token is shown once, right after it is made; the next time Settings draws, it is gone.
    const field = $('#librarianAutomationToken');
    field.value = '';
    field.hidden = true;
    try {
      paintAutomation(await api('/api/librarian/automation'));
    } catch (_) { $('#librarianAutomation').hidden = true; }   // another device
  }

  async function createAutomation() {
    const allowCloud = $('#librarianAutomationCloud').checked;
    try {
      const made = await api('/api/librarian/automation', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ allowCloud }),
      });
      const field = $('#librarianAutomationToken');
      field.value = made.token;
      field.hidden = false;
      field.select();
      paintAutomation(made);
      $('#librarianAutomationState').textContent += ' Copy it now: it is not shown again.';
    } catch (err) {
      toast(err.message || 'The token could not be created', 'error');
    }
  }

  async function revokeAutomation() {
    try {
      paintAutomation(await api('/api/librarian/automation', { method: 'DELETE' }));
      const field = $('#librarianAutomationToken');
      field.value = '';
      field.hidden = true;
    } catch (err) {
      toast(err.message || 'The token could not be revoked', 'error');
    }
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
    if (cloud.hasKey) renderSpend();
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
    showPending();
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
    (result.reviews || []).forEach((review) => {
      const card = node('section', 'librarian-review');
      card.append(node('h3', 'librarian-sub', review.glossary
        ? `Translation (${review.targetLang}, glossary \u201c${review.glossary}\u201d)` : `Translation (${review.targetLang})`));
      card.append(node('p', 'librarian-draft', review.draft));
      if (review.needsHuman) {
        card.append(node('p', 'librarian-warning', review.reviewComplete
          ? 'The Reviewer marked something for you to check before you rely on this.'
          : 'The Reviewer could not finish its check: read this draft against the original.'));
      }
      if (review.issues.length) {
        const list = node('ul', 'librarian-issues');
        review.issues.forEach((issue) => {
          const item = node('li', issue.severity === 'high' ? 'is-high' : '');
          item.append(node('strong', null, `${issue.type}${issue.span ? `: \u201c${issue.span}\u201d` : ''}`));
          if (issue.suggestion) item.append(node('span', null, ` ${issue.suggestion}`));
          list.append(item);
        });
        card.append(list);
      } else {
        card.append(node('p', 'librarian-approval-why', 'The Reviewer found no issues.'));
      }
      answer.append(card);
    });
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
    const cost = result.costUsd == null ? ''
      : ` \u00b7 about ${result.costUsd < 0.01 ? 'under $0.01' : `$${result.costUsd.toFixed(2)}`} on ${result.provider || 'the cloud model'}`;
    steps.append(node('li', 'librarian-time', `Answered in ${result.seconds} s${cost}`));
    $('#librarianResult').hidden = false;
  }

  // ── Approvals ──────────────────────────────────────────────────────────────────
  function field(labelText, value) {
    const label = node('label', null, labelText);
    const area = document.createElement('textarea');
    area.className = 'field';
    area.value = value;
    label.append(area);
    return [label, area];
  }

  function renderApproval(paused) {
    const { approval, thread } = paused;
    const box = $('#librarianApproval');
    box.replaceChildren();
    const title = node('h3', null, approval.preview.title);
    title.id = 'librarianApprovalTitle';
    box.append(title, node('p', 'librarian-approval-why',
      'The Librarian proposes this. Nothing is saved unless you approve it; you can edit it first.'));
    let edited = () => null;   // the reader's version, or null when unchanged
    if (approval.tool === 'save_note') {
      const quote = node('blockquote', null, approval.preview.passage);
      quote.prepend(node('strong', null, `${approval.preview.book}: `));
      const [label, area] = field('Note', approval.arguments.text);
      box.append(quote, label);
      edited = () => (area.value === approval.arguments.text ? null
        : { cite: approval.arguments.cite, text: area.value });
    } else if (approval.tool === 'save_flashcards') {
      const areas = approval.arguments.cards.map((card, i) => {
        const row = node('div', 'librarian-approval-card');
        const [frontLabel, front] = field(`Card ${i + 1}: front`, card.front);
        const [backLabel, back] = field('Back', card.back);
        row.append(frontLabel, backLabel);
        box.append(row);
        return [front, back];
      });
      edited = () => {
        const cards = approval.arguments.cards.map((card, i) => ({
          front: areas[i][0].value, back: areas[i][1].value, cite: card.cite }));
        const same = cards.every((c, i) => c.front === approval.arguments.cards[i].front
          && c.back === approval.arguments.cards[i].back);
        return same ? null : { deck: approval.arguments.deck, cards };
      };
    } else if (approval.tool === 'translate_passage') {
      const p = approval.preview;
      const quote = node('blockquote', null, p.passage);
      quote.prepend(node('strong', null, `${p.book}: `));
      const usd = (n) => (n < 0.01 ? 'under $0.01' : `$${n.toFixed(2)}`);
      const cost = p.estimateUsd != null
        ? `, usually ${usd(p.estimateUsd)} and at most ${usd(p.estimateMaxUsd)} (Claude's thinking is billed too)` : '';
      box.append(quote, node('p', null,
        `Into ${p.language}${p.glossary ? ` with your glossary \u201c${p.glossary}\u201d` : ''}. `
        + `The Translator drafts and the Reviewer checks: ${p.calls} more calls to the cloud model${cost}, billed to your key.`));
    } else {
      box.append(node('p', null, 'The file goes to your exports folder.'));
    }
    const actions = node('div', 'librarian-approval-actions');
    const yes = node('button', 'btn-primary', 'Approve');
    const no = node('button', 'btn-ghost', 'Decline');
    yes.type = 'button';
    no.type = 'button';
    yes.addEventListener('click', () => decide(thread, 'approve', edited()));
    no.addEventListener('click', () => decide(thread, 'decline', null));
    actions.append(yes, no);
    box.append(actions);
    box.hidden = false;
    $('#librarianResult').hidden = true;
    yes.focus();
  }

  function show(result) {
    if (result.status === 'needs_approval') {
      $('#librarianState').textContent = '';
      renderApproval(result);
      return;
    }
    $('#librarianApproval').hidden = true;
    $('#librarianState').textContent = '';
    renderAnswer(result);
  }

  async function decide(thread, decision, edited) {
    if (busy) return;
    busy = true;
    const buttons = [...$('#librarianApproval').querySelectorAll('button')];
    buttons.forEach((b) => { b.disabled = true; });
    $('#librarianState').textContent = decision === 'approve' ? 'Saving, then finishing the answer…' : 'Finishing the answer…';
    const body = { thread, decision };
    if (edited) body.arguments = edited;
    try {
      show(await api('/api/librarian/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }));
    } catch (err) {
      $('#librarianState').textContent = err.message || 'That could not be saved.';
      buttons.forEach((b) => { b.disabled = false; });
    } finally {
      busy = false;
    }
  }

  async function showPending() {
    // A question left waiting (the panel was closed) is shown again when it reopens.
    if (!$('#librarianApproval').hidden) return;
    try {
      const { pending } = await api('/api/librarian/pending');
      if (pending && pending.length) {
        $('#librarianInput').value = pending[0].question;
        renderApproval(pending[0]);
      }
    } catch (_) { /* another device, or the Librarian is off: nothing to show */ }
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
    $('#librarianApproval').hidden = true;
    $('#librarianState').textContent = 'Reading your books…';
    try {
      const result = await api('/api/librarian/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
      });
      show(result);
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
    $('#librarianAutomationCreate').addEventListener('click', createAutomation);
    $('#librarianAutomationRevoke').addEventListener('click', revokeAutomation);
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
