'use strict';
const $ = (s, e = document) => e.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const inr = n => '₹' + Number(n).toLocaleString('en-IN');
const pad = n => String(n).padStart(2, '0');
const fmt = ts => new Date(ts * 1000).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
const ago = s => { s = Math.max(0, Math.round(s)); return s < 60 ? s + ' sec ago' : Math.floor(s / 60) + ' min ago'; };

function defaultSearch() {
  const d = new Date(Date.now() + 15 * 60000); d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
  return { q: '', date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, time: `${pad(d.getHours())}:${pad(d.getMinutes())}`, hours: 2, vehicle: 'car' };
}
const S = { token: localStorage.getItem('yl_token'), phone: localStorage.getItem('yl_phone'),
  search: JSON.parse(sessionStorage.getItem('yl_search') || 'null') || defaultSearch(), timers: [], fetchedAt: Date.now() };
const startISO = () => new Date(`${S.search.date}T${S.search.time}`).toISOString();
const every = (fn, ms) => S.timers.push(setInterval(fn, ms));

async function api(path, o = {}) {
  const r = await fetch('/api' + path, { method: o.method || 'GET',
    headers: { 'Content-Type': 'application/json', ...(S.token ? { Authorization: 'Bearer ' + S.token } : {}) },
    body: o.body ? JSON.stringify(o.body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && S.token) logout(true);
    const e = new Error(j.message || 'Something went wrong. Try again.'); e.code = j.error; e.status = r.status; throw e;
  }
  return j;
}
let toastT;
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 3500); }

/* ---------- auth ---------- */
function authBtn() { $('#authBtn').textContent = S.token ? `+91 ${S.phone.slice(0, 5)}… · Log out` : 'Log in'; }
function logout(silent) { S.token = S.phone = null; localStorage.removeItem('yl_token'); localStorage.removeItem('yl_phone'); authBtn(); if (!silent) toast('Logged out'); }
$('#authBtn').onclick = () => S.token ? (logout(), route()) : openLogin();
function openLogin(then) {
  const m = $('#modal');
  m.innerHTML = `<div class="sheet" role="dialog" aria-modal="true" aria-label="Log in"><h2>Log in with your phone</h2>
    <label>Mobile number<input id="ph" inputmode="numeric" maxlength="10" placeholder="10-digit number"></label>
    <div id="otpBox"></div><button class="btn" id="go">Send OTP</button><button class="btn ghost" id="x">Cancel</button></div>`;
  let sent = false;
  $('#x').onclick = () => m.innerHTML = '';
  $('#ph').focus();
  $('#go').onclick = async () => {
    const phone = $('#ph').value.trim();
    try {
      if (!sent) {
        const r = await api('/auth/request-otp', { method: 'POST', body: { phone } });
        sent = true; $('#go').textContent = 'Verify and log in';
        $('#otpBox').innerHTML = `<label>OTP<input id="otp" inputmode="numeric" maxlength="6" value=""></label><p class="muted small">Demo mode: no SMS is sent. Use OTP <b>${esc(r.demo_otp)}</b>.</p>`;
        $('#otp').focus();
      } else {
        const r = await api('/auth/verify', { method: 'POST', body: { phone, otp: $('#otp').value.trim() } });
        S.token = r.token; S.phone = r.phone; localStorage.setItem('yl_token', r.token); localStorage.setItem('yl_phone', r.phone);
        m.innerHTML = ''; authBtn(); toast('Logged in'); then ? then() : route();
      }
    } catch (e) { toast(e.message); }
  };
}

