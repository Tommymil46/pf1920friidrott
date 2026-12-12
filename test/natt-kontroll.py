#!/usr/bin/python3
"""Nattkontroll för Friidrott PF 19/20: lägger punkter i HA-listan todo.mil46_privat.

  natt-kontroll.py          normal körning (lägger in punkter, skriver out/kontroll-state.json och out/kontroll-status.json)
  natt-kontroll.py --torr   skriver bara ut vad som skulle läggas in (inget till HA, ingen state/status)

Kontroller (alla läser origin/main efter `git fetch`, alltså det som ledarna sparat via ledartjänsten,
inte det som råkar ligga i arbetskopian):
  schema_framat   finns ett ej inställt tillfälle med pass inom 14 dagar?
  schema_ledare   har ett ej inställt tillfälle inom 7 dagar ansvariga ledare?
  pages_aktuell   har den publicerade sidan (version.txt) samma commit som origin/main (eller senaste
                  commit som berör publiceringen)? Larmar först när den commiten är äldre än 2 timmar.
  innehall        node test/innehall-test.mjs --strikt mot origin/main; larmar om exit != 0 (fel eller okända namn).
                  HA-punkten innehåller bara antal; detaljerna ligger i out/natt.log.

Bara standardbiblioteket (python3 3.9). HA-token läses vid körning ur ~/.config/hallenkvist/ha.env
och skrivs aldrig ut. Utdata (state, status, logg) hamnar i out/, som är gitignorerad.
"""
import datetime, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, urllib.request
from dataclasses import dataclass

