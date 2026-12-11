#!/usr/bin/env python3
"""
sonar_apply_exclusions.py - Apply reviewed exclusion filters to many SonarQube Cloud
projects through the Web API, from the plan written by sonar_loc_reduction.py.

Workflow:
  1. sonar_loc_reduction.py writes 5_exclusion_plan.csv (one row per project).
  2. The platform team reviews it: edits final_exclusions if needed and sets
     apply=yes on approved rows (in Excel: filter, then fill down).
  3. This script, DRY RUN by default, shows what would change per project.
  4. With --apply it:
       - saves every project's current sonar.exclusions to a backup CSV first,
       - sets Project Settings > Analysis Scope > Source File Exclusions
         (api/settings/set, key sonar.exclusions) for each approved project,
       - reads the value back to verify, and logs the result per project.
     Before that, every NEW pattern (not already set on the project) is checked against
     critical_files.txt. Patterns that would exclude build descriptors, CI/CD or IaC files
     are skipped and logged, even if they were typed into the plan by hand.
  5. --rollback <backup.csv> restores the previous values (or resets the
     project to inherit the org-level list, if it had no project value).

The new exclusions take effect on each branch's NEXT analysis: re-analyze every
long-lived branch (4_long_lived_branches_to_reanalyze.csv), or the billed LOC
does not drop. A sonar.exclusions value in sonar-project.properties or in CI
arguments overrides this setting for that scan.

Token: a user token with Administer permission on the projects (org admin for bulk).
Python 3.8+, standard library only.

Examples:
  export SONAR_TOKEN=xxxx
  python3 sonar_apply_exclusions.py --org my-org --plan loc_reduction/5_exclusion_plan.csv
  python3 sonar_apply_exclusions.py --org my-org --plan loc_reduction/5_exclusion_plan.csv --apply
  python3 sonar_apply_exclusions.py --org my-org --rollback apply_runs/backup_20261210-101500.csv --apply
"""
import argparse, csv, json, os, sys, time
import urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sonar_loc_reduction import (OPENER, check_host, critical_reason,  # noqa: E402
                                 csv_safe, csv_unsafe)  # shared: no redirects, HTTPS only, critical_files.txt

KEY = "sonar.exclusions"


class Sonar:
    def __init__(self, host, token, pause):
        self.host, self.pause = check_host(host), pause
        self.auth = f"Bearer {token}"

    def call(self, method, path, params):
        """params: list of (name, value) pairs, so multi-value 'values' can repeat."""
        query = urllib.parse.urlencode(params)
        url = f"{self.host}/{path}" + (f"?{query}" if method == "GET" else "")
        body = query.encode() if method == "POST" else None
        for attempt in range(6):
            req = urllib.request.Request(url, data=body, method=method,
                                         headers={"Authorization": self.auth,
                                                  "Content-Type": "application/x-www-form-urlencoded"})
            try:
                with OPENER.open(req, timeout=60) as r:
                    time.sleep(self.pause)
                    raw = r.read().decode()
                    return json.loads(raw) if raw.strip() else {}
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                detail = e.read().decode(errors="ignore")[:300]
                raise RuntimeError(f"HTTP {e.code} on {path}: {detail}") from None
            except urllib.error.URLError:
                if attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                raise

    def current(self, project):
        """(values, set_on_project). Inherited org-level values come back with False."""
        data = self.call("GET", "api/settings/values", [("component", project), ("keys", KEY)])
        for st in data.get("settings", []):
            if st.get("key") == KEY:
                vals = st.get("values") or [v for v in (st.get("value") or "").split(",") if v]
                return [v.strip() for v in vals if v.strip()], not st.get("inherited", False)
        return [], False

    def set(self, project, values):
        self.call("POST", "api/settings/set",
                  [("component", project), ("key", KEY)] + [("values", v) for v in values])

    def reset(self, project):
        self.call("POST", "api/settings/reset", [("component", project), ("keys", KEY)])


