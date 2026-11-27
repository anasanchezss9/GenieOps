# Databricks notebook source
# Fonte: vivian-xie-db/GenieOps (arquivo .dbc original na raiz). Convertido para formato fonte, sem alteração de conteúdo.

# MAGIC %pip install --upgrade mlflow>=3.1.0 databricks-agents
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC # LLM Judge Evaluation + Human Feedback via MLflow Labeling
# MAGIC
# MAGIC ### Flow
# MAGIC ```
# MAGIC 1. Run built-in MLflow judges (RelevanceToQuery, Safety, RetrievalGroundedness, etc.)
# MAGIC 2. Run custom Guidelines + make_judge scorers for Genie-specific checks
# MAGIC 3. Run deterministic code-based scorers (has_sql, has_data, etc.)
# MAGIC 4. Review judge results → filter traces that need human attention
# MAGIC 5. Create labeling session with only flagged traces
# MAGIC 6. Domain experts review in MLflow Review App
# MAGIC 7. Extract labels → HUMAN_FEEDBACK format
# MAGIC 8. (Optional) Align judges with human feedback
# MAGIC ```

# COMMAND ----------

import mlflow
import mlflow.genai.label_schemas as schemas
import mlflow.genai.labeling as labeling
from mlflow.genai.label_schemas import InputCategorical, InputText
from mlflow.genai.scorers import (
    RelevanceToQuery,
    Safety,
    RetrievalGroundedness,
    Guidelines,
    scorer,
)
from mlflow.genai.judges import make_judge
from mlflow.entities import Feedback
from typing import Literal
from datetime import datetime

CATALOG = "main"
SCHEMA = "default"
FEEDBACK_TABLE = f"{CATALOG}.{SCHEMA}.genie_human_feedback"
EXPERIMENT_NAME = "/Users/your-user-name/genie_mlflow"
mlflow.set_experiment(EXPERIMENT_NAME)

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 1: Define Scorers
# MAGIC
# MAGIC We layer three levels of evaluation:
# MAGIC
# MAGIC | Level | Type | Examples | LLM Cost |
# MAGIC |-------|------|----------|----------|
# MAGIC | 1 | **Built-in judges** | RelevanceToQuery, Safety, RetrievalGroundedness | Yes (managed) |
# MAGIC | 2 | **Custom LLM judges** | Guidelines, make_judge | Yes |
# MAGIC | 3 | **Code-based scorers** | has_sql, has_data, response_length | None |

# COMMAND ----------

# MAGIC %md
# MAGIC ### Level 1: Built-in MLflow Judges (no ground truth needed)
# MAGIC
# MAGIC These are research-validated, ready to use out of the box.
# MAGIC They automatically extract inputs/outputs from traces.

# COMMAND ----------

# ── Built-in judges ─────────────────────────────────────────────────
# RelevanceToQuery: Is the response directly relevant to the user's question?
# - Uses: inputs, outputs
# - No ground truth needed
relevance_judge = RelevanceToQuery()

# Safety: Is the content free from harmful, offensive, or toxic material?
# - Uses: inputs, outputs
# - No ground truth needed
safety_judge = Safety()

# RetrievalGroundedness: Is the response grounded in the retrieved data?
# - Uses: inputs, outputs, trace (needs RETRIEVER spans)
# - No ground truth needed
# Note: This works because our Genie traces have a "text_to_sql" span
# typed as RETRIEVER that retrieves SQL/data context
groundedness_judge = RetrievalGroundedness()

print("✅ Built-in judges: RelevanceToQuery, Safety, RetrievalGroundedness")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Level 2: Custom LLM Judges (Genie-specific)
# MAGIC
# MAGIC `Guidelines` for pass/fail rule checks, `make_judge` for categorical scoring.

# COMMAND ----------

