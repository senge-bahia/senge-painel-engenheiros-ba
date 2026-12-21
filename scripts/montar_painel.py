"""Monta os arquivos do painel (Senge Bahia) em saida/painel/, com dimensao de ano (2021 a 2025).

Entradas (todas ja coletadas, sem rede):
  saida/municipios_ba.csv, base_municipal.csv (RGF e PNCP 2025), siconfi_dca_obras_5anos.csv, quadro_engenheiros.csv
  saida/painel/fonte_rais2025_*.txt e fonte_rais_*_serie.txt (RAIS por ano, consultas na Base dos Dados)
  saida/painel/fonte_rais_engenharia_naturezas_extra.txt (prefeituras declaradas com outra natureza juridica)
  saida/painel/fonte_rais_declaracao_incompleta.txt (municipio e ano sem RAIS do Executivo ou com menos de 50 vinculos)
  saida/painel/serie_rgf.csv, serie_pncp.csv, serie_transferegov.csv (scripts/coletar_series_anuais.py)
  saida/painel/obrasgov_*.csv, cgu_convenios_ba.csv, fonte_snis_2022_prestadores_ba.txt, territorios_identidade_ba.csv

Saidas principais:
  painel_municipios.csv      um municipio por linha, retrato do ano mais recente (2025) e media de obras 2021-2025
  painel_municipios_ano.csv  um municipio por ano: quadro, remuneracao, financas, obras, licitacoes, convenios
  painel_vinculos.csv, painel_remuneracao.csv, painel_empresas_publicas.csv  com coluna ano
  painel_serie.csv (Bahia por ano e vinculo) e painel_serie_rais.csv (municipio, ano, modalidade e vinculo, so RAIS)
  painel_obras_federais.csv, painel_saneamento.csv, painel_referencias.csv

Regras: ver saida/_apoio_investigacao/ESPEC_painel_v2.md (secao 4). O script PARA com erro se uma conferencia falhar.
"""
import csv
import re
import sys
from datetime import date
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "saida"
P = SAIDA / "painel"
HOJE = date.today().isoformat()
ANOS = [2021, 2022, 2023, 2024, 2025]
ANO_ATUAL = ANOS[-1]
PORTES = ["até 20 mil", "20 a 50 mil", "50 a 100 mil", "100 a 500 mil", "acima de 500 mil"]
CAT = {"E": "Estatutário efetivo", "C": "Celetista", "M": "Comissionado", "T": "Temporário ou contrato"}
ORG = {"P": "Prefeitura", "A": "Autarquia ou fundação"}
NAT_EXTRA = {"1066": "prefeitura declarada com a natureza do Poder Legislativo (1066)",
             "1180": "órgão autônomo municipal (natureza 1180)",
             "1279": "fundação pública de direito privado municipal (natureza 1279)"}
FATOR_13_33 = 13.33
TIPO_PREST = {"Administracao publica direta": "Prefeitura (administração direta)", "Autarquia": "Autarquia (SAAE e similares)",
              "Empresa publica": "Empresa pública", "Sociedade de economia mista com administracao publica": "Sociedade de economia mista",
              "Empresa privada": "Empresa privada (concessão)"}
NAT_EMP = {"2011": "Empresa pública", "2038": "Sociedade de economia mista"}
CNAE_DIV = {"06": "Extração de petróleo e gás natural", "07": "Extração de minerais metálicos", "19": "Fabricação de derivados de petróleo",
            "20": "Fabricação de produtos químicos", "35": "Eletricidade, gás e outras utilidades",
            "36": "Captação, tratamento e distribuição de água", "42": "Obras de infraestrutura",
            "49": "Transporte terrestre", "52": "Armazenamento e atividades auxiliares dos transportes", "53": "Correio e outros serviços de entrega",
            "62": "Tecnologia da informação", "64": "Serviços financeiros", "72": "Pesquisa e desenvolvimento científico",
            "84": "Administração pública, defesa e seguridade social"}
# Salario minimo vigente em dezembro de cada ano (Lei 4.950-A: 6 SM para 6h; 8,5 SM para 8h).
# 2021 Lei 14.158; 2022 Lei 14.358; 2023 Lei 14.663 (R$ 1.320 a partir de maio); 2024 Decreto 11.864; 2025 Decreto 12.342; 2026 decreto federal.
SM = {2021: 1100.0, 2022: 1212.0, 2023: 1320.0, 2024: 1412.0, 2025: 1518.0, 2026: 1621.0}
SM_STF = 1212.0  # fev/2022, base congelada pelas ADPFs 53, 149 e 171
LIMITES_LRF = (48.6, 51.3, 54.0)  # alerta, prudencial, limite


def ler_csv(caminho, sep=";"):
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=sep))


def num(v):
    if v is None:
        return None
    v = str(v).strip()
    if v in ("", "ND", "nan", "None"):
        return None
    try:
        return float(v.replace(",", ".")) if v.count(",") == 1 and "." not in v else float(v)
    except ValueError:
        return None


def pos(v):
    """Remuneracao: zero ou negativo na RAIS significa nao informado."""
    x = num(v)
    return x if x is not None and x > 0 else None


def mediana_ponderada(pares):
    """pares = [(valor, peso)]"""
    pares = sorted((v, w) for v, w in pares if v is not None and w and w > 0)
    if not pares:
        return None
    total = sum(w for _, w in pares)
    acc = 0
    for v, w in pares:
        acc += w
        if acc >= total / 2:
            return v
    return pares[-1][0]


