{
const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
const root = document.body.dataset.root || '';
let G = {};
try { G = JSON.parse($('#glossary').textContent); } catch (e) {}
const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
                set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} } };

// mobile menu
const navBtn = $('#navBtn'), side = $('#side');
navBtn && navBtn.addEventListener('click', () => {
  const open = side.classList.toggle('open');
  navBtn.setAttribute('aria-expanded', open);
  navBtn.querySelector('span').textContent = open ? 'סגירה' : 'תפריט';
});

// term explanations on chips
$$('button[data-term]').forEach(b => b.addEventListener('click', () => {
  const tip = b.closest('.card, .box, .govhead')?.querySelector('.tip');
  const text = G[b.dataset.term];
  if (!tip || !text) return;
  const same = !tip.hidden && tip.dataset.term === b.dataset.term;
  tip.hidden = same;
  tip.dataset.term = b.dataset.term;
  tip.textContent = '';
  const s = document.createElement('b'); s.textContent = b.dataset.term + ': ';
  tip.append(s, text);
}));

// source tabs on the daily page
$$('.seg button').forEach(b => b.addEventListener('click', () => {
  $$('.seg button').forEach(x => x.setAttribute('aria-selected', x === b));
  $$('section[data-src]').forEach(s => s.hidden = !(b.dataset.src === 'all' || s.dataset.src === b.dataset.src));
}));

// filter by stage / topic from the sidebar (#f=stage|topic)
function applyFilter() {
  const m = decodeURIComponent(location.hash).match(/^#f=([^|]+)(?:\|(.+))?$/);
  const note = $('#filterNote');
  const items = $$('.card[data-group], .box[data-group]');
  if (!items.length && !note) return;
  items.forEach(el => {
    el.hidden = !!m && (el.dataset.group !== m[1] || (m[2] && el.classList.contains('card') && el.dataset.topic !== m[2]));
  });
  if (note) {
    note.hidden = !m;
    if (m) note.querySelector('span').textContent = 'מוצג: ' + m[1] + (m[2] ? ' · ' + m[2] : '');
  }
  if (m && side) { side.classList.remove('open'); }
}
addEventListener('hashchange', applyFilter); applyFilter();
const clear = $('#filterNote a');
clear && clear.addEventListener('click', e => { e.preventDefault(); history.replaceState(null, '', location.pathname); applyFilter(); });

// bill page tabs
const tabs = $$('.tabs button');
function showTab(id) { tabs.forEach(t => t.setAttribute('aria-selected', t.dataset.tab === id)); $$('.tabp').forEach(p => p.hidden = p.id !== id); }
if (tabs.length) { tabs.forEach(t => t.addEventListener('click', () => showTab(t.dataset.tab))); showTab(tabs[0].dataset.tab); }

// active bills: topic filter
const sel = $('#topicSel');
sel && sel.addEventListener('change', () => $$('.agrp .rowlink').forEach(a => a.hidden = !!sel.value && a.dataset.topic !== sel.value));

// active bills: open and scroll to the group named in the address (#committee, #first...)
const grp = location.hash && document.getElementById(location.hash.slice(1));
if (grp && grp.tagName === 'DETAILS') { grp.open = true; grp.scrollIntoView(); }

// main page: say when the latest brief is not from today (Israel time)
const stale = $('#stale');
if (stale) {
  let today = '';
  try { today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Jerusalem' }).format(new Date()); } catch (e) {}
  if (today && today > stale.dataset.day) {
    stale.textContent = 'מוצגת הסקירה האחרונה, מ' + stale.dataset.heb + '. מאז לא נרשמה פעילות חדשה במאגרי הכנסת (בדיקה אחרונה: ' + document.body.dataset.built + ').';
    stale.hidden = false;
  }
}

// search
const norm = s => (s || '').replace(/[״"׳']/g, '').replace(/[-–־]/g, ' ').replace(/\s+/g, ' ').trim();
let INDEX = null;
const q = $('#q'), res = $('#results');
async function loadIndex() {
  if (INDEX) return INDEX;
  try { INDEX = (await (await fetch(root + 'search.json')).json()).map(x => ({ ...x, k: norm(x.n + ' ' + (x.p || '') + ' ' + (x.m || '')) })); }
  catch (e) { INDEX = []; }
  return INDEX;
}
q && q.addEventListener('input', async () => {
  const words = norm(q.value).split(' ').filter(Boolean);
  if (!words.length) { res.hidden = true; return; }
  const idx = await loadIndex();
  const hits = idx.filter(x => words.every(w => x.k.includes(w))).sort((a, b) => (b.l || 0) - (a.l || 0));
  res.replaceChildren();
  const head = document.createElement('div'); head.className = 'mut sm'; head.style.padding = '6px 10px';
  head.textContent = hits.length ? hits.length + ' הצעות מתאימות' : 'לא נמצאו הצעות. נסו מילה כללית יותר.';
  res.append(head);
  hits.slice(0, 8).forEach(x => {
    const a = document.createElement('a'); a.href = root + 'bill/' + x.i + '.html'; a.textContent = x.n;
    const small = document.createElement('small'); small.textContent = [x.p ? 'פ/' + x.p : '', x.m, x.s].filter(Boolean).join(' · ');
    a.append(small); res.append(a);
  });
  res.hidden = false;
});
document.addEventListener('click', e => { if (res && !e.target.closest('.search')) res.hidden = true; });
q && q.addEventListener('keydown', e => { if (e.key === 'Escape') { res.hidden = true; q.blur(); } });

// welcome dialog
const dlg = $('#welcome');
if (dlg) {
  const steps = $$('.wstep', dlg), dots = $('.dots', dlg), next = $('#wNext'), back = $('#wBack');
  let i = 0;
  steps.forEach(() => dots.append(document.createElement('i')));
  const show = () => {
    steps.forEach((s, n) => s.hidden = n !== i);
    $$('i', dots).forEach((d, n) => d.classList.toggle('on', n === i));
    back.hidden = i === 0; next.textContent = i === steps.length - 1 ? 'לסקירה' : 'הבא';
  };
  next.addEventListener('click', () => { if (i < steps.length - 1) { i++; show(); } else dlg.close(); });
  back.addEventListener('click', () => { if (i > 0) { i--; show(); } });
  dlg.addEventListener('close', () => store.set('welcomed', '1'));
  const open = () => { i = 0; show(); dlg.showModal(); };
  $$('[data-how]').forEach(b => b.addEventListener('click', () => { side && side.classList.remove('open'); open(); }));
  if (!store.get('welcomed')) open();
}
}
