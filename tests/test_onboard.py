"""Tests of tools/onboard.py. GitHub (gh, git) and Sonar are replaced by the fakes below: nothing leaves the machine."""
import http.server
import io
import json
import pathlib
import re
import sys
import threading
import types
import urllib.error
import urllib.parse

import pytest

import onboard

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHA = "0123456789abcdef0123456789abcdef01234567"
ENTRY = {"repo": "demo", "language": "python", "setup": "pip install pytest-cov",
         "test": "pytest -q --cov=. --cov-report=xml:coverage.xml"}
# The registry entry of this repository itself: the committed workflow and properties must be what it generates.
SELF_ENTRY = {"repo": "sonar-ci", "language": "python", "python_version": "3.12",
              "setup": "pip install pytest pytest-cov",
              "test": "pytest -q --cov=. --cov-report=xml:coverage.xml",
              "coverage_exclusions": ["server/**"]}
USES = re.compile(r"^    uses: phungmanhcuong/sonar-ci/(\S+)@([0-9a-f]{40}) # (\S+)$", re.M)


class Response(io.BytesIO):
    """What urlopen returns: a readable context manager."""


class World:
    """An in-memory GitHub and Sonar behind the two injected functions."""

    def __init__(self):
        self.commands = []          # every command line, as a list
        self.stdin = {}             # "gh secret set NAME --app APP" -> the value piped in
        self.api = []               # (method, path, params) of every Sonar call
        self.auth = set()           # Authorization headers seen
        self.projects = set()
        self.gates = {}
        self.tokens = []
        self.secrets = {"actions": [], "dependabot": []}
        self.repo_files = {}        # content of the cloned repository
        self.open_pr = ""
        self.merge_rc = 0
        self.rulesets = []
        self.rulesets_error = None  # (returncode, stderr) of "gh api repos/x/rulesets"
        self.fail = None            # a command prefix that fails
        self.remote_branches = "origin/main"
        self.tag = "v9.9.9"
        self.default_branch = "main"
        self.tools = onboard.Tools(run=self.run, urlopen=self.urlopen)

    # --- commands -------------------------------------------------------------------------------------------------
    def run(self, args, input=None, capture_output=False, text=False, cwd=None):
        args = list(args)
        assert capture_output and text
        self.commands.append(args)
        line = " ".join(args)
        if self.fail and line.startswith(self.fail):
            return types.SimpleNamespace(returncode=1, stdout="", stderr="boom: " + self.fail)
        rc, out, err = 0, "", ""
        if line.startswith("gh repo view"):
            out = json.dumps({"defaultBranchRef": {"name": self.default_branch}, "isArchived": False})
        elif line.startswith("gh secret list"):
            out = "\n".join(self.secrets["dependabot" if "dependabot" in args else "actions"])
        elif line.startswith("gh secret set"):
            self.stdin[f"{args[3]} {args[-1]}"] = input
            self.secrets[args[-1]].append(args[3])
        elif line.startswith("gh repo clone"):
            for name, content in self.repo_files.items():
                path = pathlib.Path(args[4], name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        elif line.startswith("git commit"):
            self.repo_files = {str(p.relative_to(cwd)): p.read_text()
                               for p in pathlib.Path(cwd).rglob("*") if p.is_file()}
        elif line.startswith("gh pr list"):
            out = self.open_pr
        elif line.startswith("gh pr merge") and "--auto" not in args:
            rc = self.merge_rc
        elif line.startswith("gh api"):
            rc, out, err = self.gh_api(args, input)
        elif line.startswith("git rev-parse"):
            out = SHA
        elif line.startswith("git describe"):
            rc, out = (0, self.tag) if self.tag else (128, "")
        elif line.startswith("git branch -r"):
            out = self.remote_branches
        return types.SimpleNamespace(returncode=rc, stdout=out + "\n", stderr=err)

    def gh_api(self, args, body):
        if "-X" not in args:
            if self.rulesets_error:
                return self.rulesets_error[0], "", self.rulesets_error[1]
            return 0, json.dumps(self.rulesets), ""
        if args[3] == "POST":
            self.rulesets.append(dict(json.loads(body), id=len(self.rulesets) + 1))
        else:
            ruleset_id = int(args[4].rsplit("/", 1)[1])
            self.rulesets = [dict(json.loads(body), id=ruleset_id) if r["id"] == ruleset_id else r
                             for r in self.rulesets]
        return 0, "", ""

    def ran(self, prefix):
        return [c for c in self.commands if " ".join(c).startswith(prefix)]

    # --- Sonar web API --------------------------------------------------------------------------------------------
    def urlopen(self, req, timeout=None):
        assert timeout
        url = urllib.parse.urlsplit(req.full_url)
        assert req.full_url.startswith(onboard.HOST + "/api/")
        path = url.path.removeprefix("/api/")
        params = dict(urllib.parse.parse_qsl(req.data.decode() if req.data else url.query))
        assert (req.data is not None) == (req.get_method() == "POST")
        self.api.append((req.get_method(), path, params))
        self.auth.add(req.get_header("Authorization"))
        return Response(json.dumps(self.answer(path, params)).encode())

    def answer(self, path, p):
        if path == "projects/search":
            return {"components": [{"key": p["projects"]}] if p["projects"] in self.projects else []}
        if path == "projects/create":
            self.projects.add(p["project"])
        elif path == "qualitygates/get_by_project":
            return {"qualityGate": {"name": self.gates[p["project"]]}} if p["project"] in self.gates else {}
        elif path == "qualitygates/select":
            self.gates[p["projectKey"]] = p["gateName"]
        elif path == "user_tokens/search":
            return {"userTokens": [{"name": n} for n in self.tokens]}
        elif path == "user_tokens/revoke":
            self.tokens.remove(p["name"])
        elif path == "user_tokens/generate":
            self.tokens.append(p["name"])
            return {"name": p["name"], "token": f"sqp_{p['name']}_{p['projectKey']}"}
        return {}

    def posts(self):
        return [(path, params) for method, path, params in self.api if method == "POST"]


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setenv("SONAR_ADMIN_TOKEN", "squ_admin")


@pytest.fixture
def world():
    return World()


def run_onboard(world, entry=ENTRY, rotate=False, dry=False, require=False):
    return onboard.onboard(entry, SHA, "v9.9.9", rotate, dry, require, tools=world.tools)


# --- properties() -----------------------------------------------------------------------------------------------------

def props(entry):
    text = onboard.properties(entry, "owner_demo")
    assert text.endswith("\n")
    return dict(line.split("=", 1) for line in text.splitlines() if not line.startswith("#"))


def test_properties_python_with_tests_names_the_coverage_report():
    p = props(ENTRY)
    assert p["sonar.projectKey"] == "owner_demo"
    assert p["sonar.projectName"] == "demo"
    assert p["sonar.sources"] == "." and p["sonar.tests"] == "."
    assert p["sonar.python.version"] == "3.12"
    assert p["sonar.python.coverage.reportPaths"] == "coverage.xml"
    assert p["sonar.coverage.exclusions"] == "**/examples/**"
    assert "**/test_*.py" in p["sonar.test.inclusions"].split(",")
    # tests are not sources; build output is neither source nor test
    assert "**/test_*.py" in p["sonar.exclusions"].split(",")
    assert "**/test_*.py" not in p["sonar.test.exclusions"].split(",")
    assert "**/.venv/**" in p["sonar.test.exclusions"].split(",")
    assert not [k for k in p if "java" in k]


def test_properties_without_tests_has_no_coverage_report():
    assert "sonar.python.coverage.reportPaths" not in props({"repo": "demo", "language": "python"})
    plain = props({"repo": "demo"})
    assert "sonar.python.version" not in plain and "sonar.python.coverage.reportPaths" not in plain
    assert props({"repo": "demo", "python_version": "3.11"})["sonar.python.version"] == "3.11"


def test_properties_java():
    p = props({"repo": "demo", "language": "java", "jacoco": "target/site/jacoco/jacoco.xml", "java_version": "17"})
    assert p["sonar.java.binaries"] == ".sonar-classes"
    assert p["sonar.java.source"] == "17"
    assert p["sonar.coverage.jacoco.xmlReportPaths"] == "target/site/jacoco/jacoco.xml"
    assert "sonar.python.version" not in p
    p = props({"repo": "demo", "language": "java", "binaries": "target/classes", "java_source": "8",
               "java_version": "21"})
    assert (p["sonar.java.binaries"], p["sonar.java.source"]) == ("target/classes", "8")
    assert "sonar.coverage.jacoco.xmlReportPaths" not in p
    # a Python repository with some Java
    p = props({"repo": "demo", "language": "python", "with": {"java": True}})
    assert p["sonar.java.source"] == "21" and p["sonar.python.version"] == "3.12"


def test_properties_merges_exclusions_and_extra_properties():
    p = props({"repo": "demo", "exclusions": ["docs/**"], "coverage_exclusions": ["scripts/**"],
               "properties": {"sonar.coverage.exclusions": "a/**,,b/**", "sonar.cpd.exclusions": "gen/**"}})
    assert p["sonar.exclusions"].split(",")[-1] == "docs/**"
    assert p["sonar.test.exclusions"].split(",")[-1] == "docs/**"
    assert p["sonar.coverage.exclusions"] == "**/examples/**,scripts/**,a/**,b/**"
    assert p["sonar.cpd.exclusions"] == "gen/**"


def test_properties_does_not_change_the_entry():
    entry = {"repo": "demo", "properties": {"sonar.coverage.exclusions": "a/**"}}
    onboard.properties(entry, "k")
    assert entry == {"repo": "demo", "properties": {"sonar.coverage.exclusions": "a/**"}}


# --- caller() ---------------------------------------------------------------------------------------------------------

def test_caller_pins_the_workflow_and_passes_the_commands():
    text = onboard.caller(dict(ENTRY, python_version="3.11", **{"with": {"tests-must-pass": True}}),
                          "trunk", SHA, "v1.2.3")
    lines = text.splitlines()
    assert lines[0] == "# Shared SonarQube analysis (phungmanhcuong/sonar-ci). Settings: sonar-project.properties."
    assert lines[1] == "name: sonar"
    assert f"    uses: phungmanhcuong/sonar-ci/.github/workflows/sonar-reusable.yml@{SHA} # v1.2.3" in lines
    assert text.count("    branches: [trunk]") == 2
    assert "      language: python" in lines
    assert '      setup-command: "pip install pytest-cov"' in lines
    assert '      test-command: "pytest -q --cov=. --cov-report=xml:coverage.xml"' in lines
    assert '      python-version: "3.11"' in lines
    assert "      tests-must-pass: true" in lines
    assert "      SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}" in lines
    assert "      SONAR_PR_TOKEN: ${{ secrets.SONAR_PR_TOKEN }}" in lines
    assert "__" not in text and text.endswith("\n")


def test_caller_without_commands_analyses_only():
    text = onboard.caller({"repo": "demo"}, "main", SHA, "v1")
    assert "      language: none\n    secrets:\n" in text
    assert "command" not in text


def test_caller_quotes_a_command_with_quotes():
    text = onboard.caller({"repo": "demo", "setup": "pip install -e '.[test]' \"x\""}, "main", SHA, "v1")
    assert "      setup-command: \"pip install -e '.[test]' \\\"x\\\"\"\n" in text


def test_this_repository_uses_what_the_tool_generates():
    workflow = (ROOT / onboard.CALLER_PATH).read_text()
    used, sha, tag = USES.search(workflow).groups()
    assert used == ".github/workflows/sonar-reusable.yml"   # the old path (up to v1.2.0) is no longer accepted
    assert workflow == onboard.caller(SELF_ENTRY, "main", sha, tag)
    assert (ROOT / "sonar-project.properties").read_text() == onboard.properties(SELF_ENTRY,
                                                                                  "phungmanhcuong_sonar-ci")


# --- the reusable workflow the caller points at -----------------------------------------------------------------------

def reusable_path(caller_text):
    """The file of this repository that a caller's `uses:` line names."""
    return USES.search(caller_text).group(1)


def test_generated_caller_uses_the_reusable_workflow_of_this_repository():
    path = reusable_path(onboard.caller(ENTRY, "main", SHA, "v1"))
    assert path == ".github/workflows/sonar-reusable.yml"
    text = (ROOT / path).read_text()
    # reusable: triggered by workflow_call and by nothing else
    assert re.search(r"^on:\n  workflow_call:\n", text, re.M)
    assert not re.search(r"^  (push|pull_request|workflow_dispatch):", text, re.M)
    # the inputs and secrets a generated caller passes exist
    for name in ("language", "setup-command", "test-command", "build-command", "python-version", "java-version",
                 "tests-must-pass"):
        assert f"\n      {name}:\n" in text
    assert "\n      SONAR_TOKEN:\n" in text and "\n      SONAR_PR_TOKEN:\n" in text


def test_reusable_workflow_is_not_the_file_onboarding_writes():
    # onboard.py writes CALLER_PATH into every repository, this one too: a reusable workflow there gets replaced
    assert reusable_path(onboard.caller(ENTRY, "main", SHA, "v1")) != onboard.CALLER_PATH
    assert reusable_path((ROOT / "templates/caller.yml").read_text().replace("__SHA__", SHA)) != onboard.CALLER_PATH
    assert "workflow_call" not in (ROOT / onboard.CALLER_PATH).read_text()


# --- Tools: the command runner and the Sonar client -------------------------------------------------------------------

def test_sh_returns_stripped_output_and_passes_stdin_and_cwd(world):
    world.tag = "  v1.0.0  "
    assert world.tools.sh("git", "describe", cwd="/somewhere") == "v1.0.0"
    world.tools.sh("gh", "secret", "set", "S", "-R", "o/r", "--app", "actions", stdin="value")
    assert world.stdin == {"S actions": "value"}


def test_sh_raises_with_the_command_and_stderr_unless_check_is_off(world):
    world.fail = "gh pr create"
    with pytest.raises(RuntimeError, match="^gh pr create -R: boom: gh pr create$"):
        world.tools.sh("gh", "pr", "create", "-R", "o/r", "--title", "not in the message")
    assert world.tools.sh("gh", "pr", "create", check=False) == ""


def test_module_level_sh_runs_a_real_command():
    assert onboard.sh(sys.executable, "-c", "import sys; print(sys.stdin.read().upper())", input="abc") == "ABC"
    with pytest.raises(RuntimeError, match="no good"):
        onboard.sh(sys.executable, "-c", "import sys; sys.exit('no good')")
    assert onboard.sh(sys.executable, "-c", "import sys; print(1); sys.exit(3)", check=False) == "1"


def test_sonar_get_sends_a_query_and_the_admin_token(world):
    world.projects.add("k")
    assert world.tools.sonar("GET", "projects/search", projects="k") == {"components": [{"key": "k"}]}
    assert world.api == [("GET", "projects/search", {"projects": "k"})]
    assert world.auth == {"Bearer squ_admin"}


def test_sonar_post_sends_a_form_and_accepts_an_empty_answer():
    seen = []

    def urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url, req.data, timeout))
        return Response(b"")

    tools = onboard.Tools(urlopen=urlopen)
    assert tools.sonar("POST", "qualitygates/select", gateName="Shared Gate", projectKey="k") == {}
    assert seen == [("POST", onboard.HOST + "/api/qualitygates/select", b"gateName=Shared+Gate&projectKey=k", 60)]


