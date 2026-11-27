# GenieOps em português + esteira de CI/CD de Genie Agents

> Fork de [vivian-xie-db/GenieOps](https://github.com/vivian-xie-db/GenieOps), de Vivian Xie. Esta versão traduz a explicação do framework e acrescenta uma **esteira de CI/CD** (Databricks Asset Bundles) que leva um Genie Agent do desenvolvimento à produção com gate automático, aprovação e certificação. O framework original continua na raiz (`README.md`, arquivos `.dbc`); os mesmos notebooks em formato fonte estão em `notebooks/`.

![Esteira](docs/esteira-genie-dabs-genieops-pt.png)

## O que é o GenieOps

É um framework de operação para Genie Agents (antes AI/BI Genie), inspirado em MLOps: monitoramento, avaliação automática, revisão humana e otimização contínua de experiências de texto para SQL. Todo o ciclo usa o MLflow como base de observabilidade e avaliação.

| Etapa | O que faz | Notebook |
|---|---|---|
| **Coletar** | Puxa as conversas do agente (Genie SDK) para uma tabela bronze em Delta (MERGE por `message_id`) e registra cada pergunta e resposta como trace do MLflow, com spans `text_to_sql`, `sql_execution` e `response_generation`. | `notebooks/01-genie-delta-mlflow-trace.py` |
| **Avaliar** | Passa os traces por três níveis de juízes com `mlflow.genai.evaluate()`: juízes prontos (relevância, segurança, groundedness), juízes próprios (Guidelines e `make_judge`) e scorers por código. Só os traces que falham vão para revisão humana no Review App. | `notebooks/02-genie-labeling-with-judges.py` |
| **Otimizar** | Um LLM recebe o feedback humano, a configuração do agente e os metadados do Unity Catalog e gera correções prontas (instruções, expressões SQL, exemplos de pergunta e SQL, descrições de colunas). Aplica pela API, com modo de simulação. | `notebooks/03-genie-room-analyzer.py` |
| **Lembrar** | Índice do Vector Search sobre a tabela bronze para achar perguntas parecidas do passado, e memória de longo prazo no Lakebase com padrões de SQL e preferências. | `notebooks/04-genie-vector-search-lakebase.py` |

Cada ciclo reforça o próximo: respostas melhores geram conversas mais limpas, menos falhas na avaliação, menos revisão humana e correções mais certeiras.

## O que este fork acrescenta: a esteira

Pasta [`esteira/`](esteira/README.md):

1. **Desenvolvimento.** A curadora cria o Genie Agent na interface. No app da esteira, clica em **Enviar para produção**.
2. **Export.** `databricks bundle generate genie-space` exporta a definição do agente (`*.geniespace.json`).
3. **Homologação.** `preparar_alvo.py` aponta as tabelas para o schema de homologação e `databricks bundle deploy -t hml` publica.
4. **Gate automático** (job do bundle):
   - descrição, instruções, pelo menos 10 benchmarks e exemplos de SQL;
   - tabelas e colunas descritas no Unity Catalog;
   - nenhuma referência ao ambiente de dev;
   - **benchmark de pelo menos 90%** pela API de eval-runs.
5. **Reprovou:** e-mail para a curadora com as perguntas que falharam. O app mostra o SQL do Genie e o esperado, mais as **sugestões do GenieOps (Otimizar)** e um pedido pronto para o **Genie Code**.
6. **Aprovou:** e-mail para o **tech lead**, que aprova numa visão própria do app.
7. **Produção.** `databricks bundle deploy -t prd`, benchmark de fumaça e **certificação**, com e-mail para os dois.
8. **GenieOps em produção:** job com as etapas Coletar e Avaliar sobre as conversas reais.

## Créditos

Framework GenieOps: Vivian Xie (Databricks). Esteira, app e tradução: Ana Sanchez (Databricks). A demonstração usa a BricksStore, uma varejista fictícia, com dados inventados.
