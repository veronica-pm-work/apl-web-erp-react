"""Конфигурация: все параметры читаются из .env / переменных окружения."""
import os

from dotenv import load_dotenv

load_dotenv()


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///app.db")
    # SQLite: ждать до 15 с, если база занята записью другого пользователя (вместо ошибки «database is locked»)
    SQLALCHEMY_ENGINE_OPTIONS = ({"connect_args": {"timeout": 15}}
                                 if SQLALCHEMY_DATABASE_URI.startswith("sqlite") else {})
    BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "14"))  # сколько автоматических копий базы хранить
    BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")

    # Загрузка файлов: не более 200 МБ за раз (03.12.2026: пачка сертификатов / PDF раскроя не проходила в 10 МБ);
    # можно изменить в .env: MAX_UPLOAD_MB=...
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024

    # Безопасность cookie сессии
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _flag("SESSION_COOKIE_SECURE")

    # SMTP
    SMTP_HOST = os.environ.get("SMTP_HOST", "smtppro.zoho.eu")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER", "")
    SMTP_TIMEOUT = 20  # секунд

    # Адресаты уведомлений (цепочка: снабженец -> кладовщик -> ОТК -> мастер заготовительного участка)
    NOTIFY_SUPPLY = os.environ.get("NOTIFY_SUPPLY", "")  # пусто — письмо снабженцу записывается в журнал с ошибкой
    NOTIFY_STOREKEEPER = os.environ.get("NOTIFY_STOREKEEPER", "office1@apl.ee")
    NOTIFY_QC = os.environ.get("NOTIFY_QC", "office2@apl.ee")
    NOTIFY_MASTER = os.environ.get("NOTIFY_MASTER", "office3@apl.ee")
    # Telegram-бот (логист деталей и др.): токен бота от @BotFather; пусто — сообщения в Telegram не отправляются.
    # Получатель — «Telegram (chat id)» пользователя (UserContact.telegram), вписывает IT.
    TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
