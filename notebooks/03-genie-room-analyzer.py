# Databricks notebook source
# Fonte: vivian-xie-db/GenieOps (arquivo .dbc original na raiz). Convertido para formato fonte, sem alteração de conteúdo.

# MAGIC %pip install --upgrade databricks-sdk litellm==1.81.13 mlflow>=3.1.0
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC # Genie Room Accuracy Analyzer & Recommendation Engine
# MAGIC
# MAGIC This notebook **audits an existing Genie space** and generates actionable
# MAGIC  recommendations to improve accuracy, based on the
# MAGIC  [Databricks best practices](https://docs.databricks.com/aws/en/genie/best-practices).
# MAGIC
# MAGIC ### What it does
# MAGIC  1. **Collects human feedback** — the primary driver of recommendations
# MAGIC  2. **Extracts** the full Genie space config (tables, instructions, example SQL, joins)
# MAGIC  3. **Pulls** conversation history — user questions, generated SQL, feedback (👍/👎)
# MAGIC  4. **Inspects** Unity Catalog table metadata (column names, descriptions, comments)
# MAGIC  5. **Analyzes** everything with an LLM, heavily weighted toward human feedback
# MAGIC
# MAGIC ### Output
# MAGIC  A structured report with human-feedback-driven recommendations:
# MAGIC  - **Per-issue fix plans** for every piece of human feedback
# MAGIC  - Gap analysis (what's missing vs. best practices)
# MAGIC  - Specific instructions, SQL expressions, example queries to add
# MAGIC  - Suggested column descriptions and synonyms
# MAGIC  - Prioritized action items

# COMMAND ----------

# MAGIC %md
# MAGIC ## 0. Configuration

# COMMAND ----------

from databricks.sdk import WorkspaceClient
import json, litellm, mlflow
from datetime import datetime
from mlflow.entities import SpanType

w = WorkspaceClient()
SPACE_ID = ""
UC_SCHEMA = "main.default"  # Unity Catalog schema for prompt registry catalog.schema
ANALYSIS_LLM = "databricks/databricks-claude-opus-4-6"
MAX_CONVERSATIONS = 50
EXPERIMENT_NAME = f"/Users/{w.current_user.me().user_name}/genie_analyzer"

mlflow.set_experiment(EXPERIMENT_NAME)
print(f"MLflow experiment: {EXPERIMENT_NAME}")
print(f"Analyzing Genie space: {SPACE_ID}")

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 1: Human Feedback Collection (PRIMARY INPUT)
# MAGIC
# MAGIC ### Feedback schema
# MAGIC | Field | Required | Description |
# MAGIC |---|---|---|
# MAGIC | `question` | ✅ | What the user asked Genie |
# MAGIC | `issue` | ✅ | What went wrong |
# MAGIC | `expected` | ✅ | What the correct answer/behavior should be |
# MAGIC
# MAGIC #### Human feedback should be either provided directly or loaded from a prior SME review app labeling session, where it is stored as genie_human_feedback.json.

# COMMAND ----------

import json
HUMAN_FEEDBACK = [
    {
        "question": "What was our revenue last quarter?",
        "issue": "Genie used calendar quarter instead of fiscal quarter.",
        "expected": "Should filter on fiscal Q (Apr-Jun, Jul-Sep, etc.)."
    },
    {
        "question": "Show me active customers",
        "issue": "Genie returned all customers. It doesn't know what 'active' means for us.",
        "expected": "'Active' = customer with at least one order in the last 6 months.",
    },
]


# with open("genie_human_feedback.json", "r") as f:    
#     HUMAN_FEEDBACK = json.load(f)

# COMMAND ----------

# MAGIC %md
# MAGIC ---
# MAGIC ## Step 2: Extract Genie Space Configuration

# COMMAND ----------

# ── Get the full space config via API ───────────────────────────────
space = w.genie.get_space(space_id=SPACE_ID, include_serialized_space=True)
space_meta = {
    "title": space.title,
    "description": space.description or "(no description)",
    "space_id": space.space_id,
}
config = json.loads(space.serialized_space) if space.serialized_space else {}

# ── Parse data sources ──────────────────────────────────────────────
tables = config.get("data_sources", {}).get("tables", [])
metric_views = config.get("data_sources", {}).get("metric_views", [])
print(f"Space: {space_meta['title']}")
print(f"Description: {space_meta['description']}")
print(f"Tables: {len(tables)}")
for t in tables:
    desc = t.get("description", [])
    desc_txt = desc[0][:60] if isinstance(desc, list) and desc else "(none)"
    print(f"  📁 {t['identifier']} — desc: {desc_txt}")
print(f"Metric views: {len(metric_views)}")
for mv in metric_views:
    print(f"  📊 {mv['identifier']}")

# ── Parse instructions ──────────────────────────────────────────────
instructions = config.get("instructions", {})
text_instructions = instructions.get("text_instructions", [])
example_sqls = instructions.get("example_question_sqls", [])
sql_functions = instructions.get("sql_functions", [])

print(f"\nText instructions: {len(text_instructions)}")
for inst in text_instructions:
    content = inst.get("content", []) if isinstance(inst, dict) else []
    print(f"  {(' '.join(content))[:120]}...")

print(f"Example SQL queries: {len(example_sqls)}")
for eq in example_sqls:
    q = eq.get("question", [])
    print(f"  Q: {q[0][:80] if isinstance(q, list) and q else '?'}")

print(f"SQL functions: {len(sql_functions)}")
for sf in sql_functions:
    print(f"  📎 {sf.get('identifier', '?')}")

# ── Parse join_specs ────────────────────────────────────────────────
join_specs = instructions.get("join_specs", [])
print(f"\nJoin specs: {len(join_specs)}")
for j in join_specs:
    left = j.get("left", {}).get("identifier", "?")
    right = j.get("right", {}).get("identifier", "?")
    sql = j.get("sql", [])
    sql_txt = sql[0][:60] if isinstance(sql, list) and sql else "?"
    print(f"  {left} → {right} ON {sql_txt}")

# ── Parse sql_snippets ──────────────────────────────────────────────
# API schema:
#   filters:     [{id, display_name, sql}]
#   expressions: [{id, alias, sql}]
#   measures:    [{id, alias, sql}]
sql_snippets_obj = instructions.get("sql_snippets", {})
if not isinstance(sql_snippets_obj, dict):
    sql_snippets_obj = {}
snippet_filters = sql_snippets_obj.get("filters", [])
snippet_expressions = sql_snippets_obj.get("expressions", [])
snippet_measures = sql_snippets_obj.get("measures", [])
total_snippets = len(snippet_filters) + len(snippet_expressions) + len(snippet_measures)

print(f"\nSQL snippets: {total_snippets} total")
print(f"  Filters ({len(snippet_filters)}):")  # use display_name
for s in snippet_filters:
    print(f"    - \"{s.get('display_name', '?')}\" → {s.get('sql', ['?'])}")
print(f"  Expressions ({len(snippet_expressions)}):")  # use alias
for s in snippet_expressions:
    print(f"    - alias={s.get('alias', '?')} → {s.get('sql', ['?'])}")
print(f"  Measures ({len(snippet_measures)}):")  # use alias
for s in snippet_measures:
    print(f"    - alias={s.get('alias', '?')} → {s.get('sql', ['?'])}")

# ── Parse sample questions ──────────────────────────────────────────
sample_qs = config.get("config", {}).get("sample_questions", [])
print(f"\nSample questions: {len(sample_qs)}")
for sq in sample_qs:
    q = sq.get("question", [])
    print(f"  - {q[0][:80] if isinstance(q, list) and q else '?'}")

