from __future__ import annotations

import argparse
import shutil
import sys
import time
import traceback
from pathlib import Path

from core import AITraderRuntime
from core.config_loader import load_config
from core.retention_janitor import RetentionJanitor


def ensure_env_file(project_root: Path) -> None:
    env_path = project_root / ".env"
    example_path = project_root / ".env.example"
    if not env_path.exists() and example_path.exists():
        shutil.copyfile(example_path, env_path)


def print_runtime_banner(runtime: AITraderRuntime) -> None:
    status = runtime.initialize_runtime_status()
    print(f"[AI Trader] project_root={runtime.project_root}")
    print(f"[AI Trader] MODEL={status.model_status}")
    print(f"[AI Trader] OKX={status.okx_status}")
    print(f"[AI Trader] OPENCLAW={status.openclaw_status}")
    if status.details.get("model", {}).get("error"):
        print(f"[AI Trader] model_error={status.details['model']['error']}")
    if status.details.get("okx", {}).get("root_cause"):
        print(f"[AI Trader] okx_root_cause={status.details['okx']['root_cause']}")
    if status.details.get("openclaw", {}).get("message"):
        print(f"[AI Trader] openclaw_message={status.details['openclaw']['message']}")


def main() -> int:
    project_root = Path(__file__).resolve().parent
    ensure_env_file(project_root)

    parser = argparse.ArgumentParser(description="AI trading system entrypoint")
    parser.add_argument("--once", action="store_true", help="Run a single session")
    args = parser.parse_args()

    config = load_config(project_root)
    RetentionJanitor(project_root, config.db_path).run(reason="startup", aggressive_logs=True)
    runtime = AITraderRuntime(project_root)
    interval = max(runtime.config.session_interval_seconds, 30)
    print_runtime_banner(runtime)

    try:
        if args.once:
            runtime.run_session()
            return 0
        while True:
            runtime.run_session()
            print(f"[AI Trader] sleeping {interval} seconds before next session")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("[AI Trader] interrupted")
        return 0
    except Exception as exc:
        print(f"[AI Trader] fatal_error={exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
