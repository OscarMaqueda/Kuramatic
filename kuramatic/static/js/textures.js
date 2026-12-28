// Minecraft textures page: shows the chosen jar and a busy state while it uploads (the import page
// uses the same form). Downloads from
// Mojang (the textures, or only the translated block names) start with fetch and show their progress
// next to their button (polled from /admin/textures/status); when they end, the page content is
// swapped for the updated one without reloading, so nothing the admin ticked or typed is lost.
(() => {
  const mb = n => (n / 1048576).toFixed(1);
  const failed = () => document.body.dataset.msgFailed || '';

  // after a download or a removal only the parts that changed are replaced (status, names, notices,
  // the wizard's next button): the forms the admin was using stay exactly as they were. Nothing
  // happens if the admin has gone to another page meanwhile.
  const swapPage = async params => {
    const url = '/admin/textures' + (params.toString() ? '?' + params : '');
    if (!document.querySelector('[data-tex-part]')) return;
    try {
      const html = await (await fetch(url, { credentials: 'same-origin', cache: 'no-store' })).text();
      if (!document.querySelector('[data-tex-part]')) return;
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const parts = [...doc.querySelectorAll('[data-tex-part]')];
      if (parts.length) {
        for (const part of parts) {
          const here = document.querySelector(`[data-tex-part="${part.dataset.texPart}"]`);
          if (!here) continue;
          here.replaceWith(part);
          window.Kuramatic.localTimes(part);            // dates in the reader's own time zone
        }
        // whatever was downloading has ended: hide its progress and let every button be used again
        document.querySelectorAll('[data-job]').forEach(box => { box.hidden = true; box.dataset.state = 'idle'; });
        buttons(true);
        window.Kuramatic.replaceUrl(url);
        init();
        return;
      }
    } catch (e) { /* said below */ }
    const alerts = document.querySelector('[data-tex-part="alerts"]');
    if (alerts) window.Kuramatic.notice(alerts, failed());
  };

  const buttons = on => document.querySelectorAll('[data-job-form] button[type=submit]').forEach(b => { b.disabled = !on; });

  // one poller for the whole page, stopped when the page is left (or swapped for another language,
  // whose init starts it again)
  let poll = null;
  const stop = () => {
    if (!poll) return;
    poll.stopped = true;
    clearTimeout(poll.timer);
    poll = null;
  };
  document.addEventListener('kuramatic:leave', stop);

  const watch = kind => {
    if (poll && poll.kind === kind) return;           // already watching this one
    stop();
    const parts = () => ({
      box: document.querySelector(`[data-job="${kind}"]`),
      errorBox: document.querySelector(`[data-job-error="${kind}"]`),
    });
    const first = parts();
    if (!first.box) return;
    const me = poll = { kind, timer: 0, stopped: false };
    first.box.hidden = false;
    if (first.errorBox) first.errorBox.hidden = true;
    buttons(false);
    const tick = async () => {
      let res;
      try { res = await (await fetch('/admin/textures/status', { credentials: 'same-origin', cache: 'no-store' })).json(); }
      catch (e) { if (!me.stopped) me.timer = setTimeout(tick, 2000); return; }
      if (me.stopped) return;
      const { box, errorBox } = parts();               // the parts may have been swapped meanwhile
      if (!box) { stop(); return; }
      const job = res.job;
      if (job.state === 'running') {
        const bar = box.querySelector('[data-bar]'), text = box.querySelector('[data-job-text]');
        box.hidden = false;
        const pct = job.total ? Math.min(100, Math.round(job.done / job.total * 100)) : 0;
        bar.style.width = (job.step === 'import' ? 100 : pct) + '%';
        text.textContent = job.step === 'download' ? `${box.dataset.msgDownload} ${job.version} · ${mb(job.done)} / ${mb(job.total)} MB`
          : job.step === 'import' ? box.dataset.msgImport
          : job.step === 'lang' ? `${box.dataset.msgLang} ${job.done} / ${job.total}`
          : box.dataset.msgManifest;
        me.timer = setTimeout(tick, 700);
        return;
      }
      stop();
      if (job.state === 'done') {
        const q = new URLSearchParams({ done: kind === 'names' ? 'names' : 'imported' });
        if (box.dataset.welcome === '1') q.set('welcome', '1');
        swapPage(q);
        return;
      }
      // failed: keep the page as it is (ticked box included) and say why
      box.hidden = true;
      if (errorBox) { errorBox.textContent = res.message || job.error; errorBox.hidden = false; }
      buttons(true);
    };
    tick();
  };

  function init() {
    const form = document.querySelector('[data-jar-form]');
    if (form && !form._bound) {
      form._bound = true;
      const input = form.querySelector('input[type=file]');
      const name = form.querySelector('[data-jar-name]');
      const btn = form.querySelector('button[type=submit]');
      const zone = form.querySelector('[data-jar-zone]');
      const label = btn.textContent;
      input.addEventListener('change', () => { if (input.files[0]) name.textContent = input.files[0].name; });
      form.addEventListener('submit', () => {
        btn.disabled = true;
        btn.textContent = form.dataset.busy;
        zone.classList.add('busy');
      });
      // the upload could not be shown (app.js says so next to the form): usable again
      form.addEventListener('kuramatic:submit-failed', () => {
        btn.disabled = false;
        btn.textContent = label;
        zone.classList.remove('busy');
      });
    }
    // removing textures or names: once confirmed, sent in the background and only the parts that
    // changed are replaced (whatever was ticked or chosen elsewhere on the page stays)
    document.querySelectorAll('[data-part-form]').forEach(f => {
      if (f._bound) return;
      f._bound = true;
      f.addEventListener('submit', async e => {
        if (f.dataset.confirm && !f.dataset.confirmed) return;      // the confirmation dialog goes first
        // handled here: app.js's confirmation and navigation see defaultPrevented and stay out (the
        // flag is cleared afterwards, or the confirmation would be asked a second time)
        e.preventDefault();
        f.querySelector(':scope > [data-notice]')?.remove();
        const btn = f.querySelector('button[type=submit]');
        btn.disabled = true;
        btn.classList.add('is-busy');
        try {
          const res = await fetch(f.action, { method: 'POST', body: new FormData(f), credentials: 'same-origin' });
          if (!res.ok) throw new Error(res.status);
        } catch (err) {
          // never sent again on its own: say so and let the admin try again
          btn.disabled = false;
          btn.classList.remove('is-busy');
          window.Kuramatic.notice(f, failed());
          return;
        } finally { delete f.dataset.confirmed; }
        const q = new URLSearchParams({ done: f.dataset.partForm });
        if (f.querySelector('[name=welcome]')?.value === '1') q.set('welcome', '1');
        swapPage(q);
      });
    });
    // init runs again after a partial swap: each form is bound only once
    document.querySelectorAll('[data-job-form]').forEach(f => {
      if (f._bound) return;
      f._bound = true;
      f.addEventListener('submit', async e => {
        e.preventDefault();
        const kind = f.dataset.jobForm;
        const errorBox = document.querySelector(`[data-job-error="${kind}"]`);
        let res, body = {};
        try {
          res = await fetch(f.action, { method: 'POST', body: new FormData(f), credentials: 'same-origin',
                                        headers: { Accept: 'application/json' } });
          body = await res.json();
        } catch (err) { body = { message: failed() }; res = null; }
        if (!res || !res.ok) {
          if (errorBox) { errorBox.textContent = body.message || body.error || failed(); errorBox.hidden = false; }
          else window.Kuramatic.notice(f, body.message || failed());
          return;
        }
        watch(kind);
      });
    });
    document.querySelectorAll('[data-job]').forEach(box => {
      if (box.dataset.state === 'running' && !box.hidden) watch(box.dataset.job);
    });
  }
  document.addEventListener('kuramatic:live-end', () => init());      // the import form, back when it ends
  window.Kuramatic.onPage(() => init());          // also after the page is swapped (language change)
})();
