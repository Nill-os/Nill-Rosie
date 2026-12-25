const fs = require('fs');
const vm = require('vm');
const path = require('path');
let JSDOM;
try { ({ JSDOM } = require(process.env.ROSIE_JSDOM || 'jsdom')); } catch (e) { console.log(JSON.stringify({ skip: 'jsdom not found' })); process.exit(0); }
const dir = process.argv[2];
const shell = fs.readFileSync(path.join(dir, 'index.html'), 'utf8').replace(/<script[^>]*><\/script>/g, '');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const dom = new JSDOM(shell, { url: 'http://127.0.0.1:8765/#/settings', runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const out = { posts: [] };
  w.matchMedia = () => ({ matches: false, addEventListener() {} });
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  const clash = { error: 'Not added. That time overlaps: Math class (14:00 to 15:00).', conflicts: [{ title: 'Math class' }] };
  w.fetch = async (u, o) => {
    const m = ((o && o.method) || 'GET').toUpperCase();
    if (String(u).includes('/api/calendar?')) return reply(200, { days: [], write_target: 'primary' });
    if (String(u) === '/api/calendar/event') {
      const body = JSON.parse(o.body); out.posts.push(body);
      return body.double_book ? reply(200, { status: 'done', calendar: 'primary' }) : reply(409, clash);
    }
    if (String(u) === '/api/offline') throw new TypeError('fetch failed');
    if (m !== 'GET') return reply(500, { error: 'Something went wrong while saving.' });
    return reply(404, { error: 'not stubbed' });
  };
  const ctx = dom.getInternalVMContext();
  const T = (s) => new vm.Script(s, { filename: 'test' }).runInContext(ctx);
  T(fs.readFileSync(path.join(dir, 'app.js'), 'utf8'));
  await sleep(80);
  const toasts = () => Array.from(w.document.querySelectorAll('#toast > div')).map((d) => d.textContent);
  const clear = () => { w.document.querySelector('#toast').textContent = ''; };
  const fire = async (expr) => {
    clear();
    const er = await T(expr + '.then(() => null, (e) => e)');
    const ev = new w.Event('unhandledrejection', { cancelable: true });
    ev.reason = er;
    w.dispatchEvent(ev);
    w.dispatchEvent(ev);
    return toasts();
  };
  out.del = await fire("del('/api/tasks/1')");
  out.offline = await fire("J('/api/offline')");
  clear();
  const other = new w.Event('unhandledrejection', { cancelable: true });
  other.reason = new Error('a bug in the page');
  w.dispatchEvent(other);
  out.other = toasts();
  const submit = async (answer) => {
    clear(); out.posts.length = 0;
    await T('VIEWS.calendar()');
    w.document.querySelector('#view form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
    await sleep(40);
    const box = w.document.querySelector('.modalbg');
    const seen = { modal: box ? box.textContent : null, firstToasts: toasts() };
    if (box) Array.from(box.querySelectorAll('button')).find((b) => b.textContent === answer).click();
    await sleep(60);
    return { ...seen, posts: out.posts.map((p) => p.double_book), toasts: toasts() };
  };
  out.cancel = await submit('Cancel');
  out.anyway = await submit('Add anyway');
  console.log(JSON.stringify(out));
  process.exit(0);
}
main().catch((e) => { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); process.exit(0); });
