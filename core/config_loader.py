from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import yaml
from dotenv import dotenv_values


@dataclass
class AppConfig:
    project_root: Path
    project_name: str
    trader_mode: str
    okx_demo_api_key: str
    okx_demo_api_secret: str
    okx_demo_passphrase: str
    okx_demo_flag: str
    local_model_name: str
    local_model_base_url: str
    local_model_api_key: str
    model_provider: str
    model_timeout_seconds: int
    default_symbols: List[str]
    default_timeframes: List[str]
    session_interval_seconds: int
    db_path: Path
    log_level: str
    max_watchlist_size: int
    max_open_positions: int
    enable_auto_reports: bool
    enable_openclaw_bootstrap: bool
    enable_paper_action_test: bool
    paper_action_test_size: str
    openclaw_mode: str
    openclaw_wsl_distro: str
    openclaw_wsl_command: str
    openclaw_wsl_path: str
    telegram_bot_token: str
    telegram_allowed_chat_ids: List[str]
    telegram_report_chat_id: str
    telegram_poll_interval_seconds: int
    default_agent_id: str
    agent_aliases: Dict[str, List[str]]
    legacy_agents: List[Dict[str, Any]]
    agents_config: Dict[str, Any]
    tools_config: Dict[str, Any]
    trading_config: Dict[str, Any]
    model_config: Dict[str, Any]

    @property
    def okx_private_ready(self) -> bool:
        return bool(
            self.okx_demo_api_key.strip()
            and self.okx_demo_api_secret.strip()
            and self.okx_demo_passphrase.strip()
        )

    @property
    def local_model_ready(self) -> bool:
        return bool(self.local_model_base_url.strip())


def _load_yaml(path: Path) -> Dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _to_bool(value: str, default: bool = False) -> bool:
    if not value:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def load_config(project_root: Path) -> AppConfig:
    env_values = {
        key: str(value)
        for key, value in dotenv_values(project_root / ".env").items()
        if value is not None
    }

    def env_get(name: str, default: str = "") -> str:
        return env_values.get(name, default)

    agents_config = _load_yaml(project_root / "config" / "agents.yaml")
    tools_config = _load_yaml(project_root / "config" / "tools.yaml")
    trading_config = _load_yaml(project_root / "config" / "trading.yaml")
    model_config = _load_yaml(project_root / "config" / "model.yaml")

    default_model = model_config.get("default_model", {})
    provider_name = env_get("MODEL_PROVIDER", str(default_model.get("provider", "ollama_native"))).strip() or "ollama_native"
    provider_cfg = (model_config.get("providers", {}) or {}).get(provider_name, {}) or {}
    model_name = env_get("LOCAL_MODEL_NAME", str(default_model.get("model_name", "gpt-oss-20b"))).strip() or "gpt-oss-20b"
    timeout_seconds = int(env_get("MODEL_TIMEOUT_SECONDS", str(default_model.get("timeout_seconds", 20))))
    base_url = env_get("LOCAL_MODEL_BASE_URL", str(provider_cfg.get("default_base_url", "http://127.0.0.1:11434"))).strip()

    return AppConfig(
        project_root=project_root,
        project_name=env_get("PROJECT_NAME", "AI交易系统"),
        trader_mode=env_get("TRADER_MODE", "demo"),
        okx_demo_api_key=env_get("OKX_DEMO_API_KEY", ""),
        okx_demo_api_secret=env_get("OKX_DEMO_API_SECRET", ""),
        okx_demo_passphrase=env_get("OKX_DEMO_PASSPHRASE", ""),
        okx_demo_flag=env_get("OKX_DEMO_FLAG", "1"),
        local_model_name=model_name,
        local_model_base_url=base_url,
        local_model_api_key=env_get("LOCAL_MODEL_API_KEY", ""),
        model_provider=provider_name,
        model_timeout_seconds=timeout_seconds,
        default_symbols=[item.strip() for item in env_get("DEFAULT_SYMBOLS", "BTC,ETH,SOL,AAVE").split(",") if item.strip()],
        default_timeframes=[item.strip() for item in env_get("DEFAULT_TIMEFRAMES", "15m,1h,4h").split(",") if item.strip()],
        session_interval_seconds=int(env_get("SESSION_INTERVAL_SECONDS", "900")),
        db_path=project_root / env_get("DB_PATH", "./db/ai_trader.db").replace("./", ""),
        log_level=env_get("LOG_LEVEL", "INFO"),
        max_watchlist_size=int(env_get("MAX_WATCHLIST_SIZE", str(trading_config.get("max_watchlist_size", 2)))),
        max_open_positions=int(env_get("MAX_OPEN_POSITIONS", str(trading_config.get("max_open_positions", 2)))),
        enable_auto_reports=_to_bool(env_get("ENABLE_AUTO_REPORTS", "true"), True),
        enable_openclaw_bootstrap=_to_bool(env_get("ENABLE_OPENCLAW_BOOTSTRAP", "true"), True),
        enable_paper_action_test=_to_bool(env_get("ENABLE_PAPER_ACTION_TEST", "false"), False),
        paper_action_test_size=env_get("PAPER_ACTION_TEST_SIZE", "1"),
        openclaw_mode=env_get("OPENCLAW_MODE", "wsl").strip().lower() or "wsl",
        openclaw_wsl_distro=env_get("OPENCLAW_WSL_DISTRO", "Ubuntu"),
        openclaw_wsl_command=env_get("OPENCLAW_WSL_COMMAND", "openclaw"),
        openclaw_wsl_path=env_get("OPENCLAW_WSL_PATH", ""),
        telegram_bot_token=env_get("TELEGRAM_BOT_TOKEN", ""),
        telegram_allowed_chat_ids=[item.strip() for item in env_get("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if item.strip()],
        telegram_report_chat_id=env_get("TELEGRAM_REPORT_CHAT_ID", ""),
        telegram_poll_interval_seconds=int(env_get("TELEGRAM_POLL_INTERVAL_SECONDS", "5")),
        default_agent_id=str(agents_config.get("default_agent", "commander")),
        agent_aliases={
            str(agent_name): [str(alias) for alias in aliases]
            for agent_name, aliases in (agents_config.get("agent_aliases") or {}).items()
        },
        legacy_agents=[dict(item) for item in agents_config.get("legacy_agents", []) if isinstance(item, dict)],
        agents_config=agents_config,
        tools_config=tools_config,
        trading_config=trading_config,
        model_config=model_config,
    )
