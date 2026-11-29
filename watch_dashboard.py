"""Read-only data for the dashboard on the provisioned watch."""

import hmac
import json
import re
import sqlite3
import unicodedata
from ipaddress import ip_address
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from flask import abort, jsonify, request
from requests import RequestException


MADRID = ZoneInfo("Europe/Madrid")
REMINDER_LIMIT = 100
VIEWS = {"home", "statistics", "alerts", "incidents", "pending", "resolved", "orders"}
REMINDER_STATES = {
    "pending": "Pendiente",
    "scheduled": "Pendiente",
    "active": "Pendiente",
    "shown": "Mostrado",
    "dismissed": "Cerrado",
    "closed": "Cerrado",
    "canceled": "Cancelado",
    "cancelled": "Cancelado",
}
INACTIVE_REMINDERS = {"Cerrado", "Cancelado", "Mostrado"}
REPLY_MARKER = "\n[[NTD1]]"
ENCODED_REPLY_LIMIT = 3600
WINDOW_SIZE = 24
SECTIONS = {"avisos": "a", "recordatorios": "a", "avisos proximos": "u", "historial de avisos": "c",
            "pedidos": "o", "pedidos enviados": "o", "incidencias": "i",
            "incidencias pendientes": "p", "incidencias resueltas": "r"}
NUMBERS = "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve veinte".split()


