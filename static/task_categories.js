const categoryPickers = new WeakMap();
const taskCategorySaves = new Map();

function loadTaskCategories(container) {
  const picker = container.querySelector('.category-picker');
  if (!picker) return;
  if (!categoryPickers.has(picker)) categoryPickers.set(picker, setupCategoryPicker(picker));
  categoryPickers.get(picker)();
}

function setupCategoryPicker(picker) {
  const form = picker.closest('form');
  const {taskId, saveUrl} = picker.dataset;
  const options = picker.querySelector('.category-options');
  const template = picker.querySelector('.category-option-template');
  const createRow = picker.querySelector('.category-create');
  const nameInput = createRow.querySelector('input[type="text"]');
  const newSwatch = picker.querySelector('.category-create .category-swatch');
  const feedback = picker.querySelector('.category-feedback');
  const selectionCount = picker.querySelector('.category-selection');
  const pendingColors = picker.querySelector('[name="category_colors"]');
  const pendingSelections = new WeakMap();
  const paletteDialog = picker.querySelector('.category-palette');
  const renameDialog = picker.querySelector('.category-rename-dialog');
  const renameInput = renameDialog.querySelector('input');
  const renameError = renameDialog.querySelector('.category-rename-error');
  const renameSave = renameDialog.querySelector('.category-rename-save');
  let palette = [{color: newSwatch.dataset.savedColor, name: 'Powder blue'}];
  let renamingOption;

  let customColor = false;

  function suggestColor() {
    if (customColor) return;
    let hash = 0;
    for (const character of nameInput.value.trim().toLowerCase()) {
      hash = (Math.imul(31, hash) + character.codePointAt(0)) >>> 0;
    }
    setSwatch(newSwatch, nameInput.value.trim() ? palette[hash % palette.length].color : newSwatch.dataset.savedColor);
  }

  function announce(message) {
    feedback.textContent = message;
    feedback.hidden = !message;
  }

  function updateCategoryColors() {
    const colors = Object.create(null);
    let selected = 0;
    for (const option of options.children) {
      const checkbox = option.querySelector('input[type="checkbox"]');
      const swatch = option.querySelector('.category-swatch');
      const chip = option.querySelector('.category-chip');
      chip.style.setProperty('--category-color', swatch.value);
      chip.style.setProperty('--category-ink', '#000000');
      if (checkbox.checked) selected++;
      if (option.dataset.draft ? checkbox.checked : swatch.value !== swatch.dataset.savedColor) {
        colors[checkbox.value] = swatch.value;
      }
    }
    pendingColors.value = JSON.stringify(colors);
    selectionCount.textContent = selected ? selected + ' selected' : '';
  }

  function findOption(name) {
    return [...options.querySelectorAll('input[type="checkbox"]')].find(
      checkbox => checkbox.value.toLowerCase() === name.toLowerCase(),
    )?.closest('.category-option');
  }

  function setSwatch(swatch, color) {
    swatch.value = color;
    swatch.style.setProperty('--swatch-color', color);
  }

  function updateOptionName(option, name) {
    option.querySelector('input[type="checkbox"]').value = name;
    option.querySelector('.category-chip').textContent = name;
    const swatch = option.querySelector('.category-swatch');
    swatch.setAttribute('aria-label', 'Color for ' + name);
    swatch.title = 'Change color for ' + name;
    option.querySelector('.category-rename').setAttribute('aria-label', 'Rename ' + name);
    option.querySelector('.category-menu-trigger')?.setAttribute('aria-label', 'Options for ' + name);
  }

  function addOption(name, color, id) {
    const option = template.content.firstElementChild.cloneNode(true);
    updateOptionName(option, name);
    if (id) option.dataset.categoryId = id;
    const swatch = option.querySelector('.category-swatch');
    swatch.dataset.savedColor = color;
    setSwatch(swatch, color);
    options.append(option);
    return option;
  }

  function openPalette(swatch) {
    const choices = paletteDialog.querySelector('.category-palette-options');
    choices.replaceChildren(...palette.map(({color, name}) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.title = name;
      button.setAttribute('aria-label', name);
      button.setAttribute('aria-pressed', String(swatch.value === color));
      button.style.setProperty('--swatch-color', color);
      button.addEventListener('click', () => {
        setSwatch(swatch, color);
        if (swatch === newSwatch) customColor = true;
        updateCategoryColors();
        paletteDialog.close();
      });
      return button;
    }));
    paletteDialog.showModal();
    choices.querySelector('[aria-pressed="true"]')?.focus();
  }

  function showRenameError(message) {
    renameError.textContent = message;
    renameError.hidden = !message;
  }

  function openRename(option) {
    renamingOption = option;
    renameInput.value = option.querySelector('input[type="checkbox"]').value;
    showRenameError('');
    renameDialog.showModal();
    renameInput.select();
  }

  async function saveRename() {
    const option = renamingOption;
    const name = renameInput.value.trim();
    const existing = findOption(name);
    if (!name || (existing && existing !== option)) {
      showRenameError(name ? 'A category with that name already exists.' : 'Enter a category name.');
      return;
    }
    renameSave.disabled = true;
    try {
      const id = option.dataset.categoryId;
      if (id) {
        const response = await fetch('/api/categories/' + id, {
          method: 'PATCH',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name}),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || 'Could not rename this category.');
        updateOptionName(option, data.name);
        if (isBoardView(currentView)) refreshKanban({preserveScroll: true});
      } else {
        updateOptionName(option, name);
      }
      updateCategoryColors();
      renameDialog.close();
    } catch (error) {
      showRenameError(error.message);
    } finally {
      renameSave.disabled = false;
    }
  }

  function saveSelection(checkbox) {
    if (!saveUrl) return;
    const option = checkbox.closest('.category-option');
    const swatch = option.querySelector('.category-swatch');
    const {value: name, checked: selected} = checkbox;
    const draft = Boolean(option.dataset.draft);
    const color = swatch.value;
    const body = {name, selected};
    if (option.dataset.categoryId) body.id = Number(option.dataset.categoryId);
    if (draft && selected) body.color = color;
    announce('Saving categories…');

    const request = Promise.resolve(taskCategorySaves.get(taskId))
      .then(async () => {
        const response = await fetch(saveUrl, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(body),
          keepalive: true,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || 'Could not save the category. Try again.');

        checkbox.defaultChecked = selected;
        if (data.id) option.dataset.categoryId = data.id;
        if (draft && data.color && option.dataset.draft) {
          const editedColor = swatch.value;
          swatch.dataset.savedColor = data.color;
          setSwatch(swatch, editedColor === color ? data.color : editedColor);
          delete option.dataset.draft;
          delete option.dataset.customColor;
          updateOptionName(option, data.name);
          option.querySelector('.category-rename').disabled = false;
        }
        updateCategoryColors();
        if (taskCategorySaves.get(taskId) === request) announce('Categories saved.');
        if (isBoardView(currentView)) refreshKanban({preserveScroll: true});
      })
      .catch(error => {
        if (pendingSelections.get(checkbox) !== request) return;
        checkbox.checked = checkbox.defaultChecked;
        updateCategoryColors();
        const message = error instanceof TypeError ? 'Could not save the category. Try again.' : error.message;
        announce(message);
        if (!picker.getClientRects().length) window.alert(message);
      })
      .finally(() => {
        if (taskCategorySaves.get(taskId) === request) taskCategorySaves.delete(taskId);
      });
    taskCategorySaves.set(taskId, request);
    pendingSelections.set(checkbox, request);
  }

  function addCategory() {
    const name = nameInput.value.trim();
    if (!name) {
      announce('Enter a category name.');
      nameInput.focus();
      return;
    }
    let option = findOption(name);
    if (!option) {
      option = addOption(name, newSwatch.value);
      option.dataset.draft = 'true';
      option.querySelector('.category-rename').disabled = Boolean(saveUrl);
      if (customColor) option.dataset.customColor = 'true';
      options.prepend(option);
      options.scrollTop = 0;
    }
    const checkbox = option.querySelector('input[type="checkbox"]');
    checkbox.checked = true;
    nameInput.value = '';
    customColor = false;
    suggestColor();
    announce('');
    updateCategoryColors();
    saveSelection(checkbox);
    nameInput.focus();
  }

  const newCategory = picker.querySelector('.category-new');
  if (newCategory) {
    newCategory.addEventListener('click', () => {
      createRow.hidden = !createRow.hidden;
      newCategory.setAttribute('aria-expanded', String(!createRow.hidden));
      if (!createRow.hidden) nameInput.focus();
    });

    const menu = picker.querySelector('.category-context-menu');
    const deleteDialog = picker.querySelector('.category-delete-dialog');
    const deleteName = deleteDialog.querySelector('.category-delete-name');
    const deleteError = deleteDialog.querySelector('.category-delete-error');
    const deleteConfirm = deleteDialog.querySelector('.category-delete-confirm');
    const deleteCancel = deleteDialog.querySelector('.category-dialog-close');
    let menuOption;
    let deleteOption;

    function openCategoryMenu(option, x, y) {
      menuOption = option;
      menu.querySelector('[data-category-action="delete"]').disabled = !option.dataset.categoryId;
      if (!menu.matches(':popover-open')) menu.showPopover();
      menu.style.left = Math.max(6, Math.min(x, window.innerWidth - menu.offsetWidth - 6)) + 'px';
      menu.style.top = Math.max(6, Math.min(y, window.innerHeight - menu.offsetHeight - 6)) + 'px';
      menu.querySelector('button').focus();
    }

    function openCategoryMenuAtChip(option) {
      const {left, bottom} = option.getBoundingClientRect();
      openCategoryMenu(option, left, bottom + 4);
    }

    options.addEventListener('contextmenu', event => {
      const option = event.target.closest('.category-option');
      if (!option) return;
      event.preventDefault();
      if (event.clientX || event.clientY) openCategoryMenu(option, event.clientX, event.clientY);
      else openCategoryMenuAtChip(option);
    });
    options.addEventListener('click', event => {
      const trigger = event.target.closest('.category-menu-trigger');
      if (trigger) openCategoryMenuAtChip(trigger.closest('.category-option'));
    });
    options.addEventListener('keydown', event => {
      if (event.key !== 'ContextMenu' && !(event.shiftKey && event.key === 'F10')) return;
      const option = event.target.closest('.category-option');
      if (!option) return;
      event.preventDefault();
      openCategoryMenuAtChip(option);
    });
    menu.addEventListener('click', event => {
      const action = event.target.closest('[data-category-action]')?.dataset.categoryAction;
      if (!action || !menuOption) return;
      menu.hidePopover();
      if (action === 'rename') openRename(menuOption);
      if (action === 'color') openPalette(menuOption.querySelector('.category-swatch'));
      if (action === 'delete') {
        deleteOption = menuOption;
        deleteName.textContent = deleteOption.querySelector('input[type="checkbox"]').value;
        deleteError.hidden = true;
        deleteDialog.showModal();
      }
    });
    deleteDialog.addEventListener('cancel', event => {
      if (deleteConfirm.disabled) event.preventDefault();
    });
    deleteConfirm.addEventListener('click', async () => {
      const option = deleteOption;
      const name = deleteName.textContent;
      deleteConfirm.disabled = deleteCancel.disabled = true;
      deleteError.hidden = true;
      try {
        await Promise.resolve(taskCategorySaves.get(taskId));
        const response = await fetch('/api/categories/' + option.dataset.categoryId, {
          method: 'DELETE',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name}),
        });
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.error || 'Could not delete this category.');
        }
        option.remove();
        updateCategoryColors();
        deleteDialog.close();
        newCategory.focus();
        announce('Category deleted.');
        if (isBoardView(currentView)) refreshKanban({preserveScroll: true});
      } catch (error) {
        deleteError.textContent = error.message;
        deleteError.hidden = false;
      } finally {
        deleteConfirm.disabled = deleteCancel.disabled = false;
      }
    });
  }

  options.addEventListener('input', updateCategoryColors);
  options.addEventListener('change', event => {
    updateCategoryColors();
    if (event.target.matches('input[type="checkbox"]')) saveSelection(event.target);
  });
  picker.querySelector('.category-add').addEventListener('click', addCategory);
  picker.addEventListener('click', event => {
    const swatch = event.target.closest('.category-swatch');
    if (swatch) openPalette(swatch);
    const rename = event.target.closest('.category-rename');
    if (rename) openRename(rename.closest('.category-option'));
    const close = event.target.closest('.category-dialog-close');
    if (close) close.closest('dialog').close();
  });
  renameSave.addEventListener('click', saveRename);
  renameInput.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    if (!renameSave.disabled) saveRename();
  });
  nameInput.addEventListener('input', suggestColor);
  nameInput.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    addCategory();
  });
  if (saveUrl) {
    picker.querySelector('[name="categories_autosave"]').disabled = false;
    let submitPending = false;
    form.addEventListener('submit', event => {
      const saving = taskCategorySaves.get(taskId);
      if (!saving) return;
      event.preventDefault();
      event.stopPropagation();
      if (submitPending) return;
      submitPending = true;
      saving.then(() => {
        submitPending = false;
        form.requestSubmit(event.submitter ?? undefined);
      });
    });
  }

  form.addEventListener('reset', () => {
    options.querySelectorAll('[data-draft]').forEach(option => option.remove());
    options.scrollTop = 0;
    customColor = false;
    options.querySelectorAll('.category-swatch').forEach(swatch => setSwatch(swatch, swatch.dataset.savedColor));
    announce('');
    queueMicrotask(() => {
      suggestColor();
      updateCategoryColors();
    });
  });

  return function refreshCategories() {
    updateCategoryColors();
    fetch('/api/categories')
      .then(response => {
        if (!response.ok) throw new Error('Could not load categories');
        return response.json();
      })
      .then(({categories, palette: savedPalette}) => {
        palette = savedPalette;
        suggestColor();
        for (const {id, name, color} of categories) {
          const option = options.querySelector('[data-category-id="' + id + '"]') || findOption(name);
          if (!option) {
            addOption(name, color, id);
            continue;
          }
          option.dataset.categoryId = id;
          updateOptionName(option, name);
          option.querySelector('.category-rename').disabled = false;
          const swatch = option.querySelector('.category-swatch');
          const editedColor = swatch.value;
          const changedColor = editedColor !== swatch.dataset.savedColor || option.dataset.customColor;
          swatch.dataset.savedColor = color;
          setSwatch(swatch, changedColor ? editedColor : color);
          delete option.dataset.draft;
          delete option.dataset.customColor;
        }
        updateCategoryColors();
      })
      .catch(() => {
        if (!taskCategorySaves.has(taskId)) announce('Could not load saved categories.');
      });
  };
}