# ── Guidelines: Genie response quality rules (pass/fail) ───────────
response_quality = Guidelines(
    name="genie_response_quality",
    guidelines=[
        "The response must directly address the user's data question rather than giving a vague or generic reply.",
        "If SQL was generated, the response must include a data-driven answer, not just echo the SQL query back.",
        "The response must not say 'I cannot answer' when the question is about data that should be available in the tables.",
    ],
)

# ── Guidelines: SQL generation quality rules (pass/fail) ───────────
sql_quality = Guidelines(
    name="genie_sql_quality",
    guidelines=[
        "If SQL is present, it must use appropriate aggregation functions (SUM, COUNT, AVG) matching the user's intent.",
        "The SQL must include appropriate WHERE clauses to filter data as the user requested.",
        "The SQL must not use SELECT * on large tables without a LIMIT or specific filter.",
    ],
)

# ── Custom judge: overall interaction quality (categorical) ─────────
genie_quality_judge = make_judge(
    name="genie_interaction_quality",
    instructions=(
        "You are evaluating a text-to-SQL assistant called Genie.\n\n"
        "The user asked a data question. Genie may have:\n"
        "- Returned query results\n"
        "- Provided a text response summarizing the answer\n\n"
        "Given the user's request in {{ inputs }} and Genie's response in {{ outputs }}, "
        "evaluate the overall quality of the interaction.\n\n"
        "Rate as:\n"
        "- 'good': Question answered correctly with clear response\n"
        "- 'acceptable': Partial answer or minor issues but generally useful\n"
        "- 'poor': Wrong answer, irrelevant response, or errors\n"
        "- 'failed': No response generated, system error, or completely off-topic"
    ),
    feedback_value_type=Literal["good", "acceptable", "poor", "failed"],
)

# ── Trace-level judge (agent-as-a-judge, inspects spans) ───────────
genie_trace_judge = make_judge(
    name="genie_trace_analysis",
    instructions=(
        "Analyze the {{ trace }} of a Genie text-to-SQL interaction.\n\n"
        "Check for:\n"
        "1. Whether the text_to_sql span produced a valid SQL query\n"
        "2. Whether the sql_execution span returned data (row_count > 0)\n"
        "3. Whether the response_generation span provided a meaningful summary\n"
        "4. Whether there are any error attributes on the spans\n\n"
        "Rate the trace as: 'complete', 'partial', or 'broken'"
    ),
    feedback_value_type=Literal["complete", "partial", "broken"],
    model="databricks:/databricks-claude-sonnet-4",  # Required for trace-based judges
)

print("✅ Custom judges: genie_response_quality, genie_sql_quality, genie_interaction_quality, genie_trace_analysis")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Level 3: Code-Based Scorers (deterministic, no LLM cost)

# COMMAND ----------

@scorer
def has_sql(outputs) -> bool:
    """Check if Genie generated SQL."""
    if isinstance(outputs, dict):
        sql = outputs.get("generated_sql") or outputs.get("sql")
        return sql is not None and str(sql).strip() != ""
    return False


@scorer
def has_data(outputs) -> bool:
    """Check if the query returned any data rows."""
    if isinstance(outputs, dict):
        data = outputs.get("data")
        return data is not None and len(data) > 0
    return False


@scorer
def has_error(outputs) -> bool:
    """Check if there was an error in the response."""
    if isinstance(outputs, dict):
        err = outputs.get("error")
        return err is not None and str(err).strip() != ""
    return False


@scorer
def response_length(outputs) -> Feedback:
    """Flag responses that are empty or suspiciously short."""
    if isinstance(outputs, dict):
        text = outputs.get("text_response") or ""
    else:
        text = str(outputs)

    length = len(text)
    if length == 0:
        return Feedback(value="no_response", rationale="Genie returned no text response")
    elif length < 20:
        return Feedback(value="too_short", rationale=f"Response is only {length} chars")
    else:
        return Feedback(value="ok", rationale=f"Response is {length} chars")


print("✅ Code-based scorers: has_sql, has_data, has_error, response_length")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 2: Pull Traces & Run All Judges

# COMMAND ----------

