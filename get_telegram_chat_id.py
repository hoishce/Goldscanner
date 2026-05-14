import os

import requests
import yaml


def load_token() -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return token

    try:
        with open("config.yaml", "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except FileNotFoundError:
        cfg = {}

    return str((cfg.get("notification") or {}).get("telegram_token", "")).strip()


BOT_TOKEN = load_token()

if not BOT_TOKEN:
    raise SystemExit("请先设置 TELEGRAM_BOT_TOKEN，或在 config.yaml 中配置 telegram_token。")

url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"

response = requests.get(url, timeout=10)
print(response.status_code)
print(response.text)
