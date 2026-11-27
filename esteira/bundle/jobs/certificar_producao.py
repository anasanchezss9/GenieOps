"""Certificação do Genie Agent em produção.

Roda depois do deploy em produção aprovado pelo tech lead: confere os requisitos, roda os
benchmarks como teste de fumaça e registra a certificação. O e-mail de sucesso do job avisa a
curadora e o tech lead.
"""

from __future__ import annotations

import argparse

from databricks.sdk import WorkspaceClient
from pyspark.sql import SparkSession

import esteira_lib as lib


def main():
    ap = argparse.ArgumentParser()
    for a in ("space-id", "promocao-id", "catalogo", "schema-dados", "schema-esteira", "ambiente"):
        ap.add_argument(f"--{a}", required=True)
    ap.add_argument("--aprovador", default="")
    ap.add_argument("--limiar", type=float, default=0.9)
    a = ap.parse_args()
    spark = SparkSession.builder.getOrCreate()
    w = WorkspaceClient()

    agente = lib.carregar_agente(w, a.space_id)
    reqs = lib.requisitos(spark, agente, a.catalogo, a.schema_dados, a.ambiente)
    bench = lib.benchmark(w, a.space_id)
    pct = round(100 * bench["acuracia"], 1)
    ok = all(r["ok"] for r in reqs) and bench["acuracia"] >= a.limiar
    msg = (f"Certificado em produção: benchmark {pct}% ({bench['num_correct']}/{bench['num_questions']}), aprovado por {a.aprovador or 'tech lead'}."
           if ok else f"Falha na certificação em produção: benchmark {pct}% ou requisitos pendentes.")
    lib.registrar(spark, a.catalogo, a.schema_esteira, "certificacoes", {
        "promocao_id": a.promocao_id, "ambiente": a.ambiente, "space_id": a.space_id, "aprovado": ok,
        "acuracia": bench["acuracia"], "num_correct": bench["num_correct"], "num_questions": bench["num_questions"],
        "mensagem": msg, "detalhes": {"requisitos": reqs, "benchmark": bench, "aprovador": a.aprovador},
    })
    print(msg)
    if not ok:
        raise RuntimeError(msg)


if __name__ == "__main__":
    main()
