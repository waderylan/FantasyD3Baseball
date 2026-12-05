(() => {
  const room = document.querySelector('[data-draft-room]');
  if (!room) return;
  const filters = room.querySelector('[data-draft-filters]');
  const connection = room.querySelector('[data-draft-connection]');
  const errorBox = room.querySelector('[data-draft-error]');
  const notice = room.querySelector('[data-turn-notice]');
  const sound = room.querySelector('[data-draft-sound]');
  const dialog = room.querySelector('[data-draft-dialog]');
  const originalTitle = document.title;
  const selections = new Set();
  const preferenceKey = `draft-sound:${room.dataset.leagueId}`;
  let version = null;
  let serverOffset = 0;
  let lastTurn = false;
  let lastPick = null;
  let pollTimer;
  let controller;
  let busy = false;
  let audio;
  let researchTrigger;
  let researchFocusKey;
  let researchController;
  let researchIds = [];
  let resetScroll = false;
  try { sound.checked = localStorage.getItem(preferenceKey) === 'true'; } catch (_) { /* Browser storage is optional. */ }

  function showError(message, focus = false) {
    const target = dialog.open ? dialog.querySelector('[data-research-error]') || errorBox : errorBox;
    if (!message) room.querySelectorAll('[data-research-error], [data-draft-error]').forEach(element => { element.hidden = true; element.textContent = ''; });
    target.textContent = message;
    target.hidden = !message;
    if (message && focus) target.focus({preventScroll: true});
  }

  function beep() {
    if (!sound.checked) return;
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      if (audio.state !== 'running') return;
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      oscillator.connect(gain);
      gain.connect(audio.destination);
      oscillator.frequency.value = 660;
      gain.gain.setValueAtTime(0.08, audio.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.35);
      oscillator.start();
      oscillator.stop(audio.currentTime + 0.35);
    } catch (_) { /* Turn notices remain visible without audio support. */ }
  }

  function tick() {
    room.querySelectorAll('[data-live-deadline]').forEach(element => {
      const seconds = Math.max(0, Math.ceil((Date.parse(element.dataset.liveDeadline) - Date.now() - serverOffset) / 1000));
      element.textContent = seconds ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : 'Awaiting autopick';
    });
  }

  function syncSelections() {
    room.querySelectorAll('[data-player-row] a.identity[href]').forEach(link => {
      link.dataset.focusKey = `identity-${link.closest('[data-player-row]').dataset.playerRow}`;
    });
    room.querySelectorAll('[data-compare-player]').forEach(input => { input.checked = selections.has(input.value); });
    room.querySelector('[data-compare]').disabled = selections.size === 0;
    room.querySelector('[data-compare-count]').textContent = selections.size ? `(${selections.size})` : '';
  }

  function replaceSections(sections) {
    const active = document.activeElement;
    const focusKey = active?.dataset.focusKey;
    const activeId = active?.id;
    const selection = active && typeof active.selectionStart === 'number' ? [active.selectionStart, active.selectionEnd] : null;
    const open = new Map([...room.querySelectorAll('details[data-persist]')].map(element => [element.dataset.persist, element.open]));
    const edits = [...room.querySelectorAll('[data-draft-dirty]')].map(input => [input.id, input.value]);
    const scrolls = new Map([...room.querySelectorAll('[data-draft-section]')].map(section => [section.dataset.draftSection, section.querySelector('.table-wrap')?.scrollLeft || 0]));
    Object.entries(sections).forEach(([name, html]) => {
      const section = room.querySelector(`[data-draft-section="${name}"]`);
      if (section) {
        section.innerHTML = html;
        const region = section.querySelector('.table-wrap');
        if (region) region.scrollLeft = resetScroll ? 0 : scrolls.get(name) || 0;
      }
    });
    room.querySelectorAll('details[data-persist]').forEach(element => {
      if (open.has(element.dataset.persist)) element.open = open.get(element.dataset.persist);
    });
    edits.forEach(([id, value]) => {
      const input = id && document.getElementById(id);
      if (input) { input.value = value; input.dataset.draftDirty = 'true'; }
    });
    syncSelections();
    resetScroll = false;
    if (active && !active.isConnected && !dialog.open) {
      const replacement = focusKey ? [...room.querySelectorAll('[data-focus-key]')].find(element => element.dataset.focusKey === focusKey) : activeId && document.getElementById(activeId);
      if (replacement && !replacement.disabled) {
        replacement.focus({preventScroll: true});
        if (selection && replacement.setSelectionRange && replacement.type !== 'number') replacement.setSelectionRange(...selection);
      } else if (focusKey) {
        const next = room.querySelector('[data-player-row] button:not(:disabled)');
        if (next) next.focus({preventScroll: true});
      }
    }
    tick();
    if (dialog.open && researchIds.length) research(researchIds, null, true);
  }

  async function refresh(force = false) {
    clearTimeout(pollTimer);
    if (controller) controller.abort();
    controller = new AbortController();
    const currentController = controller;
    const url = new URL(room.dataset.stateUrl, location.origin);
    url.search = location.search;
    if (!force && version) url.searchParams.set('version', version);
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', signal: currentController.signal, headers: {'Accept': 'application/json'}});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Draft unavailable. Check your sign-in and connection.');
      const data = await response.json();
      if (controller !== currentController) return;
      version = data.version;
      serverOffset = Date.parse(data.server_now) - Date.now();
      if (data.sections) replaceSections(data.sections);
      notice.hidden = !data.your_turn;
      document.title = data.your_turn ? `Your pick · ${originalTitle}` : originalTitle;
      if (data.your_turn && (!lastTurn || data.current_pick !== lastPick)) beep();
      lastTurn = data.your_turn;
      lastPick = data.current_pick;
      connection.textContent = data.status === 'complete' ? 'Draft complete' : 'Connected';
      tick();
    } catch (error) {
      if (error.name === 'AbortError') return;
      connection.textContent = 'Reconnecting…';
      // Keep the last successful board visible while the connection recovers.
    } finally {
      if (controller === currentController) pollTimer = setTimeout(() => refresh(), document.hidden ? 8000 : 2000);
    }
  }

  function navigate(params, push = true) {
    version = null;
    resetScroll = true;
    const url = new URL(location.href);
    url.search = params.toString();
    if (push) history.pushState(null, '', url);
    refresh(true);
  }

  function filterParams() {
    const params = new URLSearchParams(new FormData(filters));
    const view = new URLSearchParams(location.search).get('view');
    if (view) params.set('view', view);
    return params;
  }

  async function research(ids, trigger, refreshOnly = false) {
    if (researchController) researchController.abort();
    researchController = new AbortController();
    const current = researchController;
    if (!refreshOnly) {
      researchIds = ids;
      researchTrigger = trigger;
      researchFocusKey = trigger?.dataset.focusKey;
    }
    const target = room.querySelector('[data-research-content]');
    const focusKey = dialog.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
    const errorFocused = document.activeElement?.matches('[data-research-error]');
    const previousError = target.querySelector('[data-research-error]')?.textContent;
    const scrollTop = dialog.scrollTop;
    if (!refreshOnly) target.textContent = 'Loading stats…';
    if (!dialog.open) dialog.showModal();
    const url = new URL(room.dataset.researchUrl, location.origin);
    url.searchParams.set('players', ids.join(','));
    url.searchParams.set('stats', filters.elements.stats.value);
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', signal: current.signal, headers: {'Accept': 'application/json'}});
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (researchController !== current || !dialog.open) return;
      target.innerHTML = data.html;
      if (refreshOnly) {
        dialog.scrollTop = scrollTop;
        if (previousError) showError(previousError, errorFocused);
        const replacement = focusKey && [...target.querySelectorAll('[data-focus-key]')].find(element => element.dataset.focusKey === focusKey);
        if (replacement) replacement.focus({preventScroll: true});
      }
    } catch (error) { if (error.name !== 'AbortError' && !refreshOnly) target.textContent = 'Stats could not load. Close and try again.'; }
  }

  room.addEventListener('submit', async event => {
    const form = event.target;
    if (form === filters) {
      event.preventDefault();
      navigate(filterParams());
      return;
    }
    if (!form.matches('[data-draft-command]')) return;
    event.preventDefault();
    if (busy) return;
    if (!navigator.onLine) { showError('You are offline. Reconnect before changing the draft.', true); return; }
    busy = true;
    if (researchController) researchController.abort();
    if (controller) controller.abort();
    clearTimeout(pollTimer);
    const button = event.submitter;
    if (button) button.disabled = true;
    showError('');
    try {
      const response = await fetch(room.dataset.commandUrl, {method: 'POST', body: new FormData(form), credentials: 'same-origin', cache: 'no-store', headers: {'Accept': 'application/json'}});
      const data = response.headers.get('content-type')?.includes('application/json') ? await response.json() : {};
      if (!response.ok) throw new Error(data.error || (response.status === 403 ? 'Your session expired or this action is unavailable. Reload and sign in again.' : 'The draft changed. Try again.'));
      form.querySelectorAll('[data-draft-dirty]').forEach(input => { delete input.dataset.draftDirty; });
      if (dialog.contains(form)) {
        const action = new FormData(form).get('action');
        if (action === 'pick') selections.delete(new FormData(form).get('player_id'));
        if (action === 'pick' || researchIds.length === 1) dialog.close();
      }
    } catch (error) { showError(error.message || 'Connection lost. Check the updated draft before trying again.', true); }
    finally {
      busy = false;
      if (button?.isConnected) button.disabled = false;
      await refresh(true);
    }
  });

  room.addEventListener('input', event => {
    if (event.target.matches('input:not([type="hidden"]),textarea') && !filters.contains(event.target)) event.target.dataset.draftDirty = 'true';
  });
  room.addEventListener('change', event => {
    const input = event.target;
    if (filters.contains(input) && input.tagName === 'SELECT') {
      if (input.name === 'sort') filters.elements.direction.value = ['name', 'era', 'whip'].includes(input.value) ? 'asc' : 'desc';
      navigate(filterParams());
    }
    if (input.matches('[data-compare-player]')) {
      if (input.checked && selections.size >= 2) { input.checked = false; showError('Choose up to two players to compare.'); return; }
      if (input.checked) selections.add(input.value); else selections.delete(input.value);
      syncSelections();
    }
  });
  room.addEventListener('click', event => {
    const identity = event.target.closest('[data-player-row] a.identity[href]');
    if (identity && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && event.button === 0) {
      event.preventDefault();
      research([identity.closest('[data-player-row]').dataset.playerRow], identity);
      return;
    }
    const pageLink = event.target.closest('[data-draft-page]');
    if (pageLink && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && event.button === 0) { event.preventDefault(); navigate(new URL(pageLink.href).searchParams); }
    const player = event.target.closest('[data-research-player]');
    if (player) research([player.dataset.researchPlayer], player);
    const compare = event.target.closest('[data-compare]');
    if (compare) research([...selections], compare);
    if (event.target.closest('[data-close-research]')) dialog.close();
  });
  dialog.addEventListener('close', () => {
    if (researchController) researchController.abort();
    researchIds = [];
    const replacement = researchFocusKey && [...room.querySelectorAll('[data-focus-key]')].find(element => element.dataset.focusKey === researchFocusKey);
    const target = researchTrigger?.isConnected ? researchTrigger : replacement || room.querySelector('[data-research-player]') || filters.elements.q;
    target.focus({preventScroll: true});
  });
  sound.addEventListener('change', () => {
    try { localStorage.setItem(preferenceKey, String(sound.checked)); } catch (_) { /* Optional preference. */ }
    if (sound.checked) {
      try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); audio.resume().then(beep); } catch (_) { /* Optional audio. */ }
    }
  });
  window.addEventListener('online', () => refresh(true));
  window.addEventListener('offline', () => { connection.textContent = 'Offline · Reconnecting…'; });
  window.addEventListener('popstate', () => { const params = new URLSearchParams(location.search); [...filters.elements].forEach(input => { if (input.name) input.value = params.get(input.name) || (input.name === 'stats' ? 'previous' : input.name === 'sort' ? 'points' : input.name === 'direction' ? 'desc' : ''); }); refresh(true); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !busy) refresh(true); });
  setInterval(tick, 250);
  refresh(true);
})();
