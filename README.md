# sonar-ci

One self-hosted SonarQube for every repository of this account, and the configuration each repository uses
to send its analysis there.

| Part | What it is |
|---|---|
| `server/` | SonarQube Community Build + PostgreSQL in Docker Compose, published over HTTPS by the host's Caddy |
| `.github/workflows/sonar-reusable.yml` | Reusable workflow: runs the tests with coverage, then the official SonarQube scan action |
| `.github/workflows/sonar.yml` | This repository's own caller, like the one in every onboarded repository |
| `templates/caller.yml` | The workflow a repository adds (written for it by `tools/onboard.py`) |
| `tools/onboard.py` | Creates the Sonar projects and tokens, sets the secrets, adds the two files by pull request, adds the ruleset |
| `templates/ruleset.json` | The ruleset that makes the check mandatory |
| `tests/` | Tests of `tools/onboard.py` with a fake GitHub and Sonar: `pip install pytest pytest-cov && pytest -q --cov=.` |
| `docs/` | [Operations](docs/operations.md), [adding a repository](docs/onboarding.md) |

## How a repository is analysed

```mermaid
flowchart LR
  push[push to main] --> caller[repo: .github/workflows/sonar.yml]
  caller -->|workflow_call, SONAR_TOKEN| reusable[sonar-ci: reusable workflow]
  reusable --> tests[tests + coverage.xml]
  tests --> scan[sonarqube-scan-action]
  scan -->|HTTPS 443| caddy[Caddy] --> sq[SonarQube :9000 on 127.0.0.1] --> pg[(PostgreSQL)]
```

- Every repository has its own Sonar project (`phungmanhcuong_<repo>`, private) and its own project analysis
  token in the repository secret `SONAR_TOKEN`. A token can analyse only its project.
- The server is a **Community Build**: it keeps one branch per project. Pushes to the default branch are analysed
  into `phungmanhcuong_<repo>`; the job fails when the quality gate fails.
- **Pull requests are checked too**, so the check can be mandatory: the base and the pull request's merge result are
  analysed one after the other into a second project `phungmanhcuong_<repo>_pr` (SCM blame off, so every issue the
  change adds counts as new). The check `sonar / sonar` fails on any new issue or unreviewed security hotspot, and
  when fewer than 80 % of the changed lines are covered (diff-cover). Duplication on new code is checked after the
  merge, on the default branch.
- **Mandatory**: `onboard.py --require-check` adds a ruleset to the default branch: changes only through a pull
  request, the check `sonar / sonar` must pass, no bypass (not even for admins), no force push or deletion.
  GitHub Free has rulesets for public repositories only.
- A pull request from a fork fails the check (forks get no secrets): push the branch to the repository instead.
  Dependabot gets `SONAR_PR_TOKEN` as a Dependabot secret, so its pull requests are checked like any other.
- Pull-request runs of one repository share the `_pr` project, so they wait for each other; GitHub keeps one waiting
  run per group, so when three pull requests are pushed at once the oldest waiting check is cancelled: re-run it.
- The quality gate `Shared Gate` (a copy of Sonar way) is the default; repositories whose analysis runs no tests
  get `Shared Gate (no tests)`, the same without the coverage condition. The gate is reported, and fails the job
  (`gate-blocking`, default true).
- Nothing on the server can be read without a login or token (`sonar.forceAuthentication`), so badges are not used.

## A repository's files

`.github/workflows/sonar.yml`:

```yaml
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
    uses: phungmanhcuong/sonar-ci/.github/workflows/sonar-reusable.yml@<commit sha> # <tag>
    with:
      language: python
      setup-command: "pip install -e '.[test]' pytest-cov"
      test-command: "pytest -q --cov=. --cov-report=xml:coverage.xml"
    secrets:
      SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}
      SONAR_PR_TOKEN: ${{ secrets.SONAR_PR_TOKEN }}
```

`sonar-project.properties` holds the project key, what is code and what is tests, exclusions and the coverage
report path. Inputs of the reusable workflow: see the top of
[`.github/workflows/sonar-reusable.yml`](.github/workflows/sonar-reusable.yml).

Up to v1.2.0 the reusable workflow was `.github/workflows/sonar.yml`. A caller pinned to a commit up to v1.2.0
keeps that path and keeps working; a caller pinned to a later commit uses `sonar-reusable.yml`. The two names
differ because `tools/onboard.py` writes the caller to `.github/workflows/sonar.yml` in every repository, this
one included.

## License

MIT