def _madrid_time(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(MADRID) if timestamp.tzinfo else timestamp.replace(tzinfo=MADRID)


def _date(value):
    timestamp = _madrid_time(value)
    return timestamp.strftime("%d/%m/%Y %H:%M") if timestamp else ""


def _delivery(value):
    timestamp = _madrid_time(value)
    return timestamp.strftime("%d/%m/%Y") if timestamp else value


def _item(title, detail="", date="", status=""):
    return {"title": str(title)[:100], "detail": str(detail)[:480], "date": date, "status": str(status)[:40]}


def _page(items, index):
    index = min(index, max(0, len(items) - 1))
    return {"total": len(items), "index": index, "items": items[index:index + 1]}


def _reminders(load, upcoming):
    rows = load(include_closed=not upcoming, limit=REMINDER_LIMIT)["reminders"]
    if not isinstance(rows, list):
        raise ValueError("Brain no devolvió una lista de avisos")
    now = datetime.now(MADRID)
    dated = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Brain devolvió un aviso sin formato de objeto")
        timestamp = _madrid_time(row.get("scheduled_at"))
        status = row.get("status") or ""
        label = REMINDER_STATES.get(status, status)
        future = bool(timestamp and timestamp >= now and label not in INACTIVE_REMINDERS)
        if upcoming and not future:
            continue
        item = _item("Recordatorio" if row.get("text") else "Alarma",
                     row.get("text") or "", _date(row.get("scheduled_at")), label)
        item.update(id=str(row.get("reminder_id") or "")[:128],
                    due=int(timestamp.timestamp()) if future else 0,
                    spoken=str(row.get("text") or ""))
        dated.append((future, timestamp or datetime.min.replace(tzinfo=MADRID), item))
    next_up = sorted((entry for entry in dated if entry[0]), key=lambda entry: entry[1])
    history = sorted((entry for entry in dated if not entry[0]), key=lambda entry: entry[1], reverse=True)
    return [item for _, _, item in next_up + history], len(rows) >= REMINDER_LIMIT


def _order(order):
    lines = order["lines"]
    kilos = sum((Decimal(str(line["kilos"])) for line in lines), Decimal(0))
    breakdown = "\n".join(f"{line['pienso']} · {line['kilos']} kg · Silo {line['silo']}" for line in lines)
    return _item(f"Pedido {order['id']}", f"Granja {order['farm']} · {format(kilos, 'f')} kg\n{breakdown}",
                 f"Entrega {_delivery(order['delivery'])}", "Enviado")


def _incident(row):
    closed = row["resolved_at"]
    detail = row["description"] + (f"\nCierre: {_date(closed)}" if closed else "")
    return _item(f"Parte {row['id']} · {row['location']}", detail, _date(row["created_at"]),
                 "Resuelta" if closed else "Pendiente")


def _number(value):
    if value.isdecimal() and len(value) <= 5:
        return int(value)
    if value in NUMBERS:
        return NUMBERS.index(value)
    tens = {"veinte": 20, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60,
            "setenta": 70, "ochenta": 80, "noventa": 90}
    if value.startswith("veinti") and value[6:] in NUMBERS[1:10]:
        return 20 + NUMBERS.index(value[6:])
    ten, _, unit = value.partition(" y ")
    if ten in tens and (not unit or unit in NUMBERS[1:10]):
        return tens[ten] + (NUMBERS.index(unit) if unit else 0)
    return None


def panel_command(text):
    normalized = "".join(char for char in unicodedata.normalize("NFD", text.casefold())
                         if not unicodedata.combining(char))
    words = " ".join(re.findall(r"[a-z0-9]+", normalized))
    words = words.removeprefix("puedes ").removeprefix("por favor ").removesuffix(" por favor")
    read = re.fullmatch(r"(?:lee|leer) (?:en voz alta )?(?:el )?aviso (?:numero )?(.+?)"
                        r"(?: (de los proximos|del historial))?", words)
    if read:
        number = _number(read[1])
        kind = {"de los proximos": "read-u", "del historial": "read-c"}.get(read[2], "read")
        return (kind, number - 1) if number else None
    update = re.fullmatch(r"(?:actualiza|actualizar|sincroniza|sincronizar) (?:el |los |las )?"
                          r"(panel|avisos(?: proximos)?|historial de avisos|recordatorios|pedidos(?: enviados)?|"
                          r"incidencias(?: pendientes| resueltas)?)"
                          r"(?: del panel)?(?: desde (?:el |la )?(?:numero )?(.+))?", words)
    if update:
        number = _number(update[2]) if update[2] else 1
        if number and (update[1] != "panel" or number == 1):
            return (SECTIONS.get(update[1], "all"), number - 1)
    return None


def _reply(text, data):
    return text + REPLY_MARKER + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _fits(text, data):
    return len(quote(_reply(text, data), safe="")) <= ENCODED_REPLY_LIMIT


def _row(item):
    return [item["id"] if "id" in item else "", item["title"], item["detail"],
            item["date"], item["status"], item.get("due", 0)]


def _window(key, total, index, items, limited=False):
    return [key, total, index, [_row(item) for item in items], limited]


def _list_window(key, index, items, limited=False):
    index = min(index, max(0, len(items) - 1))
    return _window(key, len(items), index, items[index:index + WINDOW_SIZE], limited)


def _packet(text, windows, speech_id=None):
    data = {"s": [[key, total, index, [], limited] for key, total, index, _, limited in windows]}
    if speech_id:
        data["v"] = speech_id
    for row in range(WINDOW_SIZE):
        for target, (_, _, _, items, _) in zip(data["s"], windows):
            if row >= len(items) or len(target[3]) != row:
                continue
            target[3].append(items[row])
            if not _fits(text, data):
                target[3].pop()
                if row == 0:
                    first = items[0].copy()
                    first[2] = first[2][:60] + "…" if len(first[2]) > 60 else first[2]
                    target[3].append(first)
                    if not _fits(text, data):
                        target[3].pop()
    return _reply(text, data)


def conversation_reply(command, previous_state, load_reminders, orders, incidents, committed=None):
    kind, index = command
    previous_state = previous_state if isinstance(previous_state, dict) else {}
    windows = []
    failures = []
    voice = None
    reading = kind.startswith("read")
    if kind in {"all", "a", "u", "c"} or reading:
        try:
            reminders, limited = _reminders(load_reminders, upcoming=False)
        except (RequestException, TypeError, ValueError, KeyError):
            failures.append("avisos")
        else:
            upcoming = [item for item in reminders if item["due"]]
            history = [item for item in reminders if not item["due"]]
            windows.append(_window("h", len(upcoming), 0, upcoming[:2], limited))
            groups = {"a": reminders, "u": upcoming, "c": history}
            if reading:
                selected = groups[{"read": "a", "read-u": "u", "read-c": "c"}[kind]]
                if index < len(selected):
                    alert = selected[index]
                    voice = alert["spoken"] or "Este aviso es una alarma sin descripción."
                    speech = alert["id"] if alert["spoken"] else ""
                    return {"reply": _packet(f"Aviso {index + 1}", windows, speech),
                            "voice_reply": voice, "delete_conversation": False, "agent_state": previous_state}
                voice = "Ese número de aviso no está disponible."
            else:
                for key in (groups if kind in {"all", "a"} else (kind,)):
                    windows.append(_list_window(key, index if key == kind else 0, groups[key], limited))
    if kind in {"all", "o"}:
        try:
            total, start, records = orders.window(index, WINDOW_SIZE)
            windows.append(_window("o", total, start, [_order(order) for order in records]))
        except (OSError, sqlite3.Error, InvalidOperation, TypeError, ValueError, KeyError):
            failures.append("pedidos")
    if kind in {"all", "i", "p", "r"}:
        try:
            records = incidents.list()
            pending = [_incident(record) for record in records if not record["resolved_at"]]
            resolved = [_incident(record) for record in records if record["resolved_at"]]
            groups = {"i": [_incident(record) for record in records], "p": pending, "r": resolved}
            for key in (groups if kind == "all" or (kind == "i" and index == 0) else (kind,)):
                windows.append(_list_window(key, index, groups[key]))
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError):
            failures.append("incidencias")

    if committed is not None:
        spoken = committed["voice_reply"]
        identifier = None
        if kind == "a":
            reminder = committed["agent_state"]["ModelParms"]["Reminder"]
            if reminder["Texto"] and 0 < len(reminder["ReminderId"]) <= 128:
                spoken, identifier = reminder["Texto"], reminder["ReminderId"]
        return {**committed, "reply": _packet(committed["reply"], windows, identifier), "voice_reply": spoken}

    if reading:
        text = voice or "No he podido consultar los avisos."
        reply = text
    elif failures:
        prefix = "He actualizado los datos disponibles. " if windows else ""
        text = prefix + "No he podido consultar " + ", ".join(failures) + "."
        reply = _packet(text, windows) if windows else text
    else:
        text = "Panel actualizado."
        reply = _packet(text, windows)
    return {"reply": reply, "voice_reply": text, "delete_conversation": False, "agent_state": previous_state}


