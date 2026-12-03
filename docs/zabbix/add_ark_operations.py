"""Acrescenta a mídia ARK às ações de trigger do Zabbix 6.0 que já enviam pelo Email-Default.

Para cada ação de trigger que tem uma operação "Send message" pela mídia Email-Default:
  - cria uma operação "Send message" pela mídia ARK, para o usuário informado, no MESMO passo
    da operação de e-mail (só aquele passo, sem repetir) e com as mesmas condições de operação;
  - cria uma operação de recuperação pela mídia ARK para o mesmo usuário;
  - mantém todas as operações existentes. Ações que já têm a operação ARK são puladas
    (ou só ganham a recuperação, se faltar).

Por padrão roda em SIMULAÇÃO: só mostra o que mudaria. Para gravar, use --apply.
Antes de alterar cada ação, salva o JSON original em --backup-dir, para restaurar se preciso.

Uso (PowerShell):
    $env:ZABBIX_URL = "https://zabbix.exemplo.com"      # endereço do frontend
    $env:ZABBIX_API_TOKEN = "<token>"                    # User settings → API tokens
    python add_ark_operations.py                         # simulação de todas as ações
    python add_ark_operations.py --only "Nome da ação"   # simulação de uma ação
    python add_ark_operations.py --only "Nome da ação" --apply
    python add_ark_operations.py --apply                 # aplica em todas

Só usa a biblioteca padrão do Python (sem pip install).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import ssl
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

OPERATION_SEND_MESSAGE = "0"
RECOVERY_NOTIFY_ALL_INVOLVED = "11"
EVENTSOURCE_TRIGGERS = "0"
READ_ONLY_KEYS = {"actionid", "operationid", "opconditionid", "opcommand_hstid", "opcommand_grpid"}


class ZabbixAPI:
    """Cliente mínimo do JSON-RPC do Zabbix 6.0 (token no campo "auth")."""

    def __init__(self, url: str, token: str, verify_tls: bool = True):
        self.endpoint = url.rstrip("/") + "/api_jsonrpc.php"
        self.token = token
        self.ssl_context = None if verify_tls else ssl._create_unverified_context()
        self._id = 0

    def call(self, method: str, params: dict | list):
        self._id += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params, "auth": self.token, "id": self._id}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint, data=body, headers={"Content-Type": "application/json-rpc"}
        )
        with urllib.request.urlopen(req, context=self.ssl_context, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if "error" in data:
            err = data["error"]
            raise RuntimeError(f"{method}: {err.get('message')} {err.get('data')}")
        return data["result"]


def strip_read_only(value):
    """Remove ids somente-leitura (actionid, operationid etc.) em qualquer nível, para reenviar as operações."""
    if isinstance(value, dict):
        cleaned = {k: strip_read_only(v) for k, v in value.items() if k not in READ_ONLY_KEYS}
        # Com mensagem padrão da mídia (default_msg=1), o action.update do 6.0 recusa subject/message,
        # embora o action.get os devolva.
        if "default_msg" in cleaned and str(cleaned["default_msg"]) == "1":
            cleaned.pop("subject", None)
            cleaned.pop("message", None)
        return cleaned
    if isinstance(value, list):
        return [strip_read_only(v) for v in value]
    return value


# Campos que o action.update do 6.0 aceita numa operação de recuperação. O action.get pode
# devolver outros (evaltype, opconditions, esc_*), que são recusados se reenviados.
RECOVERY_OPERATION_KEYS = {
    "operationtype",
    "opmessage",
    "opmessage_grp",
    "opmessage_usr",
    "opcommand",
    "opcommand_grp",
    "opcommand_hst",
}


def clean_recovery_operation(op: dict) -> dict:
    cleaned = {k: v for k, v in op.items() if k in RECOVERY_OPERATION_KEYS}
    # "Notify all involved" (operationtype 11) não tem mídia nem destinatários próprios: o
    # action.get devolve opmessage.mediatypeid="0", que o action.update recusa.
    if str(cleaned.get("operationtype")) == RECOVERY_NOTIFY_ALL_INVOLVED:
        msg = cleaned.get("opmessage") or {}
        cleaned["opmessage"] = {k: v for k, v in msg.items() if k in ("default_msg", "subject", "message")}
        cleaned.pop("opmessage_usr", None)
        cleaned.pop("opmessage_grp", None)
    return cleaned


def op_media(op: dict) -> str | None:
    msg = op.get("opmessage") or {}
    return str(msg.get("mediatypeid")) if msg else None


def is_message_via(op: dict, mediatypeid: str) -> bool:
    return str(op.get("operationtype")) == OPERATION_SEND_MESSAGE and op_media(op) == mediatypeid


def build_ark_operation(email_op: dict, ark_media_id: str, ark_user_id: str) -> dict:
    """Operação ARK no mesmo passo da operação de e-mail, enviada uma única vez."""
    step = str(email_op.get("esc_step_from", "1"))
    return {
        "operationtype": OPERATION_SEND_MESSAGE,
        "esc_step_from": step,
        "esc_step_to": step,
        "esc_period": str(email_op.get("esc_period", "0")),
        "evaltype": str(email_op.get("evaltype", "0")),
        "opconditions": [
            {"conditiontype": c["conditiontype"], "operator": c["operator"], "value": c["value"]}
            for c in (email_op.get("opconditions") or [])
        ],
        "opmessage": {"default_msg": "1", "mediatypeid": ark_media_id},
        "opmessage_usr": [{"userid": ark_user_id}],
    }


def build_ark_recovery(ark_media_id: str, ark_user_id: str) -> dict:
    return {
        "operationtype": OPERATION_SEND_MESSAGE,
        "opmessage": {"default_msg": "1", "mediatypeid": ark_media_id},
        "opmessage_usr": [{"userid": ark_user_id}],
    }


def sends_to_user(op: dict, userid: str) -> bool:
    return any(str(u.get("userid")) == userid for u in op.get("opmessage_usr") or [])


def plan_action(
    action: dict,
    email_media_id: str,
    ark_media_id: str,
    ark_user_id: str,
    recipient_id: str | None = None,
) -> dict | None:
    """Devolve {"operations": [...], "recovery_operations": [...], "notes": [...]} ou None se nada muda.

    Com recipient_id, só considera as operações Email-Default enviadas a esse usuário (a caixa
    que abre chamado no Atrix); ações cujo e-mail vai só para outros destinatários ficam de fora.
    """
    operations = action.get("operations") or []
    recovery = action.get("recovery_operations") or action.get("recoveryOperations") or []

    email_ops = [op for op in operations if is_message_via(op, email_media_id)]
    if recipient_id is not None:
        email_ops = [op for op in email_ops if sends_to_user(op, recipient_id)]
    if not email_ops:
        return None

    has_ark_op = any(is_message_via(op, ark_media_id) for op in operations)
    has_ark_recovery = any(is_message_via(op, ark_media_id) for op in recovery)
    if has_ark_op and has_ark_recovery:
        return None

    notes = []
    new_operations = None
    if not has_ark_op:
        first_email = min(email_ops, key=lambda op: int(op.get("esc_step_from", "1")))
        ark_op = build_ark_operation(first_email, ark_media_id, ark_user_id)
        new_operations = strip_read_only(copy.deepcopy(operations)) + [ark_op]
        notes.append(
            f"+ operação ARK no passo {ark_op['esc_step_from']} "
            f"(igual ao Email-Default; {len(ark_op['opconditions'])} condição(ões) de operação copiada(s))"
        )
    new_recovery = None
    if not has_ark_recovery:
        existing = [clean_recovery_operation(op) for op in strip_read_only(copy.deepcopy(recovery))]
        new_recovery = existing + [build_ark_recovery(ark_media_id, ark_user_id)]
        notes.append("+ operação de recuperação ARK")

    return {"operations": new_operations, "recovery_operations": new_recovery, "notes": notes}


def plan_removal(action: dict, ark_media_id: str) -> dict | None:
    """Tira as operações (e recuperações) pela mídia ARK, mantendo todo o resto. None se não há ARK."""
    operations = action.get("operations") or []
    recovery = action.get("recovery_operations") or action.get("recoveryOperations") or []
    ark_ops = [op for op in operations if is_message_via(op, ark_media_id)]
    ark_rec = [op for op in recovery if is_message_via(op, ark_media_id)]
    if not ark_ops and not ark_rec:
        return None
    notes = []
    new_operations = None
    if ark_ops:
        kept = [op for op in operations if not is_message_via(op, ark_media_id)]
        new_operations = strip_read_only(copy.deepcopy(kept))
        notes.append(f"- {len(ark_ops)} operação(ões) ARK removida(s)")
    new_recovery = None
    if ark_rec:
        kept = [op for op in recovery if not is_message_via(op, ark_media_id)]
        new_recovery = [clean_recovery_operation(op) for op in strip_read_only(copy.deepcopy(kept))]
        notes.append(f"- {len(ark_rec)} recuperação(ões) ARK removida(s)")
    return {"operations": new_operations, "recovery_operations": new_recovery, "notes": notes}


def email_recipients(action: dict, email_media_id: str) -> tuple[set[str], set[str]]:
    """userids e usrgrpids que recebem pelas operações Email-Default da ação."""
    users, groups = set(), set()
    for op in action.get("operations") or []:
        if is_message_via(op, email_media_id):
            users.update(str(u["userid"]) for u in op.get("opmessage_usr") or [])
            groups.update(str(g["usrgrpid"]) for g in op.get("opmessage_grp") or [])
    return users, groups


def write_report(api: ZabbixAPI, actions: list, email_id: str, ark_id: str, out_dir: Path) -> int:
    """Lista cada ação de trigger com os destinatários do Email-Default e se já tem ARK. Só lê."""
    rows = []
    all_users, all_groups = set(), set()
    for action in actions:
        users, groups = email_recipients(action, email_id)
        all_users |= users
        all_groups |= groups
        rows.append((action, users, groups))

    user_names = {
        str(u["userid"]): u["username"]
        for u in (api.call("user.get", {"output": ["userid", "username"], "userids": sorted(all_users)}) if all_users else [])
    }
    group_names = {
        str(g["usrgrpid"]): g["name"]
        for g in (api.call("usergroup.get", {"output": ["usrgrpid", "name"], "usrgrpids": sorted(all_groups)}) if all_groups else [])
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"relatorio-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    lines = ["actionid;status;acao;email_usuarios;email_grupos;tem_ark;tem_recuperacao_ark"]
    for action, users, groups in sorted(rows, key=lambda r: r[0]["name"]):
        if not users and not groups:
            continue
        has_ark = any(is_message_via(op, ark_id) for op in action.get("operations") or [])
        has_ark_rec = any(is_message_via(op, ark_id) for op in action.get("recovery_operations") or [])
        status = "ativa" if str(action.get("status")) == "0" else "desativada"
        u = ", ".join(sorted(user_names.get(x, x) for x in users))
        g = ", ".join(sorted(group_names.get(x, x) for x in groups))
        lines.append(
            f"{action['actionid']};{status};{action['name']};{u};{g};"
            f"{'sim' if has_ark else 'nao'};{'sim' if has_ark_rec else 'nao'}"
        )
    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

    # Resumo por destinatário, para decidir qual deles é a caixa que abre chamado no Atrix.
    count: dict[str, int] = {}
    for action, users, groups in rows:
        for x in users:
            key = f"usuário {user_names.get(x, x)}"
            count[key] = count.get(key, 0) + 1
        for x in groups:
            key = f"grupo {group_names.get(x, x)}"
            count[key] = count.get(key, 0) + 1
    print("\nDestinatários do Email-Default (nº de ações):")
    for key, n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {n:4d}  {key}")
    print(f"\nRelatório por ação (abre no Excel): {out_file.resolve()}")
    return 0


def find_one(api: ZabbixAPI, method: str, field: str, value: str, id_key: str) -> str:
    found = api.call(method, {"output": [id_key, field], "filter": {field: value}})
    if len(found) != 1:
        raise SystemExit(f"Esperava 1 resultado de {method} com {field}={value!r}, veio {len(found)}.")
    return str(found[0][id_key])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="grava as alterações (sem isto, só simula)")
    parser.add_argument("--only", metavar="NOME", help="processa só a ação com este nome exato")
    parser.add_argument("--email-media", default="Email-Default", help="nome da mídia de e-mail (padrão: Email-Default)")
    parser.add_argument("--ark-media", default="ARK", help="nome da mídia ARK (padrão: ARK)")
    parser.add_argument("--ark-user", default="AtendimentoSuporteN1", help="username que recebe pela mídia ARK")
    parser.add_argument("--include-disabled", action="store_true", help="inclui ações desativadas")
    parser.add_argument("--backup-dir", default="zabbix_actions_backup", help="pasta dos JSON originais")
    parser.add_argument("--insecure", action="store_true", help="não valida o certificado HTTPS do Zabbix")
    parser.add_argument(
        "--report",
        action="store_true",
        help="só lista, por ação, quem recebe pelo Email-Default e se já tem ARK (não altera nada)",
    )
    parser.add_argument(
        "--email-recipient",
        default="AtendimentoSuporte",
        help="só inclui ações cujo Email-Default vai para este username (a caixa do Atrix); "
        "passe vazio para considerar qualquer destinatário",
    )
    parser.add_argument(
        "--remove-from",
        metavar="IDS",
        help="em vez de acrescentar, TIRA as operações ARK das ações com estes actionids (ex.: 21,25,37)",
    )
    args = parser.parse_args()

    url = os.environ.get("ZABBIX_URL", "").strip()
    token = os.environ.get("ZABBIX_API_TOKEN", "").strip()
    if not url or not token:
        print("Defina as variáveis ZABBIX_URL e ZABBIX_API_TOKEN.", file=sys.stderr)
        return 2

    api = ZabbixAPI(url, token, verify_tls=not args.insecure)
    print(f"Conectando a {api.endpoint} ...")

    email_id = find_one(api, "mediatype.get", "name", args.email_media, "mediatypeid")
    ark_id = find_one(api, "mediatype.get", "name", args.ark_media, "mediatypeid")
    user_id = find_one(api, "user.get", "username", args.ark_user, "userid")
    print(f"Mídias: {args.email_media}={email_id}, {args.ark_media}={ark_id}; usuário {args.ark_user}={user_id}")
    recipient_id = None
    if args.email_recipient and not args.remove_from:
        recipient_id = find_one(api, "user.get", "username", args.email_recipient, "userid")
        print(f"Só ações com Email-Default para {args.email_recipient} (userid {recipient_id})")
    remove_ids = None
    if args.remove_from:
        remove_ids = {x.strip() for x in args.remove_from.split(",") if x.strip()}
        print(f"Modo remoção: tirar ARK das ações {', '.join(sorted(remove_ids, key=int))}")

    params = {
        "output": "extend",
        "filter": {"eventsource": EVENTSOURCE_TRIGGERS},
        "selectOperations": "extend",
        "selectRecoveryOperations": "extend",
    }
    if args.only:
        params["filter"]["name"] = args.only
    if remove_ids:
        params["actionids"] = sorted(remove_ids)
    actions = api.call("action.get", params)
    if remove_ids:
        missing = remove_ids - {str(a["actionid"]) for a in actions}
        if missing:
            print(f"actionids não encontrados (ou não são de trigger): {', '.join(sorted(missing))}", file=sys.stderr)
            return 1
    if args.only and not actions:
        print(f"Nenhuma ação de trigger chamada {args.only!r}.", file=sys.stderr)
        return 1

    if args.report:
        return write_report(api, actions, email_id, ark_id, Path(args.backup_dir))

    backup_dir = Path(args.backup_dir) / datetime.now().strftime("%Y%m%d-%H%M%S")
    changed = skipped_disabled = unchanged = failed = 0

    for action in sorted(actions, key=lambda a: a["name"]):
        name = action["name"]
        if remove_ids:
            plan = plan_removal(action, ark_id)
        elif str(action.get("status")) != "0" and not args.include_disabled:
            skipped_disabled += 1
            continue
        else:
            plan = plan_action(action, email_id, ark_id, user_id, recipient_id)
        if plan is None:
            unchanged += 1
            continue

        print(f"\n[{'APLICAR' if args.apply else 'SIMULAÇÃO'}] {name} (actionid {action['actionid']})")
        for note in plan["notes"]:
            print(f"    {note}")
        if not args.apply:
            changed += 1
            continue

        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / f"action-{action['actionid']}.json").write_text(
            json.dumps(action, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        update = {"actionid": action["actionid"]}
        if plan["operations"] is not None:
            update["operations"] = plan["operations"]
        if plan["recovery_operations"] is not None:
            update["recovery_operations"] = plan["recovery_operations"]
        try:
            api.call("action.update", update)
            print("    OK")
            changed += 1
        except Exception as exc:  # segue para as próximas ações e informa no resumo
            print(f"    FALHOU: {exc}")
            failed += 1

    verb = "alteradas" if args.apply else "a alterar"
    print(
        f"\nResumo: {changed} {verb}, {unchanged} sem mudança "
        f"({'sem operação ARK' if remove_ids else 'sem Email-Default para o destinatário ou já com ARK'}), "
        f"{skipped_disabled} desativadas puladas, {failed} com falha."
    )
    if args.apply and changed:
        print(f"Backups dos originais em: {backup_dir.resolve()}")
    if not args.apply and changed:
        print("Nada foi gravado. Rode de novo com --apply para aplicar.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
