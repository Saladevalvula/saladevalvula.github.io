# -*- coding: utf-8 -*-
"""Sync automático Notion -> Firebase V2 (SOMENTE páginas marcadas).

Decisão do Wallace em 27/12/2026: a sincronização roda a cada 30 minutos,
mas exclusivamente sobre as páginas com a caixa "Sincronizar" marcada.
Regras:
  1. Sincronizar exclusivamente as páginas marcadas.
  2. Desmarcar somente depois de confirmar o registro no Firebase
     (register_page só retorna após a verificação "verified").
  3. Se falhar, a página permanece marcada para nova tentativa;
     o registro é idempotente (sync_index), então tentar de novo
     nunca duplica.
Páginas não marcadas nunca são tocadas por este script.
"""
import os
import sys
import requests

from register_notion_page import register_page, notion_headers

NOTION_DATABASE_ID = os.environ.get("NOTION_DATABASE_ID", "82e7f0430a3f46098853a32d96f7a7d2")


def fetch_marked_page_ids(limit):
    # O endpoint databases/query continua compatível com o banco original.
    url = f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID}/query"
    ids, cursor = [], None
    while len(ids) < limit:
        payload = {"page_size": min(100, limit - len(ids)),
                   "filter": {"property": "Sincronizar", "checkbox": {"equals": True}}}
        if cursor:
            payload["start_cursor"] = cursor
        r = requests.post(url, headers=notion_headers(), json=payload, timeout=30)
        r.raise_for_status()
        data = r.json()
        ids.extend(p["id"] for p in data.get("results", []))
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return ids[:limit]


def uncheck(page_id):
    r = requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=notion_headers(),
        json={"properties": {"Sincronizar": {"checkbox": False}}},
        timeout=30,
    )
    r.raise_for_status()


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    marked = fetch_marked_page_ids(limit)
    if not marked:
        print("Nenhuma página marcada com 'Sincronizar'. Nada a fazer.")
        return
    ok = failed = 0
    for page_id in marked:
        try:
            register_page(page_id)   # só retorna após confirmar no Firebase
            uncheck(page_id)         # desmarca só depois do registro confirmado
            ok += 1
            print(f"OK {page_id}")
        except Exception as exc:
            failed += 1
            print(f"PENDENTE {page_id}: {exc} (segue marcada para nova tentativa)")
    print(f"Resumo sync automático: ok={ok} pendentes={failed} de {len(marked)} marcadas")
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
