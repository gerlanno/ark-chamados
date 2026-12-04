"""Apaga TODOS os chamados (com anotações, histórico e imagens) para começar a fila do zero.

Uso (no container, Terminal do Coolify):

    python manage.py zerar_chamados                  # simula: só mostra o que seria apagado
    python manage.py zerar_chamados --apply          # faz backup do SQLite, pede confirmação e apaga

Exceção única à regra "nada é excluído fisicamente": serve para limpar os chamados de teste
antes da operação valer. Não há tela para isso, só este comando.

- Apaga: chamados, eventos do histórico (inclusive anotações), anexos e os arquivos de imagem.
- Mantém: usuários, departamentos, classificações, status e os logs do servidor.
- A numeração dos protocolos continua de onde parou; --zerar-protocolo recomeça do 00001.
- Com --apply roda backup_sqlite antes. As imagens não entram no backup do SQLite: depois de
  apagadas não voltam.
"""

from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.tickets.models import ProtocolSequence, Ticket, TicketAttachment, TicketEvent

CONFIRM_WORD = "ZERAR"


class Command(BaseCommand):
    help = "Apaga todos os chamados, anotações, histórico e imagens (simula sem --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Apaga de verdade (sem isso, só simula).")
        parser.add_argument(
            "--zerar-protocolo",
            action="store_true",
            help="Recomeça a numeração dos protocolos (próximo chamado do dia volta a 00001).",
        )
        parser.add_argument(
            "--noinput",
            "--no-input",
            action="store_false",
            dest="interactive",
            help=f'Não pergunta (sem isso, pede para digitar "{CONFIRM_WORD}").',
        )
        parser.add_argument("--sem-backup", action="store_true", help="Não roda o backup_sqlite antes (só para testes).")

    def handle(self, *args, **options):
        counts = {
            "chamados": Ticket.objects.count(),
            "excluídos logicamente (inclusos)": Ticket.objects.filter(is_deleted=True).count(),
            "eventos do histórico": TicketEvent.objects.count(),
            "anotações (inclusas nos eventos)": TicketEvent.objects.filter(
                event_type=TicketEvent.EventType.NOTE
            ).count(),
            "imagens anexadas": TicketAttachment.objects.count(),
            "sequências de protocolo": ProtocolSequence.objects.count(),
        }
        for label, value in counts.items():
            self.stdout.write(f"  {label}: {value}")
        reset_protocol = options["zerar_protocolo"]
        self.stdout.write(
            "  protocolo: " + ("recomeça do 00001" if reset_protocol else "continua de onde parou")
        )

        if not options["apply"]:
            self.stdout.write(self.style.WARNING("SIMULAÇÃO (nada apagado). Rode com --apply para apagar."))
            return

        if options["interactive"]:
            answer = input(f'Isto apaga TODOS os chamados e imagens. Digite {CONFIRM_WORD} para continuar: ')
            if answer.strip() != CONFIRM_WORD:
                raise CommandError("Cancelado: nada foi apagado.")

        if not options["sem_backup"]:
            call_command("backup_sqlite", stdout=self.stdout)

        file_names = [name for name in TicketAttachment.objects.values_list("file", flat=True) if name]

        with transaction.atomic():
            # QuerySet.delete() não passa pelo delete() dos modelos (que bloqueia a exclusão).
            # Ordem por causa das chaves PROTECT: anexos → eventos → chamados.
            TicketAttachment.objects.all().delete()
            TicketEvent.objects.all().delete()
            Ticket.objects.all().delete()
            if reset_protocol:
                ProtocolSequence.objects.all().delete()

        # Arquivos só depois do commit: se o banco falhar, as imagens continuam lá.
        missing = 0
        for name in file_names:
            if default_storage.exists(name):
                default_storage.delete(name)
            else:
                missing += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Pronto. Apagados {counts['chamados']} chamados, {counts['eventos do histórico']} eventos "
                f"e {len(file_names) - missing} imagens."
            )
        )
        if missing:
            self.stdout.write(self.style.WARNING(f"{missing} arquivo(s) de imagem já não existiam no disco."))