# ── Parse benchmarks ───────────────────────────────────────────────
# API schema: {questions: [{id, question: [str], answer: [{format, content: [str]}]}]}
benchmarks = config.get("benchmarks", {}).get("questions", [])
print(f"\nBenchmark questions: {len(benchmarks)}")
for bm in benchmarks:
    q = bm.get("question", [])
    q_txt = q[0][:60] if isinstance(q, list) and q else "?"
    answers = bm.get("answer", [])
    has_sql = any(a.get("format") == "SQL" for a in answers) if answers else False
    print(f"  - {q_txt} {'✅ has SQL' if has_sql else '❌ no SQL'}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 3: Pull Conversation History & API Feedback

# COMMAND ----------

convos_resp = w.genie.list_conversations(space_id=SPACE_ID, include_all=True)
all_convos = convos_resp.conversations or []
print(f"Total conversations found: {len(all_convos)}")

conversation_data = []
analyzed = 0
for convo in all_convos[:MAX_CONVERSATIONS]:
    try:
        msgs_resp = w.genie.list_conversation_messages(
            space_id=SPACE_ID, conversation_id=convo.conversation_id)
        for msg in (msgs_resp.messages or []):
            entry = {
                "conversation_id": convo.conversation_id,
                "message_id": msg.message_id,
                "user_question": msg.content or "",
                "generated_sql": None, "feedback": None, "error": None,
            }
            if msg.attachments:
                for att in msg.attachments:
                    if att.query:
                        entry["generated_sql"] = att.query.query
                    if att.text:
                        entry["genie_text_response"] = att.text.content
            if msg.feedback:
                entry["feedback"] = str(msg.feedback.rating) if msg.feedback.rating else None
            if msg.error:
                entry["error"] = str(msg.error)
            if entry["user_question"]:
                conversation_data.append(entry)
        analyzed += 1
    except Exception as e:
        print(f"  ⚠ Skipped conversation {convo.id}: {e}")

print(f"Analyzed {analyzed} conversations, extracted {len(conversation_data)} Q&A pairs")

# COMMAND ----------

total = len(conversation_data)
positive = sum(1 for c in conversation_data if c["feedback"] and "POSITIVE" in str(c["feedback"]))
negative = sum(1 for c in conversation_data if c["feedback"] and "NEGATIVE" in str(c["feedback"]))
errors = sum(1 for c in conversation_data if c["error"])
no_sql = sum(1 for c in conversation_data if not c["generated_sql"] and not c["error"])

print("📊 API Feedback Summary:")
print(f"  Total: {total} | 👍 {positive} | 👎 {negative} | ❌ {errors} | 🔇 No SQL: {no_sql}")
if (positive + negative) > 0:
    print(f"  Accuracy: {positive/(positive+negative)*100:.1f}%")

negative_qs = [c for c in conversation_data if c["feedback"] and "NEGATIVE" in str(c["feedback"])]
error_qs = [c for c in conversation_data if c["error"]]

print(f"\n👎 Negative feedback ({len(negative_qs)}):")
for q in negative_qs[:15]:
    print(f"  Q: {q['user_question'][:80]}")
    if q["generated_sql"]:
        print(f"     SQL: {q['generated_sql'][:100]}...")
    print()

print(f"❌ Errors ({len(error_qs)}):")
for q in error_qs[:10]:
    print(f"  Q: {q['user_question'][:80]}")
    print(f"     Error: {q['error'][:100]}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 4: Inspect Unity Catalog Table Metadata

# COMMAND ----------

table_metadata = {}
for tbl in tables + metric_views:
    full_name = tbl["identifier"]
    try:
        cols = spark.sql(f"DESCRIBE TABLE {full_name}").collect()
        table_comment = ""
        try:
            ext = spark.sql(f"DESCRIBE TABLE EXTENDED {full_name}").collect()
            for row in ext:
                if row["col_name"] == "Comment":
                    table_comment = row["data_type"] or ""
        except:
            pass
        table_metadata[full_name] = {
            "table_comment": table_comment,
            "genie_description": tbl.get("description", ""),
            "columns": [
                {"name": row["col_name"], "type": row["data_type"], "comment": row["comment"] or ""}
                for row in cols if not row["col_name"].startswith("#")
            ],
        }
        n_cols = len(table_metadata[full_name]["columns"])
        n_desc = sum(1 for c in table_metadata[full_name]["columns"] if c["comment"])
        print(f"  {full_name}: {n_cols} cols, {n_desc} described ({n_desc/n_cols*100:.0f}%)" if n_cols else f"  {full_name}: 0 cols")
    except Exception as e:
        print(f"  ⚠ Could not describe {full_name}: {e}")
        table_metadata[full_name] = {"error": str(e)}

# COMMAND ----------

BEST_PRACTICES_REFERENCE = """
## DATABRICKS GENIE BEST PRACTICES REFERENCE
Source: https://docs.databricks.com/aws/en/genie/best-practices

### Core Principles
1. PROVIDE CONCISE, FOCUSED DATASETS: Resolve column ambiguities and pre-join or de-normalize
   tables using views or metric views. Simplified datasets improve accuracy.
2. PRIORITIZE SQL EXPRESSIONS AND EXAMPLE SQL OVER TEXT INSTRUCTIONS: Use SQL expressions to
   define business semantics (metrics, filters, dimensions). Use example SQL to teach Genie
   complex query patterns. Reserve text instructions for general guidance only.
3. WRITE CLEAR, SPECIFIC TEXT INSTRUCTIONS: Avoid vague instructions. Instead of "Ask
   clarification questions when asked about sales," write: "When users ask about sales metrics
   without specifying product name or sales channel, ask: To proceed with sales analysis,
   specify your product name and sales channel."
4. AVOID CONFLICTING INSTRUCTIONS: Ensure consistency across all instruction types. If text
   instructions say round to 2 decimal places, example SQL must also round to 2 decimal places.

### Clarification Questions
Structure clarification instructions with these components:
- TRIGGER CONDITION: "When users ask about X topic..."
- MISSING DETAILS: "...but don't include Y details..."
- REQUIRED ACTION: "...you must ask a clarification question first..."
- EXAMPLE CLARIFICATION: "Please specify..."
Place clarification instructions at the END of general instructions.

---

## METRIC VIEWS REFERENCE
Sources:
- https://docs.databricks.com/aws/en/metric-views/create/


### When to Recommend Metric Views
Recommend metric views when:
- Multiple tables need pre-joining to answer common questions (reduces Genie's table count)
- Business terms like "revenue", "churn rate", "active customers" need standardized definitions
- Complex measures (ratios, distinct counts) can't be safely re-aggregated in standard views
- Users ask the same KPI grouped by different dimensions (region, month, product, etc.)
- The space has >5 tables that could be simplified

### Core Components
- SOURCE: A table, view, SQL query, or another metric view
- DIMENSIONS: Categorical attributes for grouping/filtering (e.g., Order Month, Status, Region)
- MEASURES: Aggregations using functions like SUM(), COUNT(), AVG(). Must use MEASURE() function in queries.
- FILTERS: Persistent WHERE-like conditions applied to all queries

### SQL Syntax to Create
```sql
CREATE OR REPLACE VIEW <catalog.schema.view_name>
WITH METRICS
LANGUAGE YAML
AS $$
  version: 1.1
  comment: "Description of the metric view"
  source: <catalog.schema.table_name>
  filter: <optional_filter_condition>
  dimensions:
    - name: <Dimension Name>
      expr: <SQL expression>
      comment: "Optional description"
    - name: <Another Dimension>
      expr: CASE WHEN col = 'A' THEN 'Label A' ELSE 'Other' END
  measures:
    - name: <Measure Name>
      expr: SUM(column_name)
      comment: "Optional description"
    - name: <Filtered Measure>
      expr: SUM(column_name) FILTER (WHERE condition)
    - name: <Ratio Measure>
      expr: SUM(col_a) / COUNT(DISTINCT col_b)
$$
```
### Common Measure Patterns
- Simple count: COUNT(1)
- Sum: SUM(o_totalprice)
- Distinct count: COUNT(DISTINCT o_custkey)
- Calculated ratio: SUM(o_totalprice) / COUNT(DISTINCT o_orderkey)
- Filtered measure: SUM(o_totalprice) FILTER (WHERE o_orderstatus='O')
- Average per group: SUM(o_totalprice) / COUNT(DISTINCT DATE_TRUNC('MONTH', o_orderdate))

### Common Dimension Patterns
- Date truncation: DATE_TRUNC('MONTH', o_orderdate)
- CASE mapping: CASE WHEN status='O' THEN 'Open' WHEN status='F' THEN 'Fulfilled' END
- String extraction: SPLIT(o_orderpriority, '-')[1]

### Advanced Features
- JOINS: Enrich with dimension tables (star/snowflake schema). Define in YAML.
- WINDOW MEASURES: Rolling 30-day totals, YTD revenue, period-over-period comparisons.
- COMPOSABILITY: Reference earlier dimensions in new dimensions; reference dimensions or
  earlier measures in new measures.
- SEMANTIC METADATA (v1.1+): Display names, format (currency, %), synonyms per column.

### Metric View Best Practices
- MODEL ATOMIC MEASURES FIRST: Start with SUM(revenue), COUNT(DISTINCT customer_id), then
  build complex measures using composability.
- STANDARDIZE DIMENSION VALUES: Convert codes to business names (e.g., 'O' → 'Open').
- DEFINE SCOPE WITH FILTERS: Persistent filters prevent users from accidentally including
  incomplete data.
- USE BUSINESS-FRIENDLY NAMING: "Customer Lifetime Value" not "cltv_agg_measure".
- SEPARATE TIME DIMENSIONS: Include both granular (Order Date) and truncated (Order Month)
  for detail and trend analysis.
"""

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 5: Generate Recommendations with LLM

# COMMAND ----------

# ── Build prompt inputs ─────────────────────────────────────────────
neg_examples = "\n".join(
    f"- Q: {q['user_question'][:150]}\n  SQL: {(q['generated_sql'] or 'N/A')[:200]}"
    for q in negative_qs[:10]
) or "(none)"

err_examples = "\n".join(
    f"- Q: {q['user_question'][:150]}\n  Error: {q['error'][:200]}"
    for q in error_qs[:5]
) or "(none)"

table_summary = ""
for tbl_name, meta in table_metadata.items():
    if "error" in meta:
        table_summary += f"\n{tbl_name}: ERROR — {meta['error'][:100]}\n"
        continue
    table_summary += f"\n{tbl_name}:\n"
    table_summary += f"  Table comment: {meta.get('table_comment','NONE')}\n"
    cols_no = [c["name"] for c in meta["columns"] if not c["comment"]]
    cols_yes = [f"{c['name']} ({c['comment'][:50]})" for c in meta["columns"] if c["comment"]]
    if cols_no:
        table_summary += f"  Missing descriptions: {', '.join(cols_no[:15])}\n"
    if cols_yes:
        table_summary += f"  Has descriptions: {', '.join(cols_yes[:10])}\n"

question_sample = "\n".join(f"- {q[:120]}" for q in
    [c["user_question"] for c in conversation_data if c["user_question"]][:20])

text_inst_formatted = []
for inst in text_instructions:
    if isinstance(inst, dict):
        c = inst.get("content", [])
        text_inst_formatted.append(" ".join(c) if isinstance(c, list) else str(c))
    else:
        text_inst_formatted.append(str(inst))

existing_snippets_text = ""
if snippet_filters:
    existing_snippets_text += "\n  Filters:\n" + "\n".join(
        f"    - display_name=\"{s.get('display_name','?')}\" sql={s.get('sql','')}" for s in snippet_filters)
if snippet_expressions:
    existing_snippets_text += "\n  Expressions:\n" + "\n".join(
        f"    - alias=\"{s.get('alias','?')}\" sql={s.get('sql','')}" for s in snippet_expressions)
if snippet_measures:
    existing_snippets_text += "\n  Measures:\n" + "\n".join(
        f"    - alias=\"{s.get('alias','?')}\" sql={s.get('sql','')}" for s in snippet_measures)
if not existing_snippets_text:
    existing_snippets_text = "  (none)"


human_feedback_block = ""
for fb in HUMAN_FEEDBACK:
    human_feedback_block += f"- Q: {fb.get('question','')}\n"
    human_feedback_block += f"  Issue: {fb.get('issue','')}\n  Expected: {fb.get('expected','')}\n"

table_identifiers = [t["identifier"] for t in tables + metric_views]

# Define empty dict to use in f-string
empty_dict = {}

# COMMAND ----------

analysis_prompt = f"""You are a Databricks AI/BI Genie space optimization expert.

# YOUR PRIMARY OBJECTIVE
Fix the issues reported in HUMAN FEEDBACK below. These are confirmed, real-world
failures reported by actual users. Every single human feedback entry MUST have a
concrete, implementable fix in your output. This is not optional.

Secondary objective: identify additional gaps from API feedback and config analysis.

## BEST_PRACTICES_REFERENCE
{BEST_PRACTICES_REFERENCE}

---

## SECTION A: HUMAN FEEDBACK (PRIMARY — FIX ALL OF THESE)
{human_feedback_block}

---

## SECTION B: SPACE CONFIGURATION (for context)

Title: {space_meta['title']}
Description: {space_meta['description']}
Tables ({len(tables)}): {', '.join(table_identifiers[:10])}
Metric views: {len(metric_views)}
Text instructions: {len(text_instructions)}
Example SQL queries: {len(example_sqls)}
SQL functions: {len(sql_functions)}
SQL snippets: {total_snippets} (filters={len(snippet_filters)}, expressions={len(snippet_expressions)}, measures={len(snippet_measures)})
Join specs: {len(join_specs)}
Sample questions: {len(sample_qs)}
Benchmarks: {len(benchmarks)}

### Current text instructions:
{chr(10).join(f'{i+1}. {inst[:200]}' for i, inst in enumerate(text_inst_formatted)) or '(none)'}

### Current example SQL:
{chr(10).join(f'Q: {eq.get("question", "N/A")[:100]}' for eq in example_sqls) or '(none)'}

### Current SQL snippets (expressions):
{existing_snippets_text}

### Current joins:
{chr(10).join(f'{j.get("left", empty_dict).get("identifier", "?")} -> {j.get("right", empty_dict).get("identifier", "?")}' for j in join_specs) or '(none)'}

---

## SECTION C: TABLE METADATA
{table_summary}

---

## SECTION D: API FEEDBACK (secondary signal)

Total Q&A pairs: {total}
Positive feedback: {positive}
Negative feedback: {negative}
Errors: {errors}
No SQL generated: {no_sql}

### Sample user questions:
{question_sample}

### Questions with NEGATIVE feedback:
{neg_examples or '(none)'}

### Questions with ERRORS:
{err_examples or '(none)'}

---

## YOUR OUTPUT — REQUIRED SECTIONS

### 1. HUMAN FEEDBACK FIX PLAN (MANDATORY — one fix per issue)
For EVERY human feedback entry, provide ALL of the following that apply.
For sql_expressions, you MUST specify which type it is: "filter", "expression", or "measure".
You MUST specify which table_identifier it applies to (use one from this list: {', '.join(table_identifiers[:10])}).

Format each fix as:
```
ISSUE: [quote the original question]
ROOT CAUSE: [why Genie got it wrong]
FIX 1 — SQL Expression: type=[filter|expression|measure], name="[name]", table="[catalog.schema.table]", sql="[exact SQL]", synonyms=["syn1","syn2"], instructions="[when to use]"
FIX 2 — Text Instruction: "[exact instruction to add]"
FIX 3 — Example SQL: Q: "[question]" → SQL: [exact SQL]
```

### 2. PATTERN ANALYSIS
Group the human feedback into patterns.

### 3. API FEEDBACK FIXES
Additional fixes from API negative feedback not already covered by human feedback.

### 4. TABLE METADATA IMPROVEMENTS
Specific column descriptions to add.

### 5. METRIC VIEW RECOMMENDATIONS
Metric views to add (write exact DDL).

### 6. ADDITIONAL INSTRUCTIONS
Text instructions to add beyond the human feedback fixes. Text instructions content total length cannot exceed max 25000

### 7. ADDITIONAL SQL EXPRESSIONS
Additional sql_snippets. For EACH, specify: type (filter/expression/measure), name, table_identifier, sql, synonyms, instructions. Table name or alias is required for columns in generated code for SQL expressions.

### 8. JOIN RECOMMENDATIONS
Missing or incorrect join relationships.

### 9. SYNONYM RECOMMENDATIONS
Column synonyms for business terminology.

### 10. CLARIFICATION RULES
Scenarios where Genie should ask instead of guess.

### 11. BENCHMARK QUESTIONS
For EACH benchmark, provide both the question AND the expected SQL answer.
Format: Q: "[question]" → SQL: [exact SQL that produces the correct answer]

### 12. PRIORITIZED ACTION PLAN
Top 10 actions ranked by impact.

Be specific and actionable. Write actual SQL, actual instructions, actual
descriptions — not vague suggestions."""

# COMMAND ----------

system_prompt = (
  "You are an expert Databricks AI/BI Genie space consultant. "
  "Your top priority is resolving every human-reported issue with concrete, "
  "copy-paste-ready fixes (SQL expressions, text instructions, example SQL). "
  "\n\n"
  "If NO human feedback is provided, perform a thorough audit of the Genie space "
  "configuration against Databricks best practices. Compare the current setup "
  "against each best practice and identify gaps. For every gap found, provide a "
  "concrete, copy-paste-ready fix. "
  "\n\n"
  "IMPORTANT: For SQL expressions (sql_snippets), always specify the type "
  "(filter, expression, or measure), the exact table_identifier, the SQL code, "
  "synonyms, and usage instructions. "
  "\n\n"
  "For benchmarks, always provide both the question AND the expected SQL answer. "
  "\n\n"
  "Never give vague advice. Always write the actual implementation."
)

# COMMAND ----------

# ── Register the analysis prompt ────────────────────────────────────
PROMPT_NAME = f"{UC_SCHEMA}.genie_analyzer_prompt"

try:
    analysis_prompt_version = mlflow.genai.register_prompt(
        name=PROMPT_NAME,
        template=analysis_prompt,
        commit_message=f"Genie analyzer prompt — {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        tags={
            "type": "genie_analyzer",
            "author": "genie-room-analyzer"
        },
    )
    print(f"✅ Registered prompt version {analysis_prompt_version.version}")
    print(f"   Name: {analysis_prompt_version.name}")
    print(f"   URI:  prompts:/{PROMPT_NAME}/{analysis_prompt_version.version}")
except Exception as e:
    print(f"⚠ Prompt registration failed: {e}")
    print("   This may require CREATE FUNCTION privileges on the UC schema.")
    analysis_prompt_version = None

# COMMAND ----------

SYSTEM_PROMPT_NAME = f"{UC_SCHEMA}.genie_analyzer_system_prompt"
print(f"📝 Registering system prompt: {SYSTEM_PROMPT_NAME}")

try:
    system_prompt_version = mlflow.genai.register_prompt(
        name=SYSTEM_PROMPT_NAME,
        template=system_prompt,
        commit_message=f"Genie analyzer system prompt — {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        tags={"type": "system_prompt", "paired_with": PROMPT_NAME},
    )
    print(f"✅ Registered system prompt version {system_prompt_version.version}")
except Exception as e:
    print(f"⚠ System prompt registration failed: {e}")

# COMMAND ----------

# ── Call LLM with tracing ──

@mlflow.trace
def analyze_genie_space(user_prompt: str, system_prompt: str, model: str) -> dict:
    with mlflow.start_span(name="llm_analysis", span_type=SpanType.LLM) as span:
        span.set_inputs({"model": ANALYSIS_LLM, "prompt_length": len(analysis_prompt)})
        response = litellm.completion(
            model=ANALYSIS_LLM,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": analysis_prompt},
            ],
            max_tokens=8000,
            temperature=0.2,
        )
        recommendations = response.choices[0].message.content
        span.set_outputs(recommendations)
        return {"recommendations": recommendations}

