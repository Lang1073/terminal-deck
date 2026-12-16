// QWeather helper: signs an Ed25519 JWT and fetches weather / geo / IP location.
// Usage:
//   node qweather.js weather <location>         location = "lon,lat" or QWeather location id / city name
//   node qweather.js geolocate <lon,lat>        returns city/区县 info, then current weather for that city
//   node qweather.js ip                          IP city fallback (pconline GBK) -> geo city -> weather
// Output: one JSON line on stdout.
'use strict';
const fs = require('fs');
const crypto = require('crypto');
const path = require('path');

const HOST = process.env.QWEATHER_HOST || '';
const ISS = process.env.QWEATHER_ISS || '';
const SUB = process.env.QWEATHER_SUB || '';
const KID = process.env.QWEATHER_KID || '';
const KEY_CANDS = [
  process.env.QWEATHER_KEY,
  path.join(__dirname, '..', 'qweather_keys', 'ed25519-private.pem'),
].filter(Boolean);
const KEY_PATH = KEY_CANDS.find((p) => { try { return fs.existsSync(p); } catch (e) { return false; } }) || KEY_CANDS[0];
const TIMEOUT_MS = 12000;

function b64u(buf) {
  return Buffer.from(buf).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function makeJwt() {
  if (!HOST || !ISS || !SUB || !KID) throw new Error('QWeather config incomplete: set QWEATHER_HOST / QWEATHER_ISS / QWEATHER_SUB / QWEATHER_KID');
  if (!KEY_PATH) throw new Error('QWeather key not found: set QWEATHER_KEY or place qweather_keys/ed25519-private.pem');
  const pem = fs.readFileSync(KEY_PATH, 'utf8');
  const now = Math.floor(Date.now() / 1000);
  const header = b64u(JSON.stringify({ alg: 'EdDSA', kid: KID }));
  const payload = b64u(JSON.stringify({ iss: ISS, sub: SUB, iat: now - 30, exp: now + 900 }));
  const data = header + '.' + payload;
  const sig = crypto.sign(null, Buffer.from(data), crypto.createPrivateKey(pem));
  return data + '.' + b64u(sig);
}

async function getJson(url, headers) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const r = await fetch(url, { headers: Object.assign({ 'Accept-Encoding': 'identity' }, headers || {}), signal: ctrl.signal });
    const text = await r.text();
    let body;
    try { body = JSON.parse(text); } catch (e) { body = null; }
    if (!body) throw new Error('HTTP ' + r.status + ' non-JSON: ' + text.slice(0, 120));
    return body;
  } finally {
    clearTimeout(t);
  }
}

async function api(path, jwt) {
  const body = await getJson('https://' + HOST + path, { Authorization: 'Bearer ' + jwt });
  if (String(body.code) !== '200') throw new Error('QWeather ' + body.code + ': ' + (body.message || ''));
  return body;
}

async function geoLookup(location, jwt) {
  const body = await api('/geo/v2/city/lookup?location=' + encodeURIComponent(location) + '&number=1&lang=zh', jwt);
  const loc = (body.location || [])[0];
  if (!loc) throw new Error('geo lookup empty');
  return { id: loc.id, name: loc.name || '', adm1: loc.adm1 || '', adm2: loc.adm2 || '', lat: loc.lat, lon: loc.lon };
}

async function weatherNow(location, jwt) {
  const body = await api('/v7/weather/now?location=' + encodeURIComponent(location) + '&lang=zh', jwt);
  const n = body.now || {};
  return {
    temp: Math.round(Number(n.temp)), text: String(n.text || ''), icon: String(n.icon || ''),
    humidity: Number(n.humidity || 0), feels: Math.round(Number(n.feelsLike || n.temp || 0)),
    windDir: String(n.windDir || ''), windSpeed: Number(n.windSpeed || 0),
    windScale: String(n.windScale || ''), obsTime: String(n.obsTime || ''),
  };
}

async function weather24h(location, jwt) {
  const body = await api('/v7/weather/24h?location=' + encodeURIComponent(location) + '&lang=zh', jwt);
  return (body.hourly || []).map(h => ({
    time: String(h.fxTime || '').replace(/^.*T(\d{2}).*$/, '$1'),
    temp: Math.round(Number(h.temp || 0)), text: String(h.text || ''),
    icon: String(h.icon || ''), pop: Number(h.pop || 0),
  }));
}

