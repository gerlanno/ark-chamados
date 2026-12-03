# Integração Zabbix + filtros múltiplos — plano de implementação

> **Para agentes:** SUB-SKILL OBRIGATÓRIA: use superpowers:subagent-driven-development (recomendado) ou superpowers:executing-plans para executar este plano tarefa a tarefa. Os passos usam checkbox (`- [ ]`) para acompanhamento.

**Objetivo:** Fazer o Zabbix abrir chamados no ARK e anotar a resolução, e permitir seleção múltipla nos filtros da fila e da Visão Geral.

**Arquitetura:**
- Uma rota JSON (`POST /api/integracoes/zabbix/`) autenticada por token chama um módulo `apps/tickets/zabbix.py`. Esse módulo reaproveita `create_ticket` e um novo `add_system_note`.
- A correlação entre problema e resolução usa dois campos novos em `Ticket`: `source` e `external_event_id`, com restrição única.
- Os filtros passam a aceitar listas: `getlist` no backend e um componente de caixas de marcar em `ark.js`, sem biblioteca nova.

**Stack:** Django 5, HTMX 2, Tailwind 3 (`npm run build:css`), SQLite. Testes com `python manage.py test apps.tickets` (venv em `.venv/Scripts/python.exe`).

**Spec:** `docs/superpowers/specs/2026-12-03-zabbix-e-filtros-multiplos-design.md`

## Restrições globais

- Rota: `POST /api/integracoes/zabbix/`, `csrf_exempt`, só JSON. Token em `Authorization: Bearer <token>`, comparado com `settings.ARK_ZABBIX_TOKEN` (env `ARK_ZABBIX_TOKEN`) via `hmac.compare_digest`.
- Respostas da rota:
  - variável vazia → `503`;
  - token errado → `401`;
  - corpo inválido → `400 {"error": ...}`;
  - chamado criado → `201 {"result":"created","protocol","ticket_id"}`;
  - repetição → `200 {"result":"duplicate","protocol","ticket_id"}`;
  - nota → `200 {"result":"note_added","protocol","ticket_id"}`;
  - sem chamado → `200 {"result":"ignored","reason"}`.
- Chamado Zabbix:
  - departamento `SUPORTE GRC`, classificação `INDISPONIBILIDADE`;
  - `client_code`, `designator` e `contact_info` = `A IDENTIFICAR`, `contact_email` = `""`, `bdesk_ticket` = `""`;
  - prioridade: nseverity 5/4 → `Alta`, 3 → `Média`, 2/1/0 → `Baixa`.
- Texto da nota: `Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS.`
- Usuário de sistema: e-mail `zabbix@ark.local`, nome `Zabbix (monitoramento)`, `is_active=False`, senha inutilizável.
- Faixas de tempo em aberto (Visão Geral): `""` Qualquer, `45m` 2700, `2h` 7200, `4h` 14400, `8h` 28800, `24h` 86400, `72h` 259200 (segundos, comparação `>`).
- Filtros multivalor na fila: `status`, `priority`, `solver_department`, `classification`, `assignee`. Continuam com escolha única: `bdesk`, `date_from`, `date_to`, `sort`, `q`.
- Não fazer commit sem o usuário pedir. Os passos "Commit" abaixo só valem se o usuário autorizar; senão, pule.
- Não mexer em `resources/`, `stash@{0}` nem `data/backups/redesign-gemini.patch`.

## Foco de revisão

1. **Macros não resolvidas:** o Zabbix envia o texto literal `{EVENT.RECOVERY.DATE}` na mensagem de problema. Qualquer valor que comece com `{` e termine com `}` deve ser tratado como vazio, sem quebrar a data nem a descrição. *(teste na Tarefa 2)*
2. **Tipos e textos longos:** `event_value` e `event_nseverity` podem chegar como string (`"1"`) ou número. Gravidade ausente ou inválida vira `Média` (decisão minha). `alert_subject` com mais de 200 caracteres é truncado. *(teste na Tarefa 2)*
3. **POST duplicado simultâneo:** quando dois POSTs do mesmo evento chegam juntos, o segundo bate no `IntegrityError` e deve devolver `duplicate`, nunca 500. *(teste na Tarefa 2, com o `IntegrityError` forçado)*
4. **Links antigos:** URLs com valor único (`?status=Aberto`) e com `ALL` continuam filtrando igual. *(teste na Tarefa 5)*
5. **Atualização automática:** com a lista de seleção aberta, a atualização pausa; a troca OOB do responsável mantém os itens marcados. *(teste na Tarefa 5 e checagem no navegador na Tarefa 6)*

