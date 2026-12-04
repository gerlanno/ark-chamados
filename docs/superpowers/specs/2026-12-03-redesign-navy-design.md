# Redesign Navy da interface principal — crítica e decisões

Data: 03/12/2026 · Branch: `claude/redesign-navy-36a153` · Screenshots: `assets/2026-12-03-redesign-navy/` (`antes-*` e `depois-*`).

Pedido: "melhora essa tela, aproveita o espaço todo melhorando a responsividade, coloca um side bar retrátil, procura um design system na web aberto com essa paleta Navy bem moderna [...] se ponha no lugar do operador, veja se é algo agradável de se usar para registrar chamados."

## 1. Crítica do ponto de vista do operador (estado anterior)

Cenário: operador do suporte/GRC durante a GMUD, com telefone no ouvido, abrindo e tratando dezenas de chamados por turno num notebook de 1366 px ou num monitor largo.

| Ponto | O que acontecia | Impacto |
| --- | --- | --- |
| Uso do espaço | Conteúdo preso em `max-w-7xl` (1280 px). Num monitor de 1680 px sobravam ~400 px vazios, e a tabela ainda quebrava o assunto em 3–4 linhas. | Menos chamados visíveis por tela; mais rolagem. |
| Cabeçalho | Seis botões soltos no topo (tema, Visão Geral, Usuários, Senha, Novo Chamado, usuário/sair). No celular eles quebravam em três linhas e empurravam a fila para baixo. | A ação principal (Novo Chamado) disputava atenção com ações raras (Alterar senha). |
| Velocidade para abrir chamado | Só pelo mouse no botão do topo. Nenhum atalho de teclado. Enviar o formulário exigia levar o mouse até "Registrar". | Segundos perdidos a cada chamado, multiplicados pelo turno. |
| Formulário de novo chamado | 11 campos num grid sem agrupamento; rótulos em CAIXA ALTA cansam a leitura; "Departamento solucionador" quebrava em duas linhas e desalinhava a linha; prioridade num `<select>` (dois cliques para algo de 3 opções). | Mais carga cognitiva; fácil errar a prioridade. |
| Leitura da fila | Linhas com 130–150 px de altura (assunto quebrado, protocolo em chip, "Contato" + "Registro" empilhados). Cabeçalhos em caixa alta e duas linhas. Prioridade Alta não se destacava na varredura vertical. | ~6 chamados por tela num notebook. |
| Filtros | Três faixas de filtros sempre abertas (~240 px) acima da fila, mesmo quando o operador só usa busca + status. | A fila começava abaixo da dobra no notebook. |
| KPIs | Quatro cartões de ~120 px de altura para mostrar quatro números. | Mais espaço vertical perdido; não indicavam qual filtro estava ativo. |
| Estados e feedback | A fila se atualiza a cada 20 s, mas nada na tela dizia isso. Estado vazio sem ação direta. | O operador não sabe se está vendo dados frescos. |
| Teclado | Linhas da fila só abriam pelo clique (sem foco por Tab, sem Enter). Foco visível dependia do padrão do navegador. | Inacessível para quem navega por teclado. |
| Contraste | `text-slate-400` (#94a3b8) em textos informativos ("Registro", "Desde o contato") ficava em ~2,6:1 sobre branco, abaixo do AA. | Leitura difícil em monitor ruim ou com reflexo. |
| Celular | Cabeçalho ocupava meia tela; a fila só aparecia após quatro cartões de KPI; a tabela exigia rolagem horizontal; o detalhe do chamado tinha a área principal espremida (duas áreas com rolagem própria numa tela pequena). | Uso no celular praticamente inviável. |
| Paleta | Índigo genérico do Tailwind (`#4f46e5`) e roxo/verde/âmbar misturados nos botões do topo. Não conversava com o logo Navy (`#17295E`). | Aparência de protótipo, não de sistema da empresa. |

## 2. Design system escolhido

**Radix Colors** (licença MIT, https://www.radix-ui.com/colors), escalas `indigo` e `slate`, versão 3.0.0 (`@radix-ui/colors`). Motivos:

- O passo 12 da escala `indigo` é `#1f2d5c`, praticamente o Navy do logo (`#17295E`); a escala inteira já nasce coerente com a marca.
- `slate` é um cinza puxado para o azul, que combina com o Navy sem ficar "sujo".
- As escalas são pensadas para UI (passos 1–2 fundo, 3–5 componentes, 6–8 bordas, 9–10 sólidos, 11–12 texto) e têm versão escura, que usei no modo escuro.
- São só tokens: nenhuma dependência JS ou de build. Copiei os valores para `tailwind.config.js`.

Outras opções avaliadas: IBM Carbon (Apache 2.0, ótimo para sistemas densos, mas traz um visual muito "IBM" e a paleta azul é mais saturada que o Navy do logo); Flowbite/shadcn (bons componentes, mas os tokens de cor são os padrões do Tailwind, o mesmo índigo genérico de antes).

### Tokens adaptados ao Tailwind 3

| Token Tailwind | Origem | Uso |
| --- | --- | --- |
| `navy-950…200` | Radix `indigo-dark` 1–12 + `#17295E` do logo | Sidebar, modo escuro, cabeçalhos de destaque |
| `brand-50…700` | Radix `indigo` 2, 3, 4, 6, 8, 9, 10; `brand-700` escurecido a partir do 10 para hover e texto | Ações primárias, foco, seleção |
| `slate-50…950` | Radix `slate` 2, 3, 5, 7, 9, 11, 12 + intermediários | Todo o neutro da interface. Como os templates já usam `slate-*`, a troca vale para todas as telas (detalhe, Visão Geral, usuários, exportação) sem mexer em cada classe. |
| `slate-400` | Radix `slate-9` (`#8b8d98`) | Só para placeholder e ícones; textos informativos passaram para `slate-500` (`#60646c`, 6,0:1). |

- **Tipografia:** IBM Plex Sans (interface) e IBM Plex Mono (protocolo, Bdesk, tempo em aberto), ambas OFL. Foram desenhadas para software operacional, têm algarismos tabulares e diferenciam bem `0/O` e `1/l` em protocolos como `ARK-03122026-00023`. Saem do Inter, que é o padrão de qualquer painel.
- **Raios:** 8 px em controles, 12 px em painéis, 16 px só em modais. O raio passa a indicar hierarquia (antes tudo era `rounded-xl/2xl`).
- **Sombras:** quase nenhuma; superfícies separadas por borda `slate-200`. Sombra só no que flutua (modal, painel suspenso, drawer).
- **Rótulos:** em caixa normal (sentence case), peso 500. A caixa alta saiu da fila, dos filtros e do formulário de abertura.

## 3. Decisões de layout

```
≥1024 px (sidebar expandida 240 px / recolhida 64 px)        <1024 px
┌──────────┬─────────────────────────────────────────┐       ┌─────────────────────────┐
│ ARK      │ Fila de chamados (23)   [busca     ] ☾  │       │ ☰ ARK      [+ Novo]     │
│ [+ Novo N]│ [Total 23][Aberto 19][Andam. 4][Concl 0]│       │ [busca               ]  │
│ ▸ Fila   │ [status▾][prioridade▾][Mais filtros 2][×]│       │ Total Aberto Andam Concl│
│   Visão  │ ┌──────────────────────────────────────┐│       │ [status▾][prior▾][+filt]│
│   Export │ │▌protocolo  cliente  assunto ... status││       │ ┌─────────────────────┐ │
│   Usuár. │ │▌...                                   ││       │ │▌ARK-...  [Aberto]   │ │
│ ──────── │ └──────────────────────────────────────┘│       │ │ Assunto             │ │
│ ☾ Tema   │                                         │       │ │ CLI · Alta · 3h 34m │ │
│ Ana (Adm)│                                         │       │ └─────────────────────┘ │
│ Senha    │                                         │       └─────────────────────────┘
│ Sair  «  │                                         │        (sidebar vira drawer)
└──────────┴─────────────────────────────────────────┘
```

- **Sidebar retrátil (≥1024 px):** Navy do logo, com Novo chamado no topo (ação principal, atalho `N`), navegação (Fila, Visão Geral, Exportar CSV, Usuários), e no rodapé tema, usuário, Alterar senha e Sair. Recolhe para 64 px só com ícones (com `title` e `aria-label`); o estado fica em `localStorage` (`ARK_sidebar_v1`) e é aplicado no `<head>` antes da pintura, sem "piscar".
- **Celular/tablet (<1024 px):** a sidebar vira drawer (botão ☰, fecha por X, Esc, clique no fundo ou ao escolher um item). O drawer não é um formulário, então fechar pelo fundo não perde nada.
- **Largura total:** sem `max-w`; o conteúdo usa a tela toda, com respiro de 16–32 px.
- **KPIs como abas de status:** quatro botões compactos numa faixa (≈56 px no lugar de ≈120 px), com o filtro ativo marcado (`aria-pressed`). Continuam sendo `.kpi-card[data-filter-status]`.
- **Filtros:** busca, status e prioridade sempre visíveis; departamento, classificação, responsável, Bdesk, datas e ordenação ficam em "Mais filtros", com contador de filtros ativos. O painel abre sozinho se houver filtro ativo e lembra o estado. Os campos continuam todos dentro do `#filtersForm`, só ficam ocultos.
- **Exportar CSV** saiu da barra de filtros para a sidebar (admin); o `hx-include="#filtersForm"` continua exportando com os filtros atuais.

## 4. Fila de chamados

- Linhas de ~56–64 px (antes 130–150): assunto em uma linha com reticências (texto completo no `title`); classificação e departamento logo abaixo, em cinza.
- **Faixa de prioridade:** barra de 3 px na borda esquerda da linha (vermelha para Alta, âmbar para Média, nenhuma para Baixa). A varredura vertical encontra os críticos sem ler a coluna.
- "Não atribuído" em destaque âmbar suave: é o que o operador precisa pegar.
- Colunas se recolhem por largura, sem rolagem horizontal de 390 a 1920 px (medido): Contato/Depto aparece a partir de 1536 px (abaixo disso o depto vai para a linha do assunto); Cliente e Responsável a partir de 1280 px (abaixo disso o código do cliente vai para a linha do assunto e "Não atribuído" vira selo ao lado do assunto); abaixo de 768 px cada linha vira um cartão (protocolo + status, cliente, assunto, prioridade/responsável/tempo).
- Selo Bdesk/Zabbix quebra para baixo do protocolo quando falta largura, em vez de alargar a coluna.
- Linha focável por Tab; Enter abre o detalhe (`hx-trigger="click, keyup[key=='Enter']"`), com foco visível.
- Cabeçalho da fila informa "Atualiza sozinha a cada 20 s".
- Estado vazio com ações: "Limpar filtros" e "Abrir chamado".

## 5. Novo chamado

- Modal mais largo (768 px), em três blocos com títulos: **Cliente** (código, designador, Bdesk), **Atendimento** (departamento, classificação, prioridade, data/hora do contato) e **Relato** (e-mail, contato, assunto, descrição).
- Prioridade vira botões de opção (Baixa/Média/Alta) com a cor da faixa da fila: um clique, visível e navegável por setas. O nome do campo (`priority`) e os valores são os mesmos.
- Asterisco explicado na legenda ("* obrigatório"); a dica do SLA fica sob o campo de data/hora.
- Rodapé fixo com Cancelar / Registrar chamado e a dica **Ctrl+Enter registra**.
- No celular, o modal ocupa a tela inteira (vale para todos os modais).
- Os modais continuam sem fechar pelo clique no fundo.

## 6. Atalhos de teclado (novos, em `ark.js`)

| Tecla | Ação | Quando não dispara |
| --- | --- | --- |
| `N` | Abre Novo chamado | Digitando num campo, ou com algum modal aberto |
| `/` | Foca a busca da fila | Idem |
| `Ctrl+Enter` / `⌘+Enter` | Registra o chamado | Só dentro do formulário de novo chamado |

## 7. O que não mudou (de propósito)

- Nenhum `id`, `hx-*`, `data-*` ou `name` usado por `ark.js`, views ou testes foi removido. Os ids que mudaram de lugar (ex.: `openExportCsvBtn`, `themeToggleBtn`) continuam únicos.
- Regras de negócio, views, URLs e modelos: intocados.
- Modal de detalhe, Visão Geral, usuários, exportação e senha: recebem a paleta, a fonte e o modo escuro novos pelos tokens, mais a correção do detalhe no celular (área principal espremida). A estrutura interna deles não foi redesenhada nesta etapa.

## 8. Fora do escopo / próximos passos sugeridos

- Redesenhar o modal de detalhe (ainda usa rótulos em caixa alta e a coluna de ações poderia virar painel lateral fixo).
- O modal de confirmação (`#confirmModal`) ainda fecha (cancelando) ao clicar no fundo: vale alinhar com a regra dos outros modais.
- Esc ainda descarta o formulário de novo chamado sem perguntar (já anotado no HANDOFF).