def test_sonar_http_error_names_the_call_status_and_body():
    def urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"errors":"denied"}'))

    with pytest.raises(RuntimeError, match=r"GET projects/search: 403 b'\{\"errors\":\"denied\"\}'"):
        onboard.Tools(urlopen=urlopen).sonar("GET", "projects/search", projects="k")


def test_sonar_needs_the_admin_token(world, monkeypatch):
    monkeypatch.delenv("SONAR_ADMIN_TOKEN")
    with pytest.raises(KeyError):
        world.tools.sonar("GET", "projects/search", projects="k")
    assert world.api == []


def test_module_level_sonar_talks_http_to_the_host(monkeypatch):
    """The default urlopen against a local server: a real request, a real 2xx and a real error status."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            seen.append((self.path, body, self.headers["Authorization"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"token": "sqp_1"}')

        def do_GET(self):
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"who are you")

        def log_message(self, *args):
            """Keeps the test output quiet."""

    server = http.server.HTTPServer(("localhost", 0), Handler)
    # shutdown() waits for the serving loop to look up: at the default poll of 0.5 s that wait was 80 % of the suite
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        monkeypatch.setattr(onboard, "HOST", f"http://localhost:{server.server_port}")
        monkeypatch.setenv("SONAR_ADMIN_TOKEN", "squ_local")
        assert onboard.sonar("POST", "user_tokens/generate", name="gh-demo") == {"token": "sqp_1"}
        assert seen == [("/api/user_tokens/generate", "name=gh-demo", "Bearer squ_local")]
        with pytest.raises(RuntimeError, match="GET user_tokens/search: 401 b'who are you'"):
            onboard.sonar("GET", "user_tokens/search")
    finally:
        server.shutdown()
        server.server_close()


# --- require_check() --------------------------------------------------------------------------------------------------

WANT = json.loads((ROOT / "templates/ruleset.json").read_text())


def test_require_check_creates_the_ruleset(world):
    assert onboard.require_check("o/r", False, world.tools) == "ruleset"
    assert world.rulesets == [dict(WANT, id=1)]
    assert world.ran("gh api -X POST repos/o/r/rulesets --input -")


def test_require_check_updates_a_ruleset_of_the_same_name(world):
    world.rulesets = [{"name": "other", "id": 3}, {"name": WANT["name"], "id": 7, "enforcement": "disabled"}]
    assert onboard.require_check("o/r", False, world.tools) == ""
    assert world.rulesets == [{"name": "other", "id": 3}, dict(WANT, id=7)]
    assert world.ran("gh api -X PUT repos/o/r/rulesets/7 --input -")


def test_require_check_dry_run_changes_nothing(world):
    assert onboard.require_check("o/r", True, world.tools) == "ruleset"
    world.rulesets = [{"name": WANT["name"], "id": 7}]
    assert onboard.require_check("o/r", True, world.tools) == ""
    assert world.rulesets == [{"name": WANT["name"], "id": 7}]
    assert not world.ran("gh api -X")


def test_require_check_reports_why_rulesets_cannot_be_read(world):
    world.rulesets_error = (1, "Upgrade to GitHub Pro or make this repository public to enable this feature.")
    assert onboard.require_check("o/r", False, world.tools) == "ruleset-unavailable (GitHub Free: private repository)"
    world.rulesets_error = (1, "HTTP 500 " + "x" * 200)
    note = onboard.require_check("o/r", False, world.tools)
    assert note.startswith("ruleset-error HTTP 500 x") and len(note) == len("ruleset-error ") + 120
    assert not world.ran("gh api -X")


# --- onboard() --------------------------------------------------------------------------------------------------------

def test_onboard_a_new_repository(world):
    assert run_onboard(world) == "project,pr-project,gate,gate,token,pr-token,files"
    key = "phungmanhcuong_demo"
    assert world.projects == {key, key + "_pr"}
    assert ("projects/create", {"project": key + "_pr", "name": "demo (pull requests)", "mainBranch": "main",
                                "visibility": "private"}) in world.posts()
    assert world.gates == {key: "Shared Gate", key + "_pr": "Shared Gate"}
    assert world.tokens == ["gh-demo", "gh-pr-demo"]
    # each secret holds the token of its own project; Dependabot gets the pull-request token only
    assert world.stdin == {"SONAR_TOKEN actions": f"sqp_gh-demo_{key}",
                           "SONAR_PR_TOKEN actions": f"sqp_gh-pr-demo_{key}_pr",
                           "SONAR_PR_TOKEN dependabot": f"sqp_gh-pr-demo_{key}_pr"}
    assert ("user_tokens/generate", {"name": "gh-demo", "type": "PROJECT_ANALYSIS_TOKEN",
                                     "projectKey": key}) in world.posts()
    assert world.repo_files == {".github/workflows/sonar.yml": onboard.caller(ENTRY, "main", SHA, "v9.9.9"),
                                "sonar-project.properties": onboard.properties(ENTRY, key)}
    assert world.ran("git add") == [["git", "add", ".github/workflows/sonar.yml", "sonar-project.properties"]]
    assert world.ran("git push") == [["git", "push", "-q", "-f", "origin", "sonar-onboarding"]]
    create, = world.ran("gh pr create")
    assert create[:8] == ["gh", "pr", "create", "-R", "phungmanhcuong/demo", "--base", "main", "--head"]
    assert "at v9.9.9" in create[-1]
    assert world.ran("gh repo edit") == [["gh", "repo", "edit", "phungmanhcuong/demo", "--enable-auto-merge"]]
    assert len(world.ran("gh pr merge")) == 1
    assert not world.ran("gh api")


# What the pull request of onboarding says about each trigger of the workflow it adds.
TRIGGER_TEXT = {"push": "on push to `trunk`", "pull_request": "on pull requests into `trunk`",
                "workflow_dispatch": "on manual dispatch"}


def test_onboarding_pull_request_names_every_trigger_of_the_caller(world):
    world.default_branch = "trunk"
    run_onboard(world)
    workflow = world.repo_files[onboard.CALLER_PATH]
    triggers = re.findall(r"^  (\w+):", workflow.split("\non:\n", 1)[1].split("\n\n", 1)[0], re.M)
    # a trigger added to or removed from templates/caller.yml must change the text too
    assert sorted(triggers) == sorted(TRIGGER_TEXT)
    body = world.ran("gh pr create")[0][-1]
    said = body.split("It runs ", 1)[1].rstrip(".")
    assert sorted(re.split(r", | and ", said)) == sorted(TRIGGER_TEXT.values())
    for trigger in ("push", "pull_request"):
        assert f"  {trigger}:\n    branches: [trunk]\n" in workflow


def test_onboard_again_is_up_to_date(world):
    run_onboard(world)
    world.commands.clear()
    world.api.clear()
    assert run_onboard(world) == "up to date"
    assert world.posts() == []
    assert not world.ran("git ") and not world.ran("gh pr") and not world.ran("gh secret set")


def test_onboard_dry_run_reports_and_changes_nothing(world, capsys):
    assert run_onboard(world, dry=True, require=True) == "project,pr-project,gate,gate,token,pr-token,files,ruleset"
    assert world.posts() == []
    # a project that does not exist yet is not asked for its gate
    assert not [c for c in world.api if c[1] == "qualitygates/get_by_project"]
    read_only = (["gh", "repo", "view"], ["gh", "secret", "list"], ["gh", "repo", "clone"],
                 ["gh", "api", "repos/phungmanhcuong/demo/rulesets"])
    assert all(c[:3] in read_only for c in world.commands)
    out = capsys.readouterr().out
    assert "--- demo/.github/workflows/sonar.yml\n" in out and "--- demo/sonar-project.properties\n" in out
    assert "sonar.projectKey=phungmanhcuong_demo" in out


def test_onboard_dry_run_reads_the_gate_of_an_existing_project(world):
    world.projects = {"phungmanhcuong_demo"}
    world.gates = {"phungmanhcuong_demo": "Shared Gate"}
    # the pull-request project is new, so it is reported with its gate, without a question to Sonar
    assert run_onboard(world, dry=True) == "pr-project,gate,token,pr-token,files"
    assert [c[2] for c in world.api if c[1] == "qualitygates/get_by_project"] == [{"project": "phungmanhcuong_demo"}]


def test_onboard_picks_the_gate_from_the_coverage_report(world):
    run_onboard(world, entry={"repo": "demo", "language": "python"})
    assert set(world.gates.values()) == {"Shared Gate (no tests)"}
    world.commands.clear()
    # the repository gets tests: both projects move to the gate with the coverage condition, files change
    assert run_onboard(world) == "gate,gate,files"
    assert set(world.gates.values()) == {"Shared Gate"}
    assert run_onboard(world, entry={"repo": "demo", "language": "java", "jacoco": "j.xml"}) == "files"


def test_onboard_rotate_revokes_the_old_tokens(world):
    run_onboard(world)
    world.api.clear()
    world.stdin.clear()
    assert run_onboard(world, rotate=True) == "token,pr-token"
    assert [params["name"] for path, params in world.posts() if path == "user_tokens/revoke"] == ["gh-demo",
                                                                                               "gh-pr-demo"]
    assert world.tokens == ["gh-demo", "gh-pr-demo"]
    assert len(world.stdin) == 3


def test_onboard_makes_a_token_when_only_the_dependabot_secret_is_missing(world):
    run_onboard(world)
    world.secrets["dependabot"] = []
    world.stdin.clear()
    assert run_onboard(world) == "pr-token"
    assert set(world.stdin) == {"SONAR_PR_TOKEN actions", "SONAR_PR_TOKEN dependabot"}


def test_onboard_writes_only_the_file_that_differs(world):
    run_onboard(world)
    world.repo_files["sonar-project.properties"] = "sonar.projectKey=old\n"
    world.commands.clear()
    assert run_onboard(world) == "files"
    assert world.ran("git add") == [["git", "add", "sonar-project.properties"]]
    assert world.repo_files["sonar-project.properties"] == onboard.properties(ENTRY, "phungmanhcuong_demo")


def test_onboard_reuses_an_open_pull_request(world):
    world.open_pr = "12"
    assert run_onboard(world).endswith(",files")
    assert not world.ran("gh pr create")
    assert len(world.ran("gh pr merge")) == 1


def test_onboard_falls_back_to_auto_merge_when_a_check_is_required(world):
    world.merge_rc = 1
    assert run_onboard(world, require=True) == "project,pr-project,gate,gate,token,pr-token,files,auto-merge,ruleset"
    merges = world.ran("gh pr merge")
    assert [m[-1] for m in merges] == ["--delete-branch", "--auto"]
    assert world.rulesets == [dict(WANT, id=1)]


def test_onboard_require_check_already_in_place_adds_no_note(world):
    run_onboard(world, require=True)
    assert run_onboard(world, require=True) == "up to date"


def test_onboard_stops_at_a_failed_command(world):
    world.fail = "git push"
    with pytest.raises(RuntimeError, match="git push -q -f: boom"):
        run_onboard(world)
    assert not world.ran("gh pr")


# --- main() -----------------------------------------------------------------------------------------------------------

@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps([{"repo": "other"}, ENTRY]))
    return str(path)


def run_main(world, *argv):
    with pytest.raises(SystemExit) as exit_info:
        onboard.main(list(argv), world.tools)
    return exit_info.value.code


def test_main_onboards_every_entry(world, registry, capsys):
    assert run_main(world, registry, "--require-check") == 0
    # (the fake keeps one repository's secrets, files and rulesets, so the second entry finds the first one's)
    assert capsys.readouterr().out == ("other: project,pr-project,gate,gate,token,pr-token,files,ruleset\n"
                                       "demo: project,pr-project,gate,gate,files\n")
    assert [c[3] for c in world.ran("gh repo view")] == ["phungmanhcuong/other", "phungmanhcuong/demo"]
    # the caller is pinned to this checkout's commit and tag
    assert f"sonar-reusable.yml@{SHA} # v9.9.9\n" in world.repo_files[".github/workflows/sonar.yml"]
    assert world.gates["phungmanhcuong_other"] == "Shared Gate (no tests)"
    assert world.gates["phungmanhcuong_demo"] == "Shared Gate"


def test_main_only_and_dry_run_and_untagged_commit(world, registry, capsys):
    world.tag = ""
    world.remote_branches = ""      # not pushed: fine for a dry run
    assert run_main(world, registry, "--only", "other,missing", "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.endswith("other: project,pr-project,gate,gate,token,pr-token,files\n")
    assert "demo" not in out
    assert f"sonar-reusable.yml@{SHA} # {SHA[:7]}\n" in out
    assert world.posts() == []


def test_main_rotate(world, registry, capsys):
    run_main(world, registry, "--only", "demo")
    capsys.readouterr()
    assert run_main(world, registry, "--only", "demo", "--rotate") == 0
    assert capsys.readouterr().out == "demo: token,pr-token\n"


def test_main_reports_a_failed_repository_and_goes_on(world, registry, capsys):
    world.fail = "gh repo view phungmanhcuong/demo"
    assert run_main(world, registry) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("other: project,")
    assert out[1] == "demo: FAILED gh repo view phungmanhcuong/demo: boom: gh repo view phungmanhcuong/demo"


def test_main_refuses_an_unpushed_commit(world, registry):
    world.remote_branches = ""
    assert run_main(world, registry) == f"sonar-ci {SHA[:7]} is not pushed: callers would point at a missing commit"
    assert not world.ran("gh ")


def test_main_needs_the_admin_token_and_a_registry(world, registry, monkeypatch, capsys):
    assert run_main(world) == 2
    assert "registry" in capsys.readouterr().err
    monkeypatch.delenv("SONAR_ADMIN_TOKEN")
    assert run_main(world, registry) == "SONAR_ADMIN_TOKEN is not set"
    assert world.commands == []
