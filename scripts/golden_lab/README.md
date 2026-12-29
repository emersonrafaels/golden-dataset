# Golden Lab em Python

Sete scripts para construir um Golden Dataset e testar um sistema contra ele, um por decisão do material
oficial (`docs/guia/golden_lab.html`, aberto em `/golden-lab` com o painel no ar). A aba **Golden Lab** do
painel mostra o mesmo passo a passo, com o código de cada script, e executa os scripts com o seu rascunho.

Só precisam do **Python 3.11 ou mais recente**, sem instalar nada. Para usar em outro projeto, copie esta
pasta ou baixe o kit pelo painel, que já leva os seus dados.

## Escolha o tipo de caso

O tipo define as classes iniciais, a forma da referência e a regra que diz se a resposta está certa.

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

Precisa de outro? Comece pelo tipo mais parecido e troque as classes no `task.json`. Tradução,
reescrita e geração de código, por exemplo, cabem em `generation`, com um juiz (veja abaixo).

## Comece pelo exemplo

```bash
cd scripts/golden_lab
python step1_task.py --list            # os tipos
python run_example.py --kind chatbot   # os sete passos de uma vez
```

Para resolver os problemas você mesmo:

```bash
python step1_task.py --dir teste --kind chatbot --example
python step5_adjudicate.py --dir teste      # um conflito e três casos para auditar
python step6_freeze.py --dir teste
```

O exemplo de `comparison` traz ainda um vazamento entre conjuntos. Os casos são fictícios e os votos são
didáticos, não de especialistas: não servem para aprovar uma mudança real.

## Passo a passo com os seus dados

Todo passo lê e grava arquivos em `--dir`, lista o que falta e pode ser rodado de novo sem perder o que você
preencheu.

| Passo | Comando | Você faz |
|---|---|---|
| 1. Tarefa | `python step1_task.py --dir meu_golden --kind rag` | preenche o `task.json`: pergunta, erro impeditivo, classes e critérios |
| 2. Amostra | `python step2_sample.py --dir meu_golden --input operacao.csv --id-col id --text-col texto --size 200 --challenge desafio.csv` | escolhe os casos de desafio, preenche `group` no `cases.csv` e põe a base de apoio no `corpus.csv` |
| 3. Rubrica | `python step3_rubric.py --dir meu_golden` | completa o `rubric.md` |
| 4. Rótulos | `python step4_label.py --dir meu_golden` | envia `votes_a.csv` a um revisor e `votes_b.csv` a outro |
| 5. Adjudicação | `python step5_adjudicate.py --dir meu_golden` | decide os conflitos em `adjudication.csv`; quem não rotulou marca `ok` em `audit.csv` |
| 6. Congelamento | `python step6_freeze.py --dir meu_golden` | revisa o `splits.csv`; com os seis controles atendidos, sai `versions/v1/` |
| 7. Teste | `python step7_test.py --dir meu_golden --system meu_sistema.py` | lê a decisão: aprovar, bloquear ou coletar mais casos |

Código de saída: `0` sem pendências, `1` com pendências ou sistema não aprovado, `2` erro de uso. Assim o
passo 7 serve de gate num pipeline de CI. `--help` mostra todas as opções de cada script.

Os CSVs abrem direto no Excel. Prefira IDs com letras (`ORC-001`): o Excel corta os zeros de `001`.

Na comparação, o segundo texto vai na coluna de contexto (`--context-col`). A base de apoio (`corpus.csv`, com `id` e
`text`) muda com a tarefa: documentos em `retrieval` e `rag`, conhecimento em `chatbot`, rótulos em `multilabel`, tipos
de entidade em `entities` e ferramentas em `tools`. A referência só aceita o que está nela.

## Escreva a referência

Na coluna `answer` dos votos:

| Escrita | Significado | Exemplo |
|---|---|---|
| `a \| b` | itens separados | `cartão \| Pix \| boleto` |
| `a ~ b` | qualquer uma das formas serve | `7 dias ~ sete dias` |
| `!item` | não pode aparecer | `!30 dias` |
| `@documento` | fonte que precisa ser citada | `@DOC-01` |
| `TIPO=trecho` | entidade extraída; repita o tipo se houver mais de uma | `PESSOA=Ana Souza ~ Ana \| DATA=12/05/2026` |
| `campo=valor` | campo extraído; sem valor, o documento não o traz | `total=1.250,00 \| desconto=` |
| `a > b` | ferramentas nesta ordem | `buscar_pedido > abrir_troca` |

- Em `classification`, `levels` e `comparison`, a classe já é a referência: deixe `answer` em branco.
- Em `multilabel`, a referência é a lista completa: um rótulo a mais na resposta também é erro.
- Escolha fatos curtos: a conferência procura as palavras exatas, sem diferenciar maiúsculas e acentos.
- Use `!` só para o que torna a resposta errada em qualquer frase. “Não aceitamos em 30 dias” contém “30 dias”.
- Números são comparados pelo valor (`R$ 1.250,00` é `1250`). Para datas, combine um formato na rubrica.
- A coluna `proposal` do `cases.csv`, opcional, leva uma sugestão aos dois revisores. Ela poupa tempo, mas
  influencia os votos: nunca use a saída do sistema avaliado.

