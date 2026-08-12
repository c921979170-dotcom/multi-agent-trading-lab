from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import requests

from core.config_loader import load_config

from .command_service import TelegramCommandService


@dataclass
class TelegramNotifier:
    token: str

    def send_message(self, chat_id: str, text: str) -> dict:
        response = requests.post(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=20,
        )
        response.raise_for_status()
        return response.json()


class TelegramBotRunner:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.config = load_config(project_root)
        self.command_service = TelegramCommandService(project_root)
        self.token = self.config.telegram_bot_token.strip()
        self.allowed_chat_ids = set(self.config.telegram_allowed_chat_ids)
        self.poll_interval_seconds = max(self.config.telegram_poll_interval_seconds, 3)
        self.offset = 0

    def poll_forever(self) -> None:
        if not self.token:
            raise RuntimeError("缺少 TELEGRAM_BOT_TOKEN，无法启动 Telegram 查询入口。")
        while True:
            updates = self._get_updates()
            for update in updates:
                self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
                self._handle_update(update)
            time.sleep(self.poll_interval_seconds)

    def _get_updates(self) -> list[dict]:
        response = requests.get(
            f"https://api.telegram.org/bot{self.token}/getUpdates",
            params={"timeout": 15, "offset": self.offset},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        return payload.get("result", [])

    def _handle_update(self, update: dict) -> None:
        message = update.get("message") or update.get("channel_post") or {}
        chat = message.get("chat", {})
        chat_id = str(chat.get("id", ""))
        text = str(message.get("text", "") or "")
        if not chat_id or not text:
            return
        if self.allowed_chat_ids and chat_id not in self.allowed_chat_ids:
            self._send_message(chat_id, "该 chat_id 不在白名单中，司令拒绝响应。")
            return
        reply = self.command_service.handle(text)
        self._send_message(chat_id, reply)

    def _send_message(self, chat_id: str, text: str) -> None:
        notifier = TelegramNotifier(self.token)
        notifier.send_message(chat_id, text)
