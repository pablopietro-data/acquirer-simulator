# Acquirer simulator

Uma API de acquirer de mentira que gera pagamentos, MDR, splits, chargebacks e payouts, junto com um motor de conciliação que fecha o razão do acquirer contra o extrato bancário.

Só biblioteca padrão do Python. Versão 3.10 ou mais nova, nada para instalar.

*English: [README.md](README.md)*

## Por que existe

Quase todo projeto de conciliação começa com o arquivo do acquirer já no disco. A parte que interessa, o dinheiro que o acquirer diz que vai pagar contra o dinheiro que de fato caiu, chega como fixture e nunca é explicada.

Aqui o acquirer faz parte do projeto. Ele cobra MDR a partir de um contrato, liquida em janelas D+n, divide venda de marketplace entre recebedores e publica o relatório de payout. O extrato é montado a partir desses payouts com uma lista conhecida de defeitos dos dois lados. Isso dá ao motor algo contra o que ser medido: 24 defeitos plantados, todos têm que sair classificados, e nada pode ficar sem explicação.

## O que tem dentro

- **A API do acquirer.** Chave bearer por lojista, `Idempotency-Key` nas escritas, pagamento capturado na criação, estorno e chargeback como sub-recurso, payout como resultado da liquidação e relatório de liquidação por dia em CSV.
- **Liquidação.** D+0 no Pix, D+1 no débito e no boleto, D+30 no crédito, MDR e tarifa fixa descontados linha a linha, split pago para cada recebedor, estorno e chargeback abatidos no payout a que pertencem.
- **O cenário.** Três lojistas, 61 dias de movimento, parcelado, split de marketplace, estorno e chargeback, tudo enviado por HTTP de verdade para a API.
- **O extrato.** Extrato bancário montado a partir dos payouts, com os defeitos que um extrato real mostra: payout que não caiu, que caiu duas vezes, que caiu em duas partes, duas datas de liquidação creditadas juntas, crédito atrasado, crédito a menor.
- **A conciliação.** Conferência de contrato linha a linha, casamento por documento, resolução automática do que não é 1:1 e uma categoria com número por trás para tudo que não fecha.

## Para rodar

```bash
python -m acquirer --port 8080
```

```bash
curl -s localhost:8080/v1/payments \
  -H 'Authorization: Bearer acq_sim_key_online' \
  -H 'Content-Type: application/json' \
  -d '{"amount": "249.90", "method": "credit", "brand": "visa", "installments": 3,
       "captured_at": "2026-10-01T14:22:00"}'
```

O demo completo, que escreve o extrato, os relatórios e o resumo:

```bash
python scripts/run_all.py
```

A execução é determinística: mesma seed, mesmos números, sempre.

## O contrato

| Modalidade | MDR |
| --- | ---: |
| Pix | 0,99% |
| Débito | 1,49% |
| Crédito Visa | 3,19% |
| Crédito Mastercard | 3,39% |
| Crédito Elo | 3,49% |
| Crédito Amex | 3,99% |
| Boleto | 0,00% mais R$ 1,90 fixo |

Parcelado soma na taxa do crédito: 2x +0,20pp, 3x +0,40pp, 6x +0,80pp, 12x +1,40pp. Liquidação em D+0 no Pix, D+1 no débito e boleto, D+30 no crédito. Chargeback custa o valor mais R$ 15,00 de tarifa de disputa.

## Como a liquidação funciona

A liquidação agrupa o que vence em uma data, por recebedor. Cada pagamento entra como uma linha com o bruto, o MDR cobrado e a tarifa fixa. As pernas do split são linhas próprias, pagas ao próprio recebedor, cada uma com o MDR contratado sobre o seu bruto.

Estorno e chargeback registrados antes da liquidação reduzem aquele payout. Registrados depois, entram no payout seguinte como linha negativa. É o caso que deixa extrato difícil de ler à mão: o crédito do dia 12 não tem nada a ver com as vendas do dia 12.

Payout é o que o acquirer diz que vai pagar. É o lado esquerdo da conciliação.

## A conciliação

Três conferências, nesta ordem, porque respondem perguntas diferentes.

**1. Conferência de contrato.** Cada linha do payout é recalculada a partir do contrato: modalidade, bandeira, parcelas, bruto, taxa contratada. Se o acquirer cobrou acima do contrato, o relatório do payout e o banco concordam entre si e os dois estão errados. Conciliação que só compara relatório com extrato nunca acha isso.