---

## Parte 1 — Zabbix

### Tarefa 1: Campos de origem e usuário de sistema

**Arquivos:**
- Modificar: `apps/tickets/models.py` (classe `Ticket`)
- Criar: `apps/tickets/migrations/0006_ticket_source_external_event.py`
- Testes: `apps/tickets/tests.py` (nova classe `ZabbixIntegrationTests`)

**Interfaces:**
- Produz:
  - `Ticket.Source` (TextChoices: `MANUAL="manual","Manual"`, `ZABBIX="zabbix","Zabbix"`);
  - `Ticket.source` CharField(max_length=20, default `manual`, db_index);
  - `Ticket.external_event_id` CharField(max_length=64, blank, default "");
  - `UniqueConstraint(fields=["source","external_event_id"], condition=~Q(external_event_id=""), name="uniq_ticket_source_external_event")`;
  - usuário `zabbix@ark.local` criado pela migração.

- [ ] **Passo 1: Testes que falham**

```python
class ZabbixIntegrationTests(TestCase):
    def test_zabbix_system_user_exists_and_cannot_login(self):
        u = User.objects.get(email="zabbix@ark.local")
        self.assertEqual(u.name, "Zabbix (monitoramento)")
        self.assertFalse(u.is_active)
        self.assertFalse(u.has_usable_password())

    def test_existing_tickets_default_to_manual_source(self):
        # criar chamado via create_ticket (helper igual ao de ContingencyProtocolAndContactAtTests)
        self.assertEqual(t.source, Ticket.Source.MANUAL)
        self.assertEqual(t.external_event_id, "")

    def test_same_zabbix_event_cannot_have_two_tickets(self):
        # t1.source=ZABBIX, external_event_id="123", save(); t2 idem → IntegrityError
```

- [ ] **Passo 2:** `python manage.py test apps.tickets.tests.ZabbixIntegrationTests`. Deve falhar com `User.DoesNotExist` / `AttributeError`.
- [ ] **Passo 3:** Acrescentar os campos e a constraint ao modelo. Escrever a migração 0006:
  - `dependencies = [("tickets","0005_..."), ("accounts","0002_alter_user_role")]`;
  - `AddField` x2 e `AddConstraint`;
  - `RunPython` que cria o usuário com `apps.get_model("accounts","User")`, `get_or_create(email=...)`, `password=make_password(None)`, `is_active=False` e `role="user"`. O reverse é noop.
- [ ] **Passo 4:** `python manage.py makemigrations --check --dry-run` não acusa nada; os testes da classe passam.
- [ ] **Passo 5:** Commit (`feat: campos de origem externa e usuário de sistema Zabbix`).

### Tarefa 2: Regras da integração (`zabbix.py` + nota de sistema)

**Arquivos:**
- Modificar: `apps/tickets/services.py` (nova `add_system_note`)
- Criar: `apps/tickets/zabbix.py`
- Testes: `apps/tickets/tests.py` (`ZabbixIntegrationTests`)

**Interfaces:**
- Consome: `create_ticket(...)` (services.py:125), campos da Tarefa 1.
- Produz:
  - `add_system_note(*, ticket: Ticket, actor: User, text: str, metadata: dict | None = None) -> TicketEvent`: cria um `TicketEvent` NOTE sem checar responsável, encerramento ou exclusão.
  - `get_zabbix_user() -> User` (busca por `zabbix@ark.local`).
  - `priority_from_severity(raw) -> str`.
  - `parse_zabbix_datetime(date_str: str, time_str: str) -> datetime | None`: formato `AAAA.MM.DD` + `HH:MM:SS`, aware em `TIME_ZONE`; devolve `None` se vazio, macro ou inválido.
  - `@dataclass ZabbixResult(result: str, ticket: Ticket | None = None, reason: str = "")`.
  - `class ZabbixPayloadError(ValueError)`.
  - `handle_zabbix_event(payload: dict) -> ZabbixResult`.

