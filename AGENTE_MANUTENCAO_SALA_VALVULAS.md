# Manual do agente — Sala de Válvulas

Este arquivo é a referência operacional para agentes que registram manutenções da Sala de Válvulas no Notion e no app/Firebase.

## Regra principal

Sempre que o usuário pedir para registrar uma manutenção, o objetivo é manter o mesmo fato coerente nos dois sistemas:

1. Notion — banco `🔧 Histórico de Válvulas — Jacareí`
2. App/Firebase — Firestore do projeto `sala-valvulas-ow-163b3`

Um registro só deve ser considerado concluído quando houver:
- página criada ou atualizada no Notion;
- sincronização correspondente no Firebase;
- recibo novo de verificação após releitura;
- dispatch usado deixado novamente com `enabled: false`.

Nunca declarar “salvo”, “registrado nos dois” ou equivalente apenas porque houve commit no GitHub.

## Repositório e fluxo técnico

Repositório:
`Saladevalvula/saladevalvula.github.io`

Branch:
`main`

O GitHub é o meio de disparo. O Firebase é o destino final.

Nunca pedir nem expor o conteúdo do segredo `FIREBASE_KEY`.

### Histórico normal de manutenção

Arquivos principais:
- `maintenance_dispatch.json`
- `.github/workflows/register-maintenance.yml`
- `register_notion_page.py`
- `maintenance_dispatch_status.json`

Para vários registros:
- `maintenance_batch_dispatch.json`
- `.github/workflows/register-maintenance-batch.yml`
- `register_notion_batch.py`
- `maintenance_batch_status.json`

Verificação independente:
- `history_verify_request.json`
- `.github/workflows/verify-history-batch.yml`
- `verify_history_batch.py`
- `history_verify_status.json`

Sempre usar um `requestedAt` novo e conferir o SHA atual do arquivo antes de atualizá-lo.

### Estado operacional de sonda/jumper

O histórico de manutenção não é suficiente para mudar o estado visual da válvula.

Arquivo de estado:
- `sonda_status_dispatch.json`
- `.github/workflows/apply-sonda-status-dispatch.yml`
- `apply_sonda_status_dispatch.py`
- `sonda_status_dispatch_status.json`

Regras:
- jumper instalado/presente: `sonda_status = "jumpeada"`
- jumper removido/normalizado: `sonda_status = "ok"`

Só considerar confirmado após `sonda_status_dispatch_status.json` retornar `status: verified` com linha, válvula e estado corretos.

### PCM, preventivas e operações

Usar:
- `ops_dispatch.json`
- `.github/workflows/apply-ops-dispatch.yml`
- `apply_ops_dispatch.py`
- `ops_dispatch_status.json`

Antes de montar payload, ler `apply_ops_dispatch.py` para conferir quais operações estão suportadas naquele momento.

Para consultar o ciclo preventivo:
- `preventive_state_request.json`
- `.github/workflows/read-preventive-state.yml`
- `read_preventive_state.py`
- `preventive_state_status.json`

Não inventar dias individuais quando o usuário informar somente mês ou faixa concluída.

Para avanço preventivo por bloco:
- manter `completedThrough` coerente;
- manter `nextValve` coerente;
- separar claramente bloco concluído de bloco futuro;
- uma corretiva em uma válvula que também pertence ao próximo bloco preventivo NÃO conta como preventiva.

### Oportunidades/pendências

Usar:
- `opportunities_dispatch.json`
- `.github/workflows/apply-opportunities-dispatch.yml`
- `apply_opportunities_dispatch.py`
- `opportunities_dispatch_status.json`

Exemplo:
se o usuário diz que elevou individual para manter a linha rodando, mas precisa trocar tucho depois, registrar:
- histórico da atuação realizada;
- pendência/oportunidade separada para a troca futura.

## Como consultar / "ver" o app corretamente

O agente não precisa abrir a interface visual do app para conferir se um dado existe. A fonte de verdade operacional é o Firebase usado pelo app.

Foi criado um leitor somente de consulta:

- `app_read_request.json`
- `.github/workflows/read-app-state.yml`
- `read_app_state.py`
- `app_read_status.json`

Esse leitor NÃO grava, altera ou apaga dados no Firebase.

