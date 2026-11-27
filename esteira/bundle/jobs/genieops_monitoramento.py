"""GenieOps em produção: etapas Coletar e Avaliar (adaptado dos notebooks 01 e 02 de vivian-xie-db/GenieOps).

1. Coletar: conversas do Genie Agent -> tabela bronze (MERGE por message_id) -> traces no MLflow
   com spans text_to_sql (RETRIEVER), sql_execution (TOOL) e response_generation (LLM).
2. Avaliar: mlflow.genai.evaluate com juízes prontos (relevância, segurança), Guidelines de
   qualidade da resposta e do SQL e scorers por código (tem SQL, tem dados, tem erro).
3. Resumo por execução numa tabela Delta, lida pelo app da esteira.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json

import mlflow
from databricks.sdk import WorkspaceClient
from mlflow.entities import SpanType
from pyspark.sql import SparkSession


def coletar(w, spark, space_id: str, tabela: str, limite: int = 200) -> int:
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {tabela} (space_id STRING, conversation_id STRING, message_id STRING,
        user_question STRING, generated_sql STRING, genie_text_response STRING, query_result_row_count INT,
        query_result_data STRING, feedback_rating STRING, error STRING, created_timestamp LONG, ingested_at TIMESTAMP,
        _is_traced BOOLEAN) TBLPROPERTIES ('delta.enableChangeDataFeed' = 'true')""")
    convs = (w.genie.list_conversations(space_id=space_id, include_all=True).conversations or [])[:limite]
    linhas = []
    for c in convs:
        for m in (w.genie.list_conversation_messages(space_id=space_id, conversation_id=c.conversation_id).messages or []):
            if not m.content:
                continue
            row = {"space_id": space_id, "conversation_id": c.conversation_id, "message_id": m.message_id,
                   "user_question": m.content, "generated_sql": None, "genie_text_response": None,
                   "query_result_row_count": 0, "query_result_data": None, "feedback_rating": None,
                   "error": str(m.error) if getattr(m, "error", None) else None,
                   "created_timestamp": int(m.created_timestamp or 0), "ingested_at": dt.datetime.now(), "_is_traced": False}
            for att in m.attachments or []:
                if att.text and getattr(att.text, "content", None):
                    row["genie_text_response"] = att.text.content
                if att.query and getattr(att.query, "query", None):
                    row["generated_sql"] = att.query.query
                    try:
                        res = w.genie.get_message_attachment_query_result(space_id=space_id, conversation_id=c.conversation_id,
                                                                          message_id=m.message_id, attachment_id=att.attachment_id)
                        data = (res.statement_response.result.data_array or []) if res.statement_response and res.statement_response.result else []
                        row["query_result_row_count"] = len(data)
                        row["query_result_data"] = json.dumps(data[:20], default=str)
                    except Exception:  # noqa: BLE001 - resultados expiram depois de alguns dias
                        pass
            if getattr(m, "feedback", None) and m.feedback.rating:
                row["feedback_rating"] = str(m.feedback.rating)
            linhas.append(row)
    if not linhas:
        return 0
    from pyspark.sql.types import BooleanType, IntegerType, LongType, StringType, StructField, StructType, TimestampType

    tipos = {"query_result_row_count": IntegerType(), "created_timestamp": LongType(), "ingested_at": TimestampType(), "_is_traced": BooleanType()}
    schema = StructType([StructField(c, tipos.get(c, StringType()), True) for c in linhas[0]])
    spark.createDataFrame(linhas, schema=schema).createOrReplaceTempView("genieops_lote")
    spark.sql(f"MERGE INTO {tabela} t USING genieops_lote s ON t.message_id = s.message_id WHEN NOT MATCHED THEN INSERT *")
    return len(linhas)


