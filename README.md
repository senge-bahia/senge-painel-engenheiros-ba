# Engenheiros no serviço público da Bahia (Senge Bahia)

Painel com o quadro, a remuneração, as obras e a capacidade fiscal dos 417 municípios, incluindo saneamento e empresas públicas. Uma página única, publicada pelo GitHub Pages e incorporada no Google Sites.

Autoria: Adinailson Guimarães de Oliveira, diretor de comunicação do Senge Bahia (adinailson88@gmail.com).

## Como se atualiza sozinho

Toda segunda-feira, às 3h de Brasília, o fluxo `Atualizar painel` (`.github/workflows/atualizar.yml`) faz o seguinte:

1. Coleta as obras federais do Obrasgov.br na Bahia.
2. Coleta os convênios e contratos de repasse do Portal da Transparência (CGU). Precisa do segredo `CGU_CHAVE`.
3. Junta tudo com os arquivos de apoio (`scripts/montar_painel.py`) e gera o painel (`scripts/gerar_dashboard.py`).
4. Guarda os dados novos neste repositório e publica a página.

Se uma coleta falhar, o fluxo mantém a anterior e o painel continua no ar. Se as conferências de dados falharem, nada é publicado e a página anterior permanece. Para rodar na hora: aba Actions, fluxo `Atualizar painel`, botão Run workflow.

## O que não se atualiza sozinho

| Arquivo | Fonte | Quando refazer |
| --- | --- | --- |
| `saida/painel/fonte_rais2025_*.txt`, `fonte_rais_*_serie.txt`, `fonte_rais_engenharia_naturezas_extra.txt`, `fonte_rais_declaracao_incompleta.txt` | RAIS 2021 a 2025 (Base dos Dados, BigQuery), por ano | Uma vez por ano, quando sai a nova RAIS |
| `saida/painel/serie_rgf.csv`, `serie_pncp.csv`, `serie_transferegov.csv` | Siconfi (RGF), PNCP e Transferegov, por ano (`scripts/coletar_series_anuais.py`) | Uma vez por ano, ao fechar o exercício |
| `saida/painel/fonte_snis_2022_prestadores_ba.txt` | SNIS 2022 (Base dos Dados), prestadores de água e esgoto de abrangência local | Quando sair novo SNIS |
| `saida/painel/fonte_rais2025_empresas_publicas_engenharia.txt` | RAIS 2025, naturezas jurídicas 2011 e 2038, mesmas famílias de engenharia | Uma vez por ano, junto com a RAIS |
| `saida/base_municipal.csv`, `siconfi_dca_obras_5anos.csv` | Siconfi (RGF, DCA), PNCP, Transferegov | Quando saírem novos RGF ou DCA |
| `saida/quadro_engenheiros.csv` | Portais de transparência, leis e editais (Salvador, Itabuna) | Quando houver novo levantamento |
| `saida/painel/territorios_identidade_ba.csv` | Governo da Bahia, via DIEESE | Raramente |

Regras da RAIS usadas nos arquivos `fonte_rais*`: vínculos ativos em 31/12, administração direta municipal (naturezas 1031 e 1244) e autarquias e fundações (1120 e 1155), famílias de ocupação 2140, 2142 a 2149 e 2221 da CBO, sem tecnólogos nem arquitetos. Também entram as naturezas 1180 (órgão autônomo) e 1279 (fundação pública de direito privado) e, quando a prefeitura declarou seus servidores como Poder Legislativo (1066, caso de Juazeiro e Porto Seguro em 2022), esses vínculos são trazidos para a prefeitura. Município e ano com menos de 50 vínculos no Executivo aparecem como "RAIS não entregue ou incompleta". Categorias: efetivo (tipos 30 e 31), celetista (10, 15, 20, 25), comissionado (35, 80), temporário ou contrato (50, 60, 65, 70, 75, 90, 95, 96, 97).

## Segredos

A chave da API do Portal da Transparência fica só em Settings, Secrets and variables, Actions, com o nome `CGU_CHAVE`. Nunca no código.

## Rodar no computador

```
pip install requests
set CGU_CHAVE=sua-chave
python scripts/coletar_obrasgov_ba.py
python scripts/coletar_convenios_cgu_ba.py
python scripts/montar_painel.py
python scripts/gerar_dashboard.py
```

O painel sai em `saida/dashboard_417_municipios.html`. Os logos do Senge ficam em `scripts/assets/` e são embutidos na página pelo `gerar_dashboard.py`.
