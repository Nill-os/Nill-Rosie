'use strict';
(() => {
  const P = window.RosiePages = { today: {}, order: ['approvals', 'agenda', 'tasks', 'reminders', 'calls', 'mail', 'jobs', 'shop', 'queue'] };
  let visit = 0, timer = null, poller = null;
  const busy = new Set(), open = new Set();
  const page = () => location.hash.replace(/^#\/?/, '').split('/')[0];
  const fail = (e) => toast(e.message, 1);

  P.enter = (name) => {
    const mine = ++visit;
    let draws = 0;
    clearInterval(timer);
    poller = null;
    const here = () => mine === visit && page() === name;
    return { here, next() { const n = ++draws; return () => n === draws && here(); } };
  };
  P.poll = (view, ms, fn) => {
    poller = () => {
      if (!view.here()) { clearInterval(timer); poller = null; return; }
      if (document.hidden) return;
      const a = document.activeElement;
      if (a && $('#view').contains(a) && a.matches('input, textarea, select')) return;
      fn().catch(() => {});
    };
    timer = setInterval(poller, ms);
  };
  document.addEventListener('visibilitychange', () => { if (!document.hidden && poller) poller(); });

  P.fill = (el, ...nodes) => {
    const a = document.activeElement, key = a && el.contains(a) ? a.dataset.key : '';
    el.replaceChildren(...nodes.flat(Infinity).filter(Boolean));
    if (key) { const again = [...el.querySelectorAll('[data-key]')].find((x) => x.dataset.key === key); if (again) again.focus({ preventScroll: true }); }
  };
  P.act = (key, label, cls, fn) => {
    const same = () => [...document.querySelectorAll('[data-key]')].filter((x) => x.dataset.key === key);
    const b = btn(label, cls, async () => {
      if (busy.has(key)) return;
      busy.add(key);
      for (const x of [b, ...same()]) x.disabled = true;
      try { await fn(); } catch (e) { fail(e); } finally {
        busy.delete(key);
        for (const x of [b, ...same()]) x.disabled = false;
      }
    });
    b.dataset.key = key;
    b.disabled = busy.has(key);
    return b;
  };
  P.reveal = (key, label, draw) => {
    const box = h('div', { class: 'pg-reveal' });
    const b = btn(label, 'sm dim', async () => {
      if (open.has(key)) { open.delete(key); box.replaceChildren(); b.setAttribute('aria-expanded', 'false'); return; }
      open.add(key); b.setAttribute('aria-expanded', 'true');
      await show_();
    });
    const show_ = async () => {
      try { const node = await draw(); if (open.has(key)) P.fill(box, node); } catch (e) { open.delete(key); b.setAttribute('aria-expanded', 'false'); fail(e); }
    };
    b.dataset.key = key;
    b.setAttribute('aria-expanded', String(open.has(key)));
    if (open.has(key)) show_();
    return { button: b, box };
  };
  P.field = (label, control, cls) => h('label', { class: 'pg-field ' + (cls || '') }, h('span', {}, label), control);
  P.seg = (label, options, value, pick) => {
    const box = h('div', { class: 'seg pg-seg', role: 'group', 'aria-label': label });
    const draw = (v) => box.replaceChildren(...options.map(([k, text]) => {
      const b = h('button', { type: 'button', class: k === v ? 'on' : '', 'aria-pressed': String(k === v), onclick: async () => { draw(k); b.focus(); await pick(k); } }, text);
      b.dataset.key = label + ':' + k;
      return b;
    }));
    draw(value);
    return box;
  };
  P.stepper = (label, value, min, max, step, pick) => {
    let v = value;
    const out = h('output', { class: 'pg-num', 'aria-live': 'polite' }, v);
    const move = (dir) => {
      const size = step(dir < 0 ? v - 1 : v);
      v = Math.min(max, Math.max(min, v + dir * size));
      out.textContent = v;
      pick(v);
    };
    const one = (dir, sign, word) => { const b = btn(sign, 'dim pg-step', () => move(dir)); b.setAttribute('aria-label', word + ' ' + label.toLowerCase()); b.dataset.key = label + ':' + sign; return b; };
    return h('div', { class: 'pg-field', role: 'group', 'aria-label': label }, h('span', {}, label), h('div', { class: 'pg-stepper' }, one(-1, '−', 'Lower'), out, one(1, '+', 'Raise')));
  };
  P.safeUrl = (u) => {
    try {
      const x = new URL(String(u));
      return (x.protocol === 'http:' || x.protocol === 'https:') && !x.username && !x.password ? x.href : '';
    } catch (e) { return ''; }
  };
  P.link = (u, label, cls) => { const href = P.safeUrl(u); return href ? h('a', { class: cls || 'chip', href, target: '_blank', rel: 'noopener noreferrer' }, label) : null; };
  P.clock = (t) => {
    const m = /(\d{1,2}):(\d{2})/.exec(t || '');
    return m ? ((+m[1] % 12) || 12) + ':' + m[2] + (+m[1] < 12 ? ' AM' : ' PM') : '';
  };
  P.day = (iso) => {
    const d = new Date(String(iso).slice(0, 10) + 'T12:00:00');
    if (isNaN(d)) return String(iso || '');
    const off = Math.round((d - new Date(todayISO() + 'T12:00:00')) / 86400000);
    return off === 0 ? 'Today' : off === 1 ? 'Tomorrow' : off === -1 ? 'Yesterday' : d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  };
  P.on = (text) => String(text).replace(/^(Today|Tomorrow|Yesterday)/, (w) => w.toLowerCase());
  P.stamp = (iso) => (iso ? P.day(iso) + (String(iso).length > 10 ? ', ' + P.clock(String(iso).slice(11)) : '') : '');
  P.card = (title, more, ...kids) => h('section', { class: 'card' }, h('h3', {}, title, more ? h('a', { href: more[0] }, more[1]) : null), ...kids);
  P.note = (text) => h('div', { class: 'muted pg-note' }, text);
  P.row = (main, sub, ...side) => h('div', { class: 'item pg-row' }, h('div', { class: 'tx' }, main, sub ? h('div', { class: 'muted pg-sub' }, sub) : null), ...side);
  P.list = (rows) => h('div', { class: 'list' }, rows);
  P.chip = (text, tone) => h('span', { class: 'chip ' + (tone || '') }, text);
  P.stat = (value, label) => h('div', { class: 'stat' }, h('div', { class: 'stat-v' }, value), h('div', { class: 'stat-l' }, label));
  P.error = (message, retry) => h('div', { class: 'errorstate', role: 'alert' }, h('div', {}, message), retry ? btn('Try again', 'sm', retry) : null);
  P.head = (title, sub) => h('div', { class: 'pagehead' }, h('h2', {}, title), sub ? h('span', { class: 'muted sub' }, sub) : null);

  P.approval = (p, after) => {
    const kind = p.kind || '';
    const yes = kind === 'event' ? 'Add to calendar' : kind === 'peer_task' ? 'Run it' : kind === 'peer_message' ? 'Send it' : 'Approve';
    const from = p.email ? [p.email.from, p.email.subject].filter(Boolean).join(' · ') : '';
    const key = 'proposal:' + p.id;
    const done = async () => { await after(); refreshSide(); };
    return h('article', { class: 'approve pg-approve' }, h('h3', {}, p.title),
      p.detail ? h('div', { class: 'md' }, p.detail) : null,
      String(p.source || '').startsWith('email:') ? h('div', { class: 'muted pg-sub' }, 'From email' + (from ? ': ' + from : '') + ' ', p.email ? P.link(p.email.link, 'Open the email') : null) : null,
      h('div', { class: 'approve-btns' },
        P.act(key, yes, 'ok', async () => { try { const r = await post(`/api/proposals/${p.id}/approve`); toast((r && r.message) || 'Done'); } finally { await done(); } }),
        P.act(key, kind === 'event' ? 'Skip' : 'Dismiss', 'dim', async () => { await post(`/api/proposals/${p.id}/dismiss`); await done(); })));
  };
  P.pending = async () => ((await J('/api/proposals')).proposals || []);

  const event = (e) => (e.all_day ? 'All day' : P.clock(e.time) + (e.end ? ' to ' + P.clock(e.end) : ''));
  const taskRows = (list) => list.map((t) => h('a', { class: 'item pg-row pg-go', href: '#/tasks' }, h('div', { class: 'tx' }, t.title, t.due ? h('div', { class: 'muted pg-sub' }, 'Due ' + P.on(P.day(t.due))) : null)));

  P.today.approvals = { label: 'approvals', draw: (d, ctx) => {
    const list = ctx.proposals || d.approvals;
    if (!list) return null;
    if (!list.length) return P.card('Waiting for your OK', null, P.note('Nothing is waiting for you.'));
    const box = P.card('Waiting for your OK (' + list.length + ')', ['#/inbox', 'Inbox'], h('div', { class: 'pg-stack' }, list.map((p) => P.approval(p, ctx.again))));
    box.classList.add('wide');
    return box;
  } };
  P.today.agenda = { label: 'your calendar', draw: (d) => {
    if (!d.agenda) return null;
    const t = d.tomorrow_first;
    return P.card('Today’s calendar', ['#/calendar', 'Calendar'],
      d.agenda.length ? P.list(d.agenda.map((e) => P.row(e.title, event(e)))) : P.note('Nothing on the calendar today.'),
      t ? P.note('Tomorrow starts with ' + t.title + (t.all_day ? '' : ' at ' + P.clock(t.time)) + '.') : null);
  } };
  P.today.tasks = { label: 'tasks', draw: (d) => {
    const t = d.tasks;
    if (!t) return null;
    const group = (name, g, cls) => (g.count ? [h('h4', { class: 'pg-h4 ' + cls }, name + ' (' + g.count + ')'), P.list(taskRows(g.rows)),
      g.count > g.rows.length ? P.note('And ' + (g.count - g.rows.length) + ' more.') : null] : []);
    return P.card('Tasks', ['#/tasks', 'All tasks'], group('Overdue', t.overdue, 'pg-bad'), group('Due today', t.today, ''),
      t.overdue.count || t.today.count ? null : P.note('No tasks due today.'));
  } };
  P.today.reminders = { label: 'reminders', draw: (d) => d.reminders && P.card('Reminders', ['#/inbox', 'Inbox'],
    d.reminders.length ? P.list(d.reminders.map((r) => P.row(r.text, P.stamp(r.due)))) : P.note('No reminders in the next 24 hours.')) };
  P.today.mail = { label: 'mail', draw: (d) => d.mail && P.card('Mail that needs a reply', ['#/mail', 'Mail'],
    d.mail.need_reply.length ? P.list(d.mail.need_reply.map((m) => P.row(m.subject || 'No subject', [m.sender_name, m.summary].filter(Boolean).join(' · '), P.link(m.link, 'Open'))))
      : P.note('No mail is waiting for a reply.')) };
  P.today.queue = { label: 'the work queue', draw: (d) => {
    const q = d.queue;
    if (!q) return null;
    const parts = [[q.running, 'running'], [q.needs_approval, 'waiting for your OK'], [q.queued, 'queued'], [q.done_today, 'finished today']].filter(([n]) => n).map(([n, w]) => n + ' ' + w);
    return P.card('Work queue', ['#/queue', 'Open the queue'], h('div', {}, parts.length ? parts.join(', ') + '.' : 'Nothing in the queue.'),
      q.paused_reason ? P.note(q.paused_reason) : null);
  } };

  function nowNext(d, why) {
    if (why) return P.error('Could not load what is next. ' + why);
    const n = d.now_next;
    if (!n) return null;
    const part = (label, e) => h('div', { class: 'pg-now-part' }, h('div', { class: 'muted' }, label), h('div', { class: 'pg-now-title' }, e.title), h('div', {}, event(e)));
    return h('a', { class: 'card pg-now', href: '#/calendar' }, n.current ? part('Now', n.current) : null, n.next ? part('Next', n.next) : null,
      n.current || n.next ? null : h('div', { class: 'pg-now-title' }, 'Nothing else timed on your calendar today.'));
  }
  function greeting(g) {
    const hour = new Date().getHours();
    const hello = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
    const date = new Date((g && g.date ? g.date : todayISO()) + 'T12:00:00').toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });
    return P.head(hello + (g && g.first_name ? ', ' + g.first_name : ''), date);
  }

  VIEWS.today = async () => {
    const view = P.enter('today');
    const body = h('div', { class: 'pg-today' }, h('div', { class: 'loading', role: 'status' }, 'Loading your day…'));
    const load = async () => {
      const fresh = view.next();
      let d, proposals = null;
      try {
        [d, proposals] = await Promise.all([J('/api/today'), P.pending().catch(() => null)]);
      } catch (e) {
        if (fresh() && !body.querySelector('.grid')) P.fill(body, P.error(e.message, () => load()));
        return;
      }
      if (!fresh()) return;
      const errors = d.errors || {};
      const ctx = { proposals, again: load };
      const cards = P.order.map((key) => {
        const s = P.today[key];
        if (!s) return null;
        const why = key === 'agenda' ? errors.agenda || errors.tomorrow_first : errors[key === 'shop' ? s.key : key];
        const card = s.draw(d, ctx);
        if (!why || (key === 'approvals' && proposals)) return card;
        return [P.card(s.label.charAt(0).toUpperCase() + s.label.slice(1), null, P.error('Could not load ' + s.label + '. ' + why)), key === 'agenda' ? card : null];
      });
      await keepScroll(() => P.fill(body, greeting(d.greeting), nowNext(d, errors.now_next), h('div', { class: 'grid' }, cards)));
    };
    setHeader('Today', [btn('Refresh', 'sm dim', () => load())]);
    show(h('div', { class: 'pg' }, body));
    P.poll(view, 60000, load);
    await load();
  };

  const DONE = { done: ['Finished', 'ok'], failed: ['Failed', 'bad'], cancelled: ['Cancelled', ''] };
  const STATE = { running: ['Running', 'ok'], needs_approval: ['Waiting for your OK', 'pill'], queued: ['Queued', ''], ...DONE };

  VIEWS.queue = async () => {
    const view = P.enter('queue');
    const settings = h('div'), lists = h('div', { class: 'pg-stack' });
    let when = 'idle';
    const prompt_ = h('textarea', { rows: 3, maxlength: 4000, required: true, placeholder: 'For example: summarize my notes from this week' });
    const add = P.act('queue:add', 'Add to the queue', '', async () => {
      if (!prompt_.value.trim()) { toast('Say what Rosie should do.', 1); prompt_.focus(); return; }
      await post('/api/workqueue', { prompt: prompt_.value, run_when: when });
      prompt_.value = '';
      toast('Added');
      await load();
    });
    add.type = 'submit';
    const form = h('form', { class: 'card pg-form', onsubmit: (e) => e.preventDefault() }, h('h3', {}, 'Give Rosie a job'),
      P.field('What should Rosie do?', prompt_),
      h('div', { class: 'pg-actions' }, P.seg('When to run', [['idle', 'When I’m away'], ['now', 'Now']], when, (v) => { when = v; }), add));

    const save = async (change) => { try { await post('/api/workqueue/settings', change); } catch (e) { fail(e); } await load(); };
    const drawSettings = (s) => {
      let wait = null;
      P.fill(settings, P.card('Settings', null, h('div', { class: 'pg-actions' },
        h('div', { class: 'pg-field' }, h('span', {}, 'Work queue'), P.seg('Work queue', [[true, 'On'], [false, 'Off']], !!s.workqueue_on, (v) => save({ workqueue_on: v }))),
        P.stepper('Minutes away before jobs start', s.workqueue_idle_min, 1, 240, (v) => (v < 5 ? 1 : 5), (v) => { clearTimeout(wait); wait = setTimeout(() => save({ workqueue_idle_min: v }), 600); }))));
    };

    const job = (j, index, count) => {
      const [word, tone] = STATE[j.status] || [j.status, ''];
      const call = (path, body) => async () => { await post(`/api/workqueue/${j.id}/${path}`, body); await load(); };
      const actions = (j.actions || []).filter((a) => a.outcome || a.state);
      const more = P.reveal('job:' + j.id, 'Details', () => h('div', {},
        h('div', { class: 'md' }, j.prompt),
        j.result ? [h('h4', { class: 'pg-h4' }, 'Result'), h('div', { class: 'md' }, j.result)] : null,
        j.error ? [h('h4', { class: 'pg-h4 pg-bad' }, 'What went wrong'), h('div', { class: 'md' }, j.error)] : null,
        actions.length ? [h('h4', { class: 'pg-h4' }, 'Actions'), actions.map((a) => h('div', { class: 'md' }, String(a.outcome || a.state)))] : null));
      const stop = P.act('job:' + j.id + ':stop', 'Cancel job', 'sm bad', async () => { if (await confirm2('Cancel this job?')) await call('cancel')(); });
      const arrow = (dir, label, off) => { const b = P.act('job:' + j.id + ':' + dir, label, 'sm dim', call('move', { dir })); b.disabled = off; return b; };
      return h('article', { class: 'item pg-card' }, h('div', { class: 'pg-line' }, h('div', { class: 'tx' }, j.title), P.chip(word, tone)),
        h('div', { class: 'muted pg-sub' }, ['Added ' + ago(j.created), j.status === 'queued' ? (j.run_when === 'now' ? 'runs as soon as possible' : 'runs when you are away') : '',
          j.finished ? 'ended ' + ago(j.finished) : '', j.source === 'owner' ? '' : 'added by an agent'].filter(Boolean).join(' · ')),
        h('div', { class: 'pg-actions' }, more.button,
          j.status === 'needs_approval' ? h('a', { class: 'btn sm warn', href: '#/today' }, 'Review on Today') : null,
          j.status === 'queued' ? [arrow('up', 'Move up', index === 0), arrow('down', 'Move down', index === count - 1)] : null,
          ['failed', 'cancelled'].includes(j.status) && !(j.once && j.attempts) ? P.act('job:' + j.id + ':retry', 'Try again', 'sm', call('retry')) : null,
          ['queued', 'running', 'needs_approval'].includes(j.status) ? stop : null),
        more.box);
    };

    const load = async () => {
      const fresh = view.next();
      let d;
      try { d = await J('/api/workqueue'); } catch (e) { if (fresh()) P.fill(lists, P.error(e.message, () => load())); return; }
      if (!fresh()) return;
      const a = document.activeElement;
      if (!settings.firstChild || !settings.contains(a)) drawSettings(d.settings);
      const of = (...s) => d.jobs.filter((j) => s.includes(j.status));
      const group = (title, jobs, side) => (jobs.length ? h('section', { class: 'card' }, h('h3', {}, title + ' (' + jobs.length + ')'),
        h('div', { class: 'list' }, jobs.map((j, i) => job(j, i, jobs.length))), side) : null);
      const clear = P.act('queue:clear', 'Clear finished jobs', 'sm dim', async () => {
        if (!await confirm2('Delete all finished, failed, and cancelled jobs and their results?')) return;
        await post('/api/workqueue/clear');
        await load();
      });
      await keepScroll(() => P.fill(lists,
        d.summary.paused_reason ? h('div', { class: 'pg-banner', role: 'status' }, d.summary.paused_reason) : null,
        group('Running', of('running')), group('Waiting for your OK', of('needs_approval')), group('Queued', of('queued')),
        group('Finished', of('done', 'failed', 'cancelled'), h('div', { class: 'pg-actions' }, clear)),
        d.jobs.length ? null : h('div', { class: 'emptystate' }, 'No jobs yet. Add one and Rosie works on it while you are away.')));
    };
    setHeader('Work queue', [btn('Refresh', 'sm dim', () => load())]);
    show(h('div', { class: 'pg' }, P.head('Work queue', 'Jobs Rosie does for you.'), form, lists, settings));
    P.poll(view, 15000, load);
    await load();
  };

  const RUN = { ok: 'Ran', error: 'Failed', queued: 'Waiting to run', started: 'Running', interrupted: 'Stopped early', expired: 'Missed' };
  const SOURCES = [['any', 'Anything'], ['mail', 'Mail'], ['inbox', 'Inbox'], ['sms', 'Text messages'], ['calendar', 'Calendar'], ['chat', 'Chat']];

  VIEWS.schedules = async () => {
    const view = P.enter('schedules');
    const tasks_ = h('div'), rules = h('div');
    const send = async (url, body) => { const r = await post(url, body); if (r && r.error) throw new Error(r.error); return r; };
    const what = h('textarea', { rows: 2, required: true, placeholder: 'For example: tell me what is due this week' });
    const when = h('input', { required: true, maxlength: 120, placeholder: 'For example: every weekday at 7am' });
    const add = P.act('schedule:add', 'Add schedule', '', async () => {
      if (!what.value.trim() || !when.value.trim()) { toast('Fill in what to do and when.', 1); return; }
      await send('/api/schedules', { prompt: what.value, when: when.value });
      what.value = ''; when.value = '';
      toast('Scheduled');
      await load();
    });
    const msg = h('input', { required: true, maxlength: 300, placeholder: 'For example: tell me the school wrote' });
    const words = h('input', { required: true, maxlength: 300, placeholder: 'school, tuition' });
    const source = h('select', {}, SOURCES.map(([v, t]) => h('option', { value: v }, t)));
    const addRule = P.act('rule:add', 'Add instruction', '', async () => {
      if (!msg.value.trim() || !words.value.trim()) { toast('Fill in the message and the words to watch for.', 1); return; }
      await send('/api/standing', { message: msg.value, keywords: words.value, source: source.value });
      msg.value = ''; words.value = '';
      toast('Added');
      await load();
    });
    add.type = addRule.type = 'submit';
    const form = (title, btn_, ...fields) => h('form', { class: 'card pg-form', onsubmit: (e) => e.preventDefault() }, h('h3', {}, title), fields, h('div', { class: 'pg-actions' }, btn_));

    const load = async () => {
      const fresh = view.next();
      let s, r;
      try { [s, r] = await Promise.all([J('/api/schedules'), J('/api/standing')]); } catch (e) { if (fresh()) P.fill(tasks_, P.error(e.message, () => load())); return; }
      if (!fresh()) return;
      const runs = s.runs || [];
      const rows = (s.schedules || []).map((x) => {
        const last = runs.find((z) => z.schedule_id === x.id), paused = x.status === 'paused';
        const result = last ? (RUN[last.status] || last.status) + ' ' + ago(last.at) + (last.note ? ': ' + last.note : '') : x.last_run ? 'Last ran ' + ago(x.last_run) : 'Not run yet';
        return h('article', { class: 'item pg-card' }, h('div', { class: 'pg-line' }, h('div', { class: 'tx' }, x.prompt), P.chip(paused ? 'Paused' : 'Active', paused ? '' : 'ok')),
          h('div', { class: 'muted pg-sub' }, x.schedule + (paused ? '' : ' · next ' + P.on(P.stamp(x.next_run)))),
          h('div', { class: 'muted pg-sub' }, result),
          h('div', { class: 'pg-actions' },
            P.act('schedule:' + x.id + ':pause', paused ? 'Resume' : 'Pause', 'sm', async () => { await send('/api/schedules/pause', { id: x.id, paused: !paused }); await load(); }),
            P.act('schedule:' + x.id + ':remove', 'Remove', 'sm bad', async () => { if (!await confirm2('Remove this schedule?')) return; await send('/api/schedules/remove', { id: x.id }); await load(); })));
      });
      const list = (r.standing || []).map((x) => h('article', { class: 'item pg-card' }, h('div', { class: 'pg-line' }, h('div', { class: 'tx' }, x.message)),
        h('div', { class: 'muted pg-sub' }, 'When ' + (SOURCES.find(([v]) => v === x.source) || [0, x.source])[1].toLowerCase() + ' mentions ' + x.keywords.join(', ')),
        h('div', { class: 'muted pg-sub' }, x.last_fired ? 'Last fired ' + ago(x.last_fired) : 'Not fired yet'),
        h('div', { class: 'pg-actions' }, P.act('rule:' + x.id + ':remove', 'Remove', 'sm bad', async () => { if (!await confirm2('Remove this instruction?')) return; await send('/api/standing/remove', { id: x.id }); await load(); }))));
      await keepScroll(() => {
        P.fill(tasks_, P.card('Scheduled tasks', null, rows.length ? P.list(rows) : P.note('No schedules yet.')));
        P.fill(rules, P.card('Standing instructions', null, list.length ? P.list(list) : P.note('No standing instructions yet.')));
      });
    };
    setHeader('Schedules', [btn('Refresh', 'sm dim', () => load())]);
    show(h('div', { class: 'pg' }, P.head('Schedules', 'Things Rosie does on a timer, and things she watches for.'),
      h('div', { class: 'grid pg-pairs' }, h('div', { class: 'pg-stack' }, tasks_, form('New schedule', add, P.field('What should Rosie do?', what), P.field('When?', when))),
        h('div', { class: 'pg-stack' }, rules, form('New standing instruction', addRule, P.field('What should Rosie tell you?', msg), P.field('Words to watch for, separated by commas', words), P.field('Where to watch', source))))));
    P.poll(view, 30000, load);
    await load();
  };
})();
