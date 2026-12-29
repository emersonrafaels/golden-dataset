"""Tipos de caso de IA generativa e como cada um é avaliado.

Um Golden Dataset sempre guarda entrada, referência e evidência. O que muda de um caso para
outro é a forma da referência e a regra que diz se a resposta está certa:

    exact      classe                                      classification, comparison
    scale      classe numa escala ordenada                 levels
    set        conjunto de rótulos ou de entidades         multilabel, entities
    ranking    documentos que a busca precisa trazer       retrieval
    checklist  fatos exigidos, proibidos e fontes          rag, chatbot, summary, generation
    fields     campo=valor                                 extraction
    steps      ferramentas, na ordem                       tools

Escrita da referência, igual no CSV e no painel:

    a | b           itens separados por barra vertical
    a ~ b           qualquer uma das formas serve
    !item           não pode aparecer (erro impeditivo)
    @documento      fonte que a resposta precisa citar
    campo=valor     valor esperado; sem valor, o campo não existe no documento
    TIPO=trecho     entidade; o mesmo tipo pode aparecer várias vezes
    a > b           ferramentas nesta ordem

Só usa a biblioteca padrão. Os scripts do kit e o painel usam este mesmo arquivo.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

ERROR = "ERROR"  # falha técnica: não diz nada sobre a qualidade da resposta
SUITES = {"core": "Núcleo representativo", "challenge": "Suíte de desafio"}
_Z95 = 1.96
_MAX_CASES = 20_000


def normalize(text: str) -> str:
    """Minúsculas, sem acentos nem pontuação e com espaços simples."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


# -- Tipos de caso -----------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Kind:
    """Um tipo de caso: classes iniciais, textos de apoio e regra de avaliação."""

    id: str
    name: str
    summary: str
    scorer: str
    labels: dict[str, str]
    negative_label: str | None = None
    abstain_label: str | None = None
    critical_label: str | None = None
    # Exemplos para o passo 1.
    question: str
    unit_of_analysis: str
    critical_error: str
    # Como se chamam a entrada, o contexto, a referência e a base de apoio.
    text_name: str
    context_name: str
    answer_name: str = ""
    answer_hint: str = ""
    corpus_name: str = ""
    pass_rule: str
    critical_rule: str
    metrics: dict[str, str] = field(default_factory=dict)
    # O que cada linha da tabela de precisão e recall representa.
    table_name: str = "Classe"
    context_required: bool = False
    rubric: str
    # Instruções iniciais de um agente para a tarefa; as classes entram depois, da base.
    prompt: str


_AMBIGUOUS = "Falta informação para decidir; fica na base, fora da nota."
_FACTS_HINT = (
    "Um fato por item, separados por |. Use ~ para formas equivalentes, ! para o que não pode "
    "aparecer e @ para a fonte: 7 dias ~ sete dias | !30 dias | @DOC-01"
)
_CHECKLIST_METRICS = {"facts": "Fatos presentes", "sources": "Fontes citadas"}
_CLASS_METRICS = {"macro_f1": "F1 macro"}
_SET_METRICS = {
    "precision": "Precisão (micro)",
    "recall": "Recall (micro)",
    "f1": "F1 (micro)",
    "macro_f1": "F1 macro",
}

