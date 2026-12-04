# Integração Zabbix → ARK Chamados

O alerta de **problema** do proativo abre um chamado no **SUPORTE GRC**, com o selo "Zabbix" na fila e no detalhe: **bolinha vermelha com seta para baixo** enquanto o problema está ativo.
O alerta de **recuperação** do mesmo evento acrescenta uma nota de resolução no histórico, grava a hora da normalização e troca o selo para **bolinha verde com seta para cima** (a hora aparece no tooltip). O chamado não é encerrado e o status não muda: o operador confere e encerra.

- Versão do Zabbix em produção: **6.0.39**. O script `ark_media_type.js` usa só a API de webhook do **Zabbix 6.0** (`HttpRequest` com `addHeader`, `post` e `getStatus`, e `Zabbix.log`, em JavaScript ES5). Não use recursos do 6.2+ nem do 7.x.
- Rota no ARK: `POST https://<endereço-do-ark>/api/integracoes/zabbix/` (com a barra no final).
- Autenticação: cabeçalho `Authorization: Bearer <token>`, comparado com a variável de ambiente `ARK_ZABBIX_TOKEN`.

## Antes de começar: token no ARK (Coolify)

1. Gere um valor aleatório:

   ```bash
   python -c "import secrets;print(secrets.token_urlsafe(32))"
   ```

2. No Coolify, abra a aplicação do ARK → **Environment Variables** → adicione `ARK_ZABBIX_TOKEN` com o valor gerado (marque como segredo, se a opção existir) → salve e faça **Redeploy**.
3. Guarde o valor só no Coolify e no parâmetro `ark_token` da mídia (passo 1). Não coloque o token em documentação, chamados ou chat.

Sem `ARK_ZABBIX_TOKEN`, a rota responde `503` (integração desligada). Para trocar o token, altere nos dois lugares.

## Antes de começar: fuso horário do Zabbix

O Zabbix envia data e hora do evento (`{EVENT.DATE}`/`{EVENT.TIME}` e `{EVENT.RECOVERY.DATE}`/`{EVENT.RECOVERY.TIME}`) **sem fuso**. O ARK interpreta esses valores no fuso dele, `America/Sao_Paulo` (horário de Brasília).

- Confirme que o servidor Zabbix (e o fuso do frontend/usuário que gera os alertas) está em **America/Sao_Paulo**.
- Se o Zabbix estiver em **UTC**, os horários chegam 3 horas adiantados: o "Contato" do chamado cai no futuro e o ARK usa a **hora do recebimento** no lugar da hora do evento; e a nota "Problema resolvido pelo monitoramento em …" sai **3 horas deslocada**.
- No teste (passo 4), confira que o **Contato** do chamado criado bate com a data/hora do evento enviado.

## 1. Criar a mídia "ARK" (tipo Webhook)

**Atalho:** importe [`ark_media_type.yaml`](ark_media_type.yaml) em **Administration → Media types → Import** (formato do Zabbix 6.0). Ele cria a mídia com o script, todos os parâmetros e os modelos de mensagem de problema e recuperação. Depois de importar, troque `ark_url` pelo endereço do ARK e `ark_token` pelo valor de `ARK_ZABBIX_TOKEN`. O arquivo não traz o token de propósito.

Para criar à mão, em **Administration → Media types → Create media type**:

- **Name:** `ARK`
- **Type:** `Webhook`
- **Script:** cole o conteúdo de [`ark_media_type.js`](ark_media_type.js).
- **Timeout:** `30s` (padrão).
- **Parameters:** os mesmos nomes e macros da mídia do Discord, mais `ark_url` e `ark_token`:

| Nome | Valor |
|---|---|
| `alert_message` | `{ALERT.MESSAGE}` |
| `alert_subject` | `{ALERT.SUBJECT}` |
| `ark_token` | `<valor de ARK_ZABBIX_TOKEN>` |
| `ark_url` | `https://<endereço-do-ark>/api/integracoes/zabbix/` |
| `event_date` | `{EVENT.DATE}` |
| `event_id` | `{EVENT.ID}` |
| `event_name` | `{EVENT.NAME}` |
| `event_nseverity` | `{EVENT.NSEVERITY}` |
| `event_opdata` | `{EVENT.OPDATA}` |
| `event_recovery_date` | `{EVENT.RECOVERY.DATE}` |
| `event_recovery_time` | `{EVENT.RECOVERY.TIME}` |
| `event_severity` | `{EVENT.SEVERITY}` |
| `event_source` | `{EVENT.SOURCE}` |
| `event_tags` | `{EVENT.TAGS}` |
| `event_time` | `{EVENT.TIME}` |
| `event_update_action` | `{EVENT.UPDATE.ACTION}` |
| `event_update_date` | `{EVENT.UPDATE.DATE}` |
| `event_update_message` | `{EVENT.UPDATE.MESSAGE}` |
| `event_update_status` | `{EVENT.UPDATE.STATUS}` |
| `event_update_time` | `{EVENT.UPDATE.TIME}` |
| `event_update_user` | `{USER.FULLNAME}` |
| `event_value` | `{EVENT.VALUE}` |
| `host_ip` | `{HOST.IP}` |
| `host_name` | `{HOST.NAME}` |
| `trigger_description` | `{TRIGGER.DESCRIPTION}` |
| `trigger_id` | `{TRIGGER.ID}` |
| `zabbix_url` | `{$ZABBIX.URL}` |

