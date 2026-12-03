# Integração Zabbix + filtros múltiplos — design

Data: 2026-12-03 · Status: aguardando aprovação

Duas entregas independentes, nesta ordem:

1. **Integração Zabbix → ARK** (abertura automática de chamados pelo monitoramento proativo).
2. **Filtros de seleção múltipla** na fila e na Visão Geral (pedido do Darlan).

---

## Parte 1 — Integração Zabbix

### Por que

Hoje o Zabbix manda um e-mail de alerta para a caixa do suporte, e o Atrix transforma esse e-mail em chamado no **SUPORTE GRC**. O assunto do e-mail vira o título e o corpo vira a descrição. Na contingência da GMUD o Atrix sai do ar, e os alertas precisam continuar virando chamado no ARK, sem ninguém digitar.

### Como funciona hoje (o que vamos reproduzir)

- O título do e-mail é `CLI | <HOST> | <IP> - FALHA`, por exemplo `CLI | TELEBRAS.PGU.IPD.61979.693 | 10.168.228.198`.
- O corpo do e-mail traz host, problema, status, início e descrição.
- O operador usa o host para achar o cliente e o produto e então tabula o chamado: Código Cliente, Designador e o resto.

### Objetivos

- **Alerta de problema:** cria um chamado no ARK, já na fila, para todos, pelo auto-refresh.
- **Recuperação do mesmo evento:** só acrescenta uma nota "Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS". O chamado não é encerrado.
- **Reenvio do mesmo evento** (retentativa do Zabbix): não duplica o chamado.

### Fora do escopo / o que não fazer

- Não encerrar chamado automaticamente.
- Não tentar descobrir cliente ou designador a partir do host. Isso continua com o operador.
- Não ler a caixa de e-mail (abordagem C, descartada).
- Não criar API genérica de chamados para outros sistemas agora.

### Abordagens consideradas

| | Abordagem | Trade-off | Decisão |
|---|---|---|---|
| **A** | Uma rota de webhook. Uma mídia "ARK" no Zabbix envia o mesmo JSON no problema e na recuperação, e o ARK distingue os dois por `event_value`. | Jeito nativo do Zabbix: uma mídia e uma ação, com operações e operações de recuperação. | **Escolhida pelo usuário** |
| B | Duas rotas (`/problema/` e `/resolucao/`). | Mesmo resultado, com duas mídias ou dois scripts para manter no Zabbix. | Descartada |
| C | O ARK lê a caixa de e-mail como o Atrix. | Exige credencial da caixa e polling, e o parse do HTML é frágil. O e-mail não traz o ID do evento, então a resolução não acha o chamado. | Descartada |

### Contrato da rota

`POST /api/integracoes/zabbix/`

- **Autenticação:**
  - O token vem no cabeçalho `Authorization: Bearer <token>`.
  - O valor esperado está na variável de ambiente `ARK_ZABBIX_TOKEN` e é comparado em tempo constante.
  - Se a variável não estiver definida, a rota responde `503` (integração desligada).
  - Se o token estiver errado, responde `401`.
- **Sem CSRF e sem sessão:** a rota é `csrf_exempt` e só aceita POST com JSON.
- **Corpo:** os parâmetros da mídia, com os mesmos nomes da mídia do Discord que já existe:

| Campo | Macro Zabbix | Uso |
|---|---|---|
| `event_id` | `{EVENT.ID}` | **Obrigatório.** Chave de correlação problema↔recuperação e de deduplicação |
| `event_value` | `{EVENT.VALUE}` | **Obrigatório.** `1` = problema (cria), `0` = recuperação (nota) |
| `alert_subject` | `{ALERT.SUBJECT}` | Assunto do chamado (truncado ao tamanho do campo) |
| `alert_message` | `{ALERT.MESSAGE}` | Corpo da descrição |
| `host_name`, `host_ip` | `{HOST.NAME}`, `{HOST.IP}` | Descrição (e assunto se `alert_subject` vier vazio) |
| `event_name`, `trigger_description`, `event_opdata` | | Descrição |
| `event_nseverity`, `event_severity` | | Prioridade (abaixo) e descrição |
| `event_date`, `event_time` | `{EVENT.DATE}` `{EVENT.TIME}` | Hora do contato (`AAAA.MM.DD` + `HH:MM:SS`) |
| `event_recovery_date`, `event_recovery_time` | | Hora da resolução na nota |
| `trigger_id`, `event_tags`, `zabbix_url` | | Descrição (link para o evento) e metadados |

