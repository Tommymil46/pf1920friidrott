/* Datakontroll av det som publiceras (content/ och web/). Kräver ingen server,
   inga beroenden och är inte datumberoende – "idag" används aldrig.

   Kontrollerar:
     1. alla bild-/uploads-referenser i innehållet pekar på filer som finns
     2. schemats ansvariga (och passens ansvarigaLedare) finns bland ledarkontona
        (LEDARE i worker/wrangler.toml), liksom momentens fritextfält "ansvarig"
        (delas på komma och "och").
     3. veckonumret stämmer med datumet (ISO-vecka); annan veckodag än söndag
        kräver en notering
     4. lekarnas id är unika
     5. alla leknamn börjar med versal (web/js/leklankar.js länkar bara sådana)
     6. inga e-postadresser, telefonnummer eller personnummer i content/ och web/

   Användning: node test/innehall-test.mjs [rotkatalog]   (förval: repots rot) */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROT = path.resolve(process.argv[2] || fileURLToPath(new URL('..', import.meta.url)));
const fel = [];
const antalKollar = { n: 0 };
const kolla = (villkor, text) => { antalKollar.n++; if (!villkor) fel.push(text); };
const rel = (f) => path.relative(ROT, f);

function filer(dir, ut = []) {
  if (!fs.existsSync(dir)) return ut;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) filer(p, ut); else ut.push(p);
  }
  return ut;
}
const lasJson = (f) => JSON.parse(fs.readFileSync(f, 'utf8'));

