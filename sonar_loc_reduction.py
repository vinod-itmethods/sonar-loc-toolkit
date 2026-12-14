#!/usr/bin/env python3
"""
sonar_loc_reduction.py - Read-only LOC reduction analysis for SonarQube Cloud.

Finds which projects can recover the most LOC from files that are probably
test code, configuration or generated/vendored code being analyzed as MAIN code,
and drafts starter exclusion filters per project.

Steps:
  1. Rank every project by the LOC of its largest long-lived branch
     (short-lived branches and PRs are ignored unless --include-short).
  2. For the top N projects, list every main-code file with its LOC
     (api/measures/component_tree) on that largest branch.
  3. Classify each file by name AND path (handles test/config files that sit
     in the same folders as main code), report LOC by extension and by category.
  4. Draft per-project sonar.exclusions / sonar.test.inclusions, never
     matching protected files (pom.xml, *.csproj, CI/IaC YAML, ...).
  5. List every long-lived branch per project: each must be re-analyzed after
     filters are applied, or the next-largest branch becomes the billed one.

Reads data only. Changes nothing in SonarQube or in any repository.
Python 3.8+, standard library only.

Examples:
  export SONAR_TOKEN=xxxx
  python3 sonar_loc_reduction.py --org my-org --top 5            # quick test
  python3 sonar_loc_reduction.py --org my-org --top 50 --out ./loc_reduction
  python3 sonar_loc_reduction.py --org my-org --project my-org_big-repo
"""
import argparse, csv, json, os, re, sys, time
import urllib.error, urllib.parse, urllib.request
from collections import Counter, defaultdict

# ------------------------------------------------------------------ rules
# Files that look like tests (matched on full path, case-insensitive)
TEST_DIR = re.compile(r"(^|/)(test|tests|__tests__|__mocks__|spec|specs|testing|testdata|"
                      r"test-data|fixtures?|src/it|integration-?tests?|e2e|src/test|mocks?)/", re.I)
TEST_CLASS = re.compile(r"(Tests?|IT|Spec)\.(java|kt|scala|groovy|cs|vb)$")  # case-sensitive on purpose
TEST_FILE = re.compile(r"(^|/)test_[^/]+\.py$|_test\.(py|go|rb|exs?)$|"
                       r"\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$|_spec\.rb$", re.I)
# Generated / vendored / build output
GENERATED = re.compile(r"(^|/)(node_modules|bower_components|vendor|third[-_]?party|"
                       r"dist|build|target|out|bin|obj|generated|gen|\.gradle|\.next|"
                       r"coverage|site-packages)/|"
                       r"\.(min\.js|min\.css|bundle\.js|g\.cs|designer\.cs|pb\.go)$|"
                       r"_pb2\.py$|(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml)$", re.I)
# Critical files (build descriptors, CI/CD, IaC): never excluded. Listed in critical_files.txt.
CRITICAL_FILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "critical_files.txt")