- **Respostas:**
  - `201 {"result":"created","protocol":"ARK-...","ticket_id":N}`: chamado criado.
  - `200 {"result":"duplicate","protocol":...}`: o evento já tinha chamado, que é devolvido sem criar outro.
  - `200 {"result":"note_added","protocol":...}`: nota de resolução incluída.
  - `200 {"result":"ignored","reason":"..."}`: recuperação de evento sem chamado no ARK, por exemplo um alerta disparado antes da integração existir. Volta 200 para o Zabbix não ficar reenviando, e o caso fica no log.
  - `400 {"error":"..."}`: JSON inválido, ou `event_id`/`event_value` ausentes ou fora do esperado.

### Chamado criado pelo alerta

- **Departamento:** SUPORTE GRC.
- **Classificação:** INDISPONIBILIDADE. É sempre essa, e o operador ajusta na tabulação. *(minha decisão)*
- **Prioridade pela gravidade:**
  - `event_nseverity` 5 (Disaster) ou 4 (High) → **Alta**.
  - 3 (Average) → **Média**.
  - 2, 1 ou 0 → **Baixa**.
- **Assunto:** `alert_subject`. Se vier vazio, `CLI | {host_name} | {host_ip} - {event_name}`.
- **Descrição:** `alert_message`, seguido de um bloco fixo com host, IP, problema, gravidade, início, ID do evento e link `{zabbix_url}/tr_events.php?triggerid=…&eventid=…`.
- **Código Cliente, Designador, Contato:** `A IDENTIFICAR`.
- **E-mail:** fica vazio. O formulário de edição continua exigindo esses campos, então a primeira edição do operador força a tabulação, que entra na auditoria como qualquer edição. *(minha decisão: vazio no e-mail em vez de texto inválido, para não quebrar validação de e-mail. Ver "Para o construtor".)*
- **Hora do contato:** `event_date` + `event_time`, no fuso `TIME_ZONE` do ARK (America/Sao_Paulo).
  - Se vier no futuro por diferença de relógio, usa a hora atual. *(minha decisão)*
  - Se não der para interpretar, também usa a hora atual e registra no metadado.
- **Origem:** o chamado guarda `source = "zabbix"` e `external_event_id = event_id`. Na fila e no detalhe aparece um selo "Zabbix".
- **Autor:** um usuário de sistema **"Zabbix (monitoramento)"**.
  - Fica inativo e sem senha utilizável, então não loga e não aparece nas listas de responsáveis.
  - É criado por migração de dados.
  - Ele é `created_by` e `actor` dos eventos de auditoria.
- **Auditoria:** o evento `CREATED` recebe nos metadados o payload recebido (sem o token) e a origem.

### Nota de resolução

- O chamado é localizado por `external_event_id = event_id`, considerando também chamados encerrados.
- É criado um `TicketEvent` do tipo `NOTE`, com ator Zabbix e o texto "Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS.", usando a hora de `event_recovery_date`/`event_recovery_time` ou a hora atual.
- A regra "só o responsável anota e o chamado precisa estar aberto" **não se aplica** a essa nota. Isso vale só para um serviço novo, separado (`add_system_note`). O `add_ticket_note` dos usuários continua igual.
- A nota entra mesmo com o chamado encerrado ou excluído (soft-delete). Fica só no histórico de auditoria.
- Se a recuperação chegar duas vezes para o mesmo evento, a segunda é ignorada (`result: duplicate`), comparando com uma nota de resolução já existente nos metadados.

### Modelo de dados

- Novos campos em `Ticket`:
  - `source` (CharField, choices `manual`/`zabbix`, default `manual`).
  - `external_event_id` (CharField, blank).
- Uma restrição única condicional garante no máximo um chamado por `(source, external_event_id)` quando o ID não é vazio. É isso que impede duplicata mesmo com dois POSTs simultâneos: o segundo cai no `IntegrityError` e devolve o existente.
- Migração com default `manual` para os chamados existentes, mais a migração de dados do usuário Zabbix.

### Entrega no Zabbix

- `docs/zabbix/ark_media_type.js`: script do webhook, que monta o JSON a partir de `value` e faz `HttpRequest` com o cabeçalho Bearer.
- `docs/zabbix/README.md`: passo a passo.
  - Criar a mídia "ARK" com os parâmetros da tabela, mais `ark_url` e `ark_token`.
  - Associar a mídia a um usuário do Zabbix.
  - Ligar a ação de proativo, com operação e operação de recuperação.
  - Testar pelo botão "Test" da mídia.

---

## Parte 2 — Filtros de seleção múltipla

### Por que

