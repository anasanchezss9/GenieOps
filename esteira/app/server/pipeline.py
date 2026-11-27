"""Executor da esteira: dev -> homologação (gate) -> aprovação -> produção (certificação).

Cada promoção roda numa thread. Os passos de bundle usam o Databricks CLI com o service
principal do app; o export do agente de dev usa o token do usuário (o agente é dele).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor

from databricks.sdk import WorkspaceClient

from . import cli, config, emails
from .db import STORE, T, agora, lit, sp, sql

ETAPAS = [
    ("exportar", "Exportar do dev", "databricks bundle generate genie-space"),
    ("preparar", "Preparar o alvo", "preparar_alvo.py troca o schema de dev pelo do alvo"),
    ("deploy_hml", "Deploy em homologação", "databricks bundle deploy -t hml"),
    ("gate", "Gate de homologação", "requisitos + benchmark de pelo menos 90%"),
    ("aprovacao", "Aprovação do tech lead", "e-mail e visão de tech lead no app"),
    ("deploy_prd", "Deploy em produção", "databricks bundle deploy -t prd"),
    ("certificacao", "Certificação em produção", "benchmark de fumaça e registro"),
]
ATIVOS = {"EM_HOMOLOGACAO", "PUBLICANDO"}
PYTHON = os.path.abspath(sys.executable)


# ---------------------------------------------------------------------------
# Agentes do usuário
# ---------------------------------------------------------------------------
def cliente_usuario(token: str | None) -> WorkspaceClient:
    if not token:
        return sp()
    host = sp().config.host
    return WorkspaceClient(host=host, token=token, auth_type="pat")


def meus_agentes(email: str, token: str | None) -> list[dict]:
    w = cliente_usuario(token)
    spaces, page = [], None
    while True:
        q = {"page_size": 100, **({"page_token": page} if page else {})}
        r = w.api_client.do("GET", "/api/2.0/genie/spaces", query=q)
        spaces += r.get("spaces") or []
        page = r.get("next_page_token")
        if not page:
            break
    prefixo = f"/Users/{email}/{config.PASTA_DEV}".rstrip("/")

    def detalhe(s):
        try:
            d = w.api_client.do("GET", f"/api/2.0/genie/spaces/{s['space_id']}")
            return d if (d.get("parent_path") or "").rstrip("/").startswith(prefixo) else None
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        meus = [d for d in pool.map(detalhe, spaces) if d]
    out = []
    for d in sorted(meus, key=lambda x: x.get("title") or ""):
        promos = sorted([p for p in STORE.promocoes.values() if p["dev_space_id"] == d["space_id"]], key=lambda p: p["criado_em"])
        ultima = promos[-1] if promos else None
        certificada = next((p for p in reversed(promos) if p["status"] == "CERTIFICADO"), None)
        out.append({"space_id": d["space_id"], "titulo": d.get("title"), "descricao": d.get("description"),
                    "atualizado": d.get("update_time"), "url": f"{sp().config.host}/genie/rooms/{d['space_id']}",
                    "ultima": resumo(ultima) if ultima else None, "certificada": resumo(certificada) if certificada else None,
                    "tentativas": len(promos)})
    return out


def resumo(p: dict) -> dict:
    g = p.get("gate") or {}
    b = g.get("benchmark") or {}
    return {"id": p["id"], "status": p["status"], "titulo": p["titulo"], "tentativa": p["tentativa"], "criado_em": p["criado_em"],
            "atualizado_em": p.get("atualizado_em"), "curadora_nome": p["curadora_nome"], "acuracia": b.get("acuracia"),
            "etapa_atual": next((k for k, *_ in ETAPAS if (p["etapas"].get(k) or {}).get("status") in ("rodando", "falha", "aguardando")), None),
            "prd_url": (p.get("prd") or {}).get("url"), "hml_url": (p.get("hml") or {}).get("url"),
            "certificacao": p.get("certificacao")}


# ---------------------------------------------------------------------------
# Promoção
# ---------------------------------------------------------------------------
def _slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


def _etapa(p, chave, status, info=None):
    e = p["etapas"].setdefault(chave, {"log": []})
    if status == "rodando":
        e["inicio"] = agora()
    if status in ("ok", "falha"):
        e["fim"] = agora()
    e["status"] = status
    if info:
        e.setdefault("info", {}).update(info)
    STORE.salvar(p)


def _logger(p, chave):
    def log(linha: str):
        e = p["etapas"].setdefault(chave, {"log": []})
        e.setdefault("log", []).append(linha[:400])
    return log


def nova_promocao(dev_space_id: str, email: str, token: str | None) -> dict:
    if any(p["dev_space_id"] == dev_space_id and p["status"] in ATIVOS for p in STORE.promocoes.values()):
        raise ValueError("Já existe uma promoção em andamento para este agente.")
    w = cliente_usuario(token)
    d = w.api_client.do("GET", f"/api/2.0/genie/spaces/{dev_space_id}")
    tentativa = 1 + sum(1 for p in STORE.promocoes.values() if p["dev_space_id"] == dev_space_id)
    p = {"id": uuid.uuid4().hex[:10], "dev_space_id": dev_space_id, "titulo": d.get("title"), "descricao": d.get("description") or "",
         "curadora": email, "curadora_nome": config.CURADORA_NOME if email == config.CURADORA_EMAIL else email.split("@")[0],
         "tentativa": tentativa, "status": "EM_HOMOLOGACAO", "criado_em": agora(),
         "etapas": {k: {"status": "pendente", "log": []} for k, *_ in ETAPAS},
         "dev": {"space_id": dev_space_id, "url": f"{sp().config.host}/genie/rooms/{dev_space_id}"}}
    STORE.salvar(p)
    threading.Thread(target=_rodar_homologacao, args=(p, token), daemon=True).start()
    return p


def _pasta_bundle(p):
    d = config.WORK_DIR / f"agente-{p['dev_space_id'][:12]}"
    if d.exists():
        for sub in ("src", "build", ".gerado"):
            shutil.rmtree(d / sub, ignore_errors=True)
    shutil.copytree(config.BUNDLE_TEMPLATE, d, dirs_exist_ok=True, ignore=shutil.ignore_patterns("build", ".databricks", "__pycache__"))
    yml = (d / "databricks.yml").read_text(encoding="utf-8")
    nome = "esteira-genie-" + _slug(p["titulo"])
    (d / "databricks.yml").write_text(re.sub(r"name: esteira-genie-[\w-]+", f"name: {nome}", yml, count=1), encoding="utf-8")
    return d


def _pasta_existente(p):
    from pathlib import Path

    return Path(p["contexto"]["pasta"])


def _vars(p, schema_alvo, catalogo) -> dict:
    titulo = re.sub(r"\s*\[dev\]\s*$", "", p["titulo"] or "Genie Agent")
    return {"titulo": titulo, "descricao": p["descricao"] or titulo, "curadora_email": p["curadora"],
            "techlead_email": config.TECHLEAD_EMAIL, "schema_dados": schema_alvo, "catalogo": catalogo,
            "schema_esteira": config.SCHEMA_ESTEIRA, "warehouse_id": config.WAREHOUSE_ID}


def _exportar(p, token, pasta) -> tuple[str, str]:
    log = _logger(p, "exportar")
    _etapa(p, "exportar", "rodando")
    code, out = cli.rodar(["bundle", "generate", "genie-space", "--existing-id", p["dev_space_id"], "--key", "agente",
                           "-d", ".gerado/resources", "-s", ".gerado/src", "--force", "-t", "dev"], pasta, token_usuario=token, log=log)
    gerado = pasta / ".gerado" / "src" / "agente.geniespace.json"
    (pasta / "src").mkdir(exist_ok=True)
    if code == 0 and gerado.exists():
        shutil.copy(gerado, pasta / "src" / "agente.geniespace.json")
    else:
        log("CLI sem acesso com o token do usuário; exportando pela API de Genie Agents (mesmo conteúdo).")
        d = cliente_usuario(token).api_client.do("GET", f"/api/2.0/genie/spaces/{p['dev_space_id']}", query={"include_serialized_space": "true"})
        (pasta / "src" / "agente.geniespace.json").write_text(json.dumps(json.loads(d["serialized_space"]), indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    ss = json.loads((pasta / "src" / "agente.geniespace.json").read_text(encoding="utf-8"))
    tabelas = [t["identifier"] for t in ss.get("data_sources", {}).get("tables", [])]
    if not tabelas:
        raise ValueError("O agente de dev não tem tabelas.")
    catalogo, schema_dev = tabelas[0].split(".")[:2]
    log(f"{len(tabelas)} tabelas em {catalogo}.{schema_dev}; {len(ss.get('benchmarks', {}).get('questions', []))} perguntas de benchmark")
    _etapa(p, "exportar", "ok", {"tabelas": tabelas, "benchmarks": len(ss.get("benchmarks", {}).get("questions", []))})
    return catalogo, schema_dev


def _preparar(p, pasta, alvo, schema_dev) -> str:
    chave = "preparar" if alvo == "hml" else "deploy_prd"
    log = _logger(p, chave)
    if alvo == "hml":
        _etapa(p, "preparar", "rodando")
    schema_alvo = re.sub(r"_dev$", f"_{alvo}", schema_dev)
    if schema_alvo == schema_dev:
        raise ValueError(f"O schema de dev ({schema_dev}) precisa terminar em _dev para a esteira saber o schema de {alvo}.")
    r = subprocess.run([PYTHON, "preparar_alvo.py", alvo, "--schema-origem", schema_dev, "--schema-alvo", schema_alvo],
                       cwd=str(pasta), capture_output=True, text=True)
    log(f"$ python preparar_alvo.py {alvo} --schema-origem {schema_dev} --schema-alvo {schema_alvo}")
    log("  " + (r.stdout or r.stderr).strip())
    if r.returncode:
        raise RuntimeError(r.stderr[-400:])
    if alvo == "hml":
        _etapa(p, "preparar", "ok", {"schema_alvo": schema_alvo})
    return schema_alvo


def _deploy(p, pasta, alvo, schema_alvo, catalogo) -> dict:
    chave = f"deploy_{alvo}"
    log = _logger(p, chave)
    _etapa(p, chave, "rodando")
    v = _vars(p, schema_alvo, catalogo)
    log(f"Variáveis do bundle: schema_dados={schema_alvo}, titulo={v['titulo']}, curadora_email={v['curadora_email']}")
    for args in (["bundle", "validate", "-t", alvo], ["bundle", "deploy", "-t", alvo, "--auto-approve"]):
        code, out = cli.rodar(args, pasta, log=log, variaveis=v)
        if code:
            raise RuntimeError(f"{' '.join(args[:3])} falhou: {out[-300:]}")
    code, out = cli.rodar(["bundle", "summary", "-t", alvo, "-o", "json"], pasta, variaveis=v)
    res = json.loads(out[out.index("{"):])["resources"]
    ag = res["genie_spaces"]["agente"]
    jobs = {k: {"id": j.get("id"), "url": j.get("url")} for k, j in res.get("jobs", {}).items()}
    info = {"space_id": ag.get("id"), "url": ag.get("url"), "jobs": jobs}
    log(f"Genie Agent em {alvo}: {ag.get('id')}")
    _etapa(p, chave, "ok", info)
    return info


def _rodar_job(p, chave, job_id, params) -> dict:
    log = _logger(p, chave)
    w = sp()
    run = w.jobs.run_now(job_id=int(job_id), job_parameters=params)
    info = w.jobs.get_run(run.run_id)
    _etapa(p, chave, "rodando", {"run_id": run.run_id, "run_url": info.run_page_url})
    log(f"Job iniciado: run {run.run_id}")
    while True:
        r = w.jobs.get_run(run.run_id)
        estado = str(r.state.life_cycle_state).split(".")[-1]
        if estado in ("TERMINATED", "INTERNAL_ERROR", "SKIPPED"):
            log(f"Job terminou: {str(r.state.result_state).split('.')[-1]}")
            return {"run_id": run.run_id, "resultado": str(r.state.result_state).split(".")[-1]}
        time.sleep(8)


def _ler_resultado(tabela: str, promocao_id: str) -> dict | None:
    rows = sql(f"SELECT aprovado, acuracia, num_correct, num_questions, mensagem, detalhes FROM {T(tabela)} "
               f"WHERE promocao_id = {lit(promocao_id)} ORDER BY executado_em DESC LIMIT 1")
    if not rows:
        return None
    r = rows[0]
    det = json.loads(r["detalhes"])
    return {"aprovado": str(r["aprovado"]).lower() == "true", "mensagem": r["mensagem"], "requisitos": det.get("requisitos", []),
            "benchmark": det.get("benchmark", {}), "acuracia": float(r["acuracia"]), "num_correct": int(r["num_correct"]),
            "num_questions": int(r["num_questions"])}


def _rodar_homologacao(p, token):
    etapa = "exportar"
    try:
        pasta = _pasta_bundle(p)
        catalogo, schema_dev = _exportar(p, token, pasta)
        etapa = "preparar"
        schema_hml = _preparar(p, pasta, "hml", schema_dev)
        etapa = "deploy_hml"
        p["hml"] = _deploy(p, pasta, "hml", schema_hml, catalogo)
        p["contexto"] = {"catalogo": catalogo, "schema_dev": schema_dev, "pasta": str(pasta)}
        etapa = "gate"
        _rodar_job(p, "gate", p["hml"]["jobs"]["gate_homologacao"]["id"], {"promocao_id": p["id"], "limiar": str(config.LIMIAR)})
        g = _ler_resultado("gate_resultados", p["id"])
        if not g:
            raise RuntimeError("O gate terminou sem gravar resultado.")
        p["gate"] = g
        if g["aprovado"]:
            p["status"] = "AGUARDANDO_APROVACAO"
            _etapa(p, "gate", "ok", {"mensagem": g["mensagem"]})
            _etapa(p, "aprovacao", "aguardando")
            STORE.notificar(emails.aprovar(p))
        else:
            p["status"] = "REPROVADO"
            _etapa(p, "gate", "falha", {"mensagem": g["mensagem"]})
            STORE.notificar(emails.reprovado(p))
    except Exception as exc:  # noqa: BLE001
        p["status"] = "ERRO"
        p["erro"] = str(exc)[:600]
        _logger(p, etapa)(f"ERRO: {exc}")
        _etapa(p, etapa, "falha")


def decidir(promocao_id: str, decisao: str, comentario: str) -> dict:
    p = STORE.promocoes[promocao_id]
    if p["status"] != "AGUARDANDO_APROVACAO":
        raise ValueError("Esta promoção não está aguardando aprovação.")
    p["aprovacao"] = {"decisao": decisao, "por": config.TECHLEAD_EMAIL, "nome": config.TECHLEAD_NOME, "em": agora(), "comentario": comentario}
    if decisao != "aprovar":
        p["status"] = "RECUSADO"
        _etapa(p, "aprovacao", "falha")
        STORE.notificar(emails.recusado(p))
        return p
    p["status"] = "PUBLICANDO"
    _etapa(p, "aprovacao", "ok", {"por": config.TECHLEAD_NOME})
    threading.Thread(target=_rodar_producao, args=(p,), daemon=True).start()
    return p


def _rodar_producao(p):
    etapa = "deploy_prd"
    try:
        pasta = _pasta_existente(p)
        if not (pasta / "src" / "agente.geniespace.json").exists():
            raise RuntimeError("Definição do agente não encontrada; reenvie para homologação.")
        _etapa(p, "deploy_prd", "rodando")
        schema_prd = _preparar(p, pasta, "prd", p["contexto"]["schema_dev"])
        p["prd"] = _deploy(p, pasta, "prd", schema_prd, p["contexto"]["catalogo"])
        etapa = "certificacao"
        _rodar_job(p, "certificacao", p["prd"]["jobs"]["certificar_producao"]["id"],
                   {"promocao_id": p["id"], "aprovador": config.TECHLEAD_NOME, "limiar": str(config.LIMIAR)})
        c = _ler_resultado("certificacoes", p["id"])
        if not c or not c["aprovado"]:
            raise RuntimeError((c or {}).get("mensagem") or "Certificação sem resultado.")
        p["certificacao"] = {**c, "em": agora()}
        p["status"] = "CERTIFICADO"
        _etapa(p, "certificacao", "ok", {"mensagem": c["mensagem"]})
        STORE.notificar(emails.certificado(p))
    except Exception as exc:  # noqa: BLE001
        p["status"] = "ERRO"
        p["erro"] = str(exc)[:600]
        _logger(p, etapa)(f"ERRO: {exc}")
        _etapa(p, etapa, "falha")


def retomar():
    """Depois de reiniciar o app, promoções no meio de um passo viram erro (reenviar)."""
    for p in STORE.promocoes.values():
        if p["status"] in ATIVOS:
            p["status"] = "ERRO"
            p["erro"] = "O app reiniciou durante a execução. Envie de novo."
            STORE.salvar(p)


def destruir_tudo() -> list[str]:
    """Remove hml e prd de todos os agentes promovidos (demo) e limpa o estado."""
    feitos = []
    for p in list(STORE.promocoes.values()):
        ctx = p.get("contexto") or {}
        if not ctx.get("pasta"):
            continue
        pasta = _pasta_bundle(p)
        (pasta / "src").mkdir(exist_ok=True)
        if not (pasta / "src" / "agente.geniespace.json").exists():
            (pasta / "src" / "agente.geniespace.json").write_text("{}", encoding="utf-8")
        for alvo in ("prd", "hml"):
            try:
                schema = re.sub(r"_dev$", f"_{alvo}", ctx["schema_dev"])
                (pasta / "build" / alvo).mkdir(parents=True, exist_ok=True)
                (pasta / "build" / alvo / "agente.geniespace.json").write_text("{}", encoding="utf-8")
                cli.rodar(["bundle", "destroy", "-t", alvo, "--auto-approve"], pasta, variaveis=_vars(p, schema, ctx["catalogo"]))
                feitos.append(f"{p['titulo']} {alvo}")
            except Exception:  # noqa: BLE001
                pass
    STORE.limpar()
    for t in ("gate_resultados", "certificacoes", "genieops_resumo"):
        try:
            sql(f"DELETE FROM {T(t)}")
        except Exception:  # noqa: BLE001
            pass
    return feitos
