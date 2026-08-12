from __future__ import annotations

from pathlib import Path

from core.config_loader import load_config
from core.query_service import QueryService
from core.session_store import SessionStore


class TelegramCommandService:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.config = load_config(project_root)
        self.store = SessionStore(project_root, self.config.db_path)
        self.query = QueryService(project_root, self.config, self.store)

    def handle(self, text: str) -> str:
        content = (text or "").strip()
        command = content.split()[0].lower() if content else ""
        if command == "/status":
            return self.query.format_status_text()
        if command == "/tasks":
            return self.query.format_tasks_text()
        if command == "/agents":
            return self.query.format_agents_text()
        if command == "/last_session":
            return self.query.format_last_session_text()
        if command == "/last_trade":
            return self.query.format_last_trade_text()
        if command == "/why_no_trade":
            return self.query.format_why_no_trade_text()
        if command == "/skills":
            return self.query.format_skills_text()
        if command.startswith("/"):
            return (
                f"{self.query.commander_display_name}可用命令：\n"
                "/status\n"
                "/tasks\n"
                "/agents\n"
                "/last_session\n"
                "/last_trade\n"
                "/why_no_trade\n"
                "/skills"
            )
        return self.query.format_natural_language_reply(content)
