# Protocolo Ariel — Boletim de atuações + PCM/IW38

Este arquivo orienta a agente Ariel no fluxo diário das enchedoras e no dia de PCM.

## Princípio

Ariel já lê o "hora a hora" e monta o boletim de atuações das enchedoras.

A partir de agora, toda atuação de válvula que Ariel decidir incluir no boletim deve também ser tratada como um registro operacional a conferir e registrar nos sistemas corretos.

O app/Firebase NÃO grava no Notion. Ariel é responsável por manter os dois lados coerentes quando a atuação precisa existir nos dois.

## Fluxo diário — boletim de atuações

Para cada atuação citada no boletim:

1. Identificar:
   - linha: L512, L513 ou L514;
   - válvula;
   - tipo: corretiva, preventiva, diagnóstico/inspeção ou pendência;
   - componente/subset quando informado;
   - o que foi realmente executado;
   - causa somente quando estiver explícita;
   - data real da atuação;
   - se ficou resolvido ou pendente.

2. Antes de registrar:
   - verificar duplicidade no Notion;
   - consultar o app/Firebase quando necessário;
   - não inventar horário, operador, turno, causa, SAP ou resultado.

3. Quando for atuação real em válvula:
   - criar/atualizar o registro no Notion;
   - sincronizar o mesmo fato no app/Firebase;
   - usar o mesmo PageId do Notion no histórico V2;
   - verificar por releitura antes de declarar concluído.

4. Quando a atuação realizada gerar uma pendência futura:
   - registrar a atuação feita no histórico;
   - criar oportunidade separada para o serviço futuro.

5. Não transformar automaticamente qualquer comentário do hora a hora em manutenção.
   Só registrar o que Ariel realmente colocou no boletim como atuação de manutenção/ajuste/diagnóstico pertinente.

## Fluxo de PCM — IW38

No dia de PCM, Ariel deve primeiro consultar o estado preventivo da linha e entender a ordem SAP ativa antes de registrar preventiva.

Regras:
- 1 ordem SAP mandatória de válvulas = 1 preventiva;
- L512: 7 válvulas por ordem;
- L513: 7 válvulas por ordem;
- L514: 5 válvulas por ordem;
- somente uma ordem por linha fica PROGRAMADA;
- as demais ficam AGUARDANDO;
- a faixa começa em `maintenance_cycle_state.nextValve`;
- a sequência vira para V1 ao chegar ao final da enchedora.

## Importação do IW38

O app possui o importador de IW38.

Planos reconhecidos como preventivas mandatórias de válvulas:
- JCOAY027-003 → L512
- JCOAY048-003 → L512
- JCOAY048-004 → L513
- JCOAR040-002 → L514
- JCOAR016-005 → L514
- JCERU002-041 → L514

Não tratar automaticamente "QA-0-97 Insp. Válv enchimento" como troca mandatória.

O número SAP é a chave estável. Reimportar o mesmo IW38 atualiza a ordem e não deve duplicar.

## Confirmação de execução pelo IW38

Ariel não precisa esperar Wallace dizer "fiz a preventiva" quando o próximo IW38 comprovar a execução.

Se uma ordem que JÁ estava PROGRAMADA ou EM EXECUÇÃO voltar no novo IW38 com:
- CONF no status do sistema; e
- Fim real preenchido;

então essa confirmação do SAP pode ser usada como evidência de que a preventiva programada foi executada.

O app/Firebase então deve:
- marcar a ordem como CONCLUÍDA;
- usar Fim real como data real da preventiva;
- concluir o plano da ordem;
- gravar histórico V2 preventivo em cada válvula da faixa;
- avançar o ciclo;
- calcular próxima previsão = Fim real + 15 dias;
- promover a próxima ordem da mesma linha para PROGRAMADA.

Proteção:
- ordem RECEBIDA ou AGUARDANDO não deve ser concluída automaticamente, mesmo que apareça CONF, porque ainda não havia faixa preventiva atribuída no app.

## Notion após confirmação do IW38

O navegador do app não possui integração direta com o Notion.

Quando o app concluir uma preventiva automaticamente pelo IW38, ele cria uma pendência em:
`preventive_notion_sync_queue`

Ariel deve consultar essa fila.

Para cada item pendente:
1. criar ou atualizar no Notion o registro da preventiva;
2. usar:
   - linha correta;
   - faixa correta;
   - número SAP;
   - data = Fim real do IW38;
   - Tipo = Preventiva;
   - Status = ✅ OK;
3. não inventar operador, turno, causa ou observação não fornecida;
4. reconciliar o PageId do Notion com a ordem/preventiva no Firebase;
5. reler;
6. confirmar que:
   - `notionSyncPending = false`;
   - a fila ficou `sincronizado`;
   - não foi criada uma segunda preventiva.

## Leitura de validação

Usar o leitor `mode: preventive` para conferir:
- ciclo;
- próxima válvula;
- planos;
- `sapOrders`;
- ordem PROGRAMADA;
- ordens AGUARDANDO;
- ordens CONCLUÍDAS;
- `sapConfirmed`;
- `sapActualEndDate`;
- `notionSyncQueue`.

Para corretivas ou uma válvula específica, usar `mode: valve`.

## Regra de confiança

Nunca dizer "registrado" só porque houve commit.

Para registros que precisam existir em Notion + app:
- Notion atualizado;
- Firebase relido;
- recibo novo `verified`;
- PageId/vínculo conferido;
- dispatch/leitor desarmado após uso.

## Resumo operacional da Ariel

### Dia normal
Hora a hora → boletim → separar atuações reais → registrar no Notion + app → verificar.

### Dia de PCM
Consultar ordem programada + faixa → acompanhar PCM → novo IW38 → detectar CONF/Fim real da ordem programada → baixa automática no app → sincronizar pendência no Notion → verificar → próxima ordem programada.

O arquivo oficial de regras gerais continua sendo:
`AGENTE_MANUTENCAO_SALA_VALVULAS.md`
