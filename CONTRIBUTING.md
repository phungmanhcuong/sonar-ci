# Contributing

Many repositories use this workflow, so a mistake here stops all of them.

## Check your change

```bash
git clone https://github.com/phungmanhcuong/sonar-ci && cd sonar-ci
python3 -m pip install pytest pytest-cov
python3 -m pytest -q --cov=.     # GitHub and SonarQube are fakes; nothing leaves the machine
```

## Rules

- **A new workflow input has a default** that keeps today's behaviour, and a row in
  [docs/onboarding.md](docs/onboarding.md). A test compares the two.
- **Repositories pin a commit, not a branch.** A change reaches them only when they move their pin.
- **Try a workflow change in one repository first**, then write it into [CHANGELOG.md](CHANGELOG.md).
- **No token in the repository.** Tokens are GitHub secrets.
