from django.db import migrations

SEED_DEPARTMENTS = [
    (
        "SUPORTE N1",
        [
            "ABERTURA INDEVIDA (CLIENTE)",
            "ROBO VALIDACAO",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA REDE INTERNA",
            "FALHA ELETRICA",
            "CONFIGURACAO/FALHA LOGICA - ATAQUE DDOs",
            "CONFIGURACAO/FALHA LOGICA - CAUSA NAO IDENTIFICADA",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO (ATIVACAO)",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO DE SERVICO",
            "CONFIGURACAO/FALHA LOGICA - FALHA DE ROTEAMENTO",
            "CONFIGURACAO/FALHA LOGICA - OUTROS",
            "CONFIGURACAO/FALHA LOGICA - PENDÊNCIA FINANCEIRA",
            "CONFIGURACAO/FALHA LOGICA - PORTA BLOQUEADA",
            "CONFIGURACAO/FALHA LOGICA - CONFIGURACAO REMOVIDA",
            "EQUIPAMENTO TRAVADO",
        ],
    ),
    (
        "CONTROLE DE ACOES - NOC",
        [
            "ROBO VALIDACAO",
            "FALHA MASSIVA - FALHA ELETRICA",
            "FALHA MASSIVA - ROMPIMENTO DE FIBRA",
            "FALHA MASSIVA - ROMPIMENTO DE FIBRA PARCEIRO",
            "FALHA MASSIVA - CONFIGURACAO DE BACKBONE",
        ],
    ),
    (
        "SUPORTE GRC",
        [
            "REDE METROPOLITANA/TRANSMISSAO (BACKBONE)",
            "ROBO VALIDACAO",
            "EQUIPAMENTO TRAVADO",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA NAO IDENTIFICADA",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA REDE INTERNA",
            "NORMALIZADO SEM INTERVENCAO",
            "FALHA ELETRICA",
            "CONFIGURACAO/FALHA LOGICA - ATAQUE DDOs",
            "CONFIGURACAO/FALHA LOGICA - CAUSA NAO IDENTIFICADA",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO (ATIVACAO)",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO DE SERVICO",
            "CONFIGURACAO/FALHA LOGICA - FALHA DE ROTEAMENTO",
            "CONFIGURACAO/FALHA LOGICA - OUTROS",
            "CONFIGURACAO/FALHA LOGICA - PENDÊNCIA FINANCEIRA",
            "CONFIGURACAO/FALHA LOGICA - PORTA BLOQUEADA",
            "CONFIGURACAO/FALHA LOGICA - CONFIGURACAO REMOVIDA",
        ],
    ),
    (
        "POS VENDAS TECNICO",
        [
            "CONCLUIDO",
            "REINCIDENCIA",
            "CIRCUITO CRITICO",
            "ESCALONAMENTO",
            "ANALISE DE MULTA/GLOSA",
            "RISCO DE CHURN",
            "SOLICITACOES DIVERSAS",
            "ANALISE DE CONSUMO PERCENTIL",
        ],
    ),
    (
        "POS VENDAS TOP/CS",
        [
            "NOTIFICACOES",
            "ANALISE DE GLOSA",
            "ESCALATION",
            "RELATORIOS DE MEDICAO MENSAL",
        ],
    ),
    (
        "SUPORTE CLOUD N1",
        [
            "REENCAMINHAMENTO",
            "SOLICITACAO ATENDIDA COM SUCESSO",
            "SOLICITACAO CONCLUIDA",
            "CHAMADO INDEVIDO",
        ],
    ),
    (
        "SUPORTE FINANCEIRO",
        [
            "FATURA ATUALIZADA (PRORROGACAO DE VENCIMENTO)",
            "CLIENTE ORIENTADO A ENTRAR EM CONTATO COM COMERCIAL / ATRAVES DO PORTAL",
            "FATURA ATUALIZADA",
            "ORIENTADO A ACESSAR O PORTAL / RESET DE SENHA",
            "CLIENTE ORIENTADO SOBRE O VALOR CORRETO DA FATURA",
            "CLIENTE POSSUI DEBITO EM ABERTO",
            "ALTERACAO DE VENCIMENTO, PROCESSO DE NEGOCIACAO, JUROS E MULTAS, VALOR E VENCIMENTO",
            "PENDENTE DOCUMENTACAO",
            "CLIENTE CIENTE DE INFORMACOES",
            "2ª VIA ENCAMINHADA",
        ],
    ),
    (
        "POS VENDAS - GLOSAS",
        [
            "DUPLICADO",
            "DESCONTO JA LANCADO",
            "CANCELADO",
            "IMPROCEDENTE",
        ],
    ),
    (
        "RETENCAO B2B",
        [
            "SERVICO CANCELADO",
            "CLIENTE RETIDO COM ARGUMENTACAO",
            "CLIENTE RETIDO DESISTÊNCIA DO CLIENE",
            "CLIENTE NAO RETIDO",
            "RETIDO COM DESCONTO NA FATURA",
            "RETIDO COM MELHORIA TECNICA",
            "RETIDO COM MUDANCA DE PLANO - DESCONTO",
            "RETIDO COM MUDANCA DE PLANO - DOWNGRADE",
            "RETIDO COM MUDANCA DE PLANO - UPGRADE",
            "RETIDO POR MULTA CONTRATUAL",
        ],
    ),
    (
        "BACKOFFICE (CANCELAMENTO)",
        [
            "SERVICO CANCELADO",
            "CLIENTE RETIDO",
            "SEM RETORNO DO CLIENTE",
            "CLIENTE RETIDO |NEGOCIACAO COMERCIAL",
            "CLIENTE RETIDO POR MULTA CONTRATUAL",
        ],
    ),
    (
        "SUPORTE GRC ISP",
        [
            "EQUIPAMENTO TRAVADO",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA NAO IDENTIFICADA",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA REDE INTERNA",
            "NORMALIZADO SEM INTERVENCAO",
            "FALHA ELETRICA",
            "REDE METROPOLITANA/TRANSMISSAO (BACKBONE)",
            "CONFIGURACAO/FALHA LOGICA - ATAQUE DDOs",
            "CONFIGURACAO/FALHA LOGICA - CAUSA NAO IDENTIFICADA",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO (ATIVACAO)",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO DE SERVICO",
            "CONFIGURACAO/FALHA LOGICA - FALHA DE ROTEAMENTO",
            "CONFIGURACAO/FALHA LOGICA - OUTROS",
            "CONFIGURACAO/FALHA LOGICA - PENDÊNCIA FINANCEIRA",
            "CONFIGURACAO/FALHA LOGICA - PORTA BLOQUEADA",
            "CONFIGURACAO/FALHA LOGICA - CONFIGURACAO REMOVIDA",
            "ROBO VALIDACAO",
        ],
    ),
    (
        "SUPORTE N2",
        [
            "ABERTURA INDEVIDA (CLIENTE) - FALHA NAO IDENTIFICADA",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA REDE INTERNA",
            "FALHA ELETRICA",
            "REDE METROPOLITANA/TRANSMISSAO (BACKBONE)",
            "CONFIGURACAO/FALHA LOGICA - ATAQUE DDOs",
            "CONFIGURACAO/FALHA LOGICA - CAUSA NAO IDENTIFICADA",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO (ATIVACAO)",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO DE SERVICO",
            "CONFIGURACAO/FALHA LOGICA - FALHA DE ROTEAMENTO",
            "CONFIGURACAO/FALHA LOGICA - OUTROS",
            "CONFIGURACAO/FALHA LOGICA - PENDÊNCIA FINANCEIRA",
            "CONFIGURACAO/FALHA LOGICA - PORTA BLOQUEADA",
            "CONFIGURACAO/FALHA LOGICA - CONFIGURACAO REMOVIDA",
            "CONFIGURACAO/FALHA LOGICA - LOOP",
            "BLOQUEIO REALIZADO",
            "DESBLOQUEIO REALIZADO",
            "BLOQUEIO / DESBLOQUEIO NAO REALIZADO - FALTA DE FACILIDADES",
            "EQUIPAMENTO TRAVADO",
        ],
    ),
    (
        "SUPORTE PARCEIROS BNB",
        [
            "EQUIPAMENTO TRAVADO",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA NAO IDENTIFICADA",
            "ABERTURA INDEVIDA (CLIENTE) - FALHA REDE INTERNA",
            "NORMALIZADO SEM INTERVENCAO",
            "FALHA ELETRICA",
            "CONFIGURACAO/FALHA LOGICA - CAUSA NAO IDENTIFICADA",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO (ATIVACAO)",
            "CONFIGURACAO/FALHA LOGICA - ERRO/FALHA CONFIGURACAO DE SERVICO",
            "CONFIGURACAO/FALHA LOGICA - FALHA DE ROTEAMENTO",
            "CONFIGURACAO/FALHA LOGICA - OUTROS",
            "CONFIGURACAO/FALHA LOGICA - PENDÊNCIA FINANCEIRA",
            "CONFIGURACAO/FALHA LOGICA - PORTA BLOQUEADA",
            "CONFIGURACAO/FALHA LOGICA - CONFIGURACAO REMOVIDA",
        ],
    ),
    (
        "LAST MILE - BLOQUEIO FINANCEIRO BNB",
        [
            "FATURA ATRASADA",
            "AJUSTE DE CONTRATO",
        ],
    ),
]


def seed_departments_and_closures(apps, schema_editor):
    Department = apps.get_model("tickets", "Department")
    ClosureClassification = apps.get_model("tickets", "ClosureClassification")

    for dept_idx, (dept_name, closures) in enumerate(SEED_DEPARTMENTS, start=1):
        dept, created = Department.objects.get_or_create(
            name=dept_name,
            defaults={"display_order": dept_idx, "is_active": True},
        )
        if not created and dept.display_order != dept_idx:
            dept.display_order = dept_idx
            dept.save(update_fields=["display_order"])

        for closure_idx, closure_name in enumerate(closures, start=1):
            ClosureClassification.objects.get_or_create(
                department=dept,
                name=closure_name,
                defaults={"display_order": closure_idx, "is_active": True},
            )


def unseed_noop(apps, schema_editor):
    # Não remove departamentos/classificações em rollback caso já existam chamados vinculados.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("tickets", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_departments_and_closures, unseed_noop),
    ]
