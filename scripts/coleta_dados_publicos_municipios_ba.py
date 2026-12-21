#!/usr/bin/env python3
"""
Coleta de dados públicos dos 417 municípios da Bahia para os indicadores do Senge Bahia
(número mínimo de engenheiros concursados e remuneração adequada).

Fontes com API aberta, testadas em 16/12/2026 com Feira de Santana (2910800):
  - IBGE (localidades e agregados)  -> lista de municípios e população estimada
  - Siconfi / Tesouro Nacional       -> RGF Anexo 1 (despesa com pessoal, RCL, limites)
                                        e DCA Anexo I-D (obras e instalações, 4.4.90.51)
  - PNCP                             -> concorrências publicadas por município
  - Transferegov                     -> transferências especiais (emendas) por município
  - Portal da Transparência (CGU)    -> convênios por município, OPCIONAL, exige chave
                                        gratuita na variável de ambiente PORTAL_TRANSPARENCIA_CHAVE

Uso:
  pip install requests
  python coleta_dados_publicos_municipios_ba.py --ano 2025 --saida saida
  python coleta_dados_publicos_municipios_ba.py --ano 2025 --so 2910800   (teste com um município)

Saída (CSV separado por ponto e vírgula, UTF-8 com BOM, abre direto no Excel e no Google Planilhas):
  municipios_ba.csv, siconfi_rgf.csv, siconfi_dca_obras.csv, pncp_concorrencias.csv,
  transferegov_especiais.csv, transparencia_convenios.csv (se houver chave) e base_municipal.csv
"""

import argparse
import csv
import os
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import date, timedelta

import requests

UF_IBGE = 29
UF_SIGLA = "BA"
PAUSA = 0.6  # segundos entre chamadas, para não sobrecarregar os servidores públicos
PAUSA_PNCP = 1.2  # o PNCP responde 429 (limite de requisições) com mais frequência que as outras APIs

IBGE = "https://servicodados.ibge.gov.br/api"
SICONFI = "https://apidatalake.tesouro.gov.br/ords/siconfi/tt"
PNCP = "https://pncp.gov.br/api/consulta/v1"
TRANSFEREGOV = "https://api.transferegov.gestao.gov.br/transferenciasespeciais"
TRANSPARENCIA = "https://api.portaldatransparencia.gov.br/api-de-dados"

SESSAO = requests.Session()
SESSAO.headers.update({"User-Agent": "coleta-dados-publicos/1.0", "Accept": "application/json"})

PALAVRAS_ENGENHARIA = ("obra", "engenharia", "pavimenta", "reforma", "constru", "drenagem",
                       "ampliação", "ampliacao", "recupera", "saneamento", "esgot", "ponte",
                       "urbaniza", "requalifica", "iluminação", "iluminacao", "terraplen")


def get_json(url, params=None, headers=None, tentativas=7):
    """GET com novas tentativas. Devolve o JSON, ou None quando não há conteúdo (204/404).
    Em HTTP 429 (limite de requisições, comum no PNCP) a espera cresce mais devagar nas duas
    primeiras tentativas e o teto da espera exponencial é maior, para não desistir cedo demais
    e perder página de dados por excesso de requisições."""
    for i in range(tentativas):
        try:
            r = SESSAO.get(url, params=params, headers=headers, timeout=60)
            if r.status_code in (204, 404):
                return None
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.json() if r.content else None
        except (requests.RequestException, ValueError) as e:
            espera = min(3 * (i + 1), 60) if "429" in str(e) else min(2 ** (i + 1), 60)
            print(f"  aviso: {url} ({e}); nova tentativa em {espera}s", file=sys.stderr)
            time.sleep(espera)
    print(f"  falhou: {url} {params}", file=sys.stderr)
    return None


def normaliza(txt):
    txt = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode().upper()
    for prefixo in ("MUNICIPIO DE ", "PREFEITURA MUNICIPAL DE ", "PREFEITURA DE "):
        if txt.startswith(prefixo):
            txt = txt[len(prefixo):]
    return " ".join(txt.replace("'", " ").replace(":", " ").replace("-", " ").split())