**2. Casamento.** Payout casado com a linha do extrato pelo documento, que carrega o id do payout. Exato primeiro. Depois as formas que não são 1:1: um payout creditado em duas partes, duas datas de liquidação creditadas juntas em uma linha, crédito que caiu dois dias depois.

**3. Classificação.** O que sobra ganha nome, lado e os números que justificam.

| Categoria | Lado | O que aconteceu |
| --- | --- | --- |
| `MDR_OVERCHARGE` | acquirer deve | MDR cobrado acima da taxa contratada |
| `MDR_UNDERCHARGE` | lojista deve | MDR cobrado abaixo do contrato |
| `PAYOUT_NOT_CREDITED` | acquirer deve | o payout não chegou na conta |
| `DUPLICATE_CREDIT` | lojista deve | o mesmo payout foi creditado duas vezes |
| `AMOUNT_MISMATCH` | acquirer deve | o crédito veio a menor |
| `UNMATCHED_CREDIT` | desconhecido | crédito sem payout por trás |

| Regra resolvida sozinha | O que ela fecha |
| --- | --- |
| `SPLIT_CREDIT` | payout creditado em partes que somam o líquido informado |
| `CONSOLIDATED_CREDIT` | duas datas de liquidação do mesmo recebedor creditadas numa linha só |
| `SETTLEMENT_DELAY` | crédito depois da data esperada, dentro da janela de tolerância |

Taxa de fechamento = casados + resolvidos + divergências classificadas, sobre os itens do escopo. O contador de sem explicação é o que tem que ficar em zero.

## Resultado

Período de 01/10/2026 a 30/11/2026, extrato cortado em 15/12/2026, seed 20261230. Números de `python scripts/run_all.py`.

| Movimento | Valor |
| --- | ---: |
| Pagamentos | 2.637 |
| Volume bruto | R$ 1.152.572,31 |
| MDR e tarifas | R$ 32.226,53 (2,76% do bruto) |
| Estornos | 42 |
| Chargebacks | 6 |
| Pagamentos com split | 717 |
| Payouts | 445 |
| Linhas de payout | 3.544 |
| Linhas no extrato até o corte | 370 |

| Conciliação | Valor |
| --- | ---: |
| Payouts no escopo | 371 |
| Itens (payouts mais 2 créditos duplicados) | 373 |
| Casados exatos | 349 (93,6%) |
| Resolvidos pelo motor | 9 (96,0% automático) |
| Divergências classificadas | 15 |
| **Sem explicação** | **0** |
| **Taxa de fechamento** | **100,0%** |
| Valor em divergência | R$ 4.926,50 |
| Acquirer deve | R$ 4.800,19 |
| Lojista deve | R$ 126,31 |

O casamento exato é 93,6% e não 99,9% porque o cenário planta 24 defeitos em 373 itens, bem mais denso do que uma operação real. É esse o ponto: cada um tem que sair com nome.

| Divergência | Itens | Valor |
| --- | ---: | ---: |
| `PAYOUT_NOT_CREDITED` | 3 | R$ 4.560,95 |
| `MDR_OVERCHARGE` | 8 | R$ 139,79 |
| `DUPLICATE_CREDIT` | 2 | R$ 126,31 |
| `AMOUNT_MISMATCH` | 2 | R$ 99,45 |

| Resolvido sozinho | Itens | Valor |
| --- | ---: | ---: |
| `CONSOLIDATED_CREDIT` | 4 | R$ 10.549,83 |
| `SETTLEMENT_DELAY` | 3 | R$ 7.768,91 |
| `SPLIT_CREDIT` | 2 | R$ 4.413,98 |

O dinheiro, da venda até a conta, nos payouts dentro do corte:

| Etapa | Valor |
| --- | ---: |
| Bruto dos payouts | R$ 917.124,71 |
| MDR e tarifas descontados | -R$ 24.376,40 |
| Líquido informado pelo acquirer | R$ 892.748,31 |
| Creditado na conta | R$ 888.087,91 |
| Diferença | R$ 4.660,40 |
| Mais o crédito duplicado que o lojista devolve | R$ 126,31 |
| Mais MDR cobrado acima do contrato | R$ 139,79 |
| **Valor em divergência** | **R$ 4.926,50** |

