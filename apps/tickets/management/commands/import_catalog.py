"""Importa departamentos, classificações e status de um arquivo JSON (só acrescenta).

Uso (no container, depois do deploy):

    python manage.py import_catalog apps/tickets/data/catalogo_2026-12-04.json          # simula
    python manage.py import_catalog apps/tickets/data/catalogo_2026-12-04.json --apply  # grava

Formato do arquivo:

    {
      "departments": {
        "COMPRAS": {
          "opening":  ["..."],   # classificações de abertura
          "closure":  ["..."],   # classificações de encerramento
          "statuses": ["..."]    # status próprios do departamento
        }
      }
    }

Regras:
- Nunca apaga, desativa nem renomeia nada; o que já existe fica como está (inclusive
  ajustes feitos no admin). Itens existentes são reconhecidos sem diferença de
  maiúsculas/minúsculas e de espaços repetidos.
- Departamento novo entra ativo, no fim da lista. Departamento existente mas inativo não é
  reativado (aviso na saída).
- Um nome que só difere de um departamento existente por acento ou pontuação
  ("PÓS VENDAS" x "POS VENDAS") não é criado: provavelmente é o mesmo e criaria duplicata.
- Sem --apply nada é gravado.
"""

import json
import re
import unicodedata
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.tickets.models import ClosureClassification, Department, DepartmentStatus, OpeningClassification

KINDS = (
    ("opening", OpeningClassification, "abertura"),
    ("closure", ClosureClassification, "encerramento"),
    ("statuses", DepartmentStatus, "status"),
)
MAX_LEN = {"opening": 200, "closure": 200, "statuses": 120}


def clean(value) -> str:
    return " ".join(str(value or "").split())


def loose_key(value: str) -> str:
    """Chave sem acento, pontuação nem caixa, para achar nomes "quase iguais"."""
    text = unicodedata.normalize("NFKD", clean(value).upper())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^A-Z0-9&]+", " ", text).strip()


def load_catalog(path: Path) -> dict[str, dict[str, list[str]]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CommandError(f"Arquivo não encontrado: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CommandError(f"JSON inválido em {path}: {exc}") from exc

    departments = raw.get("departments") if isinstance(raw, dict) else None
    if not isinstance(departments, dict) or not departments:
        raise CommandError('O arquivo precisa de um objeto "departments" com pelo menos um departamento.')

    catalog: dict[str, dict[str, list[str]]] = {}
    for dept_name, entry in departments.items():
        name = clean(dept_name)
        if not name:
            raise CommandError("Há um departamento com nome vazio no arquivo.")
        if len(name) > 120:
            raise CommandError(f'Nome de departamento com mais de 120 caracteres: "{name}".')
        if not isinstance(entry, dict):
            raise CommandError(f'"{name}": esperado um objeto com opening/closure/statuses.')
        unknown = set(entry) - {kind for kind, _model, _label in KINDS}
        if unknown:
            raise CommandError(f'"{name}": chaves desconhecidas {sorted(unknown)} (use opening, closure, statuses).')
        lists: dict[str, list[str]] = {}
        for kind, _model, _label in KINDS:
            items = entry.get(kind, [])
            if not isinstance(items, list):
                raise CommandError(f'"{name}" → {kind}: esperado uma lista de nomes.')
            seen: set[str] = set()
            cleaned: list[str] = []
            for item in items:
                value = clean(item)
                if not value or value.upper() in seen:
                    continue
                if len(value) > MAX_LEN[kind]:
                    raise CommandError(f'"{name}" → {kind}: "{value[:40]}…" passa de {MAX_LEN[kind]} caracteres.')
                seen.add(value.upper())
                cleaned.append(value)
            lists[kind] = cleaned
        if name.upper() in {k.upper() for k in catalog}:
            raise CommandError(f'Departamento repetido no arquivo: "{name}".')
        catalog[name] = lists
    return catalog


class Command(BaseCommand):
    help = "Importa departamentos, classificações e status de um JSON (simula sem --apply; só acrescenta)."

    def add_arguments(self, parser):
        parser.add_argument("path", help="Caminho do arquivo JSON do catálogo.")
        parser.add_argument("--apply", action="store_true", help="Grava no banco (sem isso, só simula).")

    def handle(self, *args, **options):
        catalog = load_catalog(Path(options["path"]))
        apply = options["apply"]

        with transaction.atomic():
            totals = self._import(catalog)
            if not apply:
                transaction.set_rollback(True)

        summary = (
            f"Departamentos novos: {totals['departments']} · abertura: {totals['opening']} · "
            f"encerramento: {totals['closure']} · status: {totals['statuses']} · ignorados: {totals['skipped']}"
        )
        if apply:
            self.stdout.write(self.style.SUCCESS(f"Aplicado. {summary}"))
        else:
            self.stdout.write(self.style.WARNING(f"SIMULAÇÃO (nada gravado). {summary}"))
            self.stdout.write("Confira acima e rode de novo com --apply para gravar.")

    def _import(self, catalog: dict[str, dict[str, list[str]]]) -> dict[str, int]:
        totals = {"departments": 0, "opening": 0, "closure": 0, "statuses": 0, "skipped": 0}
        existing = list(Department.objects.all())
        by_upper = {d.name.upper(): d for d in existing}
        by_loose = {loose_key(d.name): d for d in existing}
        next_order = max([d.display_order for d in existing] or [0]) + 1

        for dept_name, lists in catalog.items():
            dept = by_upper.get(dept_name.upper())
            if dept is None:
                similar = by_loose.get(loose_key(dept_name))
                if similar is not None:
                    totals["skipped"] += 1
                    self.stdout.write(
                        self.style.ERROR(
                            f'[ignorado] "{dept_name}" parece ser "{similar.name}" (só muda acento/pontuação). '
                            f"Use o nome cadastrado no arquivo."
                        )
                    )
                    continue
                dept = Department.objects.create(name=dept_name, display_order=next_order, is_active=True)
                next_order += 1
                by_upper[dept.name.upper()] = dept
                by_loose[loose_key(dept.name)] = dept
                totals["departments"] += 1
                self.stdout.write(self.style.SUCCESS(f"[novo] {dept.name}"))
            else:
                self.stdout.write(f"[existe] {dept.name}")
                if not dept.is_active:
                    self.stdout.write(self.style.WARNING("    departamento inativo: não foi reativado"))

            for kind, model, label in KINDS:
                have = {clean(n).upper() for n in model.objects.filter(department=dept).values_list("name", flat=True)}
                order = (
                    max(model.objects.filter(department=dept).values_list("display_order", flat=True), default=0) + 1
                )
                added = []
                for value in lists[kind]:
                    if value.upper() in have:
                        continue
                    model.objects.create(department=dept, name=value, display_order=order, is_active=True)
                    order += 1
                    have.add(value.upper())
                    added.append(value)
                totals[kind] += len(added)
                for value in added:
                    self.stdout.write(f"    + {label}: {value}")
        return totals