def grava(caminho, linhas, campos):
    with open(caminho, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for l in linhas:
            w.writerow(l)
    print(f"gravado {caminho} ({len(linhas)} linhas)")


def porte(pop):
    if pop is None:
        return ""
    for limite, rotulo in ((20000, "até 20 mil"), (50000, "20 a 50 mil"), (100000, "50 a 100 mil"),
                           (500000, "100 a 500 mil")):
        if pop <= limite:
            return rotulo
    return "acima de 500 mil"


# ---------------------------------------------------------------- IBGE
def municipios_ibge():
    dados = get_json(f"{IBGE}/v1/localidades/estados/{UF_IBGE}/municipios")
    return [{"cod_ibge": str(m["id"]), "municipio": m["nome"]} for m in dados]


def populacao_ibge():
    """Agregado 6579 (estimativas de população), variável 9324, último ano, todos os municípios da UF."""
    url = f"{IBGE}/v3/agregados/6579/periodos/-1/variaveis/9324"
    dados = get_json(url, params={"localidades": f"N6[N3[{UF_IBGE}]]"})
    pop, ano = {}, ""
    for res in dados[0]["resultados"]:
        for s in res["series"]:
            for a, v in s["serie"].items():
                ano = a
                if v not in ("-", "...", None, ""):
                    pop[s["localidade"]["id"]] = int(v)
    return pop, ano


# ---------------------------------------------------------------- Siconfi
def siconfi_itens(recurso, params):
    itens, offset = [], 0
    while True:
        p = dict(params, offset=offset) if offset else params
        d = get_json(f"{SICONFI}/{recurso}", params=p)
        time.sleep(PAUSA)
        if not d or not d.get("items"):
            break
        itens += d["items"]
        if not d.get("hasMore"):
            break
        offset += len(d["items"])
    return itens


def rgf_municipio(cod, ano):
    """RGF Anexo 1 do Poder Executivo. Tenta o último período quadrimestral e, se não houver,
    o semestral (opção dos municípios com menos de 50 mil habitantes), voltando um período se preciso."""
    base = {"an_exercicio": ano, "co_tipo_demonstrativo": "RGF", "no_anexo": "RGF-Anexo 01",
            "co_esfera": "M", "co_poder": "E", "id_ente": cod}
    for periodicidade, periodos in (("Q", (3, 2, 1)), ("S", (2, 1))):
        for per in periodos:
            itens = siconfi_itens("rgf", dict(base, in_periodicidade=periodicidade, nr_periodo=per))
            if itens:
                out = {"cod_ibge": cod, "exercicio": ano, "periodicidade": periodicidade, "periodo": per}
                for it in itens:
                    c, col, v = it["cod_conta"], it.get("coluna") or "", it.get("valor")
                    if c == "DespesaComPessoalTotal":
                        out["dtp_pct_rcl" if "%" in col else "dtp_valor"] = v
                    elif c == "ReceitaCorrenteLiquidaLimiteLegal":
                        out["rcl"] = v
                    elif c == "ReceitaCorrenteLiquidaAjustada":
                        out["rcl_ajustada"] = v
                    elif c == "LimiteMaximoDespesaComPessoalTotal" and "%" not in col:
                        out["limite_maximo"] = v
                    elif c == "LimitePrudencialDespesaComPessoalTotal" and "%" not in col:
                        out["limite_prudencial"] = v
                    elif c == "LimiteDeAlertaDespesaComPessoalTotal" and "%" not in col:
                        out["limite_alerta"] = v
                if out.get("limite_prudencial") is not None and out.get("dtp_valor") is not None:
                    out["margem_ate_prudencial"] = round(out["limite_prudencial"] - out["dtp_valor"], 2)
                return out
    return {"cod_ibge": cod, "exercicio": ano, "periodicidade": "sem envio"}


def dca_obras_municipio(cod, ano):
    """DCA Anexo I-D: despesa por natureza. Conta 4.4.90.51 (obras e instalações)
    e 3.1.90.11 (vencimentos do pessoal civil), para comparação."""
    itens = siconfi_itens("dca", {"an_exercicio": ano, "no_anexo": "DCA-Anexo I-D", "id_ente": cod})
    out = {"cod_ibge": cod, "exercicio": ano}
    for it in itens:
        c, col = it["cod_conta"], it.get("coluna") or ""
        if c == "DO4.4.90.51.00.00":
            chave = {"Despesas Empenhadas": "obras_empenhadas", "Despesas Liquidadas": "obras_liquidadas",
                     "Despesas Pagas": "obras_pagas"}.get(col)
            if chave:
                out[chave] = it["valor"]
        elif c == "DO3.1.90.11.00.00" and col == "Despesas Empenhadas":
            out["vencimentos_pessoal_civil"] = it["valor"]
    out["enviou_dca"] = "sim" if itens else "não"
    return out


# ---------------------------------------------------------------- PNCP
def pncp_concorrencias(ano):
    """Contratações publicadas no PNCP pelos órgãos da Bahia, mês a mês, nas modalidades
    4 (concorrência eletrônica) e 5 (concorrência presencial). Agrupa por código IBGE do órgão
    e separa as de obras e serviços de engenharia por palavras no objeto."""
    agg = defaultdict(lambda: {"concorrencias": 0, "concorrencias_engenharia": 0,
                               "valor_estimado_engenharia": 0.0})
    inicio = date(int(ano), 1, 1)
    while inicio.year == int(ano):
        fim = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        for modalidade in (4, 5):
            pagina = 1
            while True:
                d = get_json(f"{PNCP}/contratacoes/publicacao", params={
                    "dataInicial": inicio.strftime("%Y%m%d"), "dataFinal": fim.strftime("%Y%m%d"),
                    "codigoModalidadeContratacao": modalidade, "uf": UF_SIGLA,
                    "pagina": pagina, "tamanhoPagina": 50})
                time.sleep(PAUSA_PNCP)
                if not d or not d.get("data"):
                    break
                for c in d["data"]:
                    orgao = c.get("orgaoEntidade") or {}
                    if orgao.get("esferaId") != "M":
                        continue
                    cod = str((c.get("unidadeOrgao") or {}).get("codigoIbge") or "")
                    if not cod:
                        continue
                    a = agg[cod]
                    a["concorrencias"] += 1
                    objeto = (c.get("objetoCompra") or "").lower()
                    if any(p in objeto for p in PALAVRAS_ENGENHARIA):
                        a["concorrencias_engenharia"] += 1
                        a["valor_estimado_engenharia"] += float(c.get("valorTotalEstimado") or 0)
                if pagina >= int(d.get("totalPaginas") or 1):
                    break
                pagina += 1
        print(f"  PNCP {inicio:%m/%Y} concluído")
        inicio = fim + timedelta(days=1)
    return [dict(cod_ibge=k, exercicio=ano, **v) for k, v in agg.items()]


# ---------------------------------------------------------------- Transferegov
def transferegov_especiais(nome_para_cod):
    """Planos de ação das transferências especiais (emendas Pix) para municípios da Bahia.
    A API não traz o código IBGE, por isso a ligação é feita pelo nome do beneficiário."""
    agg = defaultdict(lambda: defaultdict(float))
    offset, lote = 0, 1000
    while True:
        d = get_json(f"{TRANSFEREGOV}/plano_acao_especial", params={
            "uf_beneficiario_plano_acao": f"eq.{UF_SIGLA}",
            "select": "ano_plano_acao,nome_beneficiario_plano_acao,valor_investimento_plano_acao,"
                      "valor_custeio_plano_acao",
            "order": "id_plano_acao", "limit": lote, "offset": offset})
        time.sleep(PAUSA)
        if not d:
            break
        for p in d:
            cod = nome_para_cod.get(normaliza(p.get("nome_beneficiario_plano_acao")))
            if not cod:
                continue  # beneficiário que não é prefeitura (estado, consórcio, fundo)
            ano = p.get("ano_plano_acao")
            agg[cod][f"investimento_{ano}"] += float(p.get("valor_investimento_plano_acao") or 0)
            agg[cod][f"custeio_{ano}"] += float(p.get("valor_custeio_plano_acao") or 0)
        if len(d) < lote:
            break
        offset += lote
    return [dict(cod_ibge=k, **{c: round(v, 2) for c, v in cols.items()}) for k, cols in agg.items()]


# ---------------------------------------------------------------- Portal da Transparência (opcional)
def transparencia_convenios(cod, chave):
    total, qtd, pagina = 0.0, 0, 1
    while True:
        d = get_json(f"{TRANSPARENCIA}/convenios", params={"codigoIBGE": cod, "pagina": pagina},
                     headers={"chave-api-dados": chave})
        time.sleep(PAUSA)
        if not d:
            break
        for c in d:
            qtd += 1
            total += float(c.get("valor") or 0)
        pagina += 1
    return {"cod_ibge": cod, "convenios_qtd": qtd, "convenios_valor": round(total, 2)}


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ano", default=str(date.today().year - 1), help="exercício fiscal (padrão ano anterior)")
    ap.add_argument("--saida", default="saida", help="pasta dos CSV")
    ap.add_argument("--so", help="código IBGE de um município, ou vários separados por vírgula, para teste "
                                 "ou para rodar só um grupo de municípios (ex.: --so 2910800,2927408)")
    ap.add_argument("--sem-pncp", action="store_true", help="pula o PNCP (a etapa mais demorada)")
    args = ap.parse_args()
    os.makedirs(args.saida, exist_ok=True)
    codigos = {c.strip() for c in args.so.split(",")} if args.so else None

    print("IBGE: municípios e população")
    muns = municipios_ibge()
    if codigos:
        muns = [m for m in muns if m["cod_ibge"] in codigos]
        faltando = codigos - {m["cod_ibge"] for m in muns}
        if faltando:
            print(f"  aviso: código(s) IBGE não encontrado(s) na lista da Bahia: {sorted(faltando)}", file=sys.stderr)
    pop, ano_pop = populacao_ibge()
    for m in muns:
        m["populacao"] = pop.get(m["cod_ibge"])
        m["ano_populacao"] = ano_pop
        m["porte"] = porte(m["populacao"])
    grava(f"{args.saida}/municipios_ba.csv", muns, ["cod_ibge", "municipio", "populacao", "ano_populacao", "porte"])
    nome_para_cod = {normaliza(m["municipio"]): m["cod_ibge"] for m in municipios_ibge()}

    print("Siconfi: RGF e DCA")
    rgf, dca = [], []
    for i, m in enumerate(muns, 1):
        rgf.append(rgf_municipio(m["cod_ibge"], args.ano))
        dca.append(dca_obras_municipio(m["cod_ibge"], args.ano))
        if i % 25 == 0:
            print(f"  {i}/{len(muns)}")
    grava(f"{args.saida}/siconfi_rgf.csv", rgf,
          ["cod_ibge", "exercicio", "periodicidade", "periodo", "rcl", "rcl_ajustada", "dtp_valor",
           "dtp_pct_rcl", "limite_alerta", "limite_prudencial", "limite_maximo", "margem_ate_prudencial"])
    grava(f"{args.saida}/siconfi_dca_obras.csv", dca,
          ["cod_ibge", "exercicio", "enviou_dca", "obras_empenhadas", "obras_liquidadas", "obras_pagas",
           "vencimentos_pessoal_civil"])

    pncp = []
    if not args.sem_pncp:
        print("PNCP: concorrências dos órgãos municipais da Bahia")
        pncp = pncp_concorrencias(args.ano)
        if codigos:
            pncp = [p for p in pncp if p["cod_ibge"] in codigos]
        grava(f"{args.saida}/pncp_concorrencias.csv", pncp,
              ["cod_ibge", "exercicio", "concorrencias", "concorrencias_engenharia", "valor_estimado_engenharia"])

    print("Transferegov: transferências especiais")
    tg = transferegov_especiais(nome_para_cod)
    if codigos:
        tg = [t for t in tg if t["cod_ibge"] in codigos]
    campos_tg = ["cod_ibge"] + sorted({c for t in tg for c in t if c != "cod_ibge"})
    grava(f"{args.saida}/transferegov_especiais.csv", tg, campos_tg)

    conv = []
    chave = os.environ.get("PORTAL_TRANSPARENCIA_CHAVE")
    if chave:
        print("Portal da Transparência: convênios")
        conv = [transparencia_convenios(m["cod_ibge"], chave) for m in muns]
        grava(f"{args.saida}/transparencia_convenios.csv", conv, ["cod_ibge", "convenios_qtd", "convenios_valor"])
    else:
        print("Portal da Transparência pulado (defina PORTAL_TRANSPARENCIA_CHAVE para incluir)")

    # base única por município
    idx = defaultdict(dict)
    for tabela in (muns, rgf, dca, pncp, conv):
        for l in tabela:
            idx[l["cod_ibge"]].update(l)
    for t in tg:
        idx[t["cod_ibge"]]["transferencias_especiais_investimento_total"] = round(
            sum(v for c, v in t.items() if c.startswith("investimento_")), 2)
    base = [idx[m["cod_ibge"]] for m in muns]
    campos = ["cod_ibge", "municipio", "populacao", "porte", "rcl", "dtp_valor", "dtp_pct_rcl",
              "limite_prudencial", "margem_ate_prudencial", "obras_empenhadas", "vencimentos_pessoal_civil",
              "concorrencias", "concorrencias_engenharia", "valor_estimado_engenharia",
              "transferencias_especiais_investimento_total", "convenios_qtd", "convenios_valor"]
    grava(f"{args.saida}/base_municipal.csv", base, campos)


if __name__ == "__main__":
    main()