E a parte do período que o extrato ainda não cobre: 74 payouts, R$ 208.158,41, informados pelo acquirer com data de crédito depois do corte. Trânsito não é divergência.

## Decisões de projeto

**Decimal em todo valor monetário.** Float em conciliação gera diferença de centavo que ninguém consegue explicar depois, e aí a tolerância deixa de significar alguma coisa.

**O acquirer é simulado, não mockado.** O cenário manda requisição HTTP para um servidor que calcula taxa e monta payout. Com acquirer mockado, o motor de taxa e a conciliação concordariam num número errado.

**Dois lados plantam defeito.** O acquirer planta o erro dele (MDR acima do contrato) e o extrato planta o do banco (faltando, duplicado, a menor, atrasado, consolidado). A conciliação tem que achar os dois, e o teste confere contra `out/scenario_truth.json`, não contra uma porcentagem.

**Categoria não é opcional.** Todo item que sobra sai com categoria e com o número que sustenta. Um tipo novo de divergência que não encaixa sai como sem explicação e quebra o teste, em vez de entrar calado na categoria errada.

**Trânsito não é exceção.** Venda no crédito de novembro liquida em dezembro. Se isso entrasse na fila de exceções, a fila nasceria com centenas de falso positivo.

**Ids sequenciais.** Demo que produz número diferente a cada execução é demo que ninguém consegue conferir. Os ids são contadores, não hex aleatório, então a mesma seed dá o mesmo relatório.

**Sem dependências.** Só biblioteca padrão, roda com o Python que já está na máquina.

## Limitações

- Dados sintéticos. Não é integração com acquirer, banco ou ERP real.
- O extrato é gerado a partir dos payouts, então herda as datas de liquidação deles. Extrato de verdade chega quando o banco quer.
- Parcelado liquida como um payout único em D+30. Na prática o acquirer paga parcela por parcela.
- Sem antecipação de recebíveis, sem câmbio, uma moeda só (BRL).
- Sem bandeira: não existe autorização separada da captura, nem recusa de emissor, nem 3DS.
- O store é em memória. Reiniciar o servidor perde o razão; o demo exporta para `data/` justamente por isso.
- A conciliação lê o período inteiro a cada execução. Sem carga incremental.
- A classificação é por regra e sinal do dinheiro, não por modelo. É de propósito: regra que se explica ganha de score que não.

## Testes

```bash
python -m unittest discover -s tests -t . -v
```

58 testes: aritmética de MDR e arredondamento, rateio de split, validação e idempotência da API, janelas de liquidação e lugar do estorno, as formas de casamento, e uma execução de ponta a ponta que confere se todo defeito plantado é achado, se nada fica sem explicação e se a taxa de fechamento fica acima de 99,9%.

O GitHub Actions roda a suíte em Python 3.10, 3.11 e 3.12, e roda o demo para conferir a taxa de fechamento e o contador de sem explicação a cada push.

## Estrutura

```
acquirer/            o acquirer de mentira
  config.py          contrato: MDR, tarifas, janelas de liquidação, lojistas
  fees.py            aritmética de MDR e rateio de split
  models.py          payment, adjustment, payout, linha de payout
  store.py           razão em memória com ids sequenciais
  settlement.py      payouts por recebedor e data de liquidação
  api.py             roteador HTTP, só biblioteca padrão
scenario/            o que uma carteira de lojistas mandaria
  traffic.py         61 dias de pagamentos, estornos e chargebacks por HTTP
  statement.py       extrato e os defeitos plantados nele
  pipeline.py        o demo inteiro numa função
reconcile/
  engine.py          conferência de contrato, casamento, classificação, métricas
scripts/run_all.py   CLI que roda o demo e escreve os artefatos
data/                gerado: extrato, exportações do acquirer
out/                 gerado: resumo, payouts, divergências, resoluções, gabarito
tests/               testes de unidade e de ponta a ponta
docs/api.md          referência dos endpoints
```

## Relacionados

- [conciliador](https://github.com/pablopietro-data/conciliador): o motor de conciliação de onde vem este modelo, com três fontes (venda, arquivo do acquirer, extrato) e dashboard.
- [conciliador-etl](https://github.com/pablopietro-data/conciliador-etl): ingestão dos arquivos de acquirer e de banco no BigQuery.