# Load system prompt if registered
try:
    sys_prompt_ = mlflow.genai.load_prompt(name_or_uri=system_prompt)
    system_prompt_text = sys_prompt.template
except Exception:
    system_prompt_text = system_prompt

print(f"🔍 Running traced analysis with {ANALYSIS_LLM}...")
with mlflow.start_run(run_name=f"genie_analysis_{datetime.now().strftime('%Y%m%d_%H%M')}") as run:
    mlflow.log_params({
        "space_id": SPACE_ID,
        "analysis_llm": ANALYSIS_LLM,
        "human_feedback_count": len(HUMAN_FEEDBACK),
        "prompt_name": PROMPT_NAME,
    })
    run_id = run.info.run_id  # Save this for later
    result = analyze_genie_space(analysis_prompt, system_prompt_text, ANALYSIS_LLM)
    recommendations = result["recommendations"]
    mlflow.log_text(result["recommendations"], "recommendations.md")

# COMMAND ----------

print("✅ Analysis complete!\n")
print("=" * 80)
print("GENIE SPACE ACCURACY RECOMMENDATIONS")
print("=" * 80)
print(recommendations)

# COMMAND ----------

with open("genie_recommendation.MD", "w") as f:
    f.write(recommendations)
print("✅ Recommendations saved to genie_recommendation.MD")

# COMMAND ----------

