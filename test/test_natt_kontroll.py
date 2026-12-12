"""Enhetstest för test/natt-kontroll.py med låtsad HA, låtsad HTTP och låtsad git/node.

  /usr/bin/python3 -m unittest test/test_natt_kontroll.py     (eller: python3 test/test_natt_kontroll.py)

Inget nät, ingen riktig HA, inga skrivningar utanför en tillfällig katalog.
"""
import datetime, importlib.util, io, json, os, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr

HAR = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("natt_kontroll", os.path.join(HAR, "natt-kontroll.py"))
nk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nk)

IDAG = datetime.date(2026, 12, 12)  # lördag


def tillf(datum, ansvariga=("Anna", "Tommy"), pass_="langd", installt=False, vecka=50):
    return {"vecka": vecka, "datum": datum, "ansvariga": list(ansvariga), "pass": pass_, "installt": installt, "notering": ""}


class Bas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = {k: getattr(nk, k) for k in ("OUT", "schema_json", "http_get", "git", "ha_http", "ha_oppna",
                                                  "kor_innehallstest", "hamta", "nu_ts", "node_sokvag")}
        nk.OUT = self.tmp.name
        self.schema = {"tillfallen": []}
        nk.schema_json = lambda: self.schema
        nk.hamta = lambda: None
        self.ha_lista = []        # öppna punkter i låtsad HA
        self.ha_skrivna = []      # det som skrivits
        self.ha_nere = False

        def ha_http(vag, body=None):
            if self.ha_nere:
                raise OSError("HA nere")
            if "add_item" in vag:
                self.ha_skrivna.append(body["item"])
                self.ha_lista.append(body["item"])
                return []
            raise AssertionError(vag)

        def ha_oppna():
            if self.ha_nere:
                raise OSError("HA nere")
            return list(self.ha_lista)

        nk.ha_http, nk.ha_oppna = ha_http, ha_oppna
        self.innehall = (0, "10 kontroller\n  OK   innehållet är i ordning\n")
        nk.kor_innehallstest = lambda: self.innehall
        # Pages/git: svar per kommando
        self.git_svar = {}
        self.sida = "Byggd 2026-12-12T00:00:00Z från " + "a" * 40

        def git(*a, text=True):
            for nyckel, svar in self.git_svar.items():
                if a[:len(nyckel)] == nyckel:
                    return svar
            return (1, "")
        nk.git = git
        nk.http_get = lambda url: self.sida
        nk.nu_ts = lambda: 10_000_000

    def tearDown(self):
        for k, v in self.orig.items():
            setattr(nk, k, v)
        self.tmp.cleanup()

    def kor(self, torr=False):
        ut, fel = io.StringIO(), io.StringIO()
        with redirect_stdout(ut), redirect_stderr(fel):
            rc = nk.kor(IDAG, torr=torr)
        return rc, ut.getvalue(), fel.getvalue()

    def fil(self, namn):
        with open(os.path.join(self.tmp.name, namn), encoding="utf-8") as f:
            return json.load(f)


