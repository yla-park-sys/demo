'use strict';
const $ = (s, e = document) => e.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const inr = n => '₹' + Number(n).toLocaleString('en-IN');
const pad = n => String(n).padStart(2, '0');
const fmt = ts => new Date(ts * 1000).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
const ago = s => { s = Math.max(0, Math.round(s)); return s < 60 ? s + ' sec ago' : Math.floor(s / 60) + ' min ago'; };
const plateKey = p => String(p || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
const initial = n => (Array.from(String(n || '').trim())[0] || '?').toUpperCase();
const firstName = n => String(n || '').trim().split(' ')[0];
const VNAME = { car: 'Car', bike: 'Bike', ev: 'EV' };
const lvClass = l => 'lv-' + String(l).toLowerCase().replace(/\s+/g, '');

function defaultSearch() {
  const d = new Date(Date.now() + 15 * 60000); d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
  return { q: '', date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, time: `${pad(d.getHours())}:${pad(d.getMinutes())}`, hours: 2, vehicle: 'car' };
}
const S = {
  token: localStorage.getItem('yl_token'), user: JSON.parse(localStorage.getItem('yl_user') || 'null'),
  search: JSON.parse(sessionStorage.getItem('yl_search') || 'null') || defaultSearch(), timers: [], fetchedAt: Date.now(),
  vehicles: [], waitlist: [], notifs: [], malls: [], loc: null, view: sessionStorage.getItem('yl_view') || 'list',
};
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
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 3800); }

/* ---------- modal helpers ---------- */
function sheet(html) { const m = $('#modal'); m.onclick = null; m.innerHTML = `<div class="sheet" role="dialog" aria-modal="true">${html}</div>`; return m; }
function closeModal() { $('#modal').onclick = null; $('#modal').innerHTML = ''; }
$('#modal').addEventListener('mousedown', e => { if (e.target.id === 'modal') closeModal(); });
addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });

/* ---------- account / session ---------- */
function setUser(u) { S.profile = u; S.user = { phone: u.phone, name: u.name || null, email: u.email || null }; localStorage.setItem('yl_user', JSON.stringify(S.user)); authBtn(); }
function authBtn() {
  const b = $('#authBtn'), name = S.user && S.user.name;
  $('#bell').hidden = !S.token;
  if (!S.token) { b.className = 'pill'; b.textContent = 'Log in'; b.removeAttribute('aria-label'); return; }
  b.className = 'pill acct-pill';
  b.innerHTML = name ? `<span class="avatar">${esc(initial(name))}</span><span class="nm">${esc(firstName(name))}</span>`
                     : `<span class="avatar">+</span><span class="nm">Add your name</span>`;
  b.setAttribute('aria-label', name ? `Your account, ${name}` : 'Add your name');
}
function logout(silent) {
  S.token = S.user = null; S.vehicles = []; S.waitlist = []; S.notifs = []; lastUnread = 0; clearInterval(notifT);
  ['yl_token', 'yl_user', 'yl_phone'].forEach(k => localStorage.removeItem(k));
  authBtn(); setBadge(0); if (!silent) toast('Logged out');
}
$('#authBtn').onclick = () => !S.token ? openLogin() : (S.user && S.user.name ? openAccount() : openProfile({ first: true }));
$('#bell').onclick = () => openAlerts();

async function loadVehicles() { try { S.vehicles = (await api('/me/vehicles')).vehicles; } catch (e) { /* keep the old list */ } }
async function loadWaits() { try { S.waitlist = (await api('/me/waitlist')).waitlist; } catch (e) { /* keep the old list */ } }
function afterAuth() { loadVehicles(); loadWaits(); startNotifs(); }

function openLogin(then) {
  const m = sheet(`<h2>Log in with your phone</h2>
    <label>Mobile number<input id="ph" inputmode="numeric" maxlength="10" placeholder="10-digit number" autocomplete="tel-national"></label>
    <div id="otpBox"></div><button class="btn" id="go">Send OTP</button><button class="btn ghost" id="x">Cancel</button>`);
  let sent = false;
  $('#x').onclick = closeModal;
  $('#ph').focus();
  $('#go').onclick = async () => {
    const phone = $('#ph').value.trim();
    try {
      if (!sent) {
        const r = await api('/auth/request-otp', { method: 'POST', body: { phone } });
        sent = true; $('#go').textContent = 'Verify and log in';
        $('#otpBox').innerHTML = `<label>OTP<input id="otp" inputmode="numeric" maxlength="6" value="" autocomplete="one-time-code"></label><p class="muted small">Demo mode: no SMS is sent. Use OTP <b>${esc(r.demo_otp)}</b>.</p>`;
        $('#otp').focus();
      } else {
        const r = await api('/auth/verify', { method: 'POST', body: { phone, otp: $('#otp').value.trim() } });
        S.token = r.token; localStorage.setItem('yl_token', r.token); setUser(r); afterAuth();
        closeModal();
        if (!r.profile_complete) { openProfile({ first: true, then }); return; }   // new here: ask for their details first
        toast(`Welcome back, ${firstName(r.name)}`); then ? then() : route();
      }
    } catch (e) { toast(e.message); }
  };
  return m;
}