def dashboard_response(device, token_path, load_reminders, orders, incidents):
    try:
        host = urlsplit(f"//{request.host}").hostname
        local = host in {"localhost", "127.0.0.1", "::1"} and ip_address(request.remote_addr).is_loopback
    except ValueError:
        local = False
    if not local or request.headers.get("X-Forwarded-For"):
        abort(404)
    try:
        token = Path(token_path).read_bytes().strip()
    except OSError:
        abort(404)
    if (len(token) < 32 or request.headers.get("X-Device-Id") != device
            or not hmac.compare_digest(token, request.headers.get("X-Watch-Token", "").encode("utf-8"))):
        abort(404)

    view = request.args.get("view", "home")
    index_text = request.args.get("index", "0")
    if view not in VIEWS or not index_text.isascii() or not index_text.isdecimal() or len(index_text) > 8:
        abort(400)
    index = int(index_text)

    if view in {"home", "alerts"}:
        reminders, limited = _reminders(load_reminders, upcoming=view == "home")
        for row in reminders:
            row.pop("spoken", None)
        data = {"total": len(reminders), "index": 0, "items": reminders[:2]} if view == "home" else _page(reminders, index)
        data["limited"] = limited
    elif view == "orders":
        total, index, order = orders.page(index)
        items = [_order(order)] if order is not None else []
        data = {"total": total, "index": index, "items": items}
    else:
        records = incidents.list()
        pending = [record for record in records if not record["resolved_at"]]
        resolved = [record for record in records if record["resolved_at"]]
        if view == "statistics":
            data = {"orders": orders.count(), "pending": len(pending), "resolved": len(resolved)}
        else:
            selected = {"incidents": records, "pending": pending, "resolved": resolved}[view]
            data = _page([_incident(row) for row in selected], index)

    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store"
    return response