Observações:

- `ark_url` e `ark_token` ficam só na mídia; o script não os envia no corpo.
- `{$ZABBIX.URL}` é uma **macro de usuário** e precisa existir: crie em **Administration → General → Macros** (Zabbix 6.0) com o endereço do frontend (ex.: `https://zabbix.exemplo.com`), ou coloque a URL literal no parâmetro `zabbix_url`. Sem ela, o chamado é criado normalmente, mas sem o link para o evento no Zabbix.
- Macros que o Zabbix não resolver (por exemplo `{EVENT.RECOVERY.DATE}` num alerta de problema) são enviadas vazias.
- `event_id` e `event_value` são obrigatórios: `1` = problema (cria o chamado), `0` = recuperação (nota).
- Na aba **Message templates**, crie os modelos **Problem** e **Problem recovery** (assunto e mensagem viram `{ALERT.SUBJECT}` e `{ALERT.MESSAGE}`). O assunto vira o assunto do chamado.
- O `ark_token` fica visível para quem administra mídias no Zabbix; restrinja esse acesso.

## 2. Criar um usuário do Zabbix com a mídia ARK

Em **Administration → Users → Create user** (por exemplo `ark-integracao`):

- Grupo com permissão de **leitura** nos hosts do proativo (sem acesso ao frontend, se preferir).
- Aba **Media → Add**: **Type** `ARK`, **Send to** qualquer texto (ex.: `ark`), severidades desejadas, **Enabled**.

## 3. Ligar a ação do proativo

Em **Configuration → Actions → Trigger actions**, na ação do proativo:

- **Operations:** adicione **Send message** para o usuário `ark-integracao`, **Send only to** `ARK`.
- **Recovery operations:** adicione o mesmo **Send message** (usuário `ark-integracao`, mídia `ARK`).

O problema abre o chamado; a recuperação do mesmo `event_id` anota "Problema resolvido pelo monitoramento em …".
Reenvios do mesmo evento não duplicam o chamado nem a nota.

## 4. Testar com o botão "Test"

Em **Administration → Media types → ARK → Test**:

> **Atenção:** o teste com `event_value=1` cria um chamado **real**, visível para todos os operadores na fila. Use um assunto marcado, como `TESTE INTEGRAÇÃO – ignorar` (no `alert_subject`), e exclua o chamado de teste ao final.

1. Preencha `ark_url`, `ark_token`, um `event_id` de teste (ex.: `999001`), `event_value=1`, `alert_subject` = `TESTE INTEGRAÇÃO – ignorar` e os demais campos com valores de exemplo (`event_date`/`event_time` com a data e hora atuais, no formato `AAAA.MM.DD` e `HH:MM:SS`) → **Test**. Esperado: `OK`, e o chamado aparece no ARK com o selo "Zabbix" vermelho.
2. Abra o chamado e confira que o **Contato** bate com a data/hora informadas em `event_date`/`event_time` (veja "fuso horário do Zabbix" acima).
3. Repita com o **mesmo** `event_id` e `event_value=0`. Esperado: `OK`, a nota de resolução aparece no histórico do chamado e o selo fica verde.
4. Exclua o chamado de teste: um administrador abre o chamado → **Excluir Chamado (Admin)** (exclusão lógica; o chamado sai da fila e o registro fica no banco).

Se der erro, o Test mostra o status HTTP e a resposta do ARK:

| Status | Significado |
|---|---|
| `201` | Chamado criado |
| `200` | Duplicado, nota incluída ou recuperação ignorada (evento sem chamado) |
| `400` | JSON inválido ou `event_id`/`event_value` ausentes ou fora do esperado |
| `401` | Token ausente ou diferente de `ARK_ZABBIX_TOKEN` |
| `503` | `ARK_ZABBIX_TOKEN` não definido no ARK |
| `500` | Departamento SUPORTE GRC ou usuário de sistema Zabbix ausente no ARK |

Teste equivalente por `curl` (fora do Zabbix):

```bash
curl -i -X POST "https://<endereço-do-ark>/api/integracoes/zabbix/" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{"event_id":"999001","event_value":"1","alert_subject":"TESTE INTEGRAÇÃO – ignorar","alert_message":"Teste da integração","host_name":"HOST-TESTE","host_ip":"10.0.0.1","event_name":"FALHA","event_nseverity":"4","event_date":"2026.12.03","event_time":"10:00:00"}'
```

Troque `"event_value":"1"` por `"0"` para testar a recuperação. Depois, exclua o chamado de teste como no passo 4.