- [ ] **Passo 1: Testes que falham** (payload de exemplo baseado no e-mail real: host `CLI | TELEBRAS.PGU.IPD.61979.693`, IP `10.168.228.198`, `event_date="2026.12.03"`, `event_time="07:16:31"`, `event_nseverity="4"`, `event_value="1"`, `event_id="9001"`, `event_recovery_date="{EVENT.RECOVERY.DATE}"`)

```python
def test_problem_creates_ticket_in_suporte_grc(self):
    r = handle_zabbix_event(payload)
    self.assertEqual(r.result, "created")
    t = r.ticket
    self.assertEqual(t.solver_department.name, "SUPORTE GRC")
    self.assertEqual(t.classification, "INDISPONIBILIDADE")
    self.assertEqual(t.priority, Ticket.Priority.HIGH)
    self.assertEqual((t.client_code, t.designator, t.contact_info, t.contact_email), ("A IDENTIFICAR",)*3 + ("",))
    self.assertEqual((t.source, t.external_event_id), (Ticket.Source.ZABBIX, "9001"))
    self.assertEqual(timezone.localtime(t.contact_at).strftime("%d/%m/%Y %H:%M:%S"), "03/12/2026 07:16:31")
    self.assertEqual(t.created_by.email, "zabbix@ark.local")
    self.assertIn("10.168.228.198", t.description)
    self.assertNotIn("{EVENT.", t.description)

def test_severity_mapping(self):  # 5,4→Alta 3→Média 2,1,0→Baixa; "", "x", None→Média
def test_subject_falls_back_and_is_truncated(self):  # alert_subject vazio → "CLI | host | ip - event_name"; 300 chars → len 200
def test_future_or_unparseable_event_time_uses_now(self):
def test_repeated_problem_returns_duplicate(self):  # 2ª chamada: result "duplicate", mesmo ticket, Ticket.count()==1
def test_concurrent_duplicate_integrity_error_returns_duplicate(self):
    # patch apps.tickets.zabbix.create_ticket com side_effect que cria o ticket do evento e levanta IntegrityError → "duplicate"
def test_recovery_adds_note_even_without_assignee(self):
    # problem, depois recovery (event_value "0", recovery_date "2026.12.03", recovery_time "08:02:10")
    # → "note_added"; último evento NOTE com actor zabbix e message
    # "Problema resolvido pelo monitoramento em 03/12/2026 08:02:10."
def test_recovery_on_closed_ticket_still_adds_note(self):
def test_repeated_recovery_returns_duplicate(self):  # só 1 nota
def test_recovery_without_ticket_is_ignored(self):
def test_invalid_payload_raises(self):  # sem event_id; event_value "7" → ZabbixPayloadError
```

- [ ] **Passo 2:** Rodar `ZabbixIntegrationTests`; devem falhar com `ImportError`.
- [ ] **Passo 3:** Implementar `add_system_note` em services.py:
  - `actor_name=actor.name`;
  - `metadata` recebido mais `{"system": True}`.
- [ ] **Passo 4:** Implementar `zabbix.py`.
  - **Normalização:**
    - todo valor passa por `_clean(v)`: `str(v).strip()`, e vira `""` se for `{...}`;
    - `event_id` vazio → `ZabbixPayloadError`;
    - `event_value` fora de `{"0","1"}` → `ZabbixPayloadError`.
  - **Problema:**
    - busca `Ticket.objects.filter(source=ZABBIX, external_event_id=...)`; se existir, devolve `duplicate`;
    - senão chama `create_ticket(...)` com `contact_at` = hora parseada; se essa hora for `None` ou estiver no futuro, usa `timezone.now()`;
    - depois `Ticket.objects.filter(pk=...).update(source=..., external_event_id=...)`, tudo dentro de `transaction.atomic()`;
    - `IntegrityError` → refaz a busca e devolve `duplicate`.
  - **Payload na auditoria:** grava o payload recebido em `metadata["zabbix"]` do evento CREATED, com `update` do TicketEvent.
  - **Resolução:**
    - procura o chamado, incluindo excluídos e encerrados; se não houver, devolve `ignored` com `reason="evento sem chamado no ARK"`;
    - se já existir um NOTE com `metadata__zabbix_recovery=True`, devolve `duplicate`;
    - senão chama `add_system_note(..., metadata={"zabbix_recovery": True, "event_id": ...})`.
  - **Descrição:**
    - `alert_message` (ou `event_name`), seguido de uma linha em branco e de um bloco `--- Zabbix ---`;
    - o bloco traz uma linha por campo não vazio: Host, IP, Problema, Gravidade, Início, Dados, Tags, ID do evento e Link;
    - o link é `{zabbix_url}/tr_events.php?triggerid={trigger_id}&eventid={event_id}`, só se `zabbix_url` e `trigger_id` existirem.
  - **Departamento:** `Department.objects.get(name="SUPORTE GRC")`.