# MAGIC %md
# MAGIC ✅ Analysis complete!
# MAGIC
# MAGIC ================================================================================
# MAGIC GENIE SPACE ACCURACY RECOMMENDATIONS
# MAGIC ================================================================================
# MAGIC
# MAGIC
# MAGIC # GENIE SPACE OPTIMIZATION REPORT
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 1. HUMAN FEEDBACK FIX PLAN (MANDATORY)
# MAGIC
# MAGIC ### ISSUE 1: "What was our revenue last quarter?"
# MAGIC
# MAGIC ```
# MAGIC ISSUE: "What was our revenue last quarter?" — Genie used calendar quarter instead of fiscal quarter.
# MAGIC ROOT CAUSE: No text instruction or SQL expression defines the company's fiscal calendar. Genie defaults to calendar quarters (Jan-Mar=Q1, Apr-Jun=Q2, etc.). The company uses a fiscal year where Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar. Additionally, this space has no revenue/pricing data — the closest concept is "demand," so we must also clarify that revenue questions cannot be answered but fiscal quarter logic should still be defined for demand-based questions.
# MAGIC
# MAGIC FIX 1 — SQL Expression: 
# MAGIC   type=expression
# MAGIC   name="Fiscal Quarter"
# MAGIC   table="main.wenwen_xie.product_demand_historical"
# MAGIC   sql="CASE WHEN MONTH(date) BETWEEN 4 AND 6 THEN 'Q1' WHEN MONTH(date) BETWEEN 7 AND 9 THEN 'Q2' WHEN MONTH(date) BETWEEN 10 AND 12 THEN 'Q3' WHEN MONTH(date) BETWEEN 1 AND 3 THEN 'Q4' END"
# MAGIC   synonyms=["fiscal quarter", "FQ", "quarter", "fiscal Q"]
# MAGIC   instructions="Use this expression whenever users refer to 'quarter', 'last quarter', 'fiscal quarter', or 'FQ'. The company fiscal year starts in April: Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar."
# MAGIC
# MAGIC FIX 2 — SQL Expression:
# MAGIC   type=expression
# MAGIC   name="Fiscal Year"
# MAGIC   table="main.wenwen_xie.product_demand_historical"
# MAGIC   sql="CASE WHEN MONTH(date) >= 4 THEN YEAR(date) ELSE YEAR(date) - 1 END"
# MAGIC   synonyms=["fiscal year", "FY", "financial year"]
# MAGIC   instructions="Use this expression whenever users refer to 'year', 'fiscal year', 'FY', or 'this year' in the context of fiscal periods. Fiscal year starts in April. For example, FY2024 runs from April 2024 to March 2025."
# MAGIC
# MAGIC FIX 3 — SQL Expression:
# MAGIC   type=filter
# MAGIC   name="Last Fiscal Quarter"
# MAGIC   table="main.wenwen_xie.product_demand_historical"
# MAGIC   sql="CASE WHEN MONTH(CURRENT_DATE()) BETWEEN 4 AND 6 THEN (MONTH(date) BETWEEN 1 AND 3 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 7 AND 9 THEN (MONTH(date) BETWEEN 4 AND 6 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 10 AND 12 THEN (MONTH(date) BETWEEN 7 AND 9 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 1 AND 3 THEN (MONTH(date) BETWEEN 10 AND 12 AND YEAR(date) = YEAR(CURRENT_DATE()) - 1) END"
# MAGIC   synonyms=["last quarter", "previous quarter", "prior quarter", "last fiscal quarter"]
# MAGIC   instructions="Apply this filter when users ask about 'last quarter' or 'previous quarter'. This uses fiscal quarters where Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar."
# MAGIC
# MAGIC FIX 4 — Text Instruction:
# MAGIC "FISCAL CALENDAR DEFINITION: This company uses a fiscal year starting in April. Fiscal quarters are: Q1 = April–June, Q2 = July–September, Q3 = October–December, Q4 = January–March. Whenever a user mentions 'quarter', 'last quarter', 'Q1', 'Q2', 'Q3', 'Q4', 'fiscal year', or 'FY', always use the fiscal calendar — never use calendar quarters. IMPORTANT: This space does not contain revenue, pricing, or cost data. If a user asks about 'revenue', 'sales dollars', or 'cost', respond by clarifying that only demand quantity data is available and ask if they would like to see demand instead."
# MAGIC
# MAGIC FIX 5 — Example SQL:
# MAGIC   Q: "What was the total demand last fiscal quarter?"
# MAGIC   SQL:
# MAGIC   SELECT
# MAGIC     product,
# MAGIC     SUM(demand) AS total_demand
# MAGIC   FROM main.wenwen_xie.product_demand_historical
# MAGIC   WHERE
# MAGIC     CASE
# MAGIC       WHEN MONTH(CURRENT_DATE()) BETWEEN 4 AND 6 THEN MONTH(date) BETWEEN 1 AND 3 AND YEAR(date) = YEAR(CURRENT_DATE())
# MAGIC       WHEN MONTH(CURRENT_DATE()) BETWEEN 7 AND 9 THEN MONTH(date) BETWEEN 4 AND 6 AND YEAR(date) = YEAR(CURRENT_DATE())
# MAGIC       WHEN MONTH(CURRENT_DATE()) BETWEEN 10 AND 12 THEN MONTH(date) BETWEEN 7 AND 9 AND YEAR(date) = YEAR(CURRENT_DATE())
# MAGIC       WHEN MONTH(CURRENT_DATE()) BETWEEN 1 AND 3 THEN MONTH(date) BETWEEN 10 AND 12 AND YEAR(date) = YEAR(CURRENT_DATE()) - 1
# MAGIC     END
# MAGIC   GROUP BY product
# MAGIC   ORDER BY total_demand DESC
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ### ISSUE 2: "Show me active customers"
# MAGIC
# MAGIC ```
# MAGIC ISSUE: "Show me active customers" — Genie returned all customers. It doesn't know what 'active' means.
# MAGIC ROOT CAUSE: No definition of "active" exists in the space. The space doesn't have a customers table per se, but stores are the closest analog to "customers" in this supply chain context. The business defines 'active' as having at least one order/demand record in the last 6 months. Since the space tracks demand by store, 'active customer' likely means 'active store' — a store with at least one demand record in the last 6 months.
# MAGIC
# MAGIC FIX 1 — SQL Expression:
# MAGIC   type=filter
# MAGIC   name="Active Store"
# MAGIC   table="main.wenwen_xie.product_demand_historical"
# MAGIC   sql="store IN (SELECT DISTINCT store FROM main.wenwen_xie.product_demand_historical WHERE date >= ADD_MONTHS(CURRENT_DATE(), -6))"
# MAGIC   synonyms=["active customer", "active customers", "active stores", "active location"]
# MAGIC   instructions="Use this filter whenever users ask about 'active customers', 'active stores', or 'active locations'. An active store is defined as a store with at least one demand record in the last 6 months."
# MAGIC
# MAGIC FIX 2 — SQL Expression:
# MAGIC   type=expression
# MAGIC   name="Store Activity Status"
# MAGIC   table="main.wenwen_xie.product_demand_historical"
# MAGIC   sql="CASE WHEN store IN (SELECT DISTINCT store FROM main.wenwen_xie.product_demand_historical WHERE date >= ADD_MONTHS(CURRENT_DATE(), -6)) THEN 'Active' ELSE 'Inactive' END"
# MAGIC   synonyms=["customer status", "store status", "activity status"]
# MAGIC   instructions="Use this expression to classify stores as 'Active' or 'Inactive'. Active = at least one demand record in the last 6 months."
# MAGIC
# MAGIC FIX 3 — Text Instruction:
# MAGIC "ACTIVE CUSTOMER/STORE DEFINITION: In this space, 'customers' refers to stores in the product_demand_historical table. A store is considered 'Active' if it has at least one demand record within the last 6 months (date >= ADD_MONTHS(CURRENT_DATE(), -6)). A store is 'Inactive' if it has no demand records in the last 6 months. When users ask about 'active customers' or 'active stores', always apply this 6-month recency filter. When users ask about 'inactive customers' or 'inactive stores', return stores with no demand in the last 6 months."
# MAGIC
# MAGIC FIX 4 — Example SQL:
# MAGIC   Q: "Show me active customers"
# MAGIC   SQL:
# MAGIC   SELECT DISTINCT store AS active_store
# MAGIC   FROM main.wenwen_xie.product_demand_historical
# MAGIC   WHERE date >= ADD_MONTHS(CURRENT_DATE(), -6)
# MAGIC   ORDER BY store
# MAGIC
# MAGIC FIX 5 — Example SQL:
# MAGIC   Q: "How many active vs inactive stores do we have?"
# MAGIC   SQL:
# MAGIC   SELECT
# MAGIC     CASE
# MAGIC       WHEN latest_date >= ADD_MONTHS(CURRENT_DATE(), -6) THEN 'Active'
# MAGIC       ELSE 'Inactive'
# MAGIC     END AS store_status,
# MAGIC     COUNT(*) AS store_count
# MAGIC   FROM (
# MAGIC     SELECT store, MAX(date) AS latest_date
# MAGIC     FROM main.wenwen_xie.product_demand_historical
# MAGIC     GROUP BY store
# MAGIC   )
# MAGIC   GROUP BY store_status
# MAGIC   ORDER BY store_status
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 2. PATTERN ANALYSIS
# MAGIC
# MAGIC | Pattern | Issues | Root Cause | Systemic Fix |
# MAGIC |---------|--------|------------|--------------|
# MAGIC | **Missing Business Definitions** | "active customers", fiscal quarter | No SQL expressions or text instructions define core business terms | Add SQL expressions for every business-specific term (fiscal calendar, active/inactive, etc.) |
# MAGIC | **Domain Vocabulary Mismatch** | "customers" vs "stores", "revenue" vs "demand" | Space uses supply chain terminology but users use commercial terminology | Add synonyms and text instructions mapping user language to data model |
# MAGIC | **No Guardrails for Unavailable Data** | "revenue" question on a demand-only dataset | No instruction tells Genie what data is NOT available | Add explicit text instructions about data limitations and how to redirect users |
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 3. API FEEDBACK FIXES
# MAGIC
# MAGIC ### Issue A: "I would like to see the supply of finished products instead of raw materials for each product line?" — No SQL generated
# MAGIC
# MAGIC ```
# MAGIC ROOT CAUSE: The space only has raw_material_supply (raw material supply), not finished product supply. Genie couldn't find a matching table and generated no SQL. There's no instruction telling Genie how to handle this.
# MAGIC
# MAGIC FIX 1 — Text Instruction:
# MAGIC "DATA AVAILABILITY — SUPPLY DATA: The raw_material_supply table contains supply data for raw materials only, not finished products. If a user asks about 'finished product supply' or 'product supply', explain that only raw material supply data is available. Suggest the user look at product_demand_forecasted for forecasted product demand or shipment_recommendations for planned product shipments as alternatives."
# MAGIC
# MAGIC FIX 2 — Example SQL:
# MAGIC   Q: "Show me the supply for each product line"
# MAGIC   SQL:
# MAGIC   SELECT raw, SUM(supply) AS total_supply
# MAGIC   FROM main.wenwen_xie.raw_material_supply
# MAGIC   GROUP BY raw
# MAGIC   ORDER BY total_supply DESC
# MAGIC ```
# MAGIC
# MAGIC ### Issue B: "What tables are there and how are they connected?" — Schema exploration question
# MAGIC
# MAGIC ```
# MAGIC ROOT CAUSE: Genie is not designed to answer meta-questions about schema. No instructions guide it.
# MAGIC
# MAGIC FIX — Text Instruction:
# MAGIC "SCHEMA OVERVIEW: When users ask about available tables, data model, or how tables are connected, provide this summary:
# MAGIC - bom: Bill of Materials — links raw materials (material_in) to finished products (material_out) with quantity (qty).
# MAGIC - product_demand_forecasted: Forecasted demand for products at each distribution center.
# MAGIC - product_demand_historical: Historical daily demand for products at each store.
# MAGIC - raw_material_demand: Raw material demand derived from product demand and BOM relationships.
# MAGIC - raw_material_supply: Available supply of each raw material.
# MAGIC - shipment_recommendations: Recommended shipment quantities of products from plants to distribution centers.
# MAGIC Tables connect as follows: bom links raw materials to products. product_demand_forecasted and product_demand_historical share the product column. raw_material_demand connects to bom via product and RAW columns. raw_material_supply connects to raw_material_demand via the raw material identifier. shipment_recommendations connects to product_demand_forecasted via product and distribution_center."
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 4. TABLE METADATA IMPROVEMENTS
# MAGIC
# MAGIC Run these `ALTER TABLE` / `COMMENT ON` statements to add missing column descriptions:
# MAGIC
# MAGIC ```sql
# MAGIC -- bom table
# MAGIC COMMENT ON TABLE main.wenwen_xie.bom IS 'Bill of Materials (BOM) defining the relationship between raw materials and finished products. Each row specifies how much of a raw material (material_in) is needed to produce one unit of a finished product (material_out).';
# MAGIC ALTER TABLE main.wenwen_xie.bom ALTER COLUMN material_in COMMENT 'Raw material identifier used as input in the manufacturing process.';
# MAGIC ALTER TABLE main.wenwen_xie.bom ALTER COLUMN material_out COMMENT 'Finished product identifier produced from the raw material.';
# MAGIC ALTER TABLE main.wenwen_xie.bom ALTER COLUMN qty COMMENT 'Quantity of raw material (material_in) required to produce one unit of the finished product (material_out).';
# MAGIC ALTER TABLE main.wenwen_xie.bom ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC
# MAGIC -- product_demand_forecasted table
# MAGIC COMMENT ON TABLE main.wenwen_xie.product_demand_forecasted IS 'Forecasted product demand at each distribution center. Used for forward-looking demand planning and inventory allocation.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_forecasted ALTER COLUMN distribution_center COMMENT 'Distribution center identifier where the product demand is forecasted (e.g., DC_1, DC_2).';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_forecasted ALTER COLUMN product COMMENT 'Finished product identifier (e.g., Product_001). Joins to bom.material_out and other product tables.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_forecasted ALTER COLUMN demand COMMENT 'Forecasted demand quantity (units) for the product at the specified distribution center.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_forecasted ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC
# MAGIC -- product_demand_historical table
# MAGIC COMMENT ON TABLE main.wenwen_xie.product_demand_historical IS 'Historical daily product demand at each store. Used for trend analysis, seasonality detection, and demand forecasting validation.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_historical ALTER COLUMN product COMMENT 'Finished product identifier (e.g., Product_001). Joins to bom.material_out and other product tables.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_historical ALTER COLUMN store COMMENT 'Store identifier where the demand was recorded (e.g., Store_30). Represents the retail/customer location.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_historical ALTER COLUMN date COMMENT 'Date when the demand was recorded. Use for time-series analysis, fiscal quarter filtering, and trend calculations.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_historical ALTER COLUMN demand COMMENT 'Actual demand quantity (units) for the product at the specified store on the given date.';
# MAGIC ALTER TABLE main.wenwen_xie.product_demand_historical ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC
# MAGIC -- raw_material_demand table
# MAGIC COMMENT ON TABLE main.wenwen_xie.raw_material_demand IS 'Derived raw material demand based on product demand and BOM relationships. Shows how much raw material is needed to fulfill product demand.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN product COMMENT 'Finished product identifier that drives the raw material demand.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN Demand_product COMMENT 'Total demand quantity (units) for the finished product.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN RAW COMMENT 'Raw material identifier required to produce the product. Joins to raw_material_supply.raw and bom.material_in.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN QTY_RAW COMMENT 'Quantity of raw material needed per unit of finished product (from BOM).';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN Demand_Raw COMMENT 'Total raw material demand = Demand_product * QTY_RAW. Represents total units of raw material needed.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_demand ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC
# MAGIC -- raw_material_supply table
# MAGIC COMMENT ON TABLE main.wenwen_xie.raw_material_supply IS 'Available supply of each raw material. Used to compare against raw_material_demand for inventory gap analysis.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_supply ALTER COLUMN raw COMMENT 'Raw material identifier (e.g., RM_001). Joins to raw_material_demand.RAW and bom.material_in.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_supply ALTER COLUMN supply COMMENT 'Available supply quantity (units) of the raw material.';
# MAGIC ALTER TABLE main.wenwen_xie.raw_material_supply ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC
# MAGIC -- shipment_recommendations table
# MAGIC COMMENT ON TABLE main.wenwen_xie.shipment_recommendations IS 'Recommended shipment quantities for products from manufacturing plants to distribution centers. Used for logistics and distribution planning.';
# MAGIC ALTER TABLE main.wenwen_xie.shipment_recommendations ALTER COLUMN product COMMENT 'Finished product identifier to be shipped. Joins to product_demand_forecasted.product.';
# MAGIC ALTER TABLE main.wenwen_xie.shipment_recommendations ALTER COLUMN plant COMMENT 'Manufacturing plant identifier where the product is produced and shipped from.';
# MAGIC ALTER TABLE main.wenwen_xie.shipment_recommendations ALTER COLUMN distribution_center COMMENT 'Distribution center identifier where the product should be shipped to. Joins to product_demand_forecasted.distribution_center.';
# MAGIC ALTER TABLE main.wenwen_xie.shipment_recommendations ALTER COLUMN qty_shipped COMMENT 'Recommended quantity (units) of the product to ship from the plant to the distribution center.';
# MAGIC ALTER TABLE main.wenwen_xie.shipment_recommendations ALTER COLUMN _rescued_data COMMENT 'Column for data that could not be parsed during ingestion. Typically NULL for clean records.';
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 5. METRIC VIEW RECOMMENDATIONS
# MAGIC
# MAGIC ### Metric View 1: Supply Chain Overview
# MAGIC
# MAGIC ```sql
# MAGIC CREATE OR REPLACE VIEW main.wenwen_xie.mv_product_demand_analysis
# MAGIC WITH METRICS
# MAGIC LANGUAGE YAML
# MAGIC AS $$
# MAGIC   version: 1.1
# MAGIC   comment: "Product demand analysis combining historical demand with store activity metrics. Supports fiscal quarter analysis and active/inactive store classification."
# MAGIC   source: main.wenwen_xie.product_demand_historical
# MAGIC   dimensions:
# MAGIC     - name: Product
# MAGIC       expr: product
# MAGIC       comment: "Finished product identifier"
# MAGIC     - name: Store
# MAGIC       expr: store
# MAGIC       comment: "Store/customer location identifier"
# MAGIC     - name: Demand Date
# MAGIC       expr: date
# MAGIC       comment: "Date of the demand record"
# MAGIC     - name: Demand Month
# MAGIC       expr: DATE_TRUNC('MONTH', date)
# MAGIC       comment: "Month of the demand record for trend analysis"
# MAGIC     - name: Fiscal Quarter
# MAGIC       expr: "CASE WHEN MONTH(date) BETWEEN 4 AND 6 THEN 'Q1' WHEN MONTH(date) BETWEEN 7 AND 9 THEN 'Q2' WHEN MONTH(date) BETWEEN 10 AND 12 THEN 'Q3' WHEN MONTH(date) BETWEEN 1 AND 3 THEN 'Q4' END"
# MAGIC       comment: "Fiscal quarter (Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar)"
# MAGIC     - name: Fiscal Year
# MAGIC       expr: "CASE WHEN MONTH(date) >= 4 THEN YEAR(date) ELSE YEAR(date) - 1 END"
# MAGIC       comment: "Fiscal year starting in April"
# MAGIC     - name: Calendar Quarter
# MAGIC       expr: "CONCAT('CQ', QUARTER(date))"
# MAGIC       comment: "Calendar quarter for reference"
# MAGIC   measures:
# MAGIC     - name: Total Demand
# MAGIC       expr: SUM(demand)
# MAGIC       comment: "Total demand quantity in units"
# MAGIC     - name: Average Daily Demand
# MAGIC       expr: AVG(demand)
# MAGIC       comment: "Average daily demand per record"
# MAGIC     - name: Demand Days
# MAGIC       expr: COUNT(DISTINCT date)
# MAGIC       comment: "Number of distinct days with demand"
# MAGIC     - name: Active Stores
# MAGIC       expr: COUNT(DISTINCT CASE WHEN date >= ADD_MONTHS(CURRENT_DATE(), -6) THEN store END)
# MAGIC       comment: "Number of stores with demand in the last 6 months"
# MAGIC     - name: Total Stores
# MAGIC       expr: COUNT(DISTINCT store)
# MAGIC       comment: "Total number of distinct stores"
# MAGIC     - name: Active Products
# MAGIC       expr: COUNT(DISTINCT CASE WHEN date >= ADD_MONTHS(CURRENT_DATE(), -6) THEN product END)
# MAGIC       comment: "Number of products with demand in the last 6 months"
# MAGIC $$
# MAGIC ```
# MAGIC
# MAGIC ### Metric View 2: Raw Material Supply vs Demand
# MAGIC
# MAGIC ```sql
# MAGIC CREATE OR REPLACE VIEW main.wenwen_xie.mv_raw_material_gap_analysis
# MAGIC WITH METRICS
# MAGIC LANGUAGE YAML
# MAGIC AS $$
# MAGIC   version: 1.1
# MAGIC   comment: "Raw material supply vs demand gap analysis. Identifies materials with supply shortages or surpluses."
# MAGIC   source: main.wenwen_xie.raw_material_demand
# MAGIC   joins:
# MAGIC     - source: main.wenwen_xie.raw_material_supply
# MAGIC       on: raw_material_demand.RAW = raw_material_supply.raw
# MAGIC       type: left
# MAGIC       relationship: many_to_one
# MAGIC   dimensions:
# MAGIC     - name: Product
# MAGIC       expr: raw_material_demand.product
# MAGIC       comment: "Finished product driving the raw material demand"
# MAGIC     - name: Raw Material
# MAGIC       expr: raw_material_demand.RAW
# MAGIC       comment: "Raw material identifier"
# MAGIC   measures:
# MAGIC     - name: Total Raw Material Demand
# MAGIC       expr: SUM(raw_material_demand.Demand_Raw)
# MAGIC       comment: "Total raw material demand in units"
# MAGIC     - name: Total Raw Material Supply
# MAGIC       expr: SUM(raw_material_supply.supply)
# MAGIC       comment: "Total raw material supply in units"
# MAGIC     - name: Supply Gap
# MAGIC       expr: SUM(raw_material_supply.supply) - SUM(raw_material_demand.Demand_Raw)
# MAGIC       comment: "Supply minus demand. Negative = shortage, Positive = surplus"
# MAGIC     - name: Distinct Raw Materials
# MAGIC       expr: COUNT(DISTINCT raw_material_demand.RAW)
# MAGIC       comment: "Number of distinct raw materials"
# MAGIC     - name: Distinct Products
# MAGIC       expr: COUNT(DISTINCT raw_material_demand.product)
# MAGIC       comment: "Number of distinct products requiring raw materials"
# MAGIC $$
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 6. ADDITIONAL INSTRUCTIONS
# MAGIC
# MAGIC Add the following as **General Instructions** in the Genie space:
# MAGIC
# MAGIC ```
# MAGIC SPACE PURPOSE: This space supports analysis of product and raw material demand, supply, and shipment recommendations across distribution centers, stores, and plants. It does NOT contain revenue, pricing, cost, or financial data.
# MAGIC
# MAGIC --- FISCAL CALENDAR ---
# MAGIC This company uses a fiscal year starting in April:
# MAGIC - Fiscal Q1 = April – June
# MAGIC - Fiscal Q2 = July – September
# MAGIC - Fiscal Q3 = October – December
# MAGIC - Fiscal Q4 = January – March
# MAGIC - Fiscal Year (FY): FY2024 = April 2024 through March 2025
# MAGIC Whenever a user mentions 'quarter', 'last quarter', 'this quarter', 'Q1', 'Q2', 'Q3', 'Q4', 'fiscal year', or 'FY', ALWAYS use the fiscal calendar defined above. NEVER use calendar quarters unless the user explicitly says 'calendar quarter'.
# MAGIC
# MAGIC --- BUSINESS DEFINITIONS ---
# MAGIC 1. ACTIVE STORE/CUSTOMER: A store with at least one demand record in the product_demand_historical table within the last 6 months (date >= ADD_MONTHS(CURRENT_DATE(), -6)).
# MAGIC 2. INACTIVE STORE/CUSTOMER: A store with NO demand records in the last 6 months.
# MAGIC 3. SUPPLY GAP/SHORTAGE: When raw material supply < raw material demand (supply - demand < 0).
# MAGIC 4. SUPPLY SURPLUS: When raw material supply > raw material demand (supply - demand > 0).
# MAGIC 5. BOM (Bill of Materials): Defines how much raw material (material_in) is needed to produce one unit of a finished product (material_out). The qty column is the multiplier.
# MAGIC
# MAGIC --- TABLE RELATIONSHIPS ---
# MAGIC - bom.material_out = product (joins to product_demand_forecasted.product, product_demand_historical.product, raw_material_demand.product, shipment_recommendations.product)
# MAGIC - bom.material_in = raw material (joins to raw_material_demand.RAW, raw_material_supply.raw)
# MAGIC - product_demand_forecasted.distribution_center = shipment_recommendations.distribution_center
# MAGIC - product_demand_forecasted.product = shipment_recommendations.product
# MAGIC - raw_material_demand.RAW = raw_material_supply.raw
# MAGIC
# MAGIC --- TERMINOLOGY MAPPING ---
# MAGIC - "customer" or "customers" → refers to stores in product_demand_historical
# MAGIC - "revenue" or "sales" → NOT available; redirect to demand data
# MAGIC - "supply" without qualifier → ask if they mean raw material supply or product shipments
# MAGIC - "demand" without qualifier → ask if they mean historical demand, forecasted demand, or raw material demand
# MAGIC - "product line" → refers to the product column
# MAGIC
# MAGIC --- DATA LIMITATIONS ---
# MAGIC - No revenue, pricing, cost, or financial data is available.
# MAGIC - No real-time data; historical demand has a date column but may not be current.
# MAGIC - No supplier performance, lead times, or logistics cost data.
# MAGIC - raw_material_supply contains only raw material supply, NOT finished product supply.
# MAGIC
# MAGIC --- CLARIFICATION RULES ---
# MAGIC When users ask about 'demand' without specifying the type, ask: "Would you like to see (1) historical demand by store (product_demand_historical), (2) forecasted demand by distribution center (product_demand_forecasted), or (3) raw material demand (raw_material_demand)?"
# MAGIC
# MAGIC When users ask about 'supply' without specifying raw material or finished product, ask: "This space contains raw material supply data. Would you like to see raw material supply, or are you looking for shipment recommendations for finished products?"
# MAGIC
# MAGIC When users ask about 'top products' without specifying a metric, ask: "Would you like to rank products by (1) total historical demand, (2) forecasted demand, or (3) shipment quantity?"
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 7. ADDITIONAL SQL EXPRESSIONS
# MAGIC
# MAGIC ### Expression 1: Demand Month
# MAGIC ```
# MAGIC type=expression
# MAGIC name="Demand Month"
# MAGIC table="main.wenwen_xie.product_demand_historical"
# MAGIC sql="DATE_TRUNC('MONTH', date)"
# MAGIC synonyms=["month", "monthly", "by month"]
# MAGIC instructions="Use this to group or filter historical demand by month."
# MAGIC ```
# MAGIC
# MAGIC ### Expression 2: Demand Year
# MAGIC ```
# MAGIC type=expression
# MAGIC name="Demand Year"
# MAGIC table="main.wenwen_xie.product_demand_historical"
# MAGIC sql="YEAR(date)"
# MAGIC synonyms=["year", "yearly", "annual", "by year"]
# MAGIC instructions="Use this to group or filter historical demand by calendar year."
# MAGIC ```
# MAGIC
# MAGIC ### Expression 3: Supply Gap
# MAGIC ```
# MAGIC type=measure
# MAGIC name="Supply Gap"
# MAGIC table="main.wenwen_xie.raw_material_supply"
# MAGIC sql="supply - COALESCE((SELECT SUM(Demand_Raw) FROM main.wenwen_xie.raw_material_demand WHERE raw_material_demand.RAW = raw_material_supply.raw), 0)"
# MAGIC synonyms=["shortage", "surplus", "supply deficit", "inventory gap"]
# MAGIC instructions="Use this to calculate the supply gap for each raw material. Negative values indicate a shortage; positive values indicate a surplus."
# MAGIC ```
# MAGIC
# MAGIC ### Expression 4: Inactive Store Filter
# MAGIC ```
# MAGIC type=filter
# MAGIC name="Inactive Store"
# MAGIC table="main.wenwen_xie.product_demand_historical"
# MAGIC sql="store NOT IN (SELECT DISTINCT store FROM main.wenwen_xie.product_demand_historical WHERE date >= ADD_MONTHS(CURRENT_DATE(), -6))"
# MAGIC synonyms=["inactive customer", "inactive stores", "dormant customer", "churned store"]
# MAGIC instructions="Use this filter when users ask about inactive or dormant stores/customers. Inactive = no demand in the last 6 months."
# MAGIC ```
# MAGIC
# MAGIC ### Expression 5: Current Fiscal Quarter Filter
# MAGIC ```
# MAGIC type=filter
# MAGIC name="Current Fiscal Quarter"
# MAGIC table="main.wenwen_xie.product_demand_historical"
# MAGIC sql="CASE WHEN MONTH(CURRENT_DATE()) BETWEEN 4 AND 6 THEN (MONTH(date) BETWEEN 4 AND 6 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 7 AND 9 THEN (MONTH(date) BETWEEN 7 AND 9 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 10 AND 12 THEN (MONTH(date) BETWEEN 10 AND 12 AND YEAR(date) = YEAR(CURRENT_DATE())) WHEN MONTH(CURRENT_DATE()) BETWEEN 1 AND 3 THEN (MONTH(date) BETWEEN 1 AND 3 AND YEAR(date) = YEAR(CURRENT_DATE())) END"
# MAGIC synonyms=["this quarter", "current quarter", "current fiscal quarter"]
# MAGIC instructions="Apply this filter when users ask about 'this quarter' or 'current quarter'. Uses fiscal quarters."
# MAGIC ```
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 8. JOIN RECOMMENDATIONS
# MAGIC
# MAGIC Add these join specifications to the Genie space:
# MAGIC
# MAGIC | Join | Left Table | Right Table | Condition | Type |
# MAGIC |------|-----------|-------------|-----------|------|
# MAGIC | BOM to Product Demand Forecasted | `main.wenwen_xie.bom` | `main.wenwen_xie.product_demand_forecasted` | `bom.material_out = product_demand_forecasted.product` | LEFT |
# MAGIC | BOM to Product Demand Historical | `main.wenwen_xie.bom` | `main.wenwen_xie.product_demand_historical` | `bom.material_out = product_demand_historical.product` | LEFT |
# MAGIC | BOM to Raw Material Demand | `main.wenwen_xie.bom` | `main.wenwen_xie.raw_material_demand` | `bom.material_in = raw_material_demand.RAW AND bom.material_out = raw_material_demand.product` | LEFT |
# MAGIC | Raw Material Demand to Supply | `main.wenwen_xie.raw_material_demand` | `main.wenwen_xie.raw_material_supply` | `raw_material_demand.RAW = raw_material_supply.raw` | LEFT |
# MAGIC | Shipment to Forecasted Demand | `main.wenwen_xie.shipment_recommendations` | `main.wenwen_xie.product_demand_forecasted` | `shipment_recommendations.product = product_demand_forecasted.product AND shipment_recommendations.distribution_center = product_demand_forecasted.distribution_center` | LEFT |
# MAGIC
# MAGIC ---
# MAGIC
# MAGIC ## 9. SYNONYM RECOMMENDATIONS
# MAGIC
# MAGIC | Column | Table | Synonyms |
# MAGIC |--------|-------|----------|
# MAGIC | `store` | product_demand_historical | customer, location, retail location, outlet |
# MAGIC | `product` | (all product tables) | item, SKU, product line, finished good |
# MAGIC | `demand` | product_demand_historical | sales volume, units sold, quantity demanded |
# MAGIC | `demand` | product_demand_forecasted | forecasted demand, projected demand, expected demand |
# MAGIC | `material_in` | bom | raw material, input material, component |
# MAGIC | `material_out` | bom | finished product, output product, end product |
# MAGIC | `qty` | bom | BOM quantity, material requirement, multiplier |
# MAGIC | `raw` | raw_material_supply | raw material, component, input |
# MAGIC | `supply` | raw_material_supply | available supply, inventory, stock |
# MAGIC | `plant` | shipment_recommendations | factory, manufacturing site, production facility |
# MAGIC | `distribution_center` | (multiple

