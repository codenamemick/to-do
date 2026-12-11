const habitWarning = document.getElementById('habit-warning');

async function refreshHabitWarning() {
  try {
    const response = await fetch('/api/habit-warning');
    if (response.ok) habitWarning.hidden = !(await response.json()).warning;
  } catch {
    // Keep the current state if the server can't be reached.
  }
}

// Recheck as time passes, when the tab regains focus, and after the AI assistant may have logged a habit.
setInterval(refreshHabitWarning, 5 * 60 * 1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshHabitWarning(); });

const habitsUI = (() => {
  const view = document.getElementById('habits-view');
  const grid = document.getElementById('habits-grid');
  const status = document.getElementById('habits-status');
  const start = document.getElementById('habits-start');
  const end = document.getElementById('habits-end');
  const today = document.getElementById('habits-today');
  let pending;

  function showStatus(message) {
    status.textContent = message;
    status.hidden = !message;
  }

  async function show() {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    const params = new URLSearchParams();
    if (start.value) params.set('start', start.value);
    if (end.value) params.set('end', end.value);
    const defaultRange = !start.value && !end.value;
    grid.inert = true;
    showStatus('Loading habits…');
    try {
      const response = await fetch('/habits-partial?' + params, {signal: request.signal});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || 'Could not load habits.');
      }
      const html = await response.text();
      if (request.signal.aborted) return;
      grid.innerHTML = html;
      const dates = grid.firstElementChild.dataset;
      start.value = dates.start;
      end.value = dates.end;
      if (defaultRange) grid.scrollLeft = grid.scrollWidth;
      showStatus('');
    } catch (error) {
      if (!request.signal.aborted) showStatus(error.message);
    } finally {
      if (pending === request) grid.inert = false;
    }
  }

  function clearRange() {
    start.value = end.value = '';
  }

  function showToday() {
    clearRange();
    return show();
  }

  function openToday() {
    closeModal();
    clearRange();
    return showView('habits');
  }

  function shiftRange(direction) {
    if (!start.value || !end.value || start.value > end.value) return;
    const day = 86400000;
    const from = Date.parse(start.value);
    const to = Date.parse(end.value);
    const shift = direction * (to - from + day);
    start.value = new Date(from + shift).toISOString().slice(0, 10);
    end.value = new Date(to + shift).toISOString().slice(0, 10);
    show();
  }

  async function changeOutcome(button) {
    const buttons = button.closest('td').querySelectorAll('button');
    const {habitQuick, day, outcome, clearEntry} = button.dataset;
    buttons.forEach(control => { control.disabled = true; });
    showStatus('');
    try {
      const endpoint = `/task/${habitQuick}/habit-completion`;
      const response = clearEntry
        ? await fetch(`${endpoint}/${clearEntry}`, {method: 'DELETE'})
        : await fetch(endpoint, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({request_id: button.dataset.requestId ||= crypto.randomUUID(), day, outcome}),
          });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        const reason = error.incomplete?.length ? ': ' + error.incomplete.join(', ') : '';
        if (response.status === 409 && currentView === 'habits') await show();
        throw new Error((error.error || 'Could not save this habit entry.') + reason);
      }
      refreshHabitWarning();
      if (currentView === 'habits') await show();
      else if (currentView === 'kanban') await refreshKanban({preserveScroll: true});
    } catch (error) {
      showStatus(error.message);
    } finally {
      buttons.forEach(control => { control.disabled = false; });
    }
  }

  view.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const data = button.dataset;
    if (data.habitTask) {
      openTask(Number(data.habitTask));
    } else if (data.habitQuick) {
      changeOutcome(button);
    }
  });
  start.addEventListener('change', show);
  end.addEventListener('change', show);
  today.addEventListener('click', showToday);
  document.getElementById('habits-previous').addEventListener('click', () => shiftRange(-1));
  document.getElementById('habits-next').addEventListener('click', () => shiftRange(1));
  return {show, openToday};
})();
