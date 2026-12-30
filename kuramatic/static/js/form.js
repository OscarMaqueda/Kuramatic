// Upload / edit form: analyse the schematic as soon as it is chosen, fill the form in,
// show the 3D preview, manage tag chips and photos (order, removal, capture from 3D).
// When the page is swapped (language change) everything entered is handed over (carry.upload).
let onCapture = null;
document.addEventListener('kuramatic:capture', e => onCapture?.(e));
window.Kuramatic.onPage(carry => {
  const form = document.querySelector('[data-upload-form]');
  onCapture = null;
  if (!form) return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const i18n = JSON.parse($('#form-i18n')?.textContent || '{}');
  const csrf = form.querySelector('[name=csrf_token]').value;
  const kept_ = carry.upload || null;
  let lastInfo = null;
  if (kept_) {
    $$('[data-chip-input] input[type=hidden]', form).forEach((h, i) => { if (kept_.chips?.[i] != null) h.value = kept_.chips[i]; });
  }
  const maxMb = +form.dataset.maxMb, maxPhotos = +form.dataset.maxPhotos, maxPhotoMb = +form.dataset.maxPhotoMb;

  // ------------------------------------------------------------ chips (tags)
  const chipBoxes = $$('[data-chip-input]', form).map(box => {
    const list = $('ul', box), text = $('input[type=text]', box), hidden = $('input[type=hidden]', box);
    let items = hidden.value.split(',').map(s => s.trim()).filter(Boolean);
    const render = () => {
      list.replaceChildren(...items.map((it, i) => {
        const li = document.createElement('li');
        li.className = 'chip';
        li.append(it);
        const b = document.createElement('button');
        b.type = 'button';
        b.setAttribute('aria-label', `${i18n.remove} ${it}`);
        b.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-x"/></svg>';
        b.addEventListener('click', () => { items.splice(i, 1); render(); });
        li.append(b);
        return li;
      }));
      hidden.value = items.join(', ');
    };
    const add = raw => {
      raw.split(',').map(s => s.trim().replace(/^#/, '').split('/').map(x => x.trim().slice(0, 40).trim()).filter(Boolean).join('/')).filter(Boolean).forEach(v => {
        if (!items.some(x => x.toLowerCase() === v.toLowerCase())) items.push(v);
      });
      render();
    };
    text.addEventListener('keydown', e => {
      if ((e.key === 'Enter' || e.key === ',') && text.value.trim()) { e.preventDefault(); add(text.value); text.value = ''; }
      else if (e.key === 'Backspace' && !text.value && items.length) { items.pop(); render(); }
    });
    text.addEventListener('change', () => { if (text.value.trim()) { add(text.value); text.value = ''; } });
    text.addEventListener('blur', () => { if (text.value.trim()) { add(text.value); text.value = ''; } });
    render();
    return { box, add, get items() { return items; } };
  });

  // ------------------------------------------------------------ drag to reorder (files and photos)
  let dragged = null;
  function draggable(li, done, vertical) {
    // not from its text box: there, dragging selects text
    li.addEventListener('pointerdown', e => { li.draggable = !e.target.closest('input:not([type=checkbox])'); });
    li.addEventListener('dragstart', e => { dragged = li; li.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; });
    li.addEventListener('dragend', () => { li.classList.remove('dragging'); dragged = null; done(); });
    li.addEventListener('dragover', e => {
      if (!dragged || dragged === li || dragged.parentNode !== li.parentNode) return;
      e.preventDefault();
      const r = li.getBoundingClientRect();
      const after = vertical ? e.clientY > r.top + r.height / 2 : e.clientX > r.left + r.width / 2;
      li.parentNode.insertBefore(dragged, after ? li.nextSibling : li);
    });
    li.addEventListener('drop', e => e.preventDefault());
  }

  // ------------------------------------------------------------ schematic files: one list, first = main
  const fileInput = $('[data-file-input]', form);
  const zone = fileInput.closest('.dropzone');
  const analysisBox = $('[data-analysis]', form);
  const viewBox = $('[data-analysis-view]', form);
  const zoneLabel = $('strong', zone);
  const zoneText = zoneLabel.textContent;

  ['dragenter', 'dragover'].forEach(ev => zone.addEventListener(ev, () => zone.classList.add('drag')));
  ['dragleave', 'drop'].forEach(ev => zone.addEventListener(ev, () => zone.classList.remove('drag')));

  const fill = (name, value) => {
    const el = form.querySelector(`[data-auto="${name}"]`);
    if (el && value && !el.value.trim()) el.value = value;
  };
  const cleanName = fn => fn.replace(/\.(litematic|schem|schematic|nbt)$/i, '').replace(/\{[^}]*\}/g, '').replace(/\([^)]*\)$/, '')
    .replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim();

  const fileList = $('[data-file-list]', form);
  const infos = new Map();                     // row -> what was found in the file, for the ones uploaded now
  const rows = () => [...fileList.children];
  const keptRows = () => rows().filter(li => !li.classList.contains('is-removed'));
  const vmin = $('[data-auto="version_min"]', form);
  let lowest = '';
  // the minimum version is the lowest of the files, unless something else was typed
  const syncFiles = () => {
    rows().forEach(li => li.classList.toggle('is-main', li === keptRows()[0]));
    const was = lowest;
    lowest = keptRows().map(li => li.dataset.version).filter(Boolean)
      .sort((a, b) => a.localeCompare(b, 'en', { numeric: true }))[0] || '';
    if (lowest && (!vmin.value.trim() || vmin.value.trim() === was)) vmin.value = lowest;
    $('[data-thumbnail-option]', form).hidden = !keptRows().some(li => 'thumbnail' in li.dataset);
  };
  const setInfo = (li, info) => { infos.set(li, info); $('[data-file-view]', li).hidden = !info.preview_url; };
  const addRow = info => {
    const li = $('#file-template').content.firstElementChild.cloneNode(true);
    li.dataset.key = $('[name=token]', li).value = $('[name=file_delete]', li).value = info.token;
    li.dataset.version = info.filename_version?.[0] || info.min_version?.version || '';
    if (info.thumbnail_url) li.dataset.thumbnail = '';
    $('[data-file-about]', li).textContent = [info.filename, info.size.join(' × '), li.dataset.version && `${li.dataset.version}+`]
      .filter(Boolean).join(' · ');
    if (info.duplicate) {
      const note = $('[data-file-duplicate]', li), link = $('a', note);
      link.href = info.duplicate.url;
      link.textContent = info.duplicate.name;
      note.hidden = false;
    }
    setInfo(li, info);
    fileList.append(li);
    draggable(li, syncFiles, true);
    return li;
  };
  const zoneError = msg => { zone.classList.toggle('is-error', !!msg); zoneLabel.textContent = msg || zoneText; };
  fileList.addEventListener('click', e => {
    const li = e.target.closest('.file-item');
    if (e.target.closest('[data-file-view]')) showAnalysis(infos.get(li));
    else if (e.target.closest('[data-file-main]')) {
      li.classList.remove('is-removed');
      $('[name=file_delete]', li).checked = false;
      fileList.prepend(li);
      syncFiles();
    }
  });
  fileList.addEventListener('change', e => {
    const del = e.target.closest('[name=file_delete]');
    if (!del) return;
    if (del.checked && keptRows().length <= 1) { del.checked = false; zoneError(fileList.dataset.msgLast); return; }
    del.closest('.file-item').classList.toggle('is-removed', del.checked);
    zoneError('');
    syncFiles();
  });
  rows().forEach(li => draggable(li, syncFiles, true));
  if (kept_) {
    // the rows from before the swap, in the same order and with their names and "remove" marks
    const byKey = new Map(rows().map(li => [li.dataset.key, li]));
    for (const it of kept_.files) {
      const li = byKey.get(it.key) || (it.info && addRow(it.info));
      if (!li) continue;
      if (it.info) setInfo(li, it.info);
      $('[name=file_label]', li).value = it.label;
      $('[name=file_delete]', li).checked = it.removed;
      li.classList.toggle('is-removed', it.removed);
      fileList.append(li);
    }
  }
  syncFiles();

  // fill the empty fields: file metadata first, then what its name says
  const fillFrom = info => {
    fill('name', info.name || cleanName(info.filename));
    fill('author', info.author);
    fill('description', info.description);
    fill('version_max', info.filename_version?.[1]);
  };

  function showAnalysis(info) {
    lastInfo = info;
    const tpl = $('#analysis-template').content.cloneNode(true);
    const set = (k, v) => { const el = tpl.querySelector(`[data-a="${k}"]`); if (el) el.textContent = v; };
    const row = (k, show) => { const el = tpl.querySelector(`[data-a-row="${k}"]`); if (el && !show) el.remove(); };
    set('filename', info.filename);
    set('format', `.${info.format}${info.format_version ? ` (${info.format_version})` : ''}`);
    set('size', info.size.join(' × '));
    set('blocks', info.blocks.toLocaleString(document.documentElement.lang));
    const sw = info.saved_with;
    row('saved', sw && sw.version);
    if (sw && sw.version) set('saved', sw.exact ? sw.version : i18n.snapshot_after.replace('{v}', sw.version));
    const mv = info.min_version || {};
    row('min', mv.version);
    if (mv.version) set('min', mv.version);
    const why = [];
    if (mv.by?.length) why.push(`${i18n.because} ${(info.min_version_names || mv.by).slice(0, 4).join(', ')}${mv.by.length > 4 ? '…' : ''}`);
    if (mv.pre_flattening) why.push(i18n.pre_flattening);
    set('why', why.join(' · '));
    analysisBox.replaceChildren(tpl);
    analysisBox.hidden = false;

    const fnMin = info.filename_version?.[0];
    const hint = $('[data-version-hint]', form);
    if (hint && mv.version) {
      hint.hidden = false;
      hint.textContent = fnMin && fnMin !== mv.version ? `${i18n.from_name} ${fnMin} · ${i18n.because.toLowerCase()} → ${mv.version}` : '';
      hint.hidden = !hint.textContent;
    }

    viewBox.replaceChildren();
    if (info.preview_url) {
      const v = $('#viewer-template').content.firstElementChild.cloneNode(true);
      v.dataset.viewer = info.preview_url;
      viewBox.append(v);
      viewBox.hidden = false;
      $('[data-capture-hint]', form).hidden = false;
      window.KuramaticViewer?.mount(v);
    }
  }

  // analyse one file: its info, or {error: message}
  const upload = (file, label) => new Promise(done => {
    if (file.size > maxMb * 1024 * 1024) { done({ error: form.dataset.msgTooBig }); return; }
    const body = new FormData();
    body.append('file', file);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/uploads');
    xhr.setRequestHeader('X-CSRF-Token', csrf);
    xhr.upload.onprogress = e => {
      if (e.lengthComputable) zoneLabel.textContent = `${label} ${Math.round(e.loaded / e.total * 100)}%`;
    };
    xhr.onload = () => {
      let res = {};
      try { res = JSON.parse(xhr.responseText); } catch (e) { /* not JSON */ }
      if (xhr.status === 200 && res.token) done(res);
      else done({ error: res.message || ((xhr.status === 413 ? form.dataset.msgTooBig : form.dataset.msgFailed) + (res.detail ? ` — ${res.detail}` : '')) });
    };
    xhr.onerror = () => done({ error: form.dataset.msgFailed });
    xhr.send(body);
  });

  fileInput.addEventListener('change', async () => {
    const picked = [...fileInput.files];
    if (!picked.length) return;
    fileInput.value = '';                     // they are sent one by one, not with the form
    zoneError('');
    zone.classList.add('busy');
    submit.disabled = true;                   // saving halfway would leave files out
    const errors = [];
    let first = null;
    for (const [i, file] of picked.entries()) {
      if (keptRows().length >= +fileList.dataset.max) { errors.push(fileList.dataset.msgMax); break; }
      const label = form.dataset.msgAnalyzing + (picked.length > 1 ? ` ${i + 1}/${picked.length}` : '');
      zoneLabel.textContent = label;
      const info = await upload(file, label);
      if (info.error) { errors.push(picked.length > 1 ? `${file.name}: ${info.error}` : info.error); continue; }
      first ||= info;
      addRow(info);
      syncFiles();
    }
    submit.disabled = false;
    zone.classList.remove('busy');
    zoneError(errors.join('\n'));
    if (first) { fillFrom(first); showAnalysis(first); }
  });

  // ------------------------------------------------------------ photos: one grid, first = cover
  // Existing photos (data-key "e:<id>") and new ones ("n:<n>") share one order, sent as photo_order.
  const grid = $('[data-photo-grid]', form);
  const photosInput = $('[data-photos-input]', form);
  const orderInput = $('[data-photo-order]', form);
  const addTile = $('.photo-add', grid);
  const files = new Map();                     // element -> File, for new photos
  const items = () => $$('.photo-item', grid);
  const kept = () => items().filter(li => !li.classList.contains('is-removed'));
  const sync = () => {
    const dt = new DataTransfer();
    let n = 0;
    const order = [];
    for (const li of items()) {
      if (files.has(li)) { dt.items.add(files.get(li)); li.dataset.key = `n:${n++}`; }
      if (!li.classList.contains('is-removed')) order.push(li.dataset.key);
    }
    photosInput.files = dt.files;
    orderInput.value = order.join(',');
    items().forEach(li => li.classList.remove('is-cover'));
    kept()[0]?.classList.add('is-cover');
    addTile.hidden = kept().length >= maxPhotos;
  };
  // a photo that could not be added says why in the "add" tile, until a photo is removed
  const help = $('[data-photos-help]', addTile), helpText = help.textContent;
  let hinted = false;
  const hint = msg => {
    help.textContent = msg;
    $('.dropzone', addTile).classList.add('is-error');
    hinted = true;
  };
  const unhint = () => {
    if (!hinted) return;
    hinted = false;
    help.textContent = helpText;
    $('.dropzone', addTile).classList.remove('is-error');
  };
  const button = (cls, label, icon) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = cls;
    b.title = label;
    b.setAttribute('aria-label', label);
    b.innerHTML = `<svg class="ic" aria-hidden="true"><use href="#i-${icon}"/></svg>`;
    return b;
  };
  const tile = file => {
    const li = document.createElement('li');
    li.className = 'photo-item is-new';
    li.draggable = true;
    const img = document.createElement('img');
    img.src = URL.createObjectURL(file);
    img.alt = '';
    const cover = document.createElement('span');
    cover.className = 'badge badge-cover';
    cover.textContent = i18n.cover;
    const fresh = document.createElement('span');
    fresh.className = 'badge badge-new';
    fresh.textContent = i18n.new_photo;
    const actions = document.createElement('span');
    actions.className = 'photo-actions';
    const star = button('photo-btn', i18n.make_cover, 'star');
    star.dataset.photoCover = '';
    const rm = button('photo-btn photo-btn-del', i18n.remove, 'x');
    rm.dataset.photoDrop = '';
    actions.append(star, rm);
    li.append(img, cover, fresh, actions);
    files.set(li, file);
    grid.insertBefore(li, addTile);
    draggable(li, sync);
  };
  const addPhotos = picked => {
    for (const f of picked) {
      if (!/^image\//.test(f.type)) continue;
      if (f.size > maxPhotoMb * 1024 * 1024) { hint(form.dataset.msgPhotoBig); continue; }
      if (kept().length >= maxPhotos) { hint(form.dataset.msgMaxPhotos); break; }
      tile(f);
    }
    sync();
  };
  photosInput.addEventListener('change', () => { const picked = [...photosInput.files]; addPhotos(picked); });
  const pz = $('.dropzone', addTile);
  ['dragenter', 'dragover'].forEach(ev => pz.addEventListener(ev, () => pz.classList.add('drag')));
  ['dragleave', 'drop'].forEach(ev => pz.addEventListener(ev, () => pz.classList.remove('drag')));

  grid.addEventListener('click', e => {
    const li = e.target.closest('.photo-item');
    if (!li) return;
    if (e.target.closest('[data-photo-cover]')) {
      li.classList.remove('is-removed');
      const del = $('[data-photo-delete]', li);
      if (del) del.checked = false;
      grid.prepend(li);
      sync();
    } else if (e.target.closest('[data-photo-drop]')) {
      URL.revokeObjectURL($('img', li).src);
      files.delete(li);
      li.remove();
      unhint();
      sync();
    }
  });
  grid.addEventListener('change', e => {
    const del = e.target.closest('[data-photo-delete]');
    if (!del) return;
    const li = del.closest('.photo-item');
    if (del.checked && kept().length <= 1) { del.checked = false; hint(grid.dataset.msgLast); return; }
    li.classList.toggle('is-removed', del.checked);
    if (del.checked) unhint();
    sync();
  });

  // the 3D viewer's camera button hands us a PNG of the current view
  onCapture = e => {
    const name = `${i18n.capture_file}-${new Date().toISOString().slice(11, 19).replace(/:/g, '')}.png`;
    addPhotos([new File([e.detail], name, { type: 'image/png' })]);
    grid.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  items().forEach(li => draggable(li, sync));
  if (kept_) {
    // photos from before the swap: saved ones keep their "remove" mark, new ones come back, same order
    const byKey = new Map(items().map(li => [li.dataset.key, li]));
    const fresh = [];
    for (const it of kept_.photos || []) {
      let li = it.file ? null : byKey.get(it.key);
      if (it.file) { tile(it.file); li = items().at(-1); }
      if (!li) continue;
      const del = $('[data-photo-delete]', li);
      if (del) { del.checked = !!it.removed; li.classList.toggle('is-removed', !!it.removed); }
      fresh.push(li);
    }
    fresh.forEach(li => grid.insertBefore(li, addTile));
    const thumb = $('[data-thumbnail-option] input', form);
    if (thumb && kept_.useThumb != null) thumb.checked = kept_.useThumb;
    // the form came back (errors, language) with its photos: the "add them again" warning is not true
    $('[data-photos-again]')?.setAttribute('hidden', '');
  }
  sync();
  window.Kuramatic.onLeave(() => ({ upload: {
    files: rows().map(li => ({ key: li.dataset.key, label: $('[name=file_label]', li).value, info: infos.get(li) || null,
                               removed: li.classList.contains('is-removed') })),
    info: lastInfo,
    chips: $$('[data-chip-input] input[type=hidden]', form).map(h => h.value),
    photos: items().map(li => ({ key: li.dataset.key, file: files.get(li) || null, removed: li.classList.contains('is-removed') })),
    useThumb: $('[data-thumbnail-option] input', form)?.checked ?? null,
  } }));

  // ------------------------------------------------------------ description: Markdown toolbar + preview
  const md = $('[data-md]', form);
  if (md) {
    const ta = $('textarea', md), preview = $('.md-preview', md);
    const placeholder = md.dataset.text || '';
    const FENCE = '`'.repeat(3);
    const replace = (start, end, text, selStart, selEnd) => {
      ta.focus();
      ta.setSelectionRange(start, end);
      if (!document.execCommand?.('insertText', false, text)) ta.setRangeText(text, start, end, 'end');
      ta.setSelectionRange(selStart, selEnd);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    };
    const wrap = (before, after = before) => {
      const { selectionStart: a, selectionEnd: b, value } = ta;
      const sel = value.slice(a, b) || placeholder;
      replace(a, b, before + sel + after, a + before.length, a + before.length + sel.length);
    };
    const lines = prefix => {
      const { selectionStart: a, selectionEnd: b, value } = ta;
      const start = value.lastIndexOf('\n', a - 1) + 1;
      const endIdx = value.indexOf('\n', b);
      const end = endIdx === -1 ? value.length : endIdx;
      const block = value.slice(start, end) || placeholder;
      const out = block.split('\n').map((l, i) => (typeof prefix === 'function' ? prefix(i) : prefix) + l).join('\n');
      replace(start, end, out, start, start + out.length);
    };
    const cmds = {
      bold: () => wrap('**'), italic: () => wrap('_'), strike: () => wrap('~~'),
      heading: () => lines('## '), list: () => lines('- '), olist: () => lines(i => `${i + 1}. `),
      quote: () => lines('> '),
      code: () => (ta.value.slice(ta.selectionStart, ta.selectionEnd).includes('\n')
        ? wrap(FENCE + '\n', '\n' + FENCE) : wrap('`')),
      link: () => {
        const { selectionStart: a, selectionEnd: b, value } = ta;
        const text = value.slice(a, b) || placeholder, url = md.dataset.url || 'https://';
        replace(a, b, `[${text}](${url})`, a + text.length + 3, a + text.length + 3 + url.length);
      },
    };
    const showTab = async name => {
      $$('[data-md-tab]', md).forEach(t => t.setAttribute('aria-pressed', String(t.dataset.mdTab === name)));
      const prev = name === 'preview';
      ta.hidden = prev;
      preview.hidden = !prev;
      $$('[data-md-cmd]', md).forEach(b => { b.disabled = prev; });
      if (!prev) return;
      if (!ta.value.trim()) { preview.textContent = md.dataset.empty; return; }
      try {
        const res = await fetch('/api/uploads/markdown', { method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ text: ta.value }) });
        preview.innerHTML = (await res.json()).html;      // rendered and sanitised by the server
      } catch (e) { preview.textContent = md.dataset.empty; }
    };
    $$('[data-md-cmd]', md).forEach(b => b.addEventListener('click', () => { showTab('write'); cmds[b.dataset.mdCmd](); }));
    ta.addEventListener('keydown', e => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const k = { b: 'bold', i: 'italic', k: 'link' }[e.key.toLowerCase()];
      if (k) { e.preventDefault(); cmds[k](); }
    });
    $$('[data-md-tab]', md).forEach(t => t.addEventListener('click', () => showTab(t.dataset.mdTab)));
  }

  if (kept_?.info) showAnalysis(kept_.info);

  // ------------------------------------------------------------ submit once
  const submit = $('[data-submit]', form), submitHtml = submit.innerHTML;
  form.addEventListener('submit', () => {
    setTimeout(() => { submit.disabled = true; submit.innerHTML = '<span class="spinner"></span>'; }, 0);
  });
  // the answer could not be shown (app.js says so next to the form): the button works again
  form.addEventListener('kuramatic:submit-failed', () => { submit.disabled = false; submit.innerHTML = submitHtml; });
});
