"""Cria os dados fictícios da BricksStore (varejista inventada) em dev e copia para hml e prd.

    DATABRICKS_CONFIG_PROFILE=<perfil> python3 esteira/scripts/criar_dados_demo.py [--catalogo main]

Tudo é gerado por SQL determinístico (hash), sem dados reais.
"""

from __future__ import annotations

import argparse

from sql_util import client, run

TABELAS = {
    "dim_loja": (
        "Lojas físicas da BricksStore.",
        """
        SELECT id AS id_loja,
          concat('BricksStore ', element_at(array('Centro','Paulista','Iguatemi','Barra','Savassi','Moinhos','Boa Viagem','Aldeota','Batel','Pelourinho'), CAST(id % 10 AS INT) + 1), ' ', CAST(id AS STRING)) AS nome_loja,
          element_at(array('São Paulo','Rio de Janeiro','Belo Horizonte','Porto Alegre','Curitiba','Recife','Fortaleza','Salvador','Brasília','Goiânia'), CAST(abs(hash(id,'c')) % 10 AS INT) + 1) AS cidade,
          element_at(array('Sudeste','Sudeste','Sudeste','Sul','Sul','Nordeste','Nordeste','Nordeste','Centro-Oeste','Centro-Oeste'), CAST(abs(hash(id,'c')) % 10 AS INT) + 1) AS regiao,
          element_at(array('Shopping','Rua','Outlet'), CAST(abs(hash(id,'f')) % 3 AS INT) + 1) AS formato,
          date_add(DATE'2015-01-01', CAST(abs(hash(id,'d')) % 3900 AS INT)) AS data_abertura
        FROM range(1, 41)
        """,
        {"id_loja": "Identificador da loja", "nome_loja": "Nome comercial da loja", "cidade": "Cidade da loja",
         "regiao": "Região do Brasil (Sudeste, Sul, Nordeste, Centro-Oeste)", "formato": "Formato da loja: Shopping, Rua ou Outlet",
         "data_abertura": "Data de inauguração da loja"},
    ),
    "dim_produto": (
        "Catálogo de produtos vendidos pela BricksStore.",
        """
        SELECT id AS id_produto,
          concat(element_at(array('Camiseta','Calça','Vestido','Tênis','Sandália','Jogo de cama','Toalha','Perfume','Hidratante','Jaqueta'), CAST(id % 10 AS INT) + 1), ' Bricks ', CAST(id AS STRING)) AS nome_produto,
          element_at(array('Moda feminina','Moda masculina','Moda feminina','Calçados','Calçados','Casa','Casa','Beleza','Beleza','Moda masculina'), CAST(id % 10 AS INT) + 1) AS categoria,
          CAST(20 + abs(hash(id,'p')) % 480 AS DECIMAL(10,2)) AS preco_lista
        FROM range(1, 301)
        """,
        {"id_produto": "Identificador do produto", "nome_produto": "Nome do produto",
         "categoria": "Categoria: Moda feminina, Moda masculina, Calçados, Casa ou Beleza", "preco_lista": "Preço de tabela em reais"},
    ),
    "dim_cliente": (
        "Clientes identificados da BricksStore, com o programa de fidelidade Bricks Club.",
        """
        SELECT id AS id_cliente,
          element_at(array('Bricks Club Ouro','Bricks Club Prata','Bricks Club Prata','Sem programa','Sem programa','Sem programa'), CAST(abs(hash(id,'s')) % 6 AS INT) + 1) AS segmento,
          element_at(array('SP','RJ','MG','RS','PR','PE','CE','BA','DF','GO'), CAST(abs(hash(id,'u')) % 10 AS INT) + 1) AS uf,
          date_add(DATE'2018-01-01', CAST(abs(hash(id,'cd')) % 3200 AS INT)) AS data_cadastro
        FROM range(1, 5001)
        """,
        {"id_cliente": "Identificador do cliente", "segmento": "Segmento de fidelidade: Bricks Club Ouro, Bricks Club Prata ou Sem programa",
         "uf": "Estado do cliente", "data_cadastro": "Data de cadastro do cliente"},
    ),
    "fato_vendas": (
        "Itens vendidos (uma linha por item de venda). Inclui vendas canceladas, identificadas pela coluna status.",
        """
        SELECT id AS id_venda,
          date_add(DATE'2025-01-01', CAST(abs(hash(id,'dt')) % 695 AS INT)) AS data_venda,
          CAST(1 + abs(hash(id,'l')) % 40 AS BIGINT) AS id_loja,
          CAST(1 + abs(hash(id,'pr')) % 300 AS BIGINT) AS id_produto,
          CAST(1 + abs(hash(id,'cl')) % 5000 AS BIGINT) AS id_cliente,
          element_at(array('Loja','Loja','Loja','App','Site'), CAST(abs(hash(id,'ch')) % 5 AS INT) + 1) AS canal,
          CAST(1 + abs(hash(id,'q')) % 4 AS INT) AS quantidade,
          CAST((1 + abs(hash(id,'q')) % 4) * (20 + abs(hash(1 + abs(hash(id,'pr')) % 300,'p')) % 480) AS DECIMAL(12,2)) AS valor_bruto,
          CAST((1 + abs(hash(id,'q')) % 4) * (20 + abs(hash(1 + abs(hash(id,'pr')) % 300,'p')) % 480) * (abs(hash(id,'ds')) % 25) / 100 AS DECIMAL(12,2)) AS desconto,
          CAST((1 + abs(hash(id,'q')) % 4) * (20 + abs(hash(1 + abs(hash(id,'pr')) % 300,'p')) % 480) * (100 - abs(hash(id,'ds')) % 25) / 100 AS DECIMAL(12,2)) AS valor_liquido,
          CASE WHEN abs(hash(id,'st')) % 100 < 12 THEN 'CANCELADO' ELSE 'FATURADO' END AS status
        FROM range(1, 200001)
        """,
        {"id_venda": "Identificador do item de venda", "data_venda": "Data da venda", "id_loja": "Loja da venda (dim_loja)",
         "id_produto": "Produto vendido (dim_produto)", "id_cliente": "Cliente (dim_cliente)", "canal": "Canal: Loja, App ou Site",
         "quantidade": "Quantidade de unidades", "valor_bruto": "Valor antes do desconto, em reais", "desconto": "Desconto concedido, em reais",
         "valor_liquido": "Valor depois do desconto, em reais", "status": "Situação da venda: FATURADO ou CANCELADO"},
    ),
    "fato_devolucoes": (
        "Devoluções de itens vendidos.",
        """
        SELECT row_number() OVER (ORDER BY v.id_venda) AS id_devolucao, v.id_venda,
          date_add(v.data_venda, CAST(1 + abs(hash(v.id_venda,'dv')) % 20 AS INT)) AS data_devolucao,
          v.valor_liquido AS valor_devolvido,
          element_at(array('Tamanho','Defeito','Arrependimento','Atraso na entrega'), CAST(abs(hash(v.id_venda,'m')) % 4 AS INT) + 1) AS motivo
        FROM {schema}.fato_vendas v
        WHERE v.status = 'FATURADO' AND abs(hash(v.id_venda,'dev')) % 100 < 4
        """,
        {"id_devolucao": "Identificador da devolução", "id_venda": "Item de venda devolvido (fato_vendas)",
         "data_devolucao": "Data da devolução", "valor_devolvido": "Valor devolvido ao cliente, em reais",
         "motivo": "Motivo: Tamanho, Defeito, Arrependimento ou Atraso na entrega"},
    ),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalogo", default="main")
    a = ap.parse_args()
    w = client()
    dev = f"{a.catalogo}.bricksstore_dev"
    for env in ("dev", "hml", "prd"):
        run(w, f"CREATE SCHEMA IF NOT EXISTS {a.catalogo}.bricksstore_{env} COMMENT 'BricksStore (varejista fictícia) - ambiente {env}'")
    for name, (comment, select, cols) in TABELAS.items():
        run(w, f"CREATE OR REPLACE TABLE {dev}.{name} COMMENT '{comment}' AS {select.format(schema=dev)}")
        for col, desc in cols.items():
            run(w, f"ALTER TABLE {dev}.{name} ALTER COLUMN {col} COMMENT '{desc}'")
        n = run(w, f"SELECT COUNT(*) AS n FROM {dev}.{name}")[0]["n"]
        print(f"{dev}.{name}: {n} linhas")
    for env in ("hml", "prd"):
        for name, (comment, _s, _c) in TABELAS.items():
            run(w, f"CREATE OR REPLACE TABLE {a.catalogo}.bricksstore_{env}.{name} DEEP CLONE {dev}.{name}")
            run(w, f"COMMENT ON TABLE {a.catalogo}.bricksstore_{env}.{name} IS '{comment}'")  # o clone não leva o comentário da tabela
        print(f"copiado para bricksstore_{env}")


if __name__ == "__main__":
    main()
