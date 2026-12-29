# ARK Chamados

Sistema interno de gestão de chamados e auditoria construído com **Django 5 + HTMX + Tailwind CSS + SQLite (modo WAL)**.

## Funcionalidades Principais

- **Acesso fechado por e-mail e senha** com perfis **Administrador** e **Usuário Comum** (sem auto-cadastro; administradores criam e desativam contas mantendo o histórico íntegro).
- **Protocolo concorrente único** no formato `DDMMAAAA-XXXXX`, gerado atomicamente no SQLite sem duplicidade mesmo com múltiplos atendentes simultâneos.
- **Fila completa com KPIs e filtros combinados**: busca textual, status, prioridade, departamento solucionador, classificação, responsável (`Atribuídos a mim`, `Não atribuídos`, usuário) e Ticket Bdesk. Status, prioridade, departamento, classificação e responsável aceitam vários valores ao mesmo tempo; o botão **Todos** marca tudo (ou só o que a busca encontrou) para desmarcar o que não se quer ("todos exceto ...").
- **Visão Geral** (`/visao-geral/`, gestores e administradores): painel com chamados em aberto, sem responsável, alta prioridade, Zabbix em queda/normalizados, idade dos abertos, entradas e encerramentos no tempo, situação por departamento, SLA dos encerrados, carga por responsável e principais classificações. Filtros de período, departamentos, status e tempo em aberto ficam na URL; atualiza sozinho a cada 60 s.
- **Interface Navy responsiva** com menu lateral retrátil (drawer no celular), atalhos `N` (novo chamado), `/` (busca) e `Ctrl+Enter` (registrar). Modais não fecham ao clicar no fundo.
- **Integração Zabbix**: o alerta de problema abre chamado no SUPORTE GRC e a recuperação anota a normalização. O selo mostra o estado: bolinha vermelha com seta para baixo (queda) ou verde com seta para cima (normalizado no monitoramento). Guia em [`docs/zabbix/README.md`](docs/zabbix/README.md).
- **Encerramento em lote dos chamados do Zabbix** (menu **Encerrar normalizados**, só Admin): lista os abertos que o monitoramento já normalizou; a data de normalização é a do Zabbix, a classificação de encerramento é escolhida uma vez por departamento, chamado sem responsável é atribuído a quem encerra e os de outro responsável vêm desmarcados. Chamado ainda em queda não entra no lote.
- **ARK só para consulta** (menu **Abertura: liberada/bloqueada**, só Admin): bloqueada, ninguém abre chamado novo, nem pela tela (botão e atalho N somem e aparece um aviso), nem pelo serviço, nem pelo Zabbix (problema novo é ignorado com a razão "abertura de chamados bloqueada") nem pelo admin do Django. Chamados existentes, anotações e a recuperação do Zabbix seguem normais. Fica guardado quem alterou e quando.
- **Encerrados em lote** (menu próprio, Gestor e Admin): analítico dos chamados encerrados pelo lote, com resumo por departamento e classificação e a lista chamado a chamado. Separa a **duração da queda** (contato até a normalização) do **tempo até encerrar**. Período pela data de encerramento; o CSV é só para Admin.
- **Regras rígidas de atendimento e auditoria imutável**:
  - Atribuição não altera o status automaticamente e exige confirmação.
  - O responsável pode se desatribuir (o chamado volta para "Não atribuído", o status é mantido e a ação fica na auditoria); só ele pode fazer isso, nem o Admin desatribui outra pessoa.
  - Apenas o responsável atribuído altera o status ou inclui anotações (com até 4 imagens via seleção, arrastar/soltar ou `Ctrl+V`).
  - Dados do chamado (cliente, designador, e-mail, contato, classificação, hora do contato) e Ticket Bdesk só são alterados pelo responsável atribuído ou por um Administrador.
  - Apenas o responsável atribuído ou um Administrador pode **transferir** (desassociando o responsável atual) ou **encerrar** o chamado (exigindo Data de normalização e Classificação de encerramento vinculada ao departamento).
  - Chamados encerrados ficam bloqueados permanentemente contra qualquer alteração.
  - Nenhum chamado, anotação ou evento de auditoria pode ser excluído.
- **Exportação CSV** respeitando os filtros ativos, com escolha personalizada de colunas e separador (`;` para Excel PT-BR ou `,`).

---

## Executando Localmente (Windows / PowerShell)

