"""Projects that cannot be measured: never analyzed, main branch 404 with its name, no permission.
Reproduces a run where every project returned HTTP 404 and no report was written."""
import csv, os, subprocess, sys, tempfile, threading, unittest
from http.server import HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import mock_sonar_server as mock  # noqa: E402

REPORTS = ["0_skipped_and_errors.csv", "1_projects_ranked_by_loc.csv", "2_reduction_candidates.csv",
           "3_loc_by_extension.csv", "4_long_lived_branches_to_reanalyze.csv", "5_exclusion_plan.csv"]


class FailureCases(unittest.TestCase):
    def setUp(self):
        full = mock.load(os.path.join(HERE, "fixtures", "sample-repo"))
        self.srv = HTTPServer(("127.0.0.1", 0), mock.H)
        self.srv.projects = {k: {"main": ("LONG", True, full)} for k in ("ok", "never", "nobranch", "denied")}
        self.srv.settings = {}
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.out = os.path.join(tempfile.mkdtemp(), "out")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def run_report(self, *args):
        env = dict(os.environ, SONAR_TOKEN="dummy", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "sonar_loc_reduction.py"), "--org", "demo",
                            "--host", f"http://127.0.0.1:{self.srv.server_port}", "--pause", "0",
                            "--out", self.out, *args], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def rows(self, name):
        with open(os.path.join(self.out, name), newline="") as fh:
            return list(csv.DictReader(fh))

    def test_mixed_org(self):
        self.srv.behaviors = {"never": "never", "nobranch": "nobranch", "denied": "denied"}
        out = self.run_report()
        ranked = {r["project_key"] for r in self.rows("1_projects_ranked_by_loc.csv")}
        self.assertEqual(ranked, {"ok", "nobranch"})                    # nobranch recovered by the retry
        self.assertEqual({r["project_key"] for r in self.rows("5_exclusion_plan.csv")}, {"ok", "nobranch"})
        skipped = {r["project_key"]: r for r in self.rows("0_skipped_and_errors.csv")}
        self.assertEqual(skipped["never"]["status"], "not analyzed yet")
        self.assertEqual(skipped["denied"]["status"], "error")
        self.assertIn("HTTP 404: Component key 'denied' not found", skipped["denied"]["detail"])   # reason shown
        self.assertIn("Skipped 1 project(s) never analyzed", out)
        self.assertIn("denied: HTTP 404: Component key 'denied' not found", out)
        self.assertNotIn("returned HTTP 404 when reading LOC", out)                 # 1 of 4: no blanket hint

    def test_every_project_fails_still_writes_reports(self):
        self.srv.behaviors = {k: "denied" for k in self.srv.projects}
        self.srv.behaviors["never"] = "never"
        out = self.run_report("--top", "5")
        for name in REPORTS:
            self.assertTrue(os.path.exists(os.path.join(self.out, name)), name)
        self.assertEqual(len(self.rows("0_skipped_and_errors.csv")), 4)
        self.assertEqual(self.rows("1_projects_ranked_by_loc.csv"), [])
        self.assertIn("0 across 0 projects", out)
        self.assertIn("3 of 4 project(s) returned HTTP 404 when reading LOC", out)   # points to permissions
        self.assertIn("Browse permission", out)


if __name__ == "__main__":
    unittest.main()
