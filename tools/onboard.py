#!/usr/bin/env python3
"""Onboard GitHub repositories to the shared SonarQube, or rotate their tokens. Re-runnable.

    SONAR_ADMIN_TOKEN=squ_... python3 tools/onboard.py REGISTRY.json [--only a,b] [--rotate] [--require-check] [--dry-run]

For each repository in the registry:
  1. the Sonar projects <owner>_<repo> and <owner>_<repo>_pr (pull requests) exist, private, with the same gate;
  2. the repository has the secrets SONAR_TOKEN and SONAR_PR_TOKEN (also as a Dependabot secret, so Dependabot's
     pull requests can pass the check): project analysis tokens gh-<repo> and gh-pr-<repo>, made when the secret is
     missing or with --rotate (the old token of that name is revoked first);
  3. the repository has .github/workflows/sonar.yml (calling this repo's reusable workflow,
     .github/workflows/sonar-reusable.yml, at this repo's commit) and
     sonar-project.properties, merged to the default branch through a pull request (auto-merge, after the required
     check, when a ruleset protects the branch);
  4. with --require-check: the ruleset templates/ruleset.json on the default branch (changes only through a pull
     request whose check "sonar / sonar" passed; no bypass, not even for admins). GitHub Free has rulesets for
     public repositories only: a private one is reported and left unprotected.

The registry stays outside this public repository (it may name private repositories). One entry:
  {"repo": "aws-sqs-simulator", "language": "python",          # python | java | none
   "setup": "pip install -e '.[test]' pytest-cov",            # optional
   "test": "pytest -q --cov=. --cov-report=xml:coverage.xml",  # optional; python coverage goes to coverage.xml
   "build": "mvn -B -q -DskipTests compile",                   # optional (java)
   "binaries": "target/classes",                               # java; default .sonar-classes (empty: no bytecode)
   "jacoco": "target/site/jacoco/jacoco.xml",                  # optional (java coverage)
   "python_version": "3.12", "java_version": "21", "java_source": "8",          # java_source: language level analysed
   "exclusions": ["docs/**"],                                  # not analysed at all
   "coverage_exclusions": ["scripts/**"],                      # analysed, not counted for coverage (**/examples/** always)
   "properties": {"sonar.cpd.exclusions": "..."}, "with": {"tests-must-pass": true}}
A repository with a coverage report (python with "test", java with "jacoco") gets the gate "Shared Gate"; any other
gets "Shared Gate (no tests)", which has no coverage condition.
Needs gh (authenticated) and git. SONAR_ADMIN_TOKEN: a user token of a Sonar administrator; never put it in GitHub.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

OWNER = "phungmanhcuong"
HOST = os.environ.get("SONAR_HOST_URL", "https://sonar.synapselearn.io")
HERE = pathlib.Path(__file__).resolve().parent.parent
BRANCH = "sonar-onboarding"
# The workflow written into every onboarded repository, this one included. The reusable workflow it calls
# (the `uses:` line of templates/caller.yml) must have another file name, or onboarding this repository replaces it.
CALLER_PATH = ".github/workflows/sonar.yml"
TEST_PATTERNS = ["**/tests/**", "**/test/**", "**/test_*.py", "**/*_test.py", "**/conftest.py", "**/src/test/**",
                 "**/*Test.java", "**/*Tests.java", "**/*IT.java"]
COMMON_EXCLUSIONS = ["**/.venv/**", "**/venv/**", "**/node_modules/**", "**/build/**", "**/dist/**", "**/target/**",
                     "**/.terraform/**", "**/__pycache__/**", "**/*.min.js", "**/.sonar-classes/**",
                     "coverage.xml", "**/coverage.xml",
                     "**/.pytest_cache/**", "**/*.egg-info/**", "**/htmlcov/**"]


@dataclasses.dataclass(frozen=True)
class Tools:
    """How the tool reaches the outside world: `run` starts git and gh (subprocess.run), `urlopen` calls the Sonar
    web API (urllib.request.urlopen). Tests pass fakes, so they never reach GitHub or Sonar."""
    run: Callable = subprocess.run
    urlopen: Callable = urllib.request.urlopen

    def sh(self, *args, stdin=None, check=True, cwd=None) -> str:
        r = self.run(args, input=stdin, capture_output=True, text=True, cwd=cwd)
        if check and r.returncode:
            raise RuntimeError(f"{' '.join(args[:4])}: {r.stderr.strip()[:400]}")
        return r.stdout.strip()

    def sonar(self, method: str, path: str, **params):
        data = urllib.parse.urlencode(params).encode() if method == "POST" else None
        url = f"{HOST}/api/{path}" + ("" if method == "POST" else "?" + urllib.parse.urlencode(params))
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": "Bearer " + os.environ["SONAR_ADMIN_TOKEN"]})
        try:
            with self.urlopen(req, timeout=60) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path}: {e.code} {e.read()[:300]!r}") from None
        return json.loads(body) if body else {}


@dataclasses.dataclass(frozen=True)
class Target:
    """One repository being onboarded."""
    entry: dict
    branch: str
    dry: bool
    tools: Tools

    @property
    def repo(self) -> str:
        return self.entry["repo"]

    @property
    def full(self) -> str:
        return f"{OWNER}/{self.repo}"

    @property
    def key(self) -> str:
        return f"{OWNER}_{self.repo}"


def sh(*args, input=None, check=True, cwd=None) -> str:
    return Tools().sh(*args, stdin=input, check=check, cwd=cwd)


def sonar(method: str, path: str, **params):
    return Tools().sonar(method, path, **params)


def properties(entry: dict, key: str) -> str:
    lang = entry.get("language", "none")
    lines = [f"# Analysis settings for the shared SonarQube (written by {OWNER}/sonar-ci tools/onboard.py).",
             f"sonar.projectKey={key}", f"sonar.projectName={entry['repo']}", "sonar.sourceEncoding=UTF-8",
             "sonar.sources=.", "sonar.tests=.",
             "sonar.test.inclusions=" + ",".join(TEST_PATTERNS),
             "sonar.exclusions=" + ",".join(TEST_PATTERNS + COMMON_EXCLUSIONS + entry.get("exclusions", [])),
             "sonar.test.exclusions=" + ",".join(COMMON_EXCLUSIONS + entry.get("exclusions", []))]
    if lang == "python" or entry.get("python_version"):
        lines.append(f"sonar.python.version={entry.get('python_version', '3.12')}")
    if lang == "python" and entry.get("test"):
        lines.append("sonar.python.coverage.reportPaths=coverage.xml")
    if lang == "java" or entry.get("with", {}).get("java"):
        lines.append(f"sonar.java.binaries={entry.get('binaries', '.sonar-classes')}")
        lines.append(f"sonar.java.source={entry.get('java_source') or entry.get('java_version') or '21'}")
        if entry.get("jacoco"):
            lines.append(f"sonar.coverage.jacoco.xmlReportPaths={entry['jacoco']}")
    extra = dict(entry.get("properties") or {})
    cov = ["**/examples/**"] + list(entry.get("coverage_exclusions") or [])
    if extra.get("sonar.coverage.exclusions"):
        cov += [x for x in extra.pop("sonar.coverage.exclusions").split(",") if x]
    lines.append("sonar.coverage.exclusions=" + ",".join(cov))
    for k, v in extra.items():
        lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


def caller(entry: dict, branch: str, sha: str, tag: str) -> str:
    def q(v):
        return json.dumps(v) if isinstance(v, str) else str(v).lower()
    with_ = {}
    for field, name in (("setup", "setup-command"), ("test", "test-command"), ("build", "build-command"),
                        ("python_version", "python-version"), ("java_version", "java-version")):
        if entry.get(field):
            with_[name] = entry[field]
    with_.update(entry.get("with", {}))
    text = (HERE / "templates/caller.yml").read_text()
    text = "\n".join(l for l in text.splitlines() if not l.startswith("# .github") and not l.startswith("# Settings"))
    text = f"# Shared SonarQube analysis ({OWNER}/sonar-ci). Settings: sonar-project.properties.\n" + text.lstrip("\n")
    return (text.replace("__BRANCH__", branch).replace("__SHA__", sha).replace("__TAG__", tag)
            .replace("__LANGUAGE__", entry.get("language", "none"))
            .replace("__WITH__", "".join(f"      {k}: {q(v)}\n" for k, v in with_.items()))) + "\n"


def require_check(full: str, dry: bool, tools: Tools | None = None) -> str:
    """The ruleset of templates/ruleset.json on the repository, created or updated; "" when already in place."""
    tools = tools or Tools()
    want = json.loads((HERE / "templates/ruleset.json").read_text())
    r = tools.run(["gh", "api", f"repos/{full}/rulesets"], capture_output=True, text=True)
    if r.returncode:
        return "ruleset-unavailable (GitHub Free: private repository)" if "Upgrade to GitHub Pro" in r.stdout + r.stderr \
            else f"ruleset-error {r.stderr.strip()[:120]}"
    same = [x for x in json.loads(r.stdout) if x["name"] == want["name"]]
    if dry:
        return "ruleset" if not same else ""
    if same:
        tools.sh("gh", "api", "-X", "PUT", f"repos/{full}/rulesets/{same[0]['id']}", "--input", "-",
                 stdin=json.dumps(want))
        return ""
    tools.sh("gh", "api", "-X", "POST", f"repos/{full}/rulesets", "--input", "-", stdin=json.dumps(want))
    return "ruleset"


def ensure_projects(t: Target) -> list:
    """Step 1. The Sonar projects of the repository and of its pull requests."""
    done = []
    for k, name in ((t.key, t.repo), (t.key + "_pr", t.repo + " (pull requests)")):
        if not t.tools.sonar("GET", "projects/search", projects=k)["components"]:
            done.append("project" if k == t.key else "pr-project")
            if not t.dry:
                t.tools.sonar("POST", "projects/create", project=k, name=name, mainBranch=t.branch,
                              visibility="private")
    return done


def ensure_gate(t: Target, created: list) -> list:
    """Step 1b. Without a coverage report, coverage on new code would read 0 % and fail every change."""
    has_cov = (t.entry.get("language") == "python" and t.entry.get("test")) or t.entry.get("jacoco")
    gate = "Shared Gate" if has_cov else "Shared Gate (no tests)"
    done = []
    for k, label in ((t.key, "project"), (t.key + "_pr", "pr-project")):
        new = t.dry and label in created
        current = None if new else \
            t.tools.sonar("GET", "qualitygates/get_by_project", project=k).get("qualityGate", {}).get("name")
        if current != gate:
            done.append("gate")
            if not t.dry:
                t.tools.sonar("POST", "qualitygates/select", gateName=gate, projectKey=k)
    return done


def set_token(t: Target, secret: str, name: str, key: str, apps: tuple) -> None:
    """A new analysis token `name` of the project `key`, stored as the secret of each app; the old one is revoked."""
    if any(tok["name"] == name for tok in t.tools.sonar("GET", "user_tokens/search")["userTokens"]):
        t.tools.sonar("POST", "user_tokens/revoke", name=name)
    tok = t.tools.sonar("POST", "user_tokens/generate", name=name, type="PROJECT_ANALYSIS_TOKEN", projectKey=key)
    for app in apps:
        t.tools.sh("gh", "secret", "set", secret, "-R", t.full, "--app", app, stdin=tok["token"])


def ensure_tokens(t: Target, rotate: bool) -> list:
    """Step 2. The secrets SONAR_TOKEN and SONAR_PR_TOKEN (the latter for Dependabot too)."""
    secrets = t.tools.sh("gh", "secret", "list", "-R", t.full, "--json", "name", "-q", ".[].name").split()
    bot = t.tools.sh("gh", "secret", "list", "-R", t.full, "--app", "dependabot", "--json", "name", "-q", ".[].name",
                     check=False).split()
    done = []
    for secret, name, k, apps in (("SONAR_TOKEN", f"gh-{t.repo}", t.key, ("actions",)),
                                  ("SONAR_PR_TOKEN", f"gh-pr-{t.repo}", t.key + "_pr", ("actions", "dependabot"))):
        if rotate or secret not in secrets or ("dependabot" in apps and secret not in bot):
            done.append("token" if k == t.key else "pr-token")
            if not t.dry:
                set_token(t, secret, name, k, apps)
    return done


def merge_files(t: Target, tmp: str, files: dict, tag: str) -> bool:
    """Commits `files` in the clone `tmp` and merges them through a pull request. True: the merge waits for the
    required check (auto-merge)."""
    full, tools = t.full, t.tools
    tools.sh("git", "checkout", "-q", "-b", BRANCH, cwd=tmp)
    for p, text in files.items():
        pathlib.Path(tmp, p).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(tmp, p).write_text(text)
    tools.sh("git", "add", *files, cwd=tmp)
    tools.sh("git", "commit", "-q", "-m", "Analyse with the shared SonarQube (sonar-ci)", cwd=tmp)
    tools.sh("git", "push", "-q", "-f", "origin", BRANCH, cwd=tmp)
    body = (f"Adds the shared SonarQube analysis: `{CALLER_PATH}` calls "
            f"`{OWNER}/sonar-ci` at {tag}; settings in `sonar-project.properties`. It runs on push to "
            f"`{t.branch}`, on pull requests into `{t.branch}` and on manual dispatch.")
    existing = tools.sh("gh", "pr", "list", "-R", full, "--head", BRANCH, "--json", "number", "-q", ".[].number")
    if not existing:
        tools.sh("gh", "pr", "create", "-R", full, "--base", t.branch, "--head", BRANCH,
                 "--title", "Analyse with the shared SonarQube", "--body", body)
    tools.sh("gh", "repo", "edit", full, "--enable-auto-merge")
    merged = tools.run(["gh", "pr", "merge", "-R", full, BRANCH, "--squash", "--delete-branch"],
                       capture_output=True, text=True)
    if not merged.returncode:
        return False
    # a ruleset requires the check first: merge when it passes
    tools.sh("gh", "pr", "merge", "-R", full, BRANCH, "--squash", "--delete-branch", "--auto")
    return True


def ensure_files(t: Target, sha: str, tag: str) -> list:
    """Step 3. The workflow and the analysis settings, through a pull request."""
    with tempfile.TemporaryDirectory() as tmp:
        t.tools.sh("gh", "repo", "clone", t.full, tmp, "--", "--depth", "1", "-q")
        files = {CALLER_PATH: caller(t.entry, t.branch, sha, tag),
                 "sonar-project.properties": properties(t.entry, t.key)}
        changed = {p: text for p, text in files.items()
                   if not (pathlib.Path(tmp, p).exists() and pathlib.Path(tmp, p).read_text() == text)}
        if not changed:
            return []
        if t.dry:
            for p, text in changed.items():
                print(f"--- {t.repo}/{p}\n{text}")
            return ["files"]
        return ["files", "auto-merge"] if merge_files(t, tmp, changed, tag) else ["files"]


def onboard(entry: dict, sha: str, tag: str, rotate: bool, dry: bool, require: bool = False,
            tools: Tools | None = None) -> str:
    tools = tools or Tools()
    full = f"{OWNER}/{entry['repo']}"
    info = json.loads(tools.sh("gh", "repo", "view", full, "--json", "defaultBranchRef,isArchived"))
    t = Target(entry, info["defaultBranchRef"]["name"], dry, tools)
    done = ensure_projects(t)
    done += ensure_gate(t, done)
    done += ensure_tokens(t, rotate)
    done += ensure_files(t, sha, tag)
    if require:
        note = require_check(full, dry, tools)
        if note:
            done.append(note)
    return ",".join(done) or "up to date"


def main(argv: list | None = None, tools: Tools | None = None):
    tools = tools or Tools()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("registry")
    ap.add_argument("--only", help="comma-separated repository names")
    ap.add_argument("--rotate", action="store_true", help="make new tokens even when the secret exists")
    ap.add_argument("--require-check", action="store_true", help="add the no-bypass ruleset (templates/ruleset.json)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not os.environ.get("SONAR_ADMIN_TOKEN"):
        sys.exit("SONAR_ADMIN_TOKEN is not set")
    sha = tools.sh("git", "rev-parse", "HEAD", cwd=HERE)
    tag = tools.sh("git", "describe", "--tags", "--exact-match", "HEAD", cwd=HERE, check=False) or sha[:7]
    if not a.dry_run and tools.sh("git", "branch", "-r", "--contains", sha, cwd=HERE, check=False) == "":
        sys.exit(f"sonar-ci {sha[:7]} is not pushed: callers would point at a missing commit")
    entries = json.loads(pathlib.Path(a.registry).read_text())
    only = set(a.only.split(",")) if a.only else None
    bad = 0
    for e in entries:
        if only and e["repo"] not in only:
            continue
        try:
            print(f"{e['repo']}: {onboard(e, sha, tag, a.rotate, a.dry_run, a.require_check, tools)}", flush=True)
        except Exception as ex:  # noqa: BLE001  (one repository's failure must not stop the others)
            bad += 1
            print(f"{e['repo']}: FAILED {ex}", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