class Schemat(Bas):
    def test_pass_inom_14_dagar_ger_inget_larm(self):
        self.schema["tillfallen"] = [tillf("2026-12-13")]
        self.assertEqual(nk.kontroll_schema_framat(IDAG), [])

    def test_inget_pass_inom_14_dagar_larmar(self):
        self.schema["tillfallen"] = [tillf("2026-12-13"), tillf("2027-02-07")]
        p = nk.kontroll_schema_framat(datetime.date(2026, 12, 20))
        self.assertEqual(len(p), 1)
        self.assertTrue(p[0].text.startswith("PF 19/20: "))
        self.assertIn("2027-02-07", p[0].text)

    def test_installda_och_passlosa_tillfallen_raknas_inte(self):
        self.schema["tillfallen"] = [tillf("2026-12-13", installt=True), tillf("2026-12-14", pass_=None)]
        self.assertEqual(len(nk.kontroll_schema_framat(IDAG)), 1)

    def test_gransen_14_dagar_ar_inklusive(self):
        self.schema["tillfallen"] = [tillf("2026-12-26")]
        self.assertEqual(nk.kontroll_schema_framat(IDAG), [])
        self.schema["tillfallen"] = [tillf("2026-12-27")]
        self.assertEqual(len(nk.kontroll_schema_framat(IDAG)), 1)

    def test_en_punkt_per_uppehall_nyckeln_ar_sista_planerade_datum(self):
        self.schema["tillfallen"] = [tillf("2026-12-13"), tillf("2026-12-20", pass_=None, installt=True)]
        a = nk.kontroll_schema_framat(datetime.date(2026, 12, 30))[0].nyckel
        b = nk.kontroll_schema_framat(datetime.date(2027, 1, 20))[0].nyckel   # veckor senare, samma uppehåll
        self.assertEqual(a, b)
        self.assertEqual(a, "schemaslut:2026-12-13")
        self.schema["tillfallen"].append(tillf("2027-02-07"))   # nytt uppehåll efter ny planering
        c = nk.kontroll_schema_framat(datetime.date(2027, 3, 1))[0].nyckel
        self.assertEqual(c, "schemaslut:2027-02-07")

    def test_uppehall_kommer_inte_tillbaka_efter_avbockning(self):
        self.schema["tillfallen"] = [tillf("2026-12-13")]
        p1 = nk.kontroll_schema_framat(datetime.date(2027, 1, 4))
        p2 = nk.kontroll_schema_framat(datetime.date(2027, 1, 11))
        self.assertEqual(p1[0].nyckel, p2[0].nyckel)

    def test_saknade_ledare_inom_7_dagar(self):
        self.schema["tillfallen"] = [tillf("2026-12-13"), tillf("2026-12-16", ansvariga=[]), tillf("2026-12-26", ansvariga=[])]
        p = nk.kontroll_schema_ledare(IDAG)
        self.assertEqual([x.nyckel for x in p], ["ledare:2026-12-16"])
        self.assertIn("2026-12-16", p[0].text)

    def test_ledare_installt_tillfalle_larmar_inte(self):
        self.schema["tillfallen"] = [tillf("2026-12-16", ansvariga=[], installt=True)]
        self.assertEqual(nk.kontroll_schema_ledare(IDAG), [])

    def test_tillfalle_utan_pass_kraver_inte_ledare(self):
        self.schema["tillfallen"] = [tillf("2026-12-16", ansvariga=[], pass_=None), tillf("2026-12-20", ansvariga=[], pass_=None, vecka=51)]
        self.assertEqual(nk.kontroll_schema_ledare(IDAG), [])

    def test_tomma_namn_raknas_som_saknade(self):
        self.schema["tillfallen"] = [tillf("2026-12-13", ansvariga=["", " "])]
        self.assertEqual(len(nk.kontroll_schema_ledare(IDAG)), 1)

    def test_dagens_datum_raknas(self):
        self.schema["tillfallen"] = [tillf("2026-12-12", ansvariga=[])]
        self.assertEqual(len(nk.kontroll_schema_ledare(IDAG)), 1)

    def test_passerade_tillfallen_ignoreras(self):
        self.schema["tillfallen"] = [tillf("2026-12-06", ansvariga=[])]
        self.assertEqual(nk.kontroll_schema_ledare(IDAG), [])


class Pages(Bas):
    MAIN, PUB = "a" * 40, "b" * 40

    def git_ar(self, main, pub, pub_tid, ancestor_rc=1):
        self.git_svar = {("rev-parse",): (0, main + "\n"),
                         ("log",): (0, "%s %d\n" % (pub, pub_tid)),
                         ("merge-base",): (ancestor_rc, "")}

    def test_samma_sha_ar_ok(self):
        self.git_ar(self.MAIN, self.MAIN, 0)
        self.sida = "Byggd x från " + self.MAIN
        self.assertEqual(nk.kontroll_pages_aktuell(IDAG), [])

    def test_publicerande_commit_racker_nar_main_bara_har_docs_andringar(self):
        self.git_ar(self.MAIN, self.PUB, 0)
        self.sida = "Byggd x från " + self.PUB
        self.assertEqual(nk.kontroll_pages_aktuell(IDAG), [])

    def test_nyare_publicerad_sha_ar_ok(self):
        self.git_ar(self.MAIN, self.PUB, 0, ancestor_rc=0)
        self.sida = "Byggd x från " + "c" * 40
        self.assertEqual(nk.kontroll_pages_aktuell(IDAG), [])

    def test_efter_men_ung_commit_tolereras(self):
        self.git_ar(self.MAIN, self.PUB, nk.nu_ts() - 3600)  # 1 h
        self.sida = "Byggd x från " + "c" * 40
        self.assertEqual(nk.kontroll_pages_aktuell(IDAG), [])

    def test_efter_och_gammal_commit_larmar(self):
        self.git_ar(self.MAIN, self.PUB, nk.nu_ts() - 3 * 3600)
        self.sida = "Byggd x från " + "c" * 40
        p = nk.kontroll_pages_aktuell(IDAG)
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0].nyckel, "pages:bbbbbbb")
        self.assertTrue(p[0].text.startswith("PF 19/20: "))

    def test_exakt_2_timmar_tolereras(self):
        self.git_ar(self.MAIN, self.PUB, nk.nu_ts() - 7200)
        self.sida = "Byggd x från " + "c" * 40
        self.assertEqual(nk.kontroll_pages_aktuell(IDAG), [])

    def test_version_utan_sha_kraschar(self):
        self.git_ar(self.MAIN, self.PUB, 0)
        self.sida = "404 Not Found"
        with self.assertRaises(RuntimeError):
            nk.kontroll_pages_aktuell(IDAG)

    def test_http_fel_kraschar(self):
        self.git_ar(self.MAIN, self.PUB, 0)

        def dod(url):
            raise OSError("ingen väg")
        nk.http_get = dod
        with self.assertRaises(OSError):
            nk.kontroll_pages_aktuell(IDAG)


