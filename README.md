# Verificador Inteligente: Match Contextual e Golden Dataset

Pipeline do **Match Contextual** do Verificador Inteligente de Orçamentos de Obras e as
ferramentas para montar e usar o **Golden Dataset** de avaliação. Cada item de orçamento
passa pela cascata de agentes (Material Banco → NLPU Pricing → Não LPU → LPU). Cada agente
**busca candidatos na KB do seu catálogo** e **decide com um LLM real** (Anthropic,
OpenAI, IARA ou StackSpot). O resultado é gravado em CSV/Parquet e conferido contra o
gabarito num painel web.

📖 **Guia do produto** (como usar e principais recursos): [`docs/guia/index.html`](docs/guia/index.html),
também servido em `http://127.0.0.1:8000/guia` enquanto o painel estiver no ar. Na primeira visita, o
painel abre um tour guiado pelas abas (reabra pelo botão **🧭 Tour** no cabeçalho).

> **As bases de itens ainda são fictícias** (`data/sources/`). O formato e o fluxo seguem a
> arquitetura do produto; troque os CSVs pelas bases reais de LPU, Material Banco e
> NLPU Pricing para usar dados de verdade.

## Como o fluxo funciona

```text
BASES DE ITENS (data/sources: nome técnico + unidade + atributos)
        │  mudou? (hash)
        ▼
KNOWLEDGE BUILDER (mock) ─► KB enriquecida por agente (data/knowledge_bases) ─► índice de busca
                                                                                    │
ITEM DO ORÇAMENTO (nome + unidade)                                                  │
        │                                                                           │
        ▼                                                                           ▼
AGENTE MATERIAL BANCO ── busca top-k na KB ─► LLM escolhe ─► score ≥ limiar? ── sim ─► FOUND (MATERIAL_BANCO)
        │ não
        ▼
AGENTE NLPU PRICING ──── busca top-k na KB ─► LLM escolhe ─► score ≥ limiar? ── sim ─► FOUND (NLPU_PRICING)
        │ não
        ▼
AGENTE NÃO LPU → LPU ─── busca top-k na KB ─► LLM escolhe ─► score ≥ limiar? ── sim ─► FOUND (LPU)
        │ não
        ▼
NOT_FOUND (o item se mantém como Não LPU)
```

- **Bases de itens → KB.** Quando a base de origem, a curadoria ou as regras mudam, o
  Knowledge Builder reconstrói a KB do agente na próxima execução. A KB tem os 11 campos de
  enriquecimento (intenção técnica, tipo, sinônimos, palavras-chave, aplicações típicas,
  "não confundir com", unidades compatíveis, query contextual, sensível à dimensão,
  substituível por outra dimensão, dimensões). Nesta etapa o builder é um **mock**: itens
  com curadoria (`data/sources/curated_enrichment.json`) usam a curadoria, como se fosse a
  resposta validada do LLM; os demais são enriquecidos pelas regras de
  `config/knowledge_builder.toml`.
- **Retrieval.** Cada agente recupera os `top_k` candidatos da sua KB por busca híbrida:
  BM25 sobre nome, sinônimos e palavras-chave, mais um *embedding fake* de n-gramas de
  caracteres (no lugar dos embeddings da IARA), fundidos por Reciprocal Rank Fusion. O
  contrato `Retriever.search` não muda quando a busca passar para a KB da IARA/StackSpot.
- **Decisão.** O LLM recebe o item e os candidatos com os campos da KB e devolve, em JSON
  validado pelo Pydantic, `candidate_code`, `score`, `justification` e `status`. O serviço
  aplica as guardas: o código precisa estar entre os recuperados (senão é ERROR) e o score
  abaixo do limiar vira NOT_FOUND.
- **Chain of Responsibility:** o primeiro FOUND encerra o fluxo. **Falha técnica vira ERROR
  e encerra a cascata**, nunca NOT_FOUND.

