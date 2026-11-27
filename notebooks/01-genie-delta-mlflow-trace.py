# Databricks notebook source
# Fonte: vivian-xie-db/GenieOps (arquivo .dbc original na raiz). Convertido para formato fonte, sem alteração de conteúdo.

# MAGIC %pip install --upgrade databricks-sdk mlflow>=3.1.0
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC # Delta-Based Incremental Genie Conversation Pipeline
# MAGIC
# MAGIC ### Architecture
# MAGIC ```
# MAGIC  Genie SDK                  Delta              Materialized View (Optional)
# MAGIC ┌──────────┐        ┌────────────────────┐      ┌─────────────────┐
# MAGIC │ Pull new │──────▶ │ genie_conversations│─────▶│ genie_summary   │
# MAGIC │ convos   │ MERGE  │ (Bronze)           │ MV   │ (Gold)          │
# MAGIC └──────────┘        └────────────────────┘      └─────────────────┘
# MAGIC                              │
# MAGIC                              │ read
# MAGIC                              ▼
# MAGIC                     ┌────────────────────┐
# MAGIC                     │ MLflow Traces       │
# MAGIC                     │ (only new rows)     │
# MAGIC                     └────────────────────┘
# MAGIC ```
# MAGIC
# MAGIC - **Bronze**: Raw conversations from Genie SDK → Delta via MERGE (dedup by message_id)
# MAGIC - **MLflow Traces**: Select untraced rows (_is_traced = FALSE) → logs MLflow traces
# MAGIC - **Gold**: (Optional) Materialized views for dashboards (feedback stats, daily volume, etc.)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 0. Config

# COMMAND ----------

import mlflow, json, time
from datetime import datetime
from databricks.sdk import WorkspaceClient
from mlflow.entities import SpanType
from pyspark.sql import functions as F
from pyspark.sql.types import *

w = WorkspaceClient()

SPACE_ID = "your-genie-space-id"
CATALOG = "main"
SCHEMA = "default"
BRONZE_TABLE = f"{CATALOG}.{SCHEMA}.genie_conversations_bronze"
CHECKPOINT_PATH = f"/tmp/genie_stream_checkpoint/{SPACE_ID[:8]}"
EXPERIMENT_NAME = f"/Users/{w.current_user.me().user_name}/genie_mlflow"