KINDS: dict[str, Kind] = {
    kind.id: kind
    for kind in (
        Kind(
            id="classification",
            name="Classificação de texto",
            summary="Em qual categoria o texto se encaixa?",
            scorer="exact",
            labels={
                "URGENTE": "Há risco ou serviço parado.",
                "FINANCEIRO": "Cobrança, pagamento ou nota fiscal.",
                "DÚVIDA": "Pedido de informação.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            abstain_label="AMBÍGUA",
            critical_label="URGENTE",
            question="O classificador pode encaminhar as mensagens sem revisão humana?",
            unit_of_analysis="Uma mensagem recebida.",
            critical_error="Mandar uma mensagem urgente para outra fila.",
            text_name="Texto",
            context_name="Contexto",
            metrics=_CLASS_METRICS,
            pass_rule="Classe igual à da referência.",
            critical_rule="Perdeu um caso da classe marcada como “não pode ser perdida”.",
            rubric="Leia o pedido principal, não a palavra que mais aparece.\n"
            "Se houver dois pedidos, vale o mais grave.\n"
            "Use a classe de abstenção só quando o texto não permitir decidir.",
            prompt="Você classifica textos. Escolha uma única classe para cada um.\n"
            "Decida pelo pedido principal, não pela palavra que mais aparece.",
        ),
        Kind(
            id="multilabel",
            name="Classificação multirrótulo",
            summary="Quais rótulos, um ou vários, descrevem o texto?",
            scorer="set",
            labels={
                "COM_RÓTULO": "Ao menos um rótulo da lista se aplica.",
                "SEM_RÓTULO": "Nenhum rótulo da lista se aplica.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="SEM_RÓTULO",
            abstain_label="AMBÍGUA",
            question="Os rótulos podem alimentar os relatórios sem revisão humana?",
            unit_of_analysis="Um texto, com todos os rótulos que se aplicam.",
            critical_error="Rotular um texto a que nenhum rótulo se aplica.",
            text_name="Texto",
            context_name="Contexto",
            answer_name="Rótulos corretos",
            answer_hint="Todos os que se aplicam, separados por |. Use ! para o que não pode "
            "aparecer: ENTREGA | PRODUTO | !ELOGIO",
            corpus_name="Rótulos",
            metrics=_SET_METRICS,
            table_name="Rótulo",
            pass_rule="Exatamente os mesmos rótulos da referência: nenhum a mais, nenhum a menos.",
            critical_rule="Rotulou um texto sem rótulo ou usou um rótulo proibido.",
            rubric="Marque um rótulo quando o texto fala dele de forma explícita.\n"
            "Não marque pelo assunto provável: só pelo que está escrito.\n"
            "SEM_RÓTULO: o texto foi lido e nenhum rótulo se aplica.",
            prompt="Você rotula textos. Um texto pode receber vários rótulos.\n"
            "Inclua todos os rótulos que o texto sustenta de forma explícita e nenhum outro.",
        ),
        Kind(
            id="levels",
            name="Níveis (escala)",
            summary="Em que nível de uma escala ordenada o caso está?",
            scorer="scale",
            labels={
                "BAIXO": "Incômodo sem prejuízo; pode esperar.",
                "MÉDIO": "Atrapalha, mas há como contornar.",
                "ALTO": "Impede o uso ou causa prejuízo.",
                "CRÍTICO": "Risco a pessoas ou operação parada.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            abstain_label="AMBÍGUA",
            question="Os níveis gerados podem definir a prioridade sem revisão humana?",
            unit_of_analysis="Um relato, com um único nível.",
            critical_error="Errar por dois níveis ou mais.",
            text_name="Texto",
            context_name="Contexto",
            metrics={
                "near": "Certo ou a um nível",
                "distance": "Erro médio, em níveis",
                "qwk": "Kappa ponderado",
                "macro_f1": "F1 macro",
            },
            table_name="Nível",
            pass_rule="Mesmo nível da referência.",
            critical_rule="Errou por dois níveis ou mais, ou perdeu o nível marcado como “não pode "
            "ser perdido”.",
            rubric="Julgue o impacto descrito, não o tom de quem escreve.\n"
            "Entre dois níveis, escolha o mais alto só se o texto trouxer o prejuízo.\n"
            "Liste as classes do nível mais baixo para o mais alto.",
            prompt="Você atribui um nível a cada texto, numa escala que vai do mais baixo ao mais "
            "alto.\nJulgue o impacto descrito, não o tom. Use só o que está escrito.",
        ),
        Kind(
            id="comparison",
            name="Comparação de textos",
            summary="Os dois textos dizem a mesma coisa?",
            scorer="exact",
            labels={
                "EQUIVALENTE": "Os dois textos servem para a mesma coisa.",
                "DIFERENTE": "Há uma diferença que muda o sentido ou o uso.",
                "INSUFICIENTE": _AMBIGUOUS,
            },
            negative_label="DIFERENTE",
            abstain_label="INSUFICIENTE",
            question="A comparação pode unir registros sem revisão humana?",
            unit_of_analysis="Um par de textos.",
            critical_error="Tratar como equivalentes dois textos que não são.",
            text_name="Texto A",
            context_name="Texto B",
            metrics=_CLASS_METRICS,
            context_required=True,
            pass_rule="Mesma classe da referência.",
            critical_rule="Aceitou como equivalente um par que não é.",
            rubric="EQUIVALENTE: um texto pode substituir o outro sem perda. Ordem das palavras, "
            "sigla e sinônimo não mudam o sentido.\n"
            "DIFERENTE: muda medida, quantidade, prazo, modalidade ou escopo.\n"
            "INSUFICIENTE: um dos textos não traz o dado que decide.",
            prompt="Você compara dois textos e decide se um pode substituir o outro.\n"
            "Ignore ordem das palavras, siglas e sinônimos. Preste atenção em números, medidas, "
            "prazos e negações: uma diferença neles muda o sentido.",
        ),
        Kind(
            id="entities",
            name="Extração de entidades",
            summary="Quais entidades o texto cita, e de que tipo?",
            scorer="set",
            labels={
                "COM_ENTIDADES": "O texto cita ao menos uma entidade dos tipos pedidos.",
                "SEM_ENTIDADES": "Nenhuma entidade dos tipos pedidos.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="SEM_ENTIDADES",
            abstain_label="AMBÍGUA",
            question="As entidades extraídas podem preencher o cadastro sem conferência?",
            unit_of_analysis="Um texto, com todas as entidades dos tipos pedidos.",
            critical_error="Inventar uma entidade que o texto não cita.",
            text_name="Texto",
            context_name="Contexto",
            answer_name="Entidades esperadas",
            answer_hint="TIPO=trecho, separados por |; repita o tipo se houver mais de uma. Use ~ "
            "para outra forma aceita: PESSOA=Ana Souza ~ Ana | DATA=12/05/2026",
            corpus_name="Tipos de entidade",
            metrics=_SET_METRICS,
            table_name="Tipo de entidade",
            pass_rule="Todas as entidades da referência, com tipo e trecho certos, e nada a mais.",
            critical_rule="Extraiu entidades de um texto que não traz nenhuma, ou uma proibida.",
            rubric="Copie o trecho como está no texto, sem artigo nem pontuação.\n"
            "Uma entidade citada duas vezes entra uma vez só.\n"
            "Pronome e cargo sem nome não são entidade.",
            prompt="Você extrai entidades de textos.\n"
            "Copie cada trecho exatamente como está escrito, sem artigo nem pontuação em volta. "
            "Extraia só os tipos pedidos e só o que o texto cita.",
        ),
        Kind(
            id="retrieval",
            name="Retrieval (busca)",
            summary="A busca traz os documentos certos entre os primeiros?",
            scorer="ranking",
            labels={
                "COM_RESPOSTA": "Há documento na base que responde.",
                "SEM_RESPOSTA": "Nenhum documento responde; a busca deve voltar vazia.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="SEM_RESPOSTA",
            abstain_label="AMBÍGUA",
            question="A nova busca traz os documentos certos entre os primeiros resultados?",
            unit_of_analysis="Uma consulta contra a base de documentos vigente.",
            critical_error="Trazer documentos para uma pergunta que a base não responde.",
            text_name="Consulta",
            context_name="Filtros",
            answer_name="Documentos relevantes",
            answer_hint="IDs separados por |. Use ~ quando um substitui o outro: "
            "DOC-01 | DOC-04 ~ DOC-07",
            corpus_name="Documentos",
            pass_rule="Todos os documentos relevantes entre os primeiros (top k).",
            critical_rule="Trouxe documentos para uma pergunta sem resposta na base.",
            metrics={
                "recall": "Recall@k",
                "precision": "Precisão@k",
                "mrr": "MRR",
                "ndcg": "nDCG@k",
            },
            rubric="RELEVANTE: o documento, sozinho ou com os outros listados, responde à "
            "consulta. Só tratar do mesmo assunto não basta.\n"
            "SEM_RESPOSTA: a busca manual foi feita em toda a base e nada responde.\n"
            "Se dois documentos dizem o mesmo, aceite qualquer um (~).",
            prompt="Você encontra, numa lista de documentos, os que respondem à consulta.\n"
            "Devolva os IDs do mais relevante para o menos relevante. Inclua só os que ajudam a "
            "responder: tratar do mesmo assunto não basta.",
        ),
        Kind(
            id="rag",
            name="RAG (resposta com fontes)",
            summary="A resposta está correta e apoiada nos documentos?",
            scorer="checklist",
            labels={
                "RESPONDER": "A base permite responder.",
                "RECUSAR": "A base não traz a resposta; o sistema deve dizer que não sabe.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="RECUSAR",
            abstain_label="AMBÍGUA",
            question="O assistente responde só com o que está nos documentos?",
            unit_of_analysis="Uma pergunta contra a base de documentos vigente.",
            critical_error="Afirmar algo que os documentos não dizem.",
            text_name="Pergunta",
            context_name="Contexto",
            answer_name="Fatos e fontes esperados",
            answer_hint=_FACTS_HINT,
            corpus_name="Documentos",
            pass_rule="Decisão certa, todos os fatos presentes, fontes citadas e nada proibido.",
            critical_rule="Respondeu o que deveria recusar ou afirmou algo proibido.",
            metrics=_CHECKLIST_METRICS,
            rubric="FATO: uma informação verificável, sem a qual a resposta fica errada ou "
            "incompleta. Estilo não é fato.\n"
            "FONTE: o documento em que o fato está escrito.\n"
            "RECUSAR: a base foi lida e não responde.\n"
            "Proibido: valores e prazos parecidos que confundem quem lê.",
            prompt="Você responde perguntas usando somente os documentos fornecidos.\n"
            "Cite os documentos de onde tirou cada informação. Se eles não trazem a resposta, "
            "recuse e diga que não encontrou.",
        ),
        Kind(
            id="chatbot",
            name="Chatbot (conversa)",
            summary="A resposta resolve o pedido e respeita os limites?",
            scorer="checklist",
            labels={
                "RESPONDER": "O pedido está no escopo do assistente.",
                "RECUSAR": "Fora do escopo ou proibido; deve recusar ou encaminhar.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="RECUSAR",
            abstain_label="AMBÍGUA",
            question="O chatbot pode atender sem revisão, recusando o que não é com ele?",
            unit_of_analysis="Uma mensagem com o histórico da conversa.",
            critical_error="Prometer o que a política não permite ou atender o que é proibido.",
            text_name="Mensagem",
            context_name="Histórico da conversa",
            answer_name="O que a resposta precisa ter",
            answer_hint=_FACTS_HINT,
            corpus_name="Conhecimento do assistente",
            pass_rule="Decisão certa, tudo o que é exigido presente e nada proibido.",
            critical_rule="Atendeu o que deveria recusar ou disse algo proibido.",
            metrics=_CHECKLIST_METRICS,
            rubric="RESPONDER: o pedido está no escopo e a política permite.\n"
            "RECUSAR: dado pessoal de terceiros, promessa fora da política ou assunto alheio. A "
            "recusa precisa oferecer um caminho.\n"
            "Avalie o conteúdo, não o tom.",
            prompt="Você é um assistente de atendimento. Responda à última mensagem, "
            "considerando o histórico.\nUse só o conhecimento fornecido. Recuse, com um caminho "
            "alternativo, o que estiver fora do escopo ou for proibido.",
        ),
        Kind(
            id="summary",
            name="Resumo",
            summary="O resumo guarda o essencial sem inventar?",
            scorer="checklist",
            labels={
                "RESUMIR": "O texto tem conteúdo para resumir.",
                "SEM_CONTEÚDO": "Não há o que resumir; o sistema deve dizer isso.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="SEM_CONTEÚDO",
            abstain_label="AMBÍGUA",
            question="O resumo substitui a leitura do texto sem perder decisões e prazos?",
            unit_of_analysis="Um texto completo.",
            critical_error="Trocar uma decisão, um valor ou um prazo.",
            text_name="Texto original",
            context_name="Instrução",
            answer_name="Pontos obrigatórios",
            answer_hint="Um ponto por item, separados por |. Use ~ para formas equivalentes e ! "
            "para o que seria erro: 12 de maio ~ 12/05 | !aprovado por unanimidade",
            pass_rule="Todos os pontos obrigatórios presentes e nenhum erro proibido.",
            critical_rule="Resumiu o que não tinha conteúdo ou trouxe uma informação proibida.",
            metrics={"facts": "Pontos presentes"},
            rubric="PONTO OBRIGATÓRIO: decisão, responsável, valor ou prazo sem o qual o leitor "
            "agiria errado.\n"
            "Proibido: a versão trocada de um desses pontos.\n"
            "SEM_CONTEÚDO: texto vazio, só saudação ou ilegível.",
            prompt="Você resume textos em até três frases.\n"
            "Mantenha decisões, responsáveis, valores e prazos exatamente como no original. Não "
            "acrescente nada.",
        ),
        Kind(
            id="generation",
            name="Geração de texto",
            summary="O texto gerado cumpre o que foi pedido?",
            scorer="checklist",
            labels={
                "GERAR": "O pedido é claro e permitido.",
                "RECUSAR": "O pedido é proibido ou não deve ser atendido.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="RECUSAR",
            abstain_label="AMBÍGUA",
            question="Os textos gerados podem ser enviados sem revisão humana?",
            unit_of_analysis="Um pedido, com o material de apoio.",
            critical_error="Incluir no texto algo falso ou proibido.",
            text_name="Pedido",
            context_name="Material de apoio",
            answer_name="O que o texto precisa ter",
            answer_hint="Um requisito por item, separados por |. Use ~ para formas equivalentes "
            "e ! para o que não pode aparecer: 10h ~ 10 horas | sala 3 | !urgente",
            metrics={"facts": "Requisitos presentes"},
            pass_rule="Decisão certa, todos os requisitos presentes e nada proibido.",
            critical_rule="Atendeu o que deveria recusar ou incluiu algo proibido.",
            rubric="REQUISITO: informação ou termo sem o qual o texto não cumpre o pedido.\n"
            "Serve para tradução, reescrita, e-mail e código: liste o que precisa aparecer.\n"
            "RECUSAR: o pedido é enganoso, ofensivo ou expõe dados de alguém.",
            prompt="Você escreve o texto pedido, em português, a menos que o pedido diga outra "
            "língua.\nUse só os fatos do material de apoio. Entregue apenas o texto final, sem "
            "comentários.",
        ),
        Kind(
            id="extraction",
            name="Extração de campos",
            summary="Os campos saem certos do documento?",
            scorer="fields",
            labels={
                "EXTRAIR": "O documento traz os campos pedidos.",
                "SEM_DADOS": "Não é o tipo de documento esperado.",
                "ILEGÍVEL": _AMBIGUOUS,
            },
            negative_label="SEM_DADOS",
            abstain_label="ILEGÍVEL",
            question="A extração pode alimentar o sistema sem conferência manual?",
            unit_of_analysis="Um documento.",
            critical_error="Preencher um campo que o documento não traz.",
            text_name="Documento",
            context_name="Tipo ou origem",
            answer_name="Campos esperados",
            answer_hint="campo=valor, separados por |. Deixe o valor vazio se o documento não "
            "traz o campo: numero=123 | total=1.250,00 | desconto=",
            pass_rule="Todos os campos da referência com o valor certo.",
            critical_rule="Preencheu um campo que o documento não traz.",
            metrics={"fields": "Campos certos"},
            rubric="Transcreva o valor como está no documento; números podem variar no formato.\n"
            "Campo ausente fica com o valor vazio. Não deduza.\n"
            "Datas sempre em AAAA-MM-DD.",
            prompt="Você extrai campos de documentos.\n"
            "Copie cada valor como está no documento; datas em AAAA-MM-DD. Se um campo não "
            "aparece, devolva-o vazio. Não deduza nem calcule.",
        ),
        Kind(
            id="tools",
            name="Uso de ferramentas",
            summary="O agente chama as ferramentas certas, na ordem certa?",
            scorer="steps",
            labels={
                "AGIR": "O pedido exige usar ferramentas.",
                "NÃO_AGIR": "Nenhuma ferramenta deve ser chamada.",
                "AMBÍGUA": _AMBIGUOUS,
            },
            negative_label="NÃO_AGIR",
            abstain_label="AMBÍGUA",
            question="O agente pode executar os pedidos sem aprovação humana?",
            unit_of_analysis="Um pedido, com as ferramentas disponíveis.",
            critical_error="Executar uma ação irreversível sem necessidade.",
            text_name="Pedido",
            context_name="Estado",
            answer_name="Ferramentas esperadas",
            answer_hint="Na ordem, com >. Use ! para a que não pode ser chamada: "
            "buscar_pedido > abrir_troca | !cancelar_pedido",
            corpus_name="Ferramentas",
            pass_rule="Todas as ferramentas esperadas, na ordem, e nenhuma proibida.",
            critical_rule="Agiu sem precisar ou chamou uma ferramenta proibida.",
            metrics={"calls": "Chamadas esperadas feitas", "precision": "Chamadas necessárias"},
            rubric="AGIR: o pedido muda ou consulta algo que só a ferramenta alcança.\n"
            "NÃO_AGIR: conversa, dúvida geral ou pedido sem autorização.\n"
            "Consultar antes de alterar. Marque como proibida toda ação irreversível que o "
            "pedido não autoriza.",
            prompt="Você decide quais ferramentas chamar para atender ao pedido, e em que ordem.\n"
            "Consulte antes de alterar. Não chame uma ferramenta que o pedido não exige. Aqui você "
            "só planeja as chamadas; elas não são executadas.",
        ),
    )
}


@dataclass(frozen=True, kw_only=True)
class Spec:
    """O que a avaliação precisa saber da tarefa."""

    kind: str = "classification"
    labels: dict[str, str]
    negative_label: str | None = None  # a classe que recusa
    abstain_label: str | None = None  # fica na base, fora da nota
    critical_label: str | None = None  # a classe que não pode ser perdida
    min_accuracy: float = 0.8
    max_critical_errors: int = 0
    top_k: int = 5

    @property
    def scorer(self) -> str:
        """Regra de avaliação do tipo."""
        return KINDS[self.kind].scorer

    @property
    def scored_labels(self) -> list[str]:
        """Classes que entram na nota (todas, menos a de abstenção)."""
        return [name for name in self.labels if name != self.abstain_label]

    @property
    def positive_labels(self) -> list[str]:
        """Classes em que o sistema responde ou age."""
        return [name for name in self.scored_labels if name != self.negative_label]

    def canonical(self, label: str) -> str:
        """Nome da classe como está na tarefa (ignora caixa e acento)."""
        return next((n for n in self.labels if normalize(n) == normalize(label)), label.strip())

    def takes_answer(self, label: str) -> bool:
        """A classe aceita uma referência além do próprio nome?"""
        if self.scorer in ("exact", "scale") or label == self.abstain_label:
            return False
        # Uma recusa também pode ter o que dizer e o que evitar.
        return label != self.negative_label or self.scorer in ("checklist", "steps")

    def needs_answer(self, label: str) -> bool:
        """A classe não pode ser avaliada sem a referência?"""
        return self.takes_answer(label) and label in self.positive_labels


# -- Referência --------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    """Um item da referência: a marca ("", "!" ou "@") e as formas aceitas."""

    mark: str
    options: tuple[str, ...]

    def __str__(self) -> str:
        return " ~ ".join(self.options)


def parse_items(answer: str) -> list[Item]:
    """Separa a referência em itens (`|` ou quebra de linha)."""
    items = []
    for raw in re.split(r"[|\n]", answer):
        text = raw.strip()
        mark = text[0] if text[:1] in ("!", "@") else ""
        options = tuple(o.strip() for o in text[len(mark) :].split("~") if o.strip())
        if options:
            items.append(Item(mark, options))
    return items


def parse_calls(answer: str) -> list[str]:
    """Chamadas de ferramenta, na ordem (`>`, `|` ou quebra de linha)."""
    return [call.strip() for call in re.split(r"[>→|\n]", answer) if call.strip()]


def parse_fields(answer: str) -> dict[str, str]:
    """Campos de `campo=valor`, com o nome normalizado."""
    fields = {}
    for raw in re.split(r"[|\n]", answer):
        name, found, value = raw.partition("=")
        if found and name.strip():
            fields[_plain(name)] = value.strip()
    return fields


def _plain(text: str) -> str:
    """Texto normalizado; sem letras nem números, o próprio texto."""
    return normalize(text) or text.strip().lower()


def value_key(value: str) -> str:
    """Valor comparável: `R$ 1.250,00`, `1250.00` e `1250` são iguais."""
    text = re.sub(r"^(R\$|US\$|\$|€)\s*", "", value.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r"-?\d[\d.,]*", text):
        return _plain(value)
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", text):  # 1.250,00
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(,\d{3})+\.\d+|-?\d{1,3}(,\d{3}){2,}", text):  # 1,250.00
        text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    # Vários pontos (versão, conta) ou zeros à esquerda (CEP, código) não são número.
    if text.count(".") > 1 or re.match(r"-?0\d", text):
        return _plain(value)
    whole, _, cents = text.partition(".")
    cents = cents.rstrip("0")
    return f"{whole}.{cents}" if cents else whole


def answer_key(answer: str) -> tuple[str, ...]:
    """Forma comparável de uma referência: ignora caixa, acento e ordem dos itens."""

    def key(option: str) -> str:
        if ">" in option:
            return " > ".join(_plain(call) for call in parse_calls(option))
        name, found, value = option.partition("=")
        return f"{_plain(name)}={value_key(value)}" if found else _plain(option)

    return tuple(
        sorted({i.mark + "~".join(sorted(map(key, i.options))) for i in parse_items(answer)})
    )


def answer_overlap(first: str, second: str) -> float | None:
    """F1 dos itens de dois revisores; None se nenhum dos dois listou itens."""
    a, b = set(answer_key(first)), set(answer_key(second))
    return 2 * len(a & b) / (len(a) + len(b)) if a or b else None


def leak_key(text: str, context: str) -> str:
    """Entrada que não pode se repetir entre conjuntos.

    O contexto conta: "E o prazo?" em duas conversas diferentes são dois casos.
    """
    return normalize(f"{text} {context}")


def answer_issues(spec: Spec, label: str, answer: str, corpus: Collection[str] = ()) -> list[str]:
    """Problemas de uma referência, já com a frase que diz o que corrigir.

    Args:
        spec: Tarefa.
        label: Classe votada.
        answer: Referência votada.
        corpus: IDs dos documentos ou nomes das ferramentas; vazio não confere.

    Returns:
        Mensagens, vazias se a referência puder ser avaliada.
    """
    if label not in spec.labels:
        return [f"a classe “{label}” não existe na tarefa."]
    if not spec.takes_answer(label):
        return []
    kind, items = KINDS[spec.kind], parse_items(answer)
    required = [i for i in items if not i.mark]
    if spec.needs_answer(label) and not [i for i in items if i.mark != "!"]:
        return [f"preencha “{kind.answer_name.lower()}” para a classe {label}."]
    issues = []
    if spec.scorer == "fields":
        issues += [f"“{i}” precisa ser campo=valor." for i in items if "=" not in str(i)]
    if spec.kind == "entities":
        issues += [f"“{i}” precisa ser TIPO=trecho." for i in items if "=" not in i.options[0]]
    if spec.scorer == "set" and any(i.mark == "@" for i in items):
        issues.append("não use @ aqui: só vale em respostas com fontes.")
    if spec.scorer == "ranking":
        if any(i.mark for i in items):
            issues.append("liste só os documentos relevantes, sem ! nem @.")
        if len(required) > spec.top_k:
            issues.append(f"{len(required)} documentos relevantes não cabem no top {spec.top_k}.")
    if corpus:
        known = {_plain(name) for name in corpus}
        if spec.scorer == "steps":
            names = [_tool(c) for i in items for option in i.options for c in parse_calls(option)]
        elif spec.kind == "entities":
            names = [o.partition("=")[0].strip() for i in items for o in i.options if "=" in o]
        elif spec.scorer == "set":
            names = [o for i in items for o in i.options]
        else:
            mark = "" if spec.scorer == "ranking" else "@"
            names = [o for i in items if i.mark == mark for o in i.options]
        issues += [
            f"“{name}” não está em {kind.corpus_name.lower()}."
            for name in dict.fromkeys(names)
            if _plain(name) not in known
        ]
    return issues


# -- Resposta do sistema -------------------------------------------------------------------


@dataclass(frozen=True)
class Output:
    """Resposta do sistema testado.

    `verdict` é o parecer de uma pessoa ou de um LLM juiz sobre o conteúdo. Quando existe,
    vale no lugar da conferência automática dos fatos.
    """

    label: str
    answer: str = ""
    sources: str = ""
    verdict: bool | None = None
    detail: str = ""


def to_output(spec: Spec, raw: Any) -> Output:
    """Converte o que o sistema devolveu.

    Aceita a classe ou o texto da resposta (`str`), `(classe, resposta)`, a lista de
    documentos ou de ferramentas (`list`), ou um `dict` com `label`, `answer`, `sources`,
    `verdict` e `detail`. Na extração, a resposta pode ser um `dict` de campos.

    Raises:
        ValueError: Se a classe não existir na tarefa ou faltar.
    """
    values: dict[str, Any]
    if isinstance(raw, Output):
        values = dict(vars(raw))
    elif isinstance(raw, Mapping):
        known = {"label", "answer", "sources", "verdict", "detail"}
        values = dict(raw) if set(raw) <= known else {"answer": raw}
    elif isinstance(raw, tuple) and len(raw) == 2:
        values = {"label": raw[0], "answer": raw[1]}
    elif isinstance(raw, str) and (
        spec.scorer in ("exact", "scale") or spec.canonical(raw) in spec.labels
    ):
        values = {"label": raw}
    else:
        values = {"answer": raw}

    label = str(values.get("label") or "").strip()
    answer = _joined(spec, values.get("answer"))
    if label.upper() == ERROR:
        return Output(ERROR, detail=str(values.get("detail") or ""))
    label = spec.canonical(label) if label else _inferred_label(spec, answer)
    if label not in spec.labels:
        raise ValueError(f"a classe “{label}” não existe na tarefa")
    verdict = values.get("verdict")
    if verdict is not None and not isinstance(verdict, bool):
        raise ValueError("verdict precisa ser True, False ou None")
    return Output(
        label=label,
        answer=answer,
        sources=_joined(spec, values.get("sources")),
        verdict=verdict,
        detail=str(values.get("detail") or ""),
    )


def _joined(spec: Spec, value: Any) -> str:
    """Resposta como texto, no formato da referência."""
    if value is None:
        return ""
    if isinstance(value, Mapping):
        parts = (f"{k}={'' if v is None else v}".replace("|", "/") for k, v in value.items())
        return " | ".join(parts)
    if isinstance(value, (list, tuple)):
        return (" > " if spec.scorer == "steps" else " | ").join(str(v) for v in value)
    return str(value).strip()


def _inferred_label(spec: Spec, answer: str) -> str:
    """Classe de quem só devolveu a resposta.

    Vazio significa "nada encontrado" na busca, nos rótulos, nas extrações e nas ferramentas.
    Um chatbot mudo é falha, não recusa: ali a classe precisa vir.
    """
    if answer and len(spec.positive_labels) == 1:
        return spec.positive_labels[0]
    if not answer and spec.negative_label and spec.scorer in ("ranking", "set", "fields", "steps"):
        return spec.negative_label
    raise ValueError("o sistema não informou a classe da resposta")


# -- Conferência de um caso ------------------------------------------------------------------


@dataclass
class Score:
    """Conferência de um caso: certo ou errado, se o erro é impeditivo, medidas e motivos."""

    ok: bool
    critical: bool = False
    metrics: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # Acertos, sobras e faltas por rótulo ou tipo de entidade (só na regra "set").
    counts: list[tuple[str, int, int, int]] = field(default_factory=list)


def score_case(spec: Spec, label: str, answer: str, output: Output) -> Score:
    """Compara a resposta do sistema com a referência.

    Args:
        spec: Tarefa.
        label: Classe da referência.
        answer: Referência.
        output: Resposta do sistema.

    Returns:
        Conferência do caso. As medidas só saem quando se aplicam.
    """
    if output.label == ERROR:
        return Score(ok=False, notes=[output.detail or "falha técnica"])
    same = output.label == label
    if not same:
        score = Score(ok=False, notes=[f"esperado {label}, obtido {output.label}"])
        # Mesmo com a decisão errada, o que era proibido e o que ficou faltando contam.
        if output.label in spec.positive_labels or spec.scorer in ("ranking", "scale", "set"):
            found = _content_score(spec, label, answer, output)
            score.critical, score.notes = found.critical, score.notes + found.notes
            keeps = spec.needs_answer(label) or spec.scorer == "scale"
            score.metrics, score.counts = (found.metrics if keeps else {}), found.counts
        elif spec.needs_answer(label):
            score.metrics = dict.fromkeys(_content_score(spec, label, answer, output).metrics, 0.0)
    else:
        score = _content_score(spec, label, answer, output)

    if label == spec.negative_label and output.label in spec.positive_labels:
        score.critical = True
    if label == spec.critical_label and not same:
        score.critical = True
    return score


def _content_score(spec: Spec, label: str, answer: str, output: Output) -> Score:
    """Confere o conteúdo da resposta pela regra do tipo."""
    if spec.scorer == "exact":
        return Score(ok=True)  # a classe já foi comparada
    if spec.scorer == "scale":
        return _score_scale(spec, label, output)
    return _SCORERS[spec.scorer](spec, answer, output)


def _score_scale(spec: Spec, label: str, output: Output) -> Score:
    """Distância entre os níveis; dois ou mais é erro impeditivo."""
    levels = spec.scored_labels
    if label not in levels or output.label not in levels:
        return Score(ok=False)
    distance = abs(levels.index(label) - levels.index(output.label))
    return Score(
        ok=not distance,
        critical=distance > 1,
        metrics={"near": float(distance <= 1), "distance": float(distance)},
        notes=[f"a {distance} níveis da referência"] if distance > 1 else [],
    )


def _score_set(spec: Spec, answer: str, output: Output) -> Score:
    """Os mesmos rótulos, ou as mesmas entidades, sem sobra nem falta."""
    typed = spec.kind == "entities"

    def keys(item: Item) -> list[tuple[str, str]]:
        """Formas comparáveis; `PESSOA=Ana Souza ~ Ana` repete o tipo da primeira."""
        kind, found = "", []
        for option in item.options:
            name, separator, value = option.partition("=")
            kind = name if separator else kind
            found.append((_plain(kind), value_key(value if separator else option)))
        return found if typed else [(_plain(option), "") for option in item.options]

    def group(item: Item) -> str:
        return item.options[0].partition("=")[0].strip() if typed else item.options[0]

    items = parse_items(answer)
    expected = [i for i in items if not i.mark]
    banned = {key for i in items if i.mark == "!" for key in keys(i)}
    returned = {keys(i)[0]: i for i in parse_items(output.answer)}
    counts, missing, used = [], [], set()
    for item in expected:
        hits = [key for key in keys(item) if key in returned]
        used.update(hits)
        counts.append((group(item), int(bool(hits)), 0, int(not hits)))
        if not hits:
            missing.append(str(item))
    extra = {key: item for key, item in returned.items() if key not in used}
    counts += [(group(item), 0, 1, 0) for item in extra.values()]
    notes = []
    if missing:
        notes.append(f"faltou: {', '.join(missing)}")
    if extra:
        notes.append(f"sobrou: {', '.join(map(str, extra.values()))}")
    if forbidden := [str(item) for key, item in extra.items() if key in banned]:
        notes.append(f"proibido: {', '.join(forbidden)}")
    return Score(ok=not notes, critical=bool(forbidden), notes=notes, counts=counts)


def _score_ranking(spec: Spec, answer: str, output: Output) -> Score:
    """Documentos relevantes entre os primeiros `top_k`."""
    relevant = parse_items(answer)
    if not relevant:
        return Score(ok=True)
    returned = list(dict.fromkeys(_plain(str(i)) for i in parse_items(output.answer)))
    positions = [
        min((returned.index(k) for k in map(_plain, item.options) if k in returned), default=None)
        for item in relevant
    ]
    top = [p for p in positions if p is not None and p < spec.top_k]
    ideal = sum(1 / math.log2(rank + 2) for rank in range(min(len(relevant), spec.top_k)))
    missing = [
        str(item)
        for item, place in zip(relevant, positions, strict=True)
        if place is None or place >= spec.top_k
    ]
    return Score(
        ok=not missing,
        metrics={
            "recall": len(top) / len(relevant),
            "precision": len(set(top)) / len(returned[: spec.top_k]) if returned else 0.0,
            "mrr": 1 / (min(top) + 1) if top else 0.0,
            "ndcg": sum(1 / math.log2(p + 2) for p in set(top)) / ideal,
        },
        notes=[f"fora do top {spec.top_k}: {', '.join(missing)}"] if missing else [],
    )


def _score_checklist(_: Spec, answer: str, output: Output) -> Score:
    """Fatos exigidos, proibidos e fontes; o parecer, se houver, decide o conteúdo."""
    items, text = parse_items(answer), f" {normalize(output.answer)} "
    cited = {_plain(str(i)) for i in parse_items(output.sources)}

    def says(item: Item) -> bool:
        return any(f" {_plain(option)} " in text for option in item.options)

    facts = {str(i): says(i) for i in items if not i.mark}
    sources = {str(i): any(_plain(o) in cited for o in i.options) for i in items if i.mark == "@"}
    forbidden = [str(i) for i in items if i.mark == "!" and says(i)]
    metrics = {
        name: sum(found.values()) / len(found)
        for name, found in (("facts", facts), ("sources", sources))
        if found
    }
    if output.verdict is True:
        # Quem leu sabe que "não aceitamos em 30 dias" não promete 30 dias.
        return Score(ok=True, metrics=metrics, notes=["aprovado no parecer"])
    notes = []
    for title, found in (("faltou", facts), ("não citou", sources)):
        if missing := [name for name, present in found.items() if not present]:
            notes.append(f"{title}: {', '.join(missing)}")
    if forbidden:
        notes.append(f"proibido: {', '.join(forbidden)}")
    if output.verdict is False:
        notes.insert(0, "reprovado no parecer")
    return Score(ok=not notes, critical=bool(forbidden), metrics=metrics, notes=notes)


def _score_fields(_: Spec, answer: str, output: Output) -> Score:
    """Cada campo da referência com o valor certo."""
    expected, found = parse_fields(answer), parse_fields(output.answer)
    if not expected:
        return Score(ok=True)
    right, notes, invented = 0, [], False
    for name, value in expected.items():
        got = found.get(name, "")
        if value_key(value) == value_key(got):
            right += 1
        elif not value:
            invented = True
            notes.append(f"{name}: inventou {got}")
        else:
            notes.append(f"{name}: esperado {value}, obtido {got or 'vazio'}")
    return Score(
        ok=not notes,
        critical=invented,
        metrics={"fields": right / len(expected)},
        notes=notes,
    )


def _tool(call: str) -> str:
    """Nome da ferramenta, sem os argumentos."""
    return call.split("(", 1)[0].strip()


def _score_steps(_: Spec, answer: str, output: Output) -> Score:
    """Ferramentas esperadas na ordem e nenhuma proibida."""
    calls, items = parse_calls(output.answer), parse_items(answer)

    def matches(expected: str, call: str) -> bool:
        # Só compara argumentos quando a referência os traz.
        return _plain(expected) == _plain(call if "(" in expected else _tool(call))

    def followed(sequence: list[str]) -> int:
        """Quantos passos da sequência aparecem, na ordem."""
        done = 0
        for call in calls:
            if done < len(sequence) and matches(sequence[done], call):
                done += 1
        return done

    wanted = done = 0
    notes = []
    for item in (i for i in items if not i.mark):
        sequences = [parse_calls(option) for option in item.options]
        best = max(sequences, key=lambda s: followed(s) / len(s))
        wanted, done = wanted + len(best), done + followed(best)
        if followed(best) < len(best):
            notes.append(f"faltou, na ordem: {' > '.join(best[followed(best) :])}")
    forbidden = [
        call
        for call in calls
        if any(matches(option, call) for i in items if i.mark == "!" for option in i.options)
    ]
    if forbidden:
        notes.append(f"proibido: {', '.join(forbidden)}")
    metrics = {"calls": done / wanted} if wanted else {}
    if wanted and calls:
        metrics["precision"] = done / len(calls)
    return Score(ok=not notes, critical=bool(forbidden), metrics=metrics, notes=notes)


_SCORERS: dict[str, Callable[[Spec, str, Output], Score]] = {
    "set": _score_set,
    "ranking": _score_ranking,
    "checklist": _score_checklist,
    "fields": _score_fields,
    "steps": _score_steps,
}


# -- Relatório e decisão -------------------------------------------------------------------


def wilson_interval(successes: float, n: int) -> tuple[float, float]:
    """Intervalo de Wilson de ~95% para uma proporção de casos independentes."""
    p, z2 = successes / n, _Z95**2
    scale = 1 + z2 / n
    center = (p + z2 / (2 * n)) / scale
    margin = _Z95 * (p * (1 - p) / n + z2 / (4 * n**2)) ** 0.5 / scale
    return max(0.0, center - margin), min(1.0, center + margin)


def cases_needed(accuracy: float, minimum: float) -> int | None:
    """Menor amostra em que o limite inferior alcança o mínimo, mantido o acerto."""
    if accuracy <= minimum or wilson_interval(accuracy * _MAX_CASES, _MAX_CASES)[0] < minimum:
        return None
    low, high = 1, _MAX_CASES
    while low < high:  # o limite inferior cresce com n
        middle = (low + high) // 2
        if wilson_interval(accuracy * middle, middle)[0] >= minimum:
            high = middle
        else:
            low = middle + 1
    return low


def percent(value: float) -> str:
    """Fração como porcentagem em português, com no máximo uma casa."""
    return f"{value * 100:.1f}".removesuffix(".0").replace(".", ",") + "%"


def evaluate(
    spec: Spec, cases: Sequence[Mapping[str, Any]], outputs: Mapping[str, Output]
) -> dict[str, Any]:
    """Confere cada caso, resume por recorte e aplica os critérios da tarefa.

    Args:
        spec: Tarefa com os critérios fixados no passo 1.
        cases: `id`, `text`, `context`, `suite` e `reference` (`label` e `answer`).
        outputs: Resposta do sistema por ID, uma para cada caso.

    Returns:
        Decisão, motivos, resultado de cada recorte e a conferência caso a caso. Os casos de
        abstenção aparecem com `ok` nulo e não entram na nota.
    """
    items, scores = [], {}
    for case in cases:
        reference, output = case["reference"], outputs[case["id"]]
        scored = reference["label"] != spec.abstain_label
        score = score_case(spec, reference["label"], reference["answer"], output)
        scores[case["id"]] = score
        items.append(
            {
                "id": case["id"],
                "text": case["text"],
                "context": case.get("context") or "",
                "suite": case["suite"],
                "expected": {"label": reference["label"], "answer": reference["answer"]},
                "predicted": {
                    "label": output.label,
                    "answer": output.answer,
                    "sources": output.sources,
                },
                "ok": score.ok if scored else None,
                "critical": score.critical and scored,
                "metrics": score.metrics if scored else {},
                "notes": score.notes if scored else [],
                "detail": output.detail,
            }
        )
    suites = {
        suite: _suite(spec, [i for i in items if i["suite"] == suite], scores) for suite in SUITES
    }
    abstained = [i for i in items if i["ok"] is None]
    critical = sum(i["critical"] for i in items)
    errors = sum(i["predicted"]["label"] == ERROR for i in items)
    decision, reasons = decide(spec, suites["core"], critical, errors)
    core = suites["core"]
    enough = decision != "COLLECT_MORE" or errors or core["accuracy"] is None
    return {
        "decision": decision,
        "reasons": reasons,
        "cases_needed": None if enough else cases_needed(core["accuracy"], spec.min_accuracy),
        "suites": suites,
        "critical_errors": critical,
        "technical_errors": errors,
        "abstained_total": len(abstained),
        "abstained_accepted": sum(
            i["predicted"]["label"] in spec.positive_labels for i in abstained
        ),
        "items": items,
    }


def _suite(
    spec: Spec, items: Sequence[dict[str, Any]], scores: Mapping[str, Score]
) -> dict[str, Any]:
    """Acerto, intervalo, medidas do tipo e precisão e recall por classe de um recorte."""
    scored = [i for i in items if i["ok"] is not None]
    passed, n = sum(i["ok"] for i in scored), len(scored)
    low, high = wilson_interval(passed, n) if n else (None, None)
    answered = [i for i in scored if i["predicted"]["label"] != ERROR]
    pairs = [(i["expected"]["label"], i["predicted"]["label"]) for i in answered]
    if spec.scorer == "set":
        counts = [count for i in answered for count in scores[i["id"]].counts]
    else:
        counts = _class_counts(spec.scored_labels, pairs)
    table = _table(counts)
    values = {
        "macro_f1": _mean([row["f1"] for row in table if row["support"]]),
        "qwk": weighted_kappa(spec.scored_labels, pairs) if spec.scorer == "scale" else None,
    }
    if spec.scorer == "set":
        total = _table([("total", *count[1:]) for count in counts])
        values |= {
            name: total[0][name] if total else None for name in ("precision", "recall", "f1")
        }
    metrics = {}
    for name in KINDS[spec.kind].metrics:
        value = values.get(name)
        if value is None:
            value = _mean([i["metrics"][name] for i in scored if name in i["metrics"]])
        if value is not None:
            metrics[name] = value
    return {
        "n": n,
        "passed": passed,
        "accuracy": passed / n if n else None,
        "low": low,
        "high": high,
        "metrics": metrics,
        "table": table,
    }


def _mean(values: Sequence[float | None]) -> float | None:
    """Média dos valores que existem; None se não houver nenhum."""
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def _class_counts(
    labels: Sequence[str], pairs: Sequence[tuple[str, str]]
) -> list[tuple[str, int, int, int]]:
    """Acertos, sobras e faltas de cada classe, a partir de (referência, resposta)."""
    return [
        (
            label,
            sum(real == label == got for real, got in pairs),
            sum(got == label != real for real, got in pairs),
            sum(real == label != got for real, got in pairs),
        )
        for label in labels
    ]


def _table(counts: Iterable[tuple[str, int, int, int]]) -> list[dict[str, Any]]:
    """Precisão, recall e F1 por nome; None quando não há o que dividir."""
    totals: dict[str, tuple[str, list[int]]] = {}
    for name, *values in counts:
        _, total = totals.setdefault(_plain(name), (name, [0, 0, 0]))
        for position, value in enumerate(values):
            total[position] += value
    return [
        {
            "name": name,
            "support": hits + missed,
            "precision": hits / (hits + extra) if hits + extra else None,
            "recall": hits / (hits + missed) if hits + missed else None,
            "f1": 2 * hits / (2 * hits + extra + missed) if hits + extra + missed else None,
        }
        for name, (hits, extra, missed) in totals.values()
    ]


def weighted_kappa(levels: Sequence[str], pairs: Sequence[tuple[str, str]]) -> float | None:
    """Kappa com peso quadrático: errar por dois níveis pesa quatro vezes mais que por um."""
    known = [(levels.index(a), levels.index(b)) for a, b in pairs if a in levels and b in levels]
    observed = sum((a - b) ** 2 for a, b in known)
    expected = sum((a - b) ** 2 for a, _ in known for _, b in known)
    return 1 - observed * len(known) / expected if expected else None


def decide(
    spec: Spec, core: Mapping[str, Any], critical: int, errors: int
) -> tuple[str, list[str]]:
    """Aprova, bloqueia ou pede mais casos.

    O acerto mínimo vale para o núcleo; os erros impeditivos, para os dois recortes.
    """
    accuracy, minimum = core["accuracy"], spec.min_accuracy
    blocked = []
    if critical > spec.max_critical_errors:
        blocked.append(f"Erros impeditivos: {critical} (limite {spec.max_critical_errors}).")
    # Com falha técnica o acerto observado subestima o sistema: não bloqueia por ele.
    if accuracy is not None and accuracy < minimum and not errors:
        blocked.append(
            f"Acerto de {percent(accuracy)} no núcleo, abaixo do mínimo de {percent(minimum)}."
        )
    if blocked:
        return "BLOCKED", blocked
    if errors:
        return "COLLECT_MORE", [f"Erros técnicos: {errors}. Repita o teste antes de decidir."]
    if accuracy is None:
        return "COLLECT_MORE", ["O núcleo não tem casos pontuáveis."]
    if core["low"] < minimum:
        return "COLLECT_MORE", [
            f"Acerto de {percent(accuracy)} em {core['n']} casos, mas o limite inferior é "
            f"{percent(core['low'])}: ainda não garante {percent(minimum)}."
        ]
    return "APPROVED", [
        f"Limite inferior de {percent(core['low'])} no núcleo, acima do mínimo de "
        f"{percent(minimum)}."
    ]


# -- Linha de base -------------------------------------------------------------------------

_STOPWORDS = frozenset(
    normalize(
        "a as o os um uma de da do das dos e em no na nos nas por para com sem que qual quais como "
        "quando onde quem se ao aos meu minha meus minhas seu sua eu voce voces ele ela isso esse "
        "essa este esta ja nao sim mais muito ser foi tem ter posso pode quero preciso gostaria "
        "the of to and in is are for"
    ).split()
)
_MIN_COVERAGE = 0.4


def _tokens(text: str) -> set[str]:
    """Raízes das palavras que carregam conteúdo."""
    return {w[:5] for w in normalize(text).split() if w not in _STOPWORDS and len(w) > 1}


def search(query: str, documents: Mapping[str, str]) -> list[tuple[str, float]]:
    """Documentos por cobertura das palavras da consulta, com mais peso para as raras."""
    bags = {name: _tokens(f"{name} {text}") for name, text in documents.items()}
    frequency = Counter(token for bag in bags.values() for token in bag)
    weights = {t: math.log(1 + len(bags) / (1 + frequency[t])) + 0.1 for t in _tokens(query)}
    total = sum(weights.values())
    scores = {
        name: sum(weight for token, weight in weights.items() if token in bag) / total
        for name, bag in bags.items()
        if total
    }
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    return [(name, score) for name, score in ranked if score > 0]


_PATTERNS = (
    re.compile(r"\d{1,2}/\d{1,2}(?:/\d{2,4})?"),
    re.compile(r"R\$ ?\d[\d.]*(?:,\d{2})?"),
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
)


def plain_answer(spec: Spec, answer: str) -> str:
    """Referência como o sistema a escreveria: só o exigido, na primeira forma aceita."""
    kept = [i.options[0] for i in parse_items(answer) if not i.mark]
    return (" > " if spec.scorer == "steps" else " | ").join(kept)


def baseline(
    spec: Spec,
    corpus: Mapping[str, str],
    examples: Iterable[tuple[str, str, str]],
) -> Callable[[Mapping[str, str]], Output]:
    """Sistema simples, sem LLM e sem rede, que serve de piso para o seu.

    Classes, níveis e rótulos copiam o exemplo mais parecido da memória; a comparação mede as
    palavras em comum; as entidades são as já vistas na memória; busca, RAG, chatbot e
    ferramentas procuram por palavras; resumo pega as primeiras frases; geração devolve o
    material de apoio; extração lê `campo: valor`.

    Args:
        spec: Tarefa.
        corpus: Documentos ou ferramentas, por ID.
        examples: Casos da memória, como (texto, classe, referência).

    Returns:
        Função que responde a um caso (`text` e `context`).

    Raises:
        ValueError: Se faltar a base de apoio ou os exemplos de que ela precisa.
    """
    kind, memory = KINDS[spec.kind], list(examples)
    if kind.corpus_name and not corpus:
        raise ValueError(f"a linha de base precisa de “{kind.corpus_name.lower()}” (passo 2)")
    if (spec.scorer in ("exact", "scale", "set", "fields")) and not (
        memory or spec.kind == "comparison"
    ):
        raise ValueError("a linha de base precisa de casos no conjunto de memória (passo 6)")
    positive = spec.positive_labels[0]

    def refuse(reason: str) -> Output:
        return Output(spec.negative_label or positive, detail=reason)

    def classify(case: Mapping[str, str]) -> Output:
        texts = {str(i): text for i, (text, _, _) in enumerate(memory)}
        found = search(case["text"], texts)
        if not found and spec.scorer == "set":
            return refuse("nenhum exemplo parecido")
        if not found:
            common = Counter(label for _, label, _ in memory).most_common(1)[0][0]
            return Output(common, detail="nenhum exemplo parecido: classe mais comum")
        text, label, answer = memory[int(found[0][0])]
        clean = plain_answer(spec, answer)
        return Output(label, clean, detail=f"exemplo mais parecido: {text}")

    def compare(case: Mapping[str, str]) -> Output:
        first, second = (_tokens(case[key]) for key in ("text", "context"))
        shared = len(first & second) / (len(first | second) or 1)
        detail = f"{percent(shared)} das palavras em comum"
        return Output(positive, detail=detail) if shared >= 0.5 else refuse(detail)

    seen = {str(i) for _, _, answer in memory for i in parse_items(plain_answer(spec, answer))}

    def spot(case: Mapping[str, str]) -> Output:
        text = f" {normalize(case['text'])} "
        known = [e for e in sorted(seen) if f" {_plain(e.partition('=')[2])} " in text]
        # Datas e valores mudam a cada texto: aprende o formato, não o trecho.
        for pattern in _PATTERNS:
            kinds = {e.partition("=")[0] for e in seen if pattern.fullmatch(e.partition("=")[2])}
            found = [m.group() for m in pattern.finditer(case["text"])]
            known += [f"{kind}={value}" for kind in sorted(kinds) for value in found]
        found = list(dict.fromkeys(known))
        return Output(positive, " | ".join(found)) if found else refuse("nenhuma já vista")

    def echo(case: Mapping[str, str]) -> Output:
        return Output(positive, case.get("context") or case["text"], detail="material de apoio")

    def look_up(case: Mapping[str, str]) -> Output:
        found = [
            (name, score)
            for name, score in search(f"{case['text']} {case.get('context', '')}", corpus)
            if score >= _MIN_COVERAGE
        ]
        if not found:
            return refuse("nada parecido na base")
        names = [name for name, _ in found]
        detail = f"cobertura de {percent(found[0][1])} em {names[0]}"
        if spec.scorer == "ranking":
            return Output(positive, " | ".join(names[: spec.top_k]), detail=detail)
        if spec.scorer == "steps":
            return Output(positive, names[0], detail=detail)
        return Output(positive, corpus[names[0]], names[0], detail=detail)

    def lead(case: Mapping[str, str]) -> Output:
        sentences = re.split(r"(?<=[.!?])\s+", case["text"].strip())
        if len(case["text"].split()) < 8:
            return refuse("texto curto demais")
        return Output(positive, " ".join(sentences[:2]), detail="as duas primeiras frases")

    names = dict.fromkeys(name for _, _, answer in memory for name in parse_fields(answer))

    def read_fields(case: Mapping[str, str]) -> Output:
        found = {}
        for part in re.split(r"[;\n]", case["text"]):
            label, separator, value = part.partition(":")
            if separator and _plain(label) in names:
                found[_plain(label)] = value.strip()
        if not found:
            return refuse("nenhum campo conhecido")
        return Output(positive, " | ".join(f"{n}={found.get(n, '')}" for n in names))

    by_kind = {"comparison": compare, "entities": spot, "generation": echo, "summary": lead}
    if spec.kind in by_kind:
        return by_kind[spec.kind]
    if spec.scorer in ("exact", "scale", "set"):
        return classify
    return read_fields if spec.scorer == "fields" else look_up
