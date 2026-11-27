"""Configuração do app da esteira de Genie Agents."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("DATABRICKS_APP_PORT") or os.environ.get("PORT") or 8000)
IS_APP = bool(os.environ.get("DATABRICKS_APP_NAME"))

WAREHOUSE_ID = os.environ.get("DATABRICKS_WAREHOUSE_ID", "<warehouse-id>")
CATALOGO = os.environ.get("ESTEIRA_CATALOGO", "main")
SCHEMA_ESTEIRA = os.environ.get("ESTEIRA_SCHEMA", "bricksstore_esteira")
LLM_ENDPOINT = os.environ.get("ESTEIRA_LLM", "databricks-claude-opus-4-6")
APP_URL = os.environ.get("ESTEIRA_APP_URL", "")

# "Meus Genie Agents": agentes na pasta pessoal de desenvolvimento do usuário.
PASTA_DEV = os.environ.get("ESTEIRA_PASTA_DEV", "bricksstore-genie/dev")
LIMIAR = float(os.environ.get("ESTEIRA_LIMIAR", "0.9"))

# Papéis da demonstração (a mesma pessoa faz os dois papéis no vídeo).
CURADORA_EMAIL = os.environ.get("ESTEIRA_CURADORA_EMAIL", "curadora@bricksstore.example")
CURADORA_NOME = os.environ.get("ESTEIRA_CURADORA_NOME", "Ana Sanchez")
TECHLEAD_EMAIL = os.environ.get("ESTEIRA_TECHLEAD_EMAIL", "techlead@bricksstore.example")
TECHLEAD_NOME = os.environ.get("ESTEIRA_TECHLEAD_NOME", "Rafael Moura")
EMPRESA = os.environ.get("ESTEIRA_EMPRESA", "BricksStore")

BUNDLE_TEMPLATE = ROOT / "pipeline_bundle"
WORK_DIR = Path(os.environ.get("ESTEIRA_WORK_DIR", "/tmp/esteira"))
CLI_VERSION = os.environ.get("ESTEIRA_CLI_VERSION", "1.26.0")
# Fora do app (teste local), usa o CLI instalado e este perfil.
PERFIL_LOCAL = os.environ.get("DATABRICKS_CONFIG_PROFILE", "")