## Instalação

Requer Python 3.11+ e, para o painel, Node 20+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"            # inclui FastAPI, uvicorn, SDKs da Anthropic e da OpenAI
cp config/.secrets.toml.example config/.secrets.toml   # preencha as chaves do provedor
```

`config/.secrets.toml` fica fora do git. As chaves viram variáveis de ambiente (sem
sobrescrever as que já existem) e não aparecem no painel nem nos logs.

| Provedor | Modelo em `[llm] model` | Credenciais |
|---|---|---|
| Anthropic | `anthropic:claude-opus-5-5` (padrão) | `anthropic_api_key` |
| OpenAI | `openai:gpt-5.5` | `openai_api_key` |
| IARA GenAI (Itaú) | `iara:gpt-4.1`, `iara:bedrock/<modelo>` | `iara_client_id`, `iara_client_secret` (requer `iara_genai_sdk`) |
| StackSpot AI (Itaú) | `stackspot:<id do agente>` | `stackspot_client_id`, `stackspot_client_secret`, `stackspot_realm` |

Cada agente pode usar um modelo próprio em `[agents.<nome>] model = "..."` (ex.: um agente
do StackSpot por catálogo). Respostas iguais ficam em cache em `.cache/llm` e não são
cobradas de novo.

### StackSpot AI

O provedor `stackspot` segue a [Agents API](https://ai.stackspot.com/docs/agents/agent-api/agents-api):
ele obtém o token por `client_credentials` em `https://idm.stackspot.com/{realm}/oidc/oauth/token`
e chama `POST {inference_url}/v1/agent/{agent_id}/chat`. A Agents API não tem saída
estruturada nativa, então o JSON Schema esperado vai no prompt e a resposta é validada (e
reparada quando possível) pelo Pydantic. Opções em `[llm.provider_options.stackspot]`:
`stackspot_knowledge`, `return_ks_in_response`, `inference_url` e `idm_url`. Só texto: imagens
e PDFs exigiriam o fluxo de upload, que ainda não foi integrado.

## Execução

```bash
python main.py                     # abre o painel com a última execução (não chama o modelo)
python main.py --run               # novo teste: executa o pipeline, grava no histórico e abre o painel
python main.py --run --no-panel    # só executa e grava
python main.py --port 8080         # painel em outra porta (-p 8080)
python main.py --host 0.0.0.0      # aceita conexões de outras máquinas
```

**Abrir o painel não executa o modelo**: ele mostra as execuções já gravadas. Um novo teste
se executa com `--run` (ou com a aba **Executar lote** do painel). Com `--run`, o pipeline
processa `data/input/budget_items_sample.csv`, grava a execução no **histórico**
(`data/output/runs/<data>_<run_id>/` com `inferences.csv`, `.parquet` e `run.json` com
modelos, limiares e ordem usados), atualiza a cópia da última em
`data/output/inferences.csv` e imprime uma amostra e as métricas. Sem credencial para o
modelo configurado, o `main.py --run` para com uma mensagem clara: preencha a chave em
`config/.secrets.toml` ou troque o modelo.

Os parâmetros da execução são variáveis no topo do `main.py`. Com `None`, vale o que está
no `config/settings.toml`:

```python
ENVIRONMENT: str | None = None          # "development", "test" ou "production"
SETTINGS_FILE: Path | None = None       # TOML de parâmetros alternativo
PROMPTS_FILE: Path | None = None        # TOML de prompts alternativo
INPUT_CSV: Path | None = None           # ex.: Path("data/input/outro.csv")
OUTPUT_DIR: Path | None = None          # ex.: Path("data/output/teste")
AGENT_ORDER: list[str] | None = None    # ex.: ["lpu", "material_banco", "nlpu_pricing"]

OPEN_PANEL: bool = True                 # abre o painel web ao fim (False: só o pipeline)
PANEL_HOST: str = "127.0.0.1"
PANEL_PORT: int = 8000                  # se estiver ocupada, usa a próxima livre
```

