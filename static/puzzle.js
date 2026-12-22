'use strict';

const PZ_ALPHA = /^[A-Z]$/;

function pzSudoku(d, status) {
  const sd = d.sudoku, vals = sd.puzzle.slice(), cells = [];
  let sel = -1;
  const grid = h('div', { class: 'pz-grid', role: 'grid', 'aria-label': 'Sudoku' });
  const flash = (cls) => { grid.classList.remove('pz-ok', 'pz-bad'); void grid.offsetWidth; grid.classList.add(cls); };
  const check = () => {
    if (vals.some((v) => !v)) { status.textContent = vals.filter((v) => !v).length + ' cells left.'; status.className = 'muted'; return; }
    const good = vals.every((v, i) => v === sd.solution[i]);
    flash(good ? 'pz-ok' : 'pz-bad');
    status.textContent = good ? 'Solved. Nice work.' : 'Not quite. Something is wrong.';
    status.className = good ? 'pz-msg ok' : 'pz-msg bad';
  };
  const setVal = (i, v) => {
    if (sd.puzzle[i]) return;
    vals[i] = v;
    cells[i].value = v ? String(v) : '';
    check();
  };
  sd.puzzle.forEach((g, i) => {
    const r = Math.floor(i / 9), c = i % 9;
    const cls = 'pz-cell' + (c % 3 === 2 && c < 8 ? ' bx' : '') + (r % 3 === 2 && r < 8 ? ' by' : '');
    if (g) { const e = h('div', { class: cls + ' given', role: 'gridcell' }, String(g)); cells.push(e); grid.append(e); return; }
    const e = h('input', {
      class: cls, type: 'tel', maxlength: 1, pattern: '[1-9]', inputmode: 'none', autocomplete: 'off', 'aria-label': 'Row ' + (r + 1) + ' column ' + (c + 1),
      onfocus: () => { sel = i; },
      oninput: (ev) => { const m = /[1-9]/.exec(ev.target.value); setVal(i, m ? Number(m[0]) : 0); },
    });
    cells.push(e); grid.append(e);
  });
  const pick = (n) => { if (sel >= 0) { setVal(sel, n); cells[sel].focus(); } };
  const picker = h('div', { class: 'pz-pick' },
    [1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => h('button', { type: 'button', class: 'pz-key', onmousedown: (e) => e.preventDefault(), onclick: () => pick(n) }, String(n))),
    h('button', { type: 'button', class: 'pz-key pz-clr', 'aria-label': 'Clear cell', onmousedown: (e) => e.preventDefault(), onclick: () => pick(0) }, '⌫'));
  check();
  return h('div', {}, h('div', { class: 'muted pz-meta' }, [sd.level, sd.givens ? sd.givens + ' given' : ''].filter(Boolean).join(' · ')), grid, picker);
}

function pzCipher(d, status) {
  const cp = d.cipher, dec = {}, inputs = [];
  const words = Array.isArray(cp.words) ? cp.words : [];
  if (!words.length) return h('div', { class: 'card' }, h('div', { class: 'empty' }, 'This cipher (' + (cp.name || cp.kind) + ') can\'t be played on the phone yet. Solve it on the paper.'));
  for (const [k, v] of Object.entries(cp.filled || {})) if (PZ_ALPHA.test(k) && PZ_ALPHA.test(String(v))) dec[k] = String(v);
  const plain = String(cp.plain || '').toUpperCase().replace(/[^A-Z]/g, '');
  const sync = (enc) => { for (const x of inputs) if (x.enc === enc && x.el.value !== (dec[enc] || '')) x.el.value = dec[enc] || ''; };
  const check = () => {
    const flat = words.flat().filter((ch) => PZ_ALPHA.test(ch));
    const got = flat.map((ch) => dec[ch] || '').join('');
    if (got.length < flat.length || flat.some((ch) => !dec[ch])) { status.textContent = flat.filter((ch) => !dec[ch]).length + ' letters left.'; status.className = 'muted'; return false; }
    const good = got === plain;
    status.textContent = good ? 'Solved. Nice work.' : 'Not quite. Something is wrong.';
    status.className = good ? 'pz-msg ok' : 'pz-msg bad';
    return good;
  };
  const board = h('div', { class: 'pz-words' }, words.map((w) => h('div', { class: 'pz-word' }, w.map((ch) => {
    if (!PZ_ALPHA.test(ch)) return h('div', { class: 'pz-lc' }, h('div', { class: 'pz-enc' }, ch), h('div', { class: 'pz-gap' }));
    const el = h('input', {
      class: 'pz-dec', type: 'text', maxlength: 1, autocomplete: 'off', autocapitalize: 'characters', value: dec[ch] || '', 'aria-label': 'Decoded letter for ' + ch,
      oninput: (ev) => {
        const m = /[a-zA-Z]/.exec(ev.target.value);
        if (m) dec[ch] = m[0].toUpperCase(); else delete dec[ch];
        sync(ch); check();
      },
    });
    inputs.push({ enc: ch, el });
    return h('div', { class: 'pz-lc' }, h('div', { class: 'pz-enc' }, ch), el);
  }))));
  const hints = (cp.hints || []).filter((x) => typeof x === 'string');
  const checkBtn = btn('Check', 'sm', () => {
    const good = check();
    board.classList.remove('pz-ok', 'pz-bad'); void board.offsetWidth;
    if (status.className !== 'muted') board.classList.add(good ? 'pz-ok' : 'pz-bad');
  });
  check();
  return h('div', {},
    h('div', { class: 'card pz-how' }, h('b', {}, cp.name || cp.kind), cp.how ? h('div', { class: 'muted', style: 'margin-top:4px' }, cp.how) : null,
      hints.length ? h('ul', { class: 'pz-hints' }, hints.map((x) => h('li', {}, x))) : null),
    board, h('div', { class: 'pz-act' }, checkBtn));
}

VIEWS.puzzle = async (arg) => {
  const day = /^\d{4}-\d\d-\d\d$/.test(arg || '') ? arg : '';
  const back = () => go('#/paper' + (day ? '/' + day : ''));
  setHeader('Puzzles', [btn('Back', 'sm dim', back)]);
  let d;
  try { d = await J('/api/paper/puzzle' + (day ? '?day=' + day : '')); } catch (e) {
    show(h('div', { class: 'card' }, h('div', { class: 'empty' }, 'No puzzles for that day. ' + e.message), btn('Back to the paper', 'sm', back)));
    return;
  }
  const kinds = [['sudoku', 'Sudoku'], ['cipher', 'Cipher']].filter(([k]) => d[k]);
  if (!kinds.length) { show(h('div', { class: 'card' }, h('div', { class: 'empty' }, 'This paper has no puzzles.'), btn('Back to the paper', 'sm', back))); return; }
  let tab = kinds[0][0];
  const body = h('div', {}), status = h('div', { class: 'muted pz-status', 'aria-live': 'polite' });
  const draw = () => {
    seg.replaceChildren(...kinds.map(([k, l]) => h('button', { type: 'button', class: k === tab ? 'on' : '', onclick: () => { tab = k; draw(); } }, l)));
    status.textContent = ''; status.className = 'muted pz-status';
    body.replaceChildren(tab === 'sudoku' ? pzSudoku(d, status) : pzCipher(d, status));
  };
  const seg = h('div', { class: 'seg' });
  show(h('div', { class: 'pz-page' }, h('div', { class: 'pagehead' }, h('h2', {}, 'Puzzles'), h('span', { class: 'muted' }, d.day)), seg, status, body));
  draw();
};