const MORE = {
  dl: p => `<details class="more" ${p.dl_masked ? 'open' : ''}><summary><span class="ic">🪪</span><span>Driving licence <em>optional</em></span></summary><div class="more-body">
    ${p.dl_masked ? `<p class="muted small">Saved: <b>${esc(p.dl_masked)}</b> · <button type="button" class="link danger" id="dlclear">Remove</button></p>` : ''}
    <label>${p.dl_masked ? 'Replace licence number' : 'Licence number'}<input id="pdl" maxlength="24" placeholder="${p.dl_masked ? 'Leave blank to keep the saved one' : 'e.g. KA01 20110012345'}" autocapitalize="characters" autocomplete="off"></label>
    <label>Expiry date<input id="pex" type="date" value="${esc(p.dl_expiry)}"></label></div></details>`,
  veh: () => `<details class="more"><summary><span class="ic">🚗</span><span>Your vehicle <em>optional</em></span></summary><div class="more-body">
    <div class="two"><label>Registration number<input id="pvp" maxlength="14" placeholder="KA 01 AB 1234" autocapitalize="characters" autocomplete="off"></label>
    <label>Type<select id="pvt"><option value="car">Car</option><option value="bike">Bike</option><option value="ev">EV</option></select></label></div>
    <div class="two"><label>Make and model<input id="pvm" maxlength="40" placeholder="e.g. Maruti Swift"></label><label>Colour<input id="pvc" maxlength="20" placeholder="e.g. White"></label></div></div></details>`,
  addr: p => { const a = p.address || {}; return `<details class="more" ${a.line ? 'open' : ''}><summary><span class="ic">🏠</span><span>Home address <em>optional</em></span></summary><div class="more-body">
    <label>Address<input id="pal" maxlength="120" value="${esc(a.line)}" placeholder="House no., street, area" autocomplete="address-line1"></label>
    <div class="two"><label>City<input id="pac" maxlength="60" value="${esc(a.city)}" autocomplete="address-level2"></label>
    <label>PIN code<input id="pap" inputmode="numeric" maxlength="6" value="${esc(a.pincode)}" autocomplete="postal-code"></label></div></div></details>`; },
};
const profileFields = first => { const u = S.user || {}, p = S.profile || {};
  return `<label>Full name<input id="pn" value="${esc(u.name)}" maxlength="60" autocomplete="name" placeholder="e.g. Asha Rao"></label>
  <label>Email (optional)<input id="pe" type="email" value="${esc(u.email)}" maxlength="120" autocomplete="email" placeholder="for booking receipts"></label>
  ${MORE.dl(p)}${first ? MORE.veh() : ''}${MORE.addr(p)}`; };
function collectProfile(first) {
  const b = { name: $('#pn').value, email: $('#pe').value, dl_expiry: $('#pex').value,
    address_line: $('#pal').value, address_city: $('#pac').value, address_pincode: $('#pap').value };
  const dl = $('#pdl').value.trim(); if (dl) b.dl_number = dl;                       // left blank = keep what is saved
  if (first && $('#pvp').value.trim()) b.vehicle = { plate: $('#pvp').value, vehicle_type: $('#pvt').value, model: $('#pvm').value, colour: $('#pvc').value };
  return b;
}
async function saveProfile(first) { setUser(await api('/me', { method: 'PUT', body: collectProfile(first) })); if (first) await loadVehicles(); }

function openProfile(o = {}) {
  const u = S.user || {};
  sheet(`<h2>Welcome to Yahalagao</h2><p class="muted small">Only your name is needed. Your driving licence, vehicle and home address are optional: add them now to speed up future bookings, or skip them.</p>
    ${profileFields(true)}<p class="muted small">Mobile: +91 ${esc(u.phone)}</p>
    <button class="btn" id="ps">Continue</button><button class="btn ghost" id="px">Not now</button>`);
  $('#pn').focus();
  $('#px').onclick = closeModal;
  $('#ps').onclick = async () => {
    try { await saveProfile(true); closeModal(); toast(`Nice to meet you, ${firstName(S.user.name)}`); o.then ? o.then() : route(); }
    catch (e) { toast(e.message); }
  };
}

