# Esteira de CI/CD de Genie Agents (Databricks Asset Bundles + GenieOps)

Leva um Genie Agent do desenvolvimento para homologação e produção, com gate automático, aprovação do tech lead e certificação. A demo usa a **BricksStore**, uma varejista fictícia.

```
esteira/
  bundle/       bundle da esteira: Genie Agent (genie_spaces) + jobs de gate, certificação e GenieOps
  app/          Databricks App: visões da curadora, do tech lead e de produção
  scripts/      dados fictícios, agente de dev, benchmark, notificador de e-mail da demo
```

## Como funciona

| Etapa | Onde | Comando ou API |
|---|---|---|
| Exportar do dev | app, com o token da usuária | `databricks bundle generate genie-space --existing-id <id> --key agente` |
| Preparar o alvo | app | `python preparar_alvo.py hml --schema-origem <x>_dev --schema-alvo <x>_hml` |
| Deploy em homologação | app, com o service principal | `databricks bundle deploy -t hml` |
| Gate | job `gate_homologacao` | requisitos + `POST /api/2.0/genie/spaces/{id}/eval-runs` (pelo menos 90%) |
| Aprovação | app (visão tech lead) | e-mail com o link |
| Deploy em produção | app, com o service principal | `databricks bundle deploy -t prd` |
| Certificação | job `certificar_producao` | benchmark de fumaça e registro em Delta |
| Monitoramento | job `genieops_monitoramento` | Coletar e Avaliar do GenieOps (MLflow) |

O resultado do gate, as certificações e o resumo do GenieOps ficam em tabelas Delta no schema da esteira (`bricksstore_esteira`). O app guarda o estado de cada promoção na mesma área.

## Montar a demo

```bash
export DATABRICKS_CONFIG_PROFILE=<perfil>
python3 esteira/scripts/criar_dados_demo.py          # schemas bricksstore_dev, _hml e _prd
python3 esteira/scripts/criar_genie_dev.py           # agente de dev (com a lacuna de propósito)
cd esteira/app && ./preparar_deploy.sh && databricks bundle deploy && databricks bundle run esteira_genie
```

Depois, dê ao service principal do app:
- `USE CATALOG`;
- `USE SCHEMA` e `SELECT` nos schemas `_dev`, `_hml` e `_prd`;
- `USE SCHEMA`, `SELECT`, `MODIFY` e `CREATE TABLE` no schema da esteira;
- `CAN_MANAGE` na pasta `/Workspace/Shared/bricksstore-genie`.

O app usa a autorização em nome do usuário (`dashboards.genie`) para listar os agentes e exportar o agente de dev.

**E-mails:** os jobs mandam as notificações nativas (falha e sucesso). Para o e-mail em HTML com o resultado, a demo usa `scripts/notificador_gmail.py`, que envia a fila do app pelo Gmail de quem roda o script. Em produção, troque por um serviço de e-mail corporativo.

## Roteiro da demo
1. O agente de dev erra as 3 perguntas de ano fiscal e reprova com 85%. Chega o e-mail de reprovação.
2. No app: "Gerar sugestões" (GenieOps Otimizar) mostra a causa (ano fiscal de fevereiro a janeiro) e um pedido para o Genie Code.
3. No Genie Agent de dev, o Genie Code aplica a correção.
4. "Enviar de novo": o agente passa com 95%. O tech lead recebe o e-mail e aprova no app.
5. Produção: certificado com 95%, e-mail para os dois. "Simular uso" e "Rodar GenieOps" mostram os juízes em produção.

`scripts/ajustar_genie_dev.py --modo lacuna|corrigido` volta o agente de dev ao estado inicial (ou aplica a correção, para ensaio). No app, `POST /api/demo/reiniciar` remove homologação e produção.

## Limites
- Na demo, os três ambientes estão no mesmo workspace, separados por schema e pasta. Num ambiente real, cada alvo do bundle aponta para o host do seu workspace.
- O estado das execuções do bundle fica em `/tmp` do app. Se o app reiniciar entre a homologação e a aprovação, é preciso reenviar.
- A API de benchmarks está em Beta e avalia só no modo chat. O benchmark é feito por um modelo de linguagem, então a acurácia pode variar um pouco entre execuções.
