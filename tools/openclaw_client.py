from __future__ import annotations

import json
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from core.config_loader import AppConfig
from core.schemas import OpenClawDiagnostic


@dataclass
class OpenClawCallResult:
    ok: bool
    status: str
    content: Dict[str, Any]
    error: str = ""


class OpenClawClient:
    DIAG_PREFIX = "__OC_DIAG__"

    def __init__(self, config: Optional[AppConfig] = None, executable: str | None = None):
        self.config = config
        self.mode = (config.openclaw_mode if config else "direct").strip().lower() if config else "direct"
        self.direct_executable = executable or "openclaw"
        self.wsl_distro = config.openclaw_wsl_distro if config else "Ubuntu"
        self.wsl_command = config.openclaw_wsl_command if config else "openclaw"
        self.wsl_path = config.openclaw_wsl_path.strip() if config and config.openclaw_wsl_path else ""
        self.primary_agent = (getattr(config, "default_agent_id", "commander") if config else "commander").strip() or "commander"
        alias_map = getattr(config, "agent_aliases", None) if config else None
        self.agent_aliases = dict(alias_map) if alias_map else {"commander": ["boss"]}

    def _run_direct(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        executable = shutil.which(self.direct_executable)
        if not executable:
            raise FileNotFoundError("OpenClaw CLI not found in Windows PATH.")
        return subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
        )

    def _run_wsl(self, shell_command: str, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["wsl", "-d", self.wsl_distro, "bash", "-lc", shell_command],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
            env=env,
        )

    def _parse_agents(self, stdout: str) -> list[str]:
        try:
            data = json.loads(stdout) if stdout.strip() else []
        except Exception:
            return []
        return [str(item.get("id") or item.get("agent") or item) for item in data]

    def _wsl_executable_expr(self) -> str:
        if self.wsl_path:
            if self.wsl_path.startswith("~/"):
                return f'"$HOME/{self.wsl_path[2:]}"'
            return f'"{self.wsl_path}"'
        return self.wsl_command

    def _wsl_nvm_prelude(self) -> str:
        return "\n".join(
            [
                'export NVM_DIR="$HOME/.nvm"',
                'if [ -s "$HOME/.nvm/nvm.sh" ]; then',
                '  . "$HOME/.nvm/nvm.sh"',
                f'  echo "{self.DIAG_PREFIX}nvm_loaded=1"',
                "else",
                f'  echo "{self.DIAG_PREFIX}nvm_loaded=0"',
                "fi",
                f'command -v nvm >/dev/null 2>&1 && echo "{self.DIAG_PREFIX}nvm_command_available=1" || echo "{self.DIAG_PREFIX}nvm_command_available=0"',
                "if command -v nvm >/dev/null 2>&1; then",
                f'  nvm use 22 >/dev/null && echo "{self.DIAG_PREFIX}nvm_use_22_ok=1" || echo "{self.DIAG_PREFIX}nvm_use_22_ok=0"',
                "else",
                f'  echo "{self.DIAG_PREFIX}nvm_use_22_ok=0"',
                "fi",
                'NODE22_BIN="$(find "$HOME/.nvm/versions/node" -maxdepth 2 -type f -path "*/bin/node" 2>/dev/null | grep "/v22\\." | sort -V | tail -n 1 | xargs -r dirname)"',
                'if [ -n "$NODE22_BIN" ]; then export PATH="$NODE22_BIN:$PATH"; hash -r; fi',
                f'echo "{self.DIAG_PREFIX}node_version=$(node -v 2>/dev/null || true)"',
                f'echo "{self.DIAG_PREFIX}node_path=$(which node 2>/dev/null || true)"',
            ]
        )

    def _run_wsl_openclaw(self, command: str, env: Optional[Dict[str, str]] = None) -> tuple[subprocess.CompletedProcess[str], Dict[str, Any], str]:
        executable_expr = self._wsl_executable_expr()
        script = "\n".join(
            [
                self._wsl_nvm_prelude(),
                f'test -x {executable_expr} && echo "{self.DIAG_PREFIX}openclaw_path_exists=1" || echo "{self.DIAG_PREFIX}openclaw_path_exists=0"',
                command,
            ]
        )
        result = self._run_wsl(script, env=env)
        details, cleaned_stdout = self._extract_diag(result.stdout)
        return result, details, cleaned_stdout

    def _run_wsl_shell(self, command: str, env: Optional[Dict[str, str]] = None) -> tuple[subprocess.CompletedProcess[str], Dict[str, Any], str]:
        script = "\n".join(
            [
                self._wsl_nvm_prelude(),
                command,
            ]
        )
        result = self._run_wsl(script, env=env)
        details, cleaned_stdout = self._extract_diag(result.stdout)
        return result, details, cleaned_stdout

    def _extract_diag(self, stdout: str) -> tuple[Dict[str, Any], str]:
        details: Dict[str, Any] = {}
        cleaned_lines: list[str] = []
        for raw_line in stdout.splitlines():
            line = raw_line.strip()
            if line.startswith(self.DIAG_PREFIX):
                key, _, value = line[len(self.DIAG_PREFIX):].partition("=")
                details[key] = value
            else:
                cleaned_lines.append(raw_line)
        for key in ("nvm_loaded", "nvm_command_available", "nvm_use_22_ok", "openclaw_path_exists"):
            details[key] = str(details.get(key, "0")) == "1"
        details["node_version"] = str(details.get("node_version", ""))
        details["node_path"] = str(details.get("node_path", ""))
        return details, "\n".join(cleaned_lines).strip()

    def _extract_first_json_object(self, text: str) -> str:
        start = text.find("{")
        if start < 0:
            return text
        depth = 0
        in_string = False
        escape = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[start : index + 1]
        return text

    def _probe_wsl(self) -> OpenClawDiagnostic:
        details: Dict[str, Any] = {
            "mode": "wsl",
            "wsl_distro": self.wsl_distro,
            "wsl_path_configured": bool(self.wsl_path),
            "wsl_path": self.wsl_path or "",
            "distro_exists": False,
            "path_exists": False,
            "path_invocation_ok": False,
            "nvm_loaded": False,
            "nvm_command_available": False,
            "nvm_use_22_ok": False,
            "node_version": "",
            "node_path": "",
            "stderr": "",
        }

        try:
            distro_result = self._run_wsl("printf DISTRO_OK")
        except FileNotFoundError:
            details["stderr"] = "wsl command is not available on the Windows host."
            return OpenClawDiagnostic(
                status="OPENCLAW_DISABLED",
                installed=False,
                message="WSL is not available on the Windows host.",
                details=details,
            )
        except Exception as exc:
            details["stderr"] = str(exc)
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=False,
                message=f"WSL probe failed before distro check: {exc}",
                details=details,
            )

        if distro_result.returncode != 0:
            details["stderr"] = distro_result.stderr.strip() or distro_result.stdout.strip()
            return OpenClawDiagnostic(
                status="OPENCLAW_DISABLED",
                installed=False,
                message=f"WSL distro '{self.wsl_distro}' is not available: {details['stderr']}",
                details=details,
            )

        details["distro_exists"] = True

        help_result, diag_details, help_stdout = self._run_wsl_openclaw(f"{self._wsl_executable_expr()} --help")
        details.update(diag_details)
        details["path_exists"] = bool(diag_details.get("openclaw_path_exists", False))
        details["path_invocation_ok"] = help_result.returncode == 0

        if not details["path_exists"]:
            details["stderr"] = help_result.stderr.strip() or f"Configured OPENCLAW_WSL_PATH is not executable: {self.wsl_path or self.wsl_command}"
            return OpenClawDiagnostic(
                status="OPENCLAW_DISABLED",
                installed=False,
                message=f"Configured OpenClaw path was not found or not executable in WSL: {self.wsl_path or self.wsl_command}",
                details=details,
            )

        if not details["nvm_loaded"]:
            details["stderr"] = 'Expected nvm loader at "$HOME/.nvm/nvm.sh" but it was not loaded.'
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message='WSL nvm environment was not loaded. The process cannot rely on the interactive shell; expected "$HOME/.nvm/nvm.sh".',
                details=details,
            )

        if not details["nvm_command_available"]:
            details["stderr"] = "nvm command was not available after sourcing $HOME/.nvm/nvm.sh."
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message="WSL nvm environment loaded, but the nvm command is still unavailable.",
                details=details,
            )

        if not details["nvm_use_22_ok"]:
            details["stderr"] = help_result.stderr.strip() or help_stdout or "nvm use 22 failed."
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message="WSL nvm loaded, but switching to Node 22 failed.",
                details=details,
            )

        if help_result.returncode != 0:
            details["stderr"] = help_result.stderr.strip() or help_stdout
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message=f"OpenClaw executable was found in WSL but failed to start: {details['stderr']}",
                details=details,
            )

        agents_result, _, agents_stdout = self._run_wsl_openclaw(f"{self._wsl_executable_expr()} agents list --json")
        agents = self._parse_agents(agents_stdout) if agents_result.returncode == 0 else []
        if agents_result.returncode != 0:
            details["stderr"] = agents_result.stderr.strip() or agents_stdout
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message=f"OpenClaw started in WSL but listing agents failed: {details['stderr']}",
                agents=agents,
                details=details,
            )

        details["stderr"] = ""
        return OpenClawDiagnostic(
            status="OPENCLAW_READY",
            installed=True,
            message=f"OpenClaw is available through WSL distro '{self.wsl_distro}'.",
            agents=agents,
            details=details,
        )

    def probe(self) -> OpenClawDiagnostic:
        if self.mode == "wsl":
            return self._probe_wsl()

        executable = shutil.which(self.direct_executable)
        if not executable:
            return OpenClawDiagnostic(
                status="OPENCLAW_DISABLED",
                installed=False,
                message="OpenClaw CLI not found in Windows PATH.",
                details={"mode": "direct", "windows_path_checked": True},
            )
        try:
            result = self._run_direct(["agents", "list", "--json"])
        except Exception as exc:
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message=f"OpenClaw invocation failed on Windows: {exc}",
                details={"mode": "direct", "stderr": str(exc)},
            )

        if result.returncode != 0:
            return OpenClawDiagnostic(
                status="OPENCLAW_ERROR",
                installed=True,
                message=result.stderr.strip() or result.stdout.strip() or "OpenClaw returned non-zero exit code on Windows.",
                details={"mode": "direct", "stderr": result.stderr.strip() or result.stdout.strip()},
            )

        return OpenClawDiagnostic(
            status="OPENCLAW_READY",
            installed=True,
            message="OpenClaw CLI is available on Windows.",
            agents=self._parse_agents(result.stdout),
            details={"mode": "direct", "windows_path_checked": True},
        )

    def _resolve_agent_target(self, diagnosis: OpenClawDiagnostic) -> str:
        candidates = [self.primary_agent, *self.agent_aliases.get(self.primary_agent, [])]
        available = set(diagnosis.agents or [])
        for candidate in candidates:
            if candidate in available:
                return candidate
        return self.primary_agent

    def call_skill(self, skill_name: str, payload: Dict[str, Any]) -> OpenClawCallResult:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            detail_suffix = ""
            if diagnosis.details.get("stderr"):
                detail_suffix = f" | stderr: {diagnosis.details['stderr']}"
            return OpenClawCallResult(
                ok=False,
                status=diagnosis.status,
                content={},
                error=f"{diagnosis.message}{detail_suffix}",
            )

        instruction = json.dumps({"skill": skill_name, "payload": payload}, ensure_ascii=False)
        target_agent = self._resolve_agent_target(diagnosis)
        try:
            if self.mode == "wsl":
                message_text = f"Use the configured {skill_name} skill and respond in JSON only. Context: {instruction}"
                result, _, cleaned_stdout = self._run_wsl_openclaw(
                    f"{self._wsl_executable_expr()} agent --agent {shlex.quote(target_agent)} --message {shlex.quote(message_text)} --json",
                )
            else:
                result = self._run_direct(
                    [
                        "agent",
                        "--agent",
                        target_agent,
                        "--message",
                        f"Use the configured {skill_name} skill and respond in JSON only. Context: {instruction}",
                        "--json",
                    ]
                )
                cleaned_stdout = result.stdout.strip()
        except Exception as exc:
            return OpenClawCallResult(ok=False, status="OPENCLAW_ERROR", content={}, error=str(exc))

        if result.returncode != 0:
            return OpenClawCallResult(
                ok=False,
                status="OPENCLAW_ERROR",
                content={},
                error=result.stderr.strip() or cleaned_stdout or "OpenClaw skill call failed.",
            )

        try:
            content = json.loads(cleaned_stdout) if cleaned_stdout.strip() else {}
        except Exception:
            content = {"raw_text": cleaned_stdout.strip()}
        return OpenClawCallResult(ok=True, status="OPENCLAW_READY", content=content)

    def list_skills(self, *, eligible_only: bool = False, verbose: bool = True) -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "skills": [], "error": diagnosis.message}

        flags = ["--json"]
        if eligible_only:
            flags.append("--eligible")
        if verbose:
            flags.append("--verbose")

        if self.mode == "wsl":
            command = f"{self._wsl_executable_expr()} skills list {' '.join(flags)}"
            result, _, cleaned_stdout = self._run_wsl_openclaw(command)
        else:
            result = self._run_direct(["skills", "list", *flags])
            cleaned_stdout = result.stdout.strip()

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "skills": [],
                "error": result.stderr.strip() or cleaned_stdout or "Failed to list OpenClaw skills.",
            }
        try:
            payload = json.loads(self._extract_first_json_object(cleaned_stdout))
        except Exception as exc:
            return {"ok": False, "status": "OPENCLAW_ERROR", "skills": [], "error": f"Could not parse skills list JSON: {exc}"}
        return {"ok": True, "status": "OPENCLAW_READY", **payload}

    def check_skills(self) -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "summary": {}, "skills": [], "error": diagnosis.message}

        if self.mode == "wsl":
            command = f"{self._wsl_executable_expr()} skills check --json"
            result, _, cleaned_stdout = self._run_wsl_openclaw(command)
        else:
            result = self._run_direct(["skills", "check", "--json"])
            cleaned_stdout = result.stdout.strip()

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "summary": {},
                "skills": [],
                "error": result.stderr.strip() or cleaned_stdout or "Failed to check OpenClaw skills.",
            }
        try:
            payload = json.loads(self._extract_first_json_object(cleaned_stdout))
        except Exception as exc:
            return {"ok": False, "status": "OPENCLAW_ERROR", "summary": {}, "skills": [], "error": f"Could not parse skills check JSON: {exc}"}
        return {"ok": True, "status": "OPENCLAW_READY", **payload}

    def search_skills(self, query: str, *, limit: int = 10) -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "results": [], "error": diagnosis.message}

        if self.mode == "wsl":
            result, _, cleaned_stdout = self._run_wsl_shell(f"npx clawhub search {shlex.quote(query)}")
        else:
            result = subprocess.run(
                ["npx", "clawhub", "search", query],
                capture_output=True,
                text=True,
                check=False,
                encoding="utf-8",
            )
            cleaned_stdout = result.stdout.strip()

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "results": [],
                "error": result.stderr.strip() or cleaned_stdout or f"ClawHub search failed for query '{query}'.",
            }

        results: list[Dict[str, Any]] = []
        for raw_line in cleaned_stdout.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("- Searching"):
                continue
            name, _, remainder = line.partition("  ")
            title = remainder.rsplit("  (", 1)[0].strip() if "  (" in remainder else remainder.strip()
            score = ""
            if "  (" in remainder and remainder.endswith(")"):
                score = remainder.rsplit("  (", 1)[1][:-1]
            results.append({"name": name.strip(), "title": title, "score": score, "query": query})
            if len(results) >= limit:
                break
        return {"ok": True, "status": "OPENCLAW_READY", "results": results}

    def inspect_skill(self, skill_name: str) -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "skill": {}, "error": diagnosis.message}

        if self.mode == "wsl":
            result, _, cleaned_stdout = self._run_wsl_shell(f"npx clawhub inspect {shlex.quote(skill_name)}")
        else:
            result = subprocess.run(
                ["npx", "clawhub", "inspect", skill_name],
                capture_output=True,
                text=True,
                check=False,
                encoding="utf-8",
            )
            cleaned_stdout = result.stdout.strip()

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "skill": {"name": skill_name},
                "error": result.stderr.strip() or cleaned_stdout or f"ClawHub inspect failed for skill '{skill_name}'.",
            }

        details: Dict[str, Any] = {"name": skill_name}
        for raw_line in cleaned_stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if "  " in line and not line.startswith(("Summary:", "Owner:", "Created:", "Updated:", "Latest:", "License:", "Tags:")):
                name, _, title = line.partition("  ")
                details["name"] = name.strip()
                details["title"] = title.strip()
                continue
            key, _, value = line.partition(":")
            if _:
                details[key.strip().lower()] = value.strip()
        return {"ok": True, "status": "OPENCLAW_READY", "skill": details}

    def install_skill(self, skill_name: str, *, force: bool = False, version: str = "") -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "skill": skill_name, "error": diagnosis.message}

        list_payload = self.list_skills(eligible_only=False, verbose=True)
        managed_dir = str(list_payload.get("managedSkillsDir") or "~/.openclaw/skills")
        install_flags = ["install", skill_name]
        if force:
            install_flags.append("--force")
        if version.strip():
            install_flags.extend(["--version", version.strip()])
        install_command = " ".join(shlex.quote(flag) for flag in install_flags)

        if self.mode == "wsl":
            command = f"mkdir -p {shlex.quote(managed_dir)} && cd {shlex.quote(managed_dir)} && npx clawhub {install_command}"
            result, _, cleaned_stdout = self._run_wsl_shell(command)
        else:
            result = subprocess.run(
                ["npx", "clawhub", *install_flags],
                capture_output=True,
                text=True,
                check=False,
                encoding="utf-8",
            )
            cleaned_stdout = result.stdout.strip()

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "skill": skill_name,
                "error": result.stderr.strip() or cleaned_stdout or f"Failed to install skill '{skill_name}'.",
            }

        refreshed = self.check_skills()
        return {
            "ok": True,
            "status": "OPENCLAW_READY",
            "skill": skill_name,
            "message": cleaned_stdout or f"Installed {skill_name}.",
            "post_check": refreshed,
        }

    def list_workspace_skills(self) -> Dict[str, Any]:
        diagnosis = self.probe()
        if diagnosis.status != "OPENCLAW_READY":
            return {"ok": False, "status": diagnosis.status, "skills": [], "error": diagnosis.message}

        if self.mode == "wsl":
            result, _, cleaned_stdout = self._run_wsl_shell(
                'find "$HOME/.openclaw/workspace/skills" -mindepth 1 -maxdepth 1 -type d -printf "%f\\n" 2>/dev/null | sort'
            )
        else:
            workspace_dir = Path.home() / ".openclaw" / "workspace" / "skills"
            names = []
            if workspace_dir.exists():
                names = sorted(item.name for item in workspace_dir.iterdir() if item.is_dir())
            return {"ok": True, "status": "OPENCLAW_READY", "skills": names}

        if result.returncode != 0:
            return {
                "ok": False,
                "status": "OPENCLAW_ERROR",
                "skills": [],
                "error": result.stderr.strip() or cleaned_stdout or "Failed to list workspace skills.",
            }
        names = [line.strip() for line in cleaned_stdout.splitlines() if line.strip()]
        return {"ok": True, "status": "OPENCLAW_READY", "skills": names}