async function openAccount() {
  try { setUser(await api('/me')); } catch (e) { /* show what we have */ }
  const draw = () => {
    const u = S.user, sc = $('.sheet') ? $('.sheet').scrollTop : 0;
    const m = sheet(`<div class="who"><span class="avatar lg">${esc(initial(u.name))}</span><div><h2>${esc(u.name)}</h2><p class="muted small">+91 ${esc(u.phone)}</p></div></div>
      <h3>Your details</h3>${profileFields(false)}<button class="btn" id="ps">Save details</button>
      <h3>Saved vehicles</h3>
      ${S.vehicles.length ? `<ul class="vlist">${S.vehicles.map(v => `<li><div><b>${esc(v.plate)}</b><span class="muted small"> · ${[VNAME[v.vehicle_type], v.model, v.colour, v.label].filter(Boolean).map(esc).join(' · ')}</span></div>
        <button class="link danger" data-del="${v.id}" aria-label="Remove ${esc(v.plate)}">Remove</button></li>`).join('')}</ul>`
        : '<p class="muted small">No saved vehicles yet. Add one below, or tick "Save this vehicle" when you book.</p>'}
      <div class="addveh"><input id="vp" placeholder="KA 01 AB 1234" maxlength="14" autocapitalize="characters" aria-label="Vehicle number">
        <select id="vt" aria-label="Vehicle type"><option value="car">Car</option><option value="bike">Bike</option><option value="ev">EV</option></select>
        <input id="vm" placeholder="Make and model" maxlength="40" aria-label="Make and model"><input id="vc" placeholder="Colour" maxlength="20" aria-label="Colour"><button class="btn" id="va">Add vehicle</button></div>
      <h3>Parking alerts</h3>
      ${S.waitlist.length ? `<ul class="vlist">${S.waitlist.map(w => `<li><div><b>${esc(w.name)}</b><span class="muted small"> · ${VNAME[w.vehicle_type]}</span></div>
        <button class="link danger" data-stop="${esc(w.slug)}">Stop</button></li>`).join('')}</ul>`
        : '<p class="muted small">No alerts. When a mall is almost full, tap "Notify me" and we\'ll tell you when spots open up.</p>'}
      <div class="two"><button class="btn ghost" id="lo">Log out</button><button class="btn" id="cl">Done</button></div>`);
    $('.sheet').scrollTop = sc;
    $('#cl').onclick = closeModal;
    $('#lo').onclick = () => { closeModal(); logout(); route(); };
    $('#ps').onclick = async () => { try { await saveProfile(false); toast('Details saved'); draw(); } catch (e) { toast(e.message); } };
    const dc = $('#dlclear'); if (dc) dc.onclick = async () => { try { setUser(await api('/me', { method: 'PUT', body: { name: S.user.name, dl_number: '' } })); toast('Licence removed'); draw(); } catch (e) { toast(e.message); } };
    $('#va').onclick = async () => {
      try { S.vehicles = (await api('/me/vehicles', { method: 'POST', body: { plate: $('#vp').value, vehicle_type: $('#vt').value, model: $('#vm').value, colour: $('#vc').value } })).vehicles; toast('Vehicle saved'); draw(); }
      catch (e) { toast(e.message); }
    };
    m.onclick = async e => {
      const d = e.target.closest('[data-del]'), w = e.target.closest('[data-stop]');
      try {
        if (d) { S.vehicles = (await api('/me/vehicles/' + d.dataset.del, { method: 'DELETE' })).vehicles; draw(); }
        if (w) { S.waitlist = (await api(`/malls/${w.dataset.stop}/waitlist`, { method: 'DELETE' })).waitlist; draw(); }
      } catch (err) { toast(err.message); }
    };
  };
  draw();
}

/* ---------- alerts (bell) ---------- */
let notifT, lastUnread = 0;
function setBadge(n) { const b = $('#badge'); b.hidden = !n; b.textContent = n > 9 ? '9+' : n; $('#bell').setAttribute('aria-label', n ? `Parking alerts, ${n} new` : 'Parking alerts'); }
async function pollNotifs() {
  if (!S.token) return;
  try {
    const r = await api('/me/notifications');
    S.notifs = r.notifications;
    if (r.unread > lastUnread) { const n = r.notifications.find(x => x.unread); toast('🔔 ' + (n ? `${n.title}. Tap the bell.` : 'New parking alert')); loadWaits(); }
    lastUnread = r.unread; setBadge(r.unread);
  } catch (e) { /* try again on the next tick */ }
}
function startNotifs() { clearInterval(notifT); if (S.token) { pollNotifs(); notifT = setInterval(pollNotifs, 5000); } }
async function openAlerts() {
  await pollNotifs();
  const m = sheet(`<h2>Parking alerts</h2>${S.notifs.length ? `<ul class="alerts">${S.notifs.map(n => `<li class="${n.unread ? 'new' : ''}"><b>${esc(n.title)}</b>
    <p>${esc(n.body)}</p><div class="small muted">${fmt(n.created_at)}</div>${n.link ? `<a class="btn" href="${esc(n.link)}" data-go>Book now</a>` : ''}</li>`).join('')}</ul>`
    : '<p class="muted">No alerts yet. When a mall is almost full, tap "Notify me" on its card and we\'ll tell you here when spots open up.</p>'}
    <button class="btn ghost" id="cl">Close</button>`);
  $('#cl').onclick = closeModal;
  m.onclick = e => { if (e.target.closest('[data-go]')) closeModal(); };
  if (lastUnread) { try { await api('/me/notifications/read', { method: 'POST' }); lastUnread = 0; setBadge(0); } catch (e) { /* ignore */ } }
}

