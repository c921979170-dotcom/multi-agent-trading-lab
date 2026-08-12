from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from tools.openclaw_client import OpenClawClient
from tools.router import ToolRouter


def _cp(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def test_openclaw_probe_disabled_when_windows_cli_missing():
    with patch("tools.openclaw_client.shutil.which", return_value=None):
        client = OpenClawClient()
        diagnosis = client.probe()
    assert diagnosis.status == "OPENCLAW_DISABLED"
    assert diagnosis.installed is False


def test_openclaw_probe_ready_when_wsl_private_path_and_nvm_are_ok():
    config = SimpleNamespace(
        openclaw_mode="wsl",
        openclaw_wsl_distro="Ubuntu",
        openclaw_wsl_command="openclaw",
        openclaw_wsl_path="~/.openclaw/workspace/.openclaw/bin/openclaw",
        default_agent_id="commander",
        agent_aliases={"commander": ["boss"]},
    )
    with patch.object(OpenClawClient, "_run_wsl", side_effect=[
        _cp(0, "DISTRO_OK", ""),
        _cp(
            0,
            "__OC_DIAG__nvm_loaded=1\n"
            "__OC_DIAG__nvm_command_available=1\n"
            "__OC_DIAG__nvm_use_22_ok=1\n"
            "__OC_DIAG__node_version=v22.22.1\n"
            "__OC_DIAG__node_path=/home/tester/.nvm/versions/node/v22.22.1/bin/node\n"
            "__OC_DIAG__openclaw_path_exists=1\n"
            "usage: openclaw\n",
            "",
        ),
        _cp(0, '[{"id":"commander"}]', ""),
    ]):
        client = OpenClawClient(config)
        diagnosis = client.probe()
    assert diagnosis.status == "OPENCLAW_READY"
    assert diagnosis.installed is True
    assert diagnosis.details["distro_exists"] is True
    assert diagnosis.details["nvm_loaded"] is True
    assert diagnosis.details["nvm_use_22_ok"] is True
    assert diagnosis.details["path_exists"] is True
    assert diagnosis.details["path_invocation_ok"] is True
    assert diagnosis.agents == ["commander"]


def test_openclaw_probe_reports_nvm_failure_precisely():
    config = SimpleNamespace(
        openclaw_mode="wsl",
        openclaw_wsl_distro="Ubuntu",
        openclaw_wsl_command="openclaw",
        openclaw_wsl_path="~/.openclaw/workspace/.openclaw/bin/openclaw",
        default_agent_id="commander",
        agent_aliases={"commander": ["boss"]},
    )
    with patch.object(OpenClawClient, "_run_wsl", side_effect=[
        _cp(0, "DISTRO_OK", ""),
        _cp(
            1,
            "__OC_DIAG__nvm_loaded=0\n"
            "__OC_DIAG__nvm_command_available=0\n"
            "__OC_DIAG__nvm_use_22_ok=0\n"
            "__OC_DIAG__node_version=v18.19.1\n"
            "__OC_DIAG__node_path=/usr/bin/node\n"
            "__OC_DIAG__openclaw_path_exists=1\n",
            "bash: line 1: nvm: command not found",
        ),
    ]):
        client = OpenClawClient(config)
        diagnosis = client.probe()
    assert diagnosis.status == "OPENCLAW_ERROR"
    assert diagnosis.installed is True
    assert diagnosis.details["nvm_loaded"] is False
    assert diagnosis.details["nvm_use_22_ok"] is False
    assert "nvm environment was not loaded" in diagnosis.message


def test_router_returns_error_when_openclaw_is_not_ready():
    config = SimpleNamespace(
        openclaw_mode="wsl",
        openclaw_wsl_distro="Ubuntu",
        openclaw_wsl_command="openclaw",
        openclaw_wsl_path="~/.openclaw/workspace/.openclaw/bin/openclaw",
        default_agent_id="commander",
        agent_aliases={"commander": ["boss"]},
    )
    with patch.object(OpenClawClient, "_run_wsl", side_effect=[
        _cp(0, "DISTRO_OK", ""),
        _cp(
            1,
            "__OC_DIAG__nvm_loaded=0\n"
            "__OC_DIAG__nvm_command_available=0\n"
            "__OC_DIAG__nvm_use_22_ok=0\n"
            "__OC_DIAG__node_version=v18.19.1\n"
            "__OC_DIAG__node_path=/usr/bin/node\n"
            "__OC_DIAG__openclaw_path_exists=1\n",
            "bash: line 1: nvm: command not found",
        ),
    ]):
        router = ToolRouter(OpenClawClient(config))
        result = router.maybe_fetch_external_context("btc etf headline summary")
    assert result.used_skill is False
    assert result.status == "OPENCLAW_ERROR"
