"""Database connection helpers for the standalone ML pipeline (reads crmdb)."""

import os
import MySQLdb


def get_mysql_connection():
    """Return a MySQLdb connection to the local CRM database."""
    return MySQLdb.connect(
        host=os.environ.get("CRM_DB_HOST", "127.0.0.1"),
        user=os.environ.get("CRM_DB_USER", "root"),
        passwd=os.environ.get("CRM_DB_PASSWORD", "Ritisha@8878"),
        port=int(os.environ.get("CRM_DB_PORT", "3306")),
        db=os.environ.get("CRM_DB_NAME", "crmdb"),
        charset="utf8mb4",
    )