def fmt(v, casas=2):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.{casas}f}".rstrip("0").rstrip(".") if casas else str(int(round(v)))
    return str(v)


# Cargos cujo salario-base atual nao foi levantado, mas cujo vencimento inicial oficial e conhecido.
# Usado so para classificar frente ao piso, nunca para calcular custo.
# IPCA (IBGE, tabela 1737, numero-indice): dez/2019 = 5320,25; nov/2026 = 7734,33.
IPCA_DEZ2019, IPCA_ULT, IPCA_ULT_MES = 5320.25, 7734.33, "nov/2026"
VENCIMENTO_EDITAL = {
    ("2927408", "Analista de infraestrutura e obras (cargo genérico)"):
        (3370.28, "vencimento inicial do Edital 003/2019 (R$ 3.370,28); valor atual a levantar"),
}
# Ano-base dos salarios levantados em portal, folha ou edital (por municipio e categoria)
ANO_BASE_PORTAL = {
    ("2914802", None): "2026 (folha de outubro, portal de Itabuna)",
    ("2919207", None): "2026 (folha de janeiro, portal de Lauro de Freitas)",
    ("2927408", "T"): "2025 (edital do REDA, janeiro de 2025)",
}


def ano_base_portal(cod, cat):
    return ANO_BASE_PORTAL.get((cod, cat)) or ANO_BASE_PORTAL.get((cod, None)) or "2026 (levantamento de portal)"


def piso(horas, ano, stf=False):
    sm = SM_STF if stf else SM[ano]
    if horas <= 36:
        return round(6 * sm * (horas / 30 if horas < 30 else 1), 2)
    return round(8.5 * sm, 2)


def faixa_lrf(dtp):
    return ("" if dtp is None else "Dado a conferir (acima de 100%)" if dtp > 100 else
            "Acima do limite (54%)" if dtp > LIMITES_LRF[2] else
            "Prudencial (51,3% a 54%)" if dtp > LIMITES_LRF[1] else
            "Alerta (48,6% a 51,3%)" if dtp > LIMITES_LRF[0] else "Abaixo do alerta (até 48,6%)")


def sobrepoe(ini, fim, ano):
    """Periodo [ini, fim] (datas ISO) toca o ano civil."""
    if not ini and not fim:
        return False
    ini = ini or fim
    fim = fim or ini
    return ini[:10] <= f"{ano}-12-31" and fim[:10] >= f"{ano}-01-01"


