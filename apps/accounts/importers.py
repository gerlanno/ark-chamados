import csv
import io
import secrets
import unicodedata
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from apps.tickets.export import sanitize_csv_cell

from .models import User

MAX_IMPORT_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMPORT_ROWS = 1000

_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_LOWER = "abcdefghijkmnopqrstuvwxyz"
_DIGITS = "23456789"
_ALL_CHARS = _UPPER + _LOWER + _DIGITS
_RNG = secrets.SystemRandom()

_NAME_HEADER_ALIASES = {
    "nome",
    "nome completo",
    "name",
    "full_name",
    "full name",
    "usuario",
    "colaborador",
}
_EMAIL_HEADER_ALIASES = {
    "email",
    "e-mail",
    "mail",
}
_ROLE_HEADER_ALIASES = {
    "perfil",
    "role",
    "papel",
    "tipo",
}

_ROLE_VALUE_MAP = {
    "": User.Role.USER,
    "comum": User.Role.USER,
    "user": User.Role.USER,
    "usuario": User.Role.USER,
    "usuario comum": User.Role.USER,
    "gestor": User.Role.MANAGER,
    "manager": User.Role.MANAGER,
    "gerente": User.Role.MANAGER,
    "admin": User.Role.ADMIN,
    "administrador": User.Role.ADMIN,
}


class UserImportError(Exception):
    """Erro de formato ou validação na importação em massa de usuários."""


@dataclass(frozen=True)
class ImportResult:
    created_count: int
    skipped_count: int
    error_count: int
    csv_text: str
    filename: str


def generate_random_password(length: int = 12) -> str:
    """Gera senha aleatória legível com pelo menos 1 maiúscula, 1 minúscula e 1 dígito."""
    length = max(8, int(length))
    chars = [
        secrets.choice(_UPPER),
        secrets.choice(_LOWER),
        secrets.choice(_DIGITS),
    ] + [secrets.choice(_ALL_CHARS) for _ in range(length - 3)]
    _RNG.shuffle(chars)
    return "".join(chars)


def _normalize_text(raw: str) -> str:
    text = unicodedata.normalize("NFKD", (raw or "").strip().lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())


def _parse_role(raw_role: str) -> str | None:
    return _ROLE_VALUE_MAP.get(_normalize_text(raw_role))


def _decode_csv_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UserImportError("Não foi possível ler o arquivo. Salve como CSV UTF-8 ou ANSI (Windows).")


def _detect_delimiter(text: str) -> str:
    first_line = ""
    for line in text.splitlines():
        if line.strip():
            first_line = line
            break
    if not first_line:
        return ";"

    counts = {sep: first_line.count(sep) for sep in (";", ",", "\t")}
    best_sep = max(counts, key=counts.get)
    if counts[best_sep] > 0:
        return best_sep

    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=";,\t")
        return dialect.delimiter
    except csv.Error:
        return ";"


