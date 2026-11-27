"""Cria (ou recria) o Genie Agent de desenvolvimento da BricksStore.

    DATABRICKS_CONFIG_PROFILE=<perfil> python3 esteira/scripts/criar_genie_dev.py [--corrigido]

Sem --corrigido, as instruções não explicam duas regras de negócio (receita líquida só com
vendas FATURADO e ano fiscal de fevereiro a janeiro). É de propósito: a demo mostra o gate de
homologação reprovando no benchmark. Com --corrigido, cria a versão já com as regras (usada só
para ensaio).
"""

from __future__ import annotations

import argparse
import json

from sql_util import WAREHOUSE_ID, client

CAT = "main"
SCH = "bricksstore_dev"
T = lambda t: f"{CAT}.{SCH}.{t}"  # noqa: E731
TITULO = "BricksStore · Vendas e Devoluções"
DESCRICAO = ("Agente de vendas, lojas, produtos, clientes e devoluções da BricksStore (varejista fictícia de moda, casa e beleza). "
             "Responde perguntas do time comercial sobre receita, lojas, canais e devoluções.")

INSTRUCOES_BASE = [
    "Você é o analista de vendas da BricksStore, varejista de moda, calçados, casa e beleza com lojas em todo o Brasil.\n",
    "Valores estão em reais (R$). Arredonde valores monetários para 2 casas decimais.\n",
    "Cada linha de fato_vendas é um item de venda; use dim_loja, dim_produto e dim_cliente para descrever lojas, produtos e clientes.\n",
    "Devoluções ficam em fato_devolucoes e se ligam a fato_vendas por id_venda.\n",
]
REGRAS_NEGOCIO = [
    "Receita líquida (ou receita, vendas em reais) é SUM(valor_liquido) somente das vendas com status = 'FATURADO'; vendas CANCELADO nunca entram na receita.\n",
    "O ano fiscal da BricksStore vai de fevereiro a janeiro: o ano fiscal 2026 (AF2026) vai de 01/02/2026 a 31/01/2027 e o AF2025 de 01/02/2025 a 31/01/2026.\n",
    "Trimestres fiscais: T1 = fevereiro a abril, T2 = maio a julho, T3 = agosto a outubro, T4 = novembro a janeiro.\n",
]

BENCH = [
    ("Quantas lojas a BricksStore tem por região?", f"SELECT regiao, COUNT(*) AS lojas FROM {T('dim_loja')} GROUP BY regiao"),
    ("Quantas lojas são do formato Outlet?", f"SELECT COUNT(*) AS lojas FROM {T('dim_loja')} WHERE formato = 'Outlet'"),
    ("Quantos clientes estão no segmento Bricks Club Ouro?", f"SELECT COUNT(*) AS clientes FROM {T('dim_cliente')} WHERE segmento = 'Bricks Club Ouro'"),
    ("Quantos clientes temos em cada UF?", f"SELECT uf, COUNT(*) AS clientes FROM {T('dim_cliente')} GROUP BY uf"),
    ("Quantos produtos existem em cada categoria?", f"SELECT categoria, COUNT(*) AS produtos FROM {T('dim_produto')} GROUP BY categoria"),
    ("Qual o preço de lista médio dos produtos de Calçados?", f"SELECT ROUND(AVG(preco_lista), 2) AS preco_medio FROM {T('dim_produto')} WHERE categoria = 'Calçados'"),
    ("Qual foi a loja inaugurada mais recentemente?", f"SELECT nome_loja, data_abertura FROM {T('dim_loja')} ORDER BY data_abertura DESC LIMIT 1"),
    ("Quantas devoluções aconteceram por motivo em 2026?", f"SELECT motivo, COUNT(*) AS devolucoes FROM {T('fato_devolucoes')} WHERE YEAR(data_devolucao) = 2026 GROUP BY motivo"),
    ("Qual o valor total devolvido em outubro de 2026?", f"SELECT ROUND(SUM(valor_devolvido), 2) AS valor_devolvido FROM {T('fato_devolucoes')} WHERE data_devolucao BETWEEN DATE'2026-10-01' AND DATE'2026-10-31'"),
    ("Quantos itens de venda foram cancelados em setembro de 2026?", f"SELECT COUNT(*) AS itens_cancelados FROM {T('fato_vendas')} WHERE status = 'CANCELADO' AND data_venda BETWEEN DATE'2026-09-01' AND DATE'2026-09-30'"),
    ("Quantas lojas existem na cidade de São Paulo?", f"SELECT COUNT(*) AS lojas FROM {T('dim_loja')} WHERE cidade = 'São Paulo'"),
    ("Quantos clientes se cadastraram em 2025?", f"SELECT COUNT(*) AS clientes FROM {T('dim_cliente')} WHERE YEAR(data_cadastro) = 2025"),
    ("Qual o motivo de devolução mais frequente?", f"SELECT motivo, COUNT(*) AS devolucoes FROM {T('fato_devolucoes')} GROUP BY motivo ORDER BY devolucoes DESC LIMIT 1"),
    ("Quantas lojas de cada formato existem na região Nordeste?", f"SELECT formato, COUNT(*) AS lojas FROM {T('dim_loja')} WHERE regiao = 'Nordeste' GROUP BY formato"),
    ("Quantos produtos têm preço de lista acima de 400 reais?", f"SELECT COUNT(*) AS produtos FROM {T('dim_produto')} WHERE preco_lista > 400"),
    ("Qual foi a receita líquida de setembro de 2026?", f"SELECT ROUND(SUM(valor_liquido), 2) AS receita_liquida FROM {T('fato_vendas')} WHERE status = 'FATURADO' AND data_venda BETWEEN DATE'2026-09-01' AND DATE'2026-09-30'"),
    ("Quais as 5 lojas com maior receita líquida em 2026?", f"SELECT l.nome_loja, ROUND(SUM(v.valor_liquido), 2) AS receita_liquida FROM {T('fato_vendas')} v JOIN {T('dim_loja')} l ON v.id_loja = l.id_loja WHERE v.status = 'FATURADO' AND YEAR(v.data_venda) = 2026 GROUP BY l.nome_loja ORDER BY receita_liquida DESC LIMIT 5"),
    ("Qual foi a receita líquida do ano fiscal 2025?", f"SELECT ROUND(SUM(valor_liquido), 2) AS receita_liquida FROM {T('fato_vendas')} WHERE status = 'FATURADO' AND data_venda BETWEEN DATE'2025-02-01' AND DATE'2026-01-31'"),
    ("Qual a receita líquida por canal no ano fiscal 2026?", f"SELECT canal, ROUND(SUM(valor_liquido), 2) AS receita_liquida FROM {T('fato_vendas')} WHERE status = 'FATURADO' AND data_venda BETWEEN DATE'2026-02-01' AND DATE'2027-01-31' GROUP BY canal"),
    ("Qual foi a receita líquida do primeiro trimestre fiscal de 2026?", f"SELECT ROUND(SUM(valor_liquido), 2) AS receita_liquida FROM {T('fato_vendas')} WHERE status = 'FATURADO' AND data_venda BETWEEN DATE'2026-02-01' AND DATE'2026-04-30'"),
]


