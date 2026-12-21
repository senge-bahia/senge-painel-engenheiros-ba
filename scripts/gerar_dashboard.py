"""Gera o dashboard HTML (arquivo unico) com os dados de saida/painel/ embutidos.

Uso: python scripts/gerar_dashboard.py
Le: saida/painel/painel_*.csv e scripts/dashboard_template.html
Grava: saida/dashboard_417_municipios.html e copia em saida/_apoio_investigacao/dashboard_site_atualizado.html
Se a coleta dos convenios CGU nao estiver completa (417 municipios), as colunas CGU ficam fora do painel.
"""
import csv
import json
import math
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
P = RAIZ / "saida" / "painel"


def ler(nome):
    with open(P / nome, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f, delimiter=";"))


def conv(v):
    if v == "" or v is None:
        return None
    try:
        x = float(v)
    except ValueError:
        return v
    if math.isnan(x):
        return None
    return int(x) if x == int(x) and abs(x) < 1e15 else round(x, 2)


def tabela(nome, colunas=None, filtro=None, aparar=None):
    linhas = ler(nome)
    cab, corpo = linhas[0], linhas[1:]
    idx = [cab.index(c) for c in (colunas or cab)]
    cols = [cab[i] for i in idx]
    out = []
    for r in corpo:
        if filtro and not filtro(dict(zip(cab, r))):
            continue
        linha = [conv(r[i]) for i in idx]
        if aparar:
            for c, n in aparar.items():
                j = cols.index(c)
                if isinstance(linha[j], str) and len(linha[j]) > n:
                    linha[j] = linha[j][: n - 1].rstrip() + "…"
        out.append(linha)
    return {"cols": cols, "rows": out}


def mapa():
    """Converte a malha municipal do IBGE (qualidade minima) em caminhos SVG compactos, em unidades de 0,004 grau."""
    g = json.loads((P / "malha_ba_municipios.geojson").read_text(encoding="utf-8"))
    U, K, lon0, lat0 = 0.004, math.cos(math.radians(13.5)), -46.7, -8.4
    paths, xs, ys = {}, [], []
    for f in g["features"]:
        geo = f["geometry"]
        polis = [geo["coordinates"]] if geo["type"] == "Polygon" else geo["coordinates"]
        d = ""
        for poli in polis:
            for anel in poli:
                pts = []
                for lon, lat in anel:
                    q = (round((lon - lon0) * K / U), round((lat0 - lat) / U))
                    if not pts or q != pts[-1]:
                        pts.append(q)
                if len(pts) < 3:
                    continue
                xs += [q[0] for q in pts]
                ys += [q[1] for q in pts]
                d += "M%d %d" % pts[0] + "".join("l%d %d" % (b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])) + "z"
        paths[int(f["properties"]["codarea"])] = d
    pad = 6
    return {"vb": [min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad], "paths": paths}


def cgu_completo():
    f = P / "cgu_convenios_ba_feitos.txt"
    if f.exists() and len({l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip()}) >= 417:
        return True
    c = P / "cgu_convenios_ba.csv"  # coleta guardada no repositorio: completa se cobre os 417 municipios
    return c.exists() and len({r[0] for r in ler("cgu_convenios_ba.csv")[1:] if r}) >= 417


def main():
    cgu_ok = cgu_completo()
    mun = tabela("painel_municipios.csv", ["cod_ibge", "municipio", "territorio", "porte", "populacao", "saneamento_tipo",
                                           "saneamento_prestador", "saneamento_empregados", "saneamento_despesa_pessoal",
                                           "saneamento_investimento"])
    ma = tabela("painel_municipios_ano.csv")
    sem = {"modalidades"} | (set() if cgu_ok else {c for c in ma["cols"] if c.startswith("cgu_")})
    manter = [i for i, c in enumerate(ma["cols"]) if c not in sem]
    ma = {"cols": [ma["cols"][i] for i in manter], "rows": [[r[i] for i in manter] for r in ma["rows"]]}
    sr = tabela("painel_serie_rais.csv")
    rem = tabela("painel_remuneracao.csv", [
        "ano", "cod_ibge", "modalidade", "categoria", "orgao", "vinculos", "jornada_horas", "jornada_assumida_40h",
        "salario_base_rs", "remuneracao_total_rais_rs", "base_da_comparacao", "ano_referencia", "piso_lei_4950a_rs",
        "base_stf_rs", "mediana_outros_nivel_superior_rs", "mediana_engenheiros_mesmo_porte_rs", "classificacao",
        "custo_anual_sem_encargos_rs", "custo_tipo", "fonte"])
    obras = tabela("painel_obras_federais.csv",
                   ["cod_ibge", "id_projeto", "nome", "situacao", "valor_previsto_rs", "executor", "repassador", "dt_inicial_prevista",
                    "dt_final_prevista", "motivo_informado"],
                   filtro=lambda r: r["situacao"].lower().startswith(("paralis", "inacab", "cancel")),
                   aparar={"nome": 130, "executor": 60, "repassador": 60, "motivo_informado": 160})
    serie = tabela("painel_serie.csv")
    ref = tabela("painel_referencias.csv")
    san = tabela("painel_saneamento.csv")
    emp = tabela("painel_empresas_publicas.csv")
    dados = {"mun": mun, "ma": ma, "sr": sr, "rem": rem, "obras": obras, "serie": serie, "ref": ref, "san": san, "emp": emp,
             "mapa": mapa(), "meta": {"gerado_em": date.today().isoformat(), "cgu_completo": cgu_ok,
                                      "ano_rais": max(r[0] for r in ma["rows"])}}
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
    modelo = (RAIZ / "scripts" / "dashboard_template.html").read_text(encoding="utf-8")
    if "/*DADOS*/" not in modelo:
        raise SystemExit("placeholder /*DADOS*/ nao encontrado no modelo")
    html = modelo.replace("/*DADOS*/null", texto)
    import base64
    def _b64(nome, mime):
        return "data:" + mime + ";base64," + base64.b64encode((Path(__file__).parent / "assets" / nome).read_bytes()).decode()
    html = html.replace("/*LOGO_BRANCA*/", _b64("logo_branca_420.png", "image/png"))
    html = html.replace("/*LOGO_AZUL*/", _b64("logo_azul_420.png", "image/png"))
    html = html.replace("/*FAVICON*/", _b64("favicon_senge.webp", "image/webp"))
    saida = RAIZ / "saida" / "dashboard_417_municipios.html"
    saida.write_text(html, encoding="utf-8")
    copia = RAIZ / "saida" / "_apoio_investigacao" / "dashboard_site_atualizado.html"
    copia.parent.mkdir(parents=True, exist_ok=True)
    copia.write_text(html, encoding="utf-8")
    print(f"OK: {saida.name} {len(html)/1024:.0f} KB (dados {len(texto)/1024:.0f} KB; CGU {'incluido' if cgu_ok else 'fora (coleta incompleta)'})")


if __name__ == "__main__":
    main()