def glob_to_regex(glob):
    """SonarQube wildcard pattern -> compiled regex (full match, case-insensitive).
    '**/' = zero or more folders, trailing '/**' = everything below, '*' and '?' stay in one folder."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("/**", i) and i + 3 == len(glob):
            out, i = out + "(?:/.*)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out, re.I)


def _samples(glob):
    """Example paths a critical-file rule protects, used to test patterns when no file list is known."""
    core = glob[3:] if glob.startswith("**/") else glob
    if core.endswith("/**"):
        folder = core[:-3].replace("*", "x")
        cores = [f"{folder}/{n}" for n in ("x.yml", "x.yaml", "x.json", "x.xml", "x.tf", "x.sh", "x.py",
                                           "workflows/x.yml", "templates/x.yaml")]
    else:
        cores = list(dict.fromkeys([core.replace("*", ""), core.replace("*", "x")]))
    return [pre + c for c in cores for pre in ("", "src/", "a/b/")]


def load_critical(path=CRITICAL_FILES):
    """[(glob, regex, sample paths)] from critical_files.txt."""
    if not os.path.exists(path):
        sys.exit(f"Missing {path}: it lists the critical files that must never be excluded.")
    with open(path, encoding="utf-8") as fh:
        globs = [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith("#")]
    return [(g, glob_to_regex(g), _samples(g)) for g in globs]


CRITICAL = load_critical()


def is_critical(path, rules=None):
    return any(rx.fullmatch(path) for _, rx, _ in (rules or CRITICAL))


def critical_reason(pattern, rules=None, paths=()):
    """Why an exclusion pattern is unsafe, or None if it is safe.
    paths: the project's critical files, when known. Without them, the pattern is tested against
    example paths of every rule, which catches broad patterns such as **/*.xml or **/*.yml."""
    rx = glob_to_regex(pattern)
    for p in paths:
        if rx.fullmatch(p):
            return f"would exclude {p}"
    for glob, _, samples in (rules or CRITICAL):
        if any(rx.fullmatch(s) for s in samples):
            return f"would exclude critical files ({glob})"
    return None


# ------------------------------------------------------------------ security helpers
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would re-send the Authorization header to the new host."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None          # urllib then raises HTTPError with the 3xx code


OPENER = urllib.request.build_opener(_NoRedirect)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def check_host(host):
    """The token goes with every request, so only HTTPS is allowed (plain HTTP only for local tests)."""
    u = urllib.parse.urlparse(host)
    if u.hostname and (u.scheme == "https" or (u.scheme == "http" and u.hostname in LOCAL_HOSTS)):
        return host.rstrip("/")
    sys.exit(f"--host must be an https:// URL, got {host!r}. The token is sent with every request.")


def csv_safe(value):
    """Stop Excel from running cell text as a formula (CSV injection): prefix with '."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def csv_unsafe(value):
    """Undo csv_safe when reading a CSV back."""
    return value[1:] if value[:1] == "'" and value[1:2] in ("=", "+", "-", "@", "\t", "\r") else value


def ext_of(path):
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else "(none)"


def classify(path, config_exts):
    """Return category for a MAIN-code file: protected/test/generated/config/main."""
    if is_critical(path):
        return "protected"
    if TEST_CLASS.search(path) or TEST_FILE.search(path) or TEST_DIR.search(path):
        return "test"
    if GENERATED.search(path):
        return "generated"
    if ext_of(path) in config_exts:
        return "config"
    return "main"


def suggest_patterns(files, category, config_exts):
    """Greedy: for each candidate file, pick the highest ancestor folder where
    every same-extension file below it is a candidate (none protected/main).
    Emits '<dir>/**/*.<ext>' (or the exact file when no safe folder exists)."""
    by_ext = defaultdict(list)
    for p, n, cat in files:
        by_ext[ext_of(p)].append((p, cat))
    patterns = set()
    for ext, items in by_ext.items():
        cands = [p for p, c in items if c == category]
        if not cands:
            continue
        blockers = [p for p, c in items if c != category]
        for p in cands:
            parts = p.split("/")[:-1]
            chosen = None
            for depth in range(0, len(parts) + 1):
                prefix = "/".join(parts[:depth])
                pre = prefix + "/" if prefix else ""
                # also skip folders whose pattern could catch critical files added later
                if not any(b.startswith(pre) for b in blockers) and \
                        not critical_reason(pre + f"**/*.{ext}"):
                    chosen = prefix
                    break
            if chosen is None:
                patterns.add(p)
            else:
                patterns.add((chosen + "/" if chosen else "") + f"**/*.{ext}")
    # drop patterns already covered by a broader one
    out = sorted(patterns, key=len)
    keep = []
    for pat in out:
        if not any(k.endswith(f"**/*.{ext_of(pat)}") and pat.startswith(k.split("**/")[0])
                   and k != pat for k in keep):
            keep.append(pat)
    return sorted(keep)


GEN_DIRS = re.compile(r"(^|/)(node_modules|bower_components|vendor|third[-_]?party|dist|build|"
                      r"target|out|bin|obj|generated|gen|\.gradle|\.next|coverage|site-packages)/", re.I)
GEN_SUFFIX = re.compile(r"(\.min\.js|\.min\.css|\.bundle\.js|\.g\.cs|\.designer\.cs|\.pb\.go|_pb2\.py)$", re.I)


