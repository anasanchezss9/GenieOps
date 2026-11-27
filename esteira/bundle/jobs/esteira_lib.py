"""Funções compartilhadas pelos jobs da esteira: requisitos, benchmark e registro em Delta."""

from __future__ import annotations

import datetime as dt
import json
import time

from databricks.sdk import WorkspaceClient

MIN_BENCHMARKS = 10
MIN_DESCRICAO = 30


def carregar_agente(w: WorkspaceClient, space_id: str) -> dict:
    d = w.api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}", query={"include_serialized_space": "true"})
    d["serialized"] = json.loads(d.get("serialized_space") or "{}")
    return d


def _texto(itens) -> str:
    return "".join("".join(i.get("content", [])) for i in itens or [])


def requisitos(spark, agente: dict, catalogo: str, schema_dados: str, ambiente: str) -> list[dict]:
    s = agente["serialized"]
    ins = s.get("instructions", {})
    tabelas = [t["identifier"] for t in s.get("data_sources", {}).get("tables", [])]
    bench = s.get("benchmarks", {}).get("questions", [])
    exemplos = ins.get("example_question_sqls", [])
    texto_json = agente.get("serialized_space") or ""
    out = []

    def add(rid, nome, ok, detalhe):
        out.append({"id": rid, "nome": nome, "ok": bool(ok), "detalhe": detalhe})

    desc = (agente.get("description") or "").strip()
    add("descricao", "Descrição do agente preenchida", len(desc) >= MIN_DESCRICAO, f"{len(desc)} caracteres (mínimo {MIN_DESCRICAO})")
    txt = _texto(ins.get("text_instructions"))
    add("instrucoes", "Instruções de negócio", len(txt.strip()) > 0, f"{len(txt)} caracteres de instruções")
    add("benchmarks", f"Pelo menos {MIN_BENCHMARKS} perguntas de benchmark", len(bench) >= MIN_BENCHMARKS, f"{len(bench)} perguntas")
    add("exemplos", "Exemplos de SQL", len(exemplos) >= 1, f"{len(exemplos)} exemplo(s)")
    prefixo = f"{catalogo}.{schema_dados}."
    fora = [t for t in tabelas if not t.startswith(prefixo)]
    vazou_dev = ambiente != "dev" and "bricksstore_dev" in texto_json
    add("ambiente", "Tabelas e SQL do ambiente certo", not fora and not vazou_dev,
        "ok" if not fora and not vazou_dev else f"fora do schema {schema_dados}: {fora or 'referência ao dev no SQL'}")
    nomes = [t.split(".")[-1] for t in tabelas]
    if nomes:
        lista = ", ".join(f"'{n}'" for n in nomes)
        sem_col = spark.sql(
            f"SELECT table_name, column_name FROM {catalogo}.information_schema.columns "
            f"WHERE table_schema = '{schema_dados}' AND table_name IN ({lista}) AND (comment IS NULL OR comment = '')").collect()
        sem_tab = spark.sql(
            f"SELECT table_name FROM {catalogo}.information_schema.tables "
            f"WHERE table_schema = '{schema_dados}' AND table_name IN ({lista}) AND (comment IS NULL OR comment = '')").collect()
        add("colunas", "Colunas descritas no Unity Catalog", not sem_col,
            "todas descritas" if not sem_col else f"{len(sem_col)} sem descrição: " + ", ".join(f"{r.table_name}.{r.column_name}" for r in sem_col[:5]))
        add("tabelas", "Tabelas descritas no Unity Catalog", not sem_tab,
            "todas descritas" if not sem_tab else "sem descrição: " + ", ".join(r.table_name for r in sem_tab))
    return out


def benchmark(w: WorkspaceClient, space_id: str, timeout_s: int = 1500) -> dict:
    base = f"/api/2.0/genie/spaces/{space_id}/eval-runs"
    eid = w.api_client.do("POST", base, body={})["eval_run_id"]
    t0 = time.time()
    while True:
        st = w.api_client.do("GET", f"{base}/{eid}")
        if st.get("eval_run_status") not in ("RUNNING", "PENDING", "QUEUED", "EVALUATING", None):
            break
        if time.time() - t0 > timeout_s:
            raise TimeoutError("O benchmark não terminou a tempo.")
        time.sleep(10)
    lista = w.api_client.do("GET", f"{base}/{eid}/results").get("eval_results") or []
    perguntas = []
    for it in lista:
        d = w.api_client.do("GET", f"{base}/{eid}/results/{it['result_id']}")
        actual = (d.get("actual_response") or [{}])[0].get("response")
        expected = (d.get("expected_response") or [{}])[0].get("response")
        perguntas.append({"pergunta": it.get("question"), "avaliacao": d.get("assessment"),
                          "motivos": d.get("assessment_reasons") or [], "sql_genie": actual, "sql_esperado": expected})
    perguntas.sort(key=lambda p: (p["avaliacao"] == "GOOD", p["pergunta"] or ""))
    n, ok = int(st.get("num_questions") or 0), int(st.get("num_correct") or 0)
    return {"eval_run_id": eid, "status": st.get("eval_run_status"), "num_questions": n, "num_correct": ok,
            "num_needs_review": int(st.get("num_needs_review") or 0), "acuracia": round(ok / n, 4) if n else 0.0,
            "duracao_s": round(time.time() - t0), "perguntas": perguntas}


def registrar(spark, catalogo: str, schema: str, tabela: str, linha: dict) -> None:
    from pyspark.sql import Row

    spark.sql(f"CREATE TABLE IF NOT EXISTS {catalogo}.{schema}.{tabela} (promocao_id STRING, ambiente STRING, space_id STRING, "
              "executado_em TIMESTAMP, aprovado BOOLEAN, acuracia DOUBLE, num_correct INT, num_questions INT, mensagem STRING, detalhes STRING)")
    row = Row(promocao_id=linha["promocao_id"], ambiente=linha["ambiente"], space_id=linha["space_id"],
              executado_em=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), aprovado=bool(linha["aprovado"]),
              acuracia=float(linha.get("acuracia") or 0), num_correct=int(linha.get("num_correct") or 0),
              num_questions=int(linha.get("num_questions") or 0), mensagem=linha["mensagem"],
              detalhes=json.dumps(linha.get("detalhes") or {}, ensure_ascii=False))
    spark.createDataFrame([row]).write.mode("append").saveAsTable(f"{catalogo}.{schema}.{tabela}")