# COMMAND ----------

# MAGIC %md
# MAGIC ## Auto-Apply Recommendations
# MAGIC
# MAGIC ### Supported:
# MAGIC - ✅ Text instructions
# MAGIC - ✅ Example SQL queries
# MAGIC - ✅ SQL expressions (filters → `display_name`, expressions/measures → `alias`)
# MAGIC - ✅ Table descriptions (Genie-scoped)
# MAGIC - ✅ Sample questions
# MAGIC - ✅ Benchmarks (`answer` → `[{format: "SQL", content: [str]}]`)
# MAGIC - ✅ Column descriptions (Unity Catalog via ALTER TABLE)

# COMMAND ----------

# MAGIC %md
# MAGIC ### NOTE:
# MAGIC ### Please set `DRY_RUN = True` when testing and carefully review the results before applying the recommendations. Applying the recommendations will override your Genie room configurations.
# MAGIC
# MAGIC ### IMPORTANT:
# MAGIC ### Ensure that a human reviewer manually validates the results and pick the ones that are relevant before proceeding.

# COMMAND ----------

import uuid, copy, datetime

DRY_RUN = True

def genie_id():
    return uuid.uuid4().hex

valid_table_ids = set(t["identifier"] for t in tables + metric_views)

# ── Extract structured JSON from LLM recommendations ────────────────
extraction_prompt = f"""Extract ALL actionable items into a single JSON object.
Return ONLY valid JSON, no markdown, no explanation.

Available tables: {json.dumps(list(valid_table_ids))}

JSON schema:
{{
  "text_instructions": ["instruction text..."],
  "example_sqls": [{{"question": "Q", "sql": "SELECT ..."}}],
  "sql_expressions": [
    {{
      "type": "filter|expression|measure",
      "display_name_or_alias": "human-readable name or alias",
      "sql": "SQL code",
      "table_identifier": "catalog.schema.table (from available tables)",
      "synonyms": ["syn1"],
      "instructions": "when to use"
    }}
  ],
  "table_descriptions": [{{"table_identifier": "cat.sch.tbl", "description": "desc"}}],
  "column_descriptions": [{{"table_identifier": "cat.sch.tbl", "column_name": "col", "description": "desc"}}],
  "sample_questions": ["question text"],
  "benchmarks": [{{"question": "Q", "sql": "SELECT ... (expected correct SQL)"}}]
}}

Rules:
- sql_expressions.type must be "filter", "expression", or "measure"
  - filters: boolean condition (WHERE clause). Field name will be "display_name".
  - expressions: row-level transform (CASE, YEAR, etc.). Field name will be "alias".
  - measures: aggregation (SUM, COUNT, AVG). Field name will be "alias".
- table_identifier must be one of the available tables
- benchmarks must have BOTH question AND sql
- No markdown fences. Only valid JSON.

Analysis to extract from:
{recommendations}
"""

