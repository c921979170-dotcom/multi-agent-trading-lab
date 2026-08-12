from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from tools.openclaw_client import OpenClawClient

from .config_loader import AppConfig
from .logging_utils import write_json
from .schemas import AgentSkillRecord, to_primitive


class SkillInventoryService:
    def __init__(self, project_root: Path, config: AppConfig, openclaw_client: OpenClawClient):
        self.project_root = project_root
        self.config = config
        self.openclaw_client = openclaw_client
        self.map_path = project_root / "config" / "agent_skill_map.yaml"

    def load_blueprint(self) -> dict[str, Any]:
        return yaml.safe_load(self.map_path.read_text(encoding="utf-8")) or {}

    def refresh(self, *, include_discovery: bool = True, force: bool = False) -> list[AgentSkillRecord]:
        cached = None if force else self._load_cached_records()
        if cached is not None:
            return cached

        blueprint = self.load_blueprint()
        policy = blueprint.get("skill_policy", {})
        whitelist = set(policy.get("whitelist", []))
        blocked_recommendations = {
            str(item.get("name")): str(item.get("reason", ""))
            for item in policy.get("blocked_recommendations", [])
            if isinstance(item, dict) and item.get("name")
        }

        installed_payload = self.openclaw_client.list_skills(eligible_only=False, verbose=True)
        installed_skills = installed_payload.get("skills", []) if installed_payload.get("ok") else []
        installed_map = {str(item.get("name")): item for item in installed_skills if item.get("name")}
        workspace_payload = self.openclaw_client.list_workspace_skills()
        if workspace_payload.get("ok"):
            for name in workspace_payload.get("skills", []):
                if name not in installed_map:
                    installed_map[str(name)] = {
                        "name": str(name),
                        "title": str(name),
                        "description": "Workspace-local installed skill discovered under ~/.openclaw/workspace/skills.",
                        "source": "workspace-local",
                    }
        check_payload = self.openclaw_client.check_skills()
        eligibility_map = self._build_eligibility_map(check_payload)

        records: list[AgentSkillRecord] = []
        for agent_name, agent_blueprint in (blueprint.get("agents") or {}).items():
            required_skills = [str(item) for item in agent_blueprint.get("required_skills", [])]
            optional_skills = [str(item) for item in agent_blueprint.get("optional_skills", [])]
            discovered = self._discover_skills(agent_blueprint, required_skills, optional_skills, include_discovery, installed_map, blocked_recommendations, eligibility_map)
            installed = [
                self._descriptor(name, installed_map.get(name), eligibility_map.get(name), source_hint="installed")
                for name in [*required_skills, *optional_skills]
                if name in installed_map
            ]
            tested = [self._test_descriptor(name, installed_map, eligibility_map) for name in [*required_skills, *optional_skills] if name in installed_map]
            active_bound = self._bind_skills(required_skills, optional_skills, whitelist, installed_map, eligibility_map)
            missing_capabilities = self._compute_missing_capabilities(agent_blueprint, active_bound)
            blocked_skills = [
                {"name": name, "reason": blocked_recommendations[name]}
                for name in [*required_skills, *optional_skills]
                if name in blocked_recommendations
            ]
            notes = self._notes_for_agent(required_skills, optional_skills, active_bound, eligibility_map)
            records.append(
                AgentSkillRecord(
                    agent_name=str(agent_name),
                    display_name=self._display_name(str(agent_name)),
                    frequency_tier=str(agent_blueprint.get("frequency_tier", "")),
                    responsibility=str(agent_blueprint.get("responsibility", "")),
                    required_capabilities=[str(item) for item in agent_blueprint.get("required_capabilities", [])],
                    discovered_skills=discovered,
                    installed_skills=installed,
                    tested_skills=tested,
                    active_bound_skills=active_bound,
                    missing_capabilities=missing_capabilities,
                    notes=notes,
                    required_skills=required_skills,
                    optional_skills=optional_skills,
                    blocked_skills=blocked_skills,
                )
            )
        return records

    def build_inventory_report(self, records: list[AgentSkillRecord]) -> dict[str, Any]:
        blueprint = self.load_blueprint()
        installed_payload = self.openclaw_client.list_skills(eligible_only=False, verbose=True)
        installed_skills = installed_payload.get("skills", []) if installed_payload.get("ok") else []
        check_payload = self.openclaw_client.check_skills()
        eligibility_map = self._build_eligibility_map(check_payload)
        global_installed = [
            self._descriptor(str(item.get("name")), item, eligibility_map.get(str(item.get("name"))), source_hint="global")
            for item in installed_skills
            if item.get("name")
        ]
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "openclaw_status": self.openclaw_client.probe().status,
            "global_installed_skills": global_installed,
            "global_skill_check_summary": check_payload.get("summary", {}),
            "agent_bindings": [
                {
                    "agent_name": record.agent_name,
                    "display_name": record.display_name,
                    "frequency_tier": record.frequency_tier,
                    "responsibility": record.responsibility,
                    "required_capabilities": record.required_capabilities,
                    "required_skills": record.required_skills,
                    "optional_skills": record.optional_skills,
                    "active_bound_skills": [item.get("name") for item in record.active_bound_skills if item.get("name")],
                    "missing_capabilities": record.missing_capabilities,
                    "blocked_skills": record.blocked_skills,
                }
                for record in records
            ],
            "native_tool_capabilities": blueprint.get("skill_policy", {}).get("native_tool_capabilities", []),
            "global_guard_skills": blueprint.get("skill_policy", {}).get("global_guard_skills", []),
        }
        return report

    def write_inventory_reports(self, report: dict[str, Any]) -> None:
        write_json(self.project_root / "reports" / "skill_inventory_full.json", report)
        write_json(self.project_root / "memory" / "state" / "latest_skill_inventory_full.json", report)
        lines = [
            "技能盘点摘要",
            f"OpenClaw 状态：{report.get('openclaw_status', 'UNKNOWN')}",
            f"全局已安装技能数：{len(report.get('global_installed_skills', []))}",
            "岗位绑定：",
        ]
        for item in report.get("agent_bindings", []):
            lines.append(
                f"- {item['display_name']}：必需={', '.join(item.get('required_skills', [])) or '无'}；可选={', '.join(item.get('optional_skills', [])) or '无'}；已绑定={', '.join(item.get('active_bound_skills', [])) or '无'}；缺口={', '.join(item.get('missing_capabilities', [])) or '无'}"
            )
        (self.project_root / "reports" / "skill_inventory_summary.txt").write_text("\n".join(lines), encoding="utf-8")
        write_json(self.project_root / "reports" / "skill_migration_plan.json", {"note": "本轮以 5 岗 allowlist 绑定为主，不做额外技能迁移。"})
        (self.project_root / "reports" / "skill_migration_result.txt").write_text(
            "本轮未批量迁移额外技能，只按 5 岗 allowlist 重新绑定现有白名单技能。",
            encoding="utf-8",
        )

    def _build_eligibility_map(self, check_payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
        eligibility: dict[str, dict[str, Any]] = {}
        if not check_payload.get("ok"):
            return eligibility
        for name in check_payload.get("eligible", []):
            eligibility[str(name)] = {"eligible": True, "status": "eligible", "reason": ""}
        for item in check_payload.get("missingRequirements", []):
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            missing = item.get("missing", {})
            reason_parts = []
            for key in ("bins", "anyBins", "env", "config", "os"):
                values = [str(value) for value in missing.get(key, []) if str(value).strip()]
                if values:
                    reason_parts.append(f"{key}={','.join(values)}")
            eligibility[name] = {"eligible": False, "status": "missing_requirements", "reason": "; ".join(reason_parts) or "missing requirements"}
        for name in check_payload.get("blocked", []):
            eligibility[str(name)] = {"eligible": False, "status": "blocked", "reason": "blocked"}
        for name in check_payload.get("disabled", []):
            eligibility[str(name)] = {"eligible": False, "status": "disabled", "reason": "disabled"}
        return eligibility

    def _discover_skills(
        self,
        agent_blueprint: dict[str, Any],
        required_skills: list[str],
        optional_skills: list[str],
        include_discovery: bool,
        installed_map: dict[str, dict[str, Any]],
        blocked_recommendations: dict[str, str],
        eligibility_map: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        discovered = []
        queries = []
        if include_discovery:
            queries = list({*(required_skills + optional_skills), *agent_blueprint.get("required_capabilities", [])})
        for name in [*required_skills, *optional_skills]:
            descriptor = self._descriptor(name, installed_map.get(name), eligibility_map.get(name), source_hint="preferred")
            if name in blocked_recommendations:
                descriptor["recommendation"] = "blocked"
                descriptor["reason"] = blocked_recommendations[name]
            else:
                descriptor["recommendation"] = "preferred"
            discovered.append(descriptor)
        for query in queries[:6]:
            search_payload = self.openclaw_client.search_skills(str(query), limit=3)
            for item in search_payload.get("results", []):
                name = str(item.get("name", "")).strip()
                if not name or any(existing.get("name") == name for existing in discovered):
                    continue
                descriptor = self._descriptor(name, installed_map.get(name), eligibility_map.get(name), source_hint="search")
                descriptor["recommendation"] = "blocked" if name in blocked_recommendations else "candidate"
                if name in blocked_recommendations:
                    descriptor["reason"] = blocked_recommendations[name]
                discovered.append(descriptor)
        return discovered

    def _descriptor(
        self,
        name: str,
        payload: dict[str, Any] | None,
        eligibility_payload: dict[str, Any] | None,
        *,
        source_hint: str,
    ) -> dict[str, Any]:
        payload = payload or {"name": name}
        eligibility_payload = eligibility_payload or {}
        return {
            "name": name,
            "title": payload.get("title") or payload.get("name", name),
            "summary": payload.get("description", ""),
            "source": payload.get("source", source_hint),
            "eligible": bool(eligibility_payload.get("eligible", payload.get("eligible", True))),
            "check_status": str(eligibility_payload.get("status", "")),
            "check_reason": str(eligibility_payload.get("reason", "")),
        }

    def _test_descriptor(self, name: str, installed_map: dict[str, dict[str, Any]], eligibility_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
        eligibility = eligibility_map.get(name, {})
        if eligibility and not eligibility.get("eligible", True):
            return {"name": name, "status": "failed", "details": {"reason": eligibility.get("reason", "")}}
        if name == "telegram" and not self.config.telegram_bot_token.strip():
            return {"name": name, "status": "ready_no_token_test", "details": {"reason": "真实 Telegram token 未配置，但技能本身可用。"}}
        return {"name": name, "status": "passed", "details": {"source": installed_map.get(name, {}).get("source", "openclaw")}}

    def _bind_skills(
        self,
        required_skills: list[str],
        optional_skills: list[str],
        whitelist: set[str],
        installed_map: dict[str, dict[str, Any]],
        eligibility_map: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        active = []
        for name in [*required_skills, *optional_skills]:
            if whitelist and name not in whitelist:
                continue
            if name not in installed_map:
                continue
            eligibility = eligibility_map.get(name, {})
            if eligibility and not eligibility.get("eligible", True):
                continue
            if name == "telegram" and not self.config.telegram_bot_token.strip():
                continue
            active.append({"name": name, "summary": installed_map[name].get("description", ""), "test_status": "passed"})
        return active

    def _compute_missing_capabilities(self, agent_blueprint: dict[str, Any], active_bound: list[dict[str, Any]]) -> list[str]:
        active_names = {item.get("name") for item in active_bound if item.get("name")}
        native = {str(item) for item in agent_blueprint.get("native_capabilities", [])}
        missing = []
        for capability in agent_blueprint.get("required_capabilities", []):
            cap_name = str(capability)
            if cap_name in native:
                continue
            candidate_skills = set((agent_blueprint.get("capability_bindings") or {}).get(cap_name, []))
            if candidate_skills.intersection(active_names):
                continue
            missing.append(cap_name)
        return missing

    def _notes_for_agent(
        self,
        required_skills: list[str],
        optional_skills: list[str],
        active_bound: list[dict[str, Any]],
        eligibility_map: dict[str, dict[str, Any]],
    ) -> list[str]:
        notes = [f"已绑定 {len(active_bound)} 个 skill。"]
        unavailable_optional = [
            name
            for name in optional_skills
            if name in eligibility_map and not eligibility_map[name].get("eligible", True)
        ]
        unavailable_required = [
            name
            for name in required_skills
            if name in eligibility_map and not eligibility_map[name].get("eligible", True)
        ]
        if unavailable_required:
            notes.append(f"必需技能当前不可用：{', '.join(unavailable_required)}")
        if unavailable_optional:
            notes.append(f"可选技能当前不可用：{', '.join(unavailable_optional)}")
        return notes

    def _display_name(self, agent_name: str) -> str:
        for item in self.config.agents_config.get("agents", []):
            if str(item.get("id")) == agent_name:
                return str(item.get("display_name", agent_name))
        return agent_name

    def _load_cached_records(self) -> list[AgentSkillRecord] | None:
        cache_path = self.project_root / "reports" / "agent_skill_inventory.json"
        if not cache_path.exists():
            return None
        refresh_hours = int((self.load_blueprint().get("skill_policy") or {}).get("refresh_hours", 6))
        modified_at = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=timezone.utc)
        if datetime.now(timezone.utc) - modified_at > timedelta(hours=refresh_hours):
            return None
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        expected_agents = set((self.load_blueprint().get("agents") or {}).keys())
        cached_agents = {str(item.get("agent_name", "")) for item in payload if isinstance(item, dict)}
        if expected_agents and cached_agents != expected_agents:
            return None
        return [
            AgentSkillRecord(
                agent_name=str(item.get("agent_name", "")),
                display_name=str(item.get("display_name", "")),
                frequency_tier=str(item.get("frequency_tier", "")),
                responsibility=str(item.get("responsibility", "")),
                required_capabilities=[str(value) for value in item.get("required_capabilities", [])],
                discovered_skills=list(item.get("discovered_skills", [])),
                installed_skills=list(item.get("installed_skills", [])),
                tested_skills=list(item.get("tested_skills", [])),
                active_bound_skills=list(item.get("active_bound_skills", [])),
                missing_capabilities=[str(value) for value in item.get("missing_capabilities", [])],
                notes=[str(value) for value in item.get("notes", [])],
                required_skills=[str(value) for value in item.get("required_skills", [])],
                optional_skills=[str(value) for value in item.get("optional_skills", [])],
                blocked_skills=list(item.get("blocked_skills", [])),
            )
            for item in payload
        ]
