# Encerramento em lote dos chamados do Zabbix

Aprovado em 14/12/2026.

## Objetivo

Encerrar de uma vez os chamados abertos pela integração Zabbix que o monitoramento já
normalizou, sem abrir um por um, mantendo as regras e a auditoria do encerramento individual.

## Abordagens

1. **Tela na fila, com seleção (escolhida):** o Admin vê o que vai encerrar e desmarca o que quiser.
2. Comando de terminal: simples, mas sem revisão visual e preso a quem tem acesso ao Coolify.
3. Encerrar automaticamente na recuperação do Zabbix: tira a conferência do operador e muda a
   decisão anterior de que a recuperação nunca altera o status.

## Decisões

- Só Admin.
- Entram apenas chamados de origem Zabbix, não encerrados, não excluídos e **normalizados**
  (`monitoring_resolved_at`). Alerta ainda em queda nunca entra.
- Data de normalização = hora informada pelo Zabbix.
- Classificação de encerramento escolhida por departamento do lote; sugere
  "NORMALIZADO SEM INTERVENCAO".
- Sem responsável: atribui a quem encerra. De outro responsável: vem desmarcado e, se marcado,
  é encerrado sem trocar o responsável.
- Confirmação antes de encerrar. Cada chamado é uma transação; falhas são listadas.