### Regra de leitura

Sempre usar um `requestedAt` novo, atualizar `app_read_request.json`, aguardar a Action `Read app Firebase state` concluir e então ler `app_read_status.json`.

Só confiar no resultado se:
- `status = "verified"`;
- `requestedAt` for o mesmo da solicitação atual;
- linha/válvula/modo corresponderem ao que foi pedido.

Depois da leitura, deixar `app_read_request.json` com `enabled: false`.

### Modo valve — consultar uma válvula

Payload de exemplo:

```json
{
  "enabled": true,
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "mode": "valve",
  "line": "512",
  "valve": "89"
}
```

O retorno contém:
- `parent`: documento pai da válvula, incluindo `sonda_status` e dados legados;
- `historyV2`: histórico atual usado pela automação Notion → Firebase;
- `historyLegacy`: histórico antigo armazenado no array `historico` do documento pai;
- `opportunities`: oportunidades abertas daquela válvula.

Para registros feitos pelos agentes via Notion/dispatch, o `historyV2` é a referência principal.

IMPORTANTE: algumas telas antigas do `index.html` ainda leem o array legado `historico` do documento pai. Portanto:
- "está salvo no Firebase/app backend" pode ser comprovado por `historyV2`;
- "está visível exatamente na tela atual do histórico" só deve ser afirmado após conferir a interface/código correspondente;
- não confundir ausência no `historyLegacy` com ausência no Firebase V2.

### Modo opportunities — consultar oportunidades abertas

Exemplo de uma linha:

```json
{
  "enabled": true,
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "mode": "opportunities",
  "line": "512"
}
```

Exemplo de uma válvula específica:

```json
{
  "enabled": true,
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "mode": "opportunities",
  "line": "512",
  "valve": "4"
}
```

### Modo preventive — consultar preventiva/ciclo

```json
{
  "enabled": true,
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "mode": "preventive",
  "line": "512"
}
```

O retorno mostra:
- estado do ciclo;
- `completedThrough`;
- `nextValve`;
- planos/blocos preventivos existentes.

### Modo line — resumo de uma linha

```json
{
  "enabled": true,
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "mode": "line",
  "line": "512"
}
```

Retorna os documentos-pai das válvulas da linha, estado de sonda e oportunidades abertas. Use `mode: valve` para investigar o histórico completo de uma válvula específica.

### Como responder quando o usuário pergunta "já está registrado?"

1. Consultar o Notion para localizar o PageId correto.
2. Usar `mode: valve` para reler a válvula no Firebase.
3. Procurar o PageId em `historyV2[].notionPageId`.
4. Conferir subset, tipo, status e descrição.
5. Se for jumper/sonda, conferir também `parent.sonda_status`.
6. Se houver pendência, conferir `opportunities`.
7. Só então responder o que está confirmado e o que está faltando.

## Notion

Data source:
`collection://91822fbe-5796-4d24-9bcd-83f5045d8b2b`

Banco:
`🔧 Histórico de Válvulas — Jacareí`

Propriedades:
- `Intervenção`
- `Linha`
- `Tipo`
- `Válvula`
- `Causa`
- `Observação`
- `Status`
- `Componente`
- `Data`

Valores de Linha:
- L512
- L513
- L514
- Galpão

Tipos:
- Corretiva
- Preventiva
- Diagnóstico
- PCM
- Operacional

Status:
- ✅ OK
- ⚠️ Jumper
- 🔴 Pendência

Componentes cadastrados:
- Tucho
- Sonda
- Acionamento V3
- V1
- V2
- V3
- V4
- V5/V6
- V7
- V8
- Tulipa
- Jumper
- Subconjunto
- O-ring
- Membrana
- MC9
- EA10

## Regras de interpretação

Não obrigar o usuário a escrever em formato rígido. Interpretar linguagem de campo.

Nunca inventar:
- causa;
- horário;
- operador;
- turno;
- ordem SAP;
- comportamento após manutenção;
- normalização;
- data exata que o usuário não informou.

Só usar `✅ OK` quando o usuário informou que a intervenção foi concluída/normalizada ou quando a própria descrição confirma execução concluída.

Usar `🔴 Pendência` quando existe algo que ainda precisa ser feito.

