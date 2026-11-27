# Databricks notebook source
# Fonte: vivian-xie-db/GenieOps (arquivo .dbc original na raiz). Convertido para formato fonte, sem alteração de conteúdo.

# MAGIC %pip install --upgrade databricks-sdk mlflow>=3.1.0
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. Vector Search Index & Lakebase Synced Tables
# MAGIC
# MAGIC This cell creates:
# MAGIC 1. **Vector Search Index** on `genie_conversations_bronze` for semantic retrieval of past questions/conversations
# MAGIC 2. **Lakebase Long-Term Memory** synced table for persistent knowledge (session context, recent turns, working state)
# MAGIC
# MAGIC ```
# MAGIC ┌─────────────────────────┐     ┌──────────────────────────┐
# MAGIC │ genie_conversations     │     │  Vector Search Index     │
# MAGIC │ _bronze (Delta)         │────▶│  (semantic search over   │
# MAGIC │                         │     │   user_question column)  │
# MAGIC └─────────────────────────┘     └──────────────────────────┘
# MAGIC
# MAGIC ┌─────────────────────────┐     
# MAGIC │ Delta: long_term        │     
# MAGIC │ _memory                 │     
# MAGIC │ - session context       │     
# MAGIC │ - recent turns          │     
# MAGIC │ - working state         │     
# MAGIC │ - TTL: 24h              │     
# MAGIC │         │               │     
# MAGIC │         ▼               │     
# MAGIC │  Lakebase Synced Table  │     
# MAGIC │  (low-latency Postgres) │     
# MAGIC └─────────────────────────┘
# MAGIC ```

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7a. Configuration

# COMMAND ----------

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.vectorsearch import (
    DeltaSyncVectorIndexSpecRequest,
    EmbeddingSourceColumn,
    PipelineType,
    VectorIndexType,
)
from databricks.sdk.service.database import (
    SyncedDatabaseTable,
    SyncedTableSpec,
    NewPipelineSpec,
    SyncedTableSchedulingPolicy,
)
import json, time, uuid
from datetime import datetime, timedelta

w = WorkspaceClient()

# Reuse config from earlier cells
CATALOG = "main"
SCHEMA = "default"
BRONZE_TABLE = f"{CATALOG}.{SCHEMA}.genie_conversations_bronze"

# Vector Search config
VS_ENDPOINT_NAME = "your-endpoint"
VS_INDEX_NAME = f"{CATALOG}.{SCHEMA}.genie_conversations_vs_index"
EMBEDDING_MODEL_ENDPOINT = "databricks-gte-large-en"

# Lakebase config — requires a Lakebase database catalog or instance
# Update these to match your Lakebase setup
LAKEBASE_CATALOG = "main"              # Your database catalog name for Lakebase synced table
LAKEBASE_SCHEMA = "default"
STORAGE_CATALOG = CATALOG              # Where staging tables are stored
STORAGE_SCHEMA = SCHEMA

DATABASE_INSTANCE = "your-instance-name"      # Your Lakebase database instance name
DATABASE_NAME = "your-database-name"          # Your Lakebase logical database name

# Delta source tables for memory
LONG_TERM_TABLE = f"{CATALOG}.{SCHEMA}.genie_conversations_bronze"

# Lakebase synced table names
LONG_TERM_SYNCED = f"{LAKEBASE_CATALOG}.{LAKEBASE_SCHEMA}.genie_conversations_bronze_synced"

print("Configuration:")
print(f"  Bronze table:         {BRONZE_TABLE}")
print(f"  VS index:             {VS_INDEX_NAME}")
print(f"  Long-term (Delta):    {LONG_TERM_TABLE}")
print(f"  Long-term (Synced):   {LONG_TERM_SYNCED}")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7b. Create Vector Search Endpoint (if not exists)

# COMMAND ----------

def get_or_create_vs_endpoint(endpoint_name):
    """Create a Vector Search endpoint if it doesn't already exist."""
    try:
        ep = w.vector_search_endpoints.get_endpoint(endpoint_name)
        print(f"✅ VS endpoint '{endpoint_name}' already exists (status: {ep.endpoint_status.state})")
        return ep
    except Exception:
        print(f"Creating VS endpoint '{endpoint_name}'...")
        ep = w.vector_search_endpoints.create_endpoint_and_wait(
            name=endpoint_name,
            endpoint_type="STANDARD",
        )
        print(f"✅ VS endpoint '{endpoint_name}' created")
        return ep

