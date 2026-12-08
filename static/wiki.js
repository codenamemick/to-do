const wikiUI = (() => {
  const byId = id => document.getElementById(id);
  const pane = byId('wiki-view');
  const breadcrumbs = byId('wiki-breadcrumbs');
  const files = byId('wiki-files');
  const empty = byId('wiki-empty');
  const editor = byId('wiki-editor');
  const pathInput = byId('wiki-file-path');
  const content = byId('wiki-content');
  const save = byId('wiki-save');
  const reload = byId('wiki-reload');
  const folderForm = byId('wiki-folder-form');
  const folderName = byId('wiki-folder-name');
  const uploadInput = byId('wiki-upload-input');
  const status = byId('wiki-status');
  const entryMenu = byId('wiki-entry-menu');
  const deleteDialog = byId('wiki-delete-dialog');
  let folder = '';
  let file = '';
  let revision = null;
  let originalText = '';
  let originalPath = '';
  let draft = false;
  let working = false;
  let loaded = false;
  let entries = [];
  let menuSelection = null;

  const fileURL = (endpoint, path) => '/api/wiki/' + endpoint + '?path=' + encodeURIComponent(path);
  const parentOf = path => path.split('/').slice(0, -1).join('/');
  const inFolder = name => folder ? folder + '/' + name : name;
  const hasEdits = () => !editor.hidden && (
    draft || content.value !== originalText || pathInput.value !== originalPath
  );
  const discardEdits = () => !hasEdits() || window.confirm('Discard your unsaved Wiki changes?');

  function jsonOptions(method, data) {
    return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)};
  }

  async function request(url, options) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || 'The Wiki request failed.');
      error.status = response.status;
      error.code = data.code;
      error.confirmation = data.confirmation;
      throw error;
    }
    return data;
  }

  async function run(action) {
    if (working) return;
    working = true;
    editor.inert = true;
    try {
      await action();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      working = false;
      editor.inert = false;
    }
  }

  function makeButton(label, click) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn';
    button.textContent = label;
    button.addEventListener('click', click);
    return button;
  }

  function closeEntryMenu(restoreFocus = false) {
    if (!menuSelection) return;
    menuSelection.anchor.setAttribute('aria-expanded', 'false');
    if (restoreFocus) menuSelection.anchor.focus({preventScroll: true});
    menuSelection = null;
    entryMenu.hidden = true;
  }

  function showEntryMenu(entry, anchor) {
    const alreadyOpen = menuSelection?.anchor === anchor;
    closeEntryMenu();
    if (alreadyOpen || working) return;
    menuSelection = {entry, anchor};
    anchor.setAttribute('aria-expanded', 'true');
    entryMenu.hidden = false;
    const rect = anchor.getBoundingClientRect();
    const left = Math.max(8, Math.min(rect.left, innerWidth - entryMenu.offsetWidth - 8));
    const below = rect.bottom + 4;
    const top = below + entryMenu.offsetHeight <= innerHeight - 8
      ? below : Math.max(8, rect.top - entryMenu.offsetHeight - 4);
    entryMenu.style.left = left + 'px';
    entryMenu.style.top = top + 'px';
    byId('wiki-delete-entry').focus({preventScroll: true});
  }

  function renderFolders() {
    closeEntryMenu();
    const parts = folder ? folder.split('/') : [];
    const folderNames = ['Root', ...parts];
    breadcrumbs.replaceChildren(...folderNames.map((name, index) => {
      const button = makeButton(name, () => run(() => loadFolder(parts.slice(0, index).join('/'))));
      if (index === parts.length) button.setAttribute('aria-current', 'location');
      return button;
    }));

    files.replaceChildren(...entries.map(entry => {
      const row = document.createElement('li');
      const button = makeButton(entry.name, () => {
        if (entry.kind === 'folder') {
          run(() => loadFolder(entry.path));
        } else if (!working && discardEdits()) {
          run(() => openFile(entry.path));
        }
      });
      button.classList.add('wiki-entry-name');
      if (entry.kind === 'folder') {
        const kind = document.createElement('small');
        kind.textContent = 'Folder';
        button.append(kind);
      } else if (entry.path === file) {
        button.setAttribute('aria-current', 'true');
        row.classList.add('is-current');
      }
      const options = makeButton('⋯', () => showEntryMenu(entry, options));
      options.classList.add('wiki-entry-options');
      options.setAttribute('aria-label', 'Options for ' + entry.name);
      options.setAttribute('aria-controls', entryMenu.id);
      options.setAttribute('aria-expanded', 'false');
      row.append(button, options);
      return row;
    }));
    empty.hidden = entries.length > 0;
  }

  async function loadFolder(path) {
    const data = await request(fileURL('entries', path));
    folder = path;
    entries = data.entries;
    loaded = true;
    renderFolders();
    status.textContent = '';
  }

  function showEditor(document, isDraft = false) {
    file = document.revision ? document.path : '';
    revision = document.revision || null;
    draft = isDraft;
    pathInput.value = document.path;
    pathInput.readOnly = revision !== null;
    content.value = document.content;
    originalText = content.value;
    originalPath = pathInput.value;
    editor.hidden = false;
    reload.hidden = true;
    byId('wiki-placeholder').hidden = true;
    byId('wiki-attachment').hidden = true;
    setFileActions(file);
    renderFolders();
  }

  function setFileActions(path) {
    byId('wiki-file-actions').hidden = !path;
    byId('wiki-download').href = fileURL('download', path);
    byId('wiki-ask').hidden = editor.hidden;
  }

  function closeDocument() {
    file = '';
    revision = null;
    draft = false;
    editor.hidden = true;
    byId('wiki-attachment').hidden = true;
    byId('wiki-placeholder').hidden = false;
    setFileActions('');
  }

  function confirmFolderDeletion(entry) {
    byId('wiki-delete-warning').textContent =
      'Deleting “' + entry.path + '” will permanently delete all files and subfolders inside it.';
    deleteDialog.showModal();
    return new Promise(resolve => {
      const listeners = new AbortController();
      function finish(confirmed) {
        listeners.abort();
        deleteDialog.close();
        resolve(confirmed);
      }
      deleteDialog.addEventListener('submit', event => {
        event.preventDefault();
        finish(event.submitter?.value === 'delete');
      }, {signal: listeners.signal});
      deleteDialog.addEventListener('cancel', event => {
        event.preventDefault();
        finish(false);
      }, {signal: listeners.signal});
    });
  }

  byId('wiki-delete-entry').addEventListener('click', () => {
    const entry = menuSelection?.entry;
    closeEntryMenu(true);
    if (!entry) return;
    run(async () => {
      const openPath = file || (!editor.hidden ? pathInput.value.trim() : '');
      const openDocumentDeleted = openPath === entry.path ||
        (entry.kind === 'folder' && openPath.startsWith(entry.path + '/'));
      if (openDocumentDeleted && !discardEdits()) return;
      const deletion = {path: entry.path, kind: entry.kind};
      try {
        await request('/api/wiki/entries', jsonOptions('DELETE', deletion));
      } catch (error) {
        if (error.code !== 'folder_not_empty') throw error;
        if (pane.hidden || !await confirmFolderDeletion(entry)) return;
        await request('/api/wiki/entries', jsonOptions('DELETE', {...deletion, confirmation: error.confirmation}));
      }
      if (openDocumentDeleted) closeDocument();
      await loadFolder(folder);
      status.textContent = entry.kind === 'folder' ? 'Folder deleted.' : 'File deleted.';
      breadcrumbs.querySelector('[aria-current="location"]')?.focus({preventScroll: true});
    });
  });
  document.addEventListener('click', event => {
    if (!entryMenu.contains(event.target) && !menuSelection?.anchor.contains(event.target)) closeEntryMenu();
  });
  pane.querySelector('.wiki-browser').addEventListener('scroll', () => closeEntryMenu());
  window.addEventListener('resize', () => closeEntryMenu());

  async function openFile(path) {
    const document = await request(fileURL('file', path));
    if (document.editable) {
      showEditor(document);
    } else {
      file = document.path;
      editor.hidden = true;
      byId('wiki-placeholder').hidden = true;
      byId('wiki-attachment').hidden = false;
      byId('wiki-attachment-name').textContent = file.split('/').at(-1);
      setFileActions(file);
      renderFolders();
    }
    status.textContent = '';
  }

  byId('wiki-new-note').addEventListener('click', () => {
    if (working || !discardEdits()) return;
    showEditor({path: folder ? folder + '/' : '', content: ''});
    status.textContent = '';
    pathInput.focus();
  });

  byId('wiki-new-folder').addEventListener('click', () => {
    folderForm.hidden = false;
    folderName.focus();
  });

  byId('wiki-cancel-folder').addEventListener('click', () => {
    folderForm.hidden = true;
    byId('wiki-new-folder').focus();
  });

  folderForm.addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      const data = await request('/api/wiki/folder', jsonOptions('POST', {path: inFolder(folderName.value.trim())}));
      folderForm.reset();
      folderForm.hidden = true;
      await loadFolder(data.path);
      status.textContent = 'Folder created.';
    });
  });

  byId('wiki-upload').addEventListener('click', () => uploadInput.click());
  uploadInput.addEventListener('change', () => {
    const upload = uploadInput.files[0];
    uploadInput.value = '';
    if (!upload) return;
    run(async () => {
      const data = new FormData();
      data.set('file', upload);
      data.set('path', inFolder(upload.name));
      await request('/api/wiki/upload', {method: 'POST', body: data});
      await loadFolder(folder);
      status.textContent = 'File uploaded.';
    });
  });

  editor.addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      let path = pathInput.value.trim();
      const filename = path.split('/').at(-1);
      if (!filename) {
        status.textContent = 'Enter a filename.';
        return;
      }
      if (!revision && !filename.includes('.')) path += '.md';
      let result;
      try {
        result = await request('/api/wiki/file', jsonOptions('PUT', {path, content: content.value, revision}));
      } catch (error) {
        reload.hidden = error.status !== 409 || revision === null;
        throw error;
      }
      showEditor({...result, content: content.value});
      await loadFolder(parentOf(result.path));
      status.textContent = 'File saved.';
    });
  });

  reload.addEventListener('click', () => {
    if (!working && discardEdits()) run(() => openFile(file));
  });

  byId('wiki-ask').addEventListener('click', () => {
    const toggle = byId('ai-toggle');
    if (toggle.getAttribute('aria-expanded') !== 'true') toggle.click();
    byId('ai-input').focus();
  });

  pane.addEventListener('keydown', event => {
    event.stopPropagation();
    if (event.key === 'Escape') closeEntryMenu(true);
  });
  content.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key === 's') {
      event.preventDefault();
      editor.requestSubmit(save);
    }
  });

  return {
    show() {
      return run(() => loadFolder(folder));
    },
    context(prompt = '') {
      const context = {wiki_active: true, wiki_folder: folder, wiki_file: file};
      const checkingCsv = /\b(rows?|columns?|headers?|csv)\b/i.test(prompt) &&
        /\b(valid|check|verify|validate|format|looks?\s+(right|ok(?:ay)?|correct))\b/i.test(prompt);
      if (checkingCsv && /\.csv$/i.test(file) && !editor.hidden && content.value !== originalText) {
        context.wiki_csv_preview = content.value;
      }
      return context;
    },
    async openItem(operation, path) {
      if (working || (operation === 'open_file' && !discardEdits())) return;
      await showView('wiki');
      await run(async () => {
        await loadFolder(operation === 'open_file' ? parentOf(path) : path);
        if (operation === 'open_file') await openFile(path);
      });
    },
    download(path) {
      const link = document.createElement('a');
      link.href = fileURL('download', path);
      link.download = '';
      link.click();
    },
    async uploadTo(path, upload) {
      if (working || !upload) return;
      await showView('wiki');
      await run(async () => {
        const data = new FormData();
        data.set('file', upload);
        data.set('path', path ? path + '/' + upload.name : upload.name);
        await request('/api/wiki/upload', {method: 'POST', body: data});
        await loadFolder(path);
        status.textContent = 'File uploaded.';
      });
    },
    async openDraft(document) {
      if (working || !discardEdits()) return;
      await showView('wiki');
      showEditor(document, true);
      status.textContent = 'Review the draft, then save it to the Wiki.';
      content.focus();
    },
  };
})();
