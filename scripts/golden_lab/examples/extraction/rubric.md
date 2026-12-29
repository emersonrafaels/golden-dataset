# Rubrica

EXTRAIR: o documento é uma nota ou um recibo. Preencha numero, emissao, total e desconto.
Transcreva o valor do documento; datas em AAAA-MM-DD.
Campo que não aparece fica vazio (desconto=). Não deduza nem calcule.
SEM_DADOS: outro tipo de documento.
ILEGÍVEL: é uma nota, mas os números não podem ser lidos.

## Classes

- EXTRAIR: O documento traz os campos pedidos.
- SEM_DADOS: Não é o tipo de documento esperado.
- ILEGÍVEL: Falta informação para decidir; fica na base, fora da nota.