/* ---------- home ---------- */
const rad = d => d * Math.PI / 180;
function distKm(m) {
  if (!S.loc) return Infinity;       // distance is only known once the visitor shares their location
  const a = Math.sin(rad(m.lat - S.loc.lat) / 2) ** 2 + Math.cos(rad(S.loc.lat)) * Math.cos(rad(m.lat)) * Math.sin(rad(m.lng - S.loc.lng) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(a));
}
/* The city in the heading comes from the SEARCH first (someone may be booking for a mall in another city),
   then from the visitor's live location, and never from a default. */
function setEyebrow() {
  const el = $('#eyebrow'); if (!el) return;
  const city = S.sel && S.sel.city;
  const hi = S.user && S.user.name ? `Hi, ${esc(firstName(S.user.name))} · ` : '';
  el.innerHTML = `${hi}${city ? esc(city) + ' · ' : ''}Live parking`;
}
const norm = t => String(t || '').toLowerCase();
const NEAR_KM = 60, SHOW_KM = 100;
function featuredSlugs() {            // 3 malls, each from a different city, chosen once per visit
  const dir = S.dir.malls;
  try { const k = JSON.parse(sessionStorage.getItem('yl_featured') || 'null'); if (Array.isArray(k) && k.length === 3 && k.every(x => dir.some(m => m.slug === x))) return k; } catch (e) { /* choose again */ }
  const cities = [...S.dir.cities].sort(() => Math.random() - .5).slice(0, 3);
  const pick = cities.map(c => { const ms = dir.filter(m => m.city === c); return ms[Math.floor(Math.random() * ms.length)].slug; });
  sessionStorage.setItem('yl_featured', JSON.stringify(pick)); return pick;
}
/* Which malls to show: 1) what was typed in the search box, 2) else the city the visitor is in (live location), 3) else a mix of cities. */
function selection() {
  const dir = S.dir.malls, q = norm(S.search.q).split(/\s+/).filter(Boolean);
  if (q.length) {
    const hits = dir.filter(m => { const h = norm(`${m.name} ${m.area} ${m.city}`); return q.every(w => h.includes(w)); });
    const cs = [...new Set(hits.map(m => m.city))], city = cs.length === 1 ? cs[0] : null;
    return { mode: 'search', city, malls: hits, title: city ? `Malls in ${city}` : 'Search results' };
  }
  if (S.loc) {
    const n = dir.map(m => ({ m, d: distKm(m) })).sort((a, b) => a.d - b.d)[0];
    if (n && n.d <= NEAR_KM) return { mode: 'near', city: n.m.city, malls: dir.filter(m => m.city === n.m.city), title: 'Malls near you' };
  }
  const f = featuredSlugs();
  return { mode: 'featured', city: null, malls: f.map(x => dir.find(m => m.slug === x)), title: 'Popular malls',
           note: S.loc ? 'We have no malls within 60 km of you yet. Search a city above to see its malls.' : '' };
}
function viewHome() {
  const s = S.search, hi = S.user && S.user.name ? `Hi, ${esc(firstName(S.user.name))} · ` : '';
  let map = null, markers = {}, mapKey = '', youMarker = null;
  $('#app').innerHTML = `<section class="hero"><div class="eyebrow" id="eyebrow">${hi}Live parking</div>
  <h1>Park before you <em>arrive.</em></h1><p>See free bays at the mall in real time, hold one for 10 minutes and drive straight in.</p>
  <div class="stat"><i class="pulse"></i><span id="stat">Checking live availability…</span></div><svg viewBox="0 0 460 300" aria-hidden="true"><g fill="none" stroke="#5eead4" stroke-opacity=".35" stroke-width="3"><path d="M20 40h420M20 150h420M20 260h420"/><path d="M60 40v110M130 40v110M200 40v110M270 40v110M340 40v110M410 40v110M60 150v110M130 150v110M200 150v110M270 150v110M340 150v110M410 150v110"/></g><rect x="206" y="48" width="58" height="94" rx="14" fill="#5eead4"/><rect x="216" y="70" width="38" height="26" rx="6" fill="#0a2a2d"/><g fill="#ffffff1f"><rect x="66" y="158" width="58" height="94" rx="14"/><rect x="346" y="48" width="58" height="94" rx="14"/><rect x="276" y="158" width="58" height="94" rx="14"/></g><circle cx="235" cy="212" r="26" fill="#fff"/><text x="235" y="222" text-anchor="middle" font-size="30" font-weight="800" fill="#0f766e" font-family="sans-serif">P</text></svg></section>
  <form id="f" class="search">
    <label>Mall, area or city<input name="q" value="${esc(s.q)}" placeholder="e.g. Mumbai, Saket, Quest Mall" autocomplete="off"></label>
    <div class="citybar" id="cities" aria-label="Cities"></div>
    <div class="row"><label>Date<input type="date" name="date" value="${s.date}" required></label>
    <label>Arrival time<input type="time" name="time" value="${s.time}" required></label></div>
    <div class="row"><label>Duration<select name="hours">${[1, 2, 3, 4, 5, 6, 8, 10].map(h => `<option value="${h}" ${h == s.hours ? 'selected' : ''}>${h} hour${h > 1 ? 's' : ''}</option>`).join('')}</select></label>
    <div class="field"><span>Vehicle</span><div class="chips">${[['car', 'Car'], ['bike', 'Bike'], ['ev', 'EV']].map(([v, l]) => `<label class="chip"><input type="radio" name="vehicle" value="${v}" ${s.vehicle === v ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div></div></div>
    <button class="btn" type="submit">Search parking</button></form>
  <div class="sec"><h2 id="title">Popular malls</h2><span class="live"><i class="pulse sm"></i>Live · refreshes every 5 sec</span></div>
  <div class="toolbar"><button type="button" class="pill sm" id="near">📍 Near me</button>
    <div class="seg" role="group" aria-label="View"><button type="button" data-v="list">List</button><button type="button" data-v="map">Map</button></div></div>
  <p class="muted small" id="note" hidden></p>
  <div id="list"><div class="mall sk"></div><div class="mall sk"></div><div class="mall sk"></div></div>
  <div id="mapwrap" hidden><div id="map" role="application" aria-label="Map of malls"></div><p class="muted small">Map data © OpenStreetMap contributors. Pins show free spots.</p></div>`;
  const f = $('#f');
  const read = () => { const d = Object.fromEntries(new FormData(f)); S.search = { ...d, hours: +d.hours }; sessionStorage.setItem('yl_search', JSON.stringify(S.search)); };
  f.onsubmit = e => { e.preventDefault(); read(); load(); };
  f.onchange = () => { read(); load(); };
  let typing; f.q.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { read(); load(); }, 250); });
  function drawCities() {
    $('#cities').innerHTML = S.dir.cities.map(c => `<button type="button" class="pill sm ${norm(S.search.q).trim() === norm(c) ? 'on' : ''}" data-city="${esc(c)}">${esc(c)}</button>`).join('');
  }
  $('#cities').onclick = e => {
    const b = e.target.closest('[data-city]'); if (!b) return;
    f.q.value = norm(S.search.q).trim() === norm(b.dataset.city) ? '' : b.dataset.city;     // tap again to clear
    read(); load();
  };

  async function load() {
    try {
      if (!S.dir) S.dir = await api('/directory');
      const sel = S.sel = selection(); drawCities(); setEyebrow();
      $('#title').textContent = sel.title; const nt = $('#note'); nt.textContent = sel.note || ''; nt.hidden = !sel.note;
      if (!sel.malls.length) { S.malls = []; list([]); return; }
      const q = new URLSearchParams({ slugs: sel.malls.map(m => m.slug).join(','), start: startISO(), hours: S.search.hours, vehicle: S.search.vehicle });
      const d = await api('/malls?' + q);
      if (S.sel !== sel) return;                                 // the search changed while this was loading: a newer load is on its way
      S.fetchedAt = Date.now(); S.malls = d.malls; list(d.malls);
    } catch (e) { $('#list').innerHTML = `<p class="warn">${esc(e.message)}</p>`; }
  }
  function list(ms) {
    const tf = ms.reduce((t, m) => t + m.free, 0);
    $('#stat').innerHTML = ms.length ? `<b>${tf}</b> spots free right now across ${ms.length} mall${ms.length > 1 ? 's' : ''}` : 'No malls match your search';
    const shown = S.loc && S.sel && S.sel.mode !== 'featured' ? [...ms].sort((a, b) => distKm(a) - distKm(b)) : ms;
    $('#list').innerHTML = shown.length ? shown.map(m => {
      const waiting = S.waitlist.some(w => w.slug === m.slug), d = distKm(m);
      return `<article class="mall"><div class="mh"><div><h3>${esc(m.name)}</h3>
      <p class="muted">${esc(m.area)} · ${esc(m.city)}${d <= SHOW_KM ? ' · ≈ ' + d.toFixed(1) + ' km from you' : ''}</p></div><span class="badge ${m.status_key}"><i class="dot"></i>${m.status}</span></div>
      <div class="count"><b>${m.free}</b> of ${m.total} free</div>
      <div class="bar" role="img" aria-label="${Math.round((1 - m.pct) * 100)}% full"><i class="${m.status_key}" style="width:${Math.round((1 - m.pct) * 100)}%"></i></div>
      <div class="mf"><span>First hour <b>${inr(m.first_hour_rate)}</b></span><span class="muted">Updated <span class="ago" data-age="${m.age_sec}"></span></span></div>
      <p class="hint"><i class="dot ${lvClass(m.busy.level)}"></i>${esc(m.busy.text)}</p>
      ${m.feed_ok ? '' : `<p class="warn">${esc(m.message)}</p>`}
      <div class="actions"><a class="btn" href="#/book/${esc(m.slug)}">Book a slot</a>
        <a class="btn ghost" href="${esc(m.directions_url)}" target="_blank" rel="noopener">Directions</a></div>
      ${m.status_key === 'full' ? `<button type="button" class="wait ${waiting ? 'on' : ''}" data-wait="${waiting ? 'leave' : 'join'}" data-slug="${esc(m.slug)}">${waiting ? '🔔 Alert is on. Tap to stop' : '🔔 Notify me when more spots open'}</button>` : ''}
      </article>`;
    }).join('') : `<p class="muted">No malls match "${esc(S.search.q)}". Try a city such as Mumbai, Delhi or Kolkata.</p>`;
    const o = $('#outage'); if (o && ms[0]) { o.dataset.slug = ms[0].slug; o.textContent = `Simulate ${ms[0].name} feed outage`; }
    tickAgo(); drawMap(ms);
  }
  $('#list').onclick = async e => {
    const b = e.target.closest('[data-wait]'); if (!b) return;
    const join = b.dataset.wait === 'join', slug = b.dataset.slug;
    const run = async () => {
      try {
        const r = await api(`/malls/${slug}/waitlist`, { method: join ? 'POST' : 'DELETE', body: join ? { vehicle: S.search.vehicle } : undefined });
        S.waitlist = r.waitlist; toast(join ? "Done. We'll alert you when spots open up." : 'Alert turned off.'); list(S.malls);
      } catch (err) { toast(err.message); }
    };
    S.token ? run() : openLogin(run);
  };

  /* map view */
  function initMap() {
    if (map) return true;
    if (!window.L) { $('#map').innerHTML = '<p class="warn">The map could not load. Use the list view.</p>'; return false; }
    map = L.map('map', { scrollWheelZoom: false }).setView([12.9716, 77.641], 11);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
    return true;
  }
  const popup = m => `<div class="pop"><b>${esc(m.name)}</b><div class="muted small">${m.free} of ${m.total} free · ${esc(m.status)}</div>
    <div class="small">${esc(m.busy.text)}</div><div class="pop-actions"><a class="pbtn" href="#/book/${esc(m.slug)}">Book</a>
    <a class="pbtn ghost" href="${esc(m.directions_url)}" target="_blank" rel="noopener">Directions</a></div></div>`;
  function drawMap(ms) {
    if (!map) return;
    const keep = new Set();
    ms.forEach(m => {
      keep.add(m.slug);
      const icon = L.divIcon({ className: 'pinwrap', html: `<div class="pin ${m.status_key}"><b>${m.free}</b></div>`, iconSize: [52, 60], iconAnchor: [26, 58], popupAnchor: [0, -54] });
      let mk = markers[m.slug];
      if (!mk) mk = markers[m.slug] = L.marker([m.lat, m.lng], { icon, title: `${m.name}: ${m.free} free`, keyboard: true }).addTo(map); else mk.setIcon(icon);
      mk.getPopup() ? mk.getPopup().setContent(popup(m)) : mk.bindPopup(popup(m));
    });
    Object.keys(markers).forEach(k => { if (!keep.has(k)) { map.removeLayer(markers[k]); delete markers[k]; } });
    const key = [...keep].sort().join(',');
    if (key !== mapKey && ms.length) { mapKey = key; fitMap(); }
  }
  function fitMap() {
    const pts = Object.values(markers).map(m => m.getLatLng()); if (S.loc && S.sel && S.sel.mode === 'near') pts.push([S.loc.lat, S.loc.lng]);
    if (pts.length) map.fitBounds(L.latLngBounds(pts), { padding: [50, 50], maxZoom: 14 });
  }
  function showView(v) {
    S.view = v; sessionStorage.setItem('yl_view', v);
    document.querySelectorAll('.seg button').forEach(b => b.classList.toggle('on', b.dataset.v === v));
    $('#list').hidden = v === 'map'; $('#mapwrap').hidden = v !== 'map';
    if (v === 'map' && initMap()) { map.invalidateSize(); drawMap(S.malls); }
  }
  document.querySelectorAll('.seg button').forEach(b => b.onclick = () => showView(b.dataset.v));
  $('#near').onclick = () => {
    if (!navigator.geolocation) return toast("Your browser can't share its location.");
    toast('Finding your location…');
    navigator.geolocation.getCurrentPosition(p => {
      S.loc = { lat: p.coords.latitude, lng: p.coords.longitude };
      load(); toast(S.search.q.trim() ? 'Showing distances from your location' : 'Showing malls near you');
      if (map) {
        if (youMarker) map.removeLayer(youMarker);
        youMarker = L.circleMarker([S.loc.lat, S.loc.lng], { radius: 8, color: '#fff', weight: 3, fillColor: '#2563eb', fillOpacity: 1 }).addTo(map).bindTooltip('You are here');
        fitMap();
      }
    }, () => toast('Could not get your location. Allow location access and try again.'), { timeout: 8000 });
  };
  showView(S.view);
  load(); every(load, 5000);
}
function tickAgo() { document.querySelectorAll('.ago').forEach(el => el.textContent = ago(+el.dataset.age + (Date.now() - S.fetchedAt) / 1000)); }
setInterval(tickAgo, 1000);

/* ---------- booking panel ---------- */
async function viewBook(slug) {
  const st = { level: 0, hold: null, data: null, vno: '' };
  $('#app').innerHTML = `<a class="back" href="#/">← All malls</a><div id="head"></div><div class="bk-layout"><div class="stack">
  <section class="card"><h2>Choose a level and slot</h2><div id="tabs" class="tabs"></div>
  <div class="legend"><span><i class="sw free"></i>Free</span><span><i class="sw taken"></i>Taken</span><span><i class="sw sel"></i>Selected</span></div>
  <div id="grid" class="grid"></div></section><section class="card" id="busy"></section></div><aside class="card sticky" id="pay"></aside></div>`;
  if (S.token) await loadVehicles();
  const mine = () => S.vehicles.filter(v => v.vehicle_type === S.search.vehicle);
  if (mine().length === 1) st.vno = mine()[0].plate;     // one saved vehicle of this type: fill it in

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
      <p><a class="dirlink" href="${esc(a.directions_url)}" target="_blank" rel="noopener">Get directions ↗</a></p>
      ${a.feed_ok ? '' : `<p class="warn">${esc(a.message)}</p>`}`;
    $('#tabs').innerHTML = d.zones.map((zz, i) => `<button class="tab ${i === st.level ? 'on' : ''}" data-i="${i}">${esc(zz.name)}<small>${zz.free_slots} free</small></button>`).join('');
    $('#grid').innerHTML = z.slots.length ? z.slots.map(s => {
      const mineSel = st.hold && st.hold.slot_id === s.id, cls = mineSel ? 'sel' : s.state;
      return `<button class="slot ${cls}" data-id="${s.id}" ${cls === 'taken' ? 'disabled' : ''} aria-label="Bay ${s.label} ${cls}">${esc(s.label)}</button>`;
    }).join('') : `<p class="empty">No ${d.vehicle} bays on ${esc(z.name)}. Try another level.</p>`;
    tickAgo();
  }
  function drawBusy(b) {
    $('#busy').innerHTML = `<h2>Busy times</h2><p class="busy-text"><i class="dot ${lvClass(b.level)}"></i><span><b>${esc(b.level)}</b> · ${esc(b.text)}</span></p>
      <div class="bars" role="img" aria-label="Typical parking occupancy by hour">${b.hours.map(h => `<div class="col ${h.hour === b.arrival_hour ? 'now' : ''}" title="${h.label}: about ${h.pct}% full (${esc(h.level)})">
        <i class="${lvClass(h.level)}" style="height:${Math.max(6, h.pct)}%"></i><span>${h.hour % 3 === 1 ? h.label : ''}</span></div>`).join('')}</div>
      <p class="muted small">Peak around ${esc(b.peak.label)}${b.full_by ? `. Usually fills up by ${esc(b.full_by)}` : ''}. ${esc(b.note)}</p>`;
  }
  function drawPay() {
    const q = st.data.quote, h = st.hold, list = mine(), saved = S.vehicles.some(v => plateKey(v.plate) === plateKey(st.vno));
    $('#pay').innerHTML = `<h2>Your booking</h2>
      ${h ? `<div class="hold">Slot <b>${esc(h.zone_name)} · ${esc(h.slot_label)}</b> is held for you for <b id="cd">10:00</b></div>`
          : `<p class="muted">Tap a free slot to hold it for 10 minutes.</p>`}
      ${list.length ? `<div class="vchips" role="group" aria-label="Your saved vehicles">${list.map(v => `<button type="button" class="vchip ${plateKey(v.plate) === plateKey(st.vno) ? 'on' : ''}" data-plate="${esc(v.plate)}">${esc(v.plate)}${v.label || v.model ? `<small>${esc(v.label || v.model)}</small>` : ''}</button>`).join('')}</div>` : ''}
      <label>Vehicle number<input id="vno" value="${esc(st.vno)}" placeholder="KA 01 AB 1234" maxlength="14" autocapitalize="characters" autocomplete="off"></label>
      ${S.token ? `<label class="check" id="saveRow" ${saved ? 'hidden' : ''}><input type="checkbox" id="saveV" checked> Save this vehicle for next time</label>` : ''}
      <div class="bill"><div><span>First hour</span><b>${inr(q.first_hour)}</b></div>
      ${q.extra_hours ? `<div><span>${q.extra_hours} more hour${q.extra_hours > 1 ? 's' : ''} × ${inr(q.extra_rate)}</span><b>${inr(q.extra_hours * q.extra_rate)}</b></div>` : ''}
      <div><span>Booking fee</span><b>${inr(q.fee)}</b></div><div><span>GST (18%)</span><b>${inr(q.gst)}</b></div>
      <div class="tot"><span>Total</span><b>${inr(q.total)}</b></div></div>
      <button class="btn" id="payBtn" ${h ? '' : 'disabled'}>Pay and book · ${inr(q.total)}</button>
      <p class="muted small">Demo payment. No real money is charged.</p>`;
    $('#vno').oninput = e => {
      st.vno = e.target.value;
      const isSaved = S.vehicles.some(v => plateKey(v.plate) === plateKey(st.vno)), row = $('#saveRow'); if (row) row.hidden = isSaved;
      document.querySelectorAll('.vchip').forEach(c => c.classList.toggle('on', plateKey(c.dataset.plate) === plateKey(st.vno)));
    };
    document.querySelectorAll('.vchip').forEach(c => c.onclick = () => { st.vno = c.dataset.plate; drawPay(); });
    $('#payBtn').onclick = async () => {
      if (st.vno.replace(/\W/g, '').length < 4) { $('#vno').focus(); return toast('Enter your vehicle number'); }
      const save = !!($('#saveV') && $('#saveV').checked && !$('#saveRow').hidden);
      try {
        const r = await api(`/bookings/${h.id}/pay`, { method: 'POST', body: { vehicle_no: st.vno, save_vehicle: save } });
        if (r.vehicle_saved) loadVehicles();
        location.hash = `#/confirm/${h.id}`;
      } catch (e) { toast(e.message); if (e.code === 'hold_expired' || e.code === 'vehicle_busy') { st.hold = null; drawPay(); load(); } }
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
    } catch (e) {
      if (e.code === 'profile_incomplete') return openProfile({ first: true, then: () => pick(id) });
      toast(e.message); load();
    }
  }
  $('#tabs').onclick = e => { const b = e.target.closest('.tab'); if (b) { st.level = +b.dataset.i; drawTop(); } };
  $('#grid').onclick = e => { const b = e.target.closest('.slot'); if (b && !b.disabled) pick(+b.dataset.id); };
  api(`/malls/${slug}/busy?` + new URLSearchParams({ start: startISO() })).then(drawBusy).catch(() => { $('#busy').hidden = true; });
  await load(); every(load, 5000);
}

