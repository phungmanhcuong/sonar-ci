# Adding a repository

1. Add an entry to your registry file (keep it outside this public repository if it names private ones):

   ```json
   [{"repo": "my-service", "language": "python",
     "setup": "pip install -e '.[test]' pytest-cov",
     "test": "pytest -q --cov=. --cov-report=xml:coverage.xml"}]
   ```

   | Field | Meaning |
   |---|---|
   | `language` | `python`, `java`, or `none` (code is analysed, no tests are run) |
   | `setup`, `test` | Shell commands. Python coverage must be written to `coverage.xml` at the repository root |
   | `build`, `binaries` | Java: the command that compiles, and the folder(s) of classes (wildcards allowed). Without them the Java code is analysed without bytecode (fewer rules) |
   | `jacoco` | Java: path of the JaCoCo XML report |
   | `python_version`, `java_version` | Versions to set up and to analyse for |
   | `java_source` | Java language level of the code, when older than the JDK it is built with (e.g. `8`) |
   | `exclusions` | Extra `sonar.exclusions` patterns (generated files, vendored code, data) |
   | `coverage_exclusions` | Code that is analysed but not counted for coverage (scripts, tools run by hand). `**/examples/**` is always in this list |
   | `properties` | Any other `sonar.*` property |
   | `with` | Any other input of the reusable workflow, e.g. `{"gate-blocking": true}`, `{"java": true}` for Python repositories with some Java |

2. Run `SONAR_ADMIN_TOKEN=... python3 tools/onboard.py REGISTRY.json --only my-service --require-check`
   (`--dry-run` first shows what it would do). It creates the projects `<key>` and `<key>_pr` and their tokens, sets
   the secrets `SONAR_TOKEN` and `SONAR_PR_TOKEN` (the latter for Dependabot too), merges a pull request with
   `.github/workflows/sonar.yml` (the caller of this repository's `.github/workflows/sonar-reusable.yml`) and
   `sonar-project.properties` (auto-merge when a ruleset already requires the check), and adds the ruleset that
   makes the check mandatory. Fix or triage the first analysis's issues before adding the ruleset: afterwards every
   change goes through a pull request.
   The project's quality gate is chosen from the entry: with a coverage report (`language: python` with `test`, or
   `jacoco`) it is `Shared Gate` (Sonar way: no new issues, 80 % coverage and at most 3 % duplication on new code,
   hotspots reviewed); otherwise `Shared Gate (no tests)`, the same without the coverage condition, which would
   read 0 % and fail every change.
3. The merge is a push to main, so the first analysis starts at once. Its link is in the job summary.

Tests that fail do not stop the analysis (`tests-must-pass: false` by default); the coverage of the tests that
ran is reported. Set `tests-must-pass: true` once the tests are reliable in CI.
