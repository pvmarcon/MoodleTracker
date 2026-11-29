# MoodleTracker

Pipeline em Python 3.12 que monitora materiais e atividades do Moodle e faz quatro coisas:
1. Gera um **Second Brain em Markdown** por disciplina/aula, com frontmatter YAML e compatível com Obsidian/Git.
2. Indexa o conteúdo em **RAG** (PostgreSQL + pgvector).
3. Registra o **estágio de cada item** no banco.
4. Exibe tudo numa **web UI densa e escura inspirada no Autobrr**.

> Fase 1: coletor de **pasta local** (offline), parsers PDF/PPTX/HTML, `.md` particionado, chunks e embeddings opcionais, scheduler, API e UI.
> O conector Moodle, o agente de rascunho e o bot do Discord têm interfaces prontas. Veja [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Rodando localmente

Requisitos: Python 3.12+, Docker (para o PostgreSQL) e [uv](https://docs.astral.sh/uv/) (ou pip).

```bash
cp .env.example .env
docker compose up -d db                      # PostgreSQL 16 + pgvector

uv venv -p 3.12 && source .venv/bin/activate
uv pip install -e ".[dev]"                   # ou: pip install -r requirements.txt -e .

moodletracker db init                        # extensão, tabelas, vector(N) + índice HNSW
moodletracker samples                        # (opcional) PDF/PPTX/HTML de exemplo em data/inbox
moodletracker run                            # uma passada do pipeline
moodletracker serve                          # UI + API em http://127.0.0.1:8000 (+ scheduler)
```

Coloque seus arquivos em `data/inbox/<Disciplina>/<Aula ou Módulo>/arquivo.(pdf|pptx|html)`. O resultado aparece em `data/brain/` e na UI.

### Coletando direto do Moodle

Há dois modos, escolhidos automaticamente (`MT_MOODLE_MODE=auto`):
- **webservice**: token do app móvel, o mesmo login do app "Moodle" do celular. É o mais estável.
- **web**: login pelo formulário do site e leitura das páginas das disciplinas. É usado quando a instituição bloqueia o app (`servicenotavailable`).

```bash
# .env (nunca commite este arquivo)
MT_COLLECTOR_ADAPTER=moodle
MT_MOODLE_BASE_URL=https://moodle.suainstituicao.edu.br
MT_MOODLE_USERNAME=seu_usuario
MT_MOODLE_PASSWORD=sua_senha
```

```bash
moodletracker moodle check --contents   # testa o login e lista disciplinas/materiais, sem baixar nada
moodletracker moodle debug <id>         # (modo web) salva o HTML da disciplina e mostra o que foi reconhecido
moodletracker run                       # baixa, gera os .md e indexa
```

Links externos postados como *URL* também entram. **Google Slides** é exportado como `.pptx`, **Google Docs** como PDF e
**arquivos do Google Drive** são baixados. Isso exige compartilhamento "qualquer pessoa com o link"; se não houver, o item vira uma
página com o link e um aviso. Outros links, como YouTube e sites, viram um `.md` com o endereço e a descrição.

Ele cobre arquivos de *Recurso* e *Pasta*, *Páginas* e atividades (tarefas, questionários, fóruns com descrição), que viram um `.md` com descrição e prazos. Os prazos ficam em `items.metadata.due_at`.
Cada seção do curso vira um módulo/aula. A senha só é usada para obter o token, que fica em `data/cache/moodle/token.json` (permissão 600) e é renovado automaticamente.

### Painel acadêmico (notas, média e prazos)

No modo Moodle, cada execução também sincroniza:
- as **notas** do relatório do aluno: peso, nota, porcentagem e feedback;
- as **pendências** da linha do tempo: prazos, atrasadas e concluídas;
- o **status de envio** das tarefas: não enviado, rascunho, enviado ou avaliado.

A aba **Acadêmico** mostra as disciplinas do semestre atual (o semestre é lido do nome, por exemplo `02C-2026/2`). Por disciplina:
- **Notas oficiais** P1 e P2, digitadas nos campos da tabela a partir do portal do aluno. Média final = (P1 + P2) / 2 ≥ `MT_PASSING_GRADE` (padrão 7).
- **Quanto falta na próxima nota** (por exemplo, "7,5 na P2"), mais uma **estimativa da nota de prova** que considera suas atividades do Moodle
  (supõe que cada nota = 70% prova + 30% atividades, ajustável em `MT_ACTIVITIES_WEIGHT`).
- **Atividades do Moodle** como indicador de desempenho, com notas, pesos, feedback e status de envio no detalhe.

"Nota lançada", "nova entrega" e "pendência concluída" aparecem no feed.

```bash
moodletracker moodle grades   # sincroniza só notas/prazos e imprime o resumo no terminal
```

### Assistente (chat com IA)

Abra com o botão **Assistente** na barra lateral ou com `Ctrl+J`. Em **Configurações → Assistente** você escolhe o provedor, cola a chave de API e testa a conexão.
Provedores aceitos: Claude (Anthropic), ChatGPT (OpenAI), Gemini, DeepSeek, Kimi, Qwen, Grok, OpenRouter, Mistral, Groq, GLM, Ollama (local, sem chave) e qualquer endpoint compatível com OpenAI.

- A **chave** fica em `data/secrets.json`, um arquivo local com permissão 600 que não vai para o banco nem para o git. A API nunca devolve a chave.
  Também valem as variáveis de ambiente padrão de cada provedor, como `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` e `GEMINI_API_KEY`.
- A cada pergunta, o assistente recebe o **painel acadêmico** (notas, médias e prazos) e os **trechos mais relevantes dos materiais**, e cita as fontes como [n].
  Clicar numa citação abre o material. Sem embeddings, a busca é por palavras (full-text em português).
- **Perguntas sobre tempo** ("o conteúdo mais recente de BD", "o que vimos esta semana", "materiais de outubro", "as últimas 2 aulas de POO")
  escolhem os materiais pela **linha do tempo** da disciplina, não pela semelhança de texto. A disciplina pode ser citada pelo nome ou pela sigla.
  O Moodle não informa quando um arquivo foi publicado, então a data é estimada:
  - datas reais quando existem: abertura ou prazo das atividades, ou a coleta que encontrou o material pela primeira vez;
  - para o resto, a **ordem de publicação** (o id do módulo no Moodle é sequencial), com a data interpolada entre as datas conhecidas.

  Datas estimadas aparecem como `~10/11` (ou `após`/`até`). `moodletracker timeline banco` mostra a ordem usada.
- As conversas ficam salvas no banco. Use o histórico no topo do chat para voltar a uma conversa.
- Configurações e chaves só podem ser alteradas a partir do próprio computador. Para permitir isso de outro computador da rede, use `MT_ALLOW_REMOTE_ADMIN=true`.

As abas **Coleta** e **Acadêmico** ajustam o intervalo de coleta, a média de aprovação, o peso das atividades e outros valores. O que for salvo ali sobrepõe o `.env`.

### Embeddings (opcional)

Sem configuração, o pipeline para no estágio **chunks**. Para gerar vetores com Ollama local:

```bash
docker compose --profile ollama up -d && docker exec moodletracker-ollama ollama pull nomic-embed-text
# .env: MT_EMBEDDING_PROVIDER=openai  MT_EMBEDDING_MODEL=nomic-embed-text  MT_EMBEDDING_DIM=768
moodletracker run && moodletracker search "o que é BCNF?"
```

Também funciona com OpenAI (`MT_EMBEDDING_BASE_URL=https://api.openai.com/v1`, `text-embedding-3-small`, `MT_EMBEDDING_DIM=1536`) e qualquer API compatível com `/v1/embeddings`. A dimensão é fixada quando o banco é criado.

## Comandos

| Comando | Descrição |
|---|---|
| `moodletracker db init` / `db check` / `db schema` | cria/verifica o schema; imprime o DDL de referência |
| `moodletracker run` | uma execução do pipeline |
| `moodletracker serve [--no-scheduler]` | API + UI (scheduler embutido por padrão) |
| `moodletracker worker` | só o scheduler (para separar processos) |
| `moodletracker samples` | gera material de exemplo |
| `moodletracker search "pergunta"` | busca semântica com citações (`arquivo.md · p. 3`) |
| `moodletracker timeline [disciplina]` | materiais do mais recente ao mais antigo, com a data estimada |

## Desenvolvimento

```bash
pytest                       # testes de integração usam MT_TEST_DATABASE_URL (padrão: postgres em localhost:5432)
ruff check src tests && ruff format --check src tests
mypy src                     # strict
moodletracker db schema --dim 768 --out sql/schema.sql   # após mudar db/tables.py
```

Os testes marcados `db` criam e descartam o banco `moodletracker_test` e são pulados se não houver PostgreSQL acessível.

Toda a configuração fica em [.env.example](.env.example), com variáveis `MT_*` validadas por Pydantic Settings.