Se houver jumper real, usar `⚠️ Jumper` quando ele continua presente.

## Componentes e subsets no Firebase

O registrador normal mapeia:
- Corretiva → `corretiva`
- Preventiva → `preventiva`
- Diagnóstico → `inspecao`

Componente:
- Sonda ou Jumper → subset `SONDA`
- demais componentes mantêm o próprio nome
- sem componente → `Geral`

Quando uma página do Notion for corrigida, reutilizar o MESMO PageId e sincronizar novamente. Não criar página duplicada.

## Processo correto para uma manutenção nova

1. Entender o relato e separar:
   - o que foi realmente executado;
   - causa conhecida;
   - resultado confirmado;
   - pendências futuras.

2. Verificar duplicidade no Notion por linha, válvula e data/contexto.

3. Criar ou atualizar a página correta no Notion.

4. Se a página foi corrigida, sincronizar novamente o mesmo PageId.

5. Usar dispatch normal ou batch conforme o número de registros.

6. Esperar o recibo novo.

7. Conferir:
   - `status: verified`;
   - mesmo PageId;
   - mesmo `requestedAt`;
   - linha e válvula corretas;
   - subset correto;
   - exatamente um documento por subset.

8. Quando necessário, fazer verificação independente por `history_verify_request.json`.

9. Para jumper/sonda, aplicar também o estado operacional separado.

10. Para PCM/preventiva/oportunidade, usar o dispatcher específico.

11. Desarmar todos os dispatches utilizados:
   - `enabled: false`

12. Só então informar ao usuário que está fechado.

## Padrão de resposta final

Quando tudo estiver confirmado:

`Registrado nos dois ✅ L512 • Vxx • Notion ✅ • app/Firebase relido e confirmado ✅`

Se houver pendência operacional:
explicar separadamente o que está salvo e o que ainda não foi confirmado.

## Exemplo real de interpretação

Relato:
“troquei tucho V8 da 26, 89 e 114 porque estavam vazando muito; troquei acionamento V8 da 2 e coloquei membrana de novo fornecedor; subi individual da 4 mas depois precisa trocar tucho.”

Interpretação:
- V26: corretiva, componente Tucho, causa vazamento excessivo, troca executada.
- V89: corretiva, componente Tucho, causa vazamento excessivo, troca executada.
- V114: corretiva, componente Tucho, causa vazamento excessivo, troca executada.
- V2: corretiva, componentes V8 + Membrana, acionamento trocado e membrana novo fornecedor instalada.
- V4: atuação realizada com aumento do individual; status pendente; criar oportunidade para troca futura do tucho.

## IW38 e ordens preventivas mandatórias

Regra confirmada pelo usuário:
- 1 ordem SAP mandatória de válvulas = 1 preventiva física;
- o usuário faz a baixa/confirmação no SAP; o app NÃO executa a baixa no SAP;
- o app controla a programação, a faixa executada, a conclusão e o histórico;
- a periodicidade operacional é quinzenal, mas a data pode mudar;
- depois de uma execução real, a próxima previsão é a data executada + 15 dias.

Tamanho padrão por ordem:
- L512: 7 válvulas;
- L513: 7 válvulas;
- L514: 5 válvulas.

O app possui o importador `iw38-preventive.js`, acessível em **Ordens & Preventivas → IMPORTAR IW38**.

Planos SAP reconhecidos atualmente como preventivas mandatórias de válvulas:
- `JCOAY027-003` → L512;
- `JCOAY048-003` → L512;
- `JCOAY048-004` → L513;
- `JCOAR040-002` → L514;
- `JCOAR016-005` → L514;
- `JCERU002-041` → L514.

Não classificar automaticamente inspeções como `QA-0-97 Insp. Válv enchimento` como troca mandatória, salvo nova confirmação do usuário.