O Kappa é calculado na classe. A coincidência entre os itens (F1) só informa; todo item diferente vira conflito.

## Ligue o seu sistema

Crie um arquivo com `predict(case)`. Ele recebe só `id`, `text` e `context`, nunca a resposta esperada:

```python
def predict(case):
    reply = meu_modelo(case["text"], case["context"])
    return reply.classe  # classificação, níveis e comparação
    # return reply.classe, reply.resposta                  # resumo, chatbot, geração
    # return reply.rotulos                                 # multirrótulo
    # return [f"{e.tipo}={e.trecho}" for e in reply.entidades]  # entidades
    # return [doc.id for doc in reply.documentos]          # retrieval, na ordem
    # return {"label": "RESPONDER", "answer": reply.texto, "sources": reply.fontes}  # RAG
    # return {"numero": reply.numero, "total": reply.total}  # extração de campos
    # return [call.name for call in reply.tool_calls]      # ferramentas
```

- Se o sistema só devolve a resposta, o script supõe a classe que responde. Lista vazia vira a classe que
  recusa em `multilabel`, `entities`, `retrieval`, `extraction` e `tools`. Num chatbot, **informe a classe quando ele recusar**: sem ela,
  a recusa conta como resposta.
- `setup(folder)`, opcional, roda uma vez antes do primeiro caso.
- Uma exceção vira erro técnico do caso, separado do acerto.
- Se o sistema não é Python, gere um CSV com `id`, `label`, `answer`, `sources` e `verdict` a partir de
  `versions/v1/inputs_holdout.csv` e use `--predictions respostas.csv`. Só `id` e a resposta são obrigatórios.
- `--split dev` testa no desenvolvimento, sem decidir. `--compare relatorio.json` mostra o que mudou.

`system_example.py` é a linha de base de cada tipo, sem LLM: o piso que o seu sistema precisa superar.
Neste repositório, `--system system_agent.py` testa um agente com LLM, descrito num `agent.json` na pasta de trabalho.
**Consome tokens** e precisa das credenciais em `config/`.

## Use um juiz quando as palavras não bastam

Em `rag`, `chatbot`, `summary` e `generation`, a mesma ideia pode vir com outras palavras. Um parecer vale no lugar da
conferência automática do conteúdo:

```python
def judge(case, reference, output):
    # reference: label e answer; output: answer e sources
    opinion = meu_llm_juiz(case["text"], reference["answer"], output["answer"])
    return opinion.aprovado, opinion.motivo
```

```bash
python step7_test.py --dir meu_golden --system meu_sistema.py --judge meu_juiz.py
```

O parecer de uma pessoa entra pela coluna `verdict` (sim ou não) do CSV. O juiz não conserta uma decisão
errada, como responder o que deveria recusar. Antes de confiar num LLM juiz, compare-o com pessoas nos mesmos
casos: `cohen_kappa`, no passo 5, serve para isso.

## Adapte à sua tarefa

No `task.json`:

- **`labels`** aceita qualquer classe. Em `levels`, a ordem é a escala, do mais baixo ao mais alto.
- **`negative_label`**: a classe que recusa. Responder quando ela era a certa é erro impeditivo.
- **`critical_label`**: a classe que não pode ser perdida, como URGENTE numa triagem.
- **`abstain_label`**: a classe para falta de informação. Fica na base, fora da nota. Use `null` se não houver.
- **`max_critical_errors`** e **`min_accuracy`**: os critérios de aprovação.
- **`top_k`**: quantos resultados contam em `retrieval`.

Os limites `MIN_KAPPA`, `MIN_AUDIT_APPROVAL` e `AUDIT_FRACTION` ficam no início do `step5_adjudicate.py`. Um tipo
novo é uma entrada em `KINDS`, no `genai_eval.py`, com uma das sete regras: `exact`, `scale`, `set`,
`ranking`, `checklist`, `fields` ou `steps`. O painel usa o mesmo arquivo.

As funções também podem ser importadas: `score_case`, `evaluate`, `wilson_interval` e `cases_needed`
(`genai_eval.py`), `cohen_kappa` (passo 5) e `propose_splits` (passo 6).

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `genai_eval.py` | tipos de caso, regras de avaliação, decisão e linha de base |
| `golden_io.py` | leitura e gravação, comum a todos os passos |
| `step1_task.py` a `step7_test.py` | um script por passo |
| `system_example.py` | sistema de exemplo, sem LLM: ponto de partida para o seu |
| `system_agent.py` | liga um agente deste repositório ao passo 7 (não vai no kit baixado) |
| `run_example.py` | os sete passos do exemplo de uma vez |
| `examples/` | dados do exemplo de cada tipo |
