# sonar-ci

One self-hosted SonarQube server for all the repositories of a GitHub account, a shared GitHub Actions workflow
that sends each repository's analysis to it, and a tool that connects a repository in one command.

**Who it is for.** The owner of a GitHub account who wants the same code-quality check on every repository,
without paying for SonarQube Developer Edition. It is written for the account `phungmanhcuong`; to use it for
another account, see [Using it for another account](#using-it-for-another-account).

**Why.** Once a repository is connected, nothing reaches its default branch without a pull request that passed
the check `sonar / sonar`. The check fails when the change adds an issue, leaves a security hotspot unreviewed,
or covers fewer than 80 % of its changed lines with tests.

## Quick start: connect a repository

You need: the server running ([docs/operations.md](docs/operations.md)), `git`, Python 3 (standard library
only), the GitHub CLI `gh` signed in to the account, and a user token of a SonarQube administrator.

Describe the repository in a file `registry.json`, in the folder where you will clone sonar-ci:

```json
[{"repo": "my-service", "language": "python",
  "setup": "pip install -e '.[test]' pytest-cov",
  "test": "pytest -q --cov=. --cov-report=xml:coverage.xml"}]
```

Then run:

```bash
git clone --branch v1.3.0 https://github.com/phungmanhcuong/sonar-ci.git && cd sonar-ci
SONAR_ADMIN_TOKEN=... python3 tools/onboard.py ../registry.json --only my-service --dry-run
SONAR_ADMIN_TOKEN=... python3 tools/onboard.py ../registry.json --only my-service --require-check
```

1. The first command gets release v1.3.0. The tool pins each repository to the sonar-ci commit you have checked
   out, so check out a release.
2. `--dry-run` changes nothing. It prints the two files it would add and ends with a line such as
   `my-service: project,pr-project,gate,gate,token,pr-token,files`: one word per thing that is missing.
3. The last command does the work: it creates the SonarQube projects and tokens, stores the tokens as repository
   secrets, merges a pull request with the two files, and makes the check mandatory. Run it again at any time: it
   only does what is missing and prints `up to date` when nothing is.

All registry fields and workflow inputs are in [docs/onboarding.md](docs/onboarding.md).

## What is in this repository

| Part | What it is |
|---|---|
| `server/` | SonarQube Community Build and PostgreSQL in Docker Compose, published over HTTPS by the host's Caddy |
| `.github/workflows/sonar-reusable.yml` | The shared (reusable) workflow: runs the tests with coverage, then the official SonarQube scan action |
| `templates/caller.yml` | The small workflow each repository gets as `.github/workflows/sonar.yml`; it calls the shared workflow |
| `templates/ruleset.json` | The GitHub ruleset that makes the check mandatory |
| `tools/onboard.py` | Connects a repository: projects, tokens, secrets, the two files by pull request, the ruleset |
| `.github/workflows/sonar.yml`, `sonar-project.properties` | This repository's own two files, as the tool generates them |
| `tests/` | Tests of `tools/onboard.py` against a fake GitHub and a fake SonarQube |
| `docs/` | [Adding a repository](docs/onboarding.md), [operating the server](docs/operations.md) |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each release |

## How a repository is analysed

```mermaid
flowchart LR
  event[push to main or pull request] --> caller[repository: .github/workflows/sonar.yml]
  caller -->|workflow_call, tokens| reusable[sonar-ci: sonar-reusable.yml]
  reusable --> tests[tests + coverage.xml]
  tests --> scan[sonarqube-scan-action]
  scan -->|HTTPS 443| caddy[Caddy] --> sq[SonarQube :9000 on 127.0.0.1] --> pg[(PostgreSQL)]
```

**Projects and tokens.** Each repository has two private SonarQube projects: `phungmanhcuong_<repo>` for the
default branch and `phungmanhcuong_<repo>_pr` for pull requests. Each project has its own analysis token, stored
as the repository secrets `SONAR_TOKEN` and `SONAR_PR_TOKEN`. A token can send analyses to its own project and do
nothing else.

**Pushes to the default branch** are analysed into `phungmanhcuong_<repo>`. The job fails when the quality gate
fails (input `gate-blocking`, default `true`).

**Pull requests.** SonarQube Community Build keeps only one branch per project, so it has no pull-request
analysis of its own. The workflow works around this with the second project: it analyses the base commit, then
the result of merging the pull request, into `phungmanhcuong_<repo>_pr`. Line history (SCM blame) is switched off
for these two analyses, so everything the pull request adds counts as new. The check `sonar / sonar` fails when:

- the pull request adds an issue or leaves a security hotspot unreviewed;
- fewer than 80 % of the changed lines are covered by tests (measured by `diff-cover` on the coverage report;
  input `changed-lines-coverage`). This applies only when the repository runs tests.

Duplicated code is not checked on the pull request. It is checked after the merge, on the default branch.

**Several pull requests at once.** Pull requests of one repository share the `_pr` project, so their checks run
one after the other. GitHub Actions keeps only one waiting run per group: when three or more pull requests are
pushed at the same time, the oldest waiting check is cancelled. Re-run it when the others have finished.

**Forks and Dependabot.** A pull request from a fork fails the check, because GitHub gives forks no secrets. Push
the branch to the repository itself instead. Dependabot gets `SONAR_PR_TOKEN` as a Dependabot secret, so its pull
requests are checked like any other.

**Quality gates.** The default gate is `Shared Gate`, a copy of SonarQube's built-in "Sonar way". A repository
whose analysis runs no tests gets `Shared Gate (no tests)`: the same conditions without the coverage condition,
which would otherwise read 0 % and fail every change.

**The mandatory check.** `onboard.py --require-check` adds a ruleset to the default branch: changes only through
a pull request, the check `sonar / sonar` must pass, no bypass (not even for admins), no force push and no
deletion. GitHub Free offers rulesets for public repositories only; the tool reports a private repository and
leaves it unprotected.

**No badges.** Nothing on the server can be read without a login or a token (`sonar.forceAuthentication`), so
README badges cannot work and are not used.

## The two files a repository gets

`.github/workflows/sonar.yml`, as generated for the quick-start example:

```yaml
# Shared SonarQube analysis (phungmanhcuong/sonar-ci). Settings: sonar-project.properties.
name: sonar

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  sonar:
    uses: phungmanhcuong/sonar-ci/.github/workflows/sonar-reusable.yml@b9dc06cf270c4ef6f89fb810f15724cbf4074d35 # v1.3.0
    with:
      language: python
      setup-command: "pip install -e '.[test]' pytest-cov"
      test-command: "pytest -q --cov=. --cov-report=xml:coverage.xml"
    secrets:
      SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}
      SONAR_PR_TOKEN: ${{ secrets.SONAR_PR_TOKEN }}
```

`sonar-project.properties` holds the project key, which files are code and which are tests, the exclusions and
the path of the coverage report.

### Which release to pin

- **New repositories: v1.3.0**, the current release. The `uses:` line above is its pin. The long value after `@`
  is the commit of the release; pinning the commit instead of the tag name means a moved tag cannot change what
  runs.
- **Repositories pinned to v1.2.0 keep working** and need no change. In v1.2.0 the shared workflow was the file
  `.github/workflows/sonar.yml` of this repository, and their `uses:` line names that file at the v1.2.0 commit,
  which still exists. v1.3.0 has the same workflow under the name `sonar-reusable.yml`.
- The name changed because the tool writes the small caller workflow to `.github/workflows/sonar.yml` in every
  repository, this one included. With the old name, connecting sonar-ci to itself would replace the shared
  workflow.
- To move a repository to a newer release, check out that release of sonar-ci and run the tool again.

## Using it for another account

The account and the server address are set in the places below. Fork the repository and change them:

| Where | What |
|---|---|
| `tools/onboard.py`, constant `OWNER` | The GitHub account. It is also the prefix of every project key |
| `tools/onboard.py`, constant `HOST` | The server address the tool calls. The environment variable `SONAR_HOST_URL` overrides it |
| `.github/workflows/sonar-reusable.yml`, default of the input `host-url` | The server address the analysis is sent to |
| `templates/caller.yml`, the `uses:` line | The repository that holds the shared workflow |

Then install the server as described in [docs/operations.md](docs/operations.md).

## Tests

```bash
python3 -m pip install pytest pytest-cov
python3 -m pytest -q --cov=.
```

The tests replace GitHub and SonarQube with fakes, so nothing leaves the machine.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) has the setup and the checks. Security: [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