def _id(prefix: int, n: int) -> str:
    return f"{prefix:x}{n:031x}"


def montar(corrigido: bool) -> dict:
    textos = INSTRUCOES_BASE + (REGRAS_NEGOCIO if corrigido else [])
    tabelas = sorted(T(t) for t in ("dim_cliente", "dim_loja", "dim_produto", "fato_devolucoes", "fato_vendas"))
    return {
        "version": 2,
        "config": {"sample_questions": [
            {"id": _id(1, i + 1), "question": [q]} for i, q in enumerate([
                "Quantas lojas temos por região?", "Qual o motivo de devolução mais frequente?", "Quais as 5 lojas com maior receita líquida em 2026?"])
        ]},
        "data_sources": {"tables": [{"identifier": t} for t in tabelas]},
        "instructions": {
            "text_instructions": [{"id": _id(2, 1), "content": textos}],
            "example_question_sqls": [
                {"id": _id(4, 1), "question": ["Quantas lojas temos por formato?"],
                 "sql": [f"SELECT formato, COUNT(*) AS lojas\n", f"FROM {T('dim_loja')}\n", "GROUP BY formato"]},
                {"id": _id(4, 2), "question": ["Qual o valor devolvido por motivo em 2026?"],
                 "sql": [f"SELECT motivo, ROUND(SUM(valor_devolvido), 2) AS valor_devolvido\n", f"FROM {T('fato_devolucoes')}\n",
                         "WHERE YEAR(data_devolucao) = 2026\n", "GROUP BY motivo"]},
            ],
        },
        "benchmarks": {"questions": [
            {"id": _id(5, i + 1), "question": [q], "answer": [{"format": "SQL", "content": [sql]}]} for i, (q, sql) in enumerate(BENCH)
        ]},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corrigido", action="store_true")
    ap.add_argument("--pasta", default=None)
    a = ap.parse_args()
    w = client()
    me = w.current_user.me().user_name
    pasta = a.pasta or f"/Workspace/Users/{me}/bricksstore-genie/dev"
    w.workspace.mkdirs(pasta)
    body = {"title": TITULO, "description": DESCRICAO, "warehouse_id": WAREHOUSE_ID, "parent_path": pasta,
            "serialized_space": json.dumps(montar(a.corrigido), ensure_ascii=False)}
    r = w.api_client.do("POST", "/api/2.0/genie/spaces", body=body)
    print(json.dumps({k: r.get(k) for k in ("space_id", "title", "parent_path")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
