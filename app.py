"""
Required packages:
    pip install -r requirements.txt

Run locally:
    python app.py
"""

import hmac
import json
import logging
import os
import re
from secrets import token_urlsafe
from pathlib import Path
from datetime import datetime
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
from flask import Flask, jsonify, request

from PedidoPienso.PedidoPiensoAgent import PedidoPiensoAgent
from PedidoPienso.PedidoPiensoPrompt import PedidoPiensoPrompt
from PedidoPienso.history import PedidoHistory
from PedidoPienso.state_machine import is_exit_request
from PedidoPienso.validation import ValidadorPedido
from Recordatorios.ReminderAgent import ReminderAgent
from Recordatorios.ReminderPrompt import ReminderPrompt
from Recordatorios.incidents import IncidentAgent, IncidentStore, incidents_panel
from call_LLM import call_llm_json
from watch_dashboard import conversation_reply, dashboard_response, panel_command
from config import (
    AUTO_REGISTER_ON_STARTUP,
    BRAIN_BASE_URL,
    BRAIN_TOKEN,
    DEVICE_ID,
    HTTP_TIMEOUT_SECONDS,
    LOCAL_PORT,
    PUBLIC_ENDPOINT_URL,
)


MADRID = ZoneInfo("Europe/Madrid")


app = Flask(__name__)
app.register_blueprint(incidents_panel)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("participant_agent")


def redact_callback(text):
    return re.sub(r"/brain/[A-Za-z0-9_-]{43}/agent", "/brain/[oculto]/agent", text)


class CallbackLogFilter(logging.Filter):
    def filter(self, record):
        record.msg = redact_callback(record.getMessage())
        record.args = ()
        return True


logging.getLogger("werkzeug").addFilter(CallbackLogFilter())


def brain_callback_key(create=False):
    path = Path(os.environ.get("NANOTEAM_BRAIN_CALLBACK_KEY_FILE") or
                Path(__file__).parent / ".nanoteam" / "brain-callback.key")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="ascii") as file:
                file.write(token_urlsafe(32))
        except FileExistsError:
            pass
    try:
        key = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""
    return key if re.fullmatch(r"[A-Za-z0-9_-]{43}", key) else ""


def build_brain_headers():
    return {
        "X-Brain-Participant-Token": BRAIN_TOKEN,
        "X-Brain-Register-Token": BRAIN_TOKEN,
        "X-Device-Id": DEVICE_ID,
        "Content-Type": "application/json",
    }


