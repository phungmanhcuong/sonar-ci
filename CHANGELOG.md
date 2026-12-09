# Changelog

What changed in each release. A repository pins one release in the `uses:` line of its
`.github/workflows/sonar.yml`; see [Which release to pin](README.md#which-release-to-pin).

## Unreleased

- Documentation rewritten for new readers. The README starts with what the project is, who it is for and a quick
  start of three commands. [docs/onboarding.md](docs/onboarding.md) has a table of every workflow input and of the
  tool's options. [docs/operations.md](docs/operations.md) lists what a host needs and the variables of
  `server/setup.sh`.
- This repository's own workflow is pinned to v1.3.0.
- Added this changelog.
- `tools/onboard.py`: the pull request it opens in an onboarded repository now says that the analysis also runs on
  pull requests (it named push and manual dispatch only).

## v1.3.0 (2026-12-09)

- The shared workflow is now `.github/workflows/sonar-reusable.yml`, with the same content as the
  `.github/workflows/sonar.yml` of v1.2.0. `tools/onboard.py` generates workflows that call the new file.
  Repositories pinned to v1.2.0 keep working without a change.
- Tests for `tools/onboard.py`, run with coverage in this repository's own analysis.

## v1.2.0 (2026-12-08)

- Pull requests are checked: the base and the merge result are analysed into a second project `<key>_pr`. The
  check fails on a new issue, an unreviewed security hotspot, or fewer than 80 % of changed lines covered.
- `onboard.py --require-check` adds a ruleset that makes the check mandatory.
- On the default branch the job fails when the quality gate fails.
- A Dependabot secret, so that Dependabot's pull requests can be checked.

## v1.1.0 (2026-12-08)

- A second quality gate, `Shared Gate (no tests)`, for repositories whose analysis runs no tests.
- Registry fields `coverage_exclusions` (`**/examples/**` is always excluded from coverage) and `java_source`.
- `--dry-run` also works for projects that do not exist yet.

## v1.0.0 (2026-12-08)

- First release: the SonarQube 26.12 server files, the shared workflow and the onboarding tool.
