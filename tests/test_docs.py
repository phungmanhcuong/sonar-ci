"""The documentation agrees with the files it describes."""
import pathlib
import re

import pytest

import onboard

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ["README.md", "CHANGELOG.md", "docs/onboarding.md", "docs/operations.md"]
LINK = re.compile(r"\]\(([^)\s]+)\)")
PIN = re.compile(r"^    uses: (\S+) # (\S+)$", re.M)


def workflow_inputs():
    """Name -> default of every input of the reusable workflow, as written in the YAML."""
    text = (ROOT / ".github/workflows/sonar-reusable.yml").read_text()
    block = text.split("    inputs:\n", 1)[1].split("    secrets:\n", 1)[0]
    inputs, name = {}, ""
    for line in block.splitlines():
        if line.startswith("        default: "):
            inputs[name] = line.split(": ", 1)[1].strip('"')
        elif not line.startswith("        "):
            name = line.strip().rstrip(":")
    return inputs


def documented_inputs():
    """Name -> default of every row of the "Workflow inputs" table."""
    section = (ROOT / "docs/onboarding.md").read_text().split("## Workflow inputs\n", 1)[1]
    rows = re.findall(r"^\| `([\w-]+)` \| (\S+) \|", section, re.M)
    return {name: "" if default == "empty" else default.strip("`") for name, default in rows}


def test_every_workflow_input_is_documented_with_its_default():
    inputs = workflow_inputs()
    assert len(inputs) == 13
    assert documented_inputs() == inputs


@pytest.mark.parametrize("doc", DOCS)
def test_relative_links_point_at_files_of_the_repository(doc):
    links = [link for link in LINK.findall((ROOT / doc).read_text()) if not link.startswith(("http", "#"))]
    missing = [link for link in links if not (ROOT / doc).parent.joinpath(link.split("#")[0]).exists()]
    assert not missing


def test_readme_shows_the_pin_this_repository_uses():
    own = PIN.search((ROOT / onboard.CALLER_PATH).read_text()).groups()
    assert PIN.search((ROOT / "README.md").read_text()).groups() == own
    clone = f"git clone --branch {own[1]} https://github.com/{onboard.OWNER}/sonar-ci.git"
    assert clone in (ROOT / "README.md").read_text()
    assert clone in (ROOT / "docs/onboarding.md").read_text()
