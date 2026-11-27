"""Funções do GenieOps no app.

- Otimizar (inspirado no notebook 03, genie-room-analyzer): um LLM recebe a configuração do agente
  e as perguntas do benchmark que falharam (SQL do Genie x SQL esperado) e devolve correções
  estruturadas e um prompt pronto para o Genie Code.
- Coletar e Avaliar (notebooks 01 e 02): dispara o job genieops_monitoramento em produção e lê o
  resumo. Para a demonstração, simula perguntas de usuários no agente de produção.
"""

from __future__ import annotations

import json
import re
import threading

from databricks.sdk.service.serving import ChatMessage, ChatMessageRole

from . import config, pipeline
from .db import STORE, T, agora, lit, sp, sql

PROMPT = """Você é o analisador do GenieOps. Um Genie Agent da {empresa} reprovou no gate de homologação.
Analise a configuração e as perguntas de benchmark que falharam e proponha correções na CONFIGURAÇÃO do agente
(instruções de texto, expressões SQL, exemplos de pergunta e SQL), seguindo as boas práticas de curadoria do Genie.
Não proponha mudar as perguntas de benchmark nem os dados.

## Instruções atuais do agente
{instrucoes}

## Tabelas
{tabelas}

## Perguntas que falharam (SQL gerado pelo Genie x SQL esperado)
{falhas}

Responda SOMENTE com um JSON válido, em português, no formato:
{{"diagnostico": "2 a 3 frases explicando a causa comum das falhas",
  "sugestoes": [{{"tipo": "instrucao" | "expressao_sql" | "exemplo_sql", "titulo": "curto", "conteudo": "texto ou SQL pronto para colar", "perguntas_afetadas": ["..."]}}],
  "prompt_genie_code": "pedido curto e direto para o Genie Code aplicar as correções no agente de desenvolvimento"}}
"""


def analisar(promocao_id: str) -> dict:
    p = STORE.promocoes[promocao_id]
    g = p.get("gate") or {}
    falhas = [q for q in (g.get("benchmark") or {}).get("perguntas", []) if q.get("avaliacao") != "GOOD"]
    if not falhas:
        raise ValueError("Não há perguntas com falha para analisar.")
    d = sp().api_client.do("GET", f"/api/2.0/genie/spaces/{p['hml']['space_id']}", query={"include_serialized_space": "true"})
    ss = json.loads(d["serialized_space"])
    ins = "".join("".join(t.get("content", [])) for t in ss.get("instructions", {}).get("text_instructions", []))
    tabelas = "\n".join(f"- {t['identifier']}" for t in ss.get("data_sources", {}).get("tables", []))
    txt_falhas = "\n\n".join(f"Pergunta: {q['pergunta']}\nMotivos: {', '.join(q.get('motivos') or [])}\nSQL do Genie: {q.get('sql_genie')}\nSQL esperado: {q.get('sql_esperado')}" for q in falhas)
    prompt = PROMPT.format(empresa=config.EMPRESA, instrucoes=ins or "(vazias)", tabelas=tabelas, falhas=txt_falhas)
    # As correções são aplicadas no agente de desenvolvimento: SQL com o schema de dev.
    ctx = p.get("contexto") or {}
    schema_dev = ctx.get("schema_dev")
    if schema_dev:
        schema_hml = re.sub(r"_dev$", "_hml", schema_dev)
        prompt = prompt.replace(f".{schema_hml}.", f".{schema_dev}.")
    r = sp().serving_endpoints.query(name=config.LLM_ENDPOINT, messages=[ChatMessage(role=ChatMessageRole.USER, content=prompt)], max_tokens=2500, temperature=0.1)
    texto = r.choices[0].message.content if r.choices else ""
    m = re.search(r"\{.*\}", texto, re.S)
    out = json.loads(m.group(0)) if m else {"diagnostico": texto, "sugestoes": [], "prompt_genie_code": ""}
    out["gerado_em"] = agora()
    out["modelo"] = config.LLM_ENDPOINT
    p["sugestoes"] = out
    STORE.salvar(p)
    return out


PERGUNTAS_USO = [
    "Qual foi a receita líquida de outubro de 2026?",
    "Quais as 5 lojas com maior receita líquida no ano fiscal 2026?",
    "Qual a receita líquida por canal no terceiro trimestre fiscal de 2026?",
    "Quantas devoluções por motivo tivemos em outubro de 2026?",
    "Qual categoria de produto mais vendeu em receita líquida em 2026?",
    "Quantos clientes Bricks Club Ouro compraram pelo App em 2026?",
]


def simular_uso(promocao_id: str) -> None:
    p = STORE.promocoes[promocao_id]
    sid = p["prd"]["space_id"]
    p["uso"] = {"status": "rodando", "inicio": agora(), "perguntas": []}
    STORE.salvar(p)

    def work():
        w = sp()
        for q in PERGUNTAS_USO:
            try:
                msg = w.genie.start_conversation_and_wait(space_id=sid, content=q)
                ok = str(msg.status).split(".")[-1] == "COMPLETED"
            except Exception:  # noqa: BLE001
                ok = False
            p["uso"]["perguntas"].append({"pergunta": q, "ok": ok})
            STORE.salvar(p)
        p["uso"]["status"] = "ok"
        p["uso"]["fim"] = agora()
        STORE.salvar(p)

    threading.Thread(target=work, daemon=True).start()


def monitorar(promocao_id: str) -> None:
    p = STORE.promocoes[promocao_id]
    job = p["prd"]["jobs"]["genieops_monitoramento"]["id"]
    p["monitoramento"] = {"status": "rodando", "inicio": agora()}
    STORE.salvar(p)

    def work():
        try:
            w = sp()
            run = w.jobs.run_now(job_id=int(job))
            p["monitoramento"]["run_url"] = w.jobs.get_run(run.run_id).run_page_url
            STORE.salvar(p)
            while True:
                r = w.jobs.get_run(run.run_id)
                if str(r.state.life_cycle_state).split(".")[-1] in ("TERMINATED", "INTERNAL_ERROR", "SKIPPED"):
                    break
                threading.Event().wait(8)
            rows = sql(f"SELECT executado_em, conversas_novas, traces_novos, avaliadas, juizes, experimento FROM {T('genieops_resumo')} "
                       f"WHERE space_id = {lit(p['prd']['space_id'])} ORDER BY executado_em DESC LIMIT 1")
            res = str(r.state.result_state).split(".")[-1]
            p["monitoramento"].update(status="ok" if res == "SUCCESS" and rows else "falha", fim=agora(), resultado=res)
            if rows:
                row = rows[0]
                p["monitoramento"].update(conversas=int(row["conversas_novas"]), traces=int(row["traces_novos"]),
                                          avaliadas=int(row["avaliadas"]), juizes=json.loads(row["juizes"]), experimento=row["experimento"])
        except Exception as exc:  # noqa: BLE001
            p["monitoramento"].update(status="falha", erro=str(exc)[:300])
        STORE.salvar(p)

    threading.Thread(target=work, daemon=True).start()


__all__ = ["analisar", "simular_uso", "monitorar", "pipeline"]
