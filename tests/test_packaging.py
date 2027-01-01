import re
from pathlib import Path

from autoshop import api

ROOT = Path(__file__).parent.parent


def first(pattern, path):
    return re.search(pattern, (ROOT / path).read_text(), re.M).group(1)


def test_versions_agree():
    assert first(r'^version = "(.+)"', "pyproject.toml") == api.VERSION
    assert first(r'^version: "(.+)"', "addon/config.yaml") == api.VERSION
    assert f"## {api.VERSION}" in (ROOT / "addon/CHANGELOG.md").read_text()


def test_addon_matches_the_design():
    cfg = (ROOT / "addon/config.yaml").read_text()
    assert "aarch64" in cfg and "8100/tcp" in cfg and "backup: cold" in cfg
    assert re.search(r"^  claude_key: password$", cfg, re.M)  # never shown in clear
    assert "map:" not in cfg  # stage 1 needs no access to Home Assistant's files


def test_run_script_keeps_the_key_out_of_logs():
    run = (ROOT / "addon/run.sh").read_text()
    assert "bashio::config 'claude_key'" in run
    assert not re.search(r"log\.\w+.*CLAUDE_KEY", run)
    assert "bashio::config 'integration_key'" in run
    assert not re.search(r"log\.\w+.*INTEGRATION_KEY", run)