mlflow.set_experiment(EXPERIMENT_NAME)
print(f"Bronze table: {BRONZE_TABLE}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Create Bronze Table (once)

# COMMAND ----------

spark.sql(f"""
CREATE TABLE IF NOT EXISTS {BRONZE_TABLE} (
    space_id STRING,
    conversation_id STRING,
    message_id STRING,
    user_question STRING,
    generated_sql STRING,
    genie_text_response STRING,
    sql_description STRING,
    query_result_columns STRING,
    query_result_row_count INT,
    query_result_data STRING,
    feedback_rating STRING,
    error STRING,
    status STRING,
    created_timestamp LONG,
    ingested_at TIMESTAMP,
    _is_traced BOOLEAN
)
USING DELTA
TBLPROPERTIES (
    'delta.enableChangeDataFeed' = 'true'
)
""")

print(f"✅ Bronze table ready: {BRONZE_TABLE}")
print(f"   Change Data Feed enabled (for streaming reads)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Pull from Genie SDK → MERGE into Bronze
# MAGIC
# MAGIC This is the only place that calls the Genie API.
# MAGIC `MERGE` deduplicates by `message_id` — if a message already exists, it's skipped.
# MAGIC New messages are inserted. This makes the pull idempotent.

# COMMAND ----------

def extract_query_result(space_id, conversation_id, message_id, attachment_id):
    """
    Fetch query result data for a message attachment.
    Handles both data_array and data_typed_array response formats.
    Returns (columns, data_array, row_count) or (None, None, 0).
    """
    try:
        raw = w.genie.get_message_attachment_query_result(
            space_id=space_id,
            conversation_id=conversation_id,
            message_id=message_id,
            attachment_id=attachment_id,
        )
        stmt = raw.statement_response if hasattr(raw, "statement_response") else None
        if not stmt:
            if isinstance(raw, dict):
                stmt = raw.get("statement_response", raw)
            else:
                return None, None, 0

        # Extract schema/columns
        manifest = stmt.manifest if hasattr(stmt, "manifest") else (stmt.get("manifest") if isinstance(stmt, dict) else None)
        columns = []
        if manifest:
            schema = manifest.schema if hasattr(manifest, "schema") else (manifest.get("schema") if isinstance(manifest, dict) else None)
            if schema:
                cols_list = schema.columns if hasattr(schema, "columns") else (schema.get("columns", []) if isinstance(schema, dict) else [])
                for c in cols_list:
                    columns.append(c.name if hasattr(c, "name") else c.get("name", "?"))

        # Extract data
        result_obj = stmt.result if hasattr(stmt, "result") else (stmt.get("result") if isinstance(stmt, dict) else None)
        data_array = []
        if result_obj:
            da = result_obj.data_array if hasattr(result_obj, "data_array") else (result_obj.get("data_array") if isinstance(result_obj, dict) else None)
            if da:
                data_array = [list(row) for row in da]
            else:
                dta = result_obj.data_typed_array if hasattr(result_obj, "data_typed_array") else (result_obj.get("data_typed_array") if isinstance(result_obj, dict) else None)
                if dta:
                    for row in dta:
                        values = row.values if hasattr(row, "values") else (row.get("values", []) if isinstance(row, dict) else [])
                        parsed = []
                        for v in values:
                            if isinstance(v, dict):
                                parsed.append(next(iter(v.values()), None))
                            elif hasattr(v, "str"):
                                parsed.append(v.str)
                            else:
                                parsed.append(str(v))
                        data_array.append(parsed)

        row_count = len(data_array)
        return columns, data_array, row_count

    except Exception as e:
        if "404" in str(e) or "NOT_FOUND" in str(e):
            return None, None, 0  # Expired (>7 days)
        print(f"    ⚠ Query result error: {e}")
        return None, None, 0

# COMMAND ----------

def pull_conversations_to_dataframe(space_id, max_conversations=200):
    """Pull conversations from Genie SDK, return as Spark DataFrame.
    Now includes query_result_data from attachments."""
    convos_resp = w.genie.list_conversations(space_id=space_id, include_all=True)
    all_convos = convos_resp.conversations or []
    print(f"📦 {len(all_convos)} conversations in space, processing up to {max_conversations}")

    rows = []
    for convo in all_convos[:max_conversations]:
        try:
            msgs = w.genie.list_conversation_messages(space_id=space_id, conversation_id=convo.conversation_id)
            for msg in (msgs.messages or []):
                row = {
                    "space_id": space_id,
                    "conversation_id": convo.conversation_id,
                    "message_id": msg.message_id,
                    "user_question": msg.content or "",
                    "generated_sql": None,
                    "genie_text_response": None,
                    "sql_description": None,
                    "query_result_columns": None,
                    "query_result_row_count": 0,
                    "query_result_data": None,
                    "feedback_rating": None,
                    "error": None,
                    "status": str(msg.status) if hasattr(msg, "status") and msg.status else None,
                    "created_timestamp": msg.created_timestamp if hasattr(msg, "created_timestamp") and msg.created_timestamp else 0,
                    "ingested_at": datetime.now(),
                    "_is_traced": False,
                }

                if msg.attachments:
                    for att in msg.attachments:
                        if att.text and hasattr(att.text, "content"):
                            row["genie_text_response"] = att.text.content
                        if att.query:
                            row["generated_sql"] = att.query.query if hasattr(att.query, "query") else None
                            row["sql_description"] = att.query.description if hasattr(att.query, "description") else None

                            att_id = att.attachment_id if hasattr(att, "attachment_id") else None
                            if att_id and row["generated_sql"]:
                                cols, data, row_count = extract_query_result(
                                    space_id, convo.conversation_id, msg.message_id, att_id
                                )
                                if cols:
                                    row["query_result_columns"] = json.dumps(cols)
                                    row["query_result_data"] = json.dumps(data[:100])
                                    row["query_result_row_count"] = row_count

                if hasattr(msg, "feedback") and msg.feedback:
                    row["feedback_rating"] = str(msg.feedback.rating) if msg.feedback.rating else None
                if hasattr(msg, "error") and msg.error:
                    row["error"] = str(msg.error)

                if row["user_question"]:
                    rows.append(row)
        except Exception as e:
            pass

    if not rows:
        print("⚠ No records pulled")
        return None

    schema = StructType([
        StructField("space_id", StringType(), True),
        StructField("conversation_id", StringType(), True),
        StructField("message_id", StringType(), True),
        StructField("user_question", StringType(), True),
        StructField("generated_sql", StringType(), True),
        StructField("genie_text_response", StringType(), True),
        StructField("sql_description", StringType(), True),
        StructField("query_result_columns", StringType(), True),
        StructField("query_result_row_count", IntegerType(), True),
        StructField("query_result_data", StringType(), True),
        StructField("feedback_rating", StringType(), True),
        StructField("error", StringType(), True),
        StructField("status", StringType(), True),
        StructField("created_timestamp", LongType(), True),
        StructField("ingested_at", TimestampType(), True),
        StructField("_is_traced", BooleanType(), True),
    ])

    df = spark.createDataFrame(rows, schema=schema)
    print(f"✅ Pulled {len(rows)} records from SDK")
    with_data = sum(1 for r in rows if r["query_result_data"])
    print(f"   {with_data} records include query result data")
    return df

# COMMAND ----------

# ── Pull and MERGE ──────────────────────────────────────────────────
new_df = pull_conversations_to_dataframe(SPACE_ID)

if new_df:
    new_df.createOrReplaceTempView("genie_new_batch")

    merge_result = spark.sql(f"""
        MERGE INTO {BRONZE_TABLE} AS target
        USING genie_new_batch AS source
        ON target.message_id = source.message_id
        WHEN NOT MATCHED THEN
            INSERT *
    """)

    # Count what was actually inserted
    current_count = spark.sql(f"SELECT COUNT(*) AS cnt FROM {BRONZE_TABLE}").first()["cnt"]
    print(f"✅ MERGE complete. Bronze table now has {current_count} records")
else:
    print("⏭️  Nothing to merge")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Read New (Untraced) Rows → Log MLflow Traces
# MAGIC We use a simple batch query: read rows where `_is_traced = FALSE`,
# MAGIC trace them, then mark them as traced.

# COMMAND ----------

def log_single_trace(row):
    """Log one row from Bronze table as an MLflow trace.
    Now includes query result data in the sql_execution span."""
    question = row["user_question"]
    sql = row["generated_sql"]
    text_resp = row["genie_text_response"]
    error = row["error"]

    # Parse query result data if available
    result_data = None
    result_columns = None
    if row.get("query_result_data"):
        try:
            result_data = json.loads(row["query_result_data"])
        except (json.JSONDecodeError, TypeError):
            pass
    if row.get("query_result_columns"):
        try:
            result_columns = json.loads(row["query_result_columns"])
        except (json.JSONDecodeError, TypeError):
            pass

    with mlflow.start_span(
        name="genie_interaction", span_type=SpanType.CHAIN,
        attributes={
            "space_id": row["space_id"],
            "conversation_id": row["conversation_id"],
            "message_id": row["message_id"],
            "feedback_rating": row["feedback_rating"],
        },
    ) as root:
        root.set_inputs({"question": question})

        with mlflow.start_span(name="text_to_sql", span_type=SpanType.RETRIEVER) as s:
            s.set_inputs({"question": question})
            s.set_outputs({"generated_sql": sql or "(none)", "sql_description": row["sql_description"]})

        if sql:
            with mlflow.start_span(name="sql_execution", span_type=SpanType.TOOL) as s:
                s.set_inputs({"sql": sql})
                exec_output = {"row_count": row["query_result_row_count"] or 0}
                if result_columns:
                    exec_output["columns"] = result_columns
                if result_data and result_columns:
                    exec_output["data"] = [
                        dict(zip(result_columns, r)) for r in result_data[:20]
                    ]
                elif result_data:
                    exec_output["data"] = result_data[:20]
                s.set_outputs(exec_output)

        if text_resp:
            with mlflow.start_span(name="response_generation", span_type=SpanType.LLM) as s:
                s.set_inputs({"question": question})
                s.set_outputs({"response": text_resp})

        root.set_outputs({"text_response": text_resp, "generated_sql": sql, "error": error})

# COMMAND ----------

# ── Read untraced rows ──────────────────────────────────────────────
untraced_df = spark.sql(f"""
    SELECT * FROM {BRONZE_TABLE}
    WHERE _is_traced = FALSE AND user_question != ''
    ORDER BY created_timestamp
""")

untraced_rows = untraced_df.collect()
print(f"📊 {len(untraced_rows)} untraced rows to process")

if not untraced_rows:
    print("🟢 All rows already traced. Nothing to do.")

# COMMAND ----------

# ── Trace them ──────────────────────────────────────────────────────
if untraced_rows:
    traced_ids = []

    with mlflow.start_run(run_name=f"genie_trace_{datetime.now().strftime('%Y%m%d_%H%M')}"):
        mlflow.log_params({"space_id": SPACE_ID, "batch_size": len(untraced_rows)})

        for i, row in enumerate(untraced_rows):
            try:
                log_single_trace(row.asDict())
                traced_ids.append(row["message_id"])
            except Exception as e:
                print(f"  ⚠ {e}")

            if (i + 1) % 50 == 0:
                print(f"  Traced {i+1}/{len(untraced_rows)}")

    print(f"✅ Traced {len(traced_ids)} records")

    # ── Mark as traced in Bronze table ──────────────────────────────
    if traced_ids:
        ids_str = ",".join(f"'{mid}'" for mid in traced_ids)
        spark.sql(f"""
            UPDATE {BRONZE_TABLE}
            SET _is_traced = TRUE
            WHERE message_id IN ({ids_str})
        """)
        print(f"✅ Marked {len(traced_ids)} rows as traced")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## How It Works
# MAGIC
# MAGIC | Step | What | Idempotent? |
# MAGIC |------|------|-------------|
# MAGIC | `MERGE INTO bronze` | SDK → Delta. Dedup by `message_id`. | ✅ Same message never inserted twice |
# MAGIC | `SELECT WHERE _is_traced = FALSE` | Find new rows | ✅ Already-traced rows skipped |
# MAGIC | `UPDATE SET _is_traced = TRUE` | Mark as done | ✅ Won't re-trace |
# MAGIC
# MAGIC
# MAGIC ### Run Schedule
# MAGIC ```
# MAGIC Daily Workflow:
# MAGIC   1. Pull SDK → MERGE into Bronze
# MAGIC   2. Trace untraced rows → MLflow  
# MAGIC ```
