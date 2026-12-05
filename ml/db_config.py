"""Database connection helpers for the standalone ML pipeline (reads crmdb)."""

import os
import MySQLdb


def get_mysql_connection():
    """Return a MySQLdb connection to the local CRM database."""
    db_cfg = {}
    try:
        from django.conf import settings

        if settings.configured:
            db_cfg = settings.DATABASES.get("default", {})
    except Exception:
        db_cfg = {}

    passwd = (
        os.environ["CRM_DB_PASSWORD"]
        if "CRM_DB_PASSWORD" in os.environ
        else (db_cfg["PASSWORD"] if "PASSWORD" in db_cfg else os.environ.get("DB_PASSWORD", ""))
    )

    return MySQLdb.connect(
        host=os.environ.get("CRM_DB_HOST") or db_cfg.get("HOST") or "127.0.0.1",
        user=os.environ.get("CRM_DB_USER") or db_cfg.get("USER") or "root",
        passwd=passwd,
        port=int(os.environ.get("CRM_DB_PORT") or db_cfg.get("PORT") or 3306),
        db=os.environ.get("CRM_DB_NAME") or db_cfg.get("NAME") or "crmdb",
        charset="utf8mb4",
    )