print("🔍 Extracting structured actions...")
with mlflow.start_run(run_id=run_id):
  extract_resp = litellm.completion(
      model=ANALYSIS_LLM,
      messages=[
          {"role": "system", "content": "Extract structured data. Return ONLY valid JSON."},
          {"role": "user", "content": extraction_prompt},
      ],
      max_tokens=8000,
      temperature=0.0,
  )

  raw_json = extract_resp.choices[0].message.content.strip()
  raw_json = raw_json.replace("```json", "").replace("```", "").strip()
  mlflow.log_text(raw_json, "extracted_actions.json")

# COMMAND ----------

try:
    actions = json.loads(raw_json)
    print("✅ Extracted actions:")
    print(f"  Text instructions:   {len(actions.get('text_instructions', []))}")
    print(f"  Example SQLs:        {len(actions.get('example_sqls', []))}")
    print(f"  SQL expressions:     {len(actions.get('sql_expressions', []))}")
    for e in actions.get('sql_expressions', []):
        print(f"    [{e.get('type','?')}] {e.get('display_name_or_alias','?')} on {e.get('table_identifier','?')}")
    print(f"  Table descriptions:  {len(actions.get('table_descriptions', []))}")
    print(f"  Column descriptions: {len(actions.get('column_descriptions', []))}")
    print(f"  Sample questions:    {len(actions.get('sample_questions', []))}")
    print(f"  Benchmarks:          {len(actions.get('benchmarks', []))}")
    for bm in actions.get('benchmarks', []):
        print(f"    {'✅' if bm.get('sql') else '❌'} {bm.get('question','?')[:60]}")