def rastrear(spark, tabela: str) -> int:
    rows = [r.asDict() for r in spark.sql(f"SELECT * FROM {tabela} WHERE _is_traced = FALSE ORDER BY created_timestamp").collect()]
    feitos = []
    for r in rows:
        with mlflow.start_span(name="genie_interaction", span_type=SpanType.CHAIN,
                               attributes={"space_id": r["space_id"], "message_id": r["message_id"], "feedback_rating": r["feedback_rating"]}) as root:
            root.set_inputs({"question": r["user_question"]})
            with mlflow.start_span(name="text_to_sql", span_type=SpanType.RETRIEVER) as s:
                s.set_inputs({"question": r["user_question"]})
                s.set_outputs({"generated_sql": r["generated_sql"] or "(sem SQL)"})
            if r["generated_sql"]:
                with mlflow.start_span(name="sql_execution", span_type=SpanType.TOOL) as s:
                    s.set_inputs({"sql": r["generated_sql"]})
                    s.set_outputs({"row_count": r["query_result_row_count"] or 0, "data": json.loads(r["query_result_data"] or "[]")})
            if r["genie_text_response"]:
                with mlflow.start_span(name="response_generation", span_type=SpanType.LLM) as s:
                    s.set_inputs({"question": r["user_question"]})
                    s.set_outputs({"response": r["genie_text_response"]})
            root.set_outputs({"text_response": r["genie_text_response"], "generated_sql": r["generated_sql"],
                              "data": json.loads(r["query_result_data"] or "[]"), "error": r["error"]})
        feitos.append(r["message_id"])
    if feitos:
        ids = ",".join(f"'{i}'" for i in feitos)
        spark.sql(f"UPDATE {tabela} SET _is_traced = TRUE WHERE message_id IN ({ids})")
    return len(feitos)


def avaliar(experiment_id: str) -> dict:
    from mlflow.genai.scorers import Guidelines, RelevanceToQuery, Safety, scorer

    @scorer
    def tem_sql(outputs) -> bool:
        return bool(isinstance(outputs, dict) and (outputs.get("generated_sql") or "").strip())

    @scorer
    def tem_dados(outputs) -> bool:
        return bool(isinstance(outputs, dict) and outputs.get("data"))

    @scorer
    def sem_erro(outputs) -> bool:
        return not (isinstance(outputs, dict) and (outputs.get("error") or "").strip())

    qualidade = Guidelines(name="qualidade_resposta", guidelines=[
        "A resposta deve responder diretamente à pergunta de dados do usuário, sem resposta vaga.",
        "Se houve SQL, a resposta deve trazer o resultado em dados, e não só repetir o SQL.",
    ])
    sql_ok = Guidelines(name="qualidade_sql", guidelines=[
        "Se houver SQL, ele deve usar a agregação certa (SUM, COUNT, AVG) para a intenção do usuário.",
        "O SQL deve aplicar os filtros pedidos pelo usuário (período, loja, canal, status).",
    ])
    traces = mlflow.search_traces(locations=[experiment_id], order_by=["timestamp DESC"], max_results=50)
    if len(traces) == 0:
        return {"n": 0, "juizes": {}}
    res = mlflow.genai.evaluate(data=traces, scorers=[RelevanceToQuery(), Safety(), qualidade, sql_ok, tem_sql, tem_dados, sem_erro])
    tab = res.tables["eval_results"]
    juizes = {}
    for col in tab.columns:
        if col.endswith("/value"):
            vals = [str(v).lower() for v in tab[col].tolist() if v is not None]
            if vals:
                ok = sum(v in ("yes", "true", "pass") for v in vals)
                juizes[col.split("/")[0]] = round(ok / len(vals), 3)
    return {"n": len(tab), "juizes": juizes, "run_id": res.run_id}


def main():
    ap = argparse.ArgumentParser()
    for a in ("space-id", "catalogo", "schema-esteira", "experimento"):
        ap.add_argument(f"--{a}", required=True)
    a = ap.parse_args()
    spark = SparkSession.builder.getOrCreate()
    w = WorkspaceClient()
    exp = mlflow.set_experiment(a.experimento)
    bronze = f"{a.catalogo}.{a.schema_esteira}.genieops_conversas_bronze"
    novos = coletar(w, spark, a.space_id, bronze)
    with mlflow.start_run(run_name=f"genieops_{dt.datetime.now():%Y%m%d_%H%M}"):
        rastreados = rastrear(spark, bronze)
    avaliacao = avaliar(exp.experiment_id)
    resumo = {"space_id": a.space_id, "executado_em": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None),
              "conversas_novas": novos, "traces_novos": rastreados, "avaliadas": avaliacao["n"],
              "juizes": json.dumps(avaliacao["juizes"]), "experimento": a.experimento}
    spark.sql(f"CREATE TABLE IF NOT EXISTS {a.catalogo}.{a.schema_esteira}.genieops_resumo (space_id STRING, executado_em TIMESTAMP, "
              "conversas_novas INT, traces_novos INT, avaliadas INT, juizes STRING, experimento STRING)")
    from pyspark.sql import Row

    spark.createDataFrame([Row(**resumo)]).write.mode("append").saveAsTable(f"{a.catalogo}.{a.schema_esteira}.genieops_resumo")
    print(json.dumps(resumo, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
