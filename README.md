# Sonar LOC reduction toolkit

Finds lines of code that SonarQube Cloud counts toward your license but that usually should not be
analyzed as main code: tests, configuration (XML/JSON/YAML) and generated or vendored files. It then
helps you exclude them in bulk, safely.


## How it works

```
 sonar_loc_reduction.py        You review in Excel           sonar_apply_exclusions.py
 (read-only)                   (set apply = yes / no)        (dry run first, then --apply)
 ───────────────────────►      ───────────────────────►      ─────────────────────────────►
 Reads SonarQube API,          5_exclusion_plan.csv          Sets Source File Exclusions on
 writes CSV reports            on your machine               approved projects only
```

1. **Analyze (read-only).** The first script reads your SonarQube Cloud organization and writes the
   results to CSV files on your machine. It changes nothing.
2. **Decide.** You open the plan in Excel, review the suggested exclusions, and set `apply` to `yes`
   or `no` for each project.
3. **Apply.** The second script applies only the rows marked `yes`. It shows a dry run first, backs up
   every project's current value, and can roll back with one command.
4. **Pilot, then roll out.** Apply to 1 or 2 pilot projects first, re-scan and check them, then
   apply to the rest in waves.

## How SonarQube Cloud counts LOC

- **Each project counts once, at the size of its largest branch.** If `main` has 100,000 LOC and
  `develop` has 120,000 LOC, the project counts as 120,000 LOC.
- **Long-lived branches count; pull requests don't.** Branches such as `main`, `develop` and
  `release/*` are kept and analyzed as full branches, so any of them can be the largest.
- **Your license usage is the total across your private projects.**

Why this matters when reducing LOC:
- New exclusions only take effect when a branch is **analyzed again**.
- If you re-scan only `main`, another long-lived branch (for example `develop`) still has the old,
  larger LOC and becomes the counted branch. **Re-scan every long-lived branch** of each project.
  The toolkit lists them in `4_long_lived_branches_to_reanalyze.csv`.
- Long-lived branches that are no longer used still count. Deleting them in SonarQube Cloud
  (**Project > Administration > Branches and Pull Requests**) is another quick way to reduce LOC.

## What this toolkit touches (and what it doesn't)

**It only talks to the SonarQube Cloud Web API, over HTTPS, using your token.** It does not:
- access, clone or change your source code repositories (GitHub, GitLab, Azure DevOps, Bitbucket),
- change CI/CD pipelines, scanner configuration or `sonar-project.properties` files,
- change quality profiles, quality gates, permissions, issues or analysis history,
- send data anywhere other than your SonarQube Cloud host. No telemetry, no third-party services.

All results are written as local files in the folder where you run it.

Every API call the toolkit makes:

| Script | Endpoint | Method | Purpose |
|---|---|---|---|
| `sonar_loc_reduction.py` | `api/projects/search` or `api/components/search` | GET | List the organization's projects |
| | `api/project_branches/list` | GET | List each project's branches |
| | `api/measures/component` | GET | LOC per branch |
| | `api/measures/component_tree` | GET | LOC per file, to find tests, config and generated files |
| | `api/settings/values` | GET | Read current exclusions |
| `sonar_apply_exclusions.py` | `api/settings/values` | GET | Read current exclusions (backup, and verify after writing) |
| | `api/settings/set` | POST | Set `sonar.exclusions` on an approved project (only with `--apply`) |
| | `api/settings/reset` | POST | Rollback only: return a project to the org-level list (only with `--apply`) |

The only write calls are the two POSTs, and only for rows marked `apply=yes`, only with `--apply`.
They change one setting: **Source File Exclusions** (`sonar.exclusions`).

## Security

- **No third-party packages.** Only the Python standard library is used, so there is nothing to install and no dependency risk.
- **Token:** read only from the `SONAR_TOKEN` environment variable, never printed or written to a file.
  It is sent only to the `--host` URL, only over HTTPS (`http://` is refused), and redirects are
  never followed, so the token cannot be forwarded to another server.