def split(cell):
    return [csv_unsafe(p.strip()) for p in (cell or "").replace("\n", ";").split(";") if p.strip()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--org", required=True, help="SonarQube Cloud organization key (recorded in logs)")
    ap.add_argument("--host", default="https://sonarqube.us", help="or https://sonarcloud.io (EU region)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--plan", help="5_exclusion_plan.csv from sonar_loc_reduction.py (rows with apply=yes)")
    src.add_argument("--rollback", help="backup CSV written by an earlier --apply run")
    ap.add_argument("--projects", default="", help="comma-separated project keys: limit to these rows")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ap.add_argument("--pause", type=float, default=0.3, help="seconds between API calls")
    ap.add_argument("--out", default="apply_runs", help="folder for backup and log CSVs")
    a = ap.parse_args()

    token = os.environ.get("SONAR_TOKEN")
    if not token:
        sys.exit("Set SONAR_TOKEN first (export SONAR_TOKEN=...)")
    s = Sonar(a.host, token, a.pause)
    only = {k.strip() for k in a.projects.split(",") if k.strip()}

    # targets: (project, desired values or None for 'reset to inherit')
    targets = []
    with open(a.plan or a.rollback, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            key = (row.get("project_key") or "").strip()
            if not key or (only and key not in only):
                continue
            if a.plan:
                if (row.get("apply") or "").strip().lower() not in ("yes", "y", "true", "1"):
                    continue
                vals = split(row.get("final_exclusions"))
                if not vals:
                    print(f"  skip {key}: final_exclusions is empty")
                    continue
                targets.append((key, vals))
            else:
                had = (row.get("had_project_value") or "").strip().lower() == "true"
                prev = split(row.get("previous_exclusions"))
                targets.append((key, prev if had and prev else None))

    mode = "ROLLBACK" if a.rollback else "APPLY"
    print(f"{mode} {'(live)' if a.apply else '(DRY RUN: nothing will change; add --apply)'}: "
          f"{len(targets)} project(s) in org {a.org}")
    if not targets:
        print("Nothing to do. In the plan, set apply=yes on the rows to change.")
        return

    os.makedirs(a.out, exist_ok=True)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while any(f.endswith(stamp + ".csv") for f in os.listdir(a.out)):   # never overwrite a backup
        n += 1
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{n}"
    def dump(name, rows):
        path = os.path.join(a.out, name)
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["project_key"])
            w.writeheader()
            w.writerows({k: csv_safe(v) for k, v in row.items()} for row in rows)
        return path

    backup_rows, log_rows = [], []
    changed = failed = unchanged = 0
    for i, (key, want) in enumerate(targets, 1):
        try:
            cur, on_project = s.current(key)
        except Exception as e:
            failed += 1
            log_rows.append({"project_key": key, "result": "error reading", "detail": str(e)})
            print(f"  [{i}/{len(targets)}] {key}: ERROR reading current value: {e}")
            continue
        backup_rows.append({"project_key": key, "had_project_value": on_project,
                            "previous_exclusions": ";".join(cur if on_project else [])})
        if a.plan:
            # safety net: never add a pattern that would exclude critical files
            own = cur if on_project else []
            unsafe = {p: critical_reason(p) for p in want if p not in own}
            unsafe = {p: why for p, why in unsafe.items() if why}
            for p, why in unsafe.items():
                print(f"  [{i}/{len(targets)}] {key}: SKIPPED pattern {p}: {why}")
                log_rows.append({"project_key": key, "result": "skipped pattern (critical files)",
                                 "detail": f"{p}: {why}"})
            want = [p for p in want if p not in unsafe]
            if not want:
                unchanged += 1
                log_rows.append({"project_key": key, "result": "unchanged: no safe patterns", "detail": ""})
                print(f"  [{i}/{len(targets)}] {key}: nothing safe to apply")
                continue
        if want is None:
            todo = "reset to inherit org-level" if on_project else None
        else:
            todo = None if (on_project and cur == want) else "set"
        if not todo:
            unchanged += 1
            log_rows.append({"project_key": key, "result": "unchanged", "detail": ""})
            print(f"  [{i}/{len(targets)}] {key}: already up to date")
            continue
        added = [p for p in (want or []) if p not in cur]
        removed = [p for p in cur if p not in (want or [])] if on_project else []
        print(f"  [{i}/{len(targets)}] {key}: {todo}"
              + (f"  +{len(added)} pattern(s)" if added else "")
              + (f"  -{len(removed)} pattern(s)" if removed else "")
              + ("" if on_project else
                 f"  (today: inherits org list, {len(cur)} pattern(s))" if cur else "  (today: no exclusions)"))
        for p in added:
            print(f"        + {p}")
        for p in removed:
            print(f"        - {p}")
        if not a.apply:
            log_rows.append({"project_key": key, "result": f"dry run: would {todo}",
                             "detail": ";".join(want or [])})
            continue
        try:
            dump(f"backup_{stamp}.csv", backup_rows)   # saved to disk BEFORE this project is changed
            s.reset(key) if want is None else s.set(key, want)
            after, after_on_project = s.current(key)
            ok = (not after_on_project) if want is None else (after_on_project and after == want)
            if not ok:
                raise RuntimeError(f"read-back mismatch: {after}")
            changed += 1
            log_rows.append({"project_key": key, "result": "done: " + todo, "detail": ";".join(after)})
        except Exception as e:
            failed += 1
            log_rows.append({"project_key": key, "result": "error writing", "detail": str(e)})
            print(f"        ERROR: {e}")

    log = dump(f"{'live' if a.apply else 'dryrun'}_{mode.lower()}_log_{stamp}.csv", log_rows)
    print(f"\nLog: {log}")
    if a.apply:
        backup = dump(f"backup_{stamp}.csv", backup_rows)
        print(f"Backup of previous values: {backup}")
        print(f"  undo with: python3 {sys.argv[0]} --org {a.org} --rollback {backup} --apply")
        print(f"\nChanged {changed}, unchanged {unchanged}, failed {failed}.")
        print("NEXT: re-analyze every long-lived branch of the changed projects "
              "(4_long_lived_branches_to_reanalyze.csv). LOC drops only after each branch is re-scanned.")
    else:
        print(f"\nDry run: {len(targets) - unchanged - failed} would change, {unchanged} unchanged, "
              f"{failed} failed. Re-run with --apply to make the changes.")


if __name__ == "__main__":
    main()
