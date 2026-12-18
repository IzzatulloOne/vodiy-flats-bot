"""Настройки бота из переменных окружения (.env)."""
import os
from pathlib import Path

# Простое чтение .env без сторонних зависимостей.
_env = Path(__file__).parent / ".env"
if _env.exists():
    for line in _env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# id менеджеров через запятую — им доступна команда /leads.
# Пусто = /leads доступна всем (удобно для демо).
_admins = os.environ.get("ADMIN_IDS", "").replace(" ", "")
ADMIN_IDS = {int(x) for x in _admins.split(",") if x} if _admins else set()


def is_admin(user_id: int) -> bool:
    return not ADMIN_IDS or user_id in ADMIN_IDS
