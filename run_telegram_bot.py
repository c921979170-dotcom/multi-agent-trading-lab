from __future__ import annotations

from pathlib import Path

from telegram import TelegramBotRunner


def main() -> int:
    project_root = Path(__file__).resolve().parent
    runner = TelegramBotRunner(project_root)
    runner.poll_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
