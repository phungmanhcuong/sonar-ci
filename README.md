# sonar-ci

One self-hosted SonarQube for every repository of this account, and the configuration each repository uses
to send its analysis there.

| Part | What it is |
|---|---|
| `server/` | SonarQube Community Build + PostgreSQL in Docker Compose, published over HTTPS by the host's Caddy |
| `.github/workflows/sonar.yml` | Reusable workflow: runs the tests with coverage, then the official SonarQube scan action |
| `templates/caller.yml` | The workflow a repository adds (written for it by `tools/onboard.py`) |
| `tools/onboard.py` | Creates the Sonar project and token, sets the repository secret, adds the two files by pull request |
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
- The server is a **Community Build**: it keeps one branch (main). The analysis runs on push to the default
  branch and on manual dispatch, never on pull requests (a pull-request run would replace main's result).
  Pull requests from forks never see the secret; the workflow skips when it is empty.
- The quality gate `Shared Gate` (a copy of Sonar way) is the default; repositories whose analysis runs no tests
  get `Shared Gate (no tests)`, the same without the coverage condition. The gate is reported, and fails the job
  only when the caller sets `gate-blocking: true`.
- Nothing on the server can be read without a login or token (`sonar.forceAuthentication`), so badges are not used.

## A repository's files

`.github/workflows/sonar.yml`:

```yaml
name: sonar
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  sonar:
    uses: phungmanhcuong/sonar-ci/.github/workflows/sonar.yml@<commit sha> # v1.0.0
    with:
      language: python
      setup-command: "pip install -e '.[test]' pytest-cov"
      test-command: "pytest -q --cov=. --cov-report=xml:coverage.xml"
    secrets:
      SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}
```

`sonar-project.properties` holds the project key, what is code and what is tests, exclusions and the coverage
report path. Inputs of the reusable workflow: see the top of [`.github/workflows/sonar.yml`](.github/workflows/sonar.yml).

## License

MIT
