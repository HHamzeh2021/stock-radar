{
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = {
  get(k, d) { try { const v = localStorage.getItem('radar.' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('radar.' + k, JSON.stringify(v)); } catch {} }
};

const st = Object.assign({view: 'on_sale', region: 'all', sector: '', q: '', sort: 'auto'}, store.get('state', {}));
const watch = new Set(store.get('watch', []));
let DATA = null, BY = new Map();

const LEDE = {
  on_sale: 'Strong businesses the market currently dislikes: high quality, heavy selling or pessimism, and no obvious value-trap signs.',
  inflection: 'Businesses that look like they are speeding up: revenue growth accelerating and analysts raising their numbers, often before the price reflects it.',
  all: 'Every stock in the scan, ranked by all three scores together.',
  watch: 'Stocks you starred. Tap the star on any card to add it here.'
};

// ---------- formatting
const pct = (v, sign) => v == null ? '–' : (sign && v > 0 ? '+' : '') + (v * 100).toFixed(Math.abs(v) < 0.1 ? 1 : 0) + '%';
const x = v => v == null ? '–' : (v / 100).toFixed(2) + 'x';
const n1 = v => v == null ? '–' : (+v).toFixed(1);
function money(p, cur) {
  if (p == null) return '–';
  if (cur === 'GBp' || cur === 'GBX') return p.toLocaleString(undefined, {maximumFractionDigits: 0}) + 'p';
  try { return new Intl.NumberFormat(undefined, {style: 'currency', currency: cur || 'USD', maximumFractionDigits: p < 10 ? 2 : p < 1000 ? 1 : 0}).format(p); }
  catch { return p.toFixed(2) + ' ' + (cur || ''); }
}
function cap(v, cur) {
  if (!v) return '';
  const c = cur === 'GBp' ? 'GBP' : cur;
  const scaled = cur === 'GBp' ? v / 100 : v;
  try { return new Intl.NumberFormat(undefined, {style: 'currency', currency: c || 'USD', notation: 'compact', maximumFractionDigits: 1}).format(scaled); }
  catch { return (scaled / 1e9).toFixed(1) + 'B'; }
}
const ago = iso => {
  const d = new Date(iso); if (isNaN(d)) return '';
  const h = (Date.now() - d) / 36e5;
  const when = d.toLocaleString(undefined, {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
  return h > 72 ? `${when} — over 3 days old` : when;
};

// ---------- small pictures
function spark(vals, cls, h = 46) {
  if (!vals || vals.length < 2) return '';
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1, n = vals.length - 1;
  const pts = vals.map((v, i) => `${(i / n * 100).toFixed(2)},${(h - 4 - (v - lo) / span * (h - 8)).toFixed(2)}`);
  const up = vals[n] >= vals[0];
  const col = up ? 'var(--infl)' : 'var(--fear)';
  return `<svg class="${cls}" viewBox="0 0 100 ${h}" preserveAspectRatio="none" role="img" aria-label="Price over the last year, ${up ? 'up' : 'down'} ${Math.abs((vals[n] / vals[0] - 1) * 100).toFixed(0)}%">
    <polygon points="0,${h} ${pts.join(' ')} 100,${h}" fill="${col}" opacity=".1"/>
    <polyline points="${pts.join(' ')}" fill="none" stroke="${col}" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>`;
}
const meter = (label, v, col) => `<div class="meter"><span>${label}</span><div class="bar"><i style="width:${v ?? 0}%;background:${col}"></i></div><b>${v ?? '–'}</b></div>`;

// ---------- list
function filtered() {
  if (!DATA) return [];
  const q = st.q.trim().toLowerCase();
  let rows = DATA.stocks.filter(s => {
    if (st.view === 'watch' ? !watch.has(s.t) : st.view !== 'all' && !s.flags.includes(st.view)) return false;
    if (st.region !== 'all' && s.r !== st.region) return false;
    if (st.sector && s.s !== st.sector) return false;
    if (q && !(s.t.toLowerCase().includes(q) || (s.n || '').toLowerCase().includes(q))) return false;
    return true;
  });
  const key = {
    auto: s => st.view === 'on_sale' ? (s.q + s.f) : st.view === 'inflection' ? s.i * 2 + s.q * .3 : (s.q + s.f + s.i),
    q: s => s.q, f: s => s.f, i: s => s.i, dd: s => -(s.k.dd ?? 0), new: s => s.new.length * 1000 + (s.q + s.f + s.i)
  }[st.sort];
  if (st.sort === 'n') rows.sort((a, b) => (a.n || '').localeCompare(b.n || ''));
  else rows.sort((a, b) => (key(b) ?? -1) - (key(a) ?? -1));
  return rows;
}

function card(s) {
  const showWhy = st.view === 'inflection' ? [['i', s.why.i]] : st.view === 'on_sale' ? [['f', s.why.f], ['q', s.why.q]] : [['q', s.why.q], ['f', s.why.f], ['i', s.why.i]];
  const col = {q: 'var(--q)', f: 'var(--fear)', i: 'var(--infl)'};
  const why = showWhy.flatMap(([k, arr]) => (arr || []).slice(0, st.view === 'all' || st.view === 'watch' ? 1 : 2).map(t => `<li style="--c:${col[k]}">${esc(t)}</li>`)).join('');
  const tags = [
    s.flags.includes('on_sale') ? '<span class="tag sale">On sale</span>' : '',
    s.flags.includes('inflection') ? '<span class="tag inf">Inflecting</span>' : '',
    s.new.length ? '<span class="tag new">New</span>' : '',
  ].join('');
  return `<article class="card" tabindex="0" data-t="${esc(s.t)}" aria-label="${esc(s.n)} details">
    <div class="c-head">
      <div><h2 class="c-name">${esc(s.n)}</h2><div class="c-meta">${esc(s.t)} · ${esc(s.s || '')}</div></div>
      <div class="c-px">${esc(money(s.p, s.cur))}<small>${esc(pct(s.k.dd))} from high</small></div>
      <button class="star" data-star="${esc(s.t)}" aria-pressed="${watch.has(s.t)}" aria-label="Watch ${esc(s.n)}">${watch.has(s.t) ? '★' : '☆'}</button>
    </div>
    ${tags ? `<div class="tags">${tags}</div>` : ''}
    ${spark(s.sp, 'spark')}
    <div class="meters">${meter('Quality', s.q, 'var(--q)')}${meter('Fear', s.f, 'var(--fear)')}${meter('Inflection', s.i, 'var(--infl)')}</div>
    ${why ? `<ul class="why">${why}</ul>` : ''}
    ${s.warn.length ? `<p class="warn">⚠ ${esc(s.warn[0])}</p>` : ''}
  </article>`;
}

function render() {
  $$('.tabs button').forEach(b => b.setAttribute('aria-selected', b.dataset.view === st.view));
  $$('.seg button').forEach(b => b.setAttribute('aria-pressed', b.dataset.region === st.region));
  $('#q').value = st.q; $('#sort').value = st.sort;
  $('#lede').textContent = LEDE[st.view];
  store.set('state', st);

  if (!DATA) {
    $('#list').innerHTML = `<div class="empty"><b>No scan yet</b>The first scan runs on GitHub and takes about 20–40 minutes. Open the repository's Actions tab to see its progress, then tap Reload.</div>`;
    return;
  }
  const all = DATA.stocks;
  $('#c-on_sale').textContent = all.filter(s => s.flags.includes('on_sale')).length;
  $('#c-inflection').textContent = all.filter(s => s.flags.includes('inflection')).length;
  $('#c-all').textContent = all.length;
  $('#c-watch').textContent = watch.size || '';
  const rows = filtered();
  $('#list').innerHTML = rows.length ? rows.map(card).join('') :
    `<div class="empty"><b>${st.view === 'watch' ? 'Your watchlist is empty' : 'Nothing matches'}</b>${st.view === 'watch' ? 'Tap ☆ on any stock to keep an eye on it.' : 'Try another region or sector, or clear the search.'}</div>`;
}

// ---------- detail
function detail(t) {
  const s = BY.get(t); if (!s) return;
  const k = s.k;
  $('#d-title').textContent = s.n;
  $('#d-sub').textContent = [s.t, s.ind || s.s, s.c, cap(s.mc, s.cur)].filter(Boolean).join(' · ');
  const rows = arr => `<table class="k"><tbody>${arr.filter(r => r[1] !== '–').map(([a, b]) => `<tr><td>${esc(a)}</td><td>${esc(b)}</td></tr>`).join('')}</tbody></table>`;
  const list = (arr, c) => arr && arr.length ? `<ul class="why">${arr.map(w => `<li style="--c:${c}">${esc(w)}</li>`).join('')}</ul>` : '';
  const since = Object.entries(s.since || {}).map(([f, d]) => `${f === 'on_sale' ? 'On sale' : 'Inflecting'} since ${d}`).join(' · ');
  $('#d-body').innerHTML = `
    <div class="d-big">
      <div><span>Quality</span><b style="color:var(--q)">${s.q ?? '–'}</b></div>
      <div><span>Moat</span><b style="color:var(--q)">${s.m ?? '–'}</b></div>
      <div><span>Fear</span><b style="color:var(--fear)">${s.f ?? '–'}</b></div>
      <div><span>Inflection</span><b style="color:var(--infl)">${s.i ?? '–'}</b></div>
    </div>
    ${since ? `<p class="sub">${esc(since)}</p>` : ''}
    ${s.warn.length ? `<p class="warn">⚠ ${s.warn.map(esc).join(' · ')}</p>` : ''}
    ${spark(s.sp, 'big-spark', 110)}
    <p class="sub">Weekly price, last 12 months · ${esc(money(s.p, s.cur))}</p>
    <h3><i class="dot q"></i>Business quality and moat</h3>
    ${list(s.why.q, 'var(--q)')}
    ${rows([
      ['Return on equity', pct(k.roe)], ['Operating margin', pct(k.opm)], ['Gross margin', pct(k.gm)],
      ['Gross margin by year', s.gmh ? s.gmh.map(v => (v * 100).toFixed(0) + '%').join(' → ') : '–'],
      ['Free cash flow margin', pct(k.fcf_m)], ['Debt / equity', x(k.de)],
      ['Revenue growth per year (multi-year)', pct(k.rev_cagr, true)],
    ])}
    <h3><i class="dot f"></i>Sentiment and price</h3>
    ${list(s.why.f, 'var(--fear)')}
    ${rows([
      ['From 52-week high', pct(k.dd, true)], ['12-month return', pct(k.r12, true)], ['Vs 200-day average', pct(k.ma200, true)],
      ['RSI (14 days)', k.rsi == null ? '–' : k.rsi.toFixed(0)], ['Forward P/E', n1(k.fpe)],
      ['Analyst target vs price', pct(k.upside, true)], ['Analyst rating (1 buy – 5 sell)', n1(k.rec)],
      ['Analysts covering', k.n_an ? String(k.n_an) : '–'],
      ['Downgrades / upgrades, 90 days', k.downs == null ? '–' : `${k.downs} / ${k.ups}`],
      ['Short interest', pct(k.short)],
    ])}
    <h3><i class="dot i"></i>Is the business accelerating?</h3>
    ${list(s.why.i, 'var(--infl)')}
    ${rows([
      ['Revenue growth, previous → latest', k.g_now == null ? '–' : `${pct(k.g_prev)} → ${pct(k.g_now)}`],
      ['EPS estimate change, 90 days', pct(k.rev90, true)], ['Estimate raises / cuts, 30 days', k.rev_up == null ? '–' : `${k.rev_up} / ${k.rev_dn}`],
      ['Next-year EPS growth expected', pct(k.fwd_g, true)], ['Operating margin vs last year', k.m_exp == null ? '–' : (k.m_exp * 100 > 0 ? '+' : '') + (k.m_exp * 100).toFixed(1) + ' pts'],
      ['Earnings growth (latest quarter)', pct(k.earn_g, true)],
    ])}
    <div class="links">
      <a href="https://finance.yahoo.com/quote/${encodeURIComponent(s.t)}" target="_blank" rel="noopener">Yahoo Finance</a>
      <a href="https://www.google.com/search?q=${encodeURIComponent((s.n || s.t) + ' stock news')}" target="_blank" rel="noopener">Latest news</a>
      <button class="ghost" data-star="${esc(s.t)}" aria-pressed="${watch.has(s.t)}">${watch.has(s.t) ? '★ Watching' : '☆ Watch'}</button>
    </div>
    <p class="fine">Data coverage ${Math.round((s.cov || 0) * 100)}%. Missing figures are left out of the score rather than guessed.</p>`;
  const dlg = $('#sheet');
  if (!dlg.open) dlg.showModal();
  $('#d-close').focus();
}

function toggleWatch(t) {
  watch.has(t) ? watch.delete(t) : watch.add(t);
  store.set('watch', [...watch]);
  render();
  if ($('#sheet').open) detail(t);
}

// ---------- data
async function load() {
  $('#stamp').textContent = 'Loading scan…';
  try {
    const r = await fetch('data/data.json', {cache: 'no-cache'});
    if (!r.ok) throw new Error(r.status);
    DATA = await r.json();
    BY = new Map(DATA.stocks.map(s => [s.t, s]));
    const sectors = [...new Set(DATA.stocks.map(s => s.s).filter(Boolean))].sort();
    $('#sector').innerHTML = '<option value="">All sectors</option>' + sectors.map(s => `<option>${esc(s)}</option>`).join('');
    if (!sectors.includes(st.sector)) st.sector = '';
    $('#sector').value = st.sector;
    $('#stamp').textContent = `${DATA.stocks.length} stocks · scanned ${ago(DATA.generated)}`;
    $('#demo').hidden = !DATA.demo;
    const th = DATA.thresholds || {};
    if (th.on_sale) $('#t-sale').textContent = `${th.on_sale[0]} and fear of at least ${th.on_sale[1]}`;
    if (th.inflection) $('#t-inf').textContent = `${th.inflection[0]}, on a business with quality of at least ${th.inflection[1]}`;
  } catch {
    $('#stamp').textContent = navigator.onLine ? 'No scan data yet' : 'Offline — no saved scan';
  }
  render();
}

// ---------- events
$('.tabs').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { st.view = b.dataset.view; render(); } });
$('.seg').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { st.region = b.dataset.region; render(); } });
$('#q').addEventListener('input', e => { st.q = e.target.value; render(); });
$('#sector').addEventListener('change', e => { st.sector = e.target.value; render(); });
$('#sort').addEventListener('change', e => { st.sort = e.target.value; render(); });
$('#filters').addEventListener('submit', e => e.preventDefault());
$('#refresh').addEventListener('click', load);
document.addEventListener('click', e => {
  const star = e.target.closest('[data-star]');
  if (star) { e.stopPropagation(); toggleWatch(star.dataset.star); return; }
  const c = e.target.closest('.card');
  if (c) detail(c.dataset.t);
});
$('#list').addEventListener('keydown', e => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('card')) { e.preventDefault(); detail(e.target.dataset.t); }
});
$('#d-close').addEventListener('click', () => $('#sheet').close());
$('#sheet').addEventListener('click', e => { if (e.target === e.currentTarget) e.currentTarget.close(); });

// ---------- install + offline
let deferred = null;
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferred = e; $('#install').hidden = false; });
$('#install').addEventListener('click', async () => { if (!deferred) return; deferred.prompt(); await deferred.userChoice; deferred = null; $('#install').hidden = true; });
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});

load();
}