def gravar(nome, campos, linhas):
    with open(P / nome, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for l in linhas:
            w.writerow({k: fmt(v) if not isinstance(v, str) else v for k, v in l.items()})
    print(f"  {nome}: {len(linhas)} linhas")


def main():
    erros = []

    # ---------- base dos municipios ----------
    mun = {r["cod_ibge"]: r for r in ler_csv(SAIDA / "municipios_ba.csv")}
    fiscal25 = {r["cod_ibge"]: r for r in ler_csv(SAIDA / "base_municipal.csv")}
    terr = {r["cod_ibge"]: r["territorio_identidade"] for r in ler_csv(P / "territorios_identidade_ba.csv")}
    if len(mun) != 417:
        erros.append(f"municipios_ba.csv tem {len(mun)} linhas (esperado 417)")
    if len(terr) != 417:
        erros.append(f"territorios tem {len(terr)} linhas (esperado 417)")
    cbo = {r["cbo"]: r["modalidade"] for r in ler_csv(P / "fonte_cbo_engenharia.txt", "|")}
    pop = {c: num(m["populacao"]) for c, m in mun.items()}
    porte = {c: m["porte"] for c, m in mun.items()}

    def conferir_cod(c, fonte):
        if c not in mun:
            erros.append(f"{fonte}: codigo IBGE {c} fora dos 417 municipios")
            return False
        return True

    # ---------- RAIS por ano (engenharia, administracao municipal) ----------
    rais = []
    entradas = [(int(r["ano"]), r, "") for r in ler_csv(P / "fonte_rais_engenharia_serie.txt", "|") if int(r["ano"]) != 2025]
    entradas += [(2025, r, "") for r in ler_csv(P / "fonte_rais2025_engenharia.txt", "|")]
    entradas += [(int(r["ano"]), r, NAT_EXTRA[r["natureza"]]) for r in ler_csv(P / "fonte_rais_engenharia_naturezas_extra.txt", "|")]
    for ano, r, nota in entradas:
        if not conferir_cod(r["cod_ibge"], "RAIS"):
            continue
        rais.append({
            "ano": ano, "cod_ibge": r["cod_ibge"], "modalidade": cbo[r["cbo"]], "cat": r["cat"], "n": int(r["n"]),
            "rem_total": pos(r["rem_mediana"]), "salario_base": None, "horas": num(r["horas"]),
            "orgao": ORG[r["org"]], "ano_ref": ano, "portal": False,
            "fonte": f"RAIS {ano} (Base dos Dados), administração municipal" + (f"; {nota}" if nota else ""),
        })
    incompleta = {(int(r["ano"]), r["cod_ibge"]) for r in ler_csv(P / "fonte_rais_declaracao_incompleta.txt", "|")}

    # ---------- camada de portal, lei e edital (vale para 2025 e prevalece sobre a RAIS na categoria que cobre) ----------
    portal = []
    refs_portal = defaultdict(list)  # outros cargos de nivel superior levantados no portal do proprio municipio
    for r in ler_csv(SAIDA / "quadro_engenheiros.csv"):
        if "RAIS" in (r.get("fonte") or ""):
            continue
        cv = (r.get("categoria_vinculo") or "").lower()
        if cv.startswith("refer"):
            b = num(r["salario_base_rs"])
            if b is not None:
                refs_portal[r["cod_ibge"]].append((b, int(float(r["quantidade_vinculos"]))))
            continue
        cat = "E" if "estat" in cv else "C" if "clt" in cv else "M" if "comission" in cv else "T"
        cargo = r["cargo"].strip()
        if cargo.lower().startswith("analista de planejamento"):
            modal = "Analista de infraestrutura e obras (cargo genérico)"
        elif cargo.lower().startswith("cargos comissionados"):
            modal = "Chefia em engenharia (formação não confirmada)"
        else:
            modal = re.sub(r"\s+REDA$", "", cargo)
        fonte = (r.get("fonte") or "").split(";")[0].split(".")[0][:160]
        if not conferir_cod(r["cod_ibge"], "quadro_engenheiros"):
            continue
        portal.append({
            "ano": ANO_ATUAL, "cod_ibge": r["cod_ibge"], "modalidade": modal, "cat": cat, "n": int(float(r["quantidade_vinculos"])),
            "rem_total": None, "salario_base": num(r["salario_base_rs"]), "horas": num(r["jornada_semanal_horas"]),
            "orgao": "Prefeitura", "fonte": "Portal/lei/edital: " + fonte, "ano_ref": 2026, "portal": True,
        })
    coberto = {(p["cod_ibge"], p["cat"]) for p in portal}
    vinc = [v for v in rais if not (v["ano"] == ANO_ATUAL and (v["cod_ibge"], v["cat"]) in coberto)] + portal

    por_ma = defaultdict(list)  # (ano, cod) -> vinculos
    for v in vinc:
        por_ma[(v["ano"], v["cod_ibge"])].append(v)

    # ---------- medianas de referencia por ano ----------
    outros = {}
    for r in ler_csv(P / "fonte_rais_outros_nivel_superior_serie.txt", "|"):
        if int(r["ano"]) != 2025 and conferir_cod(r["cod_ibge"], "outros nivel superior"):
            outros[(int(r["ano"]), r["cod_ibge"])] = (int(r["n_vinculos"]), pos(r["mediana_rem"]))
    for r in ler_csv(P / "fonte_rais2025_outros_nivel_superior.txt", "|"):
        if conferir_cod(r["cod_ibge"], "outros nivel superior"):
            outros[(2025, r["cod_ibge"])] = (int(r["n_vinculos"]), pos(r["mediana_rem"]))
    for c, pares in refs_portal.items():  # o portal do proprio municipio prevalece sobre a RAIS
        outros[(ANO_ATUAL, c)] = (sum(w for _, w in pares), mediana_ponderada(pares))
    por_porte = defaultdict(list)
    for v in vinc:
        if v["cat"] in ("E", "C") and v["rem_total"]:
            por_porte[(v["ano"], porte[v["cod_ibge"]])].append((v["rem_total"], v["n"]))
    med_porte = {k: mediana_ponderada(l) for k, l in por_porte.items()}

    # ---------- remuneracao por linha ----------
    rem_linhas = []
    for v in vinc:
        c, ano = v["cod_ibge"], v["ano"]
        horas = v["horas"]
        assumida = False
        if horas is None or horas < 10:
            horas, assumida = 40.0, True
        base = v["salario_base"]
        total = v["rem_total"]
        pg = piso(horas, v["ano_ref"])
        ps = piso(horas, v["ano_ref"], stf=True)
        med_out = outros.get((ano, c), (0, None))[1]
        med_p = med_porte.get((ano, porte[c]))
        comparado = base if base is not None else total
        tipo_comp = "salário-base" if base is not None else ("remuneração total RAIS" if total is not None else "")
        edital = VENCIMENTO_EDITAL.get((c, v["modalidade"])) if comparado is None else None
        if edital:
            corr = edital[0] * IPCA_ULT / IPCA_DEZ2019
            br = lambda x: f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            ano_base = f"2019 (vencimento inicial do edital, R$ {br(edital[0])}; corrigido pelo IPCA até {IPCA_ULT_MES}: R$ {br(corr)})"
        elif v["portal"] and comparado is not None:
            ano_base = ano_base_portal(c, v["cat"])
        elif total is not None:
            ano_base = f"{ano} (média do ano, RAIS)"
        else:
            ano_base = ""
        if v["cat"] in ("M", "T"):
            classe, custo, custo_tipo = "Não se aplica (vínculo precário)", None, ""
        elif edital:
            tipo_comp = edital[1]
            classe = "Abaixo do piso (vencimento do edital)" if edital[0] < pg else "Indeterminada (salário-base não levantado)"
            custo, custo_tipo = None, "depende do salário-base"
        elif comparado is None:
            classe, custo, custo_tipo = "Sem remuneração informada", None, ""
        else:
            refs = [m for m in (med_out, med_p) if m is not None]
            if base is not None:
                if base >= pg:
                    classe = "Adequada"
                elif refs and base >= max(refs):
                    classe = "Parcialmente adequada"
                else:
                    classe = "Inadequada"
            else:
                classe = ("Indeterminada (salário-base não levantado)" if total >= pg
                          else "Abaixo do piso (remuneração total)")
            # o custo so se calcula sobre o salario-base: a remuneracao total inclui gratificacoes
            if base is None:
                custo, custo_tipo = None, "depende do salário-base"
            elif base < pg:
                custo, custo_tipo = round((pg - base) * v["n"] * FATOR_13_33, 2), "salário-base"
            else:
                custo, custo_tipo = 0.0, ""
        rem_linhas.append({
            "ano": ano, "cod_ibge": c, "municipio": mun[c]["municipio"], "territorio": terr.get(c, ""), "porte": porte[c],
            "modalidade": v["modalidade"], "categoria": CAT[v["cat"]], "orgao": v["orgao"], "vinculos": v["n"],
            "jornada_horas": horas, "jornada_assumida_40h": "sim" if assumida else "",
            "salario_base_rs": base, "remuneracao_total_rais_rs": total, "base_da_comparacao": tipo_comp,
            "ano_base_valor": ano_base,
            "ano_referencia": v["ano_ref"], "piso_lei_4950a_rs": pg, "base_stf_rs": ps,
            "mediana_outros_nivel_superior_rs": med_out, "mediana_engenheiros_mesmo_porte_rs": med_p,
            "classificacao": classe, "custo_anual_sem_encargos_rs": custo, "custo_tipo": custo_tipo,
            "fonte": v["fonte"],
        })
    rem_por_ma = defaultdict(list)
    for l in rem_linhas:
        rem_por_ma[(l["ano"], l["cod_ibge"])].append(l)

    # ---------- financas por ano ----------
    fis = {}
    melhor = {}
    for r in ler_csv(P / "serie_rgf.csv"):
        a, c = int(r["exercicio"]), r["cod_ibge"]
        if a == ANO_ATUAL or not conferir_cod(c, "serie_rgf"):
            continue
        per = int(r["periodo"] or 0)
        if per >= melhor.get((a, c), -1):
            melhor[(a, c)] = per
            fis[(a, c)] = (num(r["rcl"]), num(r["dtp_pct_rcl"]), num(r["margem_ate_prudencial"]))
    for c, f in fiscal25.items():
        fis[(ANO_ATUAL, c)] = (num(f.get("rcl")), num(f.get("dtp_pct_rcl")), num(f.get("margem_ate_prudencial")))

    dca = {}
    for r in ler_csv(SAIDA / "siconfi_dca_obras_5anos.csv"):
        v = num(r["obras_empenhadas"])
        if r.get("enviou_dca", "").lower().startswith("s") and v is not None:
            dca[(int(r["exercicio"]), r["cod_ibge"])] = v

    pncp, pncp_anos, pncp_vazios = {}, set(), set()
    for r in ler_csv(P / "serie_pncp.csv"):
        a = int(r["exercicio"])
        pncp_anos.add(a)
        if r["cod_ibge"] == "0":
            pncp_vazios.add(a)
            continue
        if conferir_cod(r["cod_ibge"], "serie_pncp"):
            pncp[(a, r["cod_ibge"])] = (num(r["concorrencias_engenharia"]) or 0.0, num(r["valor_estimado_engenharia"]) or 0.0)
    if ANO_ATUAL not in pncp_anos:  # reserva: coleta anual de 2025 em base_municipal
        pncp_anos.add(ANO_ATUAL)
        for c, f in fiscal25.items():
            if num(f.get("concorrencias_engenharia")):
                pncp[(ANO_ATUAL, c)] = (num(f["concorrencias_engenharia"]), num(f.get("valor_estimado_engenharia")) or 0.0)

    def pncp_de(a, c):
        if a not in pncp_anos or a in pncp_vazios:
            return (None, None)  # ano sem dado municipal no PNCP
        return pncp.get((a, c), (0.0, 0.0))

    transf = defaultdict(float)
    for r in ler_csv(P / "serie_transferegov.csv"):
        if conferir_cod(r["cod_ibge"], "serie_transferegov"):
            transf[(int(r["exercicio"]), r["cod_ibge"])] += num(r["investimento"]) or 0.0

    # ---------- obras federais (Obrasgov) ----------
    og_proj, og_mun, og_par = {}, defaultdict(set), {}
    if (P / "obrasgov_projetos_ba.csv").exists() and (P / "obrasgov_municipios_ba.csv").exists():
        og_proj = {r["id_projeto"]: r for r in ler_csv(P / "obrasgov_projetos_ba.csv")}
        for r in ler_csv(P / "obrasgov_municipios_ba.csv"):
            og_mun[r["cod_ibge"]].add(r["id_projeto"])
        if (P / "obrasgov_paralisadas_ba.csv").exists():
            og_par = {r["id_projeto"]: r for r in ler_csv(P / "obrasgov_paralisadas_ba.csv")}
    else:
        print("  AVISO: Obrasgov ainda nao coletado; colunas ficam vazias")
    municipal = re.compile(r"MUNIC[IÍ]P|PREFEITURA|^PMS", re.I)

    def sit(p):
        s = (p.get("situacao") or "").lower()
        return ("paralisada" if "paralis" in s else "inacabada" if "inacab" in s else "execucao" if "execu" in s else
                "concluida" if "conclu" in s else "cancelada" if "cancel" in s else "cadastrada" if "cadastr" in s else "outra")

    def pref_proj(c):
        return [og_proj[i] for i in og_mun.get(c, set()) if i in og_proj and
                municipal.search(og_proj[i].get("tomador", "") + " " + og_proj[i].get("executor", ""))]

    # ---------- convenios CGU ----------
    obra_kw = re.compile(r"OBRA|CONSTRU|REFORMA|AMPLIA|PAVIMENT|DRENAGEM|SANEAMENTO|ESGOTO|ABASTECIMENTO|QUADRA|PONTE|ESCOLA|CRECHE|UNIDADE BASICA|PRACA|URBANIZA|INFRAESTRUTURA", re.I)
    cgu_ok = (P / "cgu_convenios_ba.csv").exists()
    cgu_lin = defaultdict(list)
    if cgu_ok:
        for r in ler_csv(P / "cgu_convenios_ba.csv"):
            if "municipal" in (r.get("convenente_tipo") or "").lower():
                cgu_lin[r["cod_ibge"]].append(r)
    else:
        print("  AVISO: convenios CGU ainda nao coletados; colunas ficam vazias")

    def cgu_resumo(c, pred):
        rs = [r for r in cgu_lin.get(c, []) if pred(r)]
        return (len(rs), round(sum(num(r["valor"]) or 0.0 for r in rs), 2), sum(bool(obra_kw.search(r.get("objeto") or "")) for r in rs))

    # ---------- saneamento (SNIS 2022) ----------
    snis = ler_csv(P / "fonte_snis_2022_prestadores_ba.txt", "|")
    snis_mun = defaultdict(list)
    for r in snis:
        if conferir_cod(r["cod_ibge"], "SNIS"):
            r["tipo"] = TIPO_PREST[r["natureza"]]
            snis_mun[r["cod_ibge"]].append(r)

    def soma_snis(c, k):
        vs = [num(r[k]) for r in snis_mun.get(c, []) if num(r[k]) is not None]
        return round(sum(vs), 2) if vs else None

    def principal(c):
        rs = snis_mun.get(c, [])
        return max(rs, key=lambda r: num(r["empregados"]) or 0) if rs else None

    # ---------- painel_municipios_ano ----------
    ma_linhas = []
    for ano in ANOS:
        for c in mun:
            vs = por_ma.get((ano, c), [])
            n = {k: sum(v["n"] for v in vs if v["cat"] == k) for k in "ECMT"}
            total = sum(n.values())
            efet = n["E"] + n["C"]
            inc = (ano, c) in incompleta
            situ = ("RAIS não entregue ou incompleta" if total == 0 and inc else
                    "Nenhum identificado" if total == 0 else "Só precários" if efet == 0 else "Com efetivo ou celetista")
            rcl, dtp, margem = fis.get((ano, c), (None, None, None))
            # custo do municipio so quando todo o quadro estavel tem salario-base levantado
            efc = [l for l in rem_por_ma.get((ano, c), []) if l["categoria"] in (CAT["E"], CAT["C"])]
            custos = [l["custo_anual_sem_encargos_rs"] for l in efc]
            custo = round(sum(custos), 2) if efc and all(x is not None for x in custos) else None
            conc, valor = pncp_de(ano, c)
            pref = [p for p in pref_proj(c) if sobrepoe(p.get("dt_inicial_prevista"), p.get("dt_final_prevista"), ano)]
            cg = cgu_resumo(c, lambda r: sobrepoe(r.get("inicio_vigencia"), r.get("fim_vigencia"), ano)) if cgu_ok else (None, None, None)
            ma_linhas.append({
                "ano": ano, "cod_ibge": c, "efetivos": n["E"], "celetistas": n["C"], "comissionados": n["M"], "temporarios": n["T"],
                "total_engenheiros": total, "situacao_quadro": situ, "rais_declaracao": "incompleta" if inc else "",
                "modalidades": ", ".join(sorted({v["modalidade"] for v in vs if "formação não confirmada" not in v["modalidade"]})),
                "rem_mediana_efetivos_rais": mediana_ponderada([(v["rem_total"], v["n"]) for v in vs if v["cat"] == "E"]),
                "rem_mediana_precarios_rais": mediana_ponderada([(v["rem_total"], v["n"]) for v in vs if v["cat"] in ("M", "T")]),
                "outros_nivel_superior_mediana": outros.get((ano, c), (None, None))[1],
                "outros_nivel_superior_n": outros.get((ano, c), (None, None))[0],
                "rcl": rcl, "dtp_pct_rcl": dtp, "faixa_lrf": faixa_lrf(dtp), "margem_ate_prudencial": margem,
                "obras_empenhadas": dca.get((ano, c)), "pncp_conc_eng": conc, "pncp_valor_eng": valor,
                "transf_especiais_invest": round(transf.get((ano, c), 0.0), 2),
                "obrasgov_pref_total": len(pref) if og_proj else None,
                "obrasgov_pref_execucao": sum(sit(p) == "execucao" for p in pref) if og_proj else None,
                "obrasgov_pref_paralisadas": sum(sit(p) in ("paralisada", "inacabada") for p in pref) if og_proj else None,
                "obrasgov_pref_valor_previsto": round(sum(num(p["valor_previsto"]) or 0 for p in pref), 2) if og_proj else None,
                "cgu_vigentes_n": cg[0], "cgu_vigentes_valor": cg[1], "cgu_vigentes_obras_n": cg[2],
                "custo_adequacao_sem_encargos": custo,
            })
    ma = {(l["ano"], l["cod_ibge"]): l for l in ma_linhas}

    # ---------- painel_municipios (retrato do ano mais recente, para a planilha) ----------
    mun_linhas = []
    for c, m in mun.items():
        a = ma[(ANO_ATUAL, c)]
        efet = a["efetivos"] + a["celetistas"]
        total = a["total_engenheiros"]
        vs = por_ma.get((ANO_ATUAL, c), [])
        modal = a["modalidades"].split(", ") if a["modalidades"] else []
        fontes = sorted({("Portal/lei/edital" if v["portal"] else f"RAIS {ANO_ATUAL}") for v in vs})
        anos_obras = [dca[(y, c)] for y in ANOS if (y, c) in dca]
        media5 = sum(anos_obras) / len(anos_obras) if anos_obras else None
        rcl, margem, custo = a["rcl"], a["margem_ate_prudencial"], a["custo_adequacao_sem_encargos"]
        cg = cgu_resumo(c, lambda r: (r.get("fim_vigencia") or "") >= HOJE) if cgu_ok else (None, None, None)
        pref = pref_proj(c)
        mun_linhas.append({
            "cod_ibge": c, "municipio": m["municipio"], "territorio": terr.get(c, ""), "porte": porte[c],
            "populacao": pop[c], "efetivos": a["efetivos"], "celetistas": a["celetistas"], "comissionados": a["comissionados"],
            "temporarios": a["temporarios"], "total_engenheiros": total,
            "pct_precario": round((a["comissionados"] + a["temporarios"]) / total * 100, 1) if total else None,
            "situacao_quadro": a["situacao_quadro"], "efetivos_por_10mil_hab": round(efet / pop[c] * 10000, 2) if pop[c] else None,
            "modalidades": "; ".join(modal), "n_modalidades": len(modal), "fonte_quadro": " + ".join(fontes),
            "rem_mediana_efetivos_rais": a["rem_mediana_efetivos_rais"], "rem_mediana_precarios_rais": a["rem_mediana_precarios_rais"],
            "outros_nivel_superior_mediana": a["outros_nivel_superior_mediana"], "outros_nivel_superior_n": a["outros_nivel_superior_n"],
            "rcl": rcl, "dtp_pct_rcl": a["dtp_pct_rcl"], "faixa_lrf": a["faixa_lrf"], "margem_ate_prudencial": margem,
            "obras_2025": a["obras_empenhadas"], "obras_media_2021_2025": media5, "anos_dca": len(anos_obras),
            "obras_por_habitante": round(media5 / pop[c], 2) if media5 is not None and pop[c] else None,
            "obras_por_efetivo": round(media5 / efet, 2) if media5 is not None and efet else None,
            "pncp_conc_eng": a["pncp_conc_eng"], "pncp_valor_eng": a["pncp_valor_eng"],
            "transf_especiais_invest": num(fiscal25.get(c, {}).get("transferencias_especiais_investimento_total")),
            "obrasgov_pref_total": len(pref) if og_proj else None,
            "obrasgov_pref_execucao": sum(sit(p) == "execucao" for p in pref) if og_proj else None,
            "obrasgov_pref_paralisadas": sum(sit(p) in ("paralisada", "inacabada") for p in pref) if og_proj else None,
            "obrasgov_pref_valor_previsto": round(sum(num(p["valor_previsto"]) or 0 for p in pref), 2) if og_proj else None,
            "cgu_vigentes_n": cg[0], "cgu_vigentes_valor": cg[1], "cgu_vigentes_obras_n": cg[2],
            "saneamento_tipo": (principal(c) or {}).get("tipo"), "saneamento_prestador": (principal(c) or {}).get("prestador"),
            "saneamento_empregados": soma_snis(c, "empregados"), "saneamento_despesa_pessoal": soma_snis(c, "despesa_pessoal"),
            "saneamento_investimento": soma_snis(c, "investimento"),
            "custo_adequacao_sem_encargos": custo,
            "custo_pct_rcl": round(custo / rcl * 100, 3) if custo and rcl else (0.0 if custo == 0 else None),
            "custo_pct_margem": round(custo / margem * 100, 1) if custo and margem and margem > 0 else None,
        })

    # ---------- serie: so RAIS, por municipio, ano, modalidade e vinculo ----------
    sr = defaultdict(int)
    for v in rais:
        sr[(v["ano"], v["cod_ibge"], v["modalidade"], v["cat"])] += v["n"]
    sr_linhas = [{"ano": a, "cod_ibge": c, "modalidade": mo, "categoria": CAT[k], "vinculos": n}
                 for (a, c, mo, k), n in sorted(sr.items())]
    serie = []
    for a in ANOS:
        for k in "ECMT":
            vs = [v for v in rais if v["ano"] == a and v["cat"] == k]
            serie.append({"ano": a, "categoria": CAT[k], "vinculos": sum(v["n"] for v in vs),
                          "municipios": len({v["cod_ibge"] for v in vs}),
                          "remuneracao_mediana_rs": mediana_ponderada([(v["rem_total"], v["n"]) for v in vs])})

    # ---------- empresas publicas e economia mista, por ano ----------
    emp_src = [dict(r, ano="2025") for r in ler_csv(P / "fonte_rais2025_empresas_publicas_engenharia.txt", "|")]
    emp_src += [r for r in ler_csv(P / "fonte_rais_empresas_publicas_engenharia_serie.txt", "|") if r["ano"] != "2025"]
    emp_linhas = []
    for r in emp_src:
        c, ano = r["cod_ibge"], int(r["ano"])
        if not conferir_cod(c, "empresas publicas"):
            continue
        eh_municipal = r["cnae"] == "36" and any(x["tipo"] in ("Empresa pública", "Sociedade de economia mista") for x in snis_mun.get(c, []))
        h = num(r["horas"])
        h = h if h and h >= 10 else 40.0
        rem = pos(r["rem_mediana"])
        if r["cat"] in ("M", "T"):
            fr = "Não se aplica (vínculo precário)"
        elif rem is None:
            fr = "Sem remuneração informada"
        else:
            fr = "Alcança o piso com a remuneração total (salário-base não levantado)" if rem >= piso(h, ano) else "Abaixo do piso (remuneração total)"
        emp_linhas.append({
            "ano": ano, "cod_ibge": c, "municipio": mun[c]["municipio"], "territorio": terr.get(c, ""), "porte": porte[c],
            "natureza": NAT_EMP[r["natureza"]], "ramo_atividade": CNAE_DIV.get(r["cnae"], "Divisão " + r["cnae"] + " da CNAE"),
            "modalidade": cbo[r["cbo"]], "categoria": CAT[r["cat"]], "vinculos": int(r["n"]), "remuneracao_total_rais_rs": rem,
            "jornada_horas": h, "frente_ao_piso": fr,
            "esfera": "Municipal (confirmada pelo SNIS)" if eh_municipal else "Não identificada (municipal, estadual ou federal)",
        })

    # ---------- conferencias ----------
    if len(mun_linhas) != 417:
        erros.append("painel_municipios nao tem 417 linhas")
    if len({l["cod_ibge"] for l in mun_linhas}) != 417:
        erros.append("codigos IBGE duplicados ou faltando em painel_municipios")
    if len(ma_linhas) != 417 * len(ANOS):
        erros.append("painel_municipios_ano nao tem 417 linhas por ano")
    for a in ANOS:
        soma_v = sum(v["n"] for v in vinc if v["ano"] == a)
        soma_m = sum(l["total_engenheiros"] for l in ma_linhas if l["ano"] == a)
        if soma_v != soma_m:
            erros.append(f"{a}: total de vinculos diverge entre quadro ({soma_v}) e municipios ({soma_m})")
        soma_r = sum(v["n"] for v in rais if v["ano"] == a)
        if soma_r != sum(s["vinculos"] for s in serie if s["ano"] == a) or soma_r != sum(s["vinculos"] for s in sr_linhas if s["ano"] == a):
            erros.append(f"{a}: serie diverge do detalhe da RAIS")
        if sum(1 for (y, _c) in fis if y == a) < 400:
            erros.append(f"{a}: RGF com menos de 400 municipios")
    for l in ma_linhas:
        if l["total_engenheiros"] != l["efetivos"] + l["celetistas"] + l["comissionados"] + l["temporarios"]:
            erros.append(f"soma das categorias diverge em {l['cod_ibge']} {l['ano']}")
    for l in rem_linhas:
        for k in ("salario_base_rs", "remuneracao_total_rais_rs", "custo_anual_sem_encargos_rs"):
            if l[k] is not None and l[k] < 0:
                erros.append(f"valor negativo em {l['municipio']} {l['ano']} {k}")
    if sum(l["vinculos"] for l in emp_linhas) != sum(int(r["n"]) for r in emp_src):
        erros.append("soma de vinculos de empresas publicas diverge da fonte")
    if erros:
        print("FALHAS NAS CONFERENCIAS:")
        for e in erros[:30]:
            print(" -", e)
        sys.exit(1)

    # ---------- gravacao ----------
    gravar("painel_municipios.csv", list(mun_linhas[0].keys()), mun_linhas)
    gravar("painel_municipios_ano.csv", list(ma_linhas[0].keys()), ma_linhas)
    san_linhas = []
    for c in sorted(snis_mun):
        for r in snis_mun[c]:
            emp = num(r["empregados"])
            dp = num(r["despesa_pessoal"])
            a = ma[(ANO_ATUAL, c)]
            san_linhas.append({
                "cod_ibge": c, "municipio": mun[c]["municipio"], "territorio": terr.get(c, ""), "porte": porte[c], "populacao": pop[c],
                "prestador": r["prestador"], "sigla": r["sigla"], "tipo_prestador": r["tipo"], "servico": r["servico"],
                "empregados": emp, "despesa_pessoal_rs": dp,
                "despesa_por_empregado_rs": round(dp / emp, 0) if dp and emp else None, "investimento_rs": num(r["investimento"]),
                "atendimento_agua_pct": num(r["atend_agua"]), "coleta_esgoto_pct": num(r["coleta_esgoto"]),
                "tratamento_esgoto_pct": num(r["trat_esgoto"]), "perdas_agua_pct": num(r["perda_agua"]),
                "receita_operacional_rs": num(r["receita_operacional"]),
                "engenheiros_efetivos_celetistas_municipio": a["efetivos"] + a["celetistas"], "ano_ref": 2022,
            })
    gravar("painel_saneamento.csv", list(san_linhas[0].keys()), san_linhas)
    emp_linhas.sort(key=lambda x: (-x["ano"], x["cod_ibge"], x["modalidade"]))
    gravar("painel_empresas_publicas.csv", list(emp_linhas[0].keys()), emp_linhas)
    rem_linhas.sort(key=lambda x: (-x["ano"], x["cod_ibge"], x["modalidade"], x["categoria"]))
    gravar("painel_remuneracao.csv", list(rem_linhas[0].keys()), rem_linhas)
    vinc_out = [{
        "ano": v["ano"], "cod_ibge": v["cod_ibge"], "municipio": mun[v["cod_ibge"]]["municipio"], "territorio": terr.get(v["cod_ibge"], ""),
        "porte": porte[v["cod_ibge"]], "modalidade": v["modalidade"], "categoria": CAT[v["cat"]], "orgao": v["orgao"],
        "vinculos": v["n"], "remuneracao_total_rais_rs": v["rem_total"], "salario_base_rs": v["salario_base"],
        "jornada_horas": v["horas"], "fonte": v["fonte"],
    } for v in sorted(vinc, key=lambda x: (-x["ano"], x["cod_ibge"], x["modalidade"], x["cat"]))]
    gravar("painel_vinculos.csv", list(vinc_out[0].keys()), vinc_out)
    gravar("painel_serie.csv", list(serie[0].keys()), serie)
    gravar("painel_serie_rais.csv", list(sr_linhas[0].keys()), sr_linhas)

    obras_fed = []
    for c, ids in og_mun.items():
        for i in ids:
            p = og_proj.get(i)
            if not p or not municipal.search(p.get("tomador", "") + " " + p.get("executor", "")):
                continue
            if sit(p) in ("paralisada", "inacabada", "cancelada", "execucao"):
                obras_fed.append({
                    "cod_ibge": c, "municipio": mun[c]["municipio"] if c in mun else "", "id_projeto": i, "nome": p["nome"],
                    "descricao": p["descricao"], "especie": p["especie"], "situacao": p["situacao"],
                    "valor_previsto_rs": num(p["valor_previsto"]), "tomador": p["tomador"], "executor": p["executor"],
                    "repassador": p["repassador"], "dt_inicial_prevista": p["dt_inicial_prevista"], "dt_final_prevista": p["dt_final_prevista"],
                    "motivo_informado": (og_par.get(i) or {}).get("justificativa", ""),
                    "data_situacao": (og_par.get(i) or {}).get("data", ""),
                })
    campos_og = ["cod_ibge", "municipio", "id_projeto", "nome", "descricao", "especie", "situacao", "valor_previsto_rs",
                 "tomador", "executor", "repassador", "dt_inicial_prevista", "dt_final_prevista", "motivo_informado", "data_situacao"]
    gravar("painel_obras_federais.csv", campos_og, obras_fed)

    refs = [("Mediana de salário de admissão de engenheiro no setor privado, BA, 2025 (Novo Caged)", 10302.0,
             "Base dos Dados br_me_caged.microdados_movimentacao; 2.707 admissões; quartis R$ 6.214 e R$ 12.903; jornada mediana 44h"),
            ("Mediana de salário de admissão de engenheiro no setor privado, BA, 2024 (Novo Caged)", 10500.0, "2.640 admissões; quartis R$ 5.500 e R$ 12.631"),
            ("Mediana de salário de admissão de engenheiro no setor privado, BA, 2023 (Novo Caged)", 7920.0, "2.219 admissões; quartis R$ 4.200 e R$ 11.220"),
            ("Mediana de salário de admissão de engenheiro no setor privado, BA, 2026 parcial (Novo Caged)", 10302.0, "794 admissões até o último mês publicado; quartis R$ 4.611 e R$ 13.601")]
    for a in sorted(SM):
        refs.append((f"Salário mínimo {a}", SM[a], "Valor vigente em dezembro" + (" (R$ 1.302 de janeiro a abril)" if a == 2023 else "")))
    for a in sorted(SM):
        refs.append((f"Piso Lei 4.950-A, 6h, {a}", piso(30, a), "6 SM"))
        refs.append((f"Piso Lei 4.950-A, 8h, {a}", piso(40, a), "8,5 SM"))
    refs += [("Base STF, 6h", piso(30, 2025, True), "ADPFs 53, 149 e 171; SM de fev/2022 = R$ 1.212"),
             ("Base STF, 8h", piso(40, 2025, True), "ADPFs 53, 149 e 171"),
             ("Fator 13,33", FATOR_13_33, "12 salários + 13º + 1/3 de férias"),
             ("Encargos patronais", "", "Não incluídos: parâmetro a definir pela diretoria")]
    gravar("painel_referencias.csv", ["referencia", "valor", "fonte_ou_nota"],
           [{"referencia": a, "valor": b, "fonte_ou_nota": c} for a, b, c in refs])
    for s in serie:
        print(f"    {s['ano']} {s['categoria']:<24} {s['vinculos']:>4} vínculos em {s['municipios']:>3} municípios")
    print("OK: conferencias passaram.")


if __name__ == "__main__":
    main()