O Darlan precisa acompanhar vários recortes de uma vez, por exemplo SUPORTE GRC e SUPORTE GRC ISP juntos, ou só "Em aberto" e "Pendente cliente". Hoje cada filtro aceita um valor só.

### Fila de chamados (dashboard)

- **Passam a aceitar várias opções:** Status, Prioridade, Departamento Solucionador, Classificação e Responsável.
- Dentro de um mesmo filtro, as opções escolhidas se somam (OU). Entre filtros diferentes, todas valem ao mesmo tempo (E).
- No Status, os grupos ("Em Aberto (todos)", etc.) e os status específicos podem ser combinados.
- **Continuam com escolha única:** Ticket Bdesk (com, sem ou específico), as datas e a ordenação. *(minha decisão: no Bdesk a escolha múltipla não faz sentido)*
- **Componente:** um botão no lugar do `<select>`, com o texto "Todos" ou "N selecionados", que abre uma lista de caixas de marcar com busca e o botão "Limpar".
  - É feito em `ark.js`, sem biblioteca nova.
  - Por trás ficam checkboxes com o mesmo `name`, e a URL repete o parâmetro (`status=A&status=B`).
- **Compatibilidade:**
  - Nenhum valor ou `ALL` significa sem filtro.
  - Links antigos com valor único continuam funcionando.
- **Paginação e exportação:**
  - `filter_querystring` usa `urlencode(..., doseq=True)`.
  - A exportação CSV, que usa o mesmo `filter_state`, respeita as seleções.
- **Auto-refresh:**
  - Com uma lista aberta, a atualização automática pausa (`isUserBusyWithFilters`).
  - A troca fora de banda (OOB) da lista de responsáveis preserva os marcados.
  - "Limpar filtros" desmarca tudo.

### Visão Geral (Gestor/Admin)

- **Departamento:** escolha múltipla, com o mesmo componente da fila.
  - Com exatamente um marcado, a tabela detalha por classificação, como hoje.
  - Com nenhum ou vários marcados, detalha por departamento, só os escolhidos.
  - O cabeçalho mostra "Todos os departamentos", o nome do único escolhido ou "N departamentos".
- **Status:** escolha múltipla, com os mesmos grupos e status da fila.
- **Tempo em aberto:** escolha única. As faixas estão contidas umas nas outras, então só faz sentido marcar uma.
  - Opções: Qualquer · > 45 min · > 2 h · > 4 h · > 8 h · > 24 h · > 72 h.
  - Vale o mesmo tempo da coluna "Tempo Aberto" da fila: chamado aberto conta do contato até agora, chamado encerrado conta do contato ao encerramento. Cancelados entram pela mesma regra. *(minha decisão, para o número bater com o que o operador vê na fila)*
- Todos os KPIs, as faixas de SLA e as tabelas da Visão Geral são calculados sobre o recorte filtrado.

### Fora do escopo

- Filtro de tempo em aberto na fila principal (não foi pedido; é fácil acrescentar depois).
- Salvar filtros favoritos.

---

## Para o construtor (decisões tomadas por mim, a conferir)

1. **E-mail vazio nos chamados do Zabbix.** `contact_email` é `EmailField` sem `blank=True`, mas o ORM grava `""` sem chamar `full_clean`. Não precisa migração. Os formulários continuam obrigando o e-mail na edição.
2. **Classificação fixa INDISPONIBILIDADE**, mesmo em alertas de performance.
3. **Hora do Zabbix interpretada como America/Sao_Paulo** (é o fuso do servidor do Zabbix?).
4. **Tempo em aberto de chamados encerrados** usa contato→encerramento.
5. **Ticket Bdesk** continua com escolha única.

## Testes

- **Zabbix:**
  - Sem token ou com token errado.
  - Integração desligada.
  - Criação com mapeamento de prioridade e hora.
  - Duplicata por `event_id`.
  - Recuperação com nota, incluindo em chamado encerrado.
  - Recuperação sem chamado.
  - Recuperação repetida.
  - JSON inválido.
  - O chamado aparece na fila.
- **Filtros:**
  - Várias opções por filtro (OU) combinadas entre filtros (E).
  - Grupos de status combinados com status específicos.
  - Valor único legado.
  - Paginação e CSV preservando as seleções.
  - Visão Geral com vários departamentos (tabela por departamento) e com um só (tabela por classificação).
  - Visão Geral com status e com cada faixa de tempo em aberto.
- **Navegador:**
  - Componente de escolha múltipla com auto-refresh pausado.
  - POST simulado do Zabbix aparecendo para outro usuário em até 20 s.
