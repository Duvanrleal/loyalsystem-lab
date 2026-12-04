"""Configuración centralizada basada en variables de entorno."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR / ".env.local", override=True)


def _normalize_turso_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if not url:
        return ""
    if url.startswith("libsql://"):
        return "https://" + url[len("libsql://") :]
    if url.startswith("wss://"):
        return "https://" + url[len("wss://") :]
    if url.startswith("ws://"):
        return "http://" + url[len("ws://") :]
    return url


@dataclass(frozen=True)
class Settings:
    turso_database_url: str
    turso_auth_token: str
    local_sqlite_path: str
    secret_key: str
    admin_username: str
    admin_password: str
    admin_full_name: str
    app_env: str
    show_demo_hints: bool
    lab_whatsapp: str = "+57 300 000 0000"
    whatsapp_webhook_url: str = ""

    @property
    def is_turso(self) -> bool:
        return bool(self.turso_database_url and self.turso_auth_token)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production" or bool(os.getenv("VERCEL"))


def load_settings() -> Settings:
    default_sqlite = str(BASE_DIR / "data" / "loyalsystem.db")
    if os.getenv("VERCEL") and not os.getenv("TURSO_DATABASE_URL"):
        # En Vercel el sistema de archivos raíz es solo lectura; usar /tmp como fallback temporal
        default_sqlite = "/tmp/loyalsystem.db"

    return Settings(
        turso_database_url=_normalize_turso_url(os.getenv("TURSO_DATABASE_URL", "")),
        turso_auth_token=os.getenv("TURSO_AUTH_TOKEN", "").strip(),
        local_sqlite_path=os.getenv("LOCAL_SQLITE_PATH", "").strip() or default_sqlite,
        secret_key=os.getenv("SECRET_KEY", "dev-loyalsystem-secret-change-me"),
        admin_username=os.getenv("ADMIN_USERNAME", "admin").strip() or "admin",
        admin_password=os.getenv("ADMIN_PASSWORD", "loyalsystem2026"),
        admin_full_name=os.getenv("ADMIN_FULL_NAME", "Laboratorio Técnico LoyalSystem").strip(),
        app_env=os.getenv("APP_ENV", "development").strip(),
        show_demo_hints=os.getenv("SHOW_DEMO_HINTS", "false").strip().lower() in ("1", "true", "yes"),
        lab_whatsapp=os.getenv("LAB_WHATSAPP", "+57 300 000 0000").strip() or "+57 300 000 0000",
        whatsapp_webhook_url=os.getenv("WHATSAPP_WEBHOOK_URL", "").strip(),
    )


settings = load_settings()