Na importação:
- o número da ordem SAP é a chave estável e evita duplicidade;
- guardar `sapBaseDate` do IW38;
- guardar `sapSystemStatus`;
- guardar `sapActualEndDate` quando houver;
- `sapConfirmed=true` quando o IW38 trouxer `CONF` e/ou `Fim real`;
- se uma ordem que JÁ estava `programada` ou `em_execucao` reaparecer no IW38 com `CONF` e `Fim real`, o app considera essa confirmação como evidência da execução e conclui automaticamente a preventiva daquela faixa;
- usar `Fim real` como `executedAt` da preventiva automática; não usar data de importação como data de execução;
- ordem apenas `aguardando`/`recebida` não deve ser concluída automaticamente, mesmo que venha confirmada; isso evita atribuir uma faixa retroativamente sem programação prévia;
- somente uma ordem por linha deve ficar `programada`;
- as demais ficam `aguardando`;
- a ordem ativa recebe a faixa a partir de `maintenance_cycle_state.nextValve`.

Estados esperados das ordens no app:
- `recebida`;
- `aguardando`;
- `programada`;
- `em_execucao` quando aplicável;
- `concluida`;
- `cancelada` quando aplicável.

Quando o usuário importar/enviar um IW38 novo:
1. comparar as ordens do arquivo com as ordens já existentes no app;
2. se uma ordem JÁ PROGRAMADA vier com `CONF` + `Fim real`, o app faz a baixa automática no Firebase:
   - ordem -> `concluida`;
   - plano da ordem -> `concluido`;
   - histórico V2 preventivo gravado em cada válvula da faixa;
   - ciclo avançado;
   - `lastPreventiveExecutedAt = Fim real`;
   - `nextSuggestedDate = Fim real + 15 dias`;
   - próxima ordem da mesma linha -> `programada`;
3. a baixa automática cria/atualiza `preventive_notion_sync_queue/{ordem}` com `status = pendente`.

O navegador do app não possui credencial do Notion. Portanto a baixa automática do IW38 fecha o lado app/Firebase imediatamente e deixa a sincronização Notion explicitamente pendente.

Quando o IW38 for enviado ao agente neste chat, ou quando o agente encontrar itens pendentes em `notionSyncQueue`, ele deve completar a sincronização com o Notion antes de declarar "registrado nos dois":
- criar/atualizar a página preventiva correspondente no Notion;
- preservar número SAP, linha, faixa e `Fim real`;
- chamar `preventive_order_complete` com o PageId criado;
- reler Firebase;
- confirmar que `notionSyncPending = false`;
- confirmar que `preventive_notion_sync_queue/{ordem}.status = sincronizado`.

A operação `preventive_order_complete` também serve para reconciliar uma baixa já feita automaticamente pelo IW38 com o Notion, sem criar uma segunda ordem/preventiva.

Payload mínimo:

```json
{
  "enabled": true,
  "requestId": "novo-id",
  "requestedAt": "AAAA-MM-DDTHH:MM:SS-03:00",
  "operation": "preventive_order_complete",
  "line": "512",
  "sapOrderNumber": "10000...",
  "valves": [83, 84, 85, 86, 87, 88, 89],
  "executedAt": "AAAA-MM-DD",
  "notionPageId": "page-id-do-registro-preventivo",
  "note": "opcional"
}
```

Antes do dispatch:
1. conferir a ordem ativa e a faixa no leitor `mode: preventive`;
2. criar/atualizar o registro correspondente no Notion;
3. usar o PageId real no payload.

A operação:
- valida que a faixa corresponde à ordem programada;
- grava histórico V2 preventivo em cada válvula da faixa;
- vincula `sapOrderId` e `notionPageId`;
- marca a ordem atual como `concluida`;
- fecha o plano daquela ordem;
- avança `maintenance_cycle_state.nextValve`;
- grava `lastPreventiveExecutedAt`;
- calcula `nextSuggestedDate = executedAt + 15 dias`;
- promove a próxima ordem da mesma linha para `programada`;
- atribui a nova faixa sequencial;
- relê os documentos antes de retornar `verified`.

O leitor `mode: preventive` retorna também `sapOrders` e `notionSyncQueue` da linha. Usar esse retorno para confirmar:
- ordem ativa;
- faixa atribuída;
- ordens aguardando;
- ordens concluídas;
- `sapConfirmed` e `sapActualEndDate` vindos do IW38;
- baixas automáticas ainda pendentes de sincronização com o Notion.

