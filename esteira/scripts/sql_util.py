"""Execução de SQL no SQL Warehouse pela Statement Execution API (usado pelos scripts locais)."""

from __future__ import annotations

import os
import time

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementState

WAREHOUSE_ID = os.environ.get("DATABRICKS_WAREHOUSE_ID", "<warehouse-id>")


def client() -> WorkspaceClient:
    return WorkspaceClient(profile=os.environ.get("DATABRICKS_CONFIG_PROFILE") or None)


def run(w: WorkspaceClient, sql: str) -> list[dict]:
    resp = w.statement_execution.execute_statement(statement=sql, warehouse_id=WAREHOUSE_ID, wait_timeout="50s")
    while resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(1.5)
        resp = w.statement_execution.get_statement(resp.statement_id)
    if resp.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"SQL falhou: {resp.status.error.message if resp.status.error else resp.status.state}\n{sql[:300]}")
    if not resp.manifest or not resp.manifest.schema:
        return []
    cols = [c.name for c in resp.manifest.schema.columns]
    return [dict(zip(cols, r)) for r in ((resp.result.data_array if resp.result else None) or [])]