- **TLS certificates are verified** for every request.
- **Least privilege:** step 3 (analysis) needs only *Browse*. Use a token with *Administer* only
  for step 6 (apply), and revoke it when the rollout is finished.
- **Output files** (`loc_reduction/`, `apply_runs/`) contain your project names and file paths.
  Treat them as internal. Text cells are written so Excel cannot run them as formulas.
- **Rate limits:** the scripts pause between calls and back off automatically on HTTP 429 and 5xx errors.

## Critical files are never excluded

> **Build files, CI/CD pipelines and infrastructure-as-code files always stay scanned.**
> The toolkit never adds an exclusion that would stop SonarQube from analyzing them, so their
> security and quality checks keep running.

The protected files are listed in [`critical_files.txt`](critical_files.txt):

| Type | Examples |
|---|---|
| Build and dependency files | `pom.xml`, `package.json`, `build.gradle`, `requirements*.txt`, `pyproject.toml`, `go.mod`, `*.csproj`, `*.sln` |
| Application config with security rules | `web.config`, `app.config`, `web.xml`, `AndroidManifest.xml` |
| Containers | `Dockerfile`, `docker-compose*.yml` |
| CI/CD pipelines | everything in `.github/` (GitHub Actions) and `.circleci/`, `.gitlab-ci.yml`, `azure-pipelines*.yml`, `bitbucket-pipelines.yml`, `buildspec.yml`, `Jenkinsfile` |
| Infrastructure as code | `*.tf`, `*.tfvars`, Helm charts, `kustomization.yaml`, `serverless.yml`, CloudFormation templates, and the folders `k8s/`, `kubernetes/`, `helm/`, `charts/`, `manifests/`, `deploy/`, `deployment/`, `infra/`, `terraform/`, `cloudformation/` |

The list is checked twice:
1. **When the plan is built:** suggested patterns never match a critical file in the project. Broad
   patterns such as `**/*.xml` or `**/*.json` are never suggested, because they would also catch a
   `pom.xml` or `package.json` added later. Any pattern removed for this reason is listed in the
   plan's `blocked_patterns` column.
2. **Right before applying:** every new pattern is checked again, including patterns typed into the
   plan by hand. A pattern such as `**/*.xml` or `**/.github/**` is **skipped**, shown in the dry run
   as `SKIPPED pattern ...`, and logged. The other patterns for that project are still applied.

Exclusions a project already had are never removed. If one of them already matches a critical file,
it is flagged in the plan's `warnings` column for you to review.

To protect more files, add a line to `critical_files.txt` (for example `**/openapi.yaml`). Both
scripts read it on every run.

---

## Prerequisites

| What | Details |
|---|---|
| Python 3.8 or newer | `python3 --version`. Uses only the standard library: nothing to `pip install`. |
| Network access | HTTPS to `https://sonarqube.us` (or `https://sonarcloud.io` for the EU region). |
| SonarQube Cloud organization key | Shown in the URL: `https://sonarqube.us/organizations/<org-key>` |
| A SonarQube Cloud token | **My Account > Security > Generate Token**. Step 3 (analyze) needs *Browse* on the projects to analyze. Step 6 (apply) needs *Administer* on the projects (an org admin token is simplest for bulk). |

Runs on macOS, Linux and Windows. On Windows use `py` instead of `python3` and `set` (cmd) or
`$env:` (PowerShell) instead of `export`.

### SonarQube Cloud region

Both scripts connect to the **US region (`https://sonarqube.us`) by default**. Check the address
you use to sign in to SonarQube Cloud:

| You sign in at | Region | What to do |
|---|---|---|
| `https://sonarqube.us` | US | Nothing: this is the default. |
| `https://sonarcloud.io` | EU | Add `--host https://sonarcloud.io` to **every** command (analyze, dry run, apply, rollback). |

EU example:

```bash
python3 sonar_loc_reduction.py --org <org-key> --top 5 --host https://sonarcloud.io
python3 sonar_apply_exclusions.py --org <org-key> --plan loc_reduction/5_exclusion_plan.csv --host https://sonarcloud.io
```

