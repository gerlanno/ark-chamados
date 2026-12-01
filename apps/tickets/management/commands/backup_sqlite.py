import sqlite3
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Executa backup online seguro do banco SQLite usando a API nativa sqlite3.backup()."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep",
            type=int,
            default=14,
            help="Quantidade de backups mais recentes a manter (padrão: 14).",
        )
        parser.add_argument(
            "--db-path",
            type=str,
            default="",
            help="Caminho alternativo do arquivo SQLite de origem.",
        )

    def handle(self, *args, **options):
        db_path = Path(options["db_path"] or settings.DATABASES["default"]["NAME"])
        if not db_path.exists():
            raise CommandError(f"Arquivo SQLite não encontrado em: {db_path}")

        backups_dir = Path(settings.BACKUPS_DIR)
        backups_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest_path = backups_dir / f"ark-{timestamp}.sqlite3"

        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(dest_path))
        try:
            with dst_conn:
                src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        self.stdout.write(self.style.SUCCESS(f"Backup gerado em: {dest_path}"))

        keep = max(1, int(options["keep"]))
        all_backups = sorted(
            backups_dir.glob("ark-*.sqlite3"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_file in all_backups[keep:]:
            old_file.unlink(missing_ok=True)
            self.stdout.write(f"Backup antigo removido: {old_file.name}")
