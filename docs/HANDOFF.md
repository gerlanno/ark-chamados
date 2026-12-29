# Handoff — ARK Chamados (atualizado em 04/12/2026)

Estado do projeto: `main` em produção no Coolify, sincronizada com `origin/main`. Último deploy conhecido: commit `ca9e228` (04/12/2026), com o catálogo importado; `1db1a75` (ordem alfabética dos departamentos) enviado para o deploy. Suíte: 148 testes.

## O que foi entregue

### 1. Integração Zabbix → ARK (em produção e validada)

- O alerta de **problema** do Zabbix abre chamado no ARK, como já abria no Atrix pelo e-mail `Email-Default`:
  - departamento SUPORTE GRC, classificação INDISPONIBILIDADE;
  - código do cliente/designador/contato como "A IDENTIFICAR" (o operador identifica o cliente pelo host);
  - prioridade pela severidade (5/4 → Alta, 3 → Média, demais → Baixa);
  - "Contato" = hora do evento (fuso America/Sao_Paulo);
  - criado pelo usuário de sistema `zabbix@ark.local` (inativo, escondido da tela de usuários).
- A **recuperação** do mesmo `event_id` adiciona a nota "Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS." e grava `monitoring_resolved_at`. Não muda o status nem encerra o chamado.
- **Selo de dois estados** (`templates/tickets/partials/zabbix_badge.html`), na fila e no detalhe:
  - bolinha vermelha com seta para baixo: queda, ainda sem normalização;
  - bolinha verde com seta para cima: normalizado no monitoramento (hora no tooltip; o operador confere e encerra).
  - Migração `0007` criou o campo e preencheu os chamados que já tinham a nota de resolução.
- Reenvios não duplicam chamado, nota nem a hora de normalização.
- Arquivos: `apps/tickets/zabbix.py`, `zabbix_webhook_view` em `apps/tickets/views.py`, migrações `0006` e `0007`, `docs/zabbix/` (README, `ark_media_type.js`, `ark_media_type.yaml` importável no Zabbix 6.0).

### 2. Configuração no Zabbix (feita via API com `docs/zabbix/add_ark_operations.py`)

- Mídia **ARK** (webhook) no usuário `AtendimentoSuporteN1`.
- As **76 ações ativas** cujo `Email-Default` vai para `AtendimentoSuporte` (as que abrem chamado no Atrix) receberam a operação ARK (mesmo passo do e-mail) e a operação de recuperação.
- As 9 ações que não abrem chamado no Atrix ficaram **sem** ARK; as 37 desativadas não foram tocadas.
- Backups de cada ação antes da mudança: `zabbix_actions_backup/<timestamp>/action-<id>.json` (fora do git; contém e-mails de clientes).
- O script roda em simulação por padrão; `--apply` aplica, `--report` gera CSV, `--remove-from IDS` retira o ARK.

### 3. Filtros de seleção múltipla (pedido do Darlan)

- Fila: status, prioridade, departamento, classificação e responsável aceitam vários valores (componente `.ark-multi` em `static/js/ark.js`).
- Botão **Todos** no painel: marca todas as opções (com busca, só as encontradas) para o operador desmarcar o que não quer; o rótulo mostra "Todos exceto X". Não marca os atalhos sobrepostos (grupos de status e "Atribuídos a mim"), senão desmarcar um status não excluiria nada.
- Visão Geral: vários departamentos, filtro de status e de tempo em aberto (>45min, >2h, >4h, >8h, >24h, >72h).
- Spec e plano: `docs/superpowers/specs/2026-12-03-zabbix-e-filtros-multiplos-design.md` e `docs/superpowers/plans/2026-12-03-zabbix-e-filtros-multiplos.md`.

### 4. Redesign Navy

- Paleta Navy a partir do Radix Colors (indigo/slate), fonte IBM Plex, menu lateral retrátil (lembra a escolha; drawer no celular), fila com largura total e sem rolagem horizontal de 390 a 1920 px.
- Novo chamado em blocos, prioridade em botões, atalhos `N`, `/` e `Ctrl+Enter`.
- Detalhe do chamado mais largo, painel de atendimento mais estreito; ordem: dados do chamado → assunto/descrição → abas; na aba Anotações, as registradas vêm antes do formulário.
- Crítica do operador, decisões e screenshots antes/depois: `docs/superpowers/specs/2026-12-03-redesign-navy-design.md`.