Datas-base iniciais usadas para começar o novo controle, a partir das últimas datas reais disponíveis:
- L512: próxima referência 27/12/2026;
- L513: próxima referência 16/12/2026;
- L514: próxima referência 25/12/2026.

Depois da primeira execução real registrada pelo novo fluxo, a data real prevalece e a próxima previsão passa a ser +15 dias.

## Regra de segurança de dados

Nunca apagar ou substituir registros sem confirmar que se trata de correção do mesmo fato.
Preservar PageId existente sempre que possível.
Não criar duplicatas para “corrigir” uma informação.
Não considerar commit do GitHub como prova final de gravação no Firebase.

## Agente Ariel — boletim e PCM

Para a agente Ariel, usar também:
`PROTOCOLO_ARIEL_BOLETIM_PCM.md`

Esse protocolo define:
- como transformar atuações do boletim/hora a hora em registros reais;
- como separar atuação registrada de mera observação operacional;
- como registrar corretivas e preventivas em Notion + app/Firebase;
- como entender a fila de ordens preventivas do IW38;
- como usar CONF + Fim real para concluir automaticamente somente a ordem já programada;
- como reconciliar a baixa automática do app com o Notion via `preventive_notion_sync_queue`.

## Regra para agentes futuros

Antes de registrar qualquer manutenção, leia este arquivo e os scripts atuais do dispatcher correspondente.

Se houver conflito entre este manual e o código atual do repositório, o código atual e os recibos de verificação prevalecem. Atualize este manual depois da mudança para manter a documentação coerente.

## Atuações gerais da enchedora — 24/12/2026

Wallace confirmou que a válvula reguladora de pressão da L514 pertence à entrada geral de CO₂ da máquina e não possui número. Componente: `Reguladora CO₂ (entrada geral)`. Na interface L514 → Registrar falha geral, selecionar esse componente específico. No Notion, usar Válvula = `GERAL` e o componente correspondente; GERAL é uma chave técnica, nunca V0 físico. O dispatcher de histórico aceita GERAL somente para corretiva ou diagnóstico e utiliza o documento geral já existente, sem alterar sondas ou ciclo preventivo. O leitor aceita mode: valve, valve: GERAL. O histórico V2 continua sendo a referência; filtros de Falhas Enchedora também incluem registros GERAL, preservando o tipo corretiva/inspeção. Quando não houver confirmação de resultado, não marcar OK. Não confundir troca com normalização comprovada. Reutilizar o PageId dos registros do mesmo fato.

## Operacional no dispatch de manutenção — decisão de 27/12/2026

Por decisão do Wallace em 27/12/2026: **tudo do fechamento de turno entra no app** — atuações, observações operacionais e correlações com a mal cheia. Se não existir campo/tipo para registrar, o agente cria e registra.

Mudança aplicada em `register_notion_page.py`:
- `TYPE_MAP` passou a incluir `"operacional": "operacional"` — página do Notion com Tipo = Operacional agora cruza pelo dispatch de manutenção (single e batch) e é verificada como os demais tipos.
- Válvula `GERAL` passou a aceitar também `operacional` (além de corretiva e diagnóstico), para os eventos de linha sem válvula específica (ex.: falta de cerveja, ar na tubulação, temperatura alta da cerveja, queda de pressão de ar comprimido).

A separação antiga ("observação operacional não usa o dispatch de manutenção") fica substituída por esta decisão para os registros do fechamento de turno. Permanecem valendo: não inventar causa/horário/resultado, verificar por releitura (`verified`), preservar PageId e não duplicar registros.

## Sync automático com filtro "Sincronizar" — decisão de 27/12/2026

O workflow `sync.yml` roda a cada 30 minutos, mas o `sync_firebase.py` sincroniza **exclusivamente** as páginas com a caixa **"Sincronizar"** marcada no Notion. Regras: (1) só páginas marcadas; (2) a caixa só é desmarcada **depois** de o registro ser confirmado no Firebase; (3) se falhar, a página **permanece marcada** para nova tentativa — o registro é idempotente (sync_index), então tentar de novo nunca duplica. Páginas não marcadas (ex.: observações que o Wallace mandou deixar de fora, backfills pendentes) nunca são tocadas pela automação. Quem registra marca a caixa; a conferência é pelo recibo da Action e pela caixa desmarcada.
