#!/usr/bin/env python3
"""Minimal fake SonarQube Cloud API for testing sonar_loc_reduction.py offline.

Serves one org with two projects built from a local folder (default: fixtures/sample-repo):
  example_sample-repo : branches main (LONG), develop (LONG, smaller), feature/x (SHORT, largest)
  example_second-repo : main only, same files, so _org_common.properties has shared patterns
Settings: example_second-repo inherits an org-level sonar.exclusions; api/settings/set, values and
reset are kept in memory, so sonar_apply_exclusions.py can be tested end to end.
Failure cases, set per project in server.behaviors (used by the tests):
  "never"    : imported but never analyzed (branch has no analysisDate, measures return 404)
  "nobranch" : main branch measures return 404 when the branch name is passed
  "denied"   : measures always return 404 (user cannot browse the project)
LOC per file = non-blank lines (real Sonar also drops comments, so it counts a little lower).

  python3 tests/mock_sonar_server.py --port 9999 &
  SONAR_TOKEN=dummy python3 sonar_loc_reduction.py --org demo --host http://localhost:9999 --out /tmp/out
"""
import argparse, json, os, re
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

LANG = {"java": "java", "ts": "ts", "js": "js", "xml": "xml", "json": "json", "yml": "yaml",
        "yaml": "yaml", "py": "py", "properties": "", "md": ""}


def load(root):
    files = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if x not in (".git", "__pycache__", "target", "node_modules")]
        for f in fs:
            full = os.path.join(d, f)
            path = os.path.relpath(full, root).replace(os.sep, "/")
            lang = LANG.get(f.rsplit(".", 1)[-1].lower(), "") if "." in f else ""
            if not lang:                        # Sonar only counts LOC for analyzed languages
                continue
            with open(full, errors="ignore") as fh:
                n = sum(1 for line in fh if line.strip())
            files.append({"path": path, "ncloc": n, "language": lang})
    return files


def build(root):
    full = load(root)
    develop = [f for f in full if not f["path"].endswith(".json")]           # smaller branch
    short = full + [{"path": "big/feature.json", "ncloc": 50000, "language": "json"}]
    return {
        "example_sample-repo": {"main": ("LONG", True, full), "develop": ("LONG", False, develop),
                                "feature/x": ("SHORT", False, short)},
        "example_second-repo": {"main": ("LONG", True, full)},
    }


ORG_EXCL = ["**/node_modules/**"]
INHERITS = {"example_second-repo"}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self.headers.get("Authorization", "").startswith("Bearer "):
            return self.send({"errors": [{"msg": "unauthorized"}]}, 401)
        P = self.server.projects
        if u.path == "/api/projects/search":
            comps = [{"key": k, "name": k} for k in P]
            return self.send({"paging": {"total": len(comps)}, "components": comps})
        if u.path == "/api/project_branches/list":
            br = P[q["project"]]
            never = getattr(self.server, "behaviors", {}).get(q["project"]) == "never"
            return self.send({"branches": [dict({"name": n, "type": t, "isMain": m},
                                                **({} if never else {"analysisDate": "2026-12-01T00:00:00+0000"}))
                                           for n, (t, m, _) in br.items()]})
        if u.path in ("/api/measures/component", "/api/measures/component_tree"):
            br = P[q["component"]]
            how = getattr(self.server, "behaviors", {}).get(q["component"])
            if how in ("never", "denied") or (how == "nobranch" and q.get("branch")):
                return self.send({"errors": [{"msg": f"Component key '{q['component']}' not found"}]}, 404)
            files = br[q.get("branch") or next(n for n, b in br.items() if b[1])][2]
            if u.path.endswith("component"):
                tot = sum(f["ncloc"] for f in files)
                return self.send({"component": {"measures": [{"metric": "ncloc", "value": str(tot)}]}})
            ps, p = int(q.get("ps", 100)), int(q.get("p", 1))
            page = files[(p - 1) * ps: p * ps]
            return self.send({"paging": {"pageIndex": p, "pageSize": ps, "total": len(files)},
                              "components": [{"key": f"{q['component']}:{f['path']}", "path": f["path"],
                                              "language": f["language"], "qualifier": "FIL",
                                              "measures": [{"metric": "ncloc", "value": str(f["ncloc"])}]}
                                             for f in page]})
        if u.path == "/api/settings/values":
            st = self.server.settings.get(q["component"])
            if st is None:
                return self.send({"settings": [{"key": "sonar.exclusions", "values": ORG_EXCL, "inherited": True}]
                                  if q["component"] in INHERITS else []})
            return self.send({"settings": [{"key": "sonar.exclusions", "values": st, "inherited": False}]})
        self.send({"errors": [{"msg": "not mocked: " + u.path}]}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        q = parse_qs(self.rfile.read(n).decode())
        if not self.headers.get("Authorization", "").startswith("Bearer "):
            return self.send({"errors": [{"msg": "unauthorized"}]}, 401)
        comp = q.get("component", [""])[0]
        if comp not in self.server.projects:
            return self.send({"errors": [{"msg": f"Component key '{comp}' not found"}]}, 404)
        if u.path == "/api/settings/set" and q.get("key") == ["sonar.exclusions"] and q.get("values"):
            self.server.settings[comp] = q["values"]
        elif u.path == "/api/settings/reset" and q.get("keys") == ["sonar.exclusions"]:
            self.server.settings.pop(comp, None)
        else:
            return self.send({"errors": [{"msg": "bad request"}]}, 400)
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9999)
    ap.add_argument("--root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sample-repo"))
    a = ap.parse_args()
    srv = HTTPServer(("127.0.0.1", a.port), H)
    srv.projects = build(a.root)
    srv.settings = {}
    print(f"mock Sonar on http://127.0.0.1:{a.port} serving {os.path.abspath(a.root)}")
    srv.serve_forever()
