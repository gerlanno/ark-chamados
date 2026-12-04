# ARK Chamados — instruções para agentes

Sistema de chamados de contingência usado durante a GMUD de migração Atrix → AIR/Sydle.
Interface, mensagens de commit e documentação em **português**.

## Stack

- Django 5 + HTMX 2 + Tailwind 3 + SQLite (WAL, `transaction_mode IMMEDIATE`).
- Apps: `apps/accounts` (usuários, perfis Admin/Comum) e `apps/tickets` (fila, detalhe, visão geral, exportação, Zabbix).
- Front: templates em `templates/`, JS único em `static/js/ark.js` (sem framework).
- Deploy: Coolify, `Dockerfile` + `entrypoint.sh` (roda `migrate` e `ensure_admin`), volume `/app/data`, **1 réplica só** (SQLite).

## Comandos (Windows)

```powershell
.\.venv\Scripts\python.exe manage.py test          # suíte completa (132 testes em 04/12/2026)
.\.venv\Scripts\python.exe manage.py runserver 8472
npm run build:css                                  # após mudar classes Tailwind nos templates
```

- `static/css/tailwind.css` e `static/js/htmx.min.js` são **compilados e versionados** (o build Docker não tem Node). Mudou classe Tailwind → recompile e commite o css.
- Em produção os estáticos têm hash no nome (`CompressedManifestStaticFilesStorage`); referencie sempre com `{% static %}`, nunca `/static/...` fixo, ou o `collectstatic` do build falha.
- No Git Bash, variáveis de ambiente são com `export VAR=...` (sintaxe PowerShell não funciona lá).
- O preview local está em `.claude/launch.json` (`ark-teste`, porta 8472, dados no scratchpad).

## Regras que não podem ser quebradas

- **Commit e push só quando o usuário pedir.** Deploy é feito pelo usuário no Coolify; antes de deploy com migração ele faz backup do SQLite.
- **Nunca commitar nem publicar** `resources/` (tem senhas de produção), `zabbix_actions_backup/` (e-mails de clientes), `Conversas/`, `VEREDITO_ARK_CHAMADOS.md` e o HTML do Gemini — todos ignorados pelo git.
- Nunca colocar tokens (ARK_ZABBIX_TOKEN, token da API do Zabbix) em código, docs ou chat.
- `git stash@{0}` "redesign-gemini (congelado)" fica intocado.
- Regras de negócio do chamado (auditoria imutável, só o responsável altera status/anota, encerrado bloqueia tudo, nada é excluído fisicamente) estão no README e nos testes; não afrouxar. Única exceção: o comando `zerar_chamados` (limpeza da fila inteira, só pelo terminal, com backup e confirmação); não criar outra forma de excluir.
- Dados do chamado e Ticket Bdesk: só o responsável atribuído ou Admin altera (regra no serviço, não só na tela).
- Catálogo (departamentos, classificações, status) em lote: JSON em `apps/tickets/data/` + `manage.py import_catalog` (simula sem `--apply`, só acrescenta). Não criar migração de dados para isso.
- Modais **não fecham ao clicar no fundo** (perda do que foi digitado); fecham por X, Cancelar ou Esc.

## Integração Zabbix

- Rota `POST /api/integracoes/zabbix/`, `Authorization: Bearer` contra `ARK_ZABBIX_TOKEN` (sem token → 503).
- Lógica em `apps/tickets/zabbix.py`; view `zabbix_webhook_view` em `apps/tickets/views.py`.
- Problema (`event_value=1`) cria chamado no SUPORTE GRC (dedup por `source` + `external_event_id`); recuperação (`0`) adiciona nota e grava `monitoring_resolved_at`, sem mudar status nem encerrar.
- Selo em `templates/tickets/partials/zabbix_badge.html` (vermelho ↓ queda / verde ↑ normalizado); ícone em SVG com tamanho inline para não depender do CSS.
- Zabbix de produção é **6.0.39**: webhook em JavaScript ES5 (Duktape). Docs, mídia importável e script da API em `docs/zabbix/`.
- Contexto completo e estado atual: `docs/HANDOFF.md`.

## Forma de trabalhar preferida

- Features maiores: brainstorming → spec em `docs/superpowers/specs/` → plano em `docs/superpowers/plans/` → um subagente por tarefa com revisão, revisão final.
- Verifique no navegador (preview) mudanças de front antes de dizer que estão prontas.