REPO = os.environ.get("PF_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get("PF_OUT") or os.path.join(REPO, "out")
ENV_FILE = os.path.expanduser("~/.config/hallenkvist/ha.env")
TODO = "todo.mil46_privat"
PREFIX = "PF 19/20: "
PAGES_URL = "https://tommymil46.github.io/pf1920friidrott/version.txt"
GREN = "origin/main"
PUBLICERAR = ["web", "content", ".github/workflows/pages.yml"]  # sökvägar som utlöser pages.yml

FRAMAT_DAGAR = 14
LEDARE_DAGAR = 7
PAGES_TOLERANS = 2 * 3600  # sekunder som Pages får på sig efter en commit


@dataclass
class Punkt:
    nyckel: str
    text: str
    lik: str = None  # delsträng som räknas som dubblett i HA-listan även om siffrorna skiljer


# ---------- git / http (byts ut i testerna) ----------
GIT_TIMEOUT = 60
_git_stderr = ""  # stderr från senaste misslyckade git-anrop (utan inloggningsdelar i adresser)


def git(*a, text=True):
    global _git_stderr
    try:
        r = subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=text, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        _git_stderr = "tidsgräns (%d s)" % GIT_TIMEOUT
        return 124, "" if text else b""
    err = r.stderr if text else r.stderr.decode("utf-8", "replace")
    _git_stderr = re.sub(r"://[^@/\s]+@", "://", err).strip()[:200] if r.returncode else ""
    return r.returncode, r.stdout


def _gitfel(vad):
    return "%s misslyckades%s" % (vad, ": " + _git_stderr if _git_stderr else "")


_cache = None  # sätts av kor(): hämtningen från GitHub görs en gång per körning


def hamta():
    """git fetch en gång per körning; ett misslyckande kastas vid varje kontroll som behöver det."""
    if _cache is None:
        return _hamta_nu()
    if "fetch" not in _cache:
        try:
            _hamta_nu()
            _cache["fetch"] = None
        except Exception as e:
            _cache["fetch"] = e
    if _cache["fetch"] is not None:
        raise _cache["fetch"]


def _hamta_nu():
    rc, _ = git("fetch", "-q")
    if rc != 0:
        raise RuntimeError(_gitfel("git fetch"))


def schema_json():
    hamta()
    rc, ut = git("show", "%s:content/schema.json" % GREN)
    if rc != 0:
        raise RuntimeError(_gitfel("git show content/schema.json ur %s" % GREN))
    return json.loads(ut)


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "pf1920-nattkontroll", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


# ---------- schemat ----------
def _tillfallen(idag):
    """(datum, rad) för ej inställda tillfällen med pass, fr.o.m. idag, i datumordning."""
    ut = []
    for t in schema_json().get("tillfallen", []):
        try:
            d = datetime.date.fromisoformat(t["datum"])
        except (KeyError, ValueError):
            continue
        if not t.get("installt") and t.get("pass") and d >= idag:
            ut.append((d, t))
    return sorted(ut, key=lambda x: x[0])


def _vecka(d):
    ar, v, _ = d.isocalendar()
    return "%d-W%02d" % (ar, v)


def kontroll_schema_framat(idag):
    t = _tillfallen(idag)
    if any((d - idag).days <= FRAMAT_DAGAR for d, _ in t):
        return []
    rest = "nästa är %s" % t[0][0].isoformat() if t else "inget senare tillfälle finns heller"
    # En punkt per uppehåll: nyckeln är det senaste planerade tillfällets datum, så den inte
    # kommer tillbaka varje vecka efter avbockning – först när nya tillfällen lagts in och tagit slut.
    planerade = [x["datum"] for x in schema_json().get("tillfallen", []) if not x.get("installt") and x.get("pass")]
    return [Punkt("schemaslut:" + (max(planerade) if planerade else "inga"),
                  "%sschemat saknar träning med pass de närmaste %d dagarna (%s)" % (PREFIX, FRAMAT_DAGAR, rest),
                  lik="schemat saknar träning")]


def kontroll_schema_ledare(idag):
    ut = []
    for d, t in _tillfallen(idag):
        if (d - idag).days <= LEDARE_DAGAR and not [a for a in t.get("ansvariga", []) if str(a).strip()]:
            ut.append(Punkt("ledare:" + d.isoformat(),
                            "%s%s (vecka %s) saknar ansvariga ledare i schemat" % (PREFIX, d.isoformat(), t.get("vecka", "?"))))
    return ut


# ---------- publicerad sida ----------
def kontroll_pages_aktuell(idag):
    hamta()
    rc, main = git("rev-parse", GREN)
    if rc != 0:
        raise RuntimeError(_gitfel("git rev-parse %s" % GREN))
    main = main.strip()
    # Senaste commit som faktiskt utlöser publicering (docs/test-ändringar gör det inte).
    rc, pub = git("log", "-1", "--format=%H %ct", GREN, "--", *PUBLICERAR)
    if rc != 0 or not pub.strip():
        raise RuntimeError(_gitfel("git log (publicerande commit på %s)" % GREN))
    pub_sha, pub_tid = pub.split()
    svar = http_get(PAGES_URL)
    m = re.search(r"\b([0-9a-f]{40})\b", svar)
    if not m:
        raise RuntimeError("version.txt innehåller ingen commit-sha")
    live = m.group(1)
    if live == main or live == pub_sha:
        return []
    rc, _ = git("merge-base", "--is-ancestor", pub_sha, live)
    if rc == 0:
        return []  # publicerad commit är nyare än den vi väntar på
    alder = nu_ts() - int(pub_tid)
    if alder <= PAGES_TOLERANS:
        return []  # Pages behöver några minuter
    return [Punkt("pages:" + pub_sha[:7],
                  "%spubliserade sidan ligger efter (har %s, väntar på %s sedan %d h) – kolla Actions" % (PREFIX, live[:7], pub_sha[:7], alder // 3600),
                  lik="publicerade sidan ligger efter")]


def nu_ts():
    return datetime.datetime.now().timestamp()


# ---------- innehållstestet ----------
def node_sokvag():
    n = os.environ.get("PF_NODE")
    if n:
        return n
    for dir_ in os.environ.get("PATH", "").split(os.pathsep) + ["/opt/homebrew/bin", "/usr/local/bin"]:
        f = os.path.join(dir_, "node")
        if os.access(f, os.X_OK):
            return f
    raise RuntimeError("hittar inte node")


def kor_innehallstest():
    """(exitkod, utdata) för innehall-test.mjs (arbetskopians version) mot en utcheckning av origin/main."""
    hamta()
    rc, tarbytes = git("archive", GREN, text=False)
    if rc != 0:
        raise RuntimeError(_gitfel("git archive %s" % GREN))
    tmp = tempfile.mkdtemp(prefix="pf-natt-")
    try:
        with tarfile.open(fileobj=io.BytesIO(tarbytes)) as tf:
            tf.extractall(tmp)
        r = subprocess.run([node_sokvag(), os.path.join(REPO, "test", "innehall-test.mjs"), tmp, "--strikt"],
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def kontroll_innehall(idag):
    rc, ut = kor_innehallstest()
    if rc == 0:
        return []
    # Utdata kan bära fritext och namn ur innehållet: det hamnar bara i den lokala loggen, inte i HA.
    rader = [r for r in ut.splitlines() if r.strip().startswith(("FEL", "VARNING"))]
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "natt.log"), "w", encoding="utf-8") as f:
        f.write("%s innehall-test.mjs --strikt (exit %d)\n%s\n" % (nu(), rc, ut))
    return [Punkt("innehall:" + _vecka(idag),
                  "%sinnehållstestet larmar (%d fel) – se out/natt.log" % (PREFIX, len(rader)),
                  lik="innehållstestet larmar")]


KONTROLLER = {
    "schema_framat": kontroll_schema_framat,
    "schema_ledare": kontroll_schema_ledare,
    "pages_aktuell": kontroll_pages_aktuell,
    "innehall": kontroll_innehall,
}


# ---------- HA ----------
def ha_env():
    ut = {}
    with open(ENV_FILE) as f:
        for rad in f:
            rad = rad.strip()
            if rad.startswith("export "):
                rad = rad[7:]
            if "=" in rad and not rad.startswith("#"):
                k, v = rad.split("=", 1)
                ut[k.strip()] = v.strip().strip("\"'")
    return ut["HA_TOKEN"], ut["HA_BASE_URL"].rstrip("/")


def ha_http(vag, body=None):
    token, bas = ha_env()
    req = urllib.request.Request(bas + vag, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def ha_oppna():
    svar = ha_http("/api/services/todo/get_items?return_response", {"entity_id": TODO, "status": ["needs_action"]})
    return [p["summary"] for p in svar["service_response"][TODO]["items"]]


# ---------- körning ----------
def nu():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg):
    print("%s %s" % (nu(), msg), flush=True)


def skriv_json(namn, data):
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(OUT, namn + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, os.path.join(OUT, namn))


def las_state():
    try:
        with open(os.path.join(OUT, "kontroll-state.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"lagda": {}}


def kor(idag, torr=False):
    global _cache
    _cache = {}
    try:
        return _kor(idag, torr)
    finally:
        _cache = None


def _kor(idag, torr):
    kontroller, punkter, krasch = {}, [], 0
    for namn, fn in KONTROLLER.items():
        try:
            p = fn(idag)
            kontroller[namn] = {"ok": True, "antal": len(p), "fel": None}
            punkter += p
        except Exception as e:
            krasch += 1
            kontroller[namn] = {"ok": False, "antal": 0, "fel": "%s: %s" % (type(e).__name__, e)}
            print("kontroll %s kraschade: %s" % (namn, kontroller[namn]["fel"]), file=sys.stderr)
    state = las_state()
    lagda = state.setdefault("lagda", {})
    nya, sedda = [], set()
    for p in punkter:
        if p.nyckel in lagda or p.nyckel in sedda:
            continue
        sedda.add(p.nyckel)
        nya.append(p)
    ha_fel = None
    andrat = False
    try:
        oppna = ha_oppna()
    except Exception as e:
        oppna = None
        ha_fel = "%s: %s" % (type(e).__name__, e)
        print("HA svarar inte: " + ha_fel, file=sys.stderr)
    for p in nya:
        if oppna is not None and any(p.text == o or (p.lik and p.lik in o) for o in oppna):
            log("finns redan i listan: " + p.text)
            if not torr:
                lagda[p.nyckel] = idag.isoformat(); andrat = True
            continue
        if torr:
            print("skulle läggas in: " + p.text)
            continue
        if ha_fel:
            break
        try:
            ha_http("/api/services/todo/add_item", {"entity_id": TODO, "item": p.text})
        except Exception as e:
            ha_fel = "%s: %s" % (type(e).__name__, e)
            print("kunde inte lägga in punkt: " + ha_fel, file=sys.stderr)
            break
        lagda[p.nyckel] = idag.isoformat(); andrat = True
        log("inlagd: " + p.text)
    if torr:
        if ha_fel:
            print("(HA svarade inte, dubblettkontrollen mot listan kunde inte göras: %s)" % ha_fel)
        for n, v in kontroller.items():
            if not v["ok"]:
                print("(kontrollen %s kraschade: %s)" % (n, v["fel"]))
        print("%d punkter, %d nya (%s)" % (len(punkter), len(nya), ", ".join("%s=%d" % (n, v["antal"]) for n, v in kontroller.items())))
        return 0
    ok = krasch == 0 and ha_fel is None
    if andrat:
        grans = (idag - datetime.timedelta(days=400)).isoformat()
        state["lagda"] = {k: v for k, v in lagda.items() if v >= grans}
        skriv_json("kontroll-state.json", state)
    if krasch < len(KONTROLLER):
        status = {"tid": nu(), "ok": ok, "kontroller": kontroller}
        if ha_fel:
            status["ha_fel"] = ha_fel
        skriv_json("kontroll-status.json", status)
    return 0 if ok else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if any(a not in ("--torr",) for a in argv):
        print(__doc__, file=sys.stderr)
        return 2
    return kor(datetime.date.today(), torr="--torr" in argv)


if __name__ == "__main__":
    sys.exit(main())