/* ---------- confirmation ---------- */
async function viewConfirm(id) {
  if (!S.token) return openLogin(route);
  try {
    const b = await api('/bookings/' + id), paid = b.status === 'paid';
    $('#app').innerHTML = `<section class="ticket confirm"><div class="tick">${paid ? '✓' : '!'}</div>
      <h1>${paid ? 'Booking confirmed' : 'Payment pending'}</h1>${paid && S.user && S.user.name ? `<p class="muted">Thank you, ${esc(firstName(S.user.name))}</p>` : ''}<p class="muted">Booking ID</p><div class="code">${esc(b.code)}</div>
      ${paid ? `<img class="qr" src="/api/qr/${encodeURIComponent(b.code)}.svg" alt="QR code for booking ${esc(b.code)}"><p class="muted">Scan this at the gate.</p>` : ''}
      <div class="perf"></div><dl><dt>Mall</dt><dd>${esc(b.mall_name)}</dd><dt>Slot</dt><dd>${esc(b.zone_name)} · ${esc(b.slot_label)}</dd>
      <dt>Vehicle</dt><dd>${esc(b.vehicle_no || '–')}</dd><dt>From</dt><dd>${fmt(b.start_ts)}</dd><dt>Until</dt><dd>${fmt(b.end_ts)}</dd>
      <dt>${paid ? 'Paid' : 'Amount'}</dt><dd>${inr(b.amount)}</dd></dl>
      <div class="actions"><a class="btn" href="#/bookings">My bookings</a>
      <a class="btn ghost" href="https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(b.mall_lat + ',' + b.mall_lng)}" target="_blank" rel="noopener">Directions</a></div></section>`;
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
$('#outage').onclick = async () => {
  const slug = $('#outage').dataset.slug; if (!slug) return;
  const r = await api(`/demo/feed/${slug}/toggle`, { method: 'POST' }), name = ($('#outage').textContent.match(/^Simulate (.*) feed outage$/) || [])[1] || 'The mall';
  toast(r.down ? `${name} feed is now DOWN` : `${name} feed is back`);
};
api('/config').then(c => { $('#outage').hidden = !c.demo_tools; }).catch(() => {});
addEventListener('hashchange', route); authBtn();
if (S.token) api('/me').then(u => { setUser(u); afterAuth(); if (!u.profile_complete) openProfile({ first: true }); }).catch(() => {});
route();
