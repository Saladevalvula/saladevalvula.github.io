# -*- coding: utf-8 -*-
"""Leitor somente consulta do estado do app/Firebase da Sala de Válvulas.

Modos:
- valve: lê uma válvula, incluindo documento pai, histórico V2, histórico legado e oportunidades.
- opportunities: lista oportunidades abertas, com filtros opcionais de linha/válvula.
- preventive: lê ciclo, planos preventivos e ordens SAP mandatórias de uma linha.
- line: resumo dos documentos-pai de uma linha e oportunidades abertas.

Este script NÃO faz PATCH/POST/DELETE no Firebase.
"""
import json, os, re, sys
from datetime import datetime, timezone
from pathlib import Path
import requests

KEY = os.environ["FIREBASE_KEY"]
PROJ = os.environ.get("FIREBASE_PROJ", "sala-valvulas-ow-163b3")
ROOT = f"https://firestore.googleapis.com/v1/projects/{PROJ}/databases/(default)/documents"
MAX_VALVES = {"512": 175, "513": 175, "514": 72}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def url(path):
    return f"{ROOT}/{path}?key={KEY}"


def decode(v):
    if not isinstance(v, dict):
        return v
    if "stringValue" in v:
        return v["stringValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "booleanValue" in v:
        return bool(v["booleanValue"])
    if "timestampValue" in v:
        return v["timestampValue"]
    if "nullValue" in v:
        return None
    if "arrayValue" in v:
        return [decode(x) for x in v.get("arrayValue", {}).get("values", [])]
    if "mapValue" in v:
        return {k: decode(x) for k, x in v.get("mapValue", {}).get("fields", {}).items()}
    return v


def fields(doc):
    return {k: decode(v) for k, v in doc.get("fields", {}).items()}


def get_doc(path):
    return requests.get(url(path), timeout=30)


def list_collection(path, page_size=500):
    r = requests.get(f"{ROOT}/{path}?pageSize={page_size}&key={KEY}", timeout=30)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return r.json().get("documents", [])


def validate_line(raw):
    line = str(raw or "").strip().lstrip("Ll")
    if line not in MAX_VALVES:
        raise ValueError(f"Linha inválida: {line}")
    return line


def validate_valve(line, raw):
    s = str(raw or "").strip()
    if not re.fullmatch(r"\d+", s):
        raise ValueError(f"Válvula inválida: {s}")
    valve = int(s)
    if not 1 <= valve <= MAX_VALVES[line]:
        raise ValueError(f"Válvula fora da faixa da L{line}: {valve}")
    return str(valve)


def opportunity_list(line=None, valve=None):
    out = []
    for d in list_collection("oportunidades", 500):
        f = fields(d)
        dl = str(f.get("linha", "")).lstrip("Ll")
        dv = str(f.get("valvula", ""))
        if line and dl != line:
            continue
        if valve and dv != str(valve):
            continue
        f["id"] = d["name"].split("/")[-1]
        out.append(f)
    out.sort(key=lambda x: (str(x.get("linha", "")), int(x.get("valvula", 0) or 0), str(x.get("subset", ""))))
    return out


def read_valve(cfg):
    line = validate_line(cfg.get("line"))
    raw_valve = str(cfg.get("valve") or "").strip()
    valve = "GERAL" if raw_valve.upper() == "GERAL" else validate_valve(line, raw_valve)

    r = get_doc(f"lines/{line}/valves/{valve}")
    if r.status_code == 404:
        parent = None
    else:
        r.raise_for_status()
        parent = fields(r.json())

    v2 = []
    for d in list_collection(f"lines/{line}/valves/{valve}/history", 500):
        f = fields(d)
        f["recordId"] = d["name"].split("/")[-1]
        v2.append(f)
    v2.sort(key=lambda x: str(x.get("timestamp", "")), reverse=True)

    legacy = []
    if parent:
        raw = parent.get("historico") or []
        if isinstance(raw, list):
            legacy = [x for x in raw if isinstance(x, dict)]
            legacy.sort(key=lambda x: str(x.get("timestamp", "")), reverse=True)

    return {
        "mode": "valve",
        "line": line,
        "valve": valve,
        "parent": parent,
        "historyV2": v2,
        "historyLegacy": legacy,
        "opportunities": opportunity_list(line, valve),
        "note": "historyV2 é o histórico usado pela automação Notion→Firebase; historyLegacy é o array legado do documento pai usado por telas antigas do app."
    }


def read_opportunities(cfg):
    line = None
    valve = None
    if str(cfg.get("line", "")).strip():
        line = validate_line(cfg.get("line"))
    if str(cfg.get("valve", "")).strip():
        if not line:
            raise ValueError("Para filtrar por válvula, informe também a linha")
        valve = validate_valve(line, cfg.get("valve"))
    return {
        "mode": "opportunities",
        "line": line,
        "valve": valve,
        "items": opportunity_list(line, valve)
    }


def read_preventive(cfg):
    line = validate_line(cfg.get("line"))
    r = get_doc(f"maintenance_cycle_state/{line}")
    cycle = fields(r.json()) if r.status_code == 200 else None
    if r.status_code not in (200, 404):
        r.raise_for_status()

    plans = []
    for d in list_collection("maintenance_plans", 500):
        f = fields(d)
        if str(f.get("line", "")) == line:
            f["id"] = d["name"].split("/")[-1]
            plans.append(f)
    plans.sort(key=lambda x: (str(x.get("month", "")), str(x.get("plannedDate", ""))), reverse=True)

    sap_orders = []
    for d in list_collection("sap_orders", 500):
        f = fields(d)
        if str(f.get("line", "")) != line or f.get("isValveMandatory") is not True:
            continue
        f["id"] = d["name"].split("/")[-1]
        sap_orders.append(f)
    rank = {"em_execucao": 0, "programada": 1, "aguardando": 2, "recebida": 3, "concluida": 9, "cancelada": 10}
    sap_orders.sort(key=lambda x: (rank.get(str(x.get("status", "")), 5), str(x.get("scheduledDate") or x.get("sapBaseDate") or ""), str(x.get("sapOrderNumber") or x.get("id") or "")))

    notion_sync = []
    for d in list_collection("preventive_notion_sync_queue", 500):
        f = fields(d)
        if str(f.get("line", "")) != line:
            continue
        f["id"] = d["name"].split("/")[-1]
        notion_sync.append(f)
    notion_sync.sort(key=lambda x: (0 if str(x.get("status", "")) == "pendente" else 1, str(x.get("executedAt", ""))), reverse=False)

    return {"mode": "preventive", "line": line, "cycle": cycle, "plans": plans, "sapOrders": sap_orders, "notionSyncQueue": notion_sync}


def read_line(cfg):
    line = validate_line(cfg.get("line"))
    docs = list_collection(f"lines/{line}/valves", 500)
    valves = []
    for d in docs:
        f = fields(d)
        doc_id = d["name"].split("/")[-1]
        if doc_id == "GERAL":
            continue
        valves.append({
            "docId": doc_id,
            "valveNumber": f.get("valveNumber"),
            "sonda_status": f.get("sonda_status", "ok"),
            "legacyHistoryCount": len(f.get("historico") or []) if isinstance(f.get("historico"), list) else 0,
        })
    valves.sort(key=lambda x: int(x.get("valveNumber") or x.get("docId") or 0))
    return {
        "mode": "line",
        "line": line,
        "valves": valves,
        "opportunities": opportunity_list(line, None)
    }


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "app_read_request.json"
    dst = sys.argv[2] if len(sys.argv) > 2 else "app_read_status.json"
    cfg = json.loads(Path(src).read_text(encoding="utf-8"))

    if not cfg.get("enabled", False):
        print("Leitura do app desativada.")
        return

    requested = str(cfg.get("requestedAt", "")).strip()
    mode = str(cfg.get("mode", "valve")).strip().casefold()

    try:
        if mode == "valve":
            result = read_valve(cfg)
        elif mode == "opportunities":
            result = read_opportunities(cfg)
        elif mode == "preventive":
            result = read_preventive(cfg)
        elif mode == "line":
            result = read_line(cfg)
        else:
            raise ValueError(f"Modo não suportado: {mode}")

        out = {
            "status": "verified",
            "requestedAt": requested,
            "verifiedAt": now_iso(),
            **result,
            "message": "Estado do app/Firebase relido em modo somente consulta."
        }
    except Exception as exc:
        out = {
            "status": "failed",
            "requestedAt": requested,
            "verifiedAt": now_iso(),
            "mode": mode,
            "error": str(exc)
        }
        Path(dst).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise

    Path(dst).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
