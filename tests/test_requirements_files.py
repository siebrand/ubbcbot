"""The requirements files: two, pinned, consistent, and every doc, script and workflow that names one names a real file.

src/requirements.txt is what the Lambdas run with (sam build reads it from CodeUri src/), tests/requirements.txt adds
the development tools. Both pin boto3 and botocore, so those pins must match or installing the two together fails.
"""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKIPPED_DIRECTORIES = {
    "test_env",
    "setup_venv",
    "venv",
    ".git",
    ".idea",
    ".aws-sam",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
TEXT_SUFFIXES = {".md", ".sh", ".yml", ".yaml", ".toml", ".py", ".cfg", ".ini", ".txt"}
REQUIREMENTS = ["src/requirements.txt", "tests/requirements.txt"]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]+\])?==([^\s;#]+)")
REFERENCE = re.compile(r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]*requirements[\w.-]*\.txt)")


def _repository_files():
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [name for name in subdirectories if name not in SKIPPED_DIRECTORIES]
        for name in files:
            yield Path(directory) / name


def _pins(relative_path: str) -> dict[str, str]:
    pins = {}
    for line in (ROOT / relative_path).read_text().splitlines():
        match = PIN.match(line.strip())
        if match:
            pins[match.group(1).lower().replace("_", "-")] = match.group(2)
    return pins


class TestTheFiles:
    def test_there_are_two_requirements_files(self):
        found = sorted(
            str(path.relative_to(ROOT))
            for path in _repository_files()
            if re.fullmatch(r".*requirements.*\.txt", path.name)
        )

        assert found == REQUIREMENTS

    @pytest.mark.parametrize("path", REQUIREMENTS)
    def test_every_requirement_is_pinned_to_an_exact_version(self, path):
        for line in (ROOT / path).read_text().splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                assert PIN.match(stripped), f"{path}: '{stripped}' is not pinned with =="

    def test_the_pins_that_both_files_have_are_identical(self):
        source, tests = _pins("src/requirements.txt"), _pins("tests/requirements.txt")
        shared = source.keys() & tests.keys()

        assert {"boto3", "botocore"} <= shared
        assert {name: (source[name], tests[name]) for name in shared if source[name] != tests[name]} == {}


def _references() -> dict[str, set[str]]:
    """Every path to a requirements file that a doc, script or workflow mentions: {path: files that mention it}"""
    found: dict[str, set[str]] = {}
    for path in _repository_files():
        if path.suffix not in TEXT_SUFFIXES:
            continue
        for reference in REFERENCE.findall(path.read_text(errors="ignore")):
            found.setdefault(reference, set()).add(str(path.relative_to(ROOT)))
    return found


REFERENCES = _references()


class TestReferences:
    def test_the_scan_finds_the_references(self):
        assert len(REFERENCES) >= 2
        assert {"src/requirements.txt", "tests/requirements.txt"} <= set(REFERENCES)

    @pytest.mark.parametrize("reference", sorted(REFERENCES))
    def test_a_mentioned_requirements_file_exists(self, reference):
        assert (ROOT / reference).is_file(), f"{reference} is mentioned in {sorted(REFERENCES[reference])}"


def _pip_entries(dependabot: str) -> list[dict[str, list[str]]]:
    """The pip entries of dependabot.yml: per entry its directories (`directory:` or the `directories:` list) and
    the groups that apply to version updates."""
    entries = []
    for block in re.split(r"\n  - (?=package-ecosystem:)", dependabot):
        if not re.match(r'package-ecosystem:\s*"pip"', block):
            continue
        single = re.findall(r'^    directory:\s*"([^"]+)"', block, re.MULTILINE)
        listed = re.search(r"^    directories:\n((?:      - .+\n)+)", block, re.MULTILINE)
        directories = single + (re.findall(r'"([^"]+)"', listed.group(1)) if listed else [])
        groups = re.findall(r"^      ([\w-]+):\n        applies-to: version-updates", block, re.MULTILINE)
        entries.append({"directories": directories, "version_groups": groups})
    return entries


class TestDependabot:
    PIP = _pip_entries((ROOT / ".github" / "dependabot.yml").read_text())
    DIRECTORIES = [directory for entry in PIP for directory in entry["directories"]]

    def test_every_pip_directory_has_a_requirements_file(self):
        assert sorted(self.DIRECTORIES) == ["/src", "/tests"]
        for directory in self.DIRECTORIES:
            assert (ROOT / directory.lstrip("/") / "requirements.txt").is_file(), directory

    def test_every_requirements_file_is_watched(self):
        assert {"/" + path.rsplit("/", 1)[0] for path in REQUIREMENTS} == set(self.DIRECTORIES)

    def test_both_files_are_bumped_in_one_pull_request(self):
        """boto3 and botocore are pinned in both files: separate entries or groups bump them in one file per PR,
        and every such PR fails (identical pins above, and CI installs both files together)."""
        assert len(self.PIP) == 1
        assert len(self.PIP[0]["version_groups"]) == 1