def generated_patterns(files):
    """Generated/vendored code is matched by folder name or file suffix, never by
    plain extension, so real source with the same extension is not caught."""
    pats = set()
    for p, n, cat in files:
        if cat != "generated":
            continue
        m = GEN_DIRS.search(p)
        if m:
            pats.add(f"**/{m.group(2)}/**")
            continue
        m = GEN_SUFFIX.search(p)
        if m:
            pats.add(f"**/*{m.group(1)}")
        else:
            pats.add(p)                      # lock files etc.: exact path
    return sorted(pats)


TEST_SUFFIXES = [(re.compile(r"(Tests?|Spec)\.(java|kt|scala|groovy|cs|vb)$"), lambda m: f"**/*{m.group(0)}"),
                 (re.compile(r"IT\.(java|kt)$"), lambda m: f"**/*{m.group(0)}"),
                 (re.compile(r"\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$", re.I), lambda m: f"**/*{m.group(0)}"),
                 (re.compile(r"_test\.(py|go|rb)$", re.I), lambda m: f"**/*{m.group(0)}"),
                 (re.compile(r"_spec\.rb$", re.I), lambda m: "**/*_spec.rb"),
                 (re.compile(r"(^|/)test_[^/]+\.py$", re.I), lambda m: "**/test_*.py")]


def test_patterns(files):
    """Test files: naming-convention patterns (e.g. **/*Test.java, **/*.spec.ts),
    or the test folder (e.g. **/__tests__/**) when only the folder identifies them."""
    pats = set()
    for p, n, cat in files:
        if cat != "test":
            continue
        for rx, make in TEST_SUFFIXES:
            m = rx.search(p)
            if m:
                pats.add(make(m))
                break
        else:
            m = TEST_DIR.search(p)
            pats.add(f"**/{m.group(2)}/**" if m else p)
    return sorted(pats)


# ------------------------------------------------------------------ API
def describe_body(e):
    """Short reason from a Sonar error response, e.g. 'Component key ... not found'."""
    try:
        raw = e.read().decode(errors="ignore")
        msgs = [m.get("msg", "") for m in json.loads(raw).get("errors", [])]
        return "; ".join(m for m in msgs if m)[:200] or raw[:200]
    except Exception:
        return ""


def describe(e):
    if isinstance(e, urllib.error.HTTPError):
        d = getattr(e, "detail", "")
        return f"HTTP {e.code}" + (f": {d}" if d else "")
    return str(e)