except json.JSONDecodeError as e:
    print(f"❌ JSON parse failed: {e}")
    print(f"   Raw (first 500): {raw_json[:500]}")
    with open(f"genie_raw_{SPACE_ID[:8]}.txt", "w") as f:
        f.write(raw_json)
    raise

# COMMAND ----------

# ── Backup ──────────────────────────────────────────────────────────
BACKUP_PATH = "genie_config.json"
with open(BACKUP_PATH, "w") as f:
    json.dump(config, f, indent=2)

new_config = copy.deepcopy(config)

# ── Ensure structures exist ─────────────────────────────────────────
new_config.setdefault("instructions", {})
inst = new_config["instructions"]
inst.setdefault("text_instructions", [])
inst.setdefault("example_question_sqls", [])
inst.setdefault("sql_functions", [])
inst.setdefault("join_specs", [])
inst.setdefault("sql_snippets", {"filters": [], "expressions": [], "measures": []})
if not isinstance(inst["sql_snippets"], dict):
    inst["sql_snippets"] = {"filters": [], "expressions": [], "measures": []}
for k in ("filters", "expressions", "measures"):
    inst["sql_snippets"].setdefault(k, [])
new_config.setdefault("config", {}).setdefault("sample_questions", [])
new_config.setdefault("benchmarks", {"questions": []})
if not isinstance(new_config["benchmarks"], dict):
    new_config["benchmarks"] = {"questions": []}
new_config["benchmarks"].setdefault("questions", [])

# ── Collect all existing IDs for global uniqueness ──────────────────
def collect_ids(cfg):
    ids = set()
    for path in [
        ("instructions", "text_instructions"),
        ("instructions", "example_question_sqls"),
        ("instructions", "sql_functions"),
        ("instructions", "join_specs"),
    ]:
        obj = cfg
        for p in path:
            obj = obj.get(p, {} if p != path[-1] else [])
        for item in (obj if isinstance(obj, list) else []):
            if isinstance(item, dict) and item.get("id"):
                ids.add(item["id"])
    snips = cfg.get("instructions", {}).get("sql_snippets", {})
    if isinstance(snips, dict):
        for st in ("filters", "expressions", "measures"):
            for s in snips.get(st, []):
                if s.get("id"):
                    ids.add(s["id"])
    for sq in cfg.get("config", {}).get("sample_questions", []):
        if sq.get("id"):
            ids.add(sq["id"])
    for bm in cfg.get("benchmarks", {}).get("questions", []):
        if bm.get("id"):
            ids.add(bm["id"])
    return ids

existing_ids = collect_ids(new_config)

def unique_id():
    while True:
        nid = genie_id()
        if nid not in existing_ids:
            existing_ids.add(nid)
            return nid

# ── Dedup sets ──────────────────────────────────────────────────────
def _first_str(val):
    if isinstance(val, list) and val:
        return str(val[0]).strip().lower()
    return str(val).strip().lower() if val else ""

existing_example_qs = {_first_str(eq.get("question")) for eq in inst["example_question_sqls"]}
existing_sample_qs = {_first_str(sq.get("question")) for sq in new_config["config"]["sample_questions"]}

existing_snippet_keys = set()
for stype in ("filters", "expressions", "measures"):
    for s in inst["sql_snippets"].get(stype, []):
        key = s.get("display_name", s.get("alias", "")).strip().lower()
        existing_snippet_keys.add((stype, key))

existing_benchmark_qs = {_first_str(bm.get("question")) for bm in new_config["benchmarks"]["questions"]}

changes = []

# ======================================================================
# 1. TEXT INSTRUCTIONS
# ======================================================================
if not inst["text_instructions"]:
    inst["text_instructions"].append({"id": unique_id(), "content": []})
ti_entry = inst["text_instructions"][0]
ti_entry.setdefault("content", [])
existing_inst_text = {t.strip().lower() for t in ti_entry.get("content", []) if t.strip()}

