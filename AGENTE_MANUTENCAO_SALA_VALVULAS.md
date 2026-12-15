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

## Regra de segurança de dados

Nunca apagar ou substituir registros sem confirmar que se trata de correção do mesmo fato.
Preservar PageId existente sempre que possível.
Não criar duplicatas para “corrigir” uma informação.
Não considerar commit do GitHub como prova final de gravação no Firebase.

## Regra para agentes futuros

Antes de registrar qualquer manutenção, leia este arquivo e os scripts atuais do dispatcher correspondente.

Se houver conflito entre este manual e o código atual do repositório, o código atual e os recibos de verificação prevalecem. Atualize este manual depois da mudança para manter a documentação coerente.