- [ ] **Passo 5:** Rodar os testes da classe; todos passam.
- [ ] **Passo 6:** Commit (`feat: regras da integração Zabbix e nota de sistema`).

### Tarefa 3: Rota HTTP do webhook

**Arquivos:**
- Modificar: `config/settings.py` (acrescentar `ARK_ZABBIX_TOKEN = os.environ.get("ARK_ZABBIX_TOKEN", "").strip()`)
- Modificar: `apps/tickets/views.py` (nova `zabbix_webhook_view`)
- Modificar: `apps/tickets/urls.py` (`path("api/integracoes/zabbix/", views.zabbix_webhook_view, name="zabbix_webhook")`)
- Testes: `apps/tickets/tests.py` (`ZabbixWebhookViewTests`)

**Interfaces:**
- Consome: `handle_zabbix_event`, `ZabbixPayloadError`, `ZabbixResult` (Tarefa 2).
- Produz: `tickets:zabbix_webhook`.

- [ ] **Passo 1: Testes que falham** (usar `self.client.post(url, data=json.dumps(p), content_type="application/json", HTTP_AUTHORIZATION="Bearer tok")` com `@override_settings(ARK_ZABBIX_TOKEN="tok")`)

```python
def test_disabled_when_token_not_configured(self):  # ARK_ZABBIX_TOKEN="" → 503
def test_rejects_missing_or_wrong_token(self):      # sem header e "Bearer x" → 401, Ticket.count()==0
def test_rejects_get(self):                          # GET → 405
def test_bad_json_returns_400(self):                 # data="não é json" → 400 com "error"
def test_problem_returns_201_with_protocol(self):    # 201, json["result"]=="created", protocol começa com "ARK-"
def test_duplicate_and_recovery_return_200(self):    # 2º POST → "duplicate"; recovery → "note_added"
def test_created_ticket_shows_in_queue_for_logged_user(self):
    # após 201, usuário comum logado GET tickets:ticket_list → contém protocol
```

- [ ] **Passo 2:** Rodar; deve falhar com `NoReverseMatch`.
- [ ] **Passo 3:** Implementar a view com `@csrf_exempt` e `@require_POST`.
  - Sem token configurado → 503 `{"error":"integração Zabbix desativada"}`.
  - Para o 401, compara `request.headers.get("Authorization","")` com `f"Bearer {token}"` via `hmac.compare_digest`.
  - `json.loads(request.body)`; se não for `dict` ou der `ValueError` → 400.
  - `ZabbixPayloadError` → 400 com a mensagem.
  - `created` → 201; os demais → 200.
  - Registrar `logger.info` com o resultado e o event_id. Não registrar o token.
- [ ] **Passo 4:** Rodar `ZabbixWebhookViewTests` e `ZabbixIntegrationTests`; tudo passa.
- [ ] **Passo 5:** Commit (`feat: rota POST /api/integracoes/zabbix/`).

### Tarefa 4: Selo "Zabbix" e material de configuração

**Arquivos:**
- Modificar: `templates/tickets/partials/ticket_table.html` (ao lado do protocolo, depois do selo Bdesk)
- Modificar: `templates/tickets/partials/ticket_detail_modal.html` (junto do protocolo no cabeçalho)
- Criar: `docs/zabbix/ark_media_type.js`, `docs/zabbix/README.md`
- Testes: `apps/tickets/tests.py` (`ZabbixWebhookViewTests`)

- [ ] **Passo 1: Teste que falha**

```python
def test_zabbix_badge_in_list_and_detail(self):
    # chamado zabbix + chamado manual; ticket_list contém 'data-source-badge="zabbix"' exatamente 1 vez;
    # ticket_detail do zabbix contém 'data-source-badge="zabbix"'
```

