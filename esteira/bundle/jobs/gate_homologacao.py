"""Gate de homologação do Genie Agent: requisitos + benchmark com acurácia mínima.

Falha (e o job manda o e-mail de reprovação) se algum requisito não for atendido ou se a
acurácia ficar abaixo do limiar. Se passar, o job termina com sucesso e o e-mail vai para o
tech lead aprovar a ida para produção.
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
    ap.add_argument("--limiar", type=float, default=0.9)
    a = ap.parse_args()
    spark = SparkSession.builder.getOrCreate()
    w = WorkspaceClient()

    agente = lib.carregar_agente(w, a.space_id)
    reqs = lib.requisitos(spark, agente, a.catalogo, a.schema_dados, a.ambiente)
    falhas = [r for r in reqs if not r["ok"]]
    for r in reqs:
        print(("OK   " if r["ok"] else "FALHA") + f" {r['nome']}: {r['detalhe']}")

    bench = lib.benchmark(w, a.space_id)
    pct = round(100 * bench["acuracia"], 1)
    erradas = [p["pergunta"] for p in bench["perguntas"] if p["avaliacao"] != "GOOD"]
    print(f"Benchmark: {bench['num_correct']}/{bench['num_questions']} ({pct}%) em {bench['duracao_s']} s")

    aprovado = not falhas and bench["acuracia"] >= a.limiar
    if aprovado:
        msg = (f"Aprovado na homologação: benchmark {pct}% ({bench['num_correct']}/{bench['num_questions']}), "
               f"mínimo {int(a.limiar * 100)}%, e {len(reqs)} requisitos atendidos. Aguardando aprovação do tech lead.")
    else:
        partes = []
        if bench["acuracia"] < a.limiar:
            partes.append(f"benchmark {pct}% ({bench['num_correct']}/{bench['num_questions']}), abaixo do mínimo de {int(a.limiar * 100)}%")
        if falhas:
            partes.append("requisitos pendentes: " + "; ".join(r["nome"] for r in falhas))
        msg = "Reprovado na homologação: " + " e ".join(partes) + ". Perguntas erradas: " + " | ".join(erradas[:6])

    lib.registrar(spark, a.catalogo, a.schema_esteira, "gate_resultados", {
        "promocao_id": a.promocao_id, "ambiente": a.ambiente, "space_id": a.space_id, "aprovado": aprovado,
        "acuracia": bench["acuracia"], "num_correct": bench["num_correct"], "num_questions": bench["num_questions"],
        "mensagem": msg, "detalhes": {"requisitos": reqs, "benchmark": bench, "limiar": a.limiar},
    })
    print(msg)
    if not aprovado:
        raise RuntimeError(msg)


if __name__ == "__main__":
    main()
