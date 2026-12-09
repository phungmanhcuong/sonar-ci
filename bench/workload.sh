#!/usr/bin/env bash
# What a user of this repository runs, without the network: the onboarding CLI over a registry of repositories.
# GitHub (gh, git) and Sonar are the in-memory fakes of tests/test_onboard.py, so the time measured is this tool's
# own (start-up, generating the workflow and the settings, deciding what to do), not the round trips of a real run.
#
#   . .venv/bin/activate && time bash bench/workload.sh        # from the repository root; exits 0; a few seconds
#
# The last lines give the seconds of each phase and the outside calls (commands + Sonar requests) per repository:
# in a real run every one of those calls is a network round trip, which is where the time goes.
set -euo pipefail
cd "$(dirname "$0")/.."

STARTS=${BENCH_STARTS:-20}   # CLI start-ups
ROUNDS=${BENCH_ROUNDS:-10}   # passes over the registry
REPOS=${BENCH_REPOS:-30}     # repositories in the registry

# 1. Start-up of the CLI (interpreter + imports + argument parser).
for _ in $(seq "$STARTS"); do
  python tools/onboard.py --help > /dev/null
done

# 2. The CLI over a registry, as an operator uses it: dry run, first onboarding, re-run, token rotation, ruleset.
SONAR_ADMIN_TOKEN=bench BENCH_ROUNDS=$ROUNDS BENCH_REPOS=$REPOS python - <<'PY'
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import time

sys.path[:0] = ["tools", "tests"]
import onboard
from test_onboard import World

KINDS = [
    {"language": "python", "setup": "pip install -e '.[test]' pytest-cov",
     "test": "pytest -q --cov=. --cov-report=xml:coverage.xml", "python_version": "3.12",
     "exclusions": ["docs/**"], "coverage_exclusions": ["scripts/**"]},
    {"language": "java", "build": "mvn -B -q -DskipTests compile", "binaries": "target/classes",
     "jacoco": "target/site/jacoco/jacoco.xml", "java_version": "21", "java_source": "8"},
    {"language": "none", "properties": {"sonar.cpd.exclusions": "gen/**"}, "with": {"tests-must-pass": True}},
]
PHASES = [("dry run", ["--dry-run"]), ("first onboarding", []), ("re-run, up to date", []),
          ("token rotation", ["--rotate"]), ("ruleset", ["--require-check"])]
rounds, repos = int(os.environ["BENCH_ROUNDS"]), int(os.environ["BENCH_REPOS"])
entries = [dict(KINDS[i % len(KINDS)], repo=f"repo-{i:02d}") for i in range(repos)]
seconds = dict.fromkeys((name for name, _ in PHASES), 0.0)
calls = dict.fromkeys(seconds, 0)

with tempfile.TemporaryDirectory() as tmp:
    registry = pathlib.Path(tmp, "registry.json")
    registry.write_text(json.dumps(entries))
    for _ in range(rounds):
        # the fake is one repository's GitHub and Sonar: every repository gets its own and is run with --only
        worlds = {entry["repo"]: World() for entry in entries}
        for name, flags in PHASES:
            for repo, world in worlds.items():
                before = len(world.commands) + len(world.api)
                start = time.perf_counter()
                out = io.StringIO()
                try:
                    with contextlib.redirect_stdout(out):
                        onboard.main([str(registry), "--only", repo, *flags], tools=world.tools)
                except SystemExit as stop:
                    if stop.code:
                        sys.exit(f"{name}, {repo}: exit {stop.code}\n{out.getvalue()[-2000:]}")
                seconds[name] += time.perf_counter() - start
                calls[name] += len(world.commands) + len(world.api) - before
                if name == "re-run, up to date" and f"{repo}: up to date" not in out.getvalue():
                    sys.exit(f"{repo}: the re-run changed something\n{out.getvalue()[-2000:]}")
        if not all(len(w.projects) == 2 and len(w.rulesets) == 1 and w.repo_files for w in worlds.values()):
            sys.exit("the workload did not onboard every repository")

for name in seconds:
    per_repo = calls[name] / (rounds * repos)
    print(f"{name:20s} {seconds[name]:7.3f} s for {rounds} x {repos} repositories; "
          f"{per_repo:5.2f} outside calls per repository")
PY
