"""End-to-end test against the mock Sonar API: analyze -> plan -> dry run -> apply -> rollback."""
import csv, os, subprocess, sys, tempfile, threading, unittest
from http.server import HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
import mock_sonar_server as mock  # noqa: E402
import sonar_loc_reduction as slr  # noqa: E402

CRITICAL_IN_FIXTURE = ["pom.xml", "app/pom.xml", "web/package.json", "k8s/deployment.yaml",
                       ".github/workflows/sonar.yml"]


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), mock.H)
        cls.srv.projects = mock.build(os.path.join(HERE, "fixtures", "sample-repo"))
        cls.srv.settings = {}
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.host = f"http://127.0.0.1:{cls.srv.server_port}"
        cls.tmp = tempfile.mkdtemp()
        cls.env = dict(os.environ, SONAR_TOKEN="dummy", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def run_py(self, script, *args):
        r = subprocess.run([sys.executable, os.path.join(ROOT, script), "--org", "demo", "--host", self.host,
                            "--pause", "0", *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_flow(self):
        out = os.path.join(self.tmp, "an")
        self.run_py("sonar_loc_reduction.py", "--org-exclusions", "**/node_modules/**", "--out", out)
        plan = os.path.join(out, "5_exclusion_plan.csv")
        with open(plan, newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual({r["current_source"] for r in rows}, {"none", "org (inherited)"})
        for r in rows:
            self.assertTrue(r["final_exclusions"].startswith("**/node_modules/**;"))   # org list merged in

        for r in rows:                                                                  # no critical file in the plan
            self.assertIn("critical_files_kept", r)
            for p in r["final_exclusions"].split(";"):
                self.assertIsNone(slr.critical_reason(p, paths=CRITICAL_IN_FIXTURE), p)

        runs = os.path.join(self.tmp, "runs")
        self.assertIn("Nothing to do", self.run_py("sonar_apply_exclusions.py", "--plan", plan, "--out", runs))
        planned = rows[0]["final_exclusions"]
        rows[0]["final_exclusions"] = planned + ";**/*.xml"                              # typed by hand in Excel
        for r in rows:
            r["apply"] = "yes"
        with open(plan, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

        dry = self.run_py("sonar_apply_exclusions.py", "--plan", plan, "--out", runs)
        self.assertIn("2 would change", dry)
        self.assertIn("SKIPPED pattern **/*.xml", dry)                                  # would exclude pom.xml
        self.assertEqual(self.srv.settings, {})                                         # dry run changed nothing
        self.assertIn("Changed 2", self.run_py("sonar_apply_exclusions.py", "--plan", plan, "--out", runs, "--apply"))
        self.assertEqual(self.srv.settings["example_sample-repo"], planned.split(";"))  # unsafe pattern not applied
        self.assertIn("unchanged 2", self.run_py("sonar_apply_exclusions.py", "--plan", plan, "--out", runs, "--apply"))

        # oldest backup = state before the first apply. Pick it by file time: names alone do not
        # order reliably, because a run that shares its second with another run gets a "-2" suffix.
        backup = min((f for f in os.listdir(runs) if f.startswith("backup_")),
                     key=lambda f: os.stat(os.path.join(runs, f)).st_mtime_ns)
        self.run_py("sonar_apply_exclusions.py", "--rollback", os.path.join(runs, backup), "--out", runs, "--apply")
        self.assertEqual(self.srv.settings, {})                                         # back to inherited / none


if __name__ == "__main__":
    unittest.main()
