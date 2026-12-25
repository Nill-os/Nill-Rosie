const fs = require('fs');
const vm = require('vm');
const path = require('path');
let JSDOM;
try { ({ JSDOM } = require(process.env.ROSIE_JSDOM || 'jsdom')); } catch (e) { console.log(JSON.stringify({ skip: 'jsdom not found' })); process.exit(0); }
const dir = process.argv[2];
const shell = fs.readFileSync(path.join(dir, 'index.html'), 'utf8').replace(/<script[\s\S]*?<\/script>(\s*<!--.*?-->)?/g, '');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const EVIL = '<img src=x onerror="window.pwned=1">';

async function main() {
  const dom = new JSDOM(shell, { url: 'http://127.0.0.1:8765/#/settings', runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const out = {};
  let posts = [];
  w.matchMedia = () => ({ matches: false, addEventListener() {} });
  w.HTMLElement.prototype.scrollIntoView = () => {};
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  let importFails = true;
  const state = { private: true };
  const proposal = { id: 5, kind: 'task', title: 'Renew the card', detail: 'Full detail line', source: 'chat' };
  const today = () => ({ greeting: { date: '2030-01-01', weekday: 'Tuesday', first_name: 'Sam' }, now_next: null, agenda: null, tomorrow_first: null, tasks: null, reminders: [],
    mail: { need_reply: [{ subject: EVIL, sender_name: EVIL, summary: '', link: 'javascript:alert(1)' }] }, approvals: [proposal], queue: null,
    errors: { calendar: 'x', now_next: 'Not signed in.', agenda: 'Not signed in.', tasks: 'This broke.' } });
  w.fetch = async (u, o) => {
    u = String(u);
    const m = ((o && o.method) || 'GET').toUpperCase();
    if (m !== 'GET') posts.push([m, u, o.body ? JSON.parse(o.body) : null]);
    if (u === '/api/today') return reply(200, today());
    if (u === '/api/proposals') return reply(200, { proposals: [proposal] });
    if (u === '/api/proposals/5/approve') { await sleep(60); return reply(200, { ok: true }); }
    if (u === '/api/calls') return reply(200, { up: true, error: '', hours: [9, 21], warning: 'Callers wrote these.', requests: [], messages: [{ id: 'a/b', caller: EVIL, from_owner: false, seconds: 3, text: EVIL, at: '2030-01-01T10:00:00' }] });
    if (u === '/api/calls/in/a%2Fb/transcript') return reply(200, { warning: '', turns: [{ who: 'Them', text: EVIL }] });
    if (u === '/api/jobhunt/import') return importFails ? reply(500, { error: 'Disk is full.' }) : reply(200, { added: 1, merged: 0, skipped: 0, errors: [] });
    if (u.startsWith('/api/jobhunt') && m === 'GET') return reply(200, { statuses: ['lead', 'applying'], followups: [], stats: { open: 1, total: 1, followups_due: 0, by_status: {} },
      jobs: [{ id: 3, company: EVIL, title: 'Analyst', url: 'javascript:alert(1)', status: 'applying', notes: '', fit: null }] });
    if (m !== 'GET') return reply(200, { ok: true });
    return reply(404, { error: 'not stubbed' });
  };
  const ctx = dom.getInternalVMContext();
  const T = (s) => new vm.Script(s, { filename: 'test' }).runInContext(ctx);
  const load = (f) => T(fs.readFileSync(path.join(dir, f), 'utf8'));
  load('app.js');
  load('pages.js');
  if (fs.existsSync(path.join(dir, 'pages_private.js'))) load('pages_private.js'); else state.private = false;
  await sleep(80);
  const view = () => w.document.querySelector('#view');
  const buttons = (text) => Array.from(view().querySelectorAll('button')).filter((b) => b.textContent === text);
  const open = async (name) => { w.location.hash = '#/settings'; await sleep(20); w.location.hash = '#/' + name; await sleep(80); };
  const inspect = () => ({ text: view().textContent, imgs: view().querySelectorAll('img').length, hrefs: Array.from(view().querySelectorAll('a')).map((a) => a.getAttribute('href')), pwned: !!w.pwned });

  await open('today');
  out.today = inspect();
  posts = [];
  const approve = buttons('Approve')[0];
  approve.click(); approve.click();
  await sleep(10);
  w.document.querySelectorAll('#view button').forEach((b) => { if (b.textContent === 'Approve') b.click(); });
  await sleep(150);
  out.approves = posts.filter((p) => p[1] === '/api/proposals/5/approve').length;

  if (state.private) {
    await open('calls');
    const t = buttons('Transcript')[0];
    t.click();
    await sleep(40);
    out.calls = inspect();
    w.localStorage.setItem('rosie.jobhunt.apps', JSON.stringify([{ id: 1, company: 'Acme', position: 'Analyst', status: 'Applied' }]));
    posts = [];
    await open('jobhunt');
    out.importFailed = { flag: w.localStorage.getItem('rosie.jobhunt.imported'), kept: !!w.localStorage.getItem('rosie.jobhunt.apps'), jobs: inspect() };
    importFails = false;
    await open('jobhunt');
    await open('jobhunt');
    out.imports = posts.filter((p) => p[1] === '/api/jobhunt/import').length;
    out.imported = { flag: w.localStorage.getItem('rosie.jobhunt.imported'), kept: !!w.localStorage.getItem('rosie.jobhunt.apps') };
    posts = [];
    buttons('Mark as applied')[0].click();
    await sleep(40);
    buttons('Didn’t go through')[0].click();
    await sleep(40);
    out.patches = posts.filter((p) => p[0] === 'PATCH').map((p) => [p[1], p[2]]);
  }
  out.private = state.private;
  console.log(JSON.stringify(out));
  process.exit(0);
}
main().catch((e) => { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); process.exit(0); });