/* ---- 1. Referenser till uppladdade filer ---- */
function strangar(v, ut = []) {
  if (typeof v === 'string') ut.push(v);
  else if (Array.isArray(v)) v.forEach(x => strangar(x, ut));
  else if (v && typeof v === 'object') Object.values(v).forEach(x => strangar(x, ut));
  return ut;
}
const jsonFiler = filer(path.join(ROT, 'content')).filter(f => f.endsWith('.json'));
kolla(jsonFiler.length > 0, 'hittade inga JSON-filer under content/');
for (const f of jsonFiler) {
  let data;
  try { data = lasJson(f); } catch (e) { kolla(false, rel(f) + ': ogiltig JSON (' + e.message + ')'); continue; }
  for (const s of strangar(data)) {
    const m = s.match(/^(?:\.?\/)?(content\/uploads\/[^?#\s]+)/);
    if (!m) continue;
    const mal = path.join(ROT, decodeURIComponent(m[1]));
    kolla(fs.existsSync(mal), rel(f) + ': refererar ' + m[1] + ' som saknas');
  }
}

/* ---- 2. Ansvariga finns bland ledarkontona ---- */
function ledarkonton() {
  const toml = fs.readFileSync(path.join(ROT, 'worker/wrangler.toml'), 'utf8');
  const m = toml.match(/^\s*LEDARE\s*=\s*"([^"]+)"/m);
  if (!m) return null;
  return m[1].split(',').map(s => s.trim()).filter(Boolean);
}
const konton = ledarkonton();
kolla(konton && konton.length > 0, 'hittar inte LEDARE (ledarkontona) i worker/wrangler.toml');
const schema = lasJson(path.join(ROT, 'content/schema.json'));
const tillfallen = schema.tillfallen || [];
kolla(tillfallen.length > 0, 'schemat saknar tillfällen');
const kontoLagre = new Set((konton || []).map(s => s.toLowerCase()));
for (const t of tillfallen) {
  for (const a of t.ansvariga || []) {
    kolla(kontoLagre.has(String(a).toLowerCase()), `schemat vecka ${t.vecka} (${t.datum}): ansvarig "${a}" finns inte bland ledarkontona (${(konton || []).join(', ')})`);
  }
}

for (const f of filer(path.join(ROT, 'content/pass')).filter(f => f.endsWith('.json'))) {
  for (const a of lasJson(f).ansvarigaLedare || []) {
    kolla(kontoLagre.has(String(a).toLowerCase()), `${rel(f)}: ansvarigaLedare "${a}" finns inte bland ledarkontona`);
  }
  /* Momentens fritextfält "ansvarig": namn skilda med komma eller "och". */
  for (const m of lasJson(f).moment || []) {
    for (const namn of String(m.ansvarig || '').split(/\s*,\s*|\s+och\s+/i).map(x => x.trim()).filter(Boolean)) {
      kolla(kontoLagre.has(namn.toLowerCase()), `${rel(f)}: moment "${m.id}": ansvarig "${namn}" finns inte bland ledarkontona`);
    }
  }
}

/* ---- 3. Veckonummer och veckodag ---- */
function isoVecka(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const dag = dt.getUTCDay() || 7;            // mån=1 … sön=7
  dt.setUTCDate(dt.getUTCDate() + 4 - dag);   // torsdagen i samma vecka
  const arStart = Date.UTC(dt.getUTCFullYear(), 0, 1);
  return { vecka: Math.ceil(((dt - arStart) / 86400000 + 1) / 7), veckodag: dag };
}
for (const t of tillfallen) {
  const ok = /^\d{4}-\d{2}-\d{2}$/.test(t.datum || '');
  kolla(ok, `schemat vecka ${t.vecka}: ogiltigt datum "${t.datum}"`);
  if (!ok) continue;
  const { vecka, veckodag } = isoVecka(t.datum);
  kolla(vecka === t.vecka, `schemat: ${t.datum} är vecka ${vecka}, inte ${t.vecka}`);
  kolla(veckodag === 7 || String(t.notering || '').trim() !== '',
    `schemat vecka ${t.vecka} (${t.datum}): avvikande veckodag (inte söndag) utan notering`);
}

/* ---- 4–5. Lekar ---- */
const lekar = lasJson(path.join(ROT, 'content/lekar.json')).lekar || [];
const sedda = new Set();
for (const l of lekar) {
  kolla(!!l.id && !sedda.has(l.id), `lekar: id "${l.id}" saknas eller förekommer flera gånger`);
  sedda.add(l.id);
  kolla(/^\p{Lu}/u.test(String(l.namn || '').normalize('NFC')), `lekar: namnet "${l.namn}" (${l.id}) börjar inte med versal`);
}

/* ---- 6. Inga personuppgifter i det som publiceras ---- */
/* CSS hoppas över (bara siffror och färgkoder); i SVG granskas enbart texten mellan taggarna,
   inte koordinater och andra attribut. */
const TEXT = /\.(json|html|js|mjs|svg|md|txt|xml)$/i;
const MONSTER = [
  ['e-postadress', /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g],
  ['telefonnummer', /(?<![\d.])(?:\+46|0046|0)[\s-]?\d{1,3}(?:[\s-]?\d{2,3}){2,3}(?![\d])/g],
  ['personnummer', /(?<!\d)(?:\d{2})?\d{6}[-+]\d{4}(?!\d)/g]
];
for (const f of [...filer(path.join(ROT, 'content')), ...filer(path.join(ROT, 'web'))].filter(f => TEXT.test(f))) {
  let text = fs.readFileSync(f, 'utf8');
  if (/\.svg$/i.test(f)) text = text.replace(/<[^>]*>/g, m => m.replace(/[^\n]/g, ' '));
  for (const [typ, re] of MONSTER) {
    for (const m of text.matchAll(re)) {
      /* Visa bara typ och plats – själva uppgiften skrivs inte ut. */
      const rad = text.slice(0, m.index).split('\n').length;
      kolla(false, `${rel(f)}:${rad}: ser ut som ${typ}`);
    }
  }
}
kolla(true, '');

console.log(`${antalKollar.n - 1} kontroller`);
if (fel.length) {
  console.log(fel.map(f => '  FEL  ' + f).join('\n'));
  console.log('misslyckade:', fel.length);
  process.exit(1);
}
console.log('  OK   innehållet är i ordning');