async function weather3d(location, jwt) {
  const body = await api('/v7/weather/3d?location=' + encodeURIComponent(location) + '&lang=zh', jwt);
  return (body.daily || []).map(d => ({
    date: String(d.fxDate || d.fxTime || '').slice(5, 10), text: String(d.textDay || ''),
    icon: String(d.iconDay || ''), tempMax: Math.round(Number(d.tempMax || 0)),
    tempMin: Math.round(Number(d.tempMin || 0)),
  }));
}

function cityDisplay(city) {
  // e.g. adm2="西安市", name="雁塔区" -> "西安市 雁塔区"; for direct-admin cities/adm2 duplicates handled
  const parts = [];
  if (city.adm2) parts.push(city.adm2);
  if (city.name && city.name !== city.adm2) parts.push(city.name);
  if (!parts.length && city.adm1) parts.push(city.adm1);
  return parts.join(' ');
}

async function ipCity() {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  let text;
  try {
    const r = await fetch('https://whois.pconline.com.cn/ipJson.jsp?json=true', {
      headers: { 'Accept-Encoding': 'identity', 'User-Agent': 'Mozilla/5.0' }, signal: ctrl.signal,
    });
    const buf = await r.arrayBuffer();
    text = new TextDecoder('gbk').decode(buf);
  } finally { clearTimeout(t); }
  // strip possible callback/jsonp wrapper
  const m = /\{[\s\S]*\}/.exec(text);
  if (!m) throw new Error('ip json missing');
  const j = JSON.parse(m[0]);
  const city = String(j.city || j.addr || '').trim();
  if (!city) throw new Error('ip city empty');
  return city;
}

async function main() {
  const mode = process.argv[2] || '';
  const arg = process.argv[3] || '';
  const jwt = makeJwt();
  let city = null;
  let wloc = '';
  let via = '';

  if (mode === 'search') {
    if (!arg) throw new Error('missing query');
    const body = await api('/geo/v2/city/lookup?location=' + encodeURIComponent(arg) + '&number=10&lang=zh', jwt);
    const locs = (body.location || []).map((l) => ({
      id: l.id, name: l.name || '', adm1: l.adm1 || '', adm2: l.adm2 || '',
      lat: Number(l.lat), lon: Number(l.lon),
    }));
    process.stdout.write(JSON.stringify({ ok: true, locations: locs }) + '\n');
    return;
  }

  if (mode === 'weather') {
    if (!arg) throw new Error('missing location');
    wloc = arg;
    via = 'coord';
  } else if (mode === 'geolocate') {
    if (!/^-?\d+(\.\d+)?,-?\d+(\.\d+)?$/.test(arg)) throw new Error('bad coord');
    city = await geoLookup(arg, jwt);
    wloc = city.id;
    via = 'gps';
  } else if (mode === 'ip') {
    let nm = await ipCity();
    // strip province/city suffixes that QWeather may not like; try full then simple
    let cityObj = null;
    for (const cand of [nm, nm.replace(/(省|市|自治区|特别行政区)$/g, '')]) {
      try { cityObj = await geoLookup(cand, jwt); break; } catch (e) { /* try next */ }
    }
    if (!cityObj) throw new Error('geo lookup failed for ' + nm);
    city = cityObj;
    wloc = city.id;
    via = 'ip';
  } else {
    throw new Error('unknown mode: ' + mode);
  }

  const w = await weatherNow(wloc, jwt);
  let hourly = [], daily = [];
  try { hourly = await weather24h(wloc, jwt); } catch (e) { /* keep current only */ }
  try { daily = await weather3d(wloc, jwt); } catch (e) { /* keep current only */ }
  let outCity = '';
  if (city) outCity = cityDisplay(city);
  else if (mode === 'weather' && /^-?\d+(\.\d+)?,-?\d+(\.\d+)?$/.test(wloc)) {
    try { const c2 = await geoLookup(wloc, jwt); outCity = cityDisplay(c2); } catch (e) {}
  } else outCity = wloc;
  process.stdout.write(JSON.stringify(Object.assign({
    ok: true, city: outCity, via: via, rawLocation: mode === 'weather' ? wloc : arg,
    hourly: hourly, daily: daily,
  }, w)) + '\n');
}

main().catch((e) => {
  process.stdout.write(JSON.stringify({ ok: false, error: String((e && e.message) || e) }) + '\n');
  process.exitCode = 0;
});