vs_endpoint = get_or_create_vs_endpoint(VS_ENDPOINT_NAME)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7c. Create Vector Search Index on Bronze Table
# MAGIC
# MAGIC Uses **Delta Sync** mode so the index auto-updates when new rows
# MAGIC are MERGEd into the bronze table. Embeds the `user_question` column
# MAGIC for semantic similarity search.

# COMMAND ----------

def get_or_create_vs_index(endpoint_name, index_name, source_table, embedding_endpoint):
    """Create a Delta Sync Vector Search index if it doesn't exist."""
    try:
        idx = w.vector_search_indexes.get_index(index_name)
        print(f"✅ VS index '{index_name}' already exists (status: {idx.status.ready})")
        return idx
    except Exception:
        pass

    print(f"Creating VS index '{index_name}'...")
    print(f"  Source table:       {source_table}")
    print(f"  Embedding column:   user_question")
    print(f"  Embedding endpoint: {embedding_endpoint}")

    idx = w.vector_search_indexes.create_index(
        name=index_name,
        endpoint_name=endpoint_name,
        primary_key="message_id",
        index_type=VectorIndexType.DELTA_SYNC,
        delta_sync_index_spec=DeltaSyncVectorIndexSpecRequest(
            source_table=source_table,
            pipeline_type=PipelineType.TRIGGERED,
            embedding_source_columns=[
                EmbeddingSourceColumn(
                    name="user_question",
                    embedding_model_endpoint_name=embedding_endpoint,
                )
            ],
            columns_to_sync=[
                "message_id",
                "conversation_id",
                "space_id",
                "user_question",
                "generated_sql",
                "genie_text_response",
                "sql_description",
                "feedback_rating",
                "query_result_row_count",
                "created_timestamp",
            ],
        ),
    )
    print(f"✅ VS index '{index_name}' created — syncing in background")
    return idx

vs_index = get_or_create_vs_index(
    VS_ENDPOINT_NAME, VS_INDEX_NAME, BRONZE_TABLE, EMBEDDING_MODEL_ENDPOINT
)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7d. Create Lakebase Synced Tables
# MAGIC They sync Delta source
# MAGIC tables into a Lakebase (Postgres) instance for **low-latency lookups**.
# MAGIC
# MAGIC Uses **TRIGGERED** sync mode — refreshes incrementally on demand.
# MAGIC Switch to `CONTINUOUS` for real-time sync at higher cost.
# MAGIC
# MAGIC **Prerequisites:**
# MAGIC - A Lakebase Provisioned instance must exist in your workspace
# MAGIC - The target catalog must be a database catalog, or you must specify
# MAGIC   `database_instance_name` and `logical_database_name` for standard catalogs

# COMMAND ----------

def get_or_create_synced_table(synced_table_name, source_table_name, primary_keys,
                                scheduling_policy=SyncedTableSchedulingPolicy.TRIGGERED,
                                timeseries_key=None,
                                database_instance_name=None,
                                logical_database_name=None):
    """Create a Lakebase synced table if it doesn't exist.

    Args:
        synced_table_name: Full 3-part name for the synced table (catalog.schema.table)
        source_table_name: Full 3-part name of the Delta source table
        primary_keys: List of primary key column names
        scheduling_policy: SNAPSHOT, TRIGGERED, or CONTINUOUS
        timeseries_key: Optional column for deduplication
        database_instance_name: Required for standard (non-database) catalogs
        logical_database_name: Required for standard (non-database) catalogs
    """
    try:
        st = w.database.get_synced_database_table(name=synced_table_name)
        status = st.data_synchronization_status
        state = status.detailed_state if status else "UNKNOWN"
        print(f"✅ Synced table '{synced_table_name}' already exists (state: {state})")
        return st
    except Exception:
        pass

    print(f"Creating synced table '{synced_table_name}'...")
    print(f"  Source:    {source_table_name}")
    print(f"  Keys:      {primary_keys}")
    print(f"  Sync mode: {scheduling_policy}")

    spec = SyncedTableSpec(
        source_table_full_name=source_table_name,
        primary_key_columns=primary_keys,
        scheduling_policy=scheduling_policy,
        new_pipeline_spec=NewPipelineSpec(
            storage_catalog=STORAGE_CATALOG,
            storage_schema=STORAGE_SCHEMA,
        ),
    )

    if timeseries_key:
        spec.timeseries_key = timeseries_key

    synced_table = SyncedDatabaseTable(
        name=synced_table_name,
        spec=spec,
    )

    # For standard (non-database) catalogs, set instance and database names
    if database_instance_name:
        synced_table.database_instance_name = database_instance_name
    if logical_database_name:
        synced_table.logical_database_name = logical_database_name

    st = w.database.create_synced_database_table(synced_table)
    print(f"✅ Synced table '{synced_table_name}' created — sync pipeline starting")
    return st