A token only works in the region where it was created. Using the wrong region gives
`HTTP Error 401` or `HTTP Error 404`.

---

## Quick start

### 0. Get the files

Unzip the package (or clone your copy of the repository) and open a terminal in the folder:

```bash
cd sonar-loc-toolkit
```

### 1. (Optional) Try it with no SonarQube access

Runs the built-in tests against a fake SonarQube API, to confirm Python works. About 5 seconds.

```bash
python3 -m unittest discover -s tests -v
```

Expected: `OK` at the end.

### 2. Set your token

Enter the token without it showing on screen or being saved in your shell history:

```bash
read -rs SONAR_TOKEN && export SONAR_TOKEN
```

Paste the token and press Enter (nothing is displayed). On Windows PowerShell:
`$env:SONAR_TOKEN = Read-Host -MaskInput "Token"` (PowerShell 7.1 or newer).

The token is read from this environment variable only. It is never printed or written to output
files or logs. When you are done, run `unset SONAR_TOKEN` or close the terminal.

> **Tip:** type commands by hand rather than pasting from a document or chat. Word processors turn
> `--` into a long dash (`—`), which causes `unrecognized arguments` or `HTTP Error 404`.

### 3. Analyze (read-only)

Start with the 5 largest projects:

```bash
python3 sonar_loc_reduction.py --org <org-key> --top 5
```

Options:
- `--host https://sonarcloud.io` if your organization is in the EU region (default is `https://sonarqube.us`)
- `--project <project-key>` to analyze a single project
- `--top 50` (or more) once you are happy with the first results
- `--org-exclusions "pattern1,pattern2"` if your organization already sets exclusions at org level
  (a project-level list *replaces* the org list, so the plan merges it in)

