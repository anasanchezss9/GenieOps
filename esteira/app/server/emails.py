"""E-mails da esteira (HTML). O app grava a notificação; o envio sai pelo notificador configurado."""

from __future__ import annotations

import html
import uuid

from . import config

E = html.escape
ASSUNTO = "[Esteira Genie · {empresa}]"


def _base(titulo: str, cor: str, corpo: str, botao_txt: str, botao_url: str) -> str:
    return f"""<div style="font-family:Arial,Helvetica,sans-serif;background:#F9F7F4;padding:24px">
<div style="max-width:640px;margin:0 auto;background:#fff;border:1px solid #E4E2DD;border-radius:12px;overflow:hidden">
<div style="background:#1B3139;color:#fff;padding:16px 22px;font-size:14px">Esteira de Genie Agents · {E(config.EMPRESA)}</div>
<div style="border-left:6px solid {cor};padding:20px 22px">
<h2 style="margin:0 0 10px;color:#1B3139;font-size:20px">{E(titulo)}</h2>
{corpo}
<p style="margin:22px 0 4px"><a href="{E(botao_url)}" style="background:#FF3621;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:bold">{E(botao_txt)}</a></p>
</div>
<div style="padding:12px 22px;color:#8A8580;font-size:12px;border-top:1px solid #E4E2DD">Mensagem automática da esteira (Databricks Asset Bundles + GenieOps). Dados fictícios de demonstração.</div>
</div></div>"""


def _link(p: dict) -> str:
    return f"{config.APP_URL}/#/promocoes/{p['id']}" if config.APP_URL else "#"


def _tabela_perguntas(perguntas: list[dict]) -> str:
    linhas = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #eee'>{E(q.get('pergunta') or '')}</td>"
        f"<td style='padding:6px 8px;border-bottom:1px solid #eee;color:#D92D20'>{E(', '.join(q.get('motivos') or []) or 'resposta diferente')}</td></tr>"
        for q in perguntas)
    return ("<table style='border-collapse:collapse;width:100%;font-size:13px;margin-top:8px'><tr>"
            "<th style='text-align:left;padding:6px 8px;background:#FCFBF9'>Pergunta que falhou</th>"
            "<th style='text-align:left;padding:6px 8px;background:#FCFBF9'>Motivo</th></tr>" + linhas + "</table>")


def reprovado(p: dict) -> dict:
    g = p["gate"]
    b = g["benchmark"]
    erradas = [q for q in b["perguntas"] if q.get("avaliacao") != "GOOD"]
    pend = [r for r in g["requisitos"] if not r["ok"]]
    corpo = (f"<p style='color:#3A3838'>Olá, {E(p['curadora_nome'])}. O agente <b>{E(p['titulo'])}</b> não passou no gate de homologação "
             f"(tentativa {p['tentativa']}).</p>"
             f"<p style='font-size:28px;margin:8px 0;color:#D92D20'><b>{round(100 * b['acuracia'], 1)}%</b> "
             f"<span style='font-size:14px;color:#5A5755'>no benchmark ({b['num_correct']} de {b['num_questions']}) · mínimo {int(100 * config.LIMIAR)}%</span></p>"
             + (f"<p style='color:#D92D20'>Requisitos pendentes: {E('; '.join(r['nome'] for r in pend))}</p>" if pend else "<p style='color:#0F8A5F'>Todos os requisitos de documentação atendidos.</p>")
             + _tabela_perguntas(erradas)
             + "<p style='color:#3A3838;margin-top:14px'>No app você vê o SQL gerado pelo Genie e o esperado de cada pergunta e as sugestões do GenieOps. "
               "Corrija no agente de desenvolvimento (o Genie Code ajuda) e envie de novo.</p>")
    return _notif(p, [p["curadora"]], f"{ASSUNTO.format(empresa=config.EMPRESA)} Reprovado na homologação: {p['titulo']}",
                  _base("Reprovado na homologação", "#D92D20", corpo, "Ver resultado no app", _link(p)), "reprovado")


def aprovar(p: dict) -> dict:
    b = p["gate"]["benchmark"]
    corpo = (f"<p style='color:#3A3838'>Olá, {E(config.TECHLEAD_NOME)}. {E(p['curadora_nome'])} pediu para publicar <b>{E(p['titulo'])}</b> em produção.</p>"
             f"<p style='font-size:28px;margin:8px 0;color:#0F8A5F'><b>{round(100 * b['acuracia'], 1)}%</b> "
             f"<span style='font-size:14px;color:#5A5755'>no benchmark de homologação ({b['num_correct']} de {b['num_questions']})</span></p>"
             f"<p style='color:#3A3838'>{len(p['gate']['requisitos'])} requisitos atendidos: descrição, instruções, benchmarks, exemplos de SQL, tabelas e colunas descritas no Unity Catalog e nenhuma referência ao ambiente de dev.</p>"
             "<p style='color:#3A3838'>Revise o resultado e aprove ou recuse a ida para produção.</p>")
    return _notif(p, [config.TECHLEAD_EMAIL], f"{ASSUNTO.format(empresa=config.EMPRESA)} Aprovação pendente: {p['titulo']}",
                  _base("Aprovação pendente para produção", "#E0A63A", corpo, "Revisar e aprovar", _link(p)), "aprovacao")


def recusado(p: dict) -> dict:
    a = p["aprovacao"]
    corpo = (f"<p style='color:#3A3838'>{E(a['nome'])} recusou a publicação de <b>{E(p['titulo'])}</b>.</p>"
             f"<p style='color:#3A3838'>Comentário: {E(a.get('comentario') or '-')}</p>")
    return _notif(p, [p["curadora"]], f"{ASSUNTO.format(empresa=config.EMPRESA)} Publicação recusada: {p['titulo']}",
                  _base("Publicação recusada", "#D92D20", corpo, "Ver no app", _link(p)), "recusado")


def certificado(p: dict) -> dict:
    c = p["certificacao"]
    corpo = (f"<p style='color:#3A3838'><b>{E(p['titulo'])}</b> está publicado em produção e certificado.</p>"
             f"<p style='font-size:28px;margin:8px 0;color:#0F8A5F'><b>{round(100 * c['acuracia'], 1)}%</b> "
             f"<span style='font-size:14px;color:#5A5755'>no benchmark de produção ({c['num_correct']} de {c['num_questions']})</span></p>"
             f"<p style='color:#3A3838'>Aprovado por {E(p['aprovacao']['nome'])} em {E(p['aprovacao']['em'])}. O monitoramento do GenieOps (coletar e avaliar) já está configurado.</p>")
    return _notif(p, [p["curadora"], config.TECHLEAD_EMAIL], f"{ASSUNTO.format(empresa=config.EMPRESA)} Certificado em produção: {p['titulo']}",
                  _base("Certificado em produção", "#0F8A5F", corpo, "Ver agente certificado", _link(p)), "certificado")


def _notif(p, para, assunto, corpo_html, tipo):
    return {"id": uuid.uuid4().hex[:12], "promocao_id": p["id"], "tipo": tipo, "para": para, "assunto": assunto, "html": corpo_html}
