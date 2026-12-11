"""Regression tests for file classification and pattern safety. Run: python3 -m unittest discover tests"""
import importlib.util, os, re, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("slr", os.path.join(HERE, "..", "sonar_loc_reduction.py"))
slr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slr)
CFG = {"xml", "yaml", "yml", "json"}


def sonar_match(pattern, path):
    """Approximation of Sonar wildcard matching: ** = any folders, * = within one segment."""
    rx = re.escape(pattern).replace(r"\*\*/", "(.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(rx, path) is not None


class Classify(unittest.TestCase):
    def check(self, expected, *paths):
        for p in paths:
            self.assertEqual(slr.classify(p, CFG), expected, p)

    def test_protected(self):
        self.check("protected", "pom.xml", "app/pom.xml", "web/package.json", "src/App.csproj",
                   "k8s/deployment.yaml", ".github/workflows/ci.yml", "src/main/webapp/WEB-INF/web.xml",
                   "infra/main.tf", "docker-compose.prod.yml")

    def test_tests(self):
        self.check("test", "src/main/java/FooTest.java", "src/main/java/FooTests.java", "src/main/java/FooIT.java",
                   "web/src/cart.spec.ts", "pkg/x_test.go", "app/test_views.py", "src/__tests__/a.js",
                   "src/it/java/Smoke.java")

    def test_not_tests(self):
        # previously misclassified: case-insensitive suffix match and the bare "it/" folder
        self.check("main", "src/main/java/Latest.java", "src/main/java/Limit.java", "src/main/java/Audit.java",
                   "src/main/java/Contest.java", "src/main/java/com/acme/it/Billing.java")

    def test_generated_and_config(self):
        self.check("generated", "web/node_modules/x/index.js", "web/vendor/lib.js", "a/b.min.js",
                   "web/package-lock.json", "src/main/java/generated/Model.java")
        self.check("config", "src/main/resources/application.yml", "conf/settings.xml", "data/seed.json")
        self.check("main", "db/migrations/V1__init.sql", "src/main/java/App.java")


class PatternSafety(unittest.TestCase):
    FILES = ["pom.xml", "app/pom.xml", "app/src/main/resources/logback.xml", "app/src/main/resources/a.yml",
             "app/conf/x.xml", "module1/pom.xml", "module1/conf/c.xml", "k8s/d.yaml", ".github/workflows/s.yml",
             "web/package.json", "web/package-lock.json", "web/vendor/v.js", "web/src/cart.ts",
             "web/src/cart.spec.ts", "app/src/main/java/App.java", "app/src/main/java/AppTest.java",
             "app/src/main/java/Latest.java"]

    def test_never_matches_protected_or_main(self):
        tagged = [(p, 10, slr.classify(p, CFG)) for p in self.FILES]
        pats = (slr.suggest_patterns(tagged, "config", CFG) + slr.generated_patterns(tagged)
                + slr.test_patterns(tagged))
        for p, _, c in tagged:
            hit = [x for x in pats if sonar_match(x, p)]
            if c in ("protected", "main"):
                self.assertFalse(hit, f"{p} ({c}) matched by {hit}")
            else:
                self.assertTrue(hit, f"{p} ({c}) not covered")


class CriticalFiles(unittest.TestCase):
    def test_list_covers_build_ci_iac(self):
        for p in ["pom.xml", "a/b/package.json", "build.gradle.kts", "requirements-dev.txt", "src/App.csproj",
                  "Dockerfile", "svc/Dockerfile.prod", "docker-compose.yml", ".github/workflows/ci.yml",
                  ".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile", "infra/main.tf", "x/prod.tfvars",
                  "helm/app/values.yaml", "k8s/deploy.yaml", "cloudformation/stack.json", "serverless.yml"]:
            self.assertTrue(slr.is_critical(p), p)
        for p in ["src/main/resources/application.yml", "data/seed.json", "web/vendor/lib.js", "README.md"]:
            self.assertFalse(slr.is_critical(p), p)

    def test_broad_patterns_are_blocked(self):
        for pat in ["**", "**/*", "**/*.xml", "**/*.json", "**/*.yml", "**/*.yaml", "**/*.tf", "**/*.txt",
                    "pom.xml", "**/pom.xml", "**/.github/**", "**/Dockerfile", "**/k8s/**", "*.xml"]:
            self.assertIsNotNone(slr.critical_reason(pat), pat)

    def test_scoped_patterns_are_allowed(self):
        for pat in ["lambda/boto3/data/**/*.json", "app/src/main/resources/**/*.xml", "**/node_modules/**",
                    "**/vendor/**", "**/*Test.java", "**/*.spec.ts", "**/*.min.js", "web/package-lock.json"]:
            self.assertIsNone(slr.critical_reason(pat), pat)

    def test_real_files_checked(self):
        self.assertIsNotNone(slr.critical_reason("app/**/*.xml", paths=["app/pom.xml"]))
        self.assertIsNone(slr.critical_reason("app/conf/**/*.xml", paths=["app/pom.xml"]))

    def test_no_root_wide_suggestion(self):
        # a root-level config file must not produce **/*.json, which would catch a future package.json
        pats = slr.suggest_patterns([("seed.json", 10, "config"), ("data/a.json", 10, "config")], "config", CFG)
        self.assertNotIn("**/*.json", pats)
        self.assertIn("seed.json", pats)

    def test_glob_semantics(self):
        rx = slr.glob_to_regex
        self.assertTrue(rx("**/pom.xml").fullmatch("pom.xml"))
        self.assertTrue(rx("**/pom.xml").fullmatch("a/b/pom.xml"))
        self.assertFalse(rx("*.xml").fullmatch("a/pom.xml"))
        self.assertTrue(rx("a/**").fullmatch("a/b/c.txt"))
        self.assertTrue(rx("a/**/*.json").fullmatch("a/x.json"))


class Security(unittest.TestCase):
    def test_https_only(self):
        self.assertEqual(slr.check_host("https://sonarcloud.io/"), "https://sonarcloud.io")
        self.assertEqual(slr.check_host("http://127.0.0.1:9999"), "http://127.0.0.1:9999")   # local tests
        for bad in ["http://sonarcloud.io", "ftp://x", "sonarcloud.io", ""]:
            with self.assertRaises(SystemExit, msg=bad):
                slr.check_host(bad)

    def test_csv_formula_cells_neutralized(self):
        self.assertEqual(slr.csv_safe('=HYPERLINK("http://x")'), '\'=HYPERLINK("http://x")')
        for v in ["@SUM(1)", "+1", "-1"]:
            self.assertEqual(slr.csv_unsafe(slr.csv_safe(v)), v)
        self.assertEqual(slr.csv_safe("**/vendor/**"), "**/vendor/**")
        self.assertEqual(slr.csv_safe(42), 42)

    def test_token_not_sent_on_redirect(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        target = HTTPServer(("127.0.0.1", 0), Target)

        class Redirect(Target):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{target.server_port}/steal")
                self.end_headers()
        src = HTTPServer(("127.0.0.1", 0), Redirect)
        for srv in (target, src):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            s = slr.Sonar(f"http://127.0.0.1:{src.server_port}", "secret-token", 0)
            with self.assertRaises(slr.urllib.error.HTTPError) as cm:
                s.get("api/x")
            self.assertEqual(cm.exception.code, 302)
            self.assertEqual(seen, [])                       # the redirect target never got the request
        finally:
            for srv in (target, src):
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
