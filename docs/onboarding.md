# Adding a repository

This page describes how to connect a repository to the shared SonarQube with `tools/onboard.py`, and every
setting you can give it. The short version is the quick start in the [README](../README.md).

## Before you start

- The server is running ([operations](operations.md)).
- `git` and the GitHub CLI `gh` are installed, and `gh` is signed in to the account.
- You have a user token of a SonarQube administrator. Pass it in the environment variable `SONAR_ADMIN_TOKEN`
  and never store it in GitHub.
- You have release v1.3.0 of this repository checked out
  (`git clone --branch v1.3.0 https://github.com/phungmanhcuong/sonar-ci.git`). The tool pins each repository to
  the commit you have checked out. v1.3.0 is the current pin for new repositories; repositories already pinned to
  v1.2.0 keep working and need no change (see [Which release to pin](../README.md#which-release-to-pin)).

## Step 1: describe the repository in a registry file

The registry is a JSON file with one entry per repository. Keep it outside this public repository if it names
private repositories.

```json
[{"repo": "my-service", "language": "python",
  "setup": "pip install -e '.[test]' pytest-cov",
  "test": "pytest -q --cov=. --cov-report=xml:coverage.xml"}]
```

| Field | Meaning |
|---|---|
| `repo` | Name of the repository, without the account. Required |
| `language` | `python`, `java`, or `none` (the code is analysed, no tests are run). Default `none` |
| `setup`, `test` | Shell commands that install what the tests need and run them. Python coverage must be written to `coverage.xml` at the repository root |
| `build`, `binaries` | Java: the command that compiles, and the folder or folders of compiled classes (wildcards allowed). Without them the Java code is analysed without bytecode, which runs fewer rules |
| `jacoco` | Java: path of the JaCoCo XML coverage report |
| `python_version`, `java_version` | Versions to set up and to analyse for |
| `java_source` | Java language level of the code, when it is older than the JDK it is built with (for example `8`) |
| `exclusions` | Files that are not analysed at all (generated files, vendored code, data), as extra `sonar.exclusions` patterns |
| `coverage_exclusions` | Code that is analysed but not counted for coverage (scripts, tools run by hand). `**/examples/**` is always in this list |
| `properties` | Any other `sonar.*` property, as a JSON object |
| `with` | Any other input of the shared workflow (see [Workflow inputs](#workflow-inputs)), for example `{"tests-must-pass": true}`, or `{"java": true}` for a Python repository with some Java |

## Step 2: run the tool

```bash
SONAR_ADMIN_TOKEN=... python3 tools/onboard.py REGISTRY.json --only my-service --dry-run
SONAR_ADMIN_TOKEN=... python3 tools/onboard.py REGISTRY.json --only my-service --require-check
```

`--dry-run` changes nothing and prints what the tool would do. Without it, the tool:

1. creates the SonarQube projects `phungmanhcuong_<repo>` and `phungmanhcuong_<repo>_pr`, both private;
2. chooses the quality gate (see below);
3. creates one analysis token per project and stores them as the repository secrets `SONAR_TOKEN` and
   `SONAR_PR_TOKEN` (`SONAR_PR_TOKEN` also as a Dependabot secret);
4. merges a pull request that adds `.github/workflows/sonar.yml` (a small workflow that calls this repository's
   `.github/workflows/sonar-reusable.yml`) and `sonar-project.properties`. When a ruleset already requires the
   check, the pull request is set to merge by itself once the check passes;
5. with `--require-check`, adds the ruleset that makes the check mandatory.

The tool prints one line per repository with what it did, for example
`my-service: project,pr-project,gate,gate,token,pr-token,files,ruleset`. It is safe to run again: it only does
what is missing, and prints `up to date` when nothing is.

| Option | Meaning |
|---|---|
| `--only a,b` | Only these repositories of the registry. Without it, every entry |
| `--dry-run` | Show what would be done; change nothing |
| `--require-check` | Add the ruleset `templates/ruleset.json` to the default branch |
| `--rotate` | Make new tokens even when the secrets exist. The old tokens are revoked |

**When to add `--require-check`.** After the ruleset is in place, every change goes through a pull request. If
you want to fix or triage what the first analysis finds with direct pushes, run the tool without
`--require-check` first, and again with it when you are done.

**Which quality gate.** A repository with a coverage report (`language: python` with `test`, or `jacoco`) gets
`Shared Gate`. It is a copy of SonarQube's "Sonar way": on new code, no new issues, at least 80 % coverage, at
most 3 % duplication, and all security hotspots reviewed. Any other repository gets `Shared Gate (no tests)`: the
same without the coverage condition, which would read 0 % and fail every change.

## Step 3: look at the first analysis

Merging the pull request is a push to the default branch, so the first analysis starts at once. The link to the
result is in the summary of the `sonar` job in the repository's Actions tab.

## Workflow inputs

These are the inputs of the shared workflow `.github/workflows/sonar-reusable.yml`. The tool sets the first six
from the registry fields named in the table. Set any other through the registry field `with`.

| Input | Default | Meaning | Registry field |
|---|---|---|---|
| `language` | `none` | `python`, `java` or `none` (the code is analysed without running tests) | `language` |
| `python-version` | `3.13` | Python version to set up | `python_version` |
| `java-version` | `21` | Java version to set up | `java_version` |
| `setup-command` | empty | Installs what the tests need | `setup` |
| `test-command` | empty | Runs the tests and writes the coverage report named in `sonar-project.properties` | `test` |
| `build-command` | empty | Java: compiles to the folder named by `sonar.java.binaries` | `build` |
| `java` | `false` | Set up Java and run `build-command` even when `language` is not `java` | `with` |
| `tests-must-pass` | `false` | `false`: a failing test does not stop the analysis, and the coverage of the tests that ran is reported. Set it to `true` once the tests are reliable in CI | `with` |
| `gate-blocking` | `true` | `true`: on the default branch, the job fails when the quality gate fails | `with` |
| `changed-lines-coverage` | `80` | Pull requests: the lowest accepted percentage of changed lines covered by tests. Used only when the repository has a coverage report | `with` |
| `host-url` | `https://sonar.synapselearn.io` | Address of the SonarQube server | `with` |
| `extra-args` | empty | More scanner arguments (`-Dkey=value`), separated by spaces or new lines | `with` |
| `cache-version` | `26.12` | Part of the scanner cache key. Change it with a server upgrade to drop old analyzers | `with` |

The workflow also takes the two secrets `SONAR_TOKEN` and `SONAR_PR_TOKEN`. The generated workflow passes them;
you do not set them by hand.

The versions the tool analyses for (`sonar.python.version`, `sonar.java.source` in `sonar-project.properties`)
default to Python 3.12 and Java 21 when the registry entry names none.
