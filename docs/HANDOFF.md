# Handoff — ARK Chamados (03/12/2026)

Estado do projeto ao fim da sessão de 03/12/2026. `main` em produção (Coolify), sincronizada com `origin/main`.

## O que foi entregue

### 1. Integração Zabbix → ARK (em produção e validada)

- O alerta de **problema** do Zabbix abre chamado no ARK, como já abria no Atrix pelo e-mail `Email-Default`:
  - departamento SUPORTE GRC, classificação INDISPONIBILIDADE;
  - código do cliente/designador/contato como "A IDENTIFICAR" (o operador identifica o cliente pelo host);
  - prioridade pela severidade (5/4 → Alta, 3 → Média, demais → Baixa);
  - "Contato" = hora do evento (fuso America/Sao_Paulo); selo laranja "Zabbix" na fila e no detalhe;
  - criado pelo usuário de sistema `zabbix@ark.local` (inativo, escondido da tela de usuários).
- A **recuperação** do mesmo `event_id` adiciona a nota "Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS." Não encerra o chamado.
- Reenvios não duplicam chamado nem nota.
- Validado em produção: chamado real ARK-03122026-00007, horário do contato bateu com o evento.
- Arquivos: `apps/tickets/zabbix.py`, `zabbix_webhook_view` em `apps/tickets/views.py`, migração `0006`, `docs/zabbix/` (README, `ark_media_type.js`, `ark_media_type.yaml` importável no Zabbix 6.0).

### 2. Configuração no Zabbix (feita via API com `docs/zabbix/add_ark_operations.py`)

- Mídia **ARK** (webhook) no usuário `AtendimentoSuporteN1`.
- As **76 ações ativas** cujo `Email-Default` vai para `AtendimentoSuporte` (as que abrem chamado no Atrix) receberam a operação ARK (mesmo passo do e-mail) e a operação de recuperação.
- As 9 ações que não abrem chamado no Atrix ficaram **sem** ARK; as 37 desativadas não foram tocadas.
- Backups de cada ação antes da mudança: `zabbix_actions_backup/<timestamp>/action-<id>.json` (fora do git; contém e-mails de clientes).
- O script roda em simulação por padrão; `--apply` aplica, `--report` gera CSV, `--remove-from IDS` retira o ARK.

### 3. Filtros de seleção múltipla (pedido do Darlan)

- Fila: status, prioridade, departamento, classificação e responsável aceitam vários valores (componente `.ark-multi` em `static/js/ark.js`).
- Visão Geral: vários departamentos, filtro de status e de tempo em aberto (>45min, >2h, >4h, >8h, >24h, >72h).
- Spec e plano: `docs/superpowers/specs/2026-12-03-zabbix-e-filtros-multiplos-design.md` e `docs/superpowers/plans/2026-12-03-zabbix-e-filtros-multiplos.md`.

### 4. Modais não fecham ao clicar fora

- Commit `4c81ad9`: clicar no fundo escuro não fecha mais nenhum modal (perdia-se o chamado em digitação). Fecham por X, Cancelar ou Esc.

## Pendências e lembretes

- [ ] Criar a macro global `{$ZABBIX.URL}` no Zabbix (Administration → General → Macros) para o chamado trazer o link do evento.
- [ ] Revogar o token da API do Zabbix usado pelo script (trafegou por HTTP).
- [ ] Excluir (exclusão lógica, Admin) os chamados de teste ARK-03122026-00006 e 00007, se ainda não foi feito.
- [ ] Acompanhar a primeira recuperação real virando nota no ARK; se não aparecer, ver o Action log do evento no Zabbix (Reports → Action log) e os logs do container.
- [ ] Opcional: o **Esc** ainda fecha os modais e também descarta o que foi digitado; avaliar se deve pedir confirmação.
- Quando a GMUD terminar e o Atrix sair, decidir se o `Email-Default` das ações é desligado (hoje ARK e Atrix recebem em paralelo).

## Como retomar

1. Ler `CLAUDE.md` (regras e comandos) e este arquivo.
2. `.\.venv\Scripts\python.exe manage.py test` deve passar (106 testes).
3. Mudanças no Zabbix: sempre rodar o script sem `--apply` primeiro e conferir a simulação.
