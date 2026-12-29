// Small progressive enhancements shared by every page. Everything works without it.
//
// Navigation never reloads the page: internal links and forms fetch the next page and swap it in
// place (history, back/forward and scroll included). Page scripts register with
// Kuramatic.onPage(init): init runs now and after every swap. Changing the language swaps the
// same page and carries over whatever the visitor had typed (Kuramatic.onLeave).
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const inits = [];
  const leaving = [];                        // functions that return state to carry across a swap
  window.Kuramatic = {
    onPage(fn) { inits.push(fn); fn({}); },
    onLeave(fn) { leaving.push(fn); },
    localTimes: root => localTimes(root),
    notice: (where, msg) => notice(where, msg),
    // a page script changed the address of the page it shows (textures: ?done=...)
    replaceUrl(url) { history.replaceState(history.state, '', url); shownPath = location.pathname + location.search; },
  };

  // ------------------------------------------------------------ swapping pages in place
  // Not for us: files, the API and anything that is not an HTML page.
  const SKIP = /^\/(api|static|photos|icons|docs|redoc|openapi\.json|healthz|export)(\/|$)|\/(download|export)$|\.krv$/;
  const ours = url => url.origin === location.origin && !SKIP.test(url.pathname);
  history.scrollRestoration = 'manual';
  let shownPath = location.pathname + location.search;
  const tagScroll = {};                      // where each tag bar was left: every page brings new ones

  const bar = document.createElement('div');
  bar.className = 'nav-progress';
  bar.hidden = true;
  let barTimer = 0;
  const progress = on => {
    clearTimeout(barTimer);
    if (on) { barTimer = setTimeout(() => { document.documentElement.append(bar); bar.hidden = false; bar.classList.remove('done'); }, 120); }
    else if (!bar.hidden) { bar.classList.add('done'); barTimer = setTimeout(() => { bar.hidden = true; }, 250); }
  };

  // the scroll position of the entry being shown, kept up to date so back/forward land where the
  // visitor was (also when leaving with the browser's own back/forward buttons)
  let saveTimer = 0;
  const saveScroll = () => history.replaceState({ ...(history.state || {}), y: scrollY }, '');
  addEventListener('scroll', () => { clearTimeout(saveTimer); saveTimer = setTimeout(saveScroll, 100); }, { passive: true });

  // a request that did not go through: say so next to what was used and leave everything as it was
  function notice(where, msg) {
    const form = where?.closest?.('form');
    const host = form || where || $('main');
    host.querySelector(':scope > [data-notice]')?.remove();
    const p = document.createElement('p');
    p.className = 'field-error';
    p.setAttribute('role', 'alert');
    p.dataset.notice = '';
    p.textContent = msg || document.body.dataset.msgFailed || '';
    if (form || (where && where !== $('main'))) host.append(p); else host.prepend(p);
    return p;
  }
  const failMsg = res => (res?.status === 413 ? document.body.dataset.msgTooBig : '') || document.body.dataset.msgFailed;

  // what was typed or ticked, to put back after a language swap (or a form sent back with errors).
  // A field is known by its id, or by its form (action and which of the forms with that action)
  // and its name: several forms share an action and a name (the comment box and every reply).
  const carryable = el => el.name !== 'csrf_token' && !['file', 'hidden', 'password', 'submit', 'button', 'reset', 'image'].includes(el.type);
  const fieldKey = el => {
    if (!el || !el.matches?.('input, textarea, select')) return null;
    if (el.id) return '#' + el.id;
    const form = el.form, action = form?.getAttribute('action');
    if (!el.name || action == null) return null;
    const twins = $$('form[action]').filter(f => f.getAttribute('action') === action);
    const named = [...form.elements].filter(x => x.name === el.name);
    return `${action}|${twins.indexOf(form)}|${el.name}|${named.indexOf(el)}`;
  };
  const fields = () => $$('input, textarea, select').filter(carryable);
  const fieldState = skip => fields().filter(el => !skip || el.form !== skip)
    .map(el => ({ key: fieldKey(el), value: el.value, checked: el.checked, check: el.type === 'checkbox' || el.type === 'radio' }))
    .filter(f => f.key);
  const restoreFields = list => {
    const byKey = new Map(fields().map(el => [fieldKey(el), el]));
    for (const f of list) {
      const el = byKey.get(f.key);
      if (!el) continue;
      if (f.check) el.checked = f.checked; else el.value = f.value;
    }
  };
  // where the focus was, to find the same control on the new page (a custom menu: its <select>)
  const focusOf = el => {
    if (el?.matches?.('.select-btn')) el = el.closest('.select')?.querySelector('select');
    const k = fieldKey(el);
    return k ? { key: k } : null;
  };
  const placeFocus = want => {
    let el = null;
    if (want?.key) el = fields().find(f => fieldKey(f) === want.key) || null;
    else if (want?.sel) el = $(want.sel);
    if (!el) el = $('main .has-error :is(input, textarea, select):not([type=hidden])');
    if (!el) { el = $('main .field-error:not([hidden])'); if (el) el.tabIndex = -1; }
    if (!el) el = $('main [autofocus]');
    if (el?.matches('select') && el.hidden) el = el.closest('.select')?.querySelector('.select-btn');
    el?.focus({ preventScroll: true });
  };

  // what the page looks like right now, to put back after a language swap: open <details>,
  // the chosen tabs, folded comments, open reply boxes and the comment thread opened on its own
  const key = (el, i) => el.id || `#${i}`;
  const viewState = () => ({
    details: $$('details').map((d, i) => [key(d, i), d.open]),
    tabs: $$('[data-tabs]').map((box, i) => [key(box, i), $('[data-tab][aria-selected="true"]', box)?.dataset.tab]),
    md: $$('[data-md]').map(md => $('[data-md-tab][aria-pressed="true"]', md)?.dataset.mdTab),
    folded: $$('.comment.is-collapsed').map(c => c.id),
    replies: $$('[data-reply-slot]').filter(slot => slot.querySelector('form')).map(slot => slot.dataset.replySlot),
    thread: $('[data-comments]')?.dataset.threadRoot || '',
    focus: focusOf(document.activeElement),
  });
  const restoreView = v => {
    const details = $$('details');
    for (const [k, open] of v.details) {
      const d = k.startsWith('#') ? details[+k.slice(1)] : document.getElementById(k);
      if (d) d.open = open;
    }
    const boxes = $$('[data-tabs]');
    for (const [k, tab] of v.tabs) {
      const box = k.startsWith('#') ? boxes[+k.slice(1)] : document.getElementById(k);
      const btn = tab && box && $(`[data-tab="${tab}"]`, box);
      if (btn && btn.getAttribute('aria-selected') !== 'true') btn.click();
    }
    $$('[data-md]').forEach((md, i) => {
      const btn = v.md[i] && $(`[data-md-tab="${v.md[i]}"]`, md);
      if (btn && btn.getAttribute('aria-pressed') !== 'true') btn.click();
    });
    v.folded.forEach(id => { const c = document.getElementById(id); if (c) setFold(c, true); });
    const section = $('[data-comments]');
    if (v.thread && section && section.dataset.threadRoot !== v.thread) {
      const sid = location.pathname.match(/^\/s\/(\d+)/)?.[1];
      fetch(`/s/${sid}/comments?thread=${v.thread}`, { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })
        .then(r => r.json()).then(r => swapComments(r.html, null, null, true)).catch(() => {});
    }
  };

  // scripts that really ran (a <script> that arrives inside swapped HTML is inert, so the page
  // itself cannot tell what is loaded): page-specific ones are added when a page first needs them
  const loaded = new Set($$('script[src]').map(sc => new URL(sc.src, location.href).pathname));
  const scriptsOf = doc => [...doc.querySelectorAll('script[src]')].map(sc => ({ src: sc.getAttribute('src'), type: sc.type }));
  const loadScripts = list => {
    for (const sc of list) {
      const path = new URL(sc.src, location.href).pathname;
      if (loaded.has(path)) continue;
      loaded.add(path);
      const n = document.createElement('script');
      if (sc.type) n.type = sc.type;
      n.src = sc.src;
      n.async = false;
      document.head.append(n);                 // it registers itself with Kuramatic.onPage when it runs
    }
  };

  // replace the page with `html`; opts: {url, push, carry, skipForm, y, focus}
  const render = (html, opts) => {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    if (!doc.body || !doc.querySelector('main')) return false;
    const scripts = scriptsOf(doc);            // read before the body's nodes move into the page
    const carry = opts.carry ? { fields: fieldState(opts.skipForm), view: viewState() } : {};
    if (opts.carry) leaving.forEach(fn => Object.assign(carry, fn() || {}));
    leaving.length = 0;
    clearTimeout(saveTimer);
    mainDraft = '';
    document.dispatchEvent(new CustomEvent('kuramatic:leave'));
    if (opts.push) {
      history.replaceState({ ...(history.state || {}), y: scrollY }, '');
      history.pushState({ y: 0 }, '', opts.url);
    } else if (opts.url) {
      history.replaceState({ ...(history.state || {}), y: opts.y ?? scrollY }, '', opts.url);
    }
    shownPath = location.pathname + location.search;
    document.documentElement.lang = doc.documentElement.lang;
    document.title = doc.title;
    for (const a of [...document.body.attributes]) document.body.removeAttribute(a.name);
    for (const a of doc.body.attributes) document.body.setAttribute(a.name, a.value);
    document.body.replaceChildren(...doc.body.childNodes);
    carry.view?.replies.forEach(id => openReply(id));      // before the fields, so their drafts find them
    if (carry.fields) restoreFields(carry.fields);
    loadScripts(scripts);
    // one script failing must not leave the rest of the page without its behaviour
    inits.forEach(fn => { try { fn(carry); } catch (err) { console.error('Kuramatic:', err); } });
    if (carry.view) restoreView(carry.view);
    document.dispatchEvent(new CustomEvent('kuramatic:page'));
    const hash = new URL(opts.url || location.href, location.href).hash;
    const target = hash && document.getElementById(decodeURIComponent(hash.slice(1)));
    if (opts.y != null) scrollTo(0, opts.y);
    else if (target) target.scrollIntoView();
    else scrollTo(0, 0);
    placeFocus(carry.view?.focus || opts.focus);
    return true;
  };

  // fetch a page and show it; `fallback(res)` when it cannot be shown in place. Only the latest
  // visit counts: a slower answer to an earlier click never replaces a newer page.
  let navCtrl = null;
  const visit = async (url, opts = {}) => {
    const { method = 'GET', body = null, fallback = () => { location.href = url; } } = opts;
    navCtrl?.abort();
    const ctrl = navCtrl = new AbortController();
    progress(true);
    let res, html = null;
    try {
      res = await fetch(url, { method, body, credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'text/html' }, signal: ctrl.signal });
      if ((res.headers.get('content-type') || '').includes('text/html')) html = await res.text();
    } catch (e) {
      if (ctrl.signal.aborted) return;
      navCtrl = null; progress(false); fallback(); return;
    }
    if (ctrl.signal.aborted) return;
    navCtrl = null;
    progress(false);
    if (html == null || !ours(new URL(res.url || url, location.href))) { fallback(res); return; }
    const final = new URL(res.url || url, location.href);
    const hash = new URL(url, location.href).hash || opts.hash || '';
    if (hash && !final.hash && (opts.hash || final.pathname === new URL(url, location.href).pathname)) final.hash = hash;
    const same = final.pathname + final.search === location.pathname + location.search;
    // a form sent back (errors) to the page it was on keeps what the page had; after a redirect
    // the form that was sent starts clean
    const carry = opts.carry === 'same' ? final.pathname === location.pathname : opts.carry;
    if (!render(html, { url: final.href, push: opts.push ?? !same, carry, skipForm: res.redirected ? opts.form : null,
                        y: opts.keepScroll ? scrollY : opts.y, focus: opts.focus })) fallback(res);
  };

  // ------------------------------------------------------------ once: delegated listeners
  document.addEventListener('click', e => {
    // menus close when clicking elsewhere
    $$('.menu-pop:not([hidden])').forEach(pop => {
      if (!pop.contains(e.target) && !pop.previousElementSibling?.contains(e.target)) {
        pop.hidden = true;
        pop.previousElementSibling?.setAttribute('aria-expanded', 'false');
      }
    });
    if (!e.target.closest('.select.is-custom')) closeSelects();
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    $$('.menu-pop:not([hidden])').forEach(pop => {
      const btn = pop.previousElementSibling;
      const inside = pop.contains(document.activeElement) || btn === document.activeElement;
      pop.hidden = true;
      btn?.setAttribute('aria-expanded', 'false');
      if (inside) btn?.focus();
    });
  });

  // confirmation for dangerous forms, with a real dialog instead of window.confirm()
  document.addEventListener('submit', e => {
    const form = e.target;
    if (e.defaultPrevented || !(form instanceof HTMLFormElement) || !form.matches('form[data-confirm]') || form.dataset.confirmed) return;
    e.preventDefault();
    const submitter = e.submitter;
    const d = document.createElement('dialog');
    d.className = 'dialog';
    d.innerHTML = '<form method="dialog"><p></p><div class="dialog-actions"><button class="btn" value="no"></button>' +
      '<button class="btn btn-danger-solid" value="yes"></button></div></form>';
    $('p', d).textContent = form.dataset.confirm;
    $('[value=no]', d).textContent = document.body.dataset.cancel || '';
    $('[value=yes]', d).textContent = (submitter || form.querySelector('button[type=submit]'))?.textContent.trim() || document.body.dataset.ok || '';
    d.addEventListener('close', () => {
      if (d.returnValue === 'yes') { form.dataset.confirmed = '1'; form.requestSubmit(submitter?.form === form ? submitter : undefined); }
      d.remove();
    });
    document.body.appendChild(d);
    d.showModal();
  });

  // ------------------------------------------------------------ comments
  // Posting, replying, deleting and opening a long thread swap the section in place; whatever was
  // folded or half written in other reply boxes stays as it was.
  const setFold = (c, shut) => {
    if (c.classList.contains('is-collapsed') === shut) return;
    c.classList.toggle('is-collapsed', shut);
    $$(':scope > .comment-row [data-collapse], :scope > .replies > .thread-line', c).forEach(b => b.setAttribute('aria-expanded', String(!shut)));
  };
  // the reply box under a comment (made from the template the first time); returns its textarea
  function openReply(id, focus) {
    const slot = $(`[data-reply-slot="${id}"]`);
    const tpl = $('#reply-template');
    if (!slot) return null;
    let ta = slot.querySelector('textarea');
    if (!ta && tpl) {
      const form = tpl.content.firstElementChild.cloneNode(true);
      form.querySelector('[name=parent_id]').value = id;
      ta = form.querySelector('textarea');
      ta.id = `comment-body-${id}`;
      const label = form.querySelector('label');
      if (label) label.htmlFor = ta.id;
      const name = $(`[data-reply="${id}"]`)?.dataset.replyName;
      if (name) {
        ta.placeholder = ($('#comments')?.dataset.replyTo || '{name}').replace('{name}', name);
        if (label) label.textContent = ta.placeholder;
      }
      slot.append(form);
    }
    if (ta && focus) ta.focus();
    return ta;
  }
  let mainDraft = '';                          // the main comment box, kept while a thread is open
  const commentState = skip => {
    const main = $('#comment-body-new');
    if (main) mainDraft = main.form === skip ? '' : main.value;
    return {
      folded: $$('.comment.is-collapsed').map(c => c.id),
      drafts: $$('[data-reply-slot]').map(slot => [slot.dataset.replySlot, slot.querySelector('form')])
        .filter(([, f]) => f && f !== skip).map(([id, f]) => [id, f.querySelector('textarea')?.value ?? '']),
    };
  };
  const applyCommentState = (st, target) => {
    st.folded.forEach(id => { const c = document.getElementById(id); if (c) setFold(c, true); });
    for (let c = target?.parentElement?.closest('.comment.is-collapsed'); c; c = c.parentElement?.closest('.comment.is-collapsed')) setFold(c, false);
    st.drafts.forEach(([id, value]) => { const ta = openReply(id); if (ta) ta.value = value; });
    const main = $('#comment-body-new');
    if (main && mainDraft && !main.value) main.value = mainDraft;
  };
  const swapComments = (html, focus, skip, still) => {
    const section = $('[data-comments]');
    const fresh = new DOMParser().parseFromString(html, 'text/html').querySelector('[data-comments]');
    if (!section || !fresh) return false;
    const st = commentState(skip);
    section.replaceWith(fresh);
    localTimes(fresh);
    const target = focus && document.getElementById(focus);
    applyCommentState(st, target);
    if (still) return true;
    if (target && target.id !== 'comments') {
      target.classList.add('is-new');
      setTimeout(() => target.classList.remove('is-new'), 2000);
    }
    const t = target || fresh;
    const r = t.getBoundingClientRect();
    if (r.top < 70 || r.top > innerHeight - 80) t.scrollIntoView({ block: target ? 'center' : 'start', behavior: 'smooth' });
    return true;
  };
  // the address follows the thread that is shown (?thread=id), so reloading or sharing shows it too
  const threadUrl = () => {
    const root = $('[data-comments]')?.dataset.threadRoot || '';
    const u = new URL(location.href);
    if ((u.searchParams.get('thread') || '') === root) return;
    if (root) u.searchParams.set('thread', root); else u.searchParams.delete('thread');
    window.Kuramatic.replaceUrl(u.href);
  };
  document.addEventListener('click', async e => {
    const link = e.target.closest('[data-reply]');
    if (link) {
      e.preventDefault();
      openReply(link.dataset.reply, true);
      return;
    }
    const cancel = e.target.closest('[data-reply-cancel]');
    if (cancel) { e.preventDefault(); cancel.closest('form').remove(); return; }
    // collapse a comment and everything under it (the [–] button or the thread line)
    const fold = e.target.closest('[data-collapse]');
    if (fold) {
      const c = fold.closest('.comment');
      const shut = !c.classList.contains('is-collapsed');
      setFold(c, shut);
      if (shut && c.getBoundingClientRect().top < 70) c.scrollIntoView({ block: 'start' });
      return;
    }
    // a thread too deep for the page: open it on its own (and back to all comments), as a new
    // history entry so the browser's Back returns to where the reader was
    const thread = e.target.closest('a[data-thread]');
    if (thread) {
      e.preventDefault();
      let body;
      try {
        const res = await fetch(thread.dataset.thread, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
        if (!res.ok) throw new Error(res.status);
        body = await res.json();
      } catch (err) { notice(thread.parentElement, failMsg()); return; }
      clearTimeout(saveTimer);
      saveScroll();
      if (!swapComments(body.html, body.focus)) { notice(thread.parentElement, failMsg()); return; }
      history.pushState({ y: scrollY }, '', thread.href);
      shownPath = location.pathname + location.search;
    }
  });
  document.addEventListener('keydown', e => {
    // Ctrl/Cmd+Enter sends a comment
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.matches?.('[data-comment-form] textarea')) {
      e.preventDefault();
      e.target.form.requestSubmit();
    }
  });
  document.addEventListener('submit', async e => {
    const form = e.target;
    if (e.defaultPrevented || !(form instanceof HTMLFormElement) || !form.matches('[data-comment-form]')) return;
    e.preventDefault();
    form.querySelector(':scope > [data-notice]')?.remove();
    const btn = form.querySelector('button[type=submit]');
    if (btn) btn.disabled = true;
    const body = new FormData(form);
    const root = $('[data-comments]')?.dataset.threadRoot;
    if (root) body.set('thread', root);                 // stay in the opened thread
    let res, data;
    try {
      res = await fetch(form.action, { method: 'POST', body, credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!res.ok || !(res.headers.get('content-type') || '').includes('json')) throw new Error(res.status);
      data = await res.json();
    } catch (err) {
      // nothing is sent again on its own and nothing typed is lost: say so and let them retry
      if (btn) btn.disabled = false;
      delete form.dataset.confirmed;
      notice(form.isConnected ? form : $('[data-comments]'), failMsg(res));
      return;
    }
    if (swapComments(data.html, data.focus, form)) threadUrl();
    else { if (btn) btn.disabled = false; notice(form, failMsg()); }
  });

  // favorites: saved in the background, the heart changes in place
  document.addEventListener('submit', async e => {
    const form = e.target;
    if (e.defaultPrevented || !(form instanceof HTMLFormElement) || !form.matches('[data-fav-form]')) return;
    e.preventDefault();
    const btn = $('button', form), where = form.closest('.card')?.querySelector('.card-body') || $('.detail-title');
    where.querySelector(':scope > [data-notice]')?.remove();
    const body = new FormData(form);
    body.set(btn.name, btn.value);
    let res;
    try {
      res = await fetch(form.action, { method: 'POST', body, credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!res.ok || !(res.headers.get('content-type') || '').includes('json')) throw new Error(res.status);
      res = await res.json();
    } catch (err) { notice(where, failMsg(res)); return; }
    btn.value = res.on ? '0' : '1';
    btn.setAttribute('aria-pressed', String(res.on));
  });

  // material icons the game has no picture for: a plain colour swatch instead of a broken image
  document.addEventListener('error', e => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !img.matches('img.mi[data-fallback]')) return;
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('class', 'mi'); s.setAttribute('width', img.width); s.setAttribute('height', img.height);
    s.setAttribute('viewBox', '0 0 16 16');
    s.innerHTML = `<rect x="3" y="3" width="10" height="10" rx="2" fill="${img.dataset.fallback}"/>`;
    img.replaceWith(s);
  }, true);

  // ------------------------------------------------------------ dates with time, in the reader's time zone
  // <time datetime="...Z" data-local> holds "14:05 - 24 nov 2026" in the server's zone; the browser
  // rewrites it in its own, with the month names and pattern of the page language.
  function localTimes(root = document) {
    const pattern = { date: document.body.dataset.date, datetime: document.body.dataset.datetime };
    const months = (document.body.dataset.months || '').split(',');
    if (months.length !== 12) return;
    $$('time[data-local]', root).forEach(t => {
      const d = new Date(t.dateTime);
      const fmt = pattern[t.dataset.local] || pattern.date;
      if (isNaN(d) || !fmt) return;
      const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
      t.textContent = fmt.replace('{t}', hm).replace('{d}', d.getDate()).replace('{m}', months[d.getMonth()]).replace('{y}', d.getFullYear());
      t.title = d.toLocaleString(document.documentElement.lang);
    });
  }

  // ------------------------------------------------------------ filter menus
  // The browser's own list fills the screen with many versions and cannot be limited, so they open
  // a short scrolling list instead (the real <select> stays and is what the form submits). Each
  // button is as wide as its longest option, so it does not change size with the choice.
  let selects = [], optionIds = 0;
  function closeSelects(except) { selects.forEach(m => { if (m !== except) m.close(); }); }
  function customSelects() {
    selects = [];
    $$('.filters .select select').forEach(sel => {
      const wrap = sel.closest('.select');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'select-btn';
      btn.setAttribute('aria-haspopup', 'listbox');
      btn.setAttribute('aria-expanded', 'false');
      const label = wrap.querySelector('.sr-only')?.textContent || '';
      btn.setAttribute('aria-label', label);
      const list = document.createElement('ul');
      list.className = 'select-list';
      list.setAttribute('role', 'listbox');
      list.setAttribute('aria-label', label);
      list.tabIndex = -1;
      list.hidden = true;
      [...sel.options].forEach((o, i) => {
        const li = document.createElement('li');
        li.setAttribute('role', 'option');
        li.id = `ks-option-${++optionIds}`;
        li.dataset.index = i;
        li.textContent = o.textContent;
        list.append(li);
      });
      const items = $$('[role=option]', list);
      let active = sel.selectedIndex;
      const paint = () => {
        btn.textContent = sel.options[sel.selectedIndex]?.textContent || '';
        items.forEach((li, i) => {
          li.setAttribute('aria-selected', String(i === sel.selectedIndex));
          li.classList.toggle('active', i === active);
        });
      };
      const show = i => {
        active = Math.max(0, Math.min(items.length - 1, i));
        paint();
        list.setAttribute('aria-activedescendant', items[active].id);   // what screen readers announce
        items[active].scrollIntoView({ block: 'nearest' });
      };
      const menu = {
        open() {
          closeSelects(menu);
          list.hidden = false;
          btn.setAttribute('aria-expanded', 'true');
          const r = wrap.getBoundingClientRect();
          list.classList.toggle('to-left', r.left + 240 > document.documentElement.clientWidth);
          show(sel.selectedIndex);
          list.focus({ preventScroll: true });
        },
        close() { if (list.hidden) return; list.hidden = true; btn.setAttribute('aria-expanded', 'false'); },
      };
      selects.push(menu);
      const pick = i => {
        menu.close();
        btn.focus();
        if (i !== sel.selectedIndex) { sel.selectedIndex = i; paint(); sel.dispatchEvent(new Event('change')); }
      };
      btn.addEventListener('click', () => (list.hidden ? menu.open() : menu.close()));
      list.addEventListener('click', e => { const li = e.target.closest('[role=option]'); if (li) pick(+li.dataset.index); });
      let typed = '', typedAt = 0;
      list.addEventListener('keydown', e => {
        if (e.key === 'ArrowDown') { e.preventDefault(); show(active + 1); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); show(active - 1); }
        else if (e.key === 'Home') { e.preventDefault(); show(0); }
        else if (e.key === 'End') { e.preventDefault(); show(items.length - 1); }
        else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(active); }
        else if (e.key === 'Escape' || e.key === 'Tab') { menu.close(); if (e.key === 'Escape') btn.focus(); }
        else if (e.key.length === 1) {                        // type "1.20" to jump there
          typed = (Date.now() - typedAt < 800 ? typed : '') + e.key.toLowerCase();
          typedAt = Date.now();
          const i = items.findIndex(li => li.textContent.toLowerCase().startsWith(typed));
          if (i >= 0) show(i);
        }
      });
      btn.addEventListener('keydown', e => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); menu.open(); } });
      sel.hidden = true;
      sel.tabIndex = -1;
      wrap.classList.add('is-custom');
      wrap.append(btn, list);
      // fixed width: the longest option decides
      let widest = 0;
      btn.style.width = 'max-content';
      for (const o of sel.options) { btn.textContent = o.textContent; widest = Math.max(widest, btn.getBoundingClientRect().width); }
      btn.style.width = '';
      btn.style.setProperty('--w', `${Math.ceil(widest)}px`);
      paint();
    });
  }

  // choosing entries, to export them or edit their tags: the choice is kept while moving through pages and searches
  const picked = new Set();
  let picking = false;
  function pickMode() {
    const bar = $('[data-pick-bar]');
    if (!bar) return;
    const boxes = $$('[data-pick]');
    const count = $('[data-pick-count]', bar), link = $('[data-pick-export]', bar), tags = $('[data-pick-tags]', bar);
    const paint = () => {
      $('[data-pick-grid]').classList.toggle('is-picking', picking);
      bar.hidden = !picking;
      boxes.forEach(b => { b.checked = picked.has(b.value); });
      count.textContent = count.dataset.pickCount.replace('{n}', picked.size);
      link.hidden = tags.hidden = !picked.size;
      $('[data-pick-ids]').value = [...picked].join(',');
      link.href = `/export?ids=${[...picked].join(',')}`;
    };
    boxes.forEach(b => b.addEventListener('change', () => { picked[b.checked ? 'add' : 'delete'](b.value); paint(); }));
    $('[data-pick-start]')?.addEventListener('click', () => { picking = true; paint(); });
    $('[data-pick-stop]', bar).addEventListener('click', () => { picking = false; picked.clear(); paint(); });
    paint();
  }

  // a part of the page still changing on the server (an import): fetched again until it no longer asks to be
  let liveTimer = 0;
  function live() {
    clearTimeout(liveTimer);
    const box = $('[data-live]');
    if (!box) return;
    liveTimer = setTimeout(async () => {
      try {
        const res = await fetch(box.dataset.live, { credentials: 'same-origin', cache: 'no-store' });
        const fresh = new DOMParser().parseFromString(await res.text(), 'text/html').getElementById(box.id);
        if (fresh && box.isConnected) {
          box.replaceWith(fresh);
          if (!fresh.dataset.live) document.dispatchEvent(new CustomEvent('kuramatic:live-end'));
        }
      } catch (e) { /* tried again below */ }
      live();
    }, 1000);
  }

  // ------------------------------------------------------------ per page
  window.Kuramatic.onPage(() => {
    // theme toggle (the browser's own bars follow: theme-color)
    $$('[data-theme-toggle]').forEach(b => b.addEventListener('click', () => {
      const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('kuramatic-theme', next); } catch (e) { /* ignore */ }
      const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
      if (bg) document.querySelector('meta[name="theme-color"]')?.setAttribute('content', bg);
    }));

    // header menus (user, language)
    $$('[data-menu]').forEach(btn => btn.addEventListener('click', e => {
      e.stopPropagation();
      const pop = btn.nextElementSibling;
      const open = pop.hidden;
      $$('.menu-pop:not([hidden])').forEach(p => { p.hidden = true; });
      pop.hidden = !open;
      btn.setAttribute('aria-expanded', String(open));
    }));

    // filters submit on change
    $$('form[data-autosubmit] select').forEach(s => s.addEventListener('change', () => s.form.requestSubmit()));
    customSelects();

    // the tag bars move by dragging it with the mouse, as touch screens already do on their own
    $$('[data-drag-scroll]').forEach(box => {
      const bar = box.dataset.dragScroll;
      box.scrollLeft = tagScroll[bar] || 0;
      box.addEventListener('scroll', () => { tagScroll[bar] = box.scrollLeft; }, { passive: true });
      let from = null, dragged = false;
      box.addEventListener('pointerdown', e => {
        dragged = false;
        from = e.pointerType === 'mouse' && e.button === 0 ? { x: e.clientX, left: box.scrollLeft } : null;
      });
      box.addEventListener('pointermove', e => {
        if (!from) return;
        if (!e.buttons) { from = null; return; }           // released outside the bar
        const dx = e.clientX - from.x;
        if (!dragged) {
          if (Math.abs(dx) < 5) return;                    // still a click
          dragged = true;
          box.setPointerCapture(e.pointerId);
        }
        box.scrollLeft = from.left - dx;
      });
      // the click that ends a drag comes right after this, and must not open the tag under the mouse
      box.addEventListener('pointerup', () => { from = null; setTimeout(() => { dragged = false; }); });
      box.addEventListener('click', e => { if (dragged) e.preventDefault(); });
      box.addEventListener('dragstart', e => e.preventDefault());        // not the browser's own link dragging
    });

    // tabs (photos / 3D)
    $$('[data-tabs]').forEach(box => {
      const tabs = $$('[data-tab]', box);
      tabs.forEach(tab => tab.addEventListener('click', () => {
        tabs.forEach(t => t.setAttribute('aria-selected', String(t === tab)));
        $$('[data-panel]', box).forEach(p => {
          const show = p.dataset.panel === tab.dataset.tab;
          p.hidden = !show;
          if (show) p.dispatchEvent(new CustomEvent('kuramatic:shown', { bubbles: true }));
        });
      }));
    });

    // gallery + lightbox
    const lb = $('#lightbox');
    const photos = lb ? JSON.parse(lb.dataset.photos || '[]') : [];
    let current = 0;
    const showLb = i => {
      current = (i + photos.length) % photos.length;
      $('img', lb).src = `/photos/${photos[current]}.webp`;
    };
    $$('[data-gallery]').forEach(g => {
      const main = $('.gallery-main', g);
      $$('.thumb', g).forEach(t => t.addEventListener('click', () => {
        $('img', main).src = t.dataset.full;
        main.dataset.lightbox = t.dataset.index;
        $$('.thumb', g).forEach(x => x.classList.toggle('on', x === t));
      }));
      main.addEventListener('click', () => { if (!lb) return; showLb(+main.dataset.lightbox || 0); lb.showModal(); });
    });
    if (lb) {
      $$('[data-lb]', lb).forEach(b => b.addEventListener('click', () => showLb(current + (+b.dataset.lb))));
      lb.addEventListener('click', e => { if (e.target === lb || e.target.tagName === 'IMG') lb.close(); });
      lb.addEventListener('keydown', e => {
        if (e.key === 'ArrowRight') showLb(current + 1);
        if (e.key === 'ArrowLeft') showLb(current - 1);
      });
    }

    // dialogs
    $$('[data-open-dialog]').forEach(b => b.addEventListener('click', () => document.getElementById(b.dataset.openDialog)?.showModal()));
    $$('[data-close-dialog]').forEach(b => b.addEventListener('click', () => b.closest('dialog')?.close()));

    // materials: filter and copy
    $$('[data-filter-table]').forEach(input => {
      const run = () => {
        const q = input.value.trim().toLowerCase();
        $$(`#${input.dataset.filterTable} tbody tr`).forEach(tr => { tr.hidden = q && !tr.dataset.name.includes(q); });
      };
      input.addEventListener('input', run);
      if (input.value) run();
    });
    $$('[data-copy-materials]').forEach(btn => btn.addEventListener('click', async () => {
      const rows = $$(`#${btn.dataset.copyMaterials} tbody tr`).filter(tr => !tr.hidden)
        .map(tr => `${tr.cells[1].textContent.trim()}\t${tr.cells[2].textContent.trim()}`);
      try {
        await navigator.clipboard.writeText(rows.join('\n'));
        const old = btn.innerHTML;
        btn.textContent = btn.dataset.done;
        setTimeout(() => { btn.innerHTML = old; }, 1600);
      } catch (e) { /* clipboard blocked: nothing to do */ }
    }));

    // materials: the ones already gathered are ticked off, and remembered in this browser for each file
    $$('[data-materials]').forEach(table => {
      const key = `kuramatic-materials-${table.dataset.materials}`;
      const boxes = $$('[data-material]', table), clear = $('[data-materials-clear]');
      let ticked = [];
      try { ticked = JSON.parse(localStorage.getItem(key)) || []; } catch (e) { /* not available: only until the page changes */ }
      boxes.forEach(b => { b.checked = ticked.includes(b.value); });
      const paint = () => { clear.hidden = !boxes.some(b => b.checked); };
      const save = () => {
        const now = boxes.filter(b => b.checked).map(b => b.value);
        try { if (now.length) localStorage.setItem(key, JSON.stringify(now)); else localStorage.removeItem(key); } catch (e) { /* ignore */ }
        paint();
      };
      table.addEventListener('change', save);
      clear.addEventListener('click', () => { boxes.forEach(b => { b.checked = false; }); save(); });
      paint();
    });

    // rating: saved in the background, the stars and the average update in place
    $$('[data-rate-form]').forEach(form => form.addEventListener('submit', async e => {
      e.preventDefault();
      form.querySelector(':scope > [data-notice]')?.remove();
      const body = new FormData(form);
      if (e.submitter?.name) body.set(e.submitter.name, e.submitter.value);     // the star that was clicked
      let res;
      try {
        res = await fetch(form.action, { method: 'POST', body, credentials: 'same-origin', headers: { Accept: 'application/json' } });
        if (!res.ok || !(res.headers.get('content-type') || '').includes('json')) throw new Error(res.status);
        res = await res.json();
      } catch (err) { notice(form, failMsg(res)); return; }
      $$('.rate-star', form).forEach(b => {
        const n = +b.value;
        b.classList.toggle('on', n <= res.stars);
        b.setAttribute('aria-pressed', String(n === res.stars));
      });
      $('[data-rate-clear]', form).hidden = !res.stars;
      const sum = $('[data-rating-summary]');
      if (sum) {
        sum.hidden = !res.count;
        $('[data-r=stars]', sum).innerHTML = res.stars_html;
        $('[data-r=avg]', sum).textContent = res.avg_text;
        $('[data-r=count]', sum).textContent = res.count_text;
      }
    }));

    // password fields: a button to show what was typed
    $$('input[type=password]').forEach(input => {
      if (input.closest('.pw-field')) return;
      const box = document.createElement('span');
      box.className = 'pw-field';
      input.replaceWith(box);
      box.append(input);
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'pw-toggle';
      const paint = () => {
        const shown = input.type === 'text';
        const label = shown ? document.body.dataset.hidePassword : document.body.dataset.showPassword;
        b.setAttribute('aria-label', label);
        b.title = label;
        b.setAttribute('aria-pressed', String(shown));
        b.innerHTML = `<svg class="ic" aria-hidden="true"><use href="#i-${shown ? 'eye-off' : 'eye'}"/></svg>`;
      };
      b.addEventListener('click', () => {
        const at = [input.selectionStart, input.selectionEnd];
        input.type = input.type === 'password' ? 'text' : 'password';
        paint();
        input.focus();
        try { input.setSelectionRange(...at); } catch (e) { /* not supported */ }
      });
      // never leave it readable when the form is sent (the browser would not offer to save it)
      input.form?.addEventListener('submit', () => { input.type = 'password'; paint(); });
      paint();
      box.append(b);
    });

    localTimes();
    pickMode();
    live();
  });

  // registered last, so the handlers above (replies, threads, ratings, confirmations) go first
  function listenNav() {
    document.addEventListener('click', e => {
      if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      const a = e.target.closest('a[href]');
      if (!a || a.target || a.hasAttribute('download') || a.dataset.noSwap != null) return;
      const url = new URL(a.href, location.href);
      if (!ours(url)) return;
      // only a jump inside this same page: let the browser scroll
      if (url.pathname === location.pathname && url.search === location.search && url.hash) return;
      e.preventDefault();
      // language: the same page in the other language (query and #hash included), keeping what was
      // typed, the scroll and the focus on the language button
      if (url.pathname.startsWith('/lang/')) {
        const pop = a.closest('.menu-pop');
        pop?.setAttribute('hidden', '');
        pop?.previousElementSibling?.setAttribute('aria-expanded', 'false');
        if (a.getAttribute('aria-current') === 'true') return;
        url.searchParams.set('next', location.pathname + location.search);
        visit(url.href, { carry: true, keepScroll: true, push: false, hash: location.hash, focus: { sel: '.lang[data-menu]' } });
        return;
      }
      // another file of the same schematic: same tab, scroll and drafts, and "back" still leaves the page
      if (a.dataset.keepView != null) visit(url.href, { carry: true, keepScroll: true, push: false, focus: { sel: '[data-keep-view][aria-current]' } });
      else visit(url.href);
    });

    // forms that nothing else took care of: GET (search, filters) and POST (login, upload, edit...)
    document.addEventListener('submit', e => {
      const form = e.target;
      if (e.defaultPrevented || !(form instanceof HTMLFormElement) || form.dataset.noSwap != null) return;
      if (form.method === 'dialog' || form.target) return;
      const url = new URL(form.action, location.href);
      if (!ours(url)) return;
      e.preventDefault();
      form.querySelector(':scope > [data-notice]')?.remove();
      const data = new FormData(form, e.submitter || undefined);
      if (form.method === 'get') {
        // a search or filter: the browser may do it itself if it cannot be shown in place
        const fallback = () => { form.dataset.noSwap = ''; form.requestSubmit(e.submitter || undefined); };
        url.search = new URLSearchParams([...data].filter(([, v]) => v !== '')).toString();
        // jumping to a page shows its top, like the links: the box, at the bottom, does not keep the focus
        visit(url.href, { fallback, focus: form.closest('.pager') ? null : focusOf(e.submitter || document.activeElement) });
      } else {
        // a POST is never sent a second time on its own: when its answer cannot be shown, the form
        // stays as it is with a notice (and page scripts hear kuramatic:submit-failed)
        const fallback = res => {
          delete form.dataset.confirmed;
          notice(form, failMsg(res));
          form.dispatchEvent(new CustomEvent('kuramatic:submit-failed'));
        };
        visit(url.href, { method: 'POST', body: data, carry: 'same', form, fallback });
      }
    });

    window.addEventListener('popstate', e => {
      clearTimeout(saveTimer);
      if (location.pathname + location.search === shownPath) return;      // only the #hash changed
      visit(location.href, { push: false, y: e.state?.y ?? 0 });
    });
  }
  listenNav();

  // installable app: the service worker only keeps static files and an offline page (see /sw.js)
  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* not available: the site works the same */ });
  }
})();
