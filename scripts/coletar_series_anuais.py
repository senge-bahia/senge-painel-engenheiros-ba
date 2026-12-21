"""Coleta as series anuais (de 2021 em diante) que alimentam o filtro Ano do painel.

Uso (a partir da raiz do repositorio):
  python scripts/coletar_series_anuais.py --so rgf  --anos 2021,2022,2023,2024
  python scripts/coletar_series_anuais.py --so pncp --anos 2021,2022,2023,2024,2025
  python scripts/coletar_series_anuais.py --so tg

Grava em saida/painel/ (e retoma de onde parou, pulando o que ja foi coletado):
  serie_rgf.csv         RGF Anexo 1 (RCL, despesa com pessoal, limites) por municipio e ano  - Siconfi
  serie_pncp.csv        concorrencias e concorrencias de engenharia por municipio e ano      - PNCP
  serie_transferegov.csv transferencias especiais (investimento e custeio) por municipio e ano - Transferegov
O ano de 2025 do RGF ja esta em saida/base_municipal.csv e a DCA de 5 anos em saida/siconfi_dca_obras_5anos.csv.
"""
import argparse
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coleta_dados_publicos_municipios_ba as c  # noqa: E402

P = Path(__file__).resolve().parent.parent / "saida" / "painel"
CAMPOS_RGF = ["cod_ibge", "exercicio", "periodicidade", "periodo", "rcl", "rcl_ajustada", "dtp_valor", "dtp_pct_rcl",
              "limite_alerta", "limite_prudencial", "limite_maximo", "margem_ate_prudencial"]
CAMPOS_PNCP = ["cod_ibge", "exercicio", "concorrencias", "concorrencias_engenharia", "valor_estimado_engenharia"]
CAMPOS_TG = ["cod_ibge", "exercicio", "investimento", "custeio"]


def feitos(caminho, chaves):
    if not caminho.exists():
        return set()
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        return {tuple(r[k] for k in chaves) for r in csv.DictReader(f, delimiter=";")}


def anexar(caminho, campos, linhas):
    novo = not caminho.exists()
    with open(caminho, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";", extrasaction="ignore")
        if novo:
            w.writeheader()
        w.writerows(linhas)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anos", default="2021,2022,2023,2024")
    ap.add_argument("--so", required=True, choices=["rgf", "pncp", "tg"])
    a = ap.parse_args()
    anos = [x.strip() for x in a.anos.split(",") if x.strip()]
    P.mkdir(parents=True, exist_ok=True)
    muns = c.municipios_ibge()

    if a.so == "rgf":
        arq = P / "serie_rgf.csv"
        ja = feitos(arq, ("cod_ibge", "exercicio"))
        for ano in anos:
            n = 0
            for i, m in enumerate(muns, 1):
                if (m["cod_ibge"], ano) in ja:
                    continue
                anexar(arq, CAMPOS_RGF, [c.rgf_municipio(m["cod_ibge"], ano)])
                n += 1
                if n % 25 == 0:
                    print(f"RGF {ano}: {i}/{len(muns)}", flush=True)
            print(f"RGF {ano} concluido", flush=True)
    elif a.so == "pncp":
        arq = P / "serie_pncp.csv"
        ja = {ano for _, ano in feitos(arq, ("cod_ibge", "exercicio"))}
        for ano in anos:
            if ano in ja:
                continue
            linhas = c.pncp_concorrencias(ano)
            # marca o ano como feito mesmo quando nenhum municipio apareceu
            anexar(arq, CAMPOS_PNCP, linhas or [{"cod_ibge": "0", "exercicio": ano, "concorrencias": 0,
                                                   "concorrencias_engenharia": 0, "valor_estimado_engenharia": 0}])
            print(f"PNCP {ano} concluido ({len(linhas)} municipios)", flush=True)
    else:
        nome_para_cod = {c.normaliza(m["municipio"]): m["cod_ibge"] for m in muns}
        saida = []
        for t in c.transferegov_especiais(nome_para_cod):
            anos_t = sorted({k.split("_")[1] for k in t if k != "cod_ibge"})
            for ano in anos_t:
                saida.append({"cod_ibge": t["cod_ibge"], "exercicio": ano,
                              "investimento": t.get(f"investimento_{ano}", 0), "custeio": t.get(f"custeio_{ano}", 0)})
        arq = P / "serie_transferegov.csv"
        if arq.exists():
            arq.unlink()
        anexar(arq, CAMPOS_TG, saida)
        print(f"Transferegov: {len(saida)} linhas", flush=True)


if __name__ == "__main__":
    main()
