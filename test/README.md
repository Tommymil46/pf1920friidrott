# Tester

Portar och miljövariabler: alla svitar har förvalda portar (8096, 8099, 8093, 9099) som kan
bytas utan kodändring – `PORT` för sviten och servern, `BAS` för hela adressen, `FEJK_PORT` för
låtsas-GitHub (både `fejk-github.mjs` och `worker/test`), `URL_ACTIONS`/`URL_GREN` för pages-testet.
Testa på lediga portar om de förvalda är upptagna.

Kräver `npm install` både i repots rot (Playwright) och i `server/`, samt
`npx playwright install chromium` – eller `CHROMIUM=/sökväg/till/chrome`
om Chromium redan finns på maskinen.

## API-test mot en låtsas-GitHub

Testar inloggning, sparning, konflikthantering, historik, återställning,
uppladdning och spärren mot lösenordsgissning – utan att röra riktiga GitHub.

```bash
node test/fejk-github.mjs &                       # låtsas-GitHub på :9099 (FEJK_PORT=… ändrar)
DATA_DIR=/tmp/pf-test JWT_SECRET=hemlig PORT=8096 \
  GITHUB_API=http://127.0.0.1:9099 GITHUB_OWNER=Tommymil46 \
  GITHUB_REPO=pf1920friidrott GITHUB_TOKEN=fejk KRAV_LOSENORDSBYTE=1 \
  WEB_DIR=web CONTENT_DIR=content node server/src/index.js &
bash test/api-test.sh
```

`KRAV_LOSENORDSBYTE=1` slår på spärren så att testerna kan verifiera den.
Standardläget (avstängt) testas separat, se nedan.

## Webbtest

`test/webb-test.mjs` kör inloggning och lösenordsbyte mot en server utan
GitHub-koppling på port 8099 (`PORT=…`) – starta den med `KRAV_LOSENORDSBYTE=1` också.
`test/e2e.mjs` kör hela redigeringsflödet – redigera, ladda upp bild, nytt
block, flytta, ta bort, historik, återställ – mot servern på port 8096 ovan.

```bash
DATA_DIR=/tmp/pf-webb JWT_SECRET=test PORT=8099 KRAV_LOSENORDSBYTE=1 \
  WEB_DIR=web CONTENT_DIR=content node server/src/index.js &
npm run test:webb   # annan port: PORT=8097 npm run test:webb (samma port som servern)
SP=/tmp npm run test:e2e
node test/arkiv-test.mjs
```

## Standardläget (lösenordsbyte avstängt)

`test/standardlage-test.sh` verifierar motsatsen: att ledarna kan redigera
direkt med kontonamnet som lösenord när `KRAV_LOSENORDSBYTE` **inte** är satt
– det normala läget under uppbyggnaden.

```bash
DATA_DIR=/tmp/pf-standard JWT_SECRET=hemlig PORT=8093 \
  GITHUB_API=http://127.0.0.1:9099 GITHUB_OWNER=Tommymil46 \
  GITHUB_REPO=pf1920friidrott GITHUB_TOKEN=fejk \
  WEB_DIR=web CONTENT_DIR=content node server/src/index.js &
bash test/standardlage-test.sh
```

## Publiceringslägen

`test/pages-test.mjs` kontrollerar att sidan fungerar både när den publiceras
via GitHub Actions (`web/` i roten) och direkt från grenen (appen under
`/web/`). Starta två statiska servrar först:

```bash
python3 -m http.server 8095 --directory .            # grenläge
mkdir -p /tmp/site && cp -r web/. /tmp/site/ \
  && mkdir -p /tmp/site/content && cp -r content/. /tmp/site/content/
python3 -m http.server 8094 --directory /tmp/site    # Actions-läge
node test/pages-test.mjs
```

## Obs

Sviterna byter lösenord på ledarkontona. Starta om servern med en tom
`DATA_DIR` mellan körningarna, annars misslyckas inloggningen andra gången.

## Innehållstestet

`node test/innehall-test.mjs [rotkatalog]` kontrollerar `content/` och `web/`: att alla
bild-/uploadsreferenser finns, att schemats ansvariga (och passens `ansvarigaLedare`) finns
bland ledarkontona (`LEDARE` i `worker/wrangler.toml`) – liksom momentens fritextfält `ansvarig` –, att veckonumret stämmer med datumet
(annan veckodag än söndag kräver en notering), att lekarnas id är unika och namnen börjar med
versal, samt att inga e-postadresser, telefonnummer eller personnummer publiceras. Kräver
ingen server, inga beroenden och är inte datumberoende.

Okända namn i ansvariga är **varningar** (exit 0) som standard, eftersom fritext som "Anna & Eric",
"Alla ledare" eller en gästtränare är normalt och inte ska stoppa publiceringen; med `--strikt` ger
varningar också exit 1 (nattkontrollen kör så). Trasig JSON, saknade filer, dubblett-id, veckonummer
och personuppgifter är alltid fel. Telefonmönstren kräver svensk form (07x…, +46…, riktnummer-nummer),
så träningstext som "Bana 0 20 40 60 m" larmar inte; i JSON anges vägen, t.ex.
`pass/lopning.json moment[3].text`. `node test/innehall-egentest.mjs` testar själva testet. Körs i `.github/workflows/pages.yml`
före publicering tillsammans med leklänkstestet.

## Nattkontroll

`test/natt-kontroll.py` (`/usr/bin/python3`, bara standardbiblioteket) körs av launchd 05:25
(`launchd/com.hallenkvist.pf1920-koll.plist`, installeras för hand; skapa `out/` först).
Den läser `origin/main` efter `git fetch` – alltså det ledarna sparat via ledartjänsten – och
lägger fynd som punkter med prefixet "PF 19/20: " i HA-listan `todo.mil46_privat`
(token ur `~/.config/hallenkvist/ha.env`, skrivs aldrig ut):

* schemat saknar ett ej inställt tillfälle med pass inom 14 dagar,
* ett ej inställt tillfälle inom 7 dagar saknar ansvariga ledare,
* den publicerade sidan (`version.txt`) ligger efter `main` med mer än 2 timmar,
* `test/innehall-test.mjs --strikt` mot `origin/main` slutar med fel eller varningar (HA-punkten
  innehåller bara antal; detaljerna ligger i `out/natt.log`).

Schemaslut-punkten är en per uppehåll (nyckel = senaste planerade tillfällets datum). Alla
git-anrop har 60 s timeout och felet bär med sig git:s stderr.

Dubbletter undviks mot listan och mot `out/kontroll-state.json` (en avbockad punkt kommer
inte tillbaka samma vecka). `out/kontroll-status.json` visar senaste körningen; är HA nere blir
`ok` falskt och exit 1 utan att state uppdateras.

```bash
/usr/bin/python3 test/natt-kontroll.py --torr             # visar vad som skulle läggas in, ändrar ingenting
/usr/bin/python3 -m unittest test/test_natt_kontroll.py   # enhetstest med låtsad HA och HTTP
```

## Leklänkar

`node test/leklankar-test.mjs` (eller `npm run test:leklankar`) testar
matchningen av lekar i passtexter. Kräver ingen server.