### 5. Visão Geral como página (`/visao-geral/`)

- Saiu do modal: página própria no menu lateral, só para Gestor e Admin (`overview_view`; requisição HTMX recebe só `partials/overview_content.html`).
- Painel: em aberto agora, sem responsável, alta prioridade, Zabbix em queda/normalizados, encerrados e SLA mediano; entradas × encerramentos no tempo (por hora/dia/semana conforme o período); idade dos abertos (atenção acima de 4 h, crítico acima de 24 h); departamentos por status; SLA dos encerrados; carga por responsável; principais classificações; tabelas detalhadas.
- Cálculos em `apps/tickets/analytics.py` (`build_overview_analytics`); cores dos gráficos validadas para daltonismo nos modos claro e escuro (`static/css/ark.css`, seção Visão Geral).
- Casca do app (menu lateral, cabeçalho, modais) virou `templates/tickets/app_shell.html`, usada pela fila e pela Visão Geral.

### 6. Regras e correções

- Modais não fecham ao clicar no fundo (perdia-se o chamado em digitação). Fecham por X, Cancelar ou Esc.
- **Dados do chamado e Ticket Bdesk** só são alterados pelo responsável atribuído ou por um Admin (antes qualquer usuário alterava). Quem não é responsável vê o aviso "Atribua o chamado a você para editar os dados e o Bdesk."
- **Desatribuir**: o responsável pode sair do chamado (botão "Atribuir a mim" vira "Desatribuir", com confirmação). O chamado volta para "Não atribuído", o status é mantido e a auditoria registra o evento de atribuição (`metadata.unassigned`). Só o próprio responsável desatribui; nem o Admin tira outra pessoa (`unassign_ticket` em `apps/tickets/services.py`).
- **Estáticos com hash no nome** em produção (`CompressedManifestStaticFilesStorage`): depois de cada deploy o navegador busca o CSS/JS novo, sem Ctrl+F5. Referencie sempre com `{% static %}`.

### Encerramento em lote do Zabbix (14/12/2026)

- Menu **Encerrar normalizados** (só Admin): `bulk_close_zabbix_tickets` em `apps/tickets/services.py`, tela em `partials/zabbix_bulk_close_modal.html`, rota `tickets/zabbix/encerrar-lote/`.
- Só chamados de origem Zabbix, abertos e com `monitoring_resolved_at`. Cada chamado é uma transação; o evento de encerramento registra "Encerramento em lote".
- Spec: `docs/superpowers/specs/2026-12-14-encerramento-em-lote-zabbix-design.md`.
- Analítico **Encerrados em lote** (`/encerrados-em-lote/`): `build_bulk_closed_report` em `analytics.py`, identifica o lote pelo evento de encerramento (`metadata.in_batch`). Spec: `docs/superpowers/specs/2026-12-14-analitico-encerrados-em-lote-design.md`.
- Na Visão Geral o SLA segue medido até o encerramento, então chamado encerrado em lote conta a espera; o analítico mostra a queda à parte.

### Bloqueio de abertura de chamados (29/12/2026)

- Menu **Abertura** (só Admin) liga e desliga: modelo `TicketOpeningSetting` (pk=1, migração `0009`), `is_ticket_opening_blocked()` e `set_ticket_opening_blocked()` em `services.py`. Sem registro = liberada.
- Bloqueia em `create_ticket` (serviço), nas views do modal/criação, no problema do Zabbix (`ignored`, 200) e no `add` do admin do Django. A recuperação do Zabbix continua anotando.
- Context processor `apps/tickets/context_processors.py` entrega `opening_blocked` às telas (botão, aviso, menu).
- **Depois do deploy a abertura continua liberada até o Admin bloquear** no menu.

### 7. Catálogo: 11 departamentos que faltavam

