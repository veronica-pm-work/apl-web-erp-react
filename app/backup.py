"""Резервные копии и надёжность базы (раздел IT «Система → Резервные копии», 22.11.2026) — начальный модуль.

* Копия базы — средствами SQLite (backup API): безопасно во время работы программы. Файл
  `instance/backups/app_ГГГГММДД_ЧЧММ.db`; по желанию — архив загруженных файлов `uploads_ГГГГММДД_ЧЧММ.zip`.
* Автоматически: раз в сутки при обычной работе (первый запрос после 24 ч) и командой
  `flask --app wsgi backup` (для Планировщика заданий Windows). Хранятся последние BACKUP_KEEP автоматических копий.
* Состояние SQLite: режим журнала (WAL — читать и писать одновременно), ожидание при занятости (timeout в настройках
  подключения, `config.SQLALCHEMY_ENGINE_OPTIONS`), проверка связей (`PRAGMA foreign_key_check`, только просмотр).
Не сделано (план — docs/11_manual, раздел 11.9): журнал изменений, корзина, PostgreSQL, копия на другой диск.
"""
import logging
import os
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta

from flask import current_app

from .extensions import db
from .models import Setting
from .timeutil import now_utc, to_local

log = logging.getLogger(__name__)
NAME_RE = re.compile(r"^(app_\d{8}_\d{4,6}(_auto)?\.db|uploads_\d{8}_\d{4,6}\.zip)$")


def db_path():
    """Путь к файлу базы SQLite или None (другая СУБД / база в памяти)."""
    url = db.engine.url
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return None
    return os.path.abspath(url.database)


def backup_dir() -> str:
    d = os.path.join(current_app.instance_path, "backups")
    os.makedirs(d, exist_ok=True)
    return d


def _stamp() -> str:
    return to_local(now_utc()).strftime("%Y%m%d_%H%M%S")


def make_backup(with_files=False, auto=False) -> list:
    """Сделать копию базы (и архив файлов). Возвращает имена созданных файлов."""
    src = db_path()
    if src is None:
        raise RuntimeError("Копия делается только для базы SQLite в файле.")
    stamp, out = _stamp(), []
    name = f"app_{stamp}{'_auto' if auto else ''}.db"
    dest = os.path.join(backup_dir(), name)
    # closing: «with sqlite3.connect()» соединение НЕ закрывает — на Windows файл копии остался бы занят
    with closing(sqlite3.connect(src, timeout=15)) as s, closing(sqlite3.connect(dest)) as d:
        s.backup(d)  # согласованная копия, даже если программа в этот момент пишет
    out.append(name)
    if with_files:
        up = os.path.join(current_app.instance_path, "uploads")
        zname = f"uploads_{stamp}.zip"
        with zipfile.ZipFile(os.path.join(backup_dir(), zname), "w", zipfile.ZIP_DEFLATED) as z:
            for root, _, files in os.walk(up):
                for f in files:
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, up))
        out.append(zname)
    _set("backup.last", now_utc().isoformat())
    if auto:
        _rotate()
    return out


def _rotate():
    keep = current_app.config.get("BACKUP_KEEP", 14)
    autos = sorted(f for f in os.listdir(backup_dir()) if f.endswith("_auto.db"))
    for f in autos[:-keep] if keep > 0 else []:
        try:
            os.remove(os.path.join(backup_dir(), f))
        except OSError:
            pass


def _set(key, value):
    s = db.session.get(Setting, key) or Setting(key=key)
    s.value = value
    db.session.add(s)
    db.session.commit()


def last_backup():
    s = db.session.get(Setting, "backup.last")
    try:
        return datetime.fromisoformat(s.value) if s and s.value else None
    except ValueError:
        return None


def listing() -> list:
    d = backup_dir()
    out = []
    for f in os.listdir(d):
        if NAME_RE.match(f):
            st = os.stat(os.path.join(d, f))
            out.append({"name": f, "size": st.st_size, "at": datetime.fromtimestamp(st.st_mtime),
                        "auto": "_auto" in f, "kind": "файлы" if f.endswith(".zip") else "база"})
    return sorted(out, key=lambda x: x["at"], reverse=True)


def status() -> dict:
    """Состояние базы для страницы IT."""
    path = db_path()
    info = {"path": path, "size": os.path.getsize(path) if path and os.path.exists(path) else None,
            "backend": db.engine.url.get_backend_name(), "last": last_backup()}
    if path:
        with closing(sqlite3.connect(path, timeout=15)) as c:
            info["journal"] = c.execute("PRAGMA journal_mode").fetchone()[0]
            info["fk_violations"] = len(c.execute("PRAGMA foreign_key_check").fetchall())
            info["integrity"] = c.execute("PRAGMA quick_check").fetchone()[0]
    info["timeout"] = (current_app.config.get("SQLALCHEMY_ENGINE_OPTIONS") or {}).get("connect_args", {}).get("timeout")
    up = os.path.join(current_app.instance_path, "uploads")
    info["uploads"] = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(up) for f in fs) if os.path.isdir(up) else 0
    return info


def enable_wal() -> str:
    path = db_path()
    if path is None:
        raise RuntimeError("Только для базы SQLite в файле.")
    with closing(sqlite3.connect(path, timeout=15)) as c:
        return c.execute("PRAGMA journal_mode=WAL").fetchone()[0]


def run_backup_if_due() -> None:
    """Автоматическая копия раз в сутки — из обычных запросов (для гарантии — `flask backup` в Планировщике)."""
    last = last_backup()
    if last is not None and now_utc() - last < timedelta(hours=24):
        return
    if db_path() is None:
        return
    try:
        make_backup(auto=True)
    except Exception:  # noqa: BLE001 — копия не должна ломать открытие страниц
        db.session.rollback()
        log.exception("Автоматическая резервная копия: ошибка")