class Sonar:
    def __init__(self, host, token, pause):
        self.host, self.pause = check_host(host), pause
        self.auth = f"Bearer {token}"
        self.calls = 0

    def get(self, path, **params):
        url = f"{self.host}/{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(6):
            req = urllib.request.Request(url, headers={"Authorization": self.auth})
            try:
                with OPENER.open(req, timeout=90) as r:
                    self.calls += 1
                    time.sleep(self.pause)
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                e.detail = describe_body(e)
                raise
            except urllib.error.URLError:
                if attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                raise

    def projects(self, org):
        for path in ("api/projects/search", "api/components/search"):
            try:
                out, page = [], 1
                while True:
                    params = {"organization": org, "ps": 500, "p": page}
                    if path == "api/components/search":
                        params["qualifiers"] = "TRK"
                    data = self.get(path, **params)
                    batch = data.get("components", [])
                    out += [(c["key"], c.get("name", c["key"])) for c in batch]
                    if not batch or len(out) >= data.get("paging", {}).get("total", len(out)):
                        return out
                    page += 1
            except urllib.error.HTTPError as e:
                if e.code in (401, 403) and path == "api/projects/search":
                    print("  api/projects/search not permitted (needs org admin); "
                          "falling back, totals may be incomplete", file=sys.stderr)
                    continue
                raise
        return []

    def exclusions(self, project):
        """Current sonar.exclusions for a project: (values, set_on_project).
        Inherited (org-level) values are returned with set_on_project=False."""
        data = self.get("api/settings/values", component=project, keys="sonar.exclusions")
        for st in data.get("settings", []):
            if st.get("key") == "sonar.exclusions":
                vals = st.get("values") or [v for v in (st.get("value") or "").split(",") if v]
                return [v.strip() for v in vals if v.strip()], not st.get("inherited", False)
        return [], False

    def branches(self, project):
        return self.get("api/project_branches/list", project=project).get("branches", [])

    def ncloc(self, project, branch, is_main=False):
        params = {"component": project, "metricKeys": "ncloc"}
        if branch:
            params["branch"] = branch
        try:
            data = self.get("api/measures/component", **params)
        except urllib.error.HTTPError as e:
            if e.code != 404 or not is_main:
                raise
            params.pop("branch", None)          # some setups only answer the main branch without it
            data = self.get("api/measures/component", **params)
        m = data["component"].get("measures", [])
        return int(next((x.get("value", 0) for x in m if x["metric"] == "ncloc"), 0) or 0)

    def files(self, project, branch, is_main=False):
        try:
            return self._files(project, branch)
        except urllib.error.HTTPError as e:
            if e.code != 404 or not is_main or not branch:
                raise
            return self._files(project, None)    # main branch: retry without the branch parameter

    def _files(self, project, branch):
        """All main-code files (qualifier FIL) with ncloc. Test files (UTS)
        are already excluded from LOC by Sonar, so they are not fetched."""
        out, page, truncated = [], 1, False
        while True:
            params = {"component": project, "metricKeys": "ncloc", "qualifiers": "FIL",
                      "strategy": "leaves", "ps": 500, "p": page}
            if branch:
                params["branch"] = branch
            try:
                data = self.get("api/measures/component_tree", **params)
            except urllib.error.HTTPError as e:
                if e.code == 400 and out:      # paging ceiling reached
                    truncated = True
                    break
                raise
            comps = data.get("components", [])
            for c in comps:
                n = next((int(m.get("value", 0) or 0) for m in c.get("measures", [])
                          if m["metric"] == "ncloc"), 0)
                out.append((c.get("path", c.get("key", "")), n, c.get("language", "")))
            total = data.get("paging", {}).get("total", len(out))
            if not comps or len(out) >= total:
                break
            page += 1
        return out, truncated


def is_long_lived(b):
    t = (b.get("type") or "").upper()
    return b.get("isMain") or t in ("LONG", "BRANCH", "")


