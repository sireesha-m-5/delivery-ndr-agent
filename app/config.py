import json, os, secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def flag(name, default="0"):
    return os.getenv(name, default).lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self):
        self.tms_base = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
        self.tms_key = os.getenv("TMS_API_KEY", "")
        self.db_path = os.getenv("DB_PATH", str(ROOT / "data" / "agent.db"))
        self.eval_hooks = flag("ENABLE_EVAL_HOOKS")
        # Lists chats for anyone, without login. For sandbox demos only: never with real customer data.
        self.public_demo = flag("PUBLIC_DEMO")
        self.console_token = os.getenv("CONSOLE_TOKEN") or secrets.token_urlsafe(12)
        self.console_token_generated = not os.getenv("CONSOLE_TOKEN")
        self.webhook_secret = os.getenv("WEBHOOK_SECRET", "")
        self.poll_seconds = int(os.getenv("POLL_SECONDS", "300"))  # the webhook drops events, so poll too; 0 = off
        self.start_batch = int(os.getenv("START_BATCH", "50"))
        self.reminder_minutes = float(os.getenv("REMINDER_MINUTES", "45"))
        # Optional LLM: LLM_PROVIDER = "anthropic" | "openai" (any OpenAI-compatible URL)
        self.llm_provider = os.getenv("LLM_PROVIDER", "")
        self.llm_key = os.getenv("LLM_API_KEY", "")
        self.llm_model = os.getenv("LLM_MODEL", "claude-haiku-5-5")
        self.llm_base = os.getenv("LLM_BASE_URL", "")


DEFAULT_BRAND = {
    "name": "the store",
    "tone": "friendly",
    "languages": ["en", "hinglish", "hi", "ta"],
    "allowed_actions": ["reattempt", "address", "prepaid", "rto"],
    "confirm_before_write": True,
}


def brand_config(brand_id):
    path = ROOT / "config" / "brands.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    return {**DEFAULT_BRAND, **data.get("default", {}), **data.get(str(brand_id), {})}