- [ ] **Passo 2:** Rodar; deve falhar.
- [ ] **Passo 3:** Selo: `{% if t.source == 'zabbix' %}<span data-source-badge="zabbix" class="rounded-md bg-orange-50 border border-orange-200 px-2 py-0.5 text-[11px] font-semibold text-orange-700">Zabbix</span>{% endif %}`. No detalhe, o mesmo trecho com `ticket.`.
- [ ] **Passo 4:** `npm run build:css`. Depois rodar os testes, que devem passar.
- [ ] **Passo 5:** Escrever `docs/zabbix/ark_media_type.js`, um script de webhook para o **Zabbix 6.0.39**, que é a versão em produção. Usar só a API de webhook do 6.0: `HttpRequest` com `addHeader`, `post` e `getStatus`, e `Zabbix.log`. Não usar recursos do 6.2+ nem do 7.x. O README também deve citar a versão 6.0.
  - `var p = JSON.parse(value)`;
  - monta o corpo com todos os parâmetros da tabela do spec, exceto `ark_url` e `ark_token`;
  - cria `new HttpRequest()`, define `Content-Type: application/json` e `Authorization: Bearer ` + `p.ark_token`;
  - faz `post(p.ark_url, JSON.stringify(body))`;
  - se `getStatus()` não for 200 nem 201, lança erro com o status e a resposta;
  - retorna `"OK"`.
- [ ] **Passo 6:** Escrever `docs/zabbix/README.md` com quatro passos:
  - criar a mídia "ARK" (tipo Webhook), com os parâmetros, `ark_url` e `ark_token`, e colar o script;
  - criar um usuário do Zabbix com essa mídia;
  - na ação do proativo, incluir a operação e a operação de recuperação usando a mídia ARK;
  - testar com o botão Test, usando `event_value=1` e depois `0`.
  
  Incluir também como definir `ARK_ZABBIX_TOKEN` no Coolify e gerar o valor com `python -c "import secrets;print(secrets.token_urlsafe(32))"`.
- [ ] **Passo 7:** Commit (`feat: selo Zabbix e guia de configuração da mídia`).

---

## Parte 2 — Filtros múltiplos

### Tarefa 5: Backend dos filtros multivalor (fila + CSV)

**Arquivos:**
- Modificar: `apps/tickets/filters.py`, `apps/tickets/views.py:57-95` (`_build_filter_state`, `_build_list_context`)
- Modificar: `templates/tickets/partials/export_csv_modal.html:23-32` (um hidden por valor nas chaves multivalor)
- Modificar: os templates que comparam `filter_state.<chave> == x` nas chaves multivalor, passando a usar `x in filter_state.<chave>`: `dashboard.html` e `assignee_filter_select.html`. Quem vira componente na Tarefa 6 é ajustado lá.
- Testes: `apps/tickets/tests.py` (`MultiValueFilterTests`)

**Interfaces:**
- Produz:
  - `MULTI_VALUE_FILTER_KEYS = ("status","priority","solver_department","classification","assignee")`, em filters.py;
  - `get_multi(params, key) -> list[str]`: aceita QueryDict (`getlist`) ou dict (valor lista ou str); descarta vazios e `ALL`; remove duplicatas mantendo a ordem;
  - `status_q(values: list[str]) -> Q | None`: OU entre grupos (`__GROUP_OPEN__`, `__GROUP_PROGRESS__`, `__GROUP_DONE__`) e `Q(status=s)`; devolve `None` se a lista vier vazia;
  - `_build_filter_state` devolve listas nas chaves multivalor (`[]` = sem filtro) e str nas demais;
  - `filter_querystring` usa `urlencode(..., doseq=True)`.

- [ ] **Passo 1: Testes que falham**

```python
def test_two_departments_are_ored(self):        # ?solver_department=A&solver_department=B → chamados de A e B, não C
def test_filters_are_anded_across_keys(self):   # dept A+B & priority Alta → só Alta de A/B
def test_status_group_combined_with_specific(self):  # __GROUP_OPEN__ + "EM ESPERA |PENDENTE CLIENTE"
def test_assignee_me_and_unassigned_together(self):
def test_legacy_single_value_and_ALL_still_work(self):  # ?status=Aberto ; ?status=ALL
def test_pagination_querystring_keeps_all_values(self): # 21+ chamados; ctx filter_querystring contém os dois solver_department
def test_csv_export_respects_multi_department(self):   # admin; export_csv com 2 depts → linhas só deles
def test_oob_assignee_select_keeps_checked_values(self):
    # GET ticket_list include_kpis=1 com assignee=__ME__&assignee=__UNASSIGNED__ → html OOB marca os dois
```