Results are written to the `loc_reduction/` folder (see [Output files](#output-files)).

### 4. Review the plan

> **File:** `loc_reduction/5_exclusion_plan.csv` (one row per project)
> **Column to change:** `apply` (column **B**). Type `yes` to apply, leave `no` to skip.
> **What gets applied:** the patterns in `final_exclusions` (column **L**), separated by `;`.
> **Everything else is read-only.** Change only column **B**, and optionally column **L**.

#### What to change in Excel

Only two columns can be edited. All other columns are information to help you decide.

```
        A               B        ...   L                              ...
  1  project_key       apply           final_exclusions
  2  oneagent          yes   <-- B2    lambda/boto3/**;...   <-- L2 (optional: review / trim)
  3  my-other-project  no    <-- leave as "no" to skip this project
```

- **Column B (`apply`)**: click the cell on the project's row (for example **B2**) and type `yes`.
  Case doesn't matter: `yes`, `Yes`, `y`, `true` and `1` all count as yes. Anything else, or an
  empty cell, means skip.
- **Column L (`final_exclusions`)** (optional): this is the full list that will be written to the
  project, separated by `;`. To keep a folder analyzed, delete its pattern and the `;` next to it.
  To add one, type `;` and the new pattern at the end. If L is empty, the row is skipped even when
  B is `yes`.
- **Don't change** `project_key` (column A) or delete, rename, reorder or insert columns: the script
  finds columns by their header name in row 1.

#### All columns (A to P)

| Col | Header | Meaning | Edit? |
|---|---|---|---|
| A | `project_key` | SonarQube project key | No |
| **B** | **`apply`** | **`yes` = apply this row, `no` = skip it (default)** | **Yes** |
| C | `billed_branch` | Branch that counts toward your LOC (largest long-lived branch) | No |
| D | `ncloc` | LOC billed for this project today | No |
| E | `reducible_ncloc` | Estimated LOC saved if this row is applied | No |
| F | `reducible_pct` | E as a % of D | No |
| G | `json_ncloc` | LOC in `.json` files | No |
| H | `xml_ncloc` | LOC in `.xml` files | No |
| I | `yaml_ncloc` | LOC in `.yaml` / `.yml` files | No |
| J | `current_exclusions` | Exclusions set today | No |
| K | `current_source` | Where today's exclusions come from: `project`, `org (inherited)` or `none` | No |
| **L** | **`final_exclusions`** | **Exclusions that will be set: today's list plus the suggestions** | **Optional:** remove or add patterns |
| M | `long_lived_branches` | Number of long-lived branches to re-scan after applying (step 7) | No |
| N | `critical_files_kept` | Number of critical files in the project that stay scanned | No |
| O | `blocked_patterns` | Patterns left out because they would exclude critical files | No |
| P | `warnings` | Existing exclusions that already match a critical file: review these | No |

Tip: Excel cuts off long text. To read a full cell (for example L2), click it and read it in the
formula bar, or widen the column by double-clicking the border between the column letters.

#### Steps

1. Open the file in Excel and sort by `reducible_ncloc` to see the biggest savings.
2. Check `final_exclusions` for each project you want to change. Delete any pattern you want to keep analyzed.
3. **For the pilot, set `apply` to `yes` on 1 or 2 projects only** (see
   [Pilot first, then roll out](#pilot-first-then-roll-out)). Leave the others as `no`.
   Later, for many rows: **Data > Filter**, filter the rows you want, type `yes` in the first visible
   `apply` cell, select down the column and press **Ctrl+D** (Mac: **Cmd+D**) to fill.
4. Save it **as CSV, with the same file name**: **File > Save As > CSV UTF-8 (Comma delimited)**.
   If Excel asks whether to keep the format, choose **Keep Current Format** / **Use CSV**.
   Do not save as `.xlsx`: the apply script reads only the CSV.

Nothing is applied until a row says `apply=yes`.

### 5. Dry run (changes nothing)

Shows, per project, every pattern that would be added or removed:

```bash
python3 sonar_apply_exclusions.py --org <org-key> --plan loc_reduction/5_exclusion_plan.csv
```

### 6. Apply to the pilot projects

`--projects` limits the run to the pilot projects, even if more rows say `yes`:

```bash
python3 sonar_apply_exclusions.py --org <org-key> --plan loc_reduction/5_exclusion_plan.csv --projects <pilot-key-1>,<pilot-key-2> --apply
```

Only rows with `apply=yes` are touched. See
[What happens to each project](#what-happens-to-each-project) for the exact API calls, and
[Result in SonarQube Cloud](#result-in-sonarqube-cloud) for what the project settings look like afterwards.

### 7. Re-analyze the pilot projects

LOC only drops after each long-lived branch is scanned again. The list of branches to re-scan is in
`loc_reduction/4_long_lived_branches_to_reanalyze.csv`. Trigger a new analysis on each one (re-run
the CI pipeline for that branch).

### 8. Check the pilot, then roll out

See [Pilot first, then roll out](#pilot-first-then-roll-out) below.

### Undo

Restores the values saved in the backup (or resets projects to inherit the org-level list):

```bash
python3 sonar_apply_exclusions.py --org <org-key> --rollback apply_runs/backup_<timestamp>.csv --apply
```

---

## Pilot first, then roll out

Apply to 1 or 2 pilot projects first, confirm the result, then apply to the rest in waves.

### Choosing pilot projects

Pick 1 or 2 projects that:
- have a high `reducible_ncloc` in the plan, so the LOC drop is easy to see,
- have an active CI pipeline, so you can re-scan them right away,
- are owned by a team that can confirm nothing important disappeared from analysis.

If you can, pick projects with different build tools (for example one Maven/Gradle project and one
JavaScript project).

### Pilot checklist

After steps 5–7 on the pilot projects, confirm each item before rolling out further:

- [ ] The dry run showed only the expected patterns (`+` added, `-` removed).
- [ ] The apply log in `apply_runs/` shows `done` for each pilot project.
- [ ] In SonarQube Cloud, **Project > Administration > General Settings > Analysis Scope**
      shows the new **Source File Exclusions**.
- [ ] After re-scanning, the project's **Lines of Code** dropped by roughly the `reducible_ncloc` in the plan.
- [ ] The **Code** tab still shows the files that should stay: real source code, `pom.xml`,
      `package.json`, pipeline and infrastructure files.
- [ ] The quality gate still passes, and the project team agrees with the result.

If anything looks wrong, run the [Undo](#undo) command with the pilot's backup file. Then adjust the
patterns in `final_exclusions` and run the pilot again.

### Rolling out

When the pilot is confirmed:

1. Re-run the analysis for more projects (for example `--top 50`) to get a fresh plan.
2. In Excel, set `apply` to `yes` on the next wave (for example 10 projects), and save as CSV.
3. Dry run, apply, and re-scan, as in steps 5–7. Leave out `--projects` to apply every `yes` row,
   or keep it to control exactly which projects are in each wave.
4. Repeat with larger waves (for example 50, then the rest).

Projects already done are reported as `unchanged`, so re-running a plan is safe. Each run writes its
own backup file in `apply_runs/`. Keep them all until the rollout is finished.

---

## What happens to each project

The setting changed is **Source File Exclusions** (`sonar.exclusions`), shown in SonarQube Cloud
under **Project > Administration > General Settings > Analysis Scope > Files**. Nothing else is
changed: no other settings, no code, no quality profiles or gates, no analysis history.

For each project with `apply=yes`, in order:

| # | Call | What it does |
|---|---|---|
| 1 | `GET api/settings/values?component=<project>&keys=sonar.exclusions` | Reads the current exclusions and whether they are set on the project or inherited from the org. |
| 2 | (no call) | Records the current value for the backup file. Skips any new pattern that would exclude a [critical file](#critical-files-are-never-excluded). If the project already has exactly the planned list, it is reported as `unchanged` and skipped. |
| 3 | `POST api/settings/set` with `component=<project>`, `key=sonar.exclusions` and one `values=<pattern>` per pattern | Writes the new list. It **replaces** the project's list rather than adding to it, which is why `final_exclusions` in the plan already contains the project's current patterns (and the org patterns, with `--org-exclusions`). |
| 4 | `GET api/settings/values` again | Reads the value back. The project is reported as `done` only if it matches the plan exactly, otherwise as `error writing`. |

Then:
- **Dry run** (no `--apply`) makes only call 1 per project and prints the patterns that would be added (`+`) or removed (`-`).
- **Errors don't stop the run.** A project that fails is logged and the script continues with the next one. Re-run with `--projects <key>` after fixing the cause.
- **Rate limits:** the script pauses between calls (`--pause`, default 0.3 s) and retries automatically on HTTP 429 and 5xx errors.
- **Rollback** sets each project back to its backed-up list with `api/settings/set`. If a project had no project-level value before, it calls `POST api/settings/reset` instead, so the project inherits the org-level list again.
- **Effect on LOC:** the new exclusions apply from the next analysis of each branch. Existing analyses and LOC counts don't change until each long-lived branch is re-scanned (step 7).

### Result in SonarQube Cloud

To check a project after applying: open it in SonarQube Cloud, go to **Administration > General
Settings > Analysis Scope**, and look at **Source File Exclusions** under **Files**. Each pattern
from `final_exclusions` appears as one entry:

![Source File Exclusions on a project after running the apply script](docs/images/analysis-scope-after-apply.png)

*Example: after `--apply`, vendored `boto3` / `botocore` JSON data files in a Lambda package are
excluded, one pattern per entry. They stop counting toward LOC at the next analysis.*

---

## Output files

In `loc_reduction/`:

| File | Contents |
|---|---|
| `0_skipped_and_errors.csv` | Projects left out: never analyzed, or an error with the reason SonarQube gave |
| `1_projects_ranked_by_loc.csv` | Every project, with the LOC of its largest long-lived branch |
| `2_reduction_candidates.csv` | Reducible LOC and % per project (upper bound, for review) |
| `3_loc_by_extension.csv` | LOC per file extension per project (XML / JSON / YAML share) |
| `4_long_lived_branches_to_reanalyze.csv` | Every long-lived branch to re-scan after applying filters |
| `5_exclusion_plan.csv` | The reviewable plan used by step 6 |
| `suggested_filters/<project>.properties` | Starter exclusions per project |
| `suggested_filters/_org_common.properties` | Patterns found in 2+ projects: candidates for an org-level list |

In `apply_runs/`: a backup and a log for each `--apply` run. Keep these until you are sure you will not need to roll back.

---

## Troubleshooting

| Error | Cause and fix |
|---|---|
| `unrecognized arguments` | A `--` became a long dash `—` when pasted. Retype the command. |
| `HTTP Error 404` | Wrong organization key (check for a pasted `—` instead of `-`), or wrong region: add `--host https://sonarcloud.io` for EU organizations. |
| `HTTP 404: Component key ... not found` on many projects | The token's user cannot *Browse* those projects (SonarQube Cloud answers 404, not 403, for private projects). Use a token from a user with Browse permission on them. The projects are listed in `0_skipped_and_errors.csv`. |
| `Skipped N project(s) never analyzed` | Those projects were imported but have no analysis on a long-lived branch, so they hold no LOC. Nothing to fix. |
| `HTTP Error 401` | `SONAR_TOKEN` is not set in this terminal, the token has expired, or the token is from the other region (see [SonarQube Cloud region](#sonarqube-cloud-region)). |
| `HTTP Error 403` | The token's user lacks permission: *Browse* for step 3, *Administer* for step 6. |
| SSL or connection errors behind a corporate proxy | Set `HTTPS_PROXY=http://<proxy-host>:<port>` before running. |

---

## Things to know

- Suggestions are based on file paths and names. Treat every one as a candidate for review.
- Excluded files lose all analysis, including secrets detection. Check config files for credentials before excluding them.
- A project-level `sonar.exclusions` replaces the org-level list. Use `--org-exclusions` so the plan keeps both.
- A `sonar.exclusions` set in a repository's `sonar-project.properties` or in CI scanner arguments
  overrides the value set through the API. Those projects must be updated in the repository instead.
- Patterns match future files too. Broad patterns that could catch critical files are blocked, but a
  folder-level pattern such as `app/config/**/*.xml` would still exclude a `pom.xml` added to that
  exact folder later.
- SonarQube Cloud returns at most 10,000 files per project. Larger projects are flagged and their numbers are a lower bound.

---

## What is in this folder

| Path | Purpose |
|---|---|
| `sonar_loc_reduction.py` | Step 1: analysis (read-only) |
| `sonar_apply_exclusions.py` | Step 2: dry run, apply and rollback |
| `critical_files.txt` | Files that are never excluded (build, CI/CD, IaC). Add your own entries here |
| `tests/` | Automated tests, including a fake SonarQube API (`mock_sonar_server.py`) |
| `tests/fixtures/sample-repo/` | Sample repository used by the tests. Optional: import it into SonarQube Cloud to try the whole process on a throwaway project (see its `WALKTHROUGH.md`). Not needed for normal use. |

---

## Support and disclaimer

- **Tested:** end to end against a SonarQube Cloud organization, and with the automated tests in `tests/`
  (run `python3 -m unittest discover -s tests -v`).
- **Scope of change:** only the project setting **Source File Exclusions** (`sonar.exclusions`), only
  for rows you mark `apply=yes`, and only with `--apply`. Each project's current value is saved to the
  backup file before it is changed, so every change can be rolled back with `--rollback`.
- **Before a wide rollout:** have your security team review the two scripts (Python standard library
  only) and complete the [pilot checklist](#pilot-checklist).
- **No warranty:** provided as-is. iTmethods is not liable for changes made with the toolkit.
- **Questions:** contact your iTmethods Launchpad team.

> **Use at your own discretion.** This toolkit is provided by iTmethods as-is, without warranty,
> to support your SonarQube Cloud engagement. It is not an official SonarSource product.
> Review the generated plan before applying anything, start with 1 or 2 pilot projects, and keep the
> backup files so every change can be rolled back. You remain responsible for the changes approved
> and applied in your SonarQube Cloud organization.
---

Copyright © 2026 iTmethods. Licensed under the [Apache License 2.0](LICENSE).
Provided as-is, without warranty. Not an official SonarSource product.
