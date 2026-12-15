# -*- coding: utf-8 -*-
"""Aplica comandos operacionais no Firebase e confirma por releitura.

O arquivo de dispatch fica sem credenciais. A FIREBASE_KEY vem apenas de Secrets.
Operações suportadas:
- preventive_cycle_plan: posição do ciclo + programação mensal, opcionalmente ligada a ordens SAP;
- sap_order_upsert: cria/atualiza uma ordem SAP, registra histórico e, quando concluída,
  transforma as válvulas vinculadas em preventivas reais no histórico/painel;
- preventive_order_complete: conclui uma ordem mandatória, grava o histórico da faixa,
  avança o ciclo e programa a próxima ordem da linha.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

FIREBASE_KEY = os.environ["FIREBASE_KEY"]
PROJECT = os.environ.get("FIREBASE_PROJ", "sala-valvulas-ow-163b3")
ROOT = f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents"
MAX_VALVES = {"512": 175, "513": 175, "514": 72}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def url(path):
    return f"{ROOT}/{path}?key={FIREBASE_KEY}"


def get_doc(path):
    return requests.get(url(path), timeout=30)


def patch_doc(path, fields):
    return requests.patch(url(path), json={"fields": fields}, timeout=30)


def sv(v): return {"stringValue": str(v)}
def iv(v): return {"integerValue": str(int(v))}
def dv(v): return {"doubleValue": float(v)}
def bv(v): return {"booleanValue": bool(v)}
def av(values): return {"arrayValue": {"values": values}}

def ints(values): return av([iv(v) for v in values])
def strings(values): return av([sv(v) for v in values])


def decode_value(v):
    if "stringValue" in v: return v["stringValue"]
    if "integerValue" in v: return int(v["integerValue"])
    if "doubleValue" in v: return float(v["doubleValue"])
    if "booleanValue" in v: return bool(v["booleanValue"])
    if "arrayValue" in v: return [decode_value(x) for x in v.get("arrayValue", {}).get("values", [])]
    return None


def decode_fields(doc):
    return {k: decode_value(v) for k, v in doc.get("fields", {}).items()}


def preserve(existing, name, fallback):
    if existing and name in existing.get("fields", {}):
        return existing["fields"][name]
    return fallback


def write_status(path, payload):
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_id(value):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value).strip()).strip("-")


def normalize_sap_ids(values):
    out = []
    for value in values or []:
        text = str(value).strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_valves(values, line):
    out = []
    for value in values or []:
        n = int(value)
        if n < 1 or n > MAX_VALVES[line]:
            raise ValueError(f"válvula {n} inválida para L{line}")
        if n not in out:
            out.append(n)
    return out


def validate_preventive_plan(cfg):
    line = str(cfg.get("line", ""))
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    completed = int(cfg.get("completedThrough", 0))
    planned = [int(v) for v in cfg.get("plannedValves", [])]
    if not (1 <= completed <= MAX_VALVES[line]):
        raise ValueError("completedThrough inválido")
    if not planned:
        raise ValueError("plannedValves vazio")
    if any(v < 1 or v > MAX_VALVES[line] for v in planned):
        raise ValueError("plannedValves contém válvula inválida")
    expected = list(range(completed + 1, completed + 1 + len(planned)))
    if expected[-1] <= MAX_VALVES[line] and planned != expected:
        raise ValueError("plannedValves deve continuar sequencialmente após completedThrough")
    if not str(cfg.get("plannedDate", ""))[:10]:
        raise ValueError("plannedDate obrigatório")
    month = str(cfg.get("month", ""))
    if len(month) != 7 or month[4] != "-":
        raise ValueError("month deve ser YYYY-MM")
    if "linkedSapOrderIds" in cfg and not isinstance(cfg.get("linkedSapOrderIds"), list):
        raise ValueError("linkedSapOrderIds deve ser uma lista")
    return line, completed, planned, month


def apply_preventive_cycle_plan(cfg):
    line, completed, planned, month = validate_preventive_plan(cfg)
    request_id = str(cfg.get("requestId", ""))
    requested_at = str(cfg.get("requestedAt", ""))
    planned_date = str(cfg["plannedDate"])
    linked_sap_ids = normalize_sap_ids(cfg.get("linkedSapOrderIds", []))
    timestamp = now_iso()

    cycle_path = f"maintenance_cycle_state/{line}"
    cycle_r = get_doc(cycle_path)
    cycle_doc = cycle_r.json() if cycle_r.status_code == 200 else None
    if cycle_r.status_code not in (200, 404):
        cycle_r.raise_for_status()
    cycle_fields = {
        "line": sv(line),
        "lastCompletedValve": iv(completed),
        "completedThrough": iv(completed),
        "completedCount": preserve(cycle_doc, "completedCount", iv(completed)),
        "baselineCompletedCount": preserve(cycle_doc, "baselineCompletedCount", iv(completed)),
        "sapCompletedValves": preserve(cycle_doc, "sapCompletedValves", ints([])),
        "nextValve": iv(planned[0]),
        "cycleMax": iv(MAX_VALVES[line]),
        "source": sv("chatgpt_dispatch"),
        "baselineOnly": bv(True),
        "note": sv(f"Sequência preventiva confirmada até V{completed}; válvulas SAP concluídas passam a contar como preventivas."),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    r = patch_doc(cycle_path, cycle_fields)
    r.raise_for_status()

    plan_id = f"{month}-{line}"
    plan_path = f"maintenance_plans/{plan_id}"
    existing_r = get_doc(plan_path)
    existing_doc = existing_r.json() if existing_r.status_code == 200 else None
    if existing_r.status_code not in (200, 404):
        existing_r.raise_for_status()
    existing_decoded = decode_fields(existing_doc) if existing_doc else {}
    old_valves = [int(v) for v in (existing_decoded.get("valves") or [])]
    if old_valves and old_valves != planned:
        raise RuntimeError(f"Já existe programação conflitante em {plan_id}: {old_valves}")

    plan_fields = {
        "month": sv(month),
        "line": sv(line),
        "targetCount": iv(len(planned)),
        "startValve": iv(planned[0]),
        "endValve": iv(planned[-1]),
        "valves": ints(planned),
        "completedValves": preserve(existing_doc, "completedValves", ints([])),
        "linkedSapOrderIds": strings(linked_sap_ids) if "linkedSapOrderIds" in cfg else preserve(existing_doc, "linkedSapOrderIds", strings([])),
        "status": preserve(existing_doc, "status", sv("planejado")),
        "plannedDate": sv(planned_date),
        "previousCompletedThrough": iv(completed),
        "source": sv("chatgpt_dispatch"),
        "createdAt": preserve(existing_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    r = patch_doc(plan_path, plan_fields)
    r.raise_for_status()

    cycle_check = get_doc(cycle_path)
    plan_check = get_doc(plan_path)
    cycle_check.raise_for_status(); plan_check.raise_for_status()
    c = decode_fields(cycle_check.json())
    p = decode_fields(plan_check.json())

    expected_cycle = c.get("lastCompletedValve") == completed and c.get("nextValve") == planned[0] and c.get("lastRequestId") == request_id
    expected_plan = p.get("valves") == planned and p.get("plannedDate") == planned_date and p.get("lastRequestId") == request_id
    if "linkedSapOrderIds" in cfg:
        expected_plan = expected_plan and p.get("linkedSapOrderIds") == linked_sap_ids
    if not (expected_cycle and expected_plan):
        raise RuntimeError("releitura do Firebase não confirmou o estado solicitado")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_cycle_plan",
        "line": line,
        "completedThrough": completed,
        "completedCount": c.get("completedCount", completed),
        "nextValve": planned[0],
        "plannedValves": planned,
        "plannedDate": planned_date,
        "month": month,
        "planId": plan_id,
        "linkedSapOrderIds": p.get("linkedSapOrderIds") or [],
        "verifiedAt": now_iso(),
        "message": "Ciclo preventivo, programação e vínculos SAP relidos e verificados no Firebase."
    }



def apply_preventive_cycle_catchup(cfg):
    line = str(cfg.get("line", "")).strip()
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    completed = int(cfg.get("completedThrough", 0))
    if not (1 <= completed <= MAX_VALVES[line]):
        raise ValueError("completedThrough inválido")
    next_valve = int(cfg.get("nextValve", 1 if completed >= MAX_VALVES[line] else completed + 1))
    expected_next = 1 if completed >= MAX_VALVES[line] else completed + 1
    if next_valve != expected_next:
        raise ValueError("nextValve deve continuar sequencialmente após completedThrough")
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    note = str(cfg.get("note", "")).strip() or f"Sequência preventiva confirmada em campo até V{completed}; próxima V{next_valve}."
    timestamp = now_iso()

    cycle_path = f"maintenance_cycle_state/{line}"
    cycle_r = get_doc(cycle_path)
    cycle_doc = cycle_r.json() if cycle_r.status_code == 200 else None
    if cycle_r.status_code not in (200, 404):
        cycle_r.raise_for_status()

    cycle_fields = {
        "line": sv(line),
        "lastCompletedValve": iv(completed),
        "completedThrough": iv(completed),
        "completedCount": iv(completed),
        "baselineCompletedCount": iv(completed),
        "sapCompletedValves": preserve(cycle_doc, "sapCompletedValves", ints([])),
        "nextValve": iv(next_valve),
        "cycleMax": iv(MAX_VALVES[line]),
        "source": sv("chatgpt_field_confirmation"),
        "baselineOnly": bv(True),
        "note": sv(note),
        "createdAt": preserve(cycle_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(cycle_path, cycle_fields).raise_for_status()

    closed_plans = []
    plans_r = requests.get(f"{ROOT}/maintenance_plans?pageSize=100&key={FIREBASE_KEY}", timeout=30)
    plans_r.raise_for_status()
    for doc in plans_r.json().get("documents", []):
        p = decode_fields(doc)
        if str(p.get("line", "")) != line:
            continue
        valves = [int(v) for v in (p.get("valves") or [])]
        if not valves or max(valves) > completed:
            continue
        path = "/".join(doc["name"].split("/documents/")[-1].split("/"))
        fields = doc.get("fields", {}).copy()
        fields["completedValves"] = ints(valves)
        fields["status"] = sv("concluido")
        fields["updatedAt"] = sv(timestamp)
        fields["lastRequestId"] = sv(request_id)
        patch_doc(path, fields).raise_for_status()
        check = get_doc(path)
        check.raise_for_status()
        pc = decode_fields(check.json())
        if pc.get("status") != "concluido" or [int(v) for v in (pc.get("completedValves") or [])] != valves:
            raise RuntimeError(f"releitura não confirmou fechamento do plano {path}")
        closed_plans.append(path)

    check = get_doc(cycle_path)
    check.raise_for_status()
    out = decode_fields(check.json())
    if int(out.get("completedThrough") or 0) != completed or int(out.get("nextValve") or 0) != next_valve or out.get("lastRequestId") != request_id:
        raise RuntimeError("releitura não confirmou atualização do ciclo preventivo")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_cycle_catchup",
        "line": line,
        "completedThrough": completed,
        "nextValve": next_valve,
        "closedPlans": closed_plans,
        "verifiedAt": now_iso(),
        "message": "Marco preventivo atualizado e planos antigos aplicáveis fechados após releitura do Firebase."
    }


def apply_preventive_history_months(cfg):
    line = str(cfg.get("line", "")).strip()
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    months = cfg.get("months", [])
    if not isinstance(months, list) or not months:
        raise ValueError("months deve ser uma lista não vazia")
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    timestamp = now_iso()
    written = []

    for entry in months:
        month = str(entry.get("month", "")).strip()
        valves = normalize_valves(entry.get("valves", []), line)
        blocks = [str(x).strip() for x in entry.get("completionBlocks", []) if str(x).strip()]
        if len(month) != 7 or month[4] != "-":
            raise ValueError(f"mês inválido: {month}")
        if not valves:
            raise ValueError(f"válvulas ausentes em {month}")
        expected = list(range(min(valves), max(valves) + 1))
        if valves != expected:
            raise ValueError(f"válvulas de {month} devem ser sequenciais")

        plan_id = f"{month}-{line}"
        plan_path = f"maintenance_plans/{plan_id}"
        r = get_doc(plan_path)
        existing_doc = r.json() if r.status_code == 200 else None
        if r.status_code not in (200, 404):
            r.raise_for_status()
        p = decode_fields(existing_doc) if existing_doc else {}
        existing_valves = [int(v) for v in (p.get("valves") or [])]
        if existing_valves and existing_valves != valves:
            raise RuntimeError(f"plano conflitante em {plan_id}: {existing_valves}")

        fields = {
            "month": sv(month),
            "line": sv(line),
            "targetCount": iv(len(valves)),
            "startValve": iv(valves[0]),
            "endValve": iv(valves[-1]),
            "valves": ints(valves),
            "completedValves": ints(valves),
            "linkedSapOrderIds": preserve(existing_doc, "linkedSapOrderIds", strings([])),
            "status": sv("concluido"),
            "plannedDate": preserve(existing_doc, "plannedDate", sv("")),
            "previousCompletedThrough": preserve(existing_doc, "previousCompletedThrough", iv(valves[0] - 1)),
            "source": sv("chatgpt_field_history"),
            "completionBlocks": strings(blocks),
            "note": sv(str(entry.get("note", "")).strip()),
            "createdAt": preserve(existing_doc, "createdAt", sv(timestamp)),
            "updatedAt": sv(timestamp),
            "lastRequestId": sv(request_id),
        }
        patch_doc(plan_path, fields).raise_for_status()
        check = get_doc(plan_path); check.raise_for_status()
        pc = decode_fields(check.json())
        if pc.get("status") != "concluido" or [int(v) for v in (pc.get("completedValves") or [])] != valves:
            raise RuntimeError(f"releitura não confirmou histórico mensal {plan_id}")
        written.append({"planId": plan_id, "month": month, "valves": valves, "completionBlocks": pc.get("completionBlocks") or []})

    cycle_path = f"maintenance_cycle_state/{line}"
    cr = get_doc(cycle_path); cr.raise_for_status()
    cycle_doc = cr.json(); current = decode_fields(cycle_doc)
    completed = int(cfg.get("completedThrough", current.get("completedThrough") or 0))
    next_valve = int(cfg.get("nextValve", current.get("nextValve") or (completed + 1)))
    cycle_fields = cycle_doc.get("fields", {}).copy()
    cycle_fields["lastCompletedValve"] = iv(completed)
    cycle_fields["completedThrough"] = iv(completed)
    cycle_fields["completedCount"] = iv(completed)
    cycle_fields["baselineCompletedCount"] = iv(completed)
    cycle_fields["nextValve"] = iv(next_valve)
    cycle_fields["source"] = sv("chatgpt_field_history")
    cycle_fields["note"] = sv(str(cfg.get("cycleNote", "")).strip() or f"Histórico preventivo mensal confirmado até V{completed}; próxima V{next_valve}.")
    cycle_fields["updatedAt"] = sv(timestamp)
    cycle_fields["lastRequestId"] = sv(request_id)
    patch_doc(cycle_path, cycle_fields).raise_for_status()
    cc = decode_fields(get_doc(cycle_path).json())
    if int(cc.get("completedThrough") or 0) != completed or int(cc.get("nextValve") or 0) != next_valve:
        raise RuntimeError("releitura não confirmou o marco do ciclo")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_history_months",
        "line": line,
        "completedThrough": completed,
        "nextValve": next_valve,
        "months": written,
        "verifiedAt": now_iso(),
        "message": "Histórico mensal preventivo e marco do ciclo confirmados após releitura do Firebase."
    }


def apply_preventive_month_progress(cfg):
    line = str(cfg.get("line", "")).strip()
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    month = str(cfg.get("month", "")).strip()
    if len(month) != 7 or month[4] != "-":
        raise ValueError("month deve ser YYYY-MM")
    planned = normalize_valves(cfg.get("plannedValves", []), line)
    completed = normalize_valves(cfg.get("completedValves", []), line)
    if not planned or not completed:
        raise ValueError("plannedValves e completedValves são obrigatórios")
    if planned != list(range(planned[0], planned[-1] + 1)):
        raise ValueError("plannedValves deve ser sequencial")
    if completed != list(range(completed[0], completed[-1] + 1)):
        raise ValueError("completedValves deve ser sequencial")
    if any(v not in planned for v in completed):
        raise ValueError("completedValves deve estar dentro do plano")
    if completed[0] != planned[0]:
        raise ValueError("progresso deve começar na primeira válvula do plano")
    previous = int(cfg.get("previousCompletedThrough", planned[0] - 1))
    if planned[0] != previous + 1:
        raise ValueError("plano deve continuar após previousCompletedThrough")

    through = completed[-1]
    next_valve = 1 if through >= MAX_VALVES[line] else through + 1
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    timestamp = now_iso()
    note = str(cfg.get("note", "")).strip() or f"Preventiva mensal em andamento: concluída até V{through}; próxima V{next_valve}."

    cycle_path = f"maintenance_cycle_state/{line}"
    cr = get_doc(cycle_path)
    cycle_doc = cr.json() if cr.status_code == 200 else None
    if cr.status_code not in (200, 404):
        cr.raise_for_status()
    cycle_fields = {
        "line": sv(line),
        "lastCompletedValve": iv(through),
        "completedThrough": iv(through),
        "completedCount": iv(through),
        "baselineCompletedCount": iv(through),
        "sapCompletedValves": preserve(cycle_doc, "sapCompletedValves", ints([])),
        "nextValve": iv(next_valve),
        "cycleMax": iv(MAX_VALVES[line]),
        "source": sv("chatgpt_field_history"),
        "baselineOnly": bv(True),
        "note": sv(note),
        "createdAt": preserve(cycle_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(cycle_path, cycle_fields).raise_for_status()

    plan_id = f"{month}-{line}"
    plan_path = f"maintenance_plans/{plan_id}"
    pr = get_doc(plan_path)
    plan_doc = pr.json() if pr.status_code == 200 else None
    if pr.status_code not in (200, 404):
        pr.raise_for_status()
    p = decode_fields(plan_doc) if plan_doc else {}
    existing = [int(v) for v in (p.get("valves") or [])]
    if existing and existing != planned:
        raise RuntimeError(f"plano conflitante em {plan_id}: {existing}")

    status = "concluido" if completed == planned else "em_andamento"
    plan_fields = {
        "month": sv(month),
        "line": sv(line),
        "targetCount": iv(len(planned)),
        "startValve": iv(planned[0]),
        "endValve": iv(planned[-1]),
        "valves": ints(planned),
        "completedValves": ints(completed),
        "linkedSapOrderIds": preserve(plan_doc, "linkedSapOrderIds", strings([])),
        "status": sv(status),
        "plannedDate": preserve(plan_doc, "plannedDate", sv("A definir")),
        "previousCompletedThrough": iv(previous),
        "source": sv("chatgpt_field_history"),
        "completionBlocks": strings([f"V{completed[0]}–V{completed[-1]}"]),
        "note": sv(note),
        "createdAt": preserve(plan_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(plan_path, plan_fields).raise_for_status()

    cc = decode_fields(get_doc(cycle_path).json())
    pc = decode_fields(get_doc(plan_path).json())
    if int(cc.get("completedThrough") or 0) != through or int(cc.get("nextValve") or 0) != next_valve:
        raise RuntimeError("releitura não confirmou o ciclo")
    if [int(v) for v in (pc.get("valves") or [])] != planned or [int(v) for v in (pc.get("completedValves") or [])] != completed or pc.get("status") != status:
        raise RuntimeError("releitura não confirmou o plano mensal")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_month_progress",
        "line": line,
        "month": month,
        "plannedValves": planned,
        "completedValves": completed,
        "completedThrough": through,
        "nextValve": next_valve,
        "planStatus": status,
        "verifiedAt": now_iso(),
        "message": "Progresso preventivo mensal e ciclo confirmados após releitura do Firebase."
    }


def apply_preventive_plan_correction(cfg):
    line = str(cfg.get("line", "")).strip()
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    current_month = str(cfg.get("currentMonth", "")).strip()
    current_valves = normalize_valves(cfg.get("currentValves", []), line)
    next_valves = normalize_valves(cfg.get("nextValves", []), line)
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    if len(current_month) != 7 or current_month[4] != "-":
        raise ValueError("currentMonth deve ser YYYY-MM")
    if not current_valves or current_valves != list(range(current_valves[0], current_valves[-1] + 1)):
        raise ValueError("currentValves deve ser sequencial")
    if not next_valves or next_valves != list(range(next_valves[0], next_valves[-1] + 1)):
        raise ValueError("nextValves deve ser sequencial")
    if next_valves[0] != current_valves[-1] + 1:
        raise ValueError("nextValves deve continuar após currentValves")
    timestamp = now_iso()
    through = current_valves[-1]
    next_valve = next_valves[0]

    current_path = f"maintenance_plans/{current_month}-{line}"
    cr = get_doc(current_path)
    current_doc = cr.json() if cr.status_code == 200 else None
    if cr.status_code not in (200, 404):
        cr.raise_for_status()
    current_fields = {
        "month": sv(current_month),
        "line": sv(line),
        "targetCount": iv(len(current_valves)),
        "startValve": iv(current_valves[0]),
        "endValve": iv(current_valves[-1]),
        "valves": ints(current_valves),
        "completedValves": ints(current_valves),
        "linkedSapOrderIds": preserve(current_doc, "linkedSapOrderIds", strings([])),
        "status": sv("concluido"),
        "plannedDate": preserve(current_doc, "plannedDate", sv("")),
        "previousCompletedThrough": iv(current_valves[0] - 1),
        "source": sv("chatgpt_field_correction"),
        "completionBlocks": strings([f"V{current_valves[0]}–V{current_valves[-1]}"]),
        "note": sv(str(cfg.get("currentNote", "")).strip()),
        "createdAt": preserve(current_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(current_path, current_fields).raise_for_status()

    cycle_path = f"maintenance_cycle_state/{line}"
    rr = get_doc(cycle_path)
    cycle_doc = rr.json() if rr.status_code == 200 else None
    if rr.status_code not in (200, 404):
        rr.raise_for_status()
    cycle_fields = {
        "line": sv(line),
        "lastCompletedValve": iv(through),
        "completedThrough": iv(through),
        "completedCount": iv(through),
        "baselineCompletedCount": iv(through),
        "sapCompletedValves": preserve(cycle_doc, "sapCompletedValves", ints([])),
        "nextValve": iv(next_valve),
        "cycleMax": iv(MAX_VALVES[line]),
        "source": sv("chatgpt_field_correction"),
        "baselineOnly": bv(True),
        "note": sv(str(cfg.get("cycleNote", "")).strip()),
        "createdAt": preserve(cycle_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(cycle_path, cycle_fields).raise_for_status()

    next_path = f"maintenance_plans/next-{line}"
    nr = get_doc(next_path)
    next_doc = nr.json() if nr.status_code == 200 else None
    if nr.status_code not in (200, 404):
        nr.raise_for_status()
    next_fields = {
        "month": sv("A definir"),
        "line": sv(line),
        "targetCount": iv(len(next_valves)),
        "startValve": iv(next_valves[0]),
        "endValve": iv(next_valves[-1]),
        "valves": ints(next_valves),
        "completedValves": ints([]),
        "linkedSapOrderIds": preserve(next_doc, "linkedSapOrderIds", strings([])),
        "status": sv("planejado"),
        "plannedDate": sv("A definir"),
        "previousCompletedThrough": iv(through),
        "source": sv("chatgpt_field_correction"),
        "completionBlocks": strings([]),
        "note": sv(str(cfg.get("nextNote", "")).strip()),
        "createdAt": preserve(next_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(next_path, next_fields).raise_for_status()

    cur = decode_fields(get_doc(current_path).json())
    cyc = decode_fields(get_doc(cycle_path).json())
    nxt = decode_fields(get_doc(next_path).json())
    if cur.get("status") != "concluido" or [int(v) for v in (cur.get("completedValves") or [])] != current_valves:
        raise RuntimeError("releitura não confirmou bloco atual corrigido")
    if int(cyc.get("completedThrough") or 0) != through or int(cyc.get("nextValve") or 0) != next_valve:
        raise RuntimeError("releitura não confirmou ciclo corrigido")
    if nxt.get("status") != "planejado" or [int(v) for v in (nxt.get("valves") or [])] != next_valves:
        raise RuntimeError("releitura não confirmou próximo bloco")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_plan_correction",
        "line": line,
        "currentMonth": current_month,
        "completedValves": current_valves,
        "completedThrough": through,
        "nextValve": next_valve,
        "nextValves": next_valves,
        "verifiedAt": now_iso(),
        "message": "Bloco preventivo corrigido e próximo bloco salvo após releitura do Firebase."
    }

def validate_sap_order(cfg):
    order = str(cfg.get("sapOrderNumber", "")).strip()
    line = str(cfg.get("line", "")).strip()
    month = str(cfg.get("month", "")).strip()
    if not order:
        raise ValueError("sapOrderNumber obrigatório")
    if line not in MAX_VALVES:
        raise ValueError("linha SAP inválida")
    if len(month) != 7 or month[4] != "-":
        raise ValueError("month deve ser YYYY-MM")
    status = str(cfg.get("status", "recebida")).strip().lower()
    if status not in {"recebida", "planejada", "em_andamento", "concluida", "cancelada"}:
        raise ValueError("status SAP inválido")
    if "linkedValves" in cfg and not isinstance(cfg.get("linkedValves"), list):
        raise ValueError("linkedValves deve ser uma lista")
    normalize_valves(cfg.get("linkedValves", []), line)
    return order, line, month, status


def write_valve_preventive_history(order, line, valves, event_date, description, closing_comment, source, timestamp):
    paths = []
    for valve in valves:
        history_id = safe_id(f"sap-{order}-v{valve}")
        path = f"lines/{line}/valves/{valve}/history/{history_id}"
        existing_r = get_doc(path)
        existing_doc = existing_r.json() if existing_r.status_code == 200 else None
        if existing_r.status_code not in (200, 404):
            existing_r.raise_for_status()
        text = description or f"Preventiva vinculada à ordem SAP {order}."
        fields = {
            "id": sv(history_id),
            "timestamp": sv(event_date),
            "type": sv("preventiva"),
            "subset": sv("SAP"),
            "description": sv(text),
            "executante": sv("SAP"),
            "turno": sv(""),
            "status": sv("ok"),
            "isCritical": bv(False),
            "source": sv(source),
            "sapOrderId": sv(order),
            "closingComment": sv(closing_comment),
            "line": sv(line),
            "valve": sv(valve),
            "createdAt": preserve(existing_doc, "createdAt", sv(timestamp)),
            "updatedAt": sv(timestamp),
        }
        r = patch_doc(path, fields)
        r.raise_for_status()
        check = get_doc(path); check.raise_for_status()
        h = decode_fields(check.json())
        if h.get("type") != "preventiva" or h.get("sapOrderId") != order or str(h.get("valve")) != str(valve):
            raise RuntimeError(f"releitura não confirmou preventiva SAP da V{valve}")
        paths.append(path)
    return paths


def update_plan_completion(line, month, valves, timestamp, request_id):
    plan_path = f"maintenance_plans/{month}-{line}"
    r = get_doc(plan_path)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    doc = r.json(); p = decode_fields(doc)
    planned = [int(v) for v in (p.get("valves") or [])]
    completed = [int(v) for v in (p.get("completedValves") or [])]
    for valve in valves:
        if valve in planned and valve not in completed:
            completed.append(valve)
    complete = bool(planned) and all(v in completed for v in planned)
    fields = {
        "month": preserve(doc, "month", sv(month)),
        "line": preserve(doc, "line", sv(line)),
        "targetCount": preserve(doc, "targetCount", iv(len(planned))),
        "startValve": preserve(doc, "startValve", iv(planned[0] if planned else 1)),
        "endValve": preserve(doc, "endValve", iv(planned[-1] if planned else 1)),
        "valves": preserve(doc, "valves", ints(planned)),
        "completedValves": ints(completed),
        "linkedSapOrderIds": preserve(doc, "linkedSapOrderIds", strings([])),
        "status": sv("concluido" if complete else ("em_andamento" if completed else str(p.get("status") or "planejado"))),
        "plannedDate": preserve(doc, "plannedDate", sv("")),
        "previousCompletedThrough": preserve(doc, "previousCompletedThrough", iv(0)),
        "source": preserve(doc, "source", sv("chatgpt_dispatch")),
        "createdAt": preserve(doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(plan_path, fields).raise_for_status()
    check = get_doc(plan_path); check.raise_for_status()
    out = decode_fields(check.json())
    if sorted(int(v) for v in (out.get("completedValves") or [])) != sorted(completed):
        raise RuntimeError("releitura não confirmou progresso do plano preventivo")
    return {"path": plan_path, "completedValves": completed, "status": out.get("status")}


def update_cycle_from_sap(line, valves, timestamp, request_id):
    path = f"maintenance_cycle_state/{line}"
    r = get_doc(path)
    doc = r.json() if r.status_code == 200 else None
    if r.status_code not in (200, 404):
        r.raise_for_status()
    c = decode_fields(doc) if doc else {}
    through = int(c.get("completedThrough") or c.get("lastCompletedValve") or 0)
    baseline = int(c.get("baselineCompletedCount") or c.get("completedCount") or through)
    recorded = normalize_valves(c.get("sapCompletedValves") or [], line)
    for valve in valves:
        if valve not in recorded:
            recorded.append(valve)

    contiguous = through
    recorded_set = set(recorded)
    while contiguous < MAX_VALVES[line] and (contiguous + 1) in recorded_set:
        contiguous += 1

    new_after_baseline = {v for v in recorded_set if v > baseline}
    completed_count = min(MAX_VALVES[line], baseline + len(new_after_baseline))
    completed_count = max(completed_count, contiguous)
    next_valve = 1 if contiguous >= MAX_VALVES[line] else contiguous + 1
    fields = {
        "line": sv(line),
        "lastCompletedValve": iv(contiguous),
        "completedThrough": iv(contiguous),
        "completedCount": iv(completed_count),
        "baselineCompletedCount": iv(baseline),
        "sapCompletedValves": ints(sorted(recorded_set)),
        "nextValve": iv(next_valve),
        "cycleMax": iv(MAX_VALVES[line]),
        "source": sv("sap_preventive_completion"),
        "baselineOnly": bv(False),
        "note": sv("Preventivas do painel contam válvulas concluídas vinculadas às ordens SAP."),
        "createdAt": preserve(doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(path, fields).raise_for_status()
    check = get_doc(path); check.raise_for_status()
    out = decode_fields(check.json())
    if int(out.get("completedCount") or 0) != completed_count or out.get("lastRequestId") != request_id:
        raise RuntimeError("releitura não confirmou contagem preventiva do ciclo")
    return {
        "completedThrough": int(out.get("completedThrough") or 0),
        "completedCount": int(out.get("completedCount") or 0),
        "nextValve": int(out.get("nextValve") or 1),
        "sapCompletedValves": out.get("sapCompletedValves") or [],
    }


def apply_sap_order_upsert(cfg):
    order, line, month, status = validate_sap_order(cfg)
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    timestamp = now_iso()
    order_id = safe_id(order)
    if not order_id:
        raise ValueError("número SAP inválido")
    order_path = f"sap_orders/{order_id}"

    existing_r = get_doc(order_path)
    existing_doc = existing_r.json() if existing_r.status_code == 200 else None
    if existing_r.status_code not in (200, 404):
        existing_r.raise_for_status()

    description = str(cfg.get("description", "")).strip()
    system_status = str(cfg.get("systemStatus", "")).strip()
    start_date = str(cfg.get("startDate", "")).strip()
    actual_end = str(cfg.get("actualEndDate", "")).strip()
    maintenance_plan = str(cfg.get("maintenancePlan", "")).strip()
    sap_type = str(cfg.get("sapType", "")).strip()
    activity_type = str(cfg.get("activityType", "")).strip()
    source = str(cfg.get("source", "sap_iw38_chatgpt")).strip() or "sap_iw38_chatgpt"
    closing_comment = str(cfg.get("closingComment", "")).strip()
    linked_valves = normalize_valves(cfg.get("linkedValves", []), line)

    fields = {
        "sapOrderNumber": sv(order),
        "month": sv(month),
        "line": sv(line),
        "description": sv(description),
        "status": sv(status),
        "systemStatus": sv(system_status),
        "startDate": sv(start_date),
        "actualEndDate": sv(actual_end),
        "maintenancePlan": sv(maintenance_plan),
        "sapType": sv(sap_type),
        "activityType": sv(activity_type),
        "linkedValves": ints(linked_valves) if "linkedValves" in cfg else preserve(existing_doc, "linkedValves", ints([])),
        "closingComment": sv(closing_comment) if "closingComment" in cfg else preserve(existing_doc, "closingComment", sv("")),
        "totalValue": preserve(existing_doc, "totalValue", dv(0)),
        "materials": preserve(existing_doc, "materials", av([])),
        "source": sv(source),
        "createdAt": preserve(existing_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    r = patch_doc(order_path, fields)
    r.raise_for_status()

    event_type = str(cfg.get("historyEvent", status)).strip() or status
    event_date = actual_end or start_date or requested_at or timestamp
    event_id = safe_id(request_id or f"{event_type}-{event_date}")[:120]
    history_path = f"{order_path}/history/{event_id}"
    history_fields = {
        "event": sv(event_type),
        "status": sv(status),
        "eventDate": sv(event_date),
        "description": sv(str(cfg.get("historyDescription", "")).strip() or f"Ordem SAP {order} atualizada para {status}."),
        "closingComment": sv(closing_comment),
        "linkedValves": ints(linked_valves),
        "systemStatus": sv(system_status),
        "source": sv(source),
        "requestId": sv(request_id),
        "createdAt": sv(timestamp),
    }
    r = patch_doc(history_path, history_fields)
    r.raise_for_status()

    preventive_paths = []
    plan_result = None
    cycle_result = None
    if status == "concluida" and linked_valves:
        preventive_paths = write_valve_preventive_history(
            order, line, linked_valves, event_date, description, closing_comment, source, timestamp
        )
        plan_result = update_plan_completion(line, month, linked_valves, timestamp, request_id)
        cycle_result = update_cycle_from_sap(line, linked_valves, timestamp, request_id)

    order_check = get_doc(order_path)
    hist_check = get_doc(history_path)
    order_check.raise_for_status(); hist_check.raise_for_status()
    o = decode_fields(order_check.json())
    h = decode_fields(hist_check.json())
    if not (o.get("sapOrderNumber") == order and o.get("line") == line and o.get("status") == status and o.get("lastRequestId") == request_id):
        raise RuntimeError("releitura não confirmou a ordem SAP")
    if "linkedValves" in cfg and [int(v) for v in (o.get("linkedValves") or [])] != linked_valves:
        raise RuntimeError("releitura não confirmou as válvulas da ordem SAP")
    if not (h.get("event") == event_type and h.get("requestId") == request_id):
        raise RuntimeError("releitura não confirmou o histórico da ordem SAP")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "sap_order_upsert",
        "sapOrderNumber": order,
        "line": line,
        "month": month,
        "sapStatus": status,
        "systemStatus": system_status,
        "actualEndDate": actual_end,
        "linkedValves": linked_valves,
        "closingComment": closing_comment,
        "historyEvent": event_type,
        "historyPath": history_path,
        "preventiveHistoryPaths": preventive_paths,
        "planProgress": plan_result,
        "cycle": cycle_result,
        "verifiedAt": now_iso(),
        "message": "Ordem SAP, histórico e preventivas vinculadas foram relidos e verificados no Firebase."
    }



ORDER_TARGETS = {"512": 7, "513": 7, "514": 5}


def make_sequence(line, start, count):
    out = []
    n = int(start)
    for _ in range(int(count)):
        out.append(n)
        n += 1
        if n > MAX_VALVES[line]:
            n = 1
    return out


def parse_execution_day(value):
    text = str(value or "").strip()
    if not text:
        raise ValueError("executedAt obrigatório")
    raw = text[:10]
    try:
        day = datetime.strptime(raw, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("executedAt deve começar com YYYY-MM-DD") from exc
    return text, day


def list_collection_docs(path, page_size=500):
    r = requests.get(f"{ROOT}/{path}?pageSize={page_size}&key={FIREBASE_KEY}", timeout=30)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return r.json().get("documents", [])


def apply_preventive_order_complete(cfg):
    line = str(cfg.get("line", "")).strip()
    if line not in MAX_VALVES:
        raise ValueError("linha inválida")
    order = str(cfg.get("sapOrderNumber", "")).strip()
    if not order:
        raise ValueError("sapOrderNumber obrigatório")
    order_id = safe_id(order)
    valves = normalize_valves(cfg.get("valves", []), line)
    if not valves:
        raise ValueError("valves obrigatório")
    expected_sequence = make_sequence(line, valves[0], len(valves))
    if valves != expected_sequence:
        raise ValueError("valves deve ser uma sequência contínua, incluindo virada do ciclo quando aplicável")

    executed_at, executed_day = parse_execution_day(cfg.get("executedAt"))
    next_date = (executed_day + timedelta(days=15)).strftime("%Y-%m-%d")
    notion_page_id = str(cfg.get("notionPageId", "")).strip()
    if not notion_page_id:
        raise ValueError("notionPageId obrigatório para manter Notion e app vinculados")
    request_id = str(cfg.get("requestId", "")).strip()
    requested_at = str(cfg.get("requestedAt", ""))
    note = str(cfg.get("note", "")).strip()
    timestamp = now_iso()

    order_path = f"sap_orders/{order_id}"
    order_r = get_doc(order_path)
    if order_r.status_code != 200:
        raise ValueError(f"ordem SAP {order} não encontrada no app")
    order_doc = order_r.json()
    o = decode_fields(order_doc)
    if str(o.get("line", "")) != line:
        raise ValueError(f"ordem {order} pertence à L{o.get('line')}, não à L{line}")
    if o.get("isValveMandatory") is not True:
        raise ValueError("ordem não está marcada como preventiva mandatória de válvulas")

    assigned = [int(v) for v in (o.get("assignedValves") or [])]
    if assigned and assigned != valves:
        raise ValueError(f"faixa informada {valves} difere da programada {assigned}")
    if o.get("status") == "concluida":
        old = [int(v) for v in (o.get("executedValves") or [])]
        if old and old != valves:
            raise ValueError("ordem já concluída com outra faixa")

    cycle_path = f"maintenance_cycle_state/{line}"
    cycle_r = get_doc(cycle_path)
    cycle_doc = cycle_r.json() if cycle_r.status_code == 200 else None
    if cycle_r.status_code not in (200, 404):
        cycle_r.raise_for_status()
    cycle = decode_fields(cycle_doc) if cycle_doc else {}
    cycle_next = int(cycle.get("nextValve") or valves[0])
    if not assigned and cycle_next != valves[0]:
        raise ValueError(f"a faixa deve começar na próxima válvula do ciclo: V{cycle_next}")

    description = str(o.get("description") or "Preventiva mandatória de válvulas").strip()
    history_paths = []
    for valve in valves:
        rid = f"sap-{order_id}-v{valve}"
        path = f"lines/{line}/valves/{valve}/history/{rid}"
        existing_r = get_doc(path)
        existing_doc = existing_r.json() if existing_r.status_code == 200 else None
        if existing_r.status_code not in (200, 404):
            existing_r.raise_for_status()
        desc = f"[{order}] Preventiva mandatória concluída. {description}"
        if note:
            desc += f" | {note}"
        fields = {
            "id": sv(rid),
            "timestamp": sv(executed_at),
            "subset": sv("Geral"),
            "type": sv("preventiva"),
            "description": sv(desc),
            "executante": preserve(existing_doc, "executante", sv("")),
            "turno": preserve(existing_doc, "turno", sv("")),
            "status": sv("ok"),
            "isCritical": bv(False),
            "source": sv("sap_preventive_order"),
            "sapOrderId": sv(order),
            "notionPageId": sv(notion_page_id),
            "notionSyncPending": bv(False),
            "line": sv(line),
            "valve": sv(str(valve)),
            "createdAt": preserve(existing_doc, "createdAt", sv(timestamp)),
            "updatedAt": sv(timestamp),
            "lastRequestId": sv(request_id),
        }
        patch_doc(path, fields).raise_for_status()
        parent_path = f"lines/{line}/valves/{valve}"
        parent_r = get_doc(parent_path)
        parent_doc = parent_r.json() if parent_r.status_code == 200 else None
        if parent_r.status_code not in (200, 404):
            parent_r.raise_for_status()
        patch_doc(parent_path, {
            "valveNumber": preserve(parent_doc, "valveNumber", iv(valve)),
        }).raise_for_status()
        history_paths.append(path)

    order_fields = order_doc.get("fields", {}).copy()
    order_fields.update({
        "status": sv("concluida"),
        "appExecutionStatus": sv("concluida"),
        "executedAt": sv(executed_at),
        "executedValves": ints(valves),
        "notionPageId": sv(notion_page_id),
        "notionSyncPending": bv(False),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    })
    patch_doc(order_path, order_fields).raise_for_status()

    plan_path = f"maintenance_plans/{order_id}"
    plan_r = get_doc(plan_path)
    plan_doc = plan_r.json() if plan_r.status_code == 200 else None
    if plan_r.status_code not in (200, 404):
        plan_r.raise_for_status()
    plan_fields = {
        "month": preserve(plan_doc, "month", sv(str(o.get("month") or executed_at[:7]))),
        "line": sv(line),
        "targetCount": iv(len(valves)),
        "startValve": iv(valves[0]),
        "endValve": iv(valves[-1]),
        "valves": ints(valves),
        "completedValves": ints(valves),
        "linkedSapOrderIds": strings([order]),
        "sapOrderId": sv(order),
        "status": sv("concluido"),
        "plannedDate": preserve(plan_doc, "plannedDate", sv(str(o.get("scheduledDate") or ""))),
        "executedAt": sv(executed_at),
        "notionSyncPending": bv(False),
        "sapBaseDate": preserve(plan_doc, "sapBaseDate", sv(str(o.get("sapBaseDate") or ""))),
        "source": sv("sap_preventive_order"),
        "createdAt": preserve(plan_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(plan_path, plan_fields).raise_for_status()

    next_valve = 1 if valves[-1] >= MAX_VALVES[line] else valves[-1] + 1
    cycle_fields = {
        "line": sv(line),
        "lastCompletedValve": iv(valves[-1]),
        "completedThrough": iv(valves[-1]),
        "completedCount": iv(valves[-1]),
        "baselineCompletedCount": iv(valves[-1]),
        "sapCompletedValves": preserve(cycle_doc, "sapCompletedValves", ints([])),
        "nextValve": iv(next_valve),
        "cycleMax": iv(MAX_VALVES[line]),
        "lastPreventiveExecutedAt": sv(executed_at),
        "nextSuggestedDate": sv(next_date),
        "lastSapOrderId": sv(order),
        "source": sv("sap_preventive_order"),
        "baselineOnly": bv(False),
        "note": sv(f"Ordem SAP {order} concluída em campo nas válvulas V{valves[0]}–V{valves[-1]}; próxima V{next_valve}."),
        "createdAt": preserve(cycle_doc, "createdAt", sv(timestamp)),
        "updatedAt": sv(timestamp),
        "lastRequestId": sv(request_id),
    }
    patch_doc(cycle_path, cycle_fields).raise_for_status()

    candidates = []
    for doc in list_collection_docs("sap_orders", 500):
        d = decode_fields(doc)
        doc_id = doc["name"].split("/")[-1]
        if doc_id == order_id or str(d.get("line", "")) != line or d.get("isValveMandatory") is not True:
            continue
        if str(d.get("status", "")) in ("concluida", "cancelada"):
            continue
        candidates.append((doc_id, doc, d))
    rank = {"programada": 0, "em_execucao": 0, "aguardando": 1, "recebida": 2}
    candidates.sort(key=lambda x: (rank.get(str(x[2].get("status", "")), 5), str(x[2].get("sapBaseDate") or ""), str(x[2].get("sapOrderNumber") or x[0])))

    next_order = None
    next_valves = []
    if candidates:
        next_id, next_doc, nd = candidates[0]
        next_order = str(nd.get("sapOrderNumber") or next_id)
        next_valves = make_sequence(line, next_valve, ORDER_TARGETS[line])
        nf = next_doc.get("fields", {}).copy()
        nf.update({
            "status": sv("programada"),
            "assignedValves": ints(next_valves),
            "scheduledDate": sv(next_date),
            "updatedAt": sv(timestamp),
            "lastRequestId": sv(request_id),
        })
        patch_doc(f"sap_orders/{next_id}", nf).raise_for_status()

        np = f"maintenance_plans/{next_id}"
        npr = get_doc(np)
        npdoc = npr.json() if npr.status_code == 200 else None
        if npr.status_code not in (200, 404):
            npr.raise_for_status()
        npfields = {
            "month": preserve(npdoc, "month", sv(str(nd.get("month") or next_date[:7]))),
            "line": sv(line),
            "targetCount": iv(len(next_valves)),
            "startValve": iv(next_valves[0]),
            "endValve": iv(next_valves[-1]),
            "valves": ints(next_valves),
            "completedValves": preserve(npdoc, "completedValves", ints([])),
            "linkedSapOrderIds": strings([next_order]),
            "sapOrderId": sv(next_order),
            "status": sv("planejado"),
            "plannedDate": sv(next_date),
            "sapBaseDate": preserve(npdoc, "sapBaseDate", sv(str(nd.get("sapBaseDate") or ""))),
            "source": sv("sap_preventive_order"),
            "createdAt": preserve(npdoc, "createdAt", sv(timestamp)),
            "updatedAt": sv(timestamp),
            "lastRequestId": sv(request_id),
        }
        patch_doc(np, npfields).raise_for_status()

        for other_id, other_doc, od in candidates[1:]:
            if str(od.get("status", "")) in ("programada", "em_execucao"):
                continue
            of = other_doc.get("fields", {}).copy()
            of.update({"status": sv("aguardando"), "updatedAt": sv(timestamp)})
            patch_doc(f"sap_orders/{other_id}", of).raise_for_status()

    queue_path = f"preventive_notion_sync_queue/{order_id}"
    qr = get_doc(queue_path)
    if qr.status_code == 200:
        qdoc = qr.json()
        qfields = qdoc.get("fields", {}).copy()
        qfields.update({
            "status": sv("sincronizado"),
            "notionPageId": sv(notion_page_id),
            "syncedAt": sv(timestamp),
            "updatedAt": sv(timestamp),
            "lastRequestId": sv(request_id),
        })
        patch_doc(queue_path, qfields).raise_for_status()
    elif qr.status_code != 404:
        qr.raise_for_status()

    oc = decode_fields(get_doc(order_path).json())
    cc = decode_fields(get_doc(cycle_path).json())
    if oc.get("status") != "concluida" or [int(v) for v in (oc.get("executedValves") or [])] != valves:
        raise RuntimeError("releitura não confirmou conclusão da ordem SAP")
    if int(cc.get("nextValve") or 0) != next_valve or str(cc.get("nextSuggestedDate") or "") != next_date:
        raise RuntimeError("releitura não confirmou avanço do ciclo preventivo")
    for path in history_paths:
        h = decode_fields(get_doc(path).json())
        if h.get("type") != "preventiva" or h.get("sapOrderId") != order or h.get("notionPageId") != notion_page_id:
            raise RuntimeError(f"releitura não confirmou histórico {path}")
    if next_order:
        nc = decode_fields(get_doc(f"sap_orders/{safe_id(next_order)}").json())
        if nc.get("status") != "programada" or [int(v) for v in (nc.get("assignedValves") or [])] != next_valves:
            raise RuntimeError("releitura não confirmou programação da próxima ordem")

    return {
        "status": "verified",
        "requestId": request_id,
        "requestedAt": requested_at,
        "operation": "preventive_order_complete",
        "line": line,
        "sapOrderNumber": order,
        "executedAt": executed_at,
        "completedValves": valves,
        "nextValve": next_valve,
        "nextSuggestedDate": next_date,
        "nextSapOrderNumber": next_order,
        "nextValves": next_valves,
        "notionPageId": notion_page_id,
        "notionSyncPending": False,
        "verifiedAt": now_iso(),
        "message": "Ordem preventiva concluída, histórico gravado, ciclo avançado e próxima ordem programada após releitura do Firebase."
    }


def main():
    dispatch_path = sys.argv[1] if len(sys.argv) > 1 else "ops_dispatch.json"
    status_path = sys.argv[2] if len(sys.argv) > 2 else "ops_dispatch_status.json"
    cfg = json.loads(Path(dispatch_path).read_text(encoding="utf-8"))
    if not cfg.get("enabled", False):
        print("Dispatch operacional desativado.")
        return
    base = {
        "status": "running",
        "requestId": str(cfg.get("requestId", "")),
        "requestedAt": str(cfg.get("requestedAt", "")),
        "operation": str(cfg.get("operation", "")),
        "generatedAt": now_iso(),
    }
    write_status(status_path, base)
    try:
        operation = cfg.get("operation")
        if operation == "preventive_cycle_plan":
            result = apply_preventive_cycle_plan(cfg)
        elif operation == "preventive_cycle_catchup":
            result = apply_preventive_cycle_catchup(cfg)
        elif operation == "preventive_history_months":
            result = apply_preventive_history_months(cfg)
        elif operation == "preventive_month_progress":
            result = apply_preventive_month_progress(cfg)
        elif operation == "preventive_plan_correction":
            result = apply_preventive_plan_correction(cfg)
        elif operation == "preventive_order_complete":
            result = apply_preventive_order_complete(cfg)
        elif operation == "sap_order_upsert":
            result = apply_sap_order_upsert(cfg)
        else:
            raise ValueError("operation não suportada")
        write_status(status_path, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        base.update({"status": "failed", "error": str(exc), "verifiedAt": now_iso()})
        write_status(status_path, base)
        raise


if __name__ == "__main__":
    main()