def wait_for_synced_table(synced_table_name, timeout_seconds=600, poll_interval=15):
    """Poll until the synced table reaches ONLINE state."""
    print(f"⏳ Waiting for '{synced_table_name}' to come online...")
    start = time.time()
    while time.time() - start < timeout_seconds:
        st = w.database.get_synced_database_table(name=synced_table_name)
        status = st.data_synchronization_status
        state = status.detailed_state if status else "UNKNOWN"
        msg = status.message if status else ""
        if state == "ONLINE":
            print(f"✅ '{synced_table_name}' is ONLINE")
            return st
        print(f"  ... state: {state} ({msg})")
        time.sleep(poll_interval)
    print(f"⚠ Timeout after {timeout_seconds}s. Current state: {state}")
    return None

# COMMAND ----------

# ── Create synced tables ────────────────────────────────────────────

# long-term memory synced table
long_term_synced = get_or_create_synced_table(
    synced_table_name=LONG_TERM_SYNCED,
    source_table_name=LONG_TERM_TABLE,
    primary_keys=["message_id"],
    scheduling_policy=SyncedTableSchedulingPolicy.TRIGGERED,
    database_instance_name=DATABASE_INSTANCE,  # Update this in cell 4 config
    logical_database_name=DATABASE_NAME,  # Update this in cell 4 config
)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7f. Helper Functions: Read/Write Memory & Similarity Search

# COMMAND ----------

def search_similar_questions(question_text, num_results=5, score_threshold=0.7):
    """Semantic search over past Genie questions using Vector Search.

    Uses the VS index's query_index method for direct querying.
    Returns matching past questions with their SQL, responses, and similarity scores.
    """
    results = w.vector_search_indexes.query_index(
        index_name=VS_INDEX_NAME,
        columns=[
            "message_id",
            "user_question",
            "generated_sql",
            "genie_text_response",
            "feedback_rating",
            "sql_description",
            "query_result_row_count",
            "created_timestamp",
        ],
        query_text=question_text,
        num_results=num_results,
        score_threshold=score_threshold,
    )

    if results and results.result and results.result.data_array:
        col_names = [c.name for c in results.manifest.columns]
        return [dict(zip(col_names, row)) for row in results.result.data_array]
    return []


def search_and_display(question_text, num_results=5, score_threshold=0.7):
    """Search similar questions and print formatted results."""
    print(f'🔍 Searching for: "{question_text}"\n')
    results = search_similar_questions(question_text, num_results, score_threshold)

    if not results:
        print("  No similar questions found above threshold.")
        return results

    for i, r in enumerate(results, 1):
        score = r.get("score", "N/A")
        print(f"  [{i}] (score: {score})")
        print(f"      Question:  {r.get('user_question', 'N/A')}")
        sql = r.get("generated_sql")
        if sql:
            print(f"      SQL:       {sql[:120]}...")
        resp = r.get("genie_text_response")
        if resp:
            print(f"      Response:  {resp[:120]}...")
        print(f"      Feedback:  {r.get('feedback_rating', 'N/A')}")
        print(f"      Rows:      {r.get('query_result_row_count', 'N/A')}")
        print()

    return results

# COMMAND ----------

# MAGIC %md
# MAGIC ### 7g. Example Usage

# COMMAND ----------

# ── Example: Search similar past questions ──────────────────────────
print("=== Semantic Search: Similar Past Questions ===")
try:
    results = search_and_display("Which store has the highest demand?", num_results=5, score_threshold=0.5)
except Exception as e:
    print(f"  ⚠ VS index may still be syncing: {e}")

print("\n=== Another Search ===")
try:
    results = search_and_display("What are the top forecasted raw material shortages?", num_results=3)
except Exception as e:
    print(f"  ⚠ {e}")