def build_template_csv() -> str:
    """Gera CSV modelo com BOM UTF-8 e separador ';' pronto para Excel PT-BR."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(["nome", "email", "perfil"])
    writer.writerow(["Ana Silva", "ana.silva@empresa.com.br", "Comum"])
    writer.writerow(["Carlos Souza", "carlos.souza@empresa.com.br", "Gestor"])
    return buf.getvalue()


@transaction.atomic
def import_users_from_csv(uploaded_file) -> ImportResult:
    """Importa usuários em massa via CSV e gera CSV de retorno com senhas aleatórias."""
    if not uploaded_file:
        raise UserImportError("Selecione um arquivo CSV para importar.")
    if getattr(uploaded_file, "size", 0) > MAX_IMPORT_BYTES:
        raise UserImportError("O arquivo CSV excede o limite máximo de 2 MB.")

    raw_bytes = uploaded_file.read()
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise UserImportError("O arquivo CSV excede o limite máximo de 2 MB.")
    if not raw_bytes.strip():
        raise UserImportError("O arquivo CSV está vazio.")

    text = _decode_csv_bytes(raw_bytes)
    delimiter = _detect_delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))

    header_idx = None
    for idx, row in enumerate(rows):
        if any(cell.strip() for cell in row):
            header_idx = idx
            break
    if header_idx is None:
        raise UserImportError("O arquivo CSV não possui cabeçalho nem registros.")

    headers = [_normalize_text(col) for col in rows[header_idx]]
    name_col = next((i for i, h in enumerate(headers) if h in _NAME_HEADER_ALIASES), None)
    email_col = next((i for i, h in enumerate(headers) if h in _EMAIL_HEADER_ALIASES), None)
    role_col = next((i for i, h in enumerate(headers) if h in _ROLE_HEADER_ALIASES), None)

    if name_col is None or email_col is None:
        raise UserImportError(
            "Cabeçalho inválido. O CSV deve conter as colunas 'nome' e 'email' (e opcionalmente 'perfil')."
        )

    data_rows = [r for r in rows[header_idx + 1 :] if any(cell.strip() for cell in r)]
    if not data_rows:
        raise UserImportError("Nenhum registro encontrado abaixo do cabeçalho do CSV.")
    if len(data_rows) > MAX_IMPORT_ROWS:
        raise UserImportError(
            f"O arquivo possui {len(data_rows)} linhas; o limite por importação é de {MAX_IMPORT_ROWS} usuários."
        )

    existing_emails = set(e.lower() for e in User.objects.values_list("email", flat=True))
    seen_in_file: set[str] = set()

    output_rows: list[tuple[str, str, str, str, str]] = []
    created_count = 0
    skipped_count = 0
    error_count = 0

    for row in data_rows:
        raw_name = row[name_col].strip() if name_col < len(row) else ""
        raw_email = row[email_col].strip().lower() if email_col < len(row) else ""
        raw_role = row[role_col].strip() if (role_col is not None and role_col < len(row)) else ""
        parsed_role = _parse_role(raw_role)
        role_display = User.Role(parsed_role).label if parsed_role else (raw_role or "Inválido")

        if not raw_name:
            error_count += 1
            output_rows.append((raw_name, raw_email, role_display, "", "Erro (nome vazio)"))
            continue
        if len(raw_name) > 150:
            error_count += 1
            output_rows.append((raw_name[:150], raw_email, role_display, "", "Erro (nome excede 150 caracteres)"))
            continue

        if not raw_email:
            error_count += 1
            output_rows.append((raw_name, raw_email, role_display, "", "Erro (e-mail vazio)"))
            continue

        try:
            validate_email(raw_email)
        except ValidationError:
            error_count += 1
            output_rows.append((raw_name, raw_email, role_display, "", "Erro (e-mail inválido)"))
            continue

        if parsed_role is None:
            error_count += 1
            output_rows.append((raw_name, raw_email, raw_role, "", f'Erro (perfil "{raw_role}" inválido)'))
            continue

        if raw_email in seen_in_file:
            skipped_count += 1
            output_rows.append((raw_name, raw_email, role_display, "", "Ignorado (e-mail duplicado no CSV)"))
            continue

        seen_in_file.add(raw_email)

        if raw_email in existing_emails:
            skipped_count += 1
            output_rows.append((raw_name, raw_email, role_display, "", "Ignorado (e-mail já cadastrado)"))
            continue

        password = generate_random_password(12)
        User.objects.create_user(
            email=raw_email,
            name=raw_name,
            password=password,
            role=parsed_role,
            is_staff=False,
            is_active=True,
        )
        existing_emails.add(raw_email)
        created_count += 1
        output_rows.append((raw_name, raw_email, User.Role(parsed_role).label, password, "Criado"))

    out_buf = io.StringIO()
    out_buf.write("\ufeff")
    writer = csv.writer(out_buf, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(["nome", "email", "perfil", "senha", "status"])
    for nome, email, perfil, senha, status in output_rows:
        writer.writerow(
            [
                sanitize_csv_cell(nome),
                sanitize_csv_cell(email),
                sanitize_csv_cell(perfil),
                sanitize_csv_cell(senha),
                sanitize_csv_cell(status),
            ]
        )

    now_str = timezone.localtime().strftime("%d%m%Y-%H%M")
    return ImportResult(
        created_count=created_count,
        skipped_count=skipped_count,
        error_count=error_count,
        csv_text=out_buf.getvalue(),
        filename=f"ark-usuarios-importados-{now_str}.csv",
    )