# ------------------------------------------------------------------ main flow
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--org", required=True, help="SonarQube Cloud organization key")
    ap.add_argument("--host", default="https://sonarqube.us",
                    help="https://sonarqube.us (default, US region) or https://sonarcloud.io (EU region)")
    ap.add_argument("--project", help="analyze one project key only")
    ap.add_argument("--top", type=int, default=50, help="deep-analyze the N largest projects (default 50)")
    ap.add_argument("--limit", type=int, default=0, help="only rank the first N projects listed (testing)")
    ap.add_argument("--include-short", action="store_true",
                    help="also consider short-lived branches when finding the largest")
    ap.add_argument("--config-exts", default="xml,yaml,yml,json",
                    help="extensions treated as configuration (default xml,yaml,yml,json)")
    ap.add_argument("--org-exclusions", default="",
                    help="comma-separated patterns set (or to be set) at org level; merged into every "
                         "project's plan, because a project-level list REPLACES the org list")
    ap.add_argument("--pause", type=float, default=0.2, help="seconds between API calls")
    ap.add_argument("--out", default="loc_reduction", help="output folder")
    a = ap.parse_args()

    token = os.environ.get("SONAR_TOKEN")
    if not token:
        sys.exit("Set SONAR_TOKEN first (export SONAR_TOKEN=...)")
    config_exts = {x.strip().lower().lstrip(".") for x in a.config_exts.split(",") if x.strip()}
    os.makedirs(os.path.join(a.out, "suggested_filters"), exist_ok=True)
    s = Sonar(a.host, token, a.pause)

    # 1. rank projects by largest long-lived branch
    projects = [(a.project, a.project)] if a.project else s.projects(a.org)
    if a.limit:
        projects = projects[: a.limit]
    print(f"Ranking {len(projects)} project(s) by largest long-lived branch ...")
    ranked, branch_rows, types_seen, errors, not_analyzed = [], [], Counter(), [], []
    is_main_of = {}
    for i, (key, name) in enumerate(projects, 1):
        try:
            sizes, main_names = [], set()
            for b in s.branches(key):
                types_seen[(b.get("type") or "?")] += 1
                long_lived = is_long_lived(b)
                if not long_lived and not a.include_short:
                    continue
                if not b.get("analysisDate"):      # imported but never analyzed: no LOC yet
                    continue
                n = s.ncloc(key, b["name"], is_main=bool(b.get("isMain")))
                sizes.append((n, b["name"], b.get("type", ""), b.get("analysisDate", "")))
                if b.get("isMain"):
                    main_names.add(b["name"])
            if not sizes:
                not_analyzed.append(key)
                continue
            sizes.sort(reverse=True)
            for n, bname, btype, when in sizes:
                branch_rows.append({"project_key": key, "branch": bname, "type": btype,
                                    "ncloc": n, "last_analysis": when,
                                    "is_billed_branch": bname == sizes[0][1]})
            ranked.append({"project_key": key, "project_name": name, "largest_branch": sizes[0][1],
                           "ncloc": sizes[0][0], "long_lived_branches": len(sizes),
                           "second_largest_ncloc": sizes[1][0] if len(sizes) > 1 else ""})
            is_main_of[key] = sizes[0][1] in main_names
        except Exception as e:
            errors.append((key, describe(e)))
        if i % 25 == 0:
            print(f"  ...{i}/{len(projects)}")
    ranked.sort(key=lambda r: -r["ncloc"])
    grand = sum(r["ncloc"] for r in ranked)

    # 2-4. deep analysis of top N
    deep = ranked[: a.top] if not a.project else ranked
    print(f"\nDeep analysis of {len(deep)} project(s) (file-level) ...")
    summary_rows, ext_rows, org_ext = [], [], Counter()
    plan_rows = []
    org_excl = [x.strip() for x in a.org_exclusions.split(",") if x.strip()]
    common = defaultdict(set)   # path-independent pattern -> projects using it
    for r in deep:
        key, branch = r["project_key"], r["largest_branch"]
        try:
            files, truncated = s.files(key, branch, is_main=is_main_of.get(key, False))
        except Exception as e:
            errors.append((key, f"file listing: {describe(e)}"))
            continue
        tagged = [(p, n, classify(p, config_exts)) for p, n, _ in files]
        cat = Counter()
        ext_loc, ext_cnt = Counter(), Counter()
        for p, n, c in tagged:
            cat[c] += n
            ext_loc[ext_of(p)] += n
            ext_cnt[ext_of(p)] += 1
        for e, n in ext_loc.most_common():
            ext_rows.append({"project_key": key, "extension": e, "files": ext_cnt[e], "ncloc": n,
                             "pct_of_project": round(100 * n / r["ncloc"], 1) if r["ncloc"] else 0})
            org_ext[e] += n
        reducible = cat["test"] + cat["config"] + cat["generated"]
        langs = {l for _, _, l in files}
        notes = []
        if truncated:
            notes.append("file list truncated by API paging; figures are a lower bound")
        if langs & {"cs", "vbnet"} and (ext_loc["json"] or ext_loc["yaml"] or ext_loc["yml"]):
            notes.append(".NET with JSON/YAML: check sonar.scanner.scanAll (multi-language analysis)")
        if r["second_largest_ncloc"] != "":
            notes.append(f"{r['long_lived_branches']} long-lived branches: re-analyze all after filters")
        summary_rows.append({
            "project_key": key, "billed_branch": branch, "ncloc": r["ncloc"],
            "test_candidates": cat["test"], "config_candidates": cat["config"],
            "generated_vendor_candidates": cat["generated"], "protected_kept": cat["protected"],
            "reducible_ncloc": reducible,
            "reducible_pct": round(100 * reducible / r["ncloc"], 1) if r["ncloc"] else 0,
            "notes": "; ".join(notes)})

        # starter filters, minus any pattern that would exclude a critical file
        crit_paths = [p for p, _, c in tagged if c == "protected"]
        blocked = {}

        def safe(pats):
            keep = []
            for pat in pats:
                why = critical_reason(pat, paths=crit_paths)
                if why:
                    blocked[pat] = why
                else:
                    keep.append(pat)
            return keep
        excl = safe(suggest_patterns(tagged, "config", config_exts) + generated_patterns(tagged))
        tests = safe(test_patterns(tagged))
        for pat in safe(generated_patterns(tagged)) + tests:
            if pat.startswith("**/"):          # folder/suffix patterns apply anywhere
                common[pat].add(key)
        fname = re.sub(r"[^A-Za-z0-9._-]", "_", key) + ".properties"
        with open(os.path.join(a.out, "suggested_filters", fname), "w") as fh:
            fh.write(f"# STARTER filters for {key} (billed branch: {branch}). REVIEW BEFORE USE.\n")
            fh.write(f"# Est. reducible LOC: {reducible:,} of {r['ncloc']:,} "
                     f"(tests {cat['test']:,}, config {cat['config']:,}, generated/vendor {cat['generated']:,})\n")
            fh.write("# Critical files (build descriptors, CI/CD, IaC: see critical_files.txt) are never matched.\n")
            fh.write("# Excluded files lose ALL analysis, including secrets detection: check config\n"
                     "# YAML/JSON/XML for credentials before excluding it.\n")
            fh.write("# A project-level sonar.exclusions REPLACES the org-level list: merge in the\n"
                     "# patterns from _org_common.properties if both are used.\n")
            fh.write("# Prefer setting these in Project Settings > Analysis Scope (applies to all branches).\n\n")
            fh.write("# OPTION 1 (UI only, simplest): paste into Project Settings > Analysis Scope >\n"
                     "# Source File Exclusions. Removes config, generated/vendored code AND\n"
                     "# misplaced tests from main code, so they no longer count as LOC.\n")
            allx = excl + tests
            fh.write("sonar.exclusions=" + ",\\\n  ".join(allx) + "\n\n" if allx else "# (none)\n\n")
            if tests:
                fh.write("# OPTION 2 (better for tests): keep test analysis by reclassifying them.\n"
                         "# sonar.tests is a scan setting, so this goes in the central workflow or\n"
                         "# scanner config, together with the exclusions above:\n"
                         "#   sonar.tests=<same root as sonar.sources>\n"
                         "#   sonar.test.inclusions=" + ",".join(tests) + "\n"
                         "# Maven, Gradle and .NET scanners classify tests automatically when the\n"
                         "# build layout is standard; misplaced tests are mostly a CLI-scanner issue.\n")
        # action plan row: current project list + org list + suggestions, de-duplicated
        try:
            current, on_project = s.exclusions(key)
        except Exception as e:
            current, on_project = [], False
            errors.append((key, f"reading sonar.exclusions: {describe(e)}"))
        own = current if on_project else []
        # existing project patterns are kept as they are (flagged if unsafe); new ones must be safe
        warnings = [f"existing pattern {p} {critical_reason(p, paths=crit_paths)}"
                    for p in own if critical_reason(p, paths=crit_paths)]
        final = list(dict.fromkeys(own + safe([p for p in org_excl if p not in own]) + allx))
        plan_rows.append({
            "project_key": key, "apply": "no", "billed_branch": branch, "ncloc": r["ncloc"],
            "reducible_ncloc": reducible,
            "reducible_pct": round(100 * reducible / r["ncloc"], 1) if r["ncloc"] else 0,
            "json_ncloc": ext_loc["json"], "xml_ncloc": ext_loc["xml"],
            "yaml_ncloc": ext_loc["yaml"] + ext_loc["yml"],
            "current_exclusions": ";".join(current),
            "current_source": "project" if on_project else ("org (inherited)" if current else "none"),
            "final_exclusions": ";".join(final),
            "long_lived_branches": r["long_lived_branches"],
            "critical_files_kept": len(crit_paths),
            "blocked_patterns": "; ".join(f"{p} ({why})" for p, why in blocked.items()),
            "warnings": "; ".join(warnings)})
        print(f"  {key}: reducible ~{reducible:,} of {r['ncloc']:,} LOC")

    # org-level common list: path-independent patterns used by 2+ projects
    shared = sorted((p for p, ks in common.items() if len(ks) >= 2), key=lambda p: -len(common[p]))
    with open(os.path.join(a.out, "suggested_filters", "_org_common.properties"), "w") as fh:
        fh.write("# Patterns found in 2+ of the analyzed projects. Candidate org-level list\n"
                 "# (Organization > Administration > Analysis Scope, Enterprise plan). REVIEW BEFORE USE.\n")
        for p in shared:
            fh.write(f"# {p}: {len(common[p])} project(s)\n")
        fh.write("sonar.exclusions=" + ",\\\n  ".join(shared) + "\n" if shared else "# (none)\n")

    # write reports
    def dump(name, rows):
        with open(os.path.join(a.out, name), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["project_key"])
            w.writeheader()
            w.writerows({k: csv_safe(v) for k, v in row.items()} for row in rows)
    summary_rows.sort(key=lambda r: -r["reducible_ncloc"])
    dump("1_projects_ranked_by_loc.csv", ranked)
    dump("2_reduction_candidates.csv", summary_rows)
    dump("3_loc_by_extension.csv", ext_rows)
    dump("4_long_lived_branches_to_reanalyze.csv", branch_rows)
    plan_rows.sort(key=lambda r: -r["reducible_ncloc"])
    dump("5_exclusion_plan.csv", plan_rows)
    dump("0_skipped_and_errors.csv",
         [{"project_key": k, "status": "not analyzed yet", "detail": "no analysis on any long-lived branch"}
          for k in not_analyzed] +
         [{"project_key": k, "status": "error", "detail": e} for k, e in errors])

    total_red = sum(r["reducible_ncloc"] for r in summary_rows)
    deep_loc = sum(r["ncloc"] for r in deep)
    print(f"\n==== Summary ({s.calls} API calls) ====")
    print(f"Org LOC (largest long-lived branch per project): {grand:,} across {len(ranked)} projects")
    print(f"Top {len(deep)} projects hold {deep_loc:,} LOC ({100*deep_loc/grand:.1f}% of total)" if grand else "")
    print(f"Estimated reducible in those projects: {total_red:,} LOC "
          f"({100*total_red/deep_loc:.1f}% of their LOC)" if deep_loc else "")
    print("\nTop extensions in analyzed projects:")
    for e, n in org_ext.most_common(10):
        print(f"  .{e:10} {n:>14,}")
    print("\nTop 10 projects by reducible LOC:")
    for r in summary_rows[:10]:
        print(f"  {r['project_key'][:48]:48} {r['reducible_ncloc']:>11,} ({r['reducible_pct']}%)")
    print(f"\nBranch types seen: {dict(types_seen)}  "
          f"({'short-lived included' if a.include_short else 'short-lived ignored'})")
    if not_analyzed:
        print(f"\nSkipped {len(not_analyzed)} project(s) never analyzed on a long-lived branch "
              "(no LOC to reduce). Listed in 0_skipped_and_errors.csv.")
    if errors:
        print(f"\n{len(errors)} error(s), first 5:")
        for k, e in errors[:5]:
            print(f"  {k}: {e}")
    n404 = sum(1 for _, e in errors if e.startswith("HTTP 404"))
    if n404 and n404 >= len(projects) / 2:
        print(f"\n{n404} of {len(projects)} project(s) returned HTTP 404 when reading LOC, although the project\n"
              "and branch lists were readable. SonarQube Cloud answers 404 when the token cannot view a\n"
              "project. Check that:\n"
              "  1. SONAR_TOKEN is a personal user token (My Account > Security), not a scoped\n"
              "     organization token or an analysis-only token;\n"
              "  2. that user has Browse permission on the projects (private projects are not visible\n"
              "     to organization admins by default);\n"
              "  3. the same user sees Lines of Code for one of these projects in the SonarQube UI.")
    print(f"\nReports written to {os.path.abspath(a.out)}/")
    if plan_rows:
        print("Next: review 5_exclusion_plan.csv, set apply=yes on approved rows, then run\n"
              f"  python3 sonar_apply_exclusions.py --org {a.org} --plan {os.path.join(a.out, '5_exclusion_plan.csv')}\n")


if __name__ == "__main__":
    main()
