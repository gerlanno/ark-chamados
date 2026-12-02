from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.importers import UserImportError, import_users_from_csv


class Command(BaseCommand):
    help = "Importa usuários via CSV (nome;email;perfil) e grava arquivo CSV de retorno com as senhas geradas."

    def add_arguments(self, parser):
        parser.add_argument("input_csv", type=str, help="Caminho do arquivo CSV de entrada.")
        parser.add_argument(
            "--output",
            type=str,
            default="",
            help="Caminho do CSV de saída com as senhas geradas (opcional).",
        )

    def handle(self, *args, **options):
        input_path = Path(options["input_csv"]).resolve()
        if not input_path.exists():
            raise CommandError(f"Arquivo não encontrado: {input_path}")

        with input_path.open("rb") as f:
            try:
                result = import_users_from_csv(f)
            except UserImportError as exc:
                raise CommandError(str(exc)) from exc

        output_path = (
            Path(options["output"]).resolve()
            if options["output"]
            else input_path.parent / result.filename
        )
        output_path.write_bytes(result.csv_text.encode("utf-8"))

        self.stdout.write(
            self.style.SUCCESS(
                f"Importação concluída: {result.created_count} criado(s), "
                f"{result.skipped_count} ignorado(s), {result.error_count} erro(s). "
                f"Senhas salvas em: {output_path}"
            )
        )