/* ---------- home ---------- */
function viewHome() {
  const s = S.search;
  $('#app').innerHTML = `<section class="hero"><div class="eyebrow">Bengaluru · live parking</div>
  <h1>Park before you <em>arrive.</em></h1><p>See free bays at the mall in real time, hold one for 10 minutes and drive straight in.</p>
  <div class="stat"><i class="pulse"></i><span id="stat">Checking live availability…</span></div><svg viewBox="0 0 460 300" aria-hidden="true"><g fill="none" stroke="#5eead4" stroke-opacity=".35" stroke-width="3"><path d="M20 40h420M20 150h420M20 260h420"/><path d="M60 40v110M130 40v110M200 40v110M270 40v110M340 40v110M410 40v110M60 150v110M130 150v110M200 150v110M270 150v110M340 150v110M410 150v110"/></g><rect x="206" y="48" width="58" height="94" rx="14" fill="#5eead4"/><rect x="216" y="70" width="38" height="26" rx="6" fill="#0a2a2d"/><g fill="#ffffff1f"><rect x="66" y="158" width="58" height="94" rx="14"/><rect x="346" y="48" width="58" height="94" rx="14"/><rect x="276" y="158" width="58" height="94" rx="14"/></g><circle cx="235" cy="212" r="26" fill="#fff"/><text x="235" y="222" text-anchor="middle" font-size="30" font-weight="800" fill="#0f766e" font-family="sans-serif">P</text></svg></section>
  <form id="f" class="search">
    <label>Mall or area<input name="q" value="${esc(s.q)}" placeholder="Mall or area"></label>
    <div class="row"><label>Date<input type="date" name="date" value="${s.date}" required></label>
    <label>Arrival time<input type="time" name="time" value="${s.time}" required></label></div>
    <div class="row"><label>Duration<select name="hours">${[1, 2, 3, 4, 5, 6, 8, 10].map(h => `<option value="${h}" ${h == s.hours ? 'selected' : ''}>${h} hour${h > 1 ? 's' : ''}</option>`).join('')}</select></label>
    <div class="field"><span>Vehicle</span><div class="chips">${[['car', 'Car'], ['bike', 'Bike'], ['ev', 'EV']].map(([v, l]) => `<label class="chip"><input type="radio" name="vehicle" value="${v}" ${s.vehicle === v ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div></div></div>
    <button class="btn" type="submit">Search parking</button></form>
  <div class="sec"><h2>Malls near you</h2><span class="live"><i class="pulse sm"></i>Live · refreshes every 5 sec</span></div>
  <div id="list"><div class="mall sk"></div><div class="mall sk"></div><div class="mall sk"></div></div>`;
  const f = $('#f');
  const read = () => { const d = Object.fromEntries(new FormData(f)); S.search = { ...d, hours: +d.hours }; sessionStorage.setItem('yl_search', JSON.stringify(S.search)); };
  f.onsubmit = e => { e.preventDefault(); read(); load(); };
  f.onchange = () => { read(); load(); };
  async function load() {
    try {
      const q = new URLSearchParams({ q: S.search.q, start: startISO(), hours: S.search.hours, vehicle: S.search.vehicle });
      const d = await api('/malls?' + q); S.fetchedAt = Date.now(); list(d.malls);
    } catch (e) { $('#list').innerHTML = `<p class="warn">${esc(e.message)}</p>`; }
  }
  function list(ms) {
    const tf = ms.reduce((t, m) => t + m.free, 0);
    $('#stat').innerHTML = ms.length ? `<b>${tf}</b> spots free right now across ${ms.length} mall${ms.length > 1 ? 's' : ''}` : 'No malls match your search';
    $('#list').innerHTML = ms.length ? ms.map(m => `<article class="mall"><div class="mh"><div><h3>${esc(m.name)}</h3>
      <p class="muted">${esc(m.area)} · ${m.distance_km} km away</p></div><span class="badge ${m.status_key}"><i class="dot"></i>${m.status}</span></div>
      <div class="count"><b>${m.free}</b> of ${m.total} free</div>
      <div class="bar" role="img" aria-label="${Math.round((1 - m.pct) * 100)}% full"><i class="${m.status_key}" style="width:${Math.round((1 - m.pct) * 100)}%"></i></div>
      <div class="mf"><span>First hour <b>${inr(m.first_hour_rate)}</b></span><span class="muted">Updated <span class="ago" data-age="${m.age_sec}"></span></span></div>
      ${m.feed_ok ? '' : `<p class="warn">${esc(m.message)}</p>`}
      <a class="btn" href="#/book/${m.slug}">Book a slot</a></article>`).join('')
      : `<p class="muted">No malls match "${esc(S.search.q)}". Try a different area.</p>`;
    tickAgo();
  }
  load(); every(load, 5000);
}
function tickAgo() { document.querySelectorAll('.ago').forEach(el => el.textContent = ago(+el.dataset.age + (Date.now() - S.fetchedAt) / 1000)); }
setInterval(tickAgo, 1000);

/* ---------- booking panel ---------- */
async function viewBook(slug) {
  const st = { level: 0, hold: null, data: null, vno: '' };
  $('#app').innerHTML = `<a class="back" href="#/">← All malls</a><div id="head"></div><div class="bk-layout">
  <section class="card"><h2>Choose a level and slot</h2><div id="tabs" class="tabs"></div>
  <div class="legend"><span><i class="sw free"></i>Free</span><span><i class="sw taken"></i>Taken</span><span><i class="sw sel"></i>Selected</span></div>
  <div id="grid" class="grid"></div></section><aside class="card sticky" id="pay"></aside></div>`;

  async function load() {
    try {
      const q = new URLSearchParams({ start: startISO(), hours: S.search.hours, vehicle: S.search.vehicle });
      const first = !st.data; st.data = await api(`/malls/${slug}/zones?` + q); S.fetchedAt = Date.now();
      drawTop(); if (first) drawPay();
    } catch (e) { toast(e.message); }
  }
  function drawTop() {
    const d = st.data, a = d.availability, z = d.zones[st.level];
    $('#head').innerHTML = `<h1>${esc(a.name)}</h1><p class="muted">${fmt(d.start)} · ${d.hours} hour${d.hours > 1 ? 's' : ''} · ${d.vehicle.toUpperCase()}</p>
      <p><span class="badge ${a.status_key}">${a.status}</span> <b>${a.free}</b> of ${a.total} free · <span class="muted">updated <span class="ago" data-age="${a.age_sec}"></span></span></p>
      ${a.feed_ok ? '' : `<p class="warn">${esc(a.message)}</p>`}`;
    $('#tabs').innerHTML = d.zones.map((zz, i) => `<button class="tab ${i === st.level ? 'on' : ''}" data-i="${i}">${esc(zz.name)}<small>${zz.free_slots} free</small></button>`).join('');
    $('#grid').innerHTML = z.slots.length ? z.slots.map(s => {
      const mine = st.hold && st.hold.slot_id === s.id, cls = mine ? 'sel' : s.state;
      return `<button class="slot ${cls}" data-id="${s.id}" ${cls === 'taken' ? 'disabled' : ''} aria-label="Bay ${s.label} ${cls}">${esc(s.label)}</button>`;
    }).join('') : `<p class="empty">No ${d.vehicle} bays on ${esc(z.name)}. Try another level.</p>`;
    tickAgo();
  }
  function drawPay() {
    const q = st.data.quote, h = st.hold;
    $('#pay').innerHTML = `<h2>Your booking</h2>
      ${h ? `<div class="hold">Slot <b>${esc(h.zone_name)} · ${esc(h.slot_label)}</b> is held for you for <b id="cd">10:00</b></div>`
          : `<p class="muted">Tap a free slot to hold it for 10 minutes.</p>`}
      <label>Vehicle number<input id="vno" value="${esc(st.vno)}" placeholder="KA 01 AB 1234" maxlength="14" autocapitalize="characters" autocomplete="off"></label>
      <div class="bill"><div><span>First hour</span><b>${inr(q.first_hour)}</b></div>
      ${q.extra_hours ? `<div><span>${q.extra_hours} more hour${q.extra_hours > 1 ? 's' : ''} × ${inr(q.extra_rate)}</span><b>${inr(q.extra_hours * q.extra_rate)}</b></div>` : ''}
      <div><span>Booking fee</span><b>${inr(q.fee)}</b></div><div><span>GST (18%)</span><b>${inr(q.gst)}</b></div>
      <div class="tot"><span>Total</span><b>${inr(q.total)}</b></div></div>
      <button class="btn" id="payBtn" ${h ? '' : 'disabled'}>Pay and book · ${inr(q.total)}</button>
      <p class="muted small">Demo payment. No real money is charged.</p>`;
    $('#vno').oninput = e => st.vno = e.target.value;
    $('#payBtn').onclick = async () => {
      if (st.vno.replace(/\W/g, '').length < 4) { $('#vno').focus(); return toast('Enter your vehicle number'); }
      try { await api(`/bookings/${h.id}/pay`, { method: 'POST', body: { vehicle_no: st.vno } }); location.hash = `#/confirm/${h.id}`; }
      catch (e) { toast(e.message); if (e.code === 'hold_expired' || e.code === 'vehicle_busy') { st.hold = null; drawPay(); load(); } }
    };
    countdown();
  }
  let cdTimer;
  function countdown() {
    clearInterval(cdTimer); if (!st.hold) return;
    const t0 = Date.now(), left0 = st.hold.hold_seconds_left;
    const tick = () => {
      const left = left0 - Math.floor((Date.now() - t0) / 1000), el = $('#cd');
      if (left <= 0) { clearInterval(cdTimer); st.hold = null; drawPay(); toast('Your hold ran out. Pick a slot again.'); load(); return; }
      if (el) el.textContent = `${pad(Math.floor(left / 60))}:${pad(left % 60)}`;
    };
    tick(); cdTimer = setInterval(tick, 1000); S.timers.push(cdTimer);
  }
  async function pick(id) {
    if (!S.token) return openLogin(() => pick(id));
    try {
      st.hold = await api('/holds', { method: 'POST', body: { slot_id: id, vehicle: S.search.vehicle, start: startISO(), hours: S.search.hours } });
      drawPay(); await load(); drawTop();
    } catch (e) { toast(e.message); load(); }
  }
  $('#tabs').onclick = e => { const b = e.target.closest('.tab'); if (b) { st.level = +b.dataset.i; drawTop(); } };
  $('#grid').onclick = e => { const b = e.target.closest('.slot'); if (b && !b.disabled) pick(+b.dataset.id); };
  await load(); every(load, 5000);
}