- [ ] **Passo 2:** Rodar; os novos testes devem falhar.
- [ ] **Passo 3:** Implementar `get_multi` e `status_q`, e reescrever os blocos de status, prioridade, departamento, classificação e responsável em `filter_tickets_queryset`.
  - Cada filtro é um OU dentro da chave.
  - Departamento: ids numéricos → `solver_department_id__in`; nomes → `solver_department__name__in`.
  - Responsável: `__ME__` e `__UNASSIGNED__` entram como `Q` no mesmo OU.
- [ ] **Passo 4:** Ajustar `_build_filter_state`, o querystring e o modal de exportação, e trocar as comparações nos templates por `in`.
- [ ] **Passo 5:** Rodar a suíte completa `python manage.py test`. Tudo verde, inclusive os testes antigos de filtro.
- [ ] **Passo 6:** Commit (`feat: filtros de seleção múltipla no backend da fila`).

### Tarefa 6: Componente de seleção múltipla na fila

**Arquivos:**
- Criar: `templates/tickets/partials/multi_select_filter.html`
- Modificar: `templates/tickets/dashboard.html` (Status, Prioridade, Departamento, Classificação), `templates/tickets/partials/assignee_filter_select.html` (passa a usar o componente; mantém `id="assigneeFilter"` e o OOB)
- Modificar: `static/js/ark.js`, `static/css/ark.css`, `static/css/tailwind.css` (rebuild)

**Interfaces:**
- Consome: as listas de `filter_state` da Tarefa 5.
- Produz o partial `{% include "tickets/partials/multi_select_filter.html" with field_id="statusFilter" name="status" label_all="Todos os status" options=... selected=filter_state.status %}`.
  - `options` é uma lista de pares `(valor, rótulo)`; as views montam essas listas em `_build_filter_options`, por exemplo `status_choices` com os três grupos primeiro.
  - Marcação: `<div id="{{field_id}}" class="ark-multi" data-label-all="…">`, contendo um `<button type="button" class="ark-multi-toggle">` e um `<div class="ark-multi-panel hidden">` com campo de busca, botão "Limpar" e um `<label><input type="checkbox" name="{{name}}" value="…">rótulo</label>` por opção.
  - O texto do botão é o `label_all`, o rótulo da opção (com 1 marcada) ou "N selecionados".

- [ ] **Passo 1:** Criar o partial e trocar os quatro `<select>` e o de responsável.
  - Os checkboxes ficam dentro de `#filtersForm`, então o `change` existente dispara o HTMX sozinho.
- [ ] **Passo 2:** Em `ark.js`:
  - abrir e fechar o painel (fecha com clique fora e com Esc);
  - busca local esconde os `label` que não batem;
  - "Limpar" desmarca e dispara `change` no form;
  - o texto do botão é atualizado no `change` e após `htmx:afterSwap` (OOB).
  - **Atualização automática:**
    - `isUserBusyWithFilters()` também retorna `true` se houver `.ark-multi-panel` aberto;
    - acrescentar `'assigneeFilter'` ao foco por `closest('.ark-multi')`.
  - **"Limpar filtros":** remover os ids antigos de `<select>` da lista e desmarcar todos os `.ark-multi input[type=checkbox]` do form.
  - Atualizar também o trecho `statusSelect` (ark.js:491), que hoje lê `#statusFilter` como `<select>`: ajustá-lo para o componente.
- [ ] **Passo 3:** Rodar `npm run build:css` e a suíte completa (verde).
- [ ] **Passo 4: Verificação no navegador** (config `ark-teste` do `.claude/launch.json`, usuários do `test_creds.json`):
  - (a) marcar 2 departamentos → a fila mostra os dois e o botão diz "2 selecionados";
  - (b) com o painel aberto por mais de 20 s, nenhuma requisição de atualização (aba Network);
  - (c) depois de fechar, a atualização volta e as marcações continuam;
  - (d) página 2 com seleção múltipla mantém a seleção;
  - (e) "Limpar filtros" zera tudo;
  - (f) Exportar CSV com seleção → o modal mostra a contagem filtrada correta;
  - (g) console sem erros.