class Innehall(Bas):
    def test_gront_ger_inget(self):
        self.assertEqual(nk.kontroll_innehall(IDAG), [])

    def test_exit_ej_noll_larmar_utan_fritext_i_ha_punkten(self):
        self.innehall = (1, "171 kontroller\n  FEL  schemat: Hemlige Kalle är vecka 37\n  VARNING  ansvarig \"Gäst\"\nmisslyckade: 1\n")
        p = nk.kontroll_innehall(IDAG)
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0].text, "PF 19/20: innehållstestet larmar (2 fel) – se out/natt.log")
        self.assertNotIn("Kalle", p[0].text)
        with open(os.path.join(self.tmp.name, "natt.log"), encoding="utf-8") as f:
            self.assertIn("Hemlige Kalle", f.read())   # detaljerna finns i den lokala loggen

    def test_exit_ej_noll_utan_felrader_larmar_anda(self):
        self.innehall = (2, "SyntaxError: oväntat tecken\n")
        p = nk.kontroll_innehall(IDAG)
        self.assertEqual(len(p), 1)
        self.assertNotIn("SyntaxError", p[0].text)

    def test_strikt_flagga_skickas_till_testet(self):
        anrop = []

        class R:
            returncode, stdout, stderr = 0, "", ""
        orig_run, orig_arch, orig_node = nk.subprocess.run, nk.git, nk.node_sokvag
        nk.kor_innehallstest = self.orig["kor_innehallstest"]
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            pass
        nk.git = lambda *a, text=True: (0, buf.getvalue())
        nk.node_sokvag = lambda: "node"
        nk.subprocess.run = lambda cmd, **k: (anrop.append(cmd), R())[1]
        try:
            nk.kor_innehallstest()
        finally:
            nk.subprocess.run, nk.git, nk.node_sokvag = orig_run, orig_arch, orig_node
        self.assertIn("--strikt", anrop[0])


class GitAnrop(Bas):
    def test_timeout_ger_tidsgrans_i_felet(self):
        import subprocess
        nk.git = self.orig["git"]
        orig = nk.subprocess.run

        def lang(*a, **k):
            self.assertEqual(k["timeout"], nk.GIT_TIMEOUT)
            raise subprocess.TimeoutExpired("git", k["timeout"])
        nk.subprocess.run = lang
        try:
            rc, _ = nk.git("fetch", "-q")
            self.assertEqual(rc, 124)
            self.assertIn("tidsgräns", nk._gitfel("git fetch"))
        finally:
            nk.subprocess.run = orig

    def test_stderr_tas_med_utan_inloggningsdel(self):
        nk.git = self.orig["git"]
        orig = nk.subprocess.run

        class R:
            returncode, stdout, stderr = 128, "", "fatal: could not read from https://user:hemligt@github.com/x/y.git\n"
        nk.subprocess.run = lambda *a, **k: R()
        try:
            nk.git("fetch", "-q")
            fel = nk._gitfel("git fetch")
        finally:
            nk.subprocess.run = orig
        self.assertIn("fatal: could not read", fel)
        self.assertNotIn("hemligt", fel)


