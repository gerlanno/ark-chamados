from django.db.backends.signals import connection_created


def _apply_sqlite_pragmas(sender, connection, **kwargs):
    """Aplica PRAGMAs de performance e integridade em todas as conexões SQLite."""
    if connection.vendor != "sqlite":
        return
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA cache_size=-20000;")


def register_sqlite_pragmas():
    connection_created.connect(_apply_sqlite_pragmas, dispatch_uid="ark_sqlite_pragmas")