/* ---------- confirmation ---------- */
async function viewConfirm(id) {
  if (!S.token) return openLogin(route);
  try {
    const b = await api('/bookings/' + id), paid = b.status === 'paid';
    $('#app').innerHTML = `<section class="ticket confirm"><div class="tick">${paid ? '✓' : '!'}</div>
      <h1>${paid ? 'Booking confirmed' : 'Payment pending'}</h1><p class="muted">Booking ID</p><div class="code">${esc(b.code)}</div>
      ${paid ? `<img class="qr" src="/api/qr/${encodeURIComponent(b.code)}.svg" alt="QR code for booking ${esc(b.code)}"><p class="muted">Scan this at the gate.</p>` : ''}
      <div class="perf"></div><dl><dt>Mall</dt><dd>${esc(b.mall_name)}</dd><dt>Slot</dt><dd>${esc(b.zone_name)} · ${esc(b.slot_label)}</dd>
      <dt>Vehicle</dt><dd>${esc(b.vehicle_no || '–')}</dd><dt>From</dt><dd>${fmt(b.start_ts)}</dd><dt>Until</dt><dd>${fmt(b.end_ts)}</dd>
      <dt>${paid ? 'Paid' : 'Amount'}</dt><dd>${inr(b.amount)}</dd></dl>
      <a class="btn" href="#/bookings">View my bookings</a></section>`;
  } catch (e) { $('#app').innerHTML = `<p class="warn">${esc(e.message)}</p><a class="btn" href="#/">Back to search</a>`; }
}

