// ==UserScript==
// @name         JobRadar Autofill
// @namespace    https://luck-shya.github.io/jobradar/
// @version      1.0.0
// @description  Fills job application forms (Workday, Greenhouse, Lever, Naukri, govt portals) from your JobRadar vault. Fills only when you tap, never submits.
// @author       JobRadar
// @match        *://*/*
// @run-at       document-idle
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        GM_registerMenuCommand
// @grant        GM_setClipboard
// @updateURL    https://luck-shya.github.io/jobradar/jobradar_autofill.user.js
// @downloadURL  https://luck-shya.github.io/jobradar/jobradar_autofill.user.js
// ==/UserScript==

/*
 * How it works
 * 1. On the JobRadar app page (Vault tab, "Send vault to autofill") the app hands this script a copy of your
 *    vault. If your vault has a passphrase, the copy stays encrypted (AES-256-GCM) in Tampermonkey storage.
 * 2. On other sites a small "JR" button appears when the page has fields it recognises. Tap it, unlock if
 *    needed, then "Fill this page". Filled fields get a purple outline; "Undo" restores them.
 * 3. It never submits a form, never fills captcha/OTP/password/Aadhaar/PAN/bank fields, and by default never
 *    overwrites something you already typed.
 */
(function () {
  'use strict';

  const VERSION = '1.0.0';
  const APP = { origin: 'https://luck-shya.github.io', path: '/jobradar/' };
  const REMEMBER_MIN = 15;
  const ATS_HOSTS = /myworkdayjobs\.com|workday\.com|greenhouse\.io|lever\.co|naukri\.com|smartrecruiters\.com|icims\.com|successfactors|taleo\.net|ashbyhq\.com|freshteam|zohorecruit|keka\.com|darwinbox|\.gov\.in$|\.nic\.in$|ibps\.in|upsconline/;
  const isApp = location.origin === APP.origin && location.pathname.startsWith(APP.path);

  /* ------------------------------------------------------------------ storage */
  const S = {
    get(k, d) { try { const v = GM_getValue(k); return v === undefined ? d : v; } catch { return d; } },
    set(k, v) { GM_setValue(k, v); },
    del(k) { GM_deleteValue(k); },
  };

  /* ------------------------------------------------------------------ 1) sync bridge on the JobRadar page */
  if (isApp) {
    const reply = msg => window.postMessage({ source: 'jobradar-autofill', ...msg }, location.origin);
    window.addEventListener('message', e => {
      // Origin + message shape only: inside the Tampermonkey sandbox `e.source === window` is not
      // reliable across browsers. Worst case a same-origin page overwrites this copy; nothing is leaked.
      if (e.origin !== APP.origin) return;
      const d = e.data;
      if (!d || d.source !== 'jobradar-app') return;
      if (d.type === 'PING') reply({ type: 'HELLO', version: VERSION });
      if (d.type === 'VAULT_SYNC') {
        try {
          const p = d.payload || {};
          if (p.format === 'encrypted') {
            if (!p.data?.salt || !p.data?.iv || !p.data?.ct) throw new Error('encrypted payload incomplete');
          } else if (p.format === 'plain') {
            if (!Array.isArray(p.data?.sections)) throw new Error('no sections in payload');
          } else throw new Error('unknown format');
          S.set('vault', { format: p.format, data: p.data, at: d.at || new Date().toISOString() });
          S.del('session');
          reply({ type: 'VAULT_SYNC_ACK', ok: true, fields: d.count ?? '?', encrypted: p.format === 'encrypted' });
        } catch (err) {
          reply({ type: 'VAULT_SYNC_ACK', ok: false, error: err.message });
        }
      }
    });
    reply({ type: 'HELLO', version: VERSION });
    return;   // never show the fill button inside JobRadar itself
  }

  /* ------------------------------------------------------------------ 2) vault access */
  let memVault = null;
  const unb64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));

  function vaultStatus() {
    const stored = S.get('vault', null);
    if (!stored) return 'none';
    if (memVault) return 'ready';
    const sess = S.get('session', null);
    if (sess && sess.until > Date.now()) return 'ready';
    return stored.format === 'plain' ? 'ready' : 'locked';
  }
  function getVault() {
    if (memVault) return memVault;
    const sess = S.get('session', null);
    if (sess && sess.until > Date.now()) return (memVault = sess.data);
    if (sess) S.del('session');
    const stored = S.get('vault', null);
    if (stored?.format === 'plain') return (memVault = stored.data);
    return null;
  }
  async function unlock(pass, remember) {
    const stored = S.get('vault', null);
    if (!stored) throw new Error('No vault synced yet');
    if (stored.format === 'plain') return (memVault = stored.data);
    if (!window.crypto?.subtle) {
      throw new Error('This page is not HTTPS, so the browser blocks decryption here. Unlock on any HTTPS page with "Remember" ticked, then reload this one.');
    }
    const enc = stored.data;
    const iterations = parseInt(String(enc.kdf || '').split('-').pop(), 10) || 310000;
    const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(pass), 'PBKDF2', false, ['deriveBits']);
    const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', salt: unb64(enc.salt), iterations, hash: 'SHA-256' }, base, 256);
    const key = await crypto.subtle.importKey('raw', bits, 'AES-GCM', false, ['decrypt']);
    let data;
    try {
      const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(enc.iv) }, key, unb64(enc.ct));
      data = JSON.parse(new TextDecoder().decode(pt));
    } catch { throw new Error('Wrong passphrase'); }
    memVault = data;
    if (remember) S.set('session', { data, until: Date.now() + REMEMBER_MIN * 60000 });
    return data;
  }
  function lock() { memVault = null; S.del('session'); }

  function allFields(v) {
    const out = [];
    for (const s of v?.sections || []) for (const f of s.fields || []) {
      const val = String(f.value ?? '').trim();
      if (val && !/^YOUR_/.test(val)) out.push({ section: s.title || '', label: f.label || '', value: val });
    }
    return out;
  }
  // first vault value whose section matches secRe (and not secNot) and label matches labRe
  function V(secRe, labRe, secNot) {
    for (const f of allFields(getVault())) {
      if (secRe && !secRe.test(f.section)) continue;
      if (secNot && secNot.test(f.section)) continue;
      if (labRe.test(f.label)) return f.value;
    }
    return '';
  }
  const num = s => (String(s || '').match(/\d+(?:\.\d+)?/) || [''])[0];
  const lastYear = s => { const y = String(s || '').match(/(?:19|20)\d\d/g); return y ? y[y.length - 1] : ''; };
  const yesNo = s => /^\s*yes\b/i.test(s) ? 'Yes' : /^\s*no\b/i.test(s) ? 'No' : s;

  /* ------------------------------------------------------------------ 3) describing a form field */
  const norm = s => String(s || '')
    .replace(/([a-z])([A-Z])/g, '$1 $2')          // firstName -> first Name
    .replace(/[_\-.[\]()/:*#|]+/g, ' ')
    .toLowerCase().replace(/\s+/g, ' ').trim();

  function textOf(node, max = 160) {
    const t = (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
    return t.length <= max ? t : '';
  }
  function describe(el) {
    const primary = [], extended = [];
    const label = el.getAttribute('aria-label');
    if (label) primary.push(label);
    const by = el.getAttribute('aria-labelledby');
    if (by) by.split(/\s+/).forEach(id => primary.push(textOf(document.getElementById(id))));
    if (el.id) { try { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) primary.push(textOf(l, 300)); } catch {} }
    const wrap = el.closest('label');
    if (wrap) primary.push(textOf(wrap, 300));
    for (const a of ['placeholder', 'name', 'id', 'data-automation-id', 'data-qa', 'autocomplete', 'title']) {
      const v = el.getAttribute(a);
      if (v && v !== 'on' && v !== 'off') primary.push(v);
    }
    // nearby question text (Workday/Greenhouse put labels in sibling divs)
    let p = el.parentElement;
    for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
      const t = textOf(p);
      if (t) { extended.push(t); break; }
    }
    const prev = el.previousElementSibling;
    if (prev) extended.push(textOf(prev, 100));
    const fs = el.closest('fieldset');
    if (fs) extended.push(textOf(fs.querySelector('legend'), 200));
    // table forms (common on govt portals): column header + first cell of the row
    const td = el.closest('td');
    if (td) {
      const tr = td.parentElement, idx = [...tr.children].indexOf(td), table = td.closest('table');
      const head = table?.querySelector('thead tr') || table?.querySelector('tr');
      if (head && head !== tr && head.children[idx]) extended.push(textOf(head.children[idx], 80));
      if (tr.children[0] && tr.children[0] !== td) extended.push(textOf(tr.children[0], 80));
    }
    return { primary: norm(primary.join(' | ')), extended: norm(extended.join(' | ')) };
  }

  const SENSITIVE = /captcha|\botp\b|one time|verification code|security (code|question|answer)|password|passwd|aadhaa?r|\bpan\b|pan (no|number|card)|passport|bank|account (no|number)|\bifsc\b|\bupi\b|card (no|number)|\bcvv\b|expiry/;

  /* ------------------------------------------------------------------ 4) rules: descriptor -> vault value */
  const isGov = /\.gov\.in$|\.nic\.in$|\.gov$|ibps\.in|upsconline|ssc\./.test(location.hostname);
  const LEVELS = [
    ['12', /\b12 ?th\b|\bxii\b|class 12|\bhsc\b|higher secondary|senior secondary|intermediate|\bpuc\b/, /12|xii|higher|hsc|senior|intermediate/i, null],
    ['10', /\b10 ?th\b|\bx ?th\b|class (x|10)\b|\bssc\b|secondary school|matric|high school|\bsslc\b/, /10|secondary|ssc|matric|\bx\b/i, /12|xii|higher|senior/i],
    ['grad', /\bb ?tech\b|\bb e\b|graduat|\bdegree\b|bachelor|\bug\b|engineering|qualifying exam/, /b\.?\s*tech|btech|graduat|degree|bachelor/i, null],
  ];
  function eduValue(d) {
    if (/\bgate\b/.test(d)) return null;
    const lv = LEVELS.find(([, re]) => re.test(d));
    if (!lv) return null;
    const [level, , sec, secNot] = lv;
    const G = (lab) => V(sec, new RegExp(lab.source, 'i'), secNot);   // vault labels are capitalised ("Board")
    if (/out of|scale|\bmax/.test(d)) return level === 'grad' && G(/cgpa|gpa|cpi/) ? '10' : '100';
    if (/percent|%|marks|aggregate|score|grade|cgpa|gpa|cpi|division/.test(d)) {
      if (level !== 'grad') return num(G(/percent|marks|cgpa/));
      if (/cgpa|gpa|cpi/.test(d)) return num(G(/cgpa|gpa|cpi/));
      return num(G(/percent/)) || num(G(/cgpa|gpa|cpi/));
    }
    if (/roll|registration|enrol|seat no/.test(d)) return G(/roll|registration/);
    if (level === 'grad' && /branch|speciali|stream|discipline|major|subject/.test(d)) return G(/branch|stream|special/);
    if (/universit/.test(d)) return G(/universit|board/);
    if (/\bboard\b/.test(d)) return G(/board|universit/);
    if (/school|college|institut/.test(d)) return G(/school|college|institut/);
    if (/\byear\b|passing|completion|\byop\b|pass out/.test(d)) return lastYear(level === 'grad' ? (G(/passing/) || G(/duration|year/)) : G(/year/));
    return null;
  }
  const P = /personal/i, X = /experience/i, Q = /screen|answer|question/i, GATE = /gate/i;
  const fullName = () => V(P, /full\s*name|^name$/i);
  const nameParts = () => fullName().split(/\s+/).filter(Boolean);
  const dobParts = () => { const m = V(P, /birth|dob/i).match(/(\d{1,2})\D(\d{1,2})\D(\d{4})/); return m ? { d: m[1].padStart(2, '0'), m: m[2].padStart(2, '0'), y: m[3] } : null; };
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  function tailoredFor() {   // a resume tailored for this company, if the app has one
    const v = getVault(), hay = norm(`${document.title} ${location.hostname}`);
    return (v?.tailored || []).find(t => {
      const org = norm(String(t.org || '').split(' - ')[0]);
      return org.length >= 3 && hay.includes(org);
    }) || null;
  }

  // [id, test regex, value fn, exclude regex]. First match wins, so specific rules come first.
  const RULES = [
    ['gate score', /\bgate\b.*\bscore\b|\bscore\b.*\bgate\b/, () => num(V(GATE, /score/i))],
    ['gate registration', /\bgate\b.*(registration|reg no|enrol)/, () => V(GATE, /registration/i)],
    ['gate rank', /\bgate\b.*(\bair\b|rank)/, () => V(GATE, /air|rank/i)],
    ['gate year', /\bgate\b.*\byear\b/, () => lastYear(V(GATE, /year/i))],
    ['gate paper', /\bgate\b.*(paper|subject|discipline)/, () => (V(GATE, /paper|year/i).split('/').pop() || '').trim()],
    ['education', /.^/, null],   // placeholder: eduValue() is tried in resolve()
    ["father's name", /father/, () => V(P, /father/i), /mother/],
    ["mother's name", /mother/, () => V(P, /mother/i), /father/],
    ['first name', /\bfirst ?name\b|\bgiven name\b|\bfname\b|\bforename\b/, () => nameParts()[0] || '', /father|mother|spouse|guardian/],
    ['middle name', /\bmiddle ?name\b/, () => { const p = nameParts(); return p.length > 2 ? p.slice(1, -1).join(' ') : ''; }],
    ['last name', /\blast ?name\b|\bsurname\b|\bfamily name\b|\blname\b/, () => { const p = nameParts(); return p.length > 1 ? p[p.length - 1] : ''; }, /father|mother|spouse|guardian/],
    ['full name', /\b(full|legal|candidate s?|applicant s?|your) ?name\b|name of (the )?(candidate|applicant)|^name\b|\bname$/, fullName,
      /father|mother|spouse|guardian|company|employer|school|college|institut|universit|board|user ?name|login|nick|referr|reference|file|course|degree|exam|bank|branch|city|state|country|post|job|project|first|last|middle|recruiter|manager|organi/],
    ['email', /e ?mail/, () => V(P, /e-?mail/i), /father|mother|referr|recruiter|manager|reference/],
    ['phone', /mobile|phone|contact (no|number)|\btel\b|whatsapp|\bcell\b/, () => V(P, /phone|mobile/i), /alternate|alternative|father|mother|country code|extension|landline|referr|office|emergency/],
    ['dob day', /(birth|dob).*(\bday\b|\bdd\b)|(\bday\b|\bdd\b).*(birth|dob)/, () => dobParts()?.d || ''],
    ['dob month', /(birth|dob).*(month|\bmm\b)|(month|\bmm\b).*(birth|dob)/, () => { const p = dobParts(); return p ? `${p.m}|${MONTHS[+p.m - 1]}` : ''; }],
    ['dob year', /(birth|dob).*(year|yyyy)|(year|yyyy).*(birth|dob)/, () => dobParts()?.y || ''],
    ['date of birth', /date of birth|\bdob\b|birth ?date/, () => V(P, /birth|dob/i)],
    ['gender', /\bgender\b|\bsex\b/, () => V(P, /gender|sex/i)],
    ['category', /\bcategory\b|\bcaste\b|community|reservation|social category/, () => V(P, /category|caste/i), /job|post|exam|\bsub\b|vacancy|applied|application|certificate/],
    ['pwbd', /pwbd|\bpwd\b|disab|divyang|handicap|benchmark/, () => V(P, /pwbd|disab/i)],
    ['nationality', /nationality|citizenship/, () => V(P, /nationality/i) || 'Indian'],
    ['linkedin', /linked ?in/, () => V(null, /linkedin/i)],
    ['github', /git ?hub/, () => V(null, /github/i)],
    ['website', /portfolio|website|personal (site|url)|\bblog\b/, () => V(null, /portfolio|website/i), /linked|git ?hub/],
    ['address line 2', /address (line )?2|address2/, () => ''],
    ['address', /\baddress\b|street|address line/, () => V(P, /permanent address|address/i), /e ?mail|ip address|web/],
    ['pin code', /pin ?code|postal|\bzip\b|\bpin\b/, () => V(P, /pin|postal|zip/i)],
    ['city', /\bcity\b|\btown\b|current location|^location$/, () => V(P, /current city|city/i).split(',')[0].trim(), /birth|exam|centre|center|prefer|choice|job location/],
    ['state', /\bstate\b|province/, () => V(P, /^state/i) || (V(P, /current city|city/i).split(',')[1] || '').trim(), /statement|state bank|status|exam|centre/],
    ['country', /\bcountry\b/, () => 'India', /code|phone/],
    ['current company', /current (company|employer|organi[sz]ation)|present employer|^company$|\bemployer\b/, () => V(X, /current\s*company|employer/i), /previous|past|reference|referr/],
    ['current title', /current (job )?(title|designation|role|position)|present designation|\bdesignation\b|job title/, () => V(X, /designation|title/i), /applied|applying|\bpost\b/],
    ['total experience', /total (work )?experience|years? of experience|experience in years|work experience \(|relevant experience/, () => V(X, /total/i)],
    ['notice period', /notice period|joining time|how soon|availability to join|earliest start|when can you join/, () => V(Q, /notice/i)],
    ['current ctc', /current (ctc|salary|compensation|package|annual)|present (ctc|salary)|\bcctc\b/, () => V(Q, /current\s*ctc|current\s*salary/i)],
    ['expected ctc', /expected (ctc|salary|compensation|package)|salary expectation|desired salary|\bectc\b/, () => V(Q, /expected/i)],
    ['relocation', /relocat|willing to (move|shift)|willing to work (from|at|in) any|open to working (at|in)/, () => yesNo(V(Q, /relocat/i))],
    ['shifts', /\bshifts?\b|night shift|rotational/, () => yesNo(V(Q, /shift/i))],
    ['service bond', /\bbond\b/, () => yesNo(V(Q, /bond/i))],
    ['cover letter / why', /why (do you )?(want|wish|apply|are you interested|join)|why (this|our) (role|company|position|organi)|motivation|why should we|cover letter/,
      () => tailoredFor()?.summary || V(Q, isGov ? /why.*gov/i : /why.*priv/i) || V(Q, /why/i)],
    ['about you', /about (you|yourself)|tell us about|profile summary|\bsummary\b|introduc|describe yourself/, () => tailoredFor()?.summary || V(Q, /about/i)],
    ['strengths', /strength/, () => V(Q, /strength/i)],
    ['weakness', /weakness/, () => V(Q, /weakness/i)],
    ['career goal', /career goal|where do you see|long term goal/, () => V(Q, /career|goal/i)],
    ['skills', /\bskills?\b|key skills|technologies|tech stack/, () => V(X, /^skills?$/i) || V(null, /^skills?$/i), /rate|rating|level|proficien/],
    ['languages', /languages? known|languages you (speak|know)/, () => V(null, /language/i)],
    ['highest qualification', /highest (qualification|education)|education level|\bqualification\b/, () => 'B.Tech', /year|percent|marks|institut|college|universit|board/],
  ];

  function matchRule(d) {
    for (const [id, re, fn, not] of RULES) {
      if (!fn || !re.test(d) || (not && not.test(d))) continue;
      return { id, fn };
    }
    return null;
  }
  function genericLabel(d) {   // custom screening questions: vault label contained in the question
    for (const f of allFields(getVault())) {
      const l = norm(f.label);
      if (l.length >= 6 && !/^(year|board|percentage|school|college|score)$/.test(l) && d.includes(l)) return { id: `vault: ${f.label}`, fn: () => f.value };
    }
    return null;
  }
  // returns {id, value} or null; value may be '' when the vault lacks the data
  function resolve(desc) {
    for (const d of [desc.primary, `${desc.primary} | ${desc.extended}`]) {
      if (!d) continue;
      const edu = getVault() ? eduValue(d) : (LEVELS.some(([, re]) => re.test(d)) ? '' : null);
      if (edu !== null) return { id: 'education', value: edu };
      const r = matchRule(d);
      if (r) return { id: r.id, value: getVault() ? r.fn() : '' };
    }
    if (getVault()) { const g = genericLabel(desc.primary); if (g) return { id: g.id, value: g.fn() }; }
    return null;
  }

  /* ------------------------------------------------------------------ 5) writing values */
  const SYN = [
    ['general', 'gen', 'ur', 'unreserved', 'open', 'gn'], ['obc', 'obc ncl', 'obc-ncl', 'other backward classes'],
    ['sc', 'scheduled caste'], ['st', 'scheduled tribe'], ['ews', 'economically weaker section'],
    ['male', 'm', 'man'], ['female', 'f', 'woman'], ['yes', 'y', 'true'], ['no', 'n', 'false', 'none', 'not applicable', 'na', 'n/a'],
    ['b.tech', 'btech', 'b tech', 'b.e', 'be', 'b.e.', 'bachelor of technology', 'bachelor of engineering', 'b.e./b.tech', 'be/btech', 'b.tech/b.e', 'graduate', 'graduation'],
    ['computer science & engineering', 'computer science and engineering', 'cse', 'computer science', 'cs', 'computer engineering', 'computer science engineering'],
    ['information technology', 'it'], ['india', 'indian'], ['immediate', 'immediately', '0 days'],
  ];
  function candidatesFor(value) {
    const out = new Set(String(value).split('|').map(v => v.trim()).filter(Boolean));
    for (const v of [...out]) {
      const n = norm(v), yn = norm(yesNo(v));
      for (const g of SYN) if (g.some(x => norm(x) === n || norm(x) === yn)) g.forEach(x => out.add(x));
      if (yn !== n) out.add(yn);
    }
    return [...out].map(norm).filter(Boolean);
  }
  function optionScore(text, cands) {
    const t = norm(text);
    if (!t) return 0;
    let best = 0;
    for (const c of cands) {
      if (t === c) return 100;
      if (c.length >= 2 && (new RegExp(`\\b${c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(t) || (t.length >= 3 && c.includes(t)))) best = Math.max(best, 70);
    }
    return best;
  }
  function pickOption(select, value) {
    const cands = candidatesFor(value);
    let best = null, bestScore = 0;
    for (const o of select.options) {
      if (o.disabled || (!o.value && o.index === 0) || /^(--|select|choose|please)/i.test(o.text.trim())) continue;
      const s = Math.max(optionScore(o.text, cands), optionScore(o.value, cands));
      if (s > bestScore) { best = o; bestScore = s; }
    }
    if (!best || bestScore < 60) return false;
    select.value = best.value;
    select.dispatchEvent(new Event('input', { bubbles: true }));
    select.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }
  function formatFor(el, value, desc) {
    let v = String(value);
    if (v.includes('|')) v = v.split('|')[0];                 // month: "05|May" -> "05" for text inputs
    if (el.type === 'date') {
      const m = v.match(/(\d{1,2})\D(\d{1,2})\D(\d{4})/);
      if (m) v = `${m[3]}-${m[2].padStart(2, '0')}-${m[1].padStart(2, '0')}`;
    } else if (/mm ?dd ?yyyy/.test(norm(el.placeholder))) {
      const m = v.match(/(\d{1,2})\D(\d{1,2})\D(\d{4})/);
      if (m) v = `${m[2].padStart(2, '0')}/${m[1].padStart(2, '0')}/${m[3]}`;
    } else if (/dd ?mm ?yyyy/.test(norm(el.placeholder)) && /\//.test(el.placeholder)) {
      v = v.replace(/(\d{1,2})\D(\d{1,2})\D(\d{4})/, (_, d, m, y) => `${d.padStart(2, '0')}/${m.padStart(2, '0')}/${y}`);
    }
    if (el.type === 'number') v = num(v);
    if (el.type === 'tel' || /phone|mobile/.test(desc.primary)) {
      const digits = v.replace(/\D/g, '');
      if (el.maxLength === 10 || /10 digit/.test(desc.extended)) v = digits.slice(-10);
    }
    if (el.maxLength > 0 && v.length > el.maxLength) v = v.slice(0, el.maxLength);
    return v;
  }
  function setValue(el, value) {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    el.focus({ preventScroll: true });
    if (setter) setter.call(el, value); else el.value = value;   // native setter keeps React/Angular in sync
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.blur();
  }

  /* ------------------------------------------------------------------ 6) scanning + filling */
  const FILLABLE = 'input:not([type]),input[type=text],input[type=email],input[type=tel],input[type=number],input[type=date],input[type=url],input[type=search],textarea,select';
  const visible = el => !!(el.offsetParent || el.getClientRects().length) && !el.disabled && !el.readOnly;
  const isEmpty = el => el.tagName === 'SELECT'
    ? (el.selectedIndex <= 0 || /^(--|select|choose|please)/i.test(el.options[el.selectedIndex]?.text.trim() || ''))
    : !String(el.value || '').trim();
  const inPanel = el => el.closest('#jobradar-autofill-host');

  function scan() {
    const fields = [];
    for (const el of document.querySelectorAll(FILLABLE)) {
      if (!visible(el) || inPanel(el) || /^cc-/.test(el.autocomplete || '')) continue;
      const desc = describe(el);
      if (SENSITIVE.test(desc.primary) || SENSITIVE.test(desc.extended.slice(0, 80))) continue;
      const r = resolve(desc);
      if (r) fields.push({ el, desc, rule: r.id, value: r.value });
    }
    // radio groups (gender, category, yes/no questions)
    const groups = new Map();
    for (const r of document.querySelectorAll('input[type=radio]')) {
      if (!visible(r) || inPanel(r) || !r.name) continue;
      if (!groups.has(r.name)) groups.set(r.name, []);
      groups.get(r.name).push(r);
    }
    for (const radios of groups.values()) {
      const box = radios[0].closest('fieldset, [role=radiogroup], .form-group, .field, li, tr') || radios[0].parentElement?.parentElement;
      const question = norm(`${box?.querySelector('legend')?.innerText || ''} ${box?.getAttribute?.('aria-label') || ''} ${textOf(box, 300)} ${radios[0].name}`);
      if (SENSITIVE.test(question)) continue;
      const r = resolve({ primary: question, extended: '' });
      if (r) fields.push({ radios, desc: { primary: question, extended: '' }, rule: r.id, value: r.value });
    }
    return fields;
  }

  const undoStack = [];
  const touched = new WeakSet();
  function radioLabel(r) {
    return `${r.id ? textOf(document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) : ''} ${textOf(r.closest('label'))} ${r.getAttribute('aria-label') || ''} ${r.value}`;
  }
  function mark(el, rule) {
    el.dataset.jrPrevOutline = el.style.outline || '';
    el.style.outline = '2px solid #6366f1';
    el.style.outlineOffset = '1px';
    el.title = `Filled by JobRadar (${rule})`;
  }
  function fillPage({ overwrite = false, quiet = false } = {}) {
    if (!getVault()) { if (!quiet) openPanel(); return 0; }
    const changes = [];
    let skippedEmpty = 0;
    for (const f of scan()) {
      if (!f.value) { skippedEmpty++; continue; }
      if (f.radios) {
        if (f.radios.some(r => r.checked) && !overwrite) continue;
        const cands = candidatesFor(f.value);
        let best = null, bestScore = 0;
        for (const r of f.radios) { const s = optionScore(radioLabel(r), cands); if (s > bestScore) { best = r; bestScore = s; } }
        if (best && bestScore >= 60) {
          const prev = f.radios.find(r => r.checked) || null;
          best.click();
          changes.push({ radio: best, prev });
          mark(best, f.rule);
        }
        continue;
      }
      const el = f.el;
      if ((!isEmpty(el) && !overwrite) || touched.has(el)) continue;
      const prev = el.value;
      let ok = true;
      if (el.tagName === 'SELECT') ok = pickOption(el, f.value);
      else setValue(el, formatFor(el, f.value, f.desc));
      if (ok) { changes.push({ el, prev }); touched.add(el); mark(el, f.rule); }
    }
    if (changes.length) undoStack.push(changes);
    if (!quiet) toast(changes.length
      ? `Filled ${changes.length} field${changes.length > 1 ? 's' : ''}. Check them before submitting.${skippedEmpty ? ` ${skippedEmpty} matched but your vault has no value.` : ''}`
      : `Nothing to fill${skippedEmpty ? `: ${skippedEmpty} recognised field(s) have no value in your vault` : ' (fields already filled or not recognised)'}.`);
    refreshBadge();
    return changes.length;
  }
  function undo() {
    const changes = undoStack.pop();
    if (!changes) return toast('Nothing to undo');
    for (const c of changes) {
      const el = c.el || c.radio;
      if (c.el) { if (el.tagName === 'SELECT') { el.value = c.prev; el.dispatchEvent(new Event('change', { bubbles: true })); } else setValue(el, c.prev); touched.delete(el); }
      if (c.radio) { if (c.prev) c.prev.click(); else c.radio.checked = false; }
      el.style.outline = el.dataset.jrPrevOutline || '';
      el.removeAttribute('title');
    }
    toast(`Restored ${changes.length} field(s)`);
  }

  /* ------------------------------------------------------------------ 7) UI (shadow DOM, isolated from the page's CSS) */
  let host, root, panelOpen = false;
  const autoKey = `auto:${location.hostname}`;
  function ensureUI() {
    if (host) return;
    host = document.createElement('div');
    host.id = 'jobradar-autofill-host';
    host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;';
    root = host.attachShadow({ mode: 'closed' });
    root.innerHTML = `<style>
      *{box-sizing:border-box;font:13px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
      .fab{width:48px;height:48px;border-radius:50%;border:0;background:#4f46e5;color:#fff;font-weight:700;box-shadow:0 4px 14px rgba(0,0,0,.25);cursor:pointer;position:relative}
      .badge{position:absolute;top:-4px;right:-4px;background:#10b981;color:#fff;border-radius:10px;padding:0 6px;font-size:11px;line-height:18px}
      .panel{position:absolute;right:0;bottom:60px;width:320px;max-height:70vh;overflow:auto;background:#fff;color:#0f172a;border:1px solid #e2e8f0;border-radius:14px;box-shadow:0 10px 30px rgba(0,0,0,.2);padding:14px}
      @media (prefers-color-scheme:dark){.panel{background:#0f172a;color:#e2e8f0;border-color:#334155}.field{border-color:#334155!important}input{background:#1e293b!important;color:#e2e8f0!important;border-color:#334155!important}}
      h3{margin:0 0 4px;font-size:14px;font-weight:700} .muted{color:#64748b;font-size:12px} .row{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}
      button.b{border:1px solid #cbd5e1;background:transparent;color:inherit;border-radius:9px;padding:7px 10px;cursor:pointer}
      button.p{background:#4f46e5;border-color:#4f46e5;color:#fff;font-weight:600}
      input{width:100%;border:1px solid #cbd5e1;border-radius:9px;padding:7px 9px;margin-top:8px;background:#fff;color:#0f172a}
      label.c{display:flex;gap:6px;align-items:center;margin-top:8px;font-size:12px} label.c input{width:auto;margin:0}
      .field{display:block;width:100%;text-align:left;border:0;border-top:1px solid #e2e8f0;background:none;color:inherit;padding:6px 2px;cursor:pointer}
      .field b{display:block;font-size:11px;color:#64748b;font-weight:600} .err{color:#dc2626;font-size:12px;margin-top:6px}
      .toast{position:absolute;right:0;bottom:60px;width:300px;background:#0f172a;color:#fff;border-radius:10px;padding:9px 12px;box-shadow:0 6px 20px rgba(0,0,0,.3)}
    </style><div id="pn"></div><div id="ts"></div><button class="fab" id="fab" title="JobRadar Autofill">JR<span class="badge" id="bd" hidden></span></button>`;
    root.getElementById('fab').addEventListener('click', () => (panelOpen ? closePanel() : openPanel()));
    document.documentElement.appendChild(host);
  }
  let toastTimer;
  function toast(msg) {
    ensureUI();
    const ts = root.getElementById('ts');
    ts.innerHTML = `<div class="toast"></div>`;
    ts.firstChild.textContent = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { ts.innerHTML = ''; }, 4500);
  }
  function refreshBadge() {
    if (!root) return;
    const n = scan().filter(f => f.radios ? !f.radios.some(r => r.checked) : isEmpty(f.el)).length;
    const bd = root.getElementById('bd');
    bd.hidden = !n; bd.textContent = n;
  }
  function closePanel() { panelOpen = false; root.getElementById('pn').innerHTML = ''; }
  function openPanel() {
    ensureUI();
    panelOpen = true;
    const pn = root.getElementById('pn');
    const st = vaultStatus(), stored = S.get('vault', null);
    const auto = S.get(autoKey, false);
    const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    let body = '';
    if (st === 'none') {
      body = `<p class="muted">No vault in this browser yet. Open <a href="${APP.origin}${APP.path}?tab=vault" target="_blank" rel="noopener">JobRadar → Vault</a>
        in this browser, unlock it, and tap <b>Send vault to autofill</b>.</p>`;
    } else if (st === 'locked') {
      body = `<p class="muted">Vault synced ${h(new Date(stored.at).toLocaleString())}. It is encrypted.</p>
        <form id="uf"><input id="pw" type="password" placeholder="JobRadar passphrase" autocomplete="off">
        <label class="c"><input id="rm" type="checkbox"> Remember for ${REMEMBER_MIN} min (keeps a decrypted copy in Tampermonkey storage until then)</label>
        <div class="row"><button class="b p" type="submit">Unlock</button></div><div class="err" id="er"></div></form>`;
    } else {
      const v = getVault(), tl = v?.tailored || [];
      body = `<p class="muted">${allFields(v).length} vault fields ready. Fills empty fields only; never submits.</p>
        <div class="row"><button class="b p" id="fill">Fill this page</button><button class="b" id="over">Fill + overwrite</button><button class="b" id="undo">Undo</button></div>
        <label class="c"><input id="auto" type="checkbox" ${auto ? 'checked' : ''}> Auto-fill empty fields on ${h(location.hostname)}</label>
        ${tl.length || v?.resume?.master ? `<div class="row"><select id="tsel" style="flex:1;border:1px solid #cbd5e1;border-radius:9px;padding:6px;background:transparent;color:inherit">
          ${v?.resume?.master ? '<option value="-1">Master resume</option>' : ''}${tl.map((t, i) => `<option value="${i}">${h((t.title || '').slice(0, 40))} · ${h((t.org || '').split(' - ')[0])}</option>`).join('')}
          </select><button class="b" id="tcopy">Copy resume</button></div>` : ''}
        <input id="q" placeholder="Find a vault field to copy (e.g. roll, CGPA)">
        <div id="list"></div>
        <div class="row"><button class="b" id="lock">${stored?.format === 'encrypted' ? 'Lock' : 'Close'}</button></div>`;
    }
    pn.innerHTML = `<div class="panel"><h3>JobRadar Autofill</h3>${body}</div>`;
    const $p = id => root.getElementById(id);
    $p('uf')?.addEventListener('submit', async e => {
      e.preventDefault();
      $p('er').textContent = 'Unlocking…';
      try { await unlock($p('pw').value, $p('rm').checked); openPanel(); refreshBadge(); }
      catch (err) { $p('er').textContent = err.message; }
    });
    $p('fill')?.addEventListener('click', () => fillPage());
    $p('over')?.addEventListener('click', () => { if (confirm('Overwrite fields that already have a value?')) fillPage({ overwrite: true }); });
    $p('undo')?.addEventListener('click', undo);
    $p('auto')?.addEventListener('change', e => { S.set(autoKey, e.target.checked); toast(e.target.checked ? `Auto-fill on for ${location.hostname}` : 'Auto-fill off'); });
    $p('lock')?.addEventListener('click', () => { lock(); closePanel(); toast('Locked'); });
    $p('tcopy')?.addEventListener('click', () => {
      const v = getVault(), i = +$p('tsel').value;
      const text = i < 0 ? v.resume.master : v.tailored[i]?.text;
      if (text) { GM_setClipboard(text, 'text'); toast('Resume copied'); }
    });
    const renderList = () => {
      const q = norm($p('q')?.value || '');
      const items = allFields(getVault()).filter(f => !q || norm(`${f.section} ${f.label} ${f.value}`).includes(q)).slice(0, q ? 30 : 8);
      $p('list').innerHTML = items.map((f, i) => `<button class="field" data-i="${i}"><b>${h(f.section)} · ${h(f.label)}</b>${h(f.value.slice(0, 120))}</button>`).join('');
      $p('list').querySelectorAll('.field').forEach(btn => btn.addEventListener('click', () => {
        GM_setClipboard(items[+btn.dataset.i].value, 'text'); toast(`${items[+btn.dataset.i].label} copied`);
      }));
    };
    if ($p('q')) { $p('q').addEventListener('input', renderList); renderList(); }
  }

  /* ------------------------------------------------------------------ 8) boot */
  GM_registerMenuCommand('JobRadar: fill this page', () => fillPage());
  GM_registerMenuCommand('JobRadar: open panel', () => openPanel());
  GM_registerMenuCommand('JobRadar: lock (forget unlocked copy)', () => { lock(); toast('Locked'); });
  GM_registerMenuCommand('JobRadar: remove synced vault from this browser', () => {
    if (confirm('Remove the JobRadar vault copy from this browser?')) { S.del('vault'); lock(); toast('Removed'); }
  });

  function maybeShow() {
    const fields = scan();
    if (fields.length >= 2 || (ATS_HOSTS.test(location.hostname) && document.querySelector(FILLABLE))) {
      ensureUI();
      refreshBadge();
      if (S.get(autoKey, false) && getVault()) fillPage({ quiet: true });
    }
  }
  let timer;
  const observer = new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(maybeShow, 1200); });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  maybeShow();
})();