- [ ] **Passo 5:** Commit (`feat: componente de seleção múltipla nos filtros da fila`).

### Tarefa 7: Visão Geral — vários departamentos, status e tempo em aberto

**Arquivos:**
- Modificar: `apps/tickets/analytics.py` (`build_overview_analytics`), `apps/tickets/views.py:684-709` (`overview_modal_view`), `templates/tickets/partials/overview_modal.html`
- Testes: `apps/tickets/tests.py` (`OverviewFilterTests`)

**Interfaces:**
- Consome: `get_multi`, `status_q` (Tarefa 5); partial `multi_select_filter.html` (Tarefa 6).
- Produz:
  - `OPEN_AGE_OPTIONS: list[tuple[str, str, int | None]]` em analytics.py, com os valores das Restrições globais (chave, rótulo, segundos);
  - `build_overview_analytics(*, department_ids: list[int] | None = None, statuses: list[str] | None = None, open_age: str = "", date_from: str = "", date_to: str = "") -> dict`;
  - o dicionário devolvido troca `selected_department` por `selected_departments: list[Department]` e ganha `single_department: Department | None` (preenchido quando há exatamente 1), `statuses` e `open_age`.
  - Parâmetros GET: `department` (repetido), `status` (repetido), `open_age`.

- [ ] **Passo 1: Testes que falham**

```python
def test_two_departments_breakdown_by_department(self):  # department=A&department=B → department_rows só A e B; single_department None
def test_one_department_breakdown_by_classification(self):  # single_department == A
def test_status_filter(self):                     # status=__GROUP_DONE__ → total == encerrados
def test_open_age_over_2h(self):
    # aberto com contact_at now-3h (entra), aberto now-1h (fora), encerrado com contato→encerramento 5h (entra), 30min (fora)
def test_open_age_45m_boundary(self):             # exatamente 45 min não entra (> estrito)
def test_unknown_open_age_is_ignored(self):       # open_age="xyz" → sem filtro
def test_overview_modal_renders_filters(self):    # gestor GET com 2 depts → 200, html contém "2 departamentos"
```

- [ ] **Passo 2:** Rodar; os novos testes devem falhar.
- [ ] **Passo 3:** Implementar.
  - Departamentos filtram com `solver_department_id__in`; status com `status_q`.
  - O tempo em aberto é filtrado em Python, depois de `list(qs)`, com `t.open_duration_seconds > secs`.
  - O `open_age` mantém a chave para re-renderizar o select.
- [ ] **Passo 4:** Atualizar a view (`get_multi` para `department`/`status`; ids não numéricos são ignorados) e o template:
  - componente múltiplo para Departamento e Status;
  - `<select name="open_age">` com as opções;
  - cabeçalho e tabela usam `single_department` no lugar de `selected_department`;
  - cabeçalho com "Todos os departamentos", o nome do único ou "N departamentos".
  - O form da Visão Geral continua com `hx-trigger="change"`. O componente precisa funcionar dentro do modal: o clique fora fecha só o painel, não o modal.
- [ ] **Passo 5:** Rodar `npm run build:css` e a suíte completa (verde).
- [ ] **Passo 6:** Commit (`feat: Visão Geral com vários departamentos, status e tempo em aberto`).

### Tarefa 8: Verificação final ponta a ponta

- [ ] **Passo 1:** Rodar `python manage.py test` (suíte inteira verde) e `python manage.py makemigrations --check --dry-run` (sem pendências).
- [ ] **Passo 2:** Subir o servidor `ark-teste` com `ARK_ZABBIX_TOKEN` definido na env da config. Fazer o POST do problema com `curl`, como no exemplo do README, e conferir:
  - o usuário A, logado, vê o chamado com o selo Zabbix em até 20 s;
  - o POST da recuperação cria a nota no histórico;
  - o POST repetido devolve `duplicate`.
- [ ] **Passo 3:** Na Visão Geral, com usuário gestor (criar no banco de rascunho se não existir), combinar 2 departamentos, status e ">2 h", e conferir os números contra a fila.
- [ ] **Passo 4:** Relatar o resultado ao usuário e perguntar sobre commit/push.