### Logs (loguru)

Os logs saem pelo [loguru](https://github.com/Delgan/loguru), configurado em `[logging]`
(`format = "text"`, colorido no terminal, ou `"json"`, uma linha JSON por evento). Em
`INFO`, o lote aparece passo a passo: início (itens, cascata, modelo), cada item com a
posição na fila, cada agente consultado (encontrou ou não, candidatos da KB, modelo,
tokens e tempo), o desfecho com a estimativa do tempo restante e o resumo final. `DEBUG`
acrescenta os candidatos recuperados e as chamadas ao LLM. O `logging` padrão (uvicorn,
SDKs) é redirecionado para o loguru.

### Custo estimado

O custo de cada execução é tokens × preço do modelo de cada chamada, com os preços em
`[llm.providers.<nome>.pricing]` (US$ por milhão de tokens de entrada / saída). Os da
Anthropic já vêm preenchidos; os de OpenAI, Google, IARA e StackSpot ficam para você
preencher com os do contrato (sem preço, o modelo aparece como "sem preço configurado").
`[llm] usd_brl` mostra também em reais. Respostas do cache não custam.

### Execuções feitas fora do painel

Resultados gerados em outro lugar (outro script, notebook, ambiente) entram no histórico
pelo botão **Importar execução** da aba Executar lote. O arquivo é uma planilha Excel
(`.xlsx`, primeira aba), um CSV (vírgula ou ponto e vírgula; aceita vírgula decimal) ou um
JSON (lista de objetos, ou `{"items": [...]}`), com as colunas do `inferences.csv` e uma
execução por arquivo. O modal oferece um modelo `.xlsx` para baixar
(`GET /api/history/import/template`).

| Coluna | |
|---|---|
| `item_id`, `status` | obrigatórias; `status` é `FOUND`, `NOT_FOUND` ou `ERROR` |
| `candidate_type` | obrigatória quando `FOUND`: `LPU`, `NLPU_PRICING` ou `MATERIAL_BANCO` |
| `candidate`, `score` | para o acerto de candidato e a calibração da confiança |
| demais colunas | opcionais; sem `run_id`/`executed_at`, a execução ganha um ID novo e a data do envio; tempo e tokens ficam zerados |

A execução importada tem origem "arquivo", é conferida contra o gabarito e comparada com as
demais como qualquer outra. O modelo não é chamado, e o `inferences.csv` da raiz (cópia da
última execução do pipeline) não muda.

### Bases de conhecimento pela linha de comando

```bash
python -m verificador.knowledge build                       # reconstrói e publica as KBs
python -m verificador.knowledge status                      # KB publicada está em dia com a base?
python -m verificador.knowledge search "parede removível"   # top-k de cada KB (sem LLM)
```

## Testes e qualidade

```bash
pytest            # sem custo e sem rede: decisor de regras de tests/fakes.py e provedores falsos
ruff check .      # lint (PEP 8, imports, boas práticas)
ruff format .     # formatação
```

## Painel web (React)

Backend FastAPI em `verificador/api/` e frontend React + Vite + TypeScript em `web/`.

```bash
cd web && npm install && npm run build && cd ..
python main.py                     # abre o painel com a última execução
python -m verificador.api          # o mesmo, sem abrir o navegador
```

Para desenvolver o frontend com recarga automática:

```bash
python -m verificador.api --reload # terminal 1: API na porta 8000
cd web && npm run dev              # terminal 2: http://localhost:5173 (proxy /api → 8000)
```

| Aba | O que faz |
|---|---|
| Visão geral | histórico de execuções (sem chamar o modelo): escolha a execução analisada e uma para comparar; métricas contra o gabarito (acurácia, precisão/recall de encontrados, matriz rótulo × predição), evolução das métricas entre execuções, itens que mudaram, estabilidade de cada item e a tabela de itens (ordenável e filtrável) com justificativa, modelo e tokens por agente |
| Testar item | roda a cascata para um item; mostra onde ela parou, a decisão de cada agente (modelo, tokens, cache), os candidatos recuperados da KB (posição e score da busca, score das regras), os descartes e o prompt enviado. Provedor e modelo (da lista ou digitado em "Outro…"), ordem e limiares ajustáveis. Link direto: `#/playground?id=ORC-006` |
| Executar lote | executa um novo teste em segundo plano com os parâmetros escolhidos (pede confirmação antes de gastar tokens) e mostra a fila ao vivo: cada item na fila, em análise ou concluído, com a classe predita, a conferência com o gabarito, o tempo restante e o custo até ali (dá para interromper); ao fim, confere contra o gabarito, mostra o custo, o que mudou em relação à última execução e salva no histórico |
| Gabarito | cobertura do dataset, rótulos por item e download do CSV |
| Knowledge Bases | busca direta nas KBs (retrieval + regras, sem LLM), proveniência de cada KB (base de origem, versão, itens curados × por regra), itens enriquecidos e botão para reconstruir |

## Dados

| Arquivo | Conteúdo |
|---|---|
| `data/sources/*_items.csv` | bases de itens (fictícias): `code`, `technical_name`, `unit` e atributos do catálogo (`supply`, `reference_price`, `lpu_code`, `price_<região>`) |
| `data/sources/curated_enrichment.json` | enriquecimento curado por `code` (simula a saída validada do LLM do Knowledge Builder) |
| `data/knowledge_bases/*.json` | KBs publicadas (geradas), com versão, impressão digital e proveniência |
| `data/input/budget_items_sample.csv` | itens de orçamento: `item_id`, `item_name` e, opcional, `unit` |
| `data/golden/golden_labels.csv` | gabarito (Golden Dataset) |
| `data/output/runs/<data>_<run_id>/` | histórico: uma pasta por execução (`inferences.csv`, `.parquet`, `run.json`) |
| `data/output/inferences.csv` | cópia da última execução |

Os 13 itens de exemplo cobrem os quatro desfechos:

| Desfecho | Itens | O que demonstram |
|---|---|---|
| Material Banco | ORC-001 a 003 | match por termos e dimensão compatível (rack 44U × 12U, câmera dome × bullet) |
| NLPU Pricing | ORC-004 a 006 | ORC-006 também existe na LPU, mas a cascata para antes |
| LPU | ORC-007 a 010 | equivalências via sinônimos ("parede removível" → "parede drywall") |
| NOT_FOUND | ORC-011 a 013 | sem similar; regra "não confundir com" (compra × locação); dimensão divergente (42U × 44U) |

### Dataset de saída

| Coluna | Descrição |
|---|---|
| `item_id`, `item_name`, `unit` | identificação original |
| `candidate`, `candidate_code`, `score`, `justification`, `candidate_type` | resposta do agente que encerrou a cascata |
| `status` | FOUND, NOT_FOUND ou ERROR |
| `executed_agents` | sequência chamada (ex.: `material_banco > nlpu_pricing`) |
| `latency_ms`, `latency_by_agent_ms` | tempo total e por agente |
| `trace_by_agent` | JSON por agente: modo, modelo (pedido e efetivo), tokens, cache e candidatos recuperados |
| `input_tokens`, `output_tokens` | tokens somados dos agentes chamados |
| `pipeline_version`, `run_id`, `executed_at` | rastreabilidade da execução |
| `error_message` | detalhe da falha, quando houver |

### Gabarito

| Coluna | Descrição |
|---|---|
| `item_id`, `item_name`, `unit` | identificação do item |
| `expected_status` | `FOUND` ou `NOT_FOUND` (ERROR nunca é desfecho esperado) |
| `expected_candidate_type` | obrigatório em FOUND; vazio em NOT_FOUND |
| `expected_candidate` | opcional; quando informado, o nome técnico também é conferido (sem diferenciar maiúsculas e acentos) |
| `notes`, `updated_at` | justificativa da curadoria e data da última edição |

Um item **confere** quando status, tipo e (se informado) candidato batem. As taxas só
consideram itens com gabarito.

## Configuração (Dynaconf + Pydantic)

| Arquivo | Conteúdo |
|---|---|
| `config/settings.toml` | caminhos, colunas do CSV, ordem/limiar/modelo/base de cada agente, `[llm]`, `[retrieval]`, `[knowledge_builder]`, normalização, logging |
| `config/prompts.toml` | prompts em pt-BR de cada agente (com o bloco de candidatos) e o formato de resposta |
| `config/knowledge_builder.toml` | regras do Knowledge Builder mock (sinônimos, intenções, famílias de unidade) |
| `config/.secrets.toml` | chaves dos provedores (fora do git; modelo em `.secrets.toml.example`) |

- **Ambientes:** `[default]` vale para todos; `[development]`, `[test]` e `[production]`
  sobrescrevem só o que informam. `[test]` usa o modelo `test:regras`, que os testes
  interceptam com um decisor determinístico (nenhum teste chama provedor pago).
- **Seletor do painel:** `[llm.providers.<nome>]` define os provedores e os modelos
  sugeridos (`label`, `models`, `model_hint`). A lista é só sugestão: "Outro…" aceita
  qualquer id. Provedor sem credencial aparece desabilitado.
- **Variáveis de ambiente:** prefixo `VERIFICADOR_` e `__` para níveis aninhados.

```bash
VERIFICADOR_LLM__MODEL="openai:gpt-5.5" python main.py --run
VERIFICADOR_AGENTS__LPU__THRESHOLD=0.8 python main.py --run
```

## Estrutura

```text
config/                     settings.toml, prompts.toml, knowledge_builder.toml, .secrets.toml
data/sources/               bases de itens (fictícias) e curadoria do enriquecimento
data/knowledge_bases/       KBs publicadas (geradas pelo Knowledge Builder)
data/input|output|golden/   itens de orçamento, resultados e gabarito
verificador/config/         AppSettings (Pydantic), SettingsLoader (Dynaconf) e segredos
verificador/models/         contratos: BudgetItem, AgentResponse, DecisionTrace, InferenceRecord...
verificador/knowledge/      bases de origem, Knowledge Builder mock, KBs, busca híbrida; CLI
verificador/agents/         CatalogMatchAgent, 3 agentes, decisores (LLM e regras), PromptBuilder, AgentFactory
verificador/providers/      provedores de LLM: anthropic, openai, google, iara, stackspot
verificador/llm.py          LlmClient: "provedor:modelo", cache em disco e contingência
verificador/orchestration/  AgentHandler e AgentOrchestrator (Chain of Responsibility)
verificador/pipelines/      BudgetItemLoader, BatchInferencePipeline, InferenceResultWriter, métricas
verificador/golden/         GoldenLabel, GoldenDatasetStore e GoldenEvaluator
verificador/api/            API FastAPI do painel e lançador usado pelo main.py
web/                        painel React + Vite + TypeScript
tests/                      testes (decisor de regras em tests/fakes.py e provedores falsos)
main.py                     variáveis de execução, RunOverrides, InferenceApplication e ExecutionRunner
```

Código, chaves e colunas em inglês; comentários, docstrings, prompts e mensagens para
pessoas em português (mesmo padrão do Atest.AI).

## Fora do escopo desta etapa

Bases reais (hoje fictícias), Knowledge Builder com LLM, KB vetorizada na IARA/StackSpot,
Validated Match Memory (RA-ICL), semantic router e match fuzzy antes do Não LPU → LPU,
feedback humano com concordância e portão de qualidade em CI.