def brain_get(path, params=None):
    url = urljoin(BRAIN_BASE_URL.rstrip("/") + "/", path.lstrip("/"))
    response = requests.get(
        url,
        params=params or {},
        headers=build_brain_headers(),
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def brain_post(path, payload):
    url = urljoin(BRAIN_BASE_URL.rstrip("/") + "/", path.lstrip("/"))
    response = requests.post(
        url,
        json=payload,
        headers=build_brain_headers(),
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def register_agent():
    endpoint = urlsplit(PUBLIC_ENDPOINT_URL)
    key = brain_callback_key(create=True)
    if not key or endpoint.scheme not in {"http", "https"} or endpoint.path.rstrip("/") != "/agent":
        raise ValueError("Configura la URL del agente terminada en /agent antes de registrar")
    callback = urlunsplit(endpoint._replace(path=f"/brain/{key}/agent"))
    payload = {
        "device_id": DEVICE_ID,
        "endpoint_url": callback,
        "metadata": {
            "local_port": LOCAL_PORT,
        },
    }
    result = brain_post("/register_endpoint", payload)
    logger.info("URL del agente registrada en Brain")
    return json.loads(json.dumps(result).replace(key, "[oculto]"))


def get_farms(vigente_only=True):
    return brain_get(
        "/participant_api/farms",
        {
            "device_id": DEVICE_ID,
            "vigente_only": 1 if vigente_only else 0,
        },
    )


def get_farm(granja):
    return brain_get(f"/participant_api/farms/{granja}", {"device_id": DEVICE_ID})


def get_farm_lots(granja):
    return brain_get(f"/participant_api/farms/{granja}/lotes", {"device_id": DEVICE_ID})


def get_farm_silos(granja):
    return brain_get(f"/participant_api/farms/{granja}/silos", {"device_id": DEVICE_ID})


def get_farm_program(granja):
    return brain_get(f"/participant_api/farms/{granja}/programa", {"device_id": DEVICE_ID})


def get_piensos():
    return brain_get("/participant_api/piensos", {"device_id": DEVICE_ID})


def create_pedido(granja, fecha_pedido, lote_granja, lines, metadata=None, observaciones=""):
    payload = {
        "device_id": DEVICE_ID,
        "granja": granja,
        "fecha_pedido": fecha_pedido,
        "lote_granja": lote_granja,
        "lines": lines,
        "observaciones": observaciones or "",
        "metadata": metadata or {},
    }
    return brain_post("/participant_api/pedidos", payload)


def list_reminders(include_closed=False, limit=10):
    return brain_get(
        "/participant_api/reminders",
        {
            "device_id": DEVICE_ID,
            "include_closed": 1 if include_closed else 0,
            "limit": limit,
        },
    )


def create_reminder(text, scheduled_at, tone="tono1", metadata=None):
    payload = {
        "device_id": DEVICE_ID,
        "text": text,
        "scheduled_at": scheduled_at,
        "tone": tone,
        "metadata": metadata or {},
    }
    return brain_post("/participant_api/reminders", payload)


def cancel_reminder(reminder_id):
    payload = {
        "device_id": DEVICE_ID,
        "reminder_id": reminder_id,
    }
    return brain_post("/participant_api/reminders/cancel", payload)


def pedido_history_store():
    path = os.environ.get('NANOTEAM_PEDIDOS_DB') or Path(__file__).parent / '.nanoteam' / 'pedidos.sqlite3'
    return PedidoHistory(path, DEVICE_ID)


def build_pedido_pienso_brain_api():
    historial = pedido_history_store()
    return {
        "get_farms": get_farms,
        "get_farm": get_farm,
        "get_farm_lots": get_farm_lots,
        "get_farm_silos": get_farm_silos,
        "get_farm_program": get_farm_program,
        "get_piensos": get_piensos,
        "create_pedido": create_pedido,
        "record_pedido": historial.record,
        "pedido_history": historial.summary,
    }


def build_recordatorios_brain_api():
    return {
        "list_reminders": list_reminders,
        "create_reminder": create_reminder,
        "cancel_reminder": cancel_reminder,
    }


def run_llm_agent(agent, prompt_text):
    if not agent.userMessageText:
        return {
            "reply": "No he recibido texto del usuario.",
            "voice_reply": "No he recibido texto del usuario.",
            "delete_conversation": False,
            "agent_state": agent.prevState,
        }

    llm_response = {}
    if not is_exit_request(agent.userMessageText):
        current_datetime_text = datetime.now(MADRID).strftime("%Y-%m-%d %H:%M:%S")
        prompt_with_current_time = (
            f"Fecha y hora actual en Europe/Madrid: {current_datetime_text}\n\n"
            f"{prompt_text}"
        )
        llm_response = ask_brain_model(prompt_with_current_time, agent.prevState, agent.userMessageText)
    agent.set_llm_response(llm_response)
    agent.validateResponse()
    agent.processResponse()
    return agent.build_result()


def ask_brain_model(prompt, context, text):
    return call_llm_json(
        brain_base_url=BRAIN_BASE_URL,
        brain_token=BRAIN_TOKEN,
        device_id=DEVICE_ID,
        prompt_text=prompt,
        previous_state=context,
        user_text=text,
        timeout_seconds=HTTP_TIMEOUT_SECONDS,
        logger=logger,
    )


def panel_reply(command, state=None, committed=None):
    return conversation_reply(command, state, list_reminders, pedido_history_store(),
                              app.config["INCIDENT_STORE"](), committed)


def handle_pedido_pienso(payload, panel_authorized=False):
    agent = PedidoPiensoAgent(
        payload=payload,
        brain_api=build_pedido_pienso_brain_api(),
        logger=logger,
    )
    result = run_llm_agent(agent, PedidoPiensoPrompt)
    if panel_authorized and re.fullmatch(r"Pedido [1-9][0-9]* creado\.", result["reply"]):
        return panel_reply(("o", 0), committed=result)
    return result


def handle_recordatorios(payload, panel_authorized=False):
    command = panel_command(payload.get("user_text", ""))
    if command:
        if panel_authorized:
            return panel_reply(command, payload.get("previous_state"))
        message = "Para consultar el panel, conecta el reloj a través de Brain."
        return {"reply": message, "voice_reply": message, "delete_conversation": False,
                "agent_state": payload.get("previous_state") or {}}
    farms = ValidadorPedido({"get_farms": get_farms}, hoy=None)
    incident_agent = IncidentAgent(app.config["INCIDENT_STORE"](), logger, farms.resolver_granja_vigente, ask_brain_model)
    incident_result = incident_agent.handle(payload)
    if incident_result is not None:
        if panel_authorized and re.fullmatch(r"Parte [1-9][0-9]* registrado\.", incident_result["reply"]):
            return panel_reply(("i", 0), committed=incident_result)
        return incident_result
    agent = ReminderAgent(
        payload=payload,
        brain_api=build_recordatorios_brain_api(),
        logger=logger,
    )
    if agent.offer_entry_options():
        return agent.build_result()
    result = run_llm_agent(agent, ReminderPrompt)
    if panel_authorized and result["reply"] == "Recordatorio creado.":
        return panel_reply(("a", 0), committed=result)
    return result


def incident_store():
    path = os.environ.get("NANOTEAM_INCIDENCIAS_DB") or Path(__file__).parent / ".nanoteam" / "incidencias.sqlite3"
    return IncidentStore(path)


app.config["INCIDENT_STORE"] = incident_store


def handle_generic_agent(selected_agent):
    reply = (
        f"El agente {selected_agent or 'desconocido'} no esta implementado en este backend del grupo."
    )
    return {
        "reply": reply,
        "voice_reply": reply,
        "delete_conversation": True,
        "agent_state": {
            "ModelName": selected_agent or "UnknownAgent",
            "ModelParms": {},
            "Message_text": reply,
            "Message_voice": reply,
        },
    }


def handle_agent_request(payload, panel_authorized=False):
    user_text = (payload.get("user_text") or "").strip()
    selected_agent = (payload.get("selected_agent") or "").strip()
    if not user_text:
        return {"reply": "No he recibido texto del usuario."}
    if not selected_agent:
        return {"reply": "No he recibido selected_agent desde brain."}

    if selected_agent == "PedidoPienso":
        return handle_pedido_pienso(payload, panel_authorized)
    if selected_agent == "Recordatorios":
        return handle_recordatorios(payload, panel_authorized)

    return handle_generic_agent(selected_agent)


@app.route("/health", methods=["GET"])
def health():
    return jsonify(
        {
            "ok": True,
            "device_id": DEVICE_ID,
            "public_endpoint_url": PUBLIC_ENDPOINT_URL,
            "implemented_agents": ["PedidoPienso", "Recordatorios"],
        }
    ), 200


@app.get("/watch/dashboard")
def watch_dashboard():
    token_path = os.environ.get("NANOTEAM_WATCH_TOKEN_FILE") or Path(__file__).parent / ".nanoteam" / "watch-dashboard.token"
    try:
        return dashboard_response(DEVICE_ID, token_path, list_reminders, pedido_history_store(), incident_store())
    except (requests.RequestException, ValueError, KeyError, TypeError):
        logger.warning("No se pudieron obtener los datos del panel del reloj", exc_info=True)
        return jsonify(error="Datos del reloj no disponibles"), 503


@app.route("/register", methods=["POST"])
def register():
    try:
        result = register_agent()
        return jsonify(result), 200
    except Exception as error:
        logger.exception("No se pudo registrar el agente")
        return jsonify({"error": str(error)}), 500


@app.post("/agent")
@app.post("/brain/<callback_key>/agent")
def agent(callback_key=None):
    try:
        if callback_key is not None:
            key = brain_callback_key()
            if not key or not hmac.compare_digest(key.encode("ascii"), callback_key.encode("utf-8")):
                return jsonify({"reply": "Ruta no disponible."}), 404
        payload = request.get_json(silent=True)
        # Rechazar formas inválidas antes de orquestar el LLM o cualquier efecto.
        if not isinstance(payload, dict):
            return jsonify({"reply": "La petición debe ser un objeto JSON."}), 400
        if callback_key is not None and payload.get("device_id") != DEVICE_ID:
            return jsonify({"reply": "Dispositivo no autorizado para esta ruta."}), 403
        for field in ("user_text", "selected_agent"):
            if field in payload and not isinstance(payload[field], str):
                return jsonify({"reply": f"El campo {field} debe ser texto."}), 400
        logger.info("Peticion recibida en /agent | payload=%s", payload)
        result = handle_agent_request(payload, callback_key is not None)

        reply = (result.get("reply") or "").strip()
        if not reply:
            return jsonify({"reply": "El agente no devolvio respuesta valida."}), 200

        return jsonify(result), 200
    except Exception as error:
        logger.exception("Error interno del agente del participante")
        return jsonify({"reply": f"Error interno del agente: {error}"}), 500


if __name__ == "__main__":
    logger.info(
        "Iniciando agente participante | device_id=%s | port=%s | endpoint=%s",
        DEVICE_ID,
        LOCAL_PORT,
        PUBLIC_ENDPOINT_URL,
    )

    if AUTO_REGISTER_ON_STARTUP:
        try:
            register_agent()
        except Exception:
            logger.exception("Fallo el auto-registro al arrancar")

    app.run(host="0.0.0.0", port=LOCAL_PORT, debug=False, use_reloader=False)
