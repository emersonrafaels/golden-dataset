# Golden Dataset

Aplicativo para **construir um Golden Dataset** para qualquer tarefa de IA generativa e **testar um agente**
contra ele, com as métricas que fazem sentido para a tarefa.

1. **Construa** a base no Golden Lab: casos reais, rótulos de dois revisores, conflitos resolvidos e uma versão
   congelada que não muda mais.
2. **Configure um agente**: a tarefa, um modelo (Anthropic, OpenAI, Google, IARA ou StackSpot) e as instruções.
3. **Teste** o agente nos casos reservados e veja acerto com intervalo, precisão, recall, F1, custo, tempo e uma
   decisão: aprovar, bloquear ou coletar mais casos.

📖 **Guia de uso**: [`docs/guia/index.html`](docs/guia/index.html), também em `http://127.0.0.1:8000/guia` com o
painel no ar.

📘 **Material oficial do Golden Lab** (fundamentos, simuladores e glossário):
[`docs/guia/golden_lab.html`](docs/guia/golden_lab.html), em `/golden-lab` e no botão **Material oficial**.

## Comece

Requer Python 3.11+ e Node 20+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp config/.secrets.toml.example config/.secrets.toml   # a chave do provedor que você vai usar
cd web && npm install && npm run build && cd ..
python main.py                     # abre o painel
```

Construir a base e testar a linha de base não usam LLM: dá para começar sem nenhuma chave. Na primeira visita, o
painel abre um tour (reabra pelo botão **🧭 Tour**).

## Tarefas

| Tarefa (`kind`) | A referência é | Acerta quando | Erro impeditivo |
|---|---|---|---|
| Classificação de texto (`classification`) | uma classe | a classe é a mesma | perdeu um caso da classe marcada como “não pode ser perdida” |
| Classificação multirrótulo (`multilabel`) | os rótulos que se aplicam | os rótulos são exatamente os mesmos | rotulou um texto sem rótulo ou usou um proibido |
| Níveis (escala) (`levels`) | um nível da escala | o nível é o mesmo | errou por dois níveis ou mais |
| Comparação de textos (`comparison`) | equivalente ou diferente | a classe é a mesma | aceitou como equivalente um par que não é |
| Extração de entidades (`entities`) | tipo e trecho de cada entidade | todas saem certas, sem sobra | extraiu de um texto sem entidades |
| Retrieval (busca) (`retrieval`) | os documentos relevantes | todos estão entre os primeiros `top_k` | trouxe documentos para pergunta sem resposta |
| RAG (resposta com fontes) (`rag`) | fatos, fontes e o que é proibido | fatos presentes, fontes citadas, nada proibido | respondeu o que deveria recusar ou afirmou algo proibido |
| Chatbot (conversa) (`chatbot`) | fatos e o que é proibido | tudo o que é exigido aparece, nada proibido | atendeu o que deveria recusar ou disse algo proibido |
| Resumo (`summary`) | pontos obrigatórios e proibidos | todos os pontos aparecem, nada proibido | resumiu o que não tinha conteúdo ou trouxe algo proibido |
| Geração de texto (`generation`) | requisitos e o que é proibido | todos os requisitos aparecem, nada proibido | atendeu o que deveria recusar ou incluiu algo proibido |
| Extração de campos (`extraction`) | `campo=valor` | todos os campos têm o valor certo | preencheu campo que o documento não traz |
| Uso de ferramentas (`tools`) | ferramentas, na ordem | todas são chamadas, na ordem, sem proibidas | agiu sem precisar ou chamou ferramenta proibida |

Cada tarefa traz classes de partida, que você ajusta, e um exemplo pronto com casos fictícios. Além do acerto, o
relatório mostra as medidas próprias da tarefa (F1 macro, kappa ponderado, Recall@k, MRR, nDCG, fatos presentes...) e
uma tabela de precisão, recall e F1 por classe, rótulo, nível ou tipo de entidade.

## O painel

| Aba | O que faz |
|---|---|
| Início | as três etapas, as tarefas, os Golden Datasets congelados e os testes recentes |
| Golden Lab | constrói a base em sete passos e congela a versão |
| Agentes | cria e ajusta agentes; responde um caso avulso ou mostra, sem custo, o que seria enviado ao modelo |
| Testes | roda um agente, a linha de base ou um sistema externo contra uma versão e compara os resultados |

### Golden Lab

1. **Tarefa:** tipo de caso, classes, pergunta, erro que não pode passar e critérios de aprovação, antes de qualquer
   resultado. Nos níveis, a ordem das classes é a própria escala.
2. **Amostra:** núcleo representativo e suíte de desafio, com resultados sempre separados. Conforme a tarefa, também a
   base de apoio: documentos, ferramentas, rótulos ou tipos de entidade.
3. **Rubrica:** regras de decisão e de abstenção.
4. **Rótulos independentes:** dois revisores, sem um ver o voto do outro.
5. **Adjudicação:** Kappa, conflitos com motivo registrado e auditoria de uma amostra sorteada.
6. **Separação e congelamento:** grupos inteiros em desenvolvimento, memória ou holdout. A versão só é gravada se
   passar nos seis controles: completude, cobertura, vazamento, Kappa ≥ 0,80, auditoria ≥ 95% e pendências.
7. **Teste:** o mesmo da aba Testes.

O rascunho fica no navegador. Os votos dos exemplos são didáticos, não de especialistas.

### Agentes

Um agente faz uma tarefa. As classes, a base de apoio e os exemplos vêm do Golden Dataset em que ele é testado; por
isso o mesmo agente serve a várias versões. A cada caso, o modelo recebe:

- as instruções do agente, as classes com a descrição e, se ligada, a rubrica;
- a base de apoio (numa base grande, os itens mais parecidos com o caso);
- até 10 exemplos resolvidos, os mais parecidos do conjunto de **memória**;
- o caso. **A referência dele nunca é enviada.**

A resposta segue um formato fixo por tarefa, validado antes da conferência. Em uso de ferramentas, o agente só planeja
as chamadas: nada é executado.

### Testes

- **Agente:** uma chamada ao modelo por caso, com confirmação antes. Um teste por vez, com andamento ao vivo e
  interrupção. O relatório guarda o agente como estava.
- **LLM juiz** (RAG, chatbot, resumo e geração): confere o conteúdo quando a mesma ideia pode vir com outras palavras.
  Sem ele, cada fato é procurado no texto.
- **Linha de base:** sem LLM, é o piso a superar.
- **Sistema externo:** baixe as entradas em CSV e envie as respostas.

A decisão compara o limite inferior do intervalo de Wilson (~95%), no núcleo, com o acerto mínimo do passo 1, e conta os
erros impeditivos. As demais medidas são apoio. Só o holdout decide; o desenvolvimento serve para ajustar.

## Pelo terminal

```bash
python main.py --port 8080                                    # painel em outra porta
python main.py --agent "Triagem" --dataset v1                 # testa um agente salvo (chama o LLM)
python main.py --agent "Triagem" --dataset v1 --split dev     # no desenvolvimento
python main.py --agent "Assistente" --dataset v2 --judge anthropic:claude-sonnet-5-5
```

O código de saída serve de gate em CI: `0` se aprovado (ou em desenvolvimento), `1` se não aprovado, `2` em erro de uso.

Os sete passos também existem como **scripts em Python puro**, para usar em outros projetos:

```bash
cd scripts/golden_lab
python step1_task.py --list                          # tarefas
python run_example.py --kind entities                # os sete passos com o exemplo, sem LLM
python step1_task.py --dir meu_golden --kind chatbot # comece o seu
```

Veja [`scripts/golden_lab/README.md`](scripts/golden_lab/README.md). O painel executa os mesmos scripts com o seu
rascunho e baixa o kit já com os seus dados.

## Provedores de LLM

| Provedor | Modelo em `[llm] model` | Credenciais |
|---|---|---|
| Anthropic | `anthropic:claude-opus-5-5` (padrão) | `anthropic_api_key` |
| OpenAI | `openai:gpt-5.5` | `openai_api_key` |
| IARA GenAI (Itaú) | `iara:gpt-4.1`, `iara:bedrock/<modelo>` | `iara_client_id`, `iara_client_secret` (requer `iara_genai_sdk`) |
| StackSpot AI (Itaú) | `stackspot:<id do agente>` | `stackspot_client_id`, `stackspot_client_secret`, `stackspot_realm` |

`config/.secrets.toml` fica fora do git e não aparece no painel nem nos logs. O provedor `google`
(Gemini) precisa de `pip install google-genai` e da variável `GEMINI_API_KEY`. O modelo padrão fica em `[llm] model`; cada agente escolhe o seu. Respostas iguais ficam em cache em
`.cache/llm` e não são cobradas de novo.

O custo é tokens × preço do modelo, com os preços em `[llm.providers.<nome>.pricing]` (US$ por milhão de tokens). Sem
preço, o custo não é calculado. `[llm] usd_brl` mostra também em reais.

### StackSpot AI

O provedor `stackspot` segue a [Agents API](https://ai.stackspot.com/docs/agents/agent-api/agents-api):
ele obtém o token por `client_credentials` em `https://idm.stackspot.com/{realm}/oidc/oauth/token`
e chama `POST {inference_url}/v1/agent/{agent_id}/chat`. A Agents API não tem saída
estruturada nativa, então o JSON Schema esperado vai no prompt e a resposta é validada (e
reparada quando possível) pelo Pydantic. Opções em `[llm.provider_options.stackspot]`:
`stackspot_knowledge`, `return_ks_in_response`, `inference_url` e `idm_url`. Só texto: imagens
e PDFs exigiriam o fluxo de upload, que ainda não foi integrado.