for it in actions.get("text_instructions", []):
    if not it or not isinstance(it, str):
        continue
    if it.strip().lower() not in existing_inst_text:
        ti_entry["content"].append(it)
        existing_inst_text.add(it.strip().lower())
        changes.append(f"  ✅ [instruction] {it[:90]}...")
    else:
        changes.append(f"  ⏭️  [instruction] (dup) {it[:90]}...")

# ======================================================================
# 2. EXAMPLE SQL QUERIES
# ======================================================================
for eq in actions.get("example_sqls", []):
    q, sql = eq.get("question", "").strip(), eq.get("sql", "").strip()
    if not q or not sql:
        continue
    if q.lower() not in existing_example_qs:
        inst["example_question_sqls"].append({"id": unique_id(), "question": [q], "sql": [sql]})
        existing_example_qs.add(q.lower())
        changes.append(f"  ✅ [example_sql] {q[:80]}")
    else:
        changes.append(f"  ⏭️  [example_sql] (dup) {q[:80]}")

# ======================================================================
# 3. SQL EXPRESSIONS (using exact API schema)
#    filters:     {id, display_name, sql: [str]} — ONLY these fields
#    expressions: {id, alias, sql: [str]} — ONLY these fields
#    measures:    {id, alias, sql: [str]} — ONLY these fields
# ======================================================================
TYPE_MAP = {"filter": "filters", "expression": "expressions", "measure": "measures"}

for expr in actions.get("sql_expressions", []):
    etype = expr.get("type", "").strip().lower()
    label = expr.get("display_name_or_alias", "").strip()
    sql_code = expr.get("sql", "").strip()

    if etype not in TYPE_MAP:
        changes.append(f"  ⚠️  [sql_expr] bad type '{etype}' for '{label}'")
        continue
    if not label or not sql_code:
        changes.append(f"  ⚠️  [sql_expr] missing label or sql: {expr}")
        continue

    array_key = TYPE_MAP[etype]
    if (array_key, label.strip().lower()) in existing_snippet_keys:
        changes.append(f"  ⏭️  [sql_expr] (dup) [{etype}] {label}")
        continue

    # Build entry with ONLY the fields supported by the API schema
    entry = {
        "id": unique_id(),
        "sql": [sql_code] if isinstance(sql_code, str) else sql_code
    }

    if etype == "filter":
        entry["display_name"] = label
    else:
        entry["alias"] = label

    # Do NOT add table_identifier, synonyms, or instructions — not in API schema

    inst["sql_snippets"][array_key].append(entry)
    existing_snippet_keys.add((array_key, label.strip().lower()))
    changes.append(f"  ✅ [sql_expr] [{etype}] {'display_name' if etype == 'filter' else 'alias'}=\"{label}\"")

# ======================================================================
# 4. TABLE DESCRIPTIONS
# ======================================================================
tbl_lookup = {t["identifier"]: t for t in
    new_config.get("data_sources", {}).get("tables", []) +
    new_config.get("data_sources", {}).get("metric_views", [])}

for td in actions.get("table_descriptions", []):
    tid, desc = td.get("table_identifier", "").strip(), td.get("description", "").strip()
    if not tid or not desc:
        continue
    if tid in tbl_lookup:
        if not tbl_lookup[tid].get("description"):
            tbl_lookup[tid]["description"] = [desc]
            changes.append(f"  ✅ [table_desc] {tid}")
        else:
            changes.append(f"  ⏭️  [table_desc] already set: {tid}")
    else:
        changes.append(f"  ⚠️  [table_desc] not in space: {tid}")

# ======================================================================
# 5. SAMPLE QUESTIONS
# ======================================================================
for sq in actions.get("sample_questions", []):
    if not sq or not isinstance(sq, str):
        continue
    if sq.strip().lower() not in existing_sample_qs:
        new_config["config"]["sample_questions"].append({"id": unique_id(), "question": [sq]})
        existing_sample_qs.add(sq.strip().lower())
        changes.append(f"  ✅ [sample_q] {sq[:80]}")
    else:
        changes.append(f"  ⏭️  [sample_q] (dup) {sq[:80]}")

# ======================================================================
# 6. BENCHMARKS (using exact API schema)
#    {id, question: [str], answer: [{format: "SQL", content: [str]}]}
# ======================================================================
for bm in actions.get("benchmarks", []):
    q = bm.get("question", "").strip()
    sql = bm.get("sql", "").strip()
    if not q:
        continue
    if q.lower() in existing_benchmark_qs:
        changes.append(f"  ⏭️  [benchmark] (dup) {q[:80]}")
        continue
    if not sql:
        changes.append(f"  ⚠️  [benchmark] no SQL for: {q[:80]}")
        continue
    new_config["benchmarks"]["questions"].append({
        "id": unique_id(),
        "question": [q],
        "answer": [{"format": "SQL", "content": [sql]}],
    })
    existing_benchmark_qs.add(q.lower())
    changes.append(f"  ✅ [benchmark] {q[:80]}")

# ======================================================================
# SORT ALL ARRAYS BY ID (Genie API rejects unsorted)
# ======================================================================
def sort_by_id(arr):
    if isinstance(arr, list):
        arr.sort(key=lambda x: x.get("id", "") if isinstance(x, dict) else "")

sort_by_id(new_config["config"]["sample_questions"])
sort_by_id(inst["example_question_sqls"])
sort_by_id(inst["text_instructions"])
sort_by_id(inst["sql_functions"])
sort_by_id(inst["join_specs"])
sort_by_id(inst["sql_snippets"]["filters"])
sort_by_id(inst["sql_snippets"]["expressions"])
sort_by_id(inst["sql_snippets"]["measures"])
sort_by_id(new_config["benchmarks"]["questions"])

# ======================================================================
# SUMMARY
# ======================================================================
print(f"\n{'='*60}")
print(f"  CHANGE SUMMARY — {'DRY RUN' if DRY_RUN else 'LIVE APPLY'}")
print(f"{'='*60}\n")
for line in changes:
    print(line)

added = sum(1 for l in changes if "✅" in l)
skipped = sum(1 for l in changes if "⏭️" in l)
warns = sum(1 for l in changes if "⚠️" in l)
print(f"\n  {added} additions, {skipped} skipped, {warns} warnings")
print(f"  Backup: {BACKUP_PATH}")

snips = inst["sql_snippets"]
print(f"\n  SQL snippets after merge: filters={len(snips['filters'])}, expressions={len(snips['expressions'])}, measures={len(snips['measures'])}")
print(f"  Benchmarks after merge: {len(new_config['benchmarks']['questions'])}")

# ======================================================================
# APPLY
# ======================================================================
if DRY_RUN:
    print(f"\n  🔍 DRY RUN — no changes applied. Set DRY_RUN = False to apply.")
    proposed = f"/tmp/genie_proposed_{SPACE_ID[:8]}.json"
    with open(proposed, "w") as f:
        json.dump(new_config, f, indent=2)
    print(f"  📄 Proposed config: {proposed}")
else:
    print(f"\n  🚀 APPLYING...")
    try:
        updated = w.genie.update_space(
            space_id=SPACE_ID,
            serialized_space=json.dumps(new_config),
        )
        print(f"  ✅ Updated! Space: {updated.title} ({updated.space_id})")
        print(f"  🔗 {w.config.host.rstrip('/')}/genie/rooms/{SPACE_ID}")
    except Exception as e:
        print(f"  ❌ ERROR: {e}")
        print(f"     Backup: {BACKUP_PATH}")
        fail_path = f"/tmp/genie_failed_{SPACE_ID[:8]}.json"
        with open(fail_path, "w") as f:
            json.dump(new_config, f, indent=2)
        print(f"     Failed config dumped to: {fail_path}")
        print(f"\n     To debug, inspect the JSON and compare with backup:")
        print(f"       import json")
        print(f"       failed = json.load(open('{fail_path}'))")
        print(f"       backup = json.load(open('{BACKUP_PATH}'))")
        raise

# COMMAND ----------

# ── Optional: Apply UC column descriptions ──────────────────────────
APPLY_UC_DESCRIPTIONS = False

if APPLY_UC_DESCRIPTIONS:
    col_descs = actions.get("column_descriptions", [])
    if not col_descs:
        print("⚠️  No column descriptions to apply.")
    else:
        print(f"🔧 Applying {len(col_descs)} UC column descriptions...\n")
        ok, fail = 0, 0
        for cd in col_descs:
            tbl, col, desc = cd.get("table_identifier","").strip(), cd.get("column_name","").strip(), cd.get("description","").strip()
            if not all([tbl, col, desc]):
                continue
            try:
                spark.sql(f"ALTER TABLE {tbl} ALTER COLUMN `{col}` COMMENT '{desc.replace(chr(39), chr(39)+chr(39))}'")
                print(f"  ✅ {tbl}.{col}")
                ok += 1
            except Exception as e:
                print(f"  ⚠️  {tbl}.{col}: {e}")
                fail += 1
        print(f"\n  Done: {ok} applied, {fail} failed.")
else:
    print("⏭️  UC column descriptions skipped. Set APPLY_UC_DESCRIPTIONS = True.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Quick Reference
# MAGIC
# MAGIC | Check | Source |
# MAGIC |---|---|
# MAGIC | **Human feedback → fix plans** | User reports |
# MAGIC | Column descriptions | [Best practices](https://docs.databricks.com/aws/en/genie/best-practices) |
# MAGIC | Table descriptions (Genie-scoped) | [Best practices](https://docs.databricks.com/aws/en/genie/best-practices) |
# MAGIC | Table count ≤ 5 | [Best practices](https://docs.databricks.com/aws/en/genie/best-practices) |
# MAGIC | Example SQL queries | [Best practices](https://docs.databricks.com/aws/en/genie/best-practices) |
# MAGIC | SQL expressions (snippets) | [Knowledge store](https://docs.databricks.com/aws/en/genie/knowledge-store) |
# MAGIC | Join specs | [Knowledge store](https://docs.databricks.com/aws/en/genie/knowledge-store) |
# MAGIC | Benchmarks with SQL answers | [Benchmarks](https://docs.databricks.com/aws/en/genie/benchmarks) |
# MAGIC | Clarification instructions | [Best practices](https://docs.databricks.com/aws/en/genie/best-practices) |
