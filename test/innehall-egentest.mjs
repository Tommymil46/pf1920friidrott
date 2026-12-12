/* Test av innehall-test.mjs själv: varningar/fel/exitkoder, namnkontroller och personuppgiftsmönster.
   Kopierar content/, web/ och worker/wrangler.toml till en tillfällig katalog och ändrar där.
   Kräver ingen server.   node test/innehall-egentest.mjs */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const REPO = fileURLToPath(new URL('..', import.meta.url));
const TEST = path.join(REPO, 'test', 'innehall-test.mjs');
let fel = 0;
const lika = (namn, ok, extra = '') => { if (!ok) { fel++; console.log('  FEL  ' + namn + ' ' + extra); } else console.log('  OK   ' + namn); };

function kopia() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'pf-innehall-'));
  fs.cpSync(path.join(REPO, 'content'), path.join(d, 'content'), { recursive: true });
  fs.cpSync(path.join(REPO, 'web'), path.join(d, 'web'), { recursive: true });
  fs.mkdirSync(path.join(d, 'worker'));
  fs.copyFileSync(path.join(REPO, 'worker/wrangler.toml'), path.join(d, 'worker/wrangler.toml'));
  return d;
}
const andra = (d, rel, fn) => { const p = path.join(d, rel); const j = JSON.parse(fs.readFileSync(p, 'utf8')); fn(j); fs.writeFileSync(p, JSON.stringify(j)); };
const kor = (d, ...flaggor) => { const r = spawnSync(process.execPath, [TEST, d, ...flaggor], { encoding: 'utf8' }); return { rc: r.status, ut: r.stdout + r.stderr }; };
/* Ett moment i passet för löpning att ändra i. */
const moment = (j, i = 0) => j.moment[i];

let d = kopia();
let r = kor(d);
lika('orört innehåll: exit 0', r.rc === 0, r.ut);
lika('orört innehåll, --strikt: exit 0', kor(d, '--strikt').rc === 0);

// Namn i fritext: varning som standard, fel med --strikt
andra(d, 'content/pass/kast.json', j => { moment(j).ansvarig = 'Anna & Eric, Alla ledare, Gästtränaren'; });
r = kor(d);
lika('okända namn i moment: exit 0 men VARNING', r.rc === 0 && /VARNING.*Gästtränaren/.test(r.ut) && !/  FEL /.test(r.ut), r.ut);
r = kor(d, '--strikt');
lika('okända namn med --strikt: exit 1', r.rc === 1 && /VARNING/.test(r.ut), r.ut);
andra(d, 'content/schema.json', j => { j.tillfallen[0].ansvariga = ['Gästtränare']; });
r = kor(d);
lika('okänd ansvarig i schemat: bara varning', r.rc === 0 && /VARNING.*schemat/.test(r.ut), r.ut);

// Hårda fel
d = kopia();
andra(d, 'content/lekar.json', j => { j.lekar[1].id = j.lekar[0].id; });
lika('dubblett-id: exit 1', kor(d).rc === 1);
d = kopia();
andra(d, 'content/pass/kast.json', j => { moment(j).bilder = [{ url: 'content/uploads/finns-inte.png' }]; });
lika('saknad bild: exit 1', kor(d).rc === 1);
d = kopia();
fs.writeFileSync(path.join(d, 'content/pass/kast.json'), '{trasig');
lika('trasig JSON: exit 1', kor(d).rc === 1);

// Personuppgifter / telefonmönster
d = kopia();
andra(d, 'content/pass/kast.json', j => { moment(j).text = 'Bana 0 20 40 60 m. Tider: 0-10-20 s. 08-10 min. 05 10 15 20 25 30 35. 100 200 300 400 500. Vecka 2026-09-06.'; });
r = kor(d);
lika('träningstext med siffror larmar inte', r.rc === 0 && !/telefon/.test(r.ut), r.ut);
for (const [namn, text] of [['mobil med bindestreck', 'Ring 070-123 45 67'], ['mobil utan mellanrum', '0701234567'],
                            ['riktnummer', 'Kansliet 08-123 456 78'], ['+46', '+46 70 123 45 67']]) {
  d = kopia();
  andra(d, 'content/pass/kast.json', j => { moment(j).text = text; });
  r = kor(d);
  lika('telefonnummer fångas: ' + namn, r.rc === 1 && /telefonnummer/.test(r.ut), r.ut);
  lika('  numret skrivs inte ut', !/123/.test(r.ut.replace(/finns inte|moment\[\d+\]/g, '')), r.ut);
  if (namn === 'mobil med bindestreck') lika('  JSON-väg i rapporten', /pass\/kast\.json moment\[0\]\.text/.test(r.ut), r.ut);
}
d = kopia();
andra(d, 'content/pass/kast.json', j => { moment(j).text = 'Mejla a.b@exempel.se, pnr 800101-1234'; });
r = kor(d);
lika('e-post och personnummer fångas', r.rc === 1 && /e-postadress/.test(r.ut) && /personnummer/.test(r.ut), r.ut);

console.log(fel ? 'misslyckade: ' + fel : 'alla ok');
process.exit(fel ? 1 : 0);