/* ---------- my bookings ---------- */
async function viewBookings() {
  if (!S.token) { $('#app').innerHTML = `<h1>My bookings</h1><p class="muted">Log in to see your bookings.</p><button class="btn" id="li">Log in</button>`; $('#li').onclick = () => openLogin(route); return; }
  try {
    const { bookings, server_time } = await api('/me/bookings');
    const card = b => `<a class="card bk" href="#/confirm/${b.id}"><div class="mh"><div><h3>${esc(b.mall_name)}</h3>
      <p class="muted">${esc(b.zone_name)} · ${esc(b.slot_label)} · ${esc(b.vehicle_no || b.vehicle_type)}</p></div>
      <span class="tag ${b.status === 'held' ? 'pend' : b.end_ts < server_time ? 'past' : ''}">${b.status === 'held' ? 'Payment pending' : b.end_ts < server_time ? 'Completed' : 'Upcoming'}</span></div>
      <p>${fmt(b.start_ts)} → ${fmt(b.end_ts)} · <b>${inr(b.amount)}</b> · ${esc(b.code)}</p></a>`;
    const up = bookings.filter(b => b.end_ts >= server_time).reverse(), past = bookings.filter(b => b.end_ts < server_time);
    $('#app').innerHTML = `<h1>My bookings</h1><h2>Upcoming</h2>${up.map(card).join('') || '<p class="muted">Nothing upcoming. <a href="#/">Find parking</a></p>'}
      <h2 style="margin-top:20px">Past</h2>${past.map(card).join('') || '<p class="muted">No past bookings yet.</p>'}`;
  } catch (e) { $('#app').innerHTML = `<p class="warn">${esc(e.message)}</p>`; }
}

/* ---------- router ---------- */
function route() {
  S.timers.forEach(clearInterval); S.timers = []; window.scrollTo(0, 0);
  const [, a, b] = (location.hash || '#/').split('/');
  document.querySelectorAll('nav a[data-r]').forEach(l => l.classList.toggle('on', l.dataset.r === (a === 'bookings' || a === 'confirm' ? 'bookings' : '')));
  ({ book: () => viewBook(b), confirm: () => viewConfirm(b), bookings: viewBookings }[a] || viewHome)();
}
$('#outage').onclick = async () => { const r = await api('/demo/feed/garuda-square/toggle', { method: 'POST' }); toast(r.down ? 'Garuda Square feed is now DOWN' : 'Garuda Square feed is back'); };
api('/config').then(c => { $('#outage').hidden = !c.demo_tools; }).catch(() => {});
addEventListener('hashchange', route); authBtn(); route();