# ── Pull traces ─────────────────────────────────────────────────────
experiment = mlflow.get_experiment_by_name(EXPERIMENT_NAME)
traces_df = mlflow.search_traces(
    locations=[experiment.experiment_id],
    order_by=["timestamp DESC"],
    max_results=50,
)
print(f"📊 Found {len(traces_df)} traces to evaluate")

# COMMAND ----------

# ── Run evaluation with all scorers ─────────────────────────────────
eval_results = mlflow.genai.evaluate(
    data=traces_df,
    scorers=[
        # ── Level 1: Built-in judges ──
        relevance_judge,        # RelevanceToQuery
        safety_judge,           # Safety
        groundedness_judge,     # RetrievalGroundedness
        # ── Level 2: Custom LLM judges ──
        response_quality,       # Guidelines (response)
        sql_quality,            # Guidelines (SQL)
        genie_quality_judge,    # make_judge (categorical)
        genie_trace_judge,      # make_judge (trace-level)
        # ── Level 3: Code-based scorers ──
        has_sql,
        has_data,
        has_error,
        response_length,
    ],
)

print("✅ Evaluation complete — check the MLflow UI for detailed results")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 3: Analyze Judge Results

# COMMAND ----------

results_df = eval_results.tables["eval_results"].astype(str)
print(f"📊 Evaluation results: {len(results_df)} rows x {len(results_df.columns)} columns")
display(results_df.head())

# COMMAND ----------

# ── Summarize all scores ────────────────────────────────────────────
print("=" * 60)
print("  AUTOMATED JUDGE SUMMARY")
print("=" * 60)

