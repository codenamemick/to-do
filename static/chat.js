(() => {
  const byId = id => document.getElementById(id);
  const panel = byId('ai-sidebar');
  const toggle = byId('ai-toggle');
  const chatList = byId('ai-chat-list');
  const historyStatus = byId('ai-history-status');
  const chatMenu = byId('ai-chat-menu');
  const deleteButton = byId('ai-delete-chat');
  const form = byId('ai-composer');
  const input = byId('ai-input');
  const send = byId('ai-send');
  const microphone = byId('ai-microphone');
  const intelligence = byId('ai-intelligence');
  const conversation = byId('ai-conversation');
  const messages = byId('ai-messages');
  const status = byId('ai-status');
  const states = new Map();
  const summaries = new Map();
  const deletedChats = new Set();
  const activeKey = 'pmtool_active_qwen_chat';
  const reviewedKey = 'pmtool_applied_chat_actions';
  const reviewedTypes = ['task_lifecycle', 'dag_node_change', 'dag_edge_change'];
  let active;
  let menuAnchor = null;
  let pollTimer;
  let listStatus = 'Loading chats…';
  let voice;

  function stateFor(id) {
    if (!states.has(id)) {
      states.set(id, {id, turns: [], draft: '', status: '', loading: false, sending: false});
    }
    return states.get(id);
  }

  const chatURL = id => '/api/ai/chats/' + id;
  const isPending = state => state.turns.some(turn => !turn.reply && !turn.error);

  async function request(url, options) {
    const response = await fetch(url, {cache: 'no-store', ...options});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || 'The chat request failed.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function button(label, action, className = 'btn') {
    const element = document.createElement('button');
    element.type = 'button';
    element.className = className;
    element.textContent = label;
    element.addEventListener('click', action);
    return element;
  }

  function closeChatMenu(restoreFocus = false) {
    if (!menuAnchor) return;
    menuAnchor.setAttribute('aria-expanded', 'false');
    if (restoreFocus) menuAnchor.focus({preventScroll: true});
    menuAnchor = null;
    chatMenu.hidden = true;
  }

  function openChatMenu(anchor, state) {
    const alreadyOpen = menuAnchor === anchor;
    closeChatMenu();
    if (alreadyOpen) return;
    menuAnchor = anchor;
    anchor.setAttribute('aria-expanded', 'true');
    deleteButton.disabled = state.sending || Boolean(state.deleting) || isPending(state);
    chatMenu.hidden = false;

    const bounds = anchor.getBoundingClientRect();
    const left = Math.max(8, Math.min(bounds.left, innerWidth - chatMenu.offsetWidth - 8));
    const below = bounds.bottom + 4;
    const top = below + chatMenu.offsetHeight <= innerHeight - 8
      ? below
      : Math.max(8, bounds.top - chatMenu.offsetHeight - 4);
    chatMenu.style.left = left + 'px';
    chatMenu.style.top = top + 'px';
    if (!deleteButton.disabled) deleteButton.focus({preventScroll: true});
  }

  function renderList() {
    const scrollTop = chatList.scrollTop;
    const focused = chatMenu.contains(document.activeElement) ? menuAnchor : document.activeElement;
    const focusedChat = chatList.contains(focused) ? focused.dataset.chatId : null;
    const focusedClass = focused?.classList.contains('ai-chat-options') ? 'ai-chat-options' : 'ai-chat-title';
    closeChatMenu();
    const rows = [...summaries.values()].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    chatList.replaceChildren(...rows.map(summary => {
      const row = document.createElement('div');
      row.className = 'ai-chat-row';
      const item = button(summary.title, () => activate(stateFor(summary.id)), 'btn ai-chat-title');
      item.title = summary.title;
      item.dataset.chatId = summary.id;
      if (summary.id === active.id) {
        row.classList.add('is-active');
        item.setAttribute('aria-current', 'true');
      }
      const options = button('⋯', () => openChatMenu(options, stateFor(summary.id)), 'btn ai-chat-options');
      options.dataset.chatId = summary.id;
      options.setAttribute('aria-label', 'Options for ' + summary.title);
      options.setAttribute('aria-controls', chatMenu.id);
      options.setAttribute('aria-expanded', 'false');
      row.append(item, options);
      return row;
    }));
    if (!rows.length) {
      historyStatus.textContent = listStatus || 'No saved chats.';
      chatList.append(historyStatus);
    }
    if (focusedChat) {
      chatList.querySelector('.' + focusedClass + '[data-chat-id="' + focusedChat + '"]')?.focus({preventScroll: true});
    }
    chatList.scrollTop = scrollTop;
  }

  function remember(summary) {
    if (deletedChats.has(summary.id)) return;
    const existing = summaries.get(summary.id);
    if (!existing || summary.updated_at >= existing.updated_at) {
      summaries.set(summary.id, {id: summary.id, title: summary.title, updated_at: summary.updated_at});
    }
  }

  function applySnapshot(state, snapshot) {
    if (deletedChats.has(state.id)) return;
    state.turns = snapshot.turns;
    state.status = '';
    summaries.set(snapshot.id, {id: snapshot.id, title: snapshot.title, updated_at: snapshot.updated_at});
    renderList();
  }

  function message(text, role, references = [], drafts = [], actions = [], turnId = '') {
    const bubble = document.createElement('div');
    bubble.className = 'ai-message ai-message-' + role;
    bubble.textContent = text;
    const choices = actions.map((action, index) => ({action, key: turnId + ':' + index})).filter(({action}) =>
      reviewedTypes.includes(action.type) || action.type === 'delete_chat' || (
        action.type === 'show_wiki_item' && ['upload', 'download'].includes(action.operation)
      )
    );
    if (references.length || drafts.length || choices.length) {
      const links = document.createElement('div');
      links.className = 'ai-references';
      links.setAttribute('role', 'group');
      links.setAttribute('aria-label', 'Tasks and Wiki drafts');
      references.forEach(({id, title}) => links.append(button(title, () => openTask(id))));
      drafts.forEach(draft => links.append(button('Review draft · ' + draft.path, () => wikiUI.openDraft(draft))));
      choices.forEach(({action, key}) => {
        if (reviewedTypes.includes(action.type)) {
          const label = action.label || 'Apply DAG change';
          const alreadyApplied = reviewedActions().includes(key);
          const apply = button(alreadyApplied ? 'Applied' : label, () => applyReviewedAction(action, key, apply));
          apply.disabled = alreadyApplied;
          links.append(apply);
        } else if (action.type === 'delete_chat') {
          links.append(button('Delete chat · ' + action.title, () => deleteSavedChat(action.id, action.title)));
        } else if (action.operation === 'download') {
          links.append(button('Download · ' + action.path, () => wikiUI.download(action.path)));
        } else {
          links.append(button('Choose a file to upload', () => {
            const chooser = document.createElement('input');
            chooser.type = 'file';
            chooser.addEventListener('change', () => wikiUI.uploadTo(action.path, chooser.files[0]), {once: true});
            chooser.click();
          }));
        }
      });
      bubble.append(links);
    }
    return bubble;
  }

  function renderComposer() {
    if (input.value !== active.draft) input.value = active.draft;
    input.readOnly = active.loading || active.sending || active.deleting || isPending(active);
    const recording = voice?.state === active && voice.phase === 'recording';
    const voiceLabel = recording ? 'Stop recording' : 'Dictate message';
    microphone.disabled = input.readOnly || Boolean(voice && !recording);
    microphone.dataset.recording = String(recording);
    microphone.setAttribute('aria-label', voiceLabel);
    microphone.title = voiceLabel;
    send.disabled = input.readOnly || voice?.state === active || !active.draft.trim();
    status.textContent = active.voiceStatus || active.status ||
      (active.loading ? 'Loading chat…' : isPending(active) ? 'Waiting for Qwen…' : '');
  }

  function releaseMicrophone(session) {
    clearTimeout(session.timer);
    session.stream?.getTracks().forEach(track => track.stop());
  }

  function finishVoice(session, message = '') {
    releaseMicrophone(session);
    if (voice !== session) return;
    voice = undefined;
    session.state.voiceStatus = message;
    renderComposer();
  }

  function cancelRecording() {
    if (!voice || voice.phase === 'transcribing') return;
    const session = voice;
    if (session.recorder?.state === 'recording') session.recorder.stop();
    finishVoice(session);
  }

  async function transcribeRecording(session) {
    releaseMicrophone(session);
    if (voice !== session) return;
    const audio = new Blob(session.chunks, {type: session.recorder.mimeType || session.chunks[0]?.type});
    if (!audio.size) {
      finishVoice(session, 'No audio was recorded. Try again.');
      return;
    }
    session.phase = 'transcribing';
    session.state.voiceStatus = 'Transcribing…';
    renderComposer();
    try {
      const {text} = await request('/api/ai/transcribe', {
        method: 'POST', headers: {'Content-Type': audio.type}, body: audio,
      });
      if (deletedChats.has(session.state.id)) {
        finishVoice(session);
        return;
      }
      session.state.draft = [session.state.draft.trimEnd(), text].filter(Boolean).join('\n');
      finishVoice(session, 'Transcript added to your draft.');
    } catch (error) {
      finishVoice(session, error.message);
    }
  }

  async function toggleRecording() {
    if (voice?.phase === 'recording') {
      if (voice.recorder.state === 'recording') voice.recorder.stop();
      return;
    }
    if (voice || input.readOnly) return;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      active.voiceStatus = !window.isSecureContext
        ? 'Microphone access needs localhost or HTTPS.'
        : 'This browser does not support microphone recording.';
      renderComposer();
      return;
    }
    const session = {state: active, phase: 'permission', chunks: []};
    voice = session;
    active.voiceStatus = 'Waiting for microphone permission…';
    renderComposer();
    try {
      session.stream = await navigator.mediaDevices.getUserMedia({audio: true});
      if (voice !== session) {
        releaseMicrophone(session);
        return;
      }
      const mimeType = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
        .find(type => MediaRecorder.isTypeSupported(type));
      session.recorder = new MediaRecorder(session.stream, mimeType ? {mimeType} : {});
      session.recorder.addEventListener('dataavailable', event => {
        if (event.data.size) session.chunks.push(event.data);
      });
      session.recorder.addEventListener('stop', () => transcribeRecording(session), {once: true});
      session.recorder.addEventListener('error', () => {
        finishVoice(session, 'Couldn’t record audio. Try again.');
      }, {once: true});
      session.recorder.start();
      session.phase = 'recording';
      session.timer = setTimeout(() => {
        if (session.recorder.state === 'recording') session.recorder.stop();
      }, 60000);
      session.state.voiceStatus = 'Recording… tap the mic to stop.';
      renderComposer();
    } catch (error) {
      finishVoice(session, error.name === 'NotAllowedError'
        ? 'Microphone access was denied. Allow it in your browser and try again.'
        : 'Couldn’t start the microphone. Check that it’s available and try again.');
    }
  }

  function renderChat(state) {
    if (state !== active) return;
    const items = [];
    state.turns.forEach((turn, index) => {
      items.push(message(turn.prompt, 'user'));
      if (turn.reply) {
        items.push(message(turn.reply.reply, 'assistant', turn.reply.references, turn.reply.wiki_drafts, turn.reply.ui_actions, turn.id));
      } else if (turn.error) {
        const error = document.createElement('div');
        error.className = 'ai-turn-error';
        error.textContent = turn.error;
        if (index === state.turns.length - 1) {
          error.append(button('Retry', () => sendTurn(state, turn), 'btn btn-secondary'));
        }
        items.push(error);
      }
    });
    messages.replaceChildren(...items);
    conversation.scrollTop = conversation.scrollHeight;
    renderComposer();
  }

  function pollIfPending(state) {
    if (state !== active || state.sending || !isPending(state)) return;
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => {
      if (state === active && !state.sending) loadChat(state, true);
    }, 2000);
  }

  async function loadChat(state, polling = false) {
    if (state.sending || state.loading) return;
    state.loading = !polling;
    if (state === active) renderComposer();
    try {
      const data = await request(chatURL(state.id));
      applySnapshot(state, data.chat);
    } catch (error) {
      state.status = error.status === 404 ? '' : 'Couldn’t load this chat. Select it again to retry.';
    } finally {
      state.loading = false;
      renderChat(state);
      pollIfPending(state);
    }
  }

  function activate(state, load = true) {
    clearTimeout(pollTimer);
    closeChatMenu();
    if (state !== active) cancelRecording();
    active = state;
    localStorage.setItem(activeKey, state.id);
    renderList();
    renderChat(state);
    if (load && !state.sending) loadChat(state);
  }

  async function loadList() {
    try {
      const data = await request('/api/ai/chats');
      data.chats.forEach(remember);
      listStatus = '';
    } catch {
      listStatus = 'Couldn’t load chat history.';
    }
    renderList();
    renderComposer();
  }

  function reviewedActions() {
    try {
      const keys = JSON.parse(localStorage.getItem(reviewedKey));
      return Array.isArray(keys) ? keys : [];
    } catch {
      return [];
    }
  }

  function refreshTaskViews() {
    if (currentView === 'kanban') refreshKanban();
    if (currentView === 'flowchart') refreshFlowchart();
    if (currentView === 'habits') habitsUI.show();
    calendarInstance?.refetchEvents();
  }

  async function applyReviewedAction(action, key, control) {
    if (reviewedActions().includes(key)) return;
    control.disabled = true;
    try {
      let url;
      let method = 'POST';
      let data;
      if (action.type === 'task_lifecycle') {
        const endpoints = {duplicate: 'duplicate', reopen: 'undo-complete', delete: 'quick-delete', restore: 'undo-delete'};
        const endpoint = endpoints[action.operation];
        if (!endpoint || !Number.isInteger(action.id)) return;
        url = '/task/' + action.id + '/' + endpoint;
      } else {
        const node = action.type === 'dag_node_change';
        url = '/api/flowchart/' + (node ? 'node-position' : 'edge-customization');
        if (action.reset) {
          method = 'DELETE';
          if (node) url += '/' + action.task_id;
        }
        data = node ? (action.reset ? undefined : {task_id: action.task_id, x: action.x, y: action.y}) : {
          from_id: action.from_id, to_id: action.to_id,
          ...Object.fromEntries(['source_port', 'target_port', 'waypoints'].filter(key => key in action).map(key => [key, action[key]])),
        };
      }
      await request(url, {method, ...(data ? {
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
      } : {})});
      localStorage.setItem(reviewedKey, JSON.stringify([...reviewedActions(), key].slice(-500)));
      control.textContent = 'Applied';
      refreshTaskViews();
    } catch (error) {
      control.disabled = false;
      active.status = error.message;
      renderComposer();
    }
  }

  async function applyViewActions(actions = []) {
    for (const action of actions) {
      if (action.type === 'show_task') {
        openTask(action.id);
      } else if (action.type === 'confirm_habit_completion') {
        await quickComplete(action.id);
      } else if (action.type === 'show_app_view') {
        await showView(action.view);
        if (action.view === 'calendar') {
          const views = {month: 'dayGridMonth', week: 'timeGridWeek', day: 'timeGridDay'};
          if (views[action.calendar_view]) calendarInstance?.changeView(views[action.calendar_view]);
          if (action.calendar_date) calendarInstance?.gotoDate(action.calendar_date);
        } else if (action.view === 'flowchart') {
          if (['all', 'transitive'].includes(action.edge_filter)) {
            byId('edge-filter').value = action.edge_filter;
            applyEdgeFilter();
          }
          if (action.zoom === 'fit') fitFlowchart();
          if (action.zoom === 'in') zoomFlowchart(1.2);
          if (action.zoom === 'out') zoomFlowchart(1 / 1.2);
        }
      } else if (action.type === 'show_task_filters') {
        if (action.completion || !['kanban', 'flowchart'].includes(currentView)) showView('kanban');
        if (action.completion) taskFilters.setCompletion(action.completion);
        if (action.goals) taskFilters.setGoals(action.goals);
      } else if (action.type === 'show_wiki_item' && ['open_file', 'open_folder'].includes(action.operation)) {
        await wikiUI.openItem(action.operation, action.path);
      } else if (action.type === 'open_chat') {
        activate(stateFor(action.id));
      } else if (action.type === 'start_chat') {
        byId('ai-new-chat').click();
      }
    }
  }

  async function sendTurn(state, turn) {
    if (state.sending || state.loading || state.deleting) return;
    const think = intelligence.getAttribute('aria-pressed') === 'true';
    state.sending = true;
    state.status = think ? 'Thinking…' : 'Waiting for Qwen…';
    turn.error = null;
    if (!summaries.has(state.id)) {
      const title = turn.prompt.replace(/\s+/g, ' ');
      remember({
        id: state.id,
        title: title.length > 72 ? title.slice(0, 71).trimEnd() + '…' : title,
        updated_at: new Date().toISOString().slice(0, -1),
      });
    }
    renderList();
    renderChat(state);
    try {
      const data = await request(chatURL(state.id) + '/turns', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({request_id: turn.id, prompt: turn.prompt, think, ...turn.context}),
      });
      applySnapshot(state, data.chat);
      const reply = data.chat.turns.find(saved => saved.id === turn.id)?.reply;
      if (reply?.tasks_changed) refreshTaskViews();
      if (reply?.wiki_changed && currentView === 'wiki') wikiUI.show();
      try {
        await applyViewActions(reply?.ui_actions);
      } catch {
        state.status = 'The chat was saved, but the app couldn’t open the requested item.';
      }
    } catch (error) {
      let snapshot;
      try {
        snapshot = (await request(chatURL(state.id))).chat;
      } catch {}
      if (snapshot) {
        applySnapshot(state, snapshot);
        if (!snapshot.turns.some(saved => saved.id === turn.id)) {
          state.draft = turn.prompt;
          state.status = error.message;
        }
      } else {
        turn.error = 'Couldn’t confirm that this message saved. Retry to send it again.';
        state.status = '';
      }
    } finally {
      state.sending = false;
      renderChat(state);
      pollIfPending(state);
    }
  }

  function setOpen(open) {
    if (!open) {
      closeChatMenu();
      cancelRecording();
    }
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (currentView === 'calendar' && calendarInstance) calendarInstance.updateSize();
    (open ? input : toggle).focus();
  }

  toggle.addEventListener('click', () => setOpen(panel.hidden));
  byId('ai-close').addEventListener('click', () => setOpen(false));
  async function deleteSavedChat(id, title) {
    if (deletedChats.has(id) || !window.confirm('Permanently delete “' + title + '” and its messages?')) return;
    const state = stateFor(id);
    closeChatMenu(true);
    state.deleting = true;
    renderComposer();
    try {
      await request(chatURL(state.id), {method: 'DELETE'});
      deletedChats.add(state.id);
      summaries.delete(state.id);
      states.delete(state.id);
      if (active === state) {
        const blank = stateFor(crypto.randomUUID());
        blank.status = 'Chat deleted.';
        activate(blank, false);
        input.focus();
      } else {
        renderList();
        chatList.querySelector('[aria-current="true"]')?.focus({preventScroll: true});
      }
    } catch (error) {
      active.status = error.message;
      renderComposer();
    } finally {
      state.deleting = false;
      if (active === state) renderComposer();
    }
  }
  deleteButton.addEventListener('click', () => {
    const summary = summaries.get(menuAnchor?.dataset.chatId);
    if (summary) deleteSavedChat(summary.id, summary.title);
  });
  document.addEventListener('click', event => {
    if (!chatMenu.contains(event.target) && !menuAnchor?.contains(event.target)) closeChatMenu();
  });
  chatList.addEventListener('scroll', () => closeChatMenu());
  window.addEventListener('resize', () => closeChatMenu());
  byId('ai-new-chat').addEventListener('click', () => {
    activate(stateFor(crypto.randomUUID()), false);
    input.focus();
  });
  byId('ai-coach').addEventListener('click', () => {
    const state = stateFor(crypto.randomUUID());
    state.draft = 'Coach check-in';
    activate(state, false);
    form.requestSubmit();
  });
  intelligence.addEventListener('click', () => {
    const enabled = intelligence.getAttribute('aria-pressed') !== 'true';
    intelligence.setAttribute('aria-pressed', String(enabled));
    byId('ai-intelligence-state').textContent = enabled ? 'On' : 'Off';
  });
  panel.addEventListener('keydown', event => {
    event.stopPropagation();
    if (event.key !== 'Escape') return;
    if (menuAnchor) {
      closeChatMenu(true);
    } else {
      setOpen(false);
    }
  });
  input.addEventListener('input', () => {
    active.draft = input.value;
    if (voice?.state !== active) active.voiceStatus = '';
    renderComposer();
  });
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const state = active;
    const prompt = input.value.trim();
    if (!prompt || state.loading || state.sending || state.deleting || isPending(state) || voice?.state === state) return;
    const turn = {
      id: crypto.randomUUID(),
      prompt,
      context: currentView === 'wiki' ? wikiUI.context(prompt) : {},
      reply: null,
      error: null,
    };
    state.draft = '';
    state.voiceStatus = '';
    state.turns.push(turn);
    input.focus();
    sendTurn(state, turn);
  });

  const saved = localStorage.getItem(activeKey);
  microphone.addEventListener('click', toggleRecording);
  window.addEventListener('pagehide', cancelRecording);
  const valid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(saved || '');
  activate(stateFor(valid ? saved : crypto.randomUUID()), valid);
  loadList();
})();
