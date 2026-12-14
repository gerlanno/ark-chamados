# Analítico "Encerrados em lote" (aprovado em 14/12/2026)

## Objetivo
Mostrar, chamado a chamado e com resumo, o que o encerramento em lote do Zabbix encerrou.

## Abordagens consideradas
1. **Tela própria** (escolhida): resumo, lista e CSV no mesmo recorte.
2. Filtro "em lote" na fila: mais rápido, sem resumo nem duração da queda.
3. Bloco na Visão Geral: lista longa pesaria o painel.

## Decisões
- Lote identificado pelo evento de encerramento (`metadata.in_batch`): sem migração e vale para os lotes anteriores.
- "Duração da queda" = contato até a data de normalização; "Até encerrar" = contato até o encerramento.
- Período filtra a data de encerramento; filtro de departamentos.
- Tela para Gestor e Admin (como a Visão Geral); CSV só Admin (como a exportação atual).
- A Visão Geral não muda.