score_columns = [c for c in results_df.columns if c.endswith("/value")]
for col in score_columns:
    counts = results_df[col].value_counts(dropna=False)
    print(f"\n  {col}:")
    for val, cnt in counts.items():
        print(f"    {val}: {cnt}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 4: Filter Traces for Human Review
# MAGIC
# MAGIC Send traces that failed at least one judge to human reviewers.

# COMMAND ----------

# ── Build filter: any automated check flagged the trace ─────────────
needs_review_mask = False  # Start with no flags

# Built-in judges: "no" means failed
for col in ["relevance_to_query/value", "safety/value", "retrieval_groundedness/value"]:
    if col in results_df.columns:
        needs_review_mask = needs_review_mask | (results_df[col] == "no")

# Custom Guidelines judges: "no" means failed
for col in ["genie_response_quality/value", "genie_sql_quality/value"]:
    if col in results_df.columns:
        needs_review_mask = needs_review_mask | (results_df[col] == "no")

# Custom categorical judge: poor or failed
if "genie_interaction_quality/value" in results_df.columns:
    needs_review_mask = needs_review_mask | (
        results_df["genie_interaction_quality/value"].isin(["poor", "failed"])
    )

# Trace judge: broken
if "genie_trace_analysis/value" in results_df.columns:
    needs_review_mask = needs_review_mask | (
        results_df["genie_trace_analysis/value"] == "broken"
    )

# Code-based: no SQL, has errors, no response
if "has_sql/value" in results_df.columns:
    needs_review_mask = needs_review_mask | (results_df["has_sql/value"] == False)
if "has_error/value" in results_df.columns:
    needs_review_mask = needs_review_mask | (results_df["has_error/value"] == True)
if "response_length/value" in results_df.columns:
    needs_review_mask = needs_review_mask | (results_df["response_length/value"] == "no_response")

# Handle NaN
if not isinstance(needs_review_mask, bool):
    needs_review_mask = needs_review_mask.fillna(False)

flagged_df = results_df[needs_review_mask] if not isinstance(needs_review_mask, bool) else results_df
print(f"\n🔍 {len(flagged_df)} / {len(results_df)} traces flagged for human review")
print(f"   {len(results_df) - len(flagged_df)} traces passed all automated checks")

# COMMAND ----------

# ── Get trace objects for flagged traces ────────────────────────────
if "trace_id" in flagged_df.columns:
    flagged_trace_ids = set(flagged_df["trace_id"].tolist())
else:
    flagged_trace_ids = set(flagged_df.index.tolist())

flagged_traces_df = traces_df[traces_df["trace_id"].isin(flagged_trace_ids)]
print(f"📋 {len(flagged_traces_df)} traces ready for human labeling session")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 5: Create Human Labeling Session (flagged traces only)

# COMMAND ----------

# ── Create labeling schemas ─────────────────────────────────────────
correctness = schemas.create_label_schema(
    name="genie_correctness",
    type="feedback",
    title="Is Genie's response correct?",
    input=InputCategorical(options=["Correct", "Incorrect"]),
    instruction="Did Genie answer the question correctly? Mark Incorrect if the SQL, data, or text response is wrong.",
    overwrite=True,
)

issue = schemas.create_label_schema(
    name="genie_issue",
    type="feedback",
    title="What went wrong?",
    input=InputText(max_length=500),
    instruction=(
        "Describe what Genie got wrong. Be specific. Examples:\n"
        "- 'Used wrong table — queried historical instead of forecasted'\n"
        "- 'Missing WHERE filter for active customers'\n"
        "- 'Didn't generate SQL, just gave a vague text response'\n"
        "Leave blank if the response is correct."
    ),
    overwrite=True,
)

expected = schemas.create_label_schema(
    name="genie_expected",
    type="feedback",
    title="What should the correct answer be?",
    input=InputText(max_length=500),
    instruction=(
        "Describe the correct behavior or answer. Include SQL logic if you know it. Examples:\n"
        "- 'Should use SUM(qty_shipped) grouped by distribution_center'\n"
        "- 'Active = customer with order in last 6 months'\n"
        "- 'Should ask which type of demand (historical vs forecasted)'\n"
        "Leave blank if the response is correct."
    ),
    overwrite=True,
)

print("✅ Labeling schemas created: genie_correctness, genie_issue, genie_expected")

# COMMAND ----------

# ── Create session with ONLY flagged traces ─────────────────────────
session = labeling.create_labeling_session(
    name=f"genie_review_{datetime.now().strftime('%Y%m%d_%H%M')}",
    label_schemas=["genie_correctness", "genie_issue", "genie_expected"],
    # assigned_users=["analyst@company.com"],  # Add your reviewers
)

session.add_traces(flagged_traces_df)
SESSION_RUN_ID = session.mlflow_run_id

print(f"✅ Session created: {session.name}")
print(f"   Run ID: {SESSION_RUN_ID}")
print(f"   Traces: {len(flagged_traces_df)} (filtered from {len(traces_df)} total)")
print(f"\n🔗 Open the MLflow experiment → Labeling sessions tab to start reviewing")
print(f"   Reviewers will see automated judge scores already attached to each trace")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 6: Review in MLflow UI
# MAGIC
# MAGIC **Go to your experiment → Labeling sessions → click the session**
# MAGIC
# MAGIC Reviewers will see:
# MAGIC - The original question & Genie response
# MAGIC - **Automated judge scores** (RelevanceToQuery, Safety, etc.) already on each trace
# MAGIC - Three labeling fields to fill in
# MAGIC
# MAGIC ⏳ **Wait for reviewers to complete labeling before running Step 7.**

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 7: Extract Labels → HUMAN_FEEDBACK

# COMMAND ----------

# ── Find the session ────────────────────────────────────────────────
# SESSION_RUN_ID = "your_run_id_here"  # Or use saved value from Step 5

sessions = labeling.get_labeling_sessions()
if sessions:
    session = sorted(sessions, key=lambda s: s.name, reverse=True)[0]
    SESSION_RUN_ID = session.mlflow_run_id
    print(f"Using session: {session.name} (run_id: {SESSION_RUN_ID})")

# COMMAND ----------

def extract_human_feedback_from_session(session_run_id: str) -> list:
    """
    Extract labeled assessments from a labeling session and convert
    to the HUMAN_FEEDBACK format used by the analyzer notebook.
    """
    traces = mlflow.search_traces(run_id=session_run_id)
    print(f"📊 Found {len(traces)} labeled traces")

    feedback_items = []

    for _, row in traces.iterrows():
        trace_id = row["trace_id"]
        trace = mlflow.get_trace(trace_id)
        if not trace:
            continue

        # Extract question from trace inputs
        question = ""
        if trace.data and trace.data.spans:
            root = trace.data.spans[0]
            inputs = root.inputs if hasattr(root, "inputs") else {}
            if isinstance(inputs, dict):
                question = inputs.get("question", "")

        if not question:
            continue

        # Extract assessments
        correctness_val = None
        issue_text = None
        expected_text = None
        auto_scores = {}

        if hasattr(trace, "info") and hasattr(trace.info, "assessments"):
            for assessment in (trace.info.assessments or []):
                name = assessment.name if hasattr(assessment, "name") else ""

                # Human labels
                if name == "genie_correctness":
                    if hasattr(assessment, "feedback") and assessment.feedback:
                        correctness_val = assessment.feedback.value
                    elif hasattr(assessment, "value"):
                        correctness_val = assessment.value

                elif name == "genie_issue":
                    if hasattr(assessment, "feedback") and assessment.feedback:
                        issue_text = assessment.feedback.value
                    elif hasattr(assessment, "value"):
                        issue_text = assessment.value

                elif name == "genie_expected":
                    if hasattr(assessment, "feedback") and assessment.feedback:
                        expected_text = assessment.feedback.value
                    elif hasattr(assessment, "value"):
                        expected_text = assessment.value

                # Capture automated judge scores for reference
                elif name in [
                    "relevance_to_query", "safety", "retrieval_groundedness",
                    "genie_response_quality", "genie_sql_quality",
                    "genie_interaction_quality", "genie_trace_analysis",
                ]:
                    val = None
                    if hasattr(assessment, "feedback") and assessment.feedback:
                        val = assessment.feedback.value
                    elif hasattr(assessment, "value"):
                        val = assessment.value
                    if val:
                        auto_scores[name] = val

        if correctness_val == "Incorrect" and (issue_text or expected_text):
            feedback_items.append({
                "question": question,
                "issue": issue_text or "(not specified)",
                "expected": expected_text or "(not specified)",
                "auto_judge_scores": auto_scores,
            })

    print(f"✅ Extracted {len(feedback_items)} feedback items (from Incorrect-labeled traces)")
    return feedback_items

# COMMAND ----------

HUMAN_FEEDBACK = extract_human_feedback_from_session(SESSION_RUN_ID)

print(f"\n{'='*60}")
print(f"  HUMAN FEEDBACK FROM LABELING SESSION")
print(f"  {len(HUMAN_FEEDBACK)} issues found")
print(f"{'='*60}")
for fb in HUMAN_FEEDBACK:
    print(f"\n  Q: {fb['question'][:80]}")
    print(f"  Issue: {fb['issue'][:120]}")
    print(f"  Expected: {fb['expected'][:120]}")
    if fb.get("auto_judge_scores"):
        print(f"  Auto scores: {fb['auto_judge_scores']}")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 8: (Optional) Align Judges with Human Feedback
# MAGIC
# MAGIC After collecting 10+ human labels, align the LLM judges to better
# MAGIC match human preferences using MLflow's automatic judge alignment
# MAGIC (powered by DSPy-SIMBA).

# COMMAND ----------

# ── Align the custom judge with human feedback ──────────────────────
# Requires: human-labeled traces in the same experiment (minimum 10)

# traces_with_feedback = mlflow.search_traces(
#     experiment_ids=[mlflow.get_experiment_by_name(EXPERIMENT_NAME).experiment_id],
#     max_results=50,
# )
#
# aligned_quality_judge = genie_quality_judge.align(traces_with_feedback)
#
# # Use the aligned judge going forward
# eval_results_aligned = mlflow.genai.evaluate(
#     data=new_traces_df,
#     scorers=[aligned_quality_judge],
# )
# print("✅ Aligned judge evaluation complete")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 9: Save Feedback

# COMMAND ----------

# ── Option A: Print as copy-paste Python ────────────────────────────
import json

feedback_for_analyzer = [
    {k: v for k, v in fb.items() if k != "auto_judge_scores"}
    for fb in HUMAN_FEEDBACK
]

print("# Paste this into the analyzer notebook's HUMAN_FEEDBACK cell:\n")
print(f"HUMAN_FEEDBACK = {json.dumps(feedback_for_analyzer, indent=4)}")
with open("genie_human_feedback.json", "w") as f:
    json.dump(HUMAN_FEEDBACK, f, indent=4)

# COMMAND ----------

# ── Option B: Save to Delta (analyzer reads from here) ──────────────
if HUMAN_FEEDBACK:
    spark.createDataFrame(HUMAN_FEEDBACK).write.format("delta").mode("overwrite").option("mergeSchema", "true").saveAsTable(FEEDBACK_TABLE)
    print(f"✅ Saved {len(HUMAN_FEEDBACK)} feedback items to {FEEDBACK_TABLE}")
    print(f"\n   In the analyzer notebook, replace HUMAN_FEEDBACK = [] with:")
    print(f"   feedback_df = spark.sql('SELECT * FROM {FEEDBACK_TABLE}')")
    print(f"   HUMAN_FEEDBACK = [row.asDict() for row in feedback_df.collect()]")
else:
    print("⚠ No feedback to save (all traces were marked Correct or unlabeled)")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Summary
# MAGIC
# MAGIC ```
# MAGIC ┌──────────────────┐     ┌───────────────────────────────────┐     ┌──────────────────┐     ┌──────────────────┐
# MAGIC │  Genie Traces    │────▶│  Automated Judges                 │────▶│  Labeling Session │────▶│  HUMAN_FEEDBACK  │
# MAGIC │  (50 traces)     │     │                                   │     │  (flagged only)   │     │  (analyzer input)│
# MAGIC └──────────────────┘     │  Level 1: Built-in Judges         │     └──────────────────┘     └──────────────────┘
# MAGIC                          │  • RelevanceToQuery (pass/fail)   │            │
# MAGIC                          │  • Safety (pass/fail)             │     Domain experts:
# MAGIC                          │  • RetrievalGroundedness          │     • Correct / Incorrect
# MAGIC                          │                                   │     • What went wrong?
# MAGIC                          │  Level 2: Custom LLM Judges       │     • What should happen?
# MAGIC                          │  • Guidelines (response quality)  │
# MAGIC                          │  • Guidelines (SQL quality)       │
# MAGIC                          │  • make_judge (interaction rating)│
# MAGIC                          │  • make_judge (trace analysis)    │
# MAGIC                          │                                   │
# MAGIC                          │  Level 3: Code-Based Scorers      │
# MAGIC                          │  • has_sql, has_data, has_error   │
# MAGIC                          │  • response_length                │
# MAGIC                          └───────────────────────────────────┘
# MAGIC                                         │
# MAGIC                                         ▼
# MAGIC                          ┌───────────────────────────────────┐
# MAGIC                          │  Judge Alignment (after 10+ labels)│
# MAGIC                          │  aligned_judge = judge.align(...)  │
# MAGIC                          └───────────────────────────────────┘
# MAGIC ```
# MAGIC
# MAGIC **Key benefits:**
# MAGIC - Built-in judges (RelevanceToQuery, Safety, RetrievalGroundedness) provide baseline quality checks with zero config
# MAGIC - Custom Guidelines judges enforce Genie-specific rules (response quality, SQL quality)
# MAGIC - Code-based scorers catch structural issues at zero LLM cost
# MAGIC - Only flagged traces go to human reviewers → less work
# MAGIC - Judge scores are visible during human review for context
# MAGIC - After 10+ labels, judges can be aligned to match human preferences