class Korning(Bas):
    def grunda(self):
        """Allt grönt utom att 16/12 saknar ledare."""
        self.schema["tillfallen"] = [tillf("2026-12-13"), tillf("2026-12-16", ansvariga=[], vecka=51)]
        self.git_svar = {("rev-parse",): (0, "a" * 40 + "\n"), ("log",): (0, "%s 0\n" % ("a" * 40)),
                         ("merge-base",): (1, "")}
        self.sida = "Byggd x från " + "a" * 40

    def test_lagger_in_punkt_skriver_state_och_status(self):
        self.grunda()
        rc, _, _ = self.kor()
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.ha_skrivna), 1)
        self.assertIn("2026-12-16", self.ha_skrivna[0])
        self.assertIn("ledare:2026-12-16", self.fil("kontroll-state.json")["lagda"])
        st = self.fil("kontroll-status.json")
        self.assertTrue(st["ok"])
        self.assertEqual(sorted(st["kontroller"]), ["innehall", "pages_aktuell", "schema_framat", "schema_ledare"])

    def test_andra_korningen_lagger_inte_in_igen(self):
        self.grunda()
        self.kor()
        self.ha_lista.clear()  # punkten är avbockad
        rc, _, _ = self.kor()
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.ha_skrivna), 1)

    def test_dubblett_i_ha_listan_hoppas_over_men_minns(self):
        self.grunda()
        self.ha_lista.append("PF 19/20: 2026-12-16 (vecka 51) saknar ansvariga ledare i schemat")
        self.kor()
        self.assertEqual(self.ha_skrivna, [])
        self.assertIn("ledare:2026-12-16", self.fil("kontroll-state.json")["lagda"])

    def test_torr_skriver_ingenting(self):
        self.grunda()
        rc, ut, _ = self.kor(torr=True)
        self.assertEqual(rc, 0)
        self.assertIn("skulle läggas in", ut)
        self.assertEqual(self.ha_skrivna, [])
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_ha_nere_ger_exit_1_ok_false_och_ingen_state(self):
        self.grunda()
        self.ha_nere = True
        rc, _, fel = self.kor()
        self.assertEqual(rc, 1)
        self.assertIn("HA svarar inte", fel)
        self.assertFalse(self.fil("kontroll-status.json")["ok"])
        self.assertIn("ha_fel", self.fil("kontroll-status.json"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "kontroll-state.json")))

    def test_krasch_i_en_kontroll_fangas_och_ovriga_kors(self):
        self.grunda()

        def dod(url):
            raise OSError("ingen väg")
        nk.http_get = dod
        rc, _, fel = self.kor()
        self.assertEqual(rc, 1)
        self.assertIn("pages_aktuell kraschade", fel)
        st = self.fil("kontroll-status.json")
        self.assertFalse(st["ok"])
        self.assertFalse(st["kontroller"]["pages_aktuell"]["ok"])
        self.assertTrue(st["kontroller"]["schema_ledare"]["ok"])
        self.assertEqual(len(self.ha_skrivna), 1)  # övriga fynd läggs in ändå

    def test_status_skrivs_inte_om_alla_kontroller_kraschar(self):
        def dod(*a, **k):
            raise RuntimeError("trasig")
        nk.schema_json = dod
        nk.git = lambda *a, text=True: (1, "")
        nk.kor_innehallstest = dod
        rc, _, _ = self.kor()
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "kontroll-status.json")))

    def test_git_fetch_misslyckas_en_gang_per_korning_och_drabbar_alla_git_kontroller(self):
        self.grunda()
        anrop = []
        nk.hamta = self.orig["hamta"]

        def fetch_fel():
            anrop.append(1)
            raise RuntimeError("git fetch misslyckades")
        orig_nu = nk._hamta_nu
        nk._hamta_nu = fetch_fel
        try:
            rc, _, fel = self.kor()
        finally:
            nk._hamta_nu = orig_nu
        self.assertEqual(rc, 1)
        self.assertEqual(len(anrop), 1)
        st = self.fil("kontroll-status.json")
        self.assertFalse(st["kontroller"]["pages_aktuell"]["ok"])

    def test_okanda_argument_ger_exit_2(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(nk.main(["--foo"]), 2)


if __name__ == "__main__":
    unittest.main()
