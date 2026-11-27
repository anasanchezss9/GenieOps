"""SQL no warehouse (como o service principal do app) e estado da esteira em tabelas Delta."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementState

from . import config

_w = None
_lock = threading.RLock()


def sp() -> WorkspaceClient:
    """Cliente do service principal do app (ou do perfil local nos testes)."""
    global _w
    if _w is None:
        _w = WorkspaceClient(profile=config.PERFIL_LOCAL) if (config.PERFIL_LOCAL and not config.IS_APP) else WorkspaceClient()
    return _w


def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dt.datetime):
        return f"TIMESTAMP'{v.strftime('%Y-%m-%d %H:%M:%S')}'"
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def sql(statement: str) -> list[dict]:
    w = sp()
    r = w.statement_execution.execute_statement(statement=statement, warehouse_id=config.WAREHOUSE_ID, wait_timeout="50s")
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(1)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"SQL falhou: {r.status.error.message if r.status.error else r.status.state}")
    if not r.manifest or not r.manifest.schema:
        return []
    cols = [c.name for c in r.manifest.schema.columns]
    return [dict(zip(cols, row)) for row in ((r.result.data_array if r.result else None) or [])]


def T(nome: str) -> str:
    return f"`{config.CATALOGO}`.`{config.SCHEMA_ESTEIRA}`.`{nome}`"


def agora() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).strftime("%Y-%m-%d %H:%M:%S")


class Store:
    """Promoções e notificações. Cache em memória, gravado em Delta a cada mudança."""

    def __init__(self):
        self.promocoes: dict[str, dict] = {}
        self.notificacoes: dict[str, dict] = {}

    def init(self):
        sql(f"CREATE TABLE IF NOT EXISTS {T('promocoes')} (id STRING, dev_space_id STRING, atualizado_em STRING, estado STRING)")
        sql(f"CREATE TABLE IF NOT EXISTS {T('notificacoes')} (id STRING, criado_em STRING, enviado_em STRING, dados STRING)")
        for r in sql(f"SELECT id, estado FROM {T('promocoes')}"):
            self.promocoes[r["id"]] = json.loads(r["estado"])
        for r in sql(f"SELECT id, enviado_em, dados FROM {T('notificacoes')}"):
            n = json.loads(r["dados"])
            n["enviado_em"] = r["enviado_em"]
            self.notificacoes[r["id"]] = n

    def salvar(self, p: dict):
        with _lock:
            p["atualizado_em"] = agora()
            self.promocoes[p["id"]] = p
            estado = json.dumps(p, ensure_ascii=False, default=str)
        sql(f"MERGE INTO {T('promocoes')} t USING (SELECT {lit(p['id'])} AS id, {lit(p['dev_space_id'])} AS dev_space_id, "
            f"{lit(p['atualizado_em'])} AS atualizado_em, {lit(estado)} AS estado) s ON t.id = s.id "
            "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *")

    def notificar(self, n: dict):
        n["criado_em"] = agora()
        n["enviado_em"] = None
        self.notificacoes[n["id"]] = n
        sql(f"INSERT INTO {T('notificacoes')} VALUES ({lit(n['id'])}, {lit(n['criado_em'])}, NULL, {lit(json.dumps(n, ensure_ascii=False))})")

    def marcar_enviada(self, nid: str):
        n = self.notificacoes.get(nid)
        if n:
            n["enviado_em"] = agora()
            sql(f"UPDATE {T('notificacoes')} SET enviado_em = {lit(n['enviado_em'])} WHERE id = {lit(nid)}")

    def limpar(self):
        sql(f"DELETE FROM {T('promocoes')}")
        sql(f"DELETE FROM {T('notificacoes')}")
        self.promocoes.clear()
        self.notificacoes.clear()


STORE = Store()
