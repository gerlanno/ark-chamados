// Mídia "ARK" (tipo Webhook) para o Zabbix 6.0 (produção: 6.0.39).
// Envia o alerta de problema e o de recuperação para POST /api/integracoes/zabbix/ do ARK Chamados.
//
// Usa só a API de webhook do Zabbix 6.0 (motor Duktape, ES5): HttpRequest com addHeader,
// post e getStatus, e Zabbix.log. Não usar arrow functions, let/const nem template strings.

var FIELDS = [
    'alert_message',
    'alert_subject',
    'event_date',
    'event_id',
    'event_name',
    'event_nseverity',
    'event_opdata',
    'event_recovery_date',
    'event_recovery_time',
    'event_severity',
    'event_source',
    'event_tags',
    'event_time',
    'event_update_action',
    'event_update_date',
    'event_update_message',
    'event_update_status',
    'event_update_time',
    'event_update_user',
    'event_value',
    'host_ip',
    'host_name',
    'trigger_description',
    'trigger_id',
    'zabbix_url'
];

// Macro que o Zabbix não resolveu (ex.: {EVENT.RECOVERY.DATE} num alerta de problema) vai vazia.
function cleanValue(v) {
    if (typeof v !== 'string') {
        return v === undefined || v === null ? '' : String(v);
    }
    if (/^\{[A-Z0-9_.$#]+\}$/.test(v)) {
        return '';
    }
    return v;
}

try {
    var p = JSON.parse(value);

    if (!p.ark_url) {
        throw 'Parâmetro ark_url não definido.';
    }
    if (!p.ark_token) {
        throw 'Parâmetro ark_token não definido.';
    }

    // Corpo com todos os parâmetros da mídia, exceto ark_url e ark_token.
    var body = {};
    for (var i = 0; i < FIELDS.length; i++) {
        body[FIELDS[i]] = cleanValue(p[FIELDS[i]]);
    }

    var req = new HttpRequest();
    req.addHeader('Content-Type: application/json');
    req.addHeader('Authorization: Bearer ' + p.ark_token);

    Zabbix.log(4, '[ARK webhook] Enviando event_id=' + body.event_id + ' event_value=' + body.event_value);

    var resp = req.post(p.ark_url, JSON.stringify(body));
    var status = req.getStatus();

    if (status !== 200 && status !== 201) {
        throw 'HTTP ' + status + ': ' + resp;
    }

    Zabbix.log(4, '[ARK webhook] Resposta ' + status + ': ' + resp);
    return 'OK';
}
catch (error) {
    Zabbix.log(3, '[ARK webhook] Falha no envio: ' + error);
    throw 'Falha ao enviar para o ARK: ' + error;
}