```powershell
# 1. Criar e ativar o ambiente virtual (caso ainda não exista)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependências
pip install -r requirements.txt

# 3. Aplicar migrações (cria os 14 departamentos e 129 classificações oficiais)
python manage.py migrate

# 4. Garantir o usuário administrador inicial (em DEBUG local, padrão: admin@ark.com / admin123)
python manage.py ensure_admin

# 5. Iniciar servidor de desenvolvimento na porta 8472
python manage.py runserver 8472
```

Acesse `http://127.0.0.1:8472`.

### Rodando os Testes Automatizados

```powershell
.\.venv\Scripts\python.exe manage.py test -v 2
```

### Recompilar Assets Locais (Tailwind CSS e HTMX)

Os arquivos compilados `static/css/tailwind.css` e `static/js/htmx.min.js` já ficam versionados para que o build Docker no Coolify não dependa de Node.js. Se alterar classes Tailwind nos templates, recompile com:

```powershell
npm install
npm run build:assets
```

### Atualizar o catálogo (departamentos, classificações e status)

Departamentos, classificações de abertura/encerramento e status por departamento podem ser criados pelo admin (`/admin/`) ou em lote por um arquivo JSON em `apps/tickets/data/`:

```json
{"departments": {"COMPRAS": {"opening": ["..."], "closure": ["CONCLUIDO"], "statuses": ["EM PROGRESSO | ..."]}}}
```

O comando só acrescenta (nunca apaga, desativa nem renomeia) e simula por padrão. No servidor, depois do deploy que trouxe o arquivo, abra o **Terminal** do container no Coolify e faça o backup antes:

```sh
python manage.py backup_sqlite
python manage.py import_catalog apps/tickets/data/catalogo_2026-12-04.json          # simula e mostra o que vai criar
python manage.py import_catalog apps/tickets/data/catalogo_2026-12-04.json --apply  # grava
```

Rodar de novo o mesmo arquivo não duplica nada. Nome de departamento que só difere de um existente por acento/pontuação ("PÓS VENDAS" x "POS VENDAS") é ignorado com aviso.

### Zerar a fila de chamados (limpeza antes de começar a operação)

Exceção única à regra de que nada é excluído: o comando `zerar_chamados` apaga **todos** os chamados com anotações, histórico e imagens. Usuários, departamentos, classificações, status e os logs do servidor ficam. No Terminal do container no Coolify:

```sh
python manage.py zerar_chamados                    # simula e mostra quantos itens seriam apagados
python manage.py zerar_chamados --apply            # faz backup do SQLite, pede para digitar ZERAR e apaga
```

A numeração dos protocolos continua de onde parou; para recomeçar do `00001`, acrescente `--zerar-protocolo`. As imagens não entram no backup do SQLite: depois de apagadas, não voltam.

### Backup Manual do SQLite

```powershell
.\.venv\Scripts\python.exe manage.py backup_sqlite
```

---

## Deploy no Coolify

1. Crie uma aplicação no Coolify apontando para este repositório com **Build Pack: Dockerfile** (porta exposta **`8472`**).
2. **Mantenha apenas 1 réplica** do container (SQLite usa volume local persistente).
3. Configure **Persistent Storage** no Coolify montando um volume em:
   - Destination Path: `/app/data` (armazena `/app/data/db.sqlite3`, `/app/data/media/` e `/app/data/backups/`).
4. Configure as variáveis de ambiente obrigatórias (`DJANGO_DEBUG=False`):
   - `DJANGO_SECRET_KEY`: chave longa e aleatória (**obrigatória em produção, mín. 20 caracteres**)
   - `DJANGO_DEBUG`: `False`
   - `DJANGO_ALLOWED_HOSTS`: domínio público (ex.: `chamados.suaempresa.com.br`)
   - `DJANGO_CSRF_TRUSTED_ORIGINS`: URL completa com HTTPS (ex.: `https://chamados.suaempresa.com.br`)
   - `ARK_DATA_DIR`: `/app/data`
   - `TIME_ZONE`: `America/Sao_Paulo`
   - `PORT`: `8472`
   - `ARK_ADMIN_EMAIL`: e-mail do administrador inicial
   - `ARK_ADMIN_NAME`: nome do administrador inicial
   - `ARK_ADMIN_PASSWORD`: senha forte inicial do administrador (**obrigatória na criação inicial em produção, mín. 8 caracteres**)
   - `ARK_ZABBIX_TOKEN`: token da integração Zabbix (sem ele a rota `/api/integracoes/zabbix/` responde 503)
5. Healthcheck configurado no `/healthz/` (porta **`8472`**).
6. *(Opcional recomendado)* Crie uma **Scheduled Task** no Coolify executando diariamente:
   ```sh
   python manage.py backup_sqlite --keep 14
   ```
