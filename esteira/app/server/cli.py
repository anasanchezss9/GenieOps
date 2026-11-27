"""Databricks CLI dentro do app: baixa o binário na primeira vez e roda comandos de bundle.

Com o service principal: usa DATABRICKS_HOST/CLIENT_ID/CLIENT_SECRET que o Databricks Apps injeta.
Com o usuário (export do agente de dev): usa o token "em nome do usuário" do app.
"""

from __future__ import annotations

import io
import os
import platform
import shutil
import stat
import subprocess
import urllib.request
import zipfile
from pathlib import Path

from . import config

_BIN: str | None = None


def binario() -> str:
    global _BIN
    if _BIN:
        return _BIN
    if not config.IS_APP and shutil.which("databricks"):
        _BIN = shutil.which("databricks")
        return _BIN
    destino = Path("/tmp/dbcli") / "databricks"
    if not destino.exists():
        arch = "arm64" if platform.machine() in ("aarch64", "arm64") else "amd64"
        url = f"https://github.com/databricks/cli/releases/download/v{config.CLI_VERSION}/databricks_cli_{config.CLI_VERSION}_linux_{arch}.zip"
        dados = urllib.request.urlopen(url, timeout=120).read()
        destino.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            z.extract("databricks", destino.parent)
        destino.chmod(destino.stat().st_mode | stat.S_IEXEC)
    _BIN = str(destino)
    return _BIN


def _env(token_usuario: str | None) -> dict:
    env = dict(os.environ)
    env.pop("DATABRICKS_CONFIG_PROFILE", None) if config.IS_APP else None
    if token_usuario:
        for k in ("DATABRICKS_CLIENT_ID", "DATABRICKS_CLIENT_SECRET", "DATABRICKS_CONFIG_PROFILE"):
            env.pop(k, None)
        host = env.get("DATABRICKS_HOST") or ""
        env["DATABRICKS_HOST"] = host if host.startswith("http") else f"https://{host}"
        env["DATABRICKS_TOKEN"] = token_usuario
        env["DATABRICKS_AUTH_TYPE"] = "pat"
    elif config.IS_APP and env.get("DATABRICKS_HOST") and not env["DATABRICKS_HOST"].startswith("http"):
        env["DATABRICKS_HOST"] = "https://" + env["DATABRICKS_HOST"]
    env["DATABRICKS_CLI_UPGRADE_CHECK"] = "false"
    return env


def rodar(args: list[str], cwd: Path, token_usuario: str | None = None, log=None, timeout: int = 900, variaveis: dict | None = None) -> tuple[int, str]:
    cmd = [binario(), *args]
    env = _env(token_usuario)
    # Variáveis do bundle pelo ambiente: --var separa valores por vírgula.
    env.update({f"BUNDLE_VAR_{k}": str(v) for k, v in (variaveis or {}).items()})
    if log:
        log("$ databricks " + " ".join(args))
    p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    saida = "\n".join(l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip() and "hostmetadata" not in l)
    if log:
        for linha in saida.splitlines()[-12:]:
            log("  " + linha)
    return p.returncode, saida