- Conferência da planilha "Ajustes ARK Chamados" (04/12/2026): os 58 departamentos da aba Departamentos estão cadastrados; 11 só apareciam na aba de status (COMPRAS, ENGENHARIA - PLANEJAMENTO, EQUIPE CAMPO - VISTORIA, FORNECEDOR, JURIDICO, NOC - TELEFONIA REPARO, NOC - TELEFONIA SERVICOS, PROJETOS, REDE EXTERNA, REDE EXTERNA - PLANEJAMENTO, SUPRIMENTOS).
- Entram pelo comando `import_catalog` com `apps/tickets/data/catalogo_2026-12-04.json` (status da planilha; encerramento provisório CONCLUIDO/OUTROS; abertura = lista padrão). Procedimento no README ("Atualizar o catálogo"). Importado em produção em 04/12/2026.
- Departamentos aparecem em ordem alfabética em todas as listas (migração `0008`); o campo `display_order` da carga da planilha não define mais a ordem e saiu do admin.
- A planilha é a forma simplificada do Atrix (status e substatus viram "STATUS | SUBSTATUS"). O Atrix (consulta da sessão "Duvidas Departamento-Classificações") serviu só de base para o que faltava na planilha: abertura/encerramento dos 11 novos e encerramento de quem estava com o provisório CONCLUIDO/OUTROS. Valores de teste do histórico ficaram de fora. Status de 6 departamentos sem status na planilha (SUPORTE ISP, INFRAESTRUTURA - IMPLANTACAO, OSP - CADASTRO, SUPRIMENTOS COTACAO PARCEIRO, COBRANCA, PRE VENDAS - LAST MILE) foram montados no formato "STATUS | SUBSTATUS": grupo igual ao da planilha para o mesmo substatus; senão pelo status do Atrix (On Hold = EM ESPERA; In Progress/Customer-Reply = EM PROGRESSO); sem nenhum dos dois, EM PROGRESSO (7 casos, revisar no admin se precisar).
- Não encontrados no Atrix (ficam com o padrão provisório): COMPRAS, ENGENHARIA - PLANEJAMENTO, EQUIPE CAMPO - VISTORIA, FORNECEDOR, PROJETOS, REDE EXTERNA - PLANEJAMENTO, SUPRIMENTOS, CMO - MIGRACAO, CLIENTE, OPERAÇÃO DE CAMPO B2B, COMPRAS B2B, S&OP, SESMT. Sem uso no Atrix: JURIDICO, OSP - LICENCIAMENTO, PRODUTOS, REVERSAO DE REAJUSTE.

## Pendências e lembretes

- [x] `import_catalog apps/tickets/data/catalogo_2026-12-04.json --apply` rodado em produção (04/12/2026).

- [ ] Criar a macro global `{$ZABBIX.URL}` no Zabbix (Administration → General → Macros) para o chamado trazer o link do evento.
- [ ] Revogar o token da API do Zabbix usado pelo script (trafegou por HTTP).
- [ ] Zerar a fila em produção antes de a operação valer: `python manage.py zerar_chamados` (simula) e depois `--apply` (faz backup, pede para digitar ZERAR). Apaga chamados, histórico, anotações e imagens; mantém usuários, catálogo e logs do servidor. Isso também limpa os chamados de teste ARK-03122026-00006 e 00007. Decidir se usa `--zerar-protocolo`.
- [ ] Opcional: o **Esc** ainda fecha os modais e também descarta o que foi digitado; avaliar se deve pedir confirmação.
- [ ] Opcional: filtro "Normalizados no Zabbix" na fila (o campo `monitoring_resolved_at` já existe).
- [ ] Opcional: anotações registradas em ordem de conversa (hoje a mais recente fica no topo).
- Quando a GMUD terminar e o Atrix sair, decidir se o `Email-Default` das ações é desligado (hoje ARK e Atrix recebem em paralelo).

## Como retomar

1. Ler `CLAUDE.md` (regras e comandos) e este arquivo.
2. `.\.venv\Scripts\python.exe manage.py test` deve passar (148 testes).
3. Mudanças no Zabbix: sempre rodar o script sem `--apply` primeiro e conferir a simulação.
4. Deploy com migração: o usuário faz backup do SQLite antes (`manage.py backup_sqlite`).