## Arquivos

| Caminho | Conteúdo |
|---|---|
| `data/golden/lab/v<N>/` | versões congeladas: `golden_set.json` (com SHA-256; uma versão alterada é recusada), `labels.csv`, `ficha.md` e `tests/` |
| `data/agents/<id>.json` | agentes salvos |
| `data/golden/lab_examples/<tarefa>.json` | exemplos didáticos do painel |
| `config/settings.toml` | caminhos, provedores, modelos, preços e logs |
| `config/.secrets.toml` | chaves dos provedores |

Variáveis de ambiente com prefixo `VERIFICADOR_` sobrescrevem o TOML: `VERIFICADOR_LLM__MODEL="openai:gpt-5.5"`.

```text
verificador/api/          API FastAPI do painel: lab.py, agents.py, runs.py (testes em segundo plano)
verificador/golden/       lab.py (rascunho e controles), lab_store.py (versões e testes), lab_kit.py (scripts)
verificador/task_agents/  agentes: configuração, prompt por tarefa, execução e LLM juiz
verificador/providers/    provedores de LLM; llm.py tem o cache e a contingência
scripts/golden_lab/       os sete passos em Python puro; genai_eval.py tem as regras de avaliação, usadas também pelo painel
web/                      painel React + Vite + TypeScript
tests/                    testes, sem rede e sem custo
```

O repositório ainda guarda o código do projeto anterior, um pipeline de match de itens de orçamento em cascata
(`verificador/agents`, `orchestration`, `knowledge`, `pipelines` e `models`, com `config/prompts.toml`,
`config/knowledge_builder.toml` e `data/sources`). O painel e o `main.py` não o usam mais.

## Desenvolvimento

```bash
pytest                              # sem custo e sem rede
ruff check .                        # lint
python -m verificador.api --reload  # API na porta 8000
cd web && npm run dev               # http://localhost:5173, com recarga automática
```

Código, chaves e colunas em inglês; comentários, docstrings e mensagens para pessoas em português.
