# Walkthrough: finding and removing LOC inflation in SonarQube Cloud

## What this repo contains

| Category | Files | Expected outcome |
|---|---|---|
| Real main code | `App.java`, `OrderService.java`, `web/src/cart.ts` | Stays analyzed |
| Protected (build, CI, IaC) | `pom.xml`, `app/pom.xml`, `web/package.json`, `k8s/deployment.yaml`, `.github/workflows/sonar.yml` | Stays analyzed, never matched by suggested filters |
| Config (XML / YAML / JSON) | `config/*.xml`, `logback.xml`, `application.yml`, `data/seed-data.json` | Suggested for exclusion |
| Generated / vendored | `generated/ApiModel.java`, `web/vendor/chart-lib.js`, `web/package-lock.json` | Suggested for exclusion |
| Tests in main sources | `AppTest.java` (in src/main), `cart.spec.ts` | Suggested for exclusion or reclassification |

`sonar-project.properties` uses `sonar.sources=.` on purpose, so everything counts as main code, like many real repos. It holds identity only, no exclusions.

Approximate non-blank lines: about 3,560 total, of which about 230 are real main code. Sonar's LOC will differ slightly (comments and blank lines are not counted).

## Setup (one time, about 15 minutes)

1. Create a private GitHub repo `sample-repo` in a GitHub org bound to your SonarQube Cloud organization, and push this folder to `main`.
2. In SonarQube Cloud: **+ > Analyze new project**, import the repo.
3. In the project: **Administration > Analysis Method**, turn off Automatic Analysis (this walkthrough uses CI).
4. Edit `sonar-project.properties`: set `sonar.organization` and `sonar.projectKey` (from the project Information page). Commit.
5. GitHub repo **Settings > Secrets and variables > Actions**: add `SONAR_TOKEN`. If your org is in the EU region, change `SONAR_HOST_URL` in `.github/workflows/sonar.yml` to `https://sonarcloud.io`.
6. Push. The workflow compiles the Java module and runs the scan.

## Walkthrough

**Step 1. Baseline.** Show project Overview: LOC around 3,500 for about 230 lines of real code. Show the Code tab: XML, JSON and vendor JS all counted.

**Step 2. Second long-lived branch.**
```bash
git checkout -b develop && git push -u origin develop
```
Make sure `develop` is treated as a long-lived branch in the project's branch settings. Now two branches are billed candidates.

**Step 3. Run the analysis script.**
```bash
export SONAR_TOKEN=<personal access token>
# run the script from outside this repo, so it is not analyzed as main code
python3 <toolkit-folder>/sonar_loc_reduction.py --org <org-key> --project <project-key> --out loc_out
```
Walk through:
- `2_reduction_candidates.csv`: reducible LOC and % (expect most of the project)
- `3_loc_by_extension.csv`: XML / JSON / YAML share
- `suggested_filters/<project>.properties`: note pom.xml, package.json, k8s and workflow YAML are not matched
- `4_long_lived_branches_to_reanalyze.csv`: main and develop

**Step 4. Apply centrally.** Project **Administration > General Settings > Analysis Scope > Source File Exclusions**: add each pattern from OPTION 1, one per line. No repo change.

**Step 5. Re-analyze every long-lived branch.** GitHub **Actions > SonarQube Cloud analysis > Run workflow**, once for `main`, once for `develop`. Show LOC drop on both branches, and the Code tab: pom.xml, k8s and workflow files still present.

**Step 6. Point out the branch trap.** Before running develop, show that the billed LOC still comes from develop if only main was re-analyzed.

**Step 7 (optional): show the override trap.** On a branch, add `sonar.exclusions=**/node_modules/**` to `sonar-project.properties` and push. The UI exclusions are ignored for that analysis and LOC jumps back. This is why exclusions belong in SonarQube, not in repo files.

**Step 8. Re-run the script.** Reducible LOC should now be close to zero.

## Talking points
- Measure first, read-only, using data Sonar already has.
- Protected files are never suggested.
- Apply centrally (org for common patterns, project Analysis Scope for specific ones). Repo files and CI arguments override central settings.
- Every long-lived branch must be re-analyzed, or the next-largest becomes the billed branch.
