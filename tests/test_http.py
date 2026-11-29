"""Integración HTTP de la plantilla, con configuración y Brain simulados."""
from copy import deepcopy
from datetime import datetime
import importlib
import json
import sys
import types
from unittest.mock import Mock
from urllib.parse import quote, urlsplit

import pytest


@pytest.fixture
def backend(monkeypatch):
    """Importa Flask sin credenciales reales ni registro de dispositivos."""
    config = types.ModuleType('config')
    for key, value in {'AUTO_REGISTER_ON_STARTUP': False, 'BRAIN_BASE_URL': 'http://brain.invalid',
                       'BRAIN_TOKEN': 'test-only', 'DEVICE_ID': 'test-device',
                       'HTTP_TIMEOUT_SECONDS': 1, 'LOCAL_PORT': 5000,
                       'PUBLIC_ENDPOINT_URL': 'http://backend.invalid/agent'}.items():
        setattr(config, key, value)
    monkeypatch.setitem(sys.modules, 'config', config)
    previous = sys.modules.pop('app', None)
    module = importlib.import_module('app')
    module.app.config.update(TESTING=True)
    monkeypatch.setattr(module.requests, 'get', Mock(side_effect=AssertionError('Red no permitida')))
    monkeypatch.setattr(module.requests, 'post', Mock(side_effect=AssertionError('Red no permitida')))
    yield module, module.app.test_client()
    sys.modules.pop('app', None)
    if previous is not None:
        sys.modules['app'] = previous


def test_health_no_registra_dispositivo(backend):
    module, client = backend
    result = client.get('/health')
    assert result.status_code == 200
    assert result.json['ok'] is True
    module.requests.post.assert_not_called()


def test_peticion_sin_texto_no_llama_llm(backend, monkeypatch):
    module, client = backend
    llm = Mock(side_effect=AssertionError('No debe llamar al LLM'))
    monkeypatch.setattr(module, 'call_llm_json', llm)
    assert client.post('/agent', json={'selected_agent': 'PedidoPienso'}).status_code == 200
    llm.assert_not_called()


def test_llm_recibe_fecha_y_hora_local_de_madrid(backend, monkeypatch):
    module, client = backend
    clock = Mock()
    clock.now.return_value = datetime(2027, 1, 6, 0, 5, tzinfo=module.MADRID)
    monkeypatch.setattr(module, 'datetime', clock)
    llm = Mock(return_value={'ModelName': 'Recordatorios', 'ModelParms': {}})
    monkeypatch.setattr(module, 'call_llm_json', llm)

    result = client.post('/agent', json={'selected_agent': 'Recordatorios', 'user_text': 'Quiero una alarma'})

    assert result.status_code == 200
    clock.now.assert_called_once_with(module.MADRID)
    assert llm.call_args.kwargs['prompt_text'].startswith('Fecha y hora actual en Europe/Madrid: 2027-01-06 00:05:00')


def test_agente_desconocido_cierra_sin_efectos(backend):
    _, client = backend
    result = client.post('/agent', json={'selected_agent': 'desconocido', 'user_text': 'hola'})
    assert result.status_code == 200
    assert result.json['delete_conversation'] is True


def _pedido_api():
    api = {
        'get_farms': Mock(return_value={'farms': [{'Granja': '0009', 'Nombre': 'Los Olivos', 'Vigente': True, 'TipoGranja': 'MADRES'}]}),
        'get_farm': Mock(return_value={'farm': {'Granja': '0009', 'Nombre': 'Los Olivos', 'Vigente': True, 'TipoGranja': 'MADRES'}}),
        'get_farm_lots': Mock(return_value={'lots': [{'Granja': '0009', 'Lote': '01', 'Estado': True}]}),
        'get_farm_silos': Mock(return_value={'silos': [{'Granja': '0009', 'Silo': 1, 'Capacidad': 10000}]}),
        'get_farm_program': Mock(return_value={'program': {'program_type': 'MADRES', 'farm': {'Granja': '0009'}, 'rows': [{'Granja': '0009', 'Silo': 1, 'Pienso': 'M-01', 'Descripcion': 'Madres'}]}}),
        'get_piensos': Mock(return_value={'piensos': [{'Pienso': 'M-01', 'Descripcion': 'Madres', 'Principal': True, 'Medicado': False, 'Etapa': None}]}),
        'create_pedido': Mock(return_value={'pedido': {'pedido_id': 71}}),
    }

    for helper, key in [('get_farms', 'farms'), ('get_farm_lots', 'lots'), ('get_farm_silos', 'silos'), ('get_piensos', 'piensos')]:
        api[helper].return_value['count'] = len(api[helper].return_value[key])
    return api


def test_pedido_completo_por_http_exige_confirmacion_vigente(backend, monkeypatch):
    module, client = backend
    api = _pedido_api()
    monkeypatch.setattr(module, 'build_pedido_pienso_brain_api', lambda: api)
    proposal = {'ModelName': 'PedidoPienso', 'ModelParms': {'Estado': 'PP_CREATE', 'Validado': 'Si', 'Pedido': [{
        'Granja': '0009', 'FechaPedido': '20990115', 'LoteGranja': '01',
        'Lineas': [{'Pienso': 'M-01', 'LineasPienso': [{'Silo': '1', 'Kilos': 6000}]}], 'Observaciones': 'Puerta norte'}]}}
    monkeypatch.setattr(module, 'call_llm_json', lambda **_: deepcopy(proposal))
    first = client.post('/agent', json={'selected_agent': 'PedidoPienso', 'user_text': 'Quiero 6000 kilos'})
    assert first.status_code == 200
    assert first.json['agent_state']['ModelParms']['Estado'] == 'PP_CONFIRM'
    api['create_pedido'].assert_not_called()
    second = client.post('/agent', json={'selected_agent': 'PedidoPienso', 'user_text': 'sí', 'previous_state': first.json['agent_state']})
    assert second.status_code == 200
    api['create_pedido'].assert_called_once()
    assert second.json['delete_conversation'] is True
    sent = api['create_pedido'].call_args.kwargs
    assert sent['granja'] == '0009'
    assert sent['observaciones'] == 'Puerta norte'
    assert sent['lines'] == [{'pienso': 'M-01', 'kilos': 6000, 'silo': '1'}]


def test_alarma_sin_texto_por_http(backend, monkeypatch):
    module, client = backend
    create = Mock(return_value={'reminder': {'reminder_id': 'R-1'}})
    monkeypatch.setattr(module, 'build_recordatorios_brain_api', lambda: {'create_reminder': create})
    proposal = {'ModelName': 'Recordatorios', 'ModelParms': {'Estado': 'REM_CREATE', 'Validado': 'Si', 'Reminder': {
        'ReminderId': '', 'Texto': '', 'Fecha': '15-01-2099', 'Hora': '10:00', 'Tono': 'tono3'}}}
    monkeypatch.setattr(module, 'call_llm_json', lambda **_: deepcopy(proposal))
    first = client.post('/agent', json={'selected_agent': 'Recordatorios', 'user_text': 'Quiero una alarma'})
    assert first.status_code == 200
    assert first.json['agent_state']['ModelParms']['Estado'] == 'REM_CONFIRM'
    create.assert_not_called()
    second = client.post('/agent', json={'selected_agent': 'Recordatorios', 'user_text': 'confirmo', 'previous_state': first.json['agent_state']})
    assert second.status_code == 200
    create.assert_called_once()
    assert create.call_args.kwargs['text'] == ''
    assert create.call_args.kwargs['tone'] == 'tono3'
    assert second.json['delete_conversation'] is True


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_salida_por_http_no_necesita_datos_completos(backend, monkeypatch, name):
    module, client = backend
    llm = Mock(side_effect=AssertionError('Salir no necesita llamar al LLM'))
    monkeypatch.setattr(module, 'call_llm_json', llm)
    result = client.post('/agent', json={'selected_agent': name, 'user_text': 'salir'})
    assert result.status_code == 200
    assert result.json['delete_conversation'] is True
    module.requests.post.assert_not_called()
    llm.assert_not_called()


@pytest.mark.parametrize('payload', [[], ['texto'], 42, 'texto', {'user_text': {}}, {'user_text': 'hola', 'selected_agent': []}])
def test_payload_http_invalido_se_rechaza_sin_llm(backend, monkeypatch, payload):
    module, client = backend
    llm = Mock(side_effect=AssertionError('No debe llamar al LLM'))
    monkeypatch.setattr(module, 'call_llm_json', llm)
    result = client.post('/agent', json=payload)
    assert result.status_code == 400
    llm.assert_not_called()


def test_parte_por_voz_confirma_una_vez_y_se_resuelve_en_el_panel(backend, monkeypatch, tmp_path):
    module, client = backend
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "partes.sqlite3"))
    monkeypatch.setattr(module, "get_farms", _pedido_api()["get_farms"])
    llm = Mock(side_effect=AssertionError("El parte guiado no llama al LLM"))
    monkeypatch.setattr(module, "call_llm_json", llm)

    def turn(text, previous=None):
        response = client.post("/agent", json={
            "selected_agent": "Recordatorios", "user_text": text, "previous_state": previous,
        })
        assert response.status_code == 200
        return response.json

    entry = turn("Quiero anotar un recordatorio.")
    assert "fecha y la hora" in entry["reply"]
    assert "anota una incidencia" in entry["reply"]
    assert entry["agent_state"]["ModelName"] == "Recordatorios"
    start = turn("Anoto una incidencia.", entry["agent_state"])
    assert start["agent_state"]["ModelName"] == "Recordatorios"
    assert start["agent_state"]["ModelParms"]["AgenteInterno"] == "Incidencias"
    place = turn("Granja 9, nave 2", start["agent_state"])
    summary = turn("El bebedero pierde agua", place["agent_state"])
    assert "Granja 9, nave 2" in summary["voice_reply"]
    assert client.get("/incidencias/datos").json["incidents"] == []
    closed = turn("salir", summary["agent_state"])
    assert closed["delete_conversation"] is True
    assert client.get("/incidencias/datos").json["incidents"] == []

    start = turn("anota una incidencia")
    place = turn("Granja 9, nave 2", start["agent_state"])
    summary = turn("El bebedero pierde agua", place["agent_state"])
    corrected = turn("corregir", summary["agent_state"])
    assert "dónde" in corrected["reply"].lower()
    assert client.get("/incidencias/datos").json["incidents"] == []

    place = turn("Granja 9, nave 3", corrected["agent_state"])
    summary = turn("El bebedero pierde agua", place["agent_state"])
    ambiguous = turn("sí, pero espera", summary["agent_state"])
    assert ambiguous["delete_conversation"] is False
    assert client.get("/incidencias/datos").json["incidents"] == []
    result = turn("confirmo", ambiguous["agent_state"])
    assert result["delete_conversation"] is True
    assert result["agent_state"]["ModelParms"] == {}
    assert turn("confirmo", ambiguous["agent_state"]) == result

    page = client.get("/incidencias")
    assert page.status_code == 200
    assert b"Registro de partes" in page.data
    parts = client.get("/incidencias/datos").json["incidents"]
    assert len(parts) == 1
    assert parts[0]["location"] == "Granja 9, nave 3"
    assert parts[0]["resolved_at"] is None
    url = f"/incidencias/{parts[0]['id']}/resolver"
    assert client.post(url, json={}).status_code == 200
    resolved = client.get("/incidencias/datos").json["incidents"][0]
    assert resolved["resolved_at"]
    assert client.post(url, json={}).status_code == 200
    assert client.get("/incidencias/datos").json["incidents"][0] == resolved
    llm.assert_not_called()


def test_incidencias_aclara_la_intencion_y_respeta_el_turno_pendiente(backend, monkeypatch, tmp_path):
    module, client = backend
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "partes.sqlite3"))
    llm = Mock(return_value={"intent": "unknown"})
    monkeypatch.setattr(module, "call_llm_json", llm)
    farms = Mock(return_value={"count": 1, "farms": [
        {"Granja": "0009", "Nombre": "Granja Los Olivos", "Vigente": True},
    ]})
    monkeypatch.setattr(module, "get_farms", farms)
    state = None

    def say(text):
        nonlocal state
        result = client.post("/agent", json={
            "selected_agent": "Recordatorios", "user_text": text, "previous_state": state,
        })
        assert result.status_code == 200
        state = result.json["agent_state"]
        return result.json["voice_reply"]

    say("Quiero anotar un recordatorio")
    assert "¿Quieres registrar ese problema" in say("Tengo un problema con el bebedero.")
    assert "¿Quieres registrar ese problema" in say("No estoy seguro.")
    assert "¿Dónde" in say("Sí.")
    assert "¿Dónde" in say("El bebedero pierde agua.")
    assert "¿Dónde" in say("El comedero está atascado.")
    assert "¿Dónde" in say("Granja que no existe, nave 2.")
    assert "location" not in state["ModelParms"]["Incidencia"]
    assert "¿Dónde" in say("Nave 2.")
    assert "¿Dónde" in say("¿Qué datos necesitas?")
    farms.side_effect = OSError("Catálogo temporalmente inaccesible")
    assert "No he podido consultar el catálogo" in say("En Los Olivos, nave 2.")
    assert "location" not in state["ModelParms"]["Incidencia"]
    farms.side_effect = None
    assert "¿Qué ha pasado?" in say("En Los Olivos, nave 2.")
    assert "¿Qué ha pasado?" in say("Hay un problema con el bebedero.")
    assert "¿Qué ha pasado?" in say("Repite la pregunta.")
    assert "¿Guardo el parte?" in say("La manguera del bebedero gotea.")
    assert "¿Guardo el parte?" in say("Sí, pero espera.")
    assert "¿Dónde" in say("Cambia la ubicación.")
    assert "manguera del bebedero gotea" in say("Granja Los Olivos, nave 4.")
    assert client.get("/incidencias/datos").json["incidents"] == []
    assert "Parte 1 registrado" in say("Sí, guárdalo.")
    parts = client.get("/incidencias/datos").json["incidents"]
    assert [part["location"] for part in parts] == ["Granja Los Olivos, nave 4."]
    assert [call.kwargs["previous_state"]["stage"] for call in llm.call_args_list] == ["location"]
    farms.assert_called_with(vigente_only=True)


@pytest.mark.parametrize("text", [
    "¿Puedes apuntar una avería?",
    "Me gustaría dejar un parte.",
    "Necesito reportar un problema.",
])
def test_incidencias_reconoce_peticiones_equivalentes(backend, text):
    _, client = backend
    result = client.post("/agent", json={"selected_agent": "Recordatorios", "user_text": text})
    assert result.status_code == 200
    assert "¿Dónde" in result.json["voice_reply"]


@pytest.mark.parametrize("text, expected", [
    ("Sí, puedes registrar el parte.", True),
    ("Registra el parte.", True),
    ("Adelante, guárdalo en el panel.", True),
    ("Te doy permiso para que lo guardes.", True),
    ("Vale, anótalo en la web.", True),
    ("Sí, está bien.", True),
    ("No lo guardes todavía.", False),
    ("Sí, guárdalo si la nave es la dos.", False),
    ("¿Puedes registrar el parte?", False),
    ("Sí, pero cambia la ubicación.", False),
    ("Todo correcto.", False),
    ("Creo que puedes guardarlo.", False),
])
def test_incidencias_guardado_requiere_permiso_claro(backend, monkeypatch, tmp_path, text, expected):
    module, client = backend
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "partes.sqlite3"))
    monkeypatch.setattr(module, "get_farms", _pedido_api()["get_farms"])
    previous = None
    for utterance in ("Anota una incidencia", "Granja 9", "La puerta se atasca", text):
        response = client.post("/agent", json={
            "selected_agent": "Recordatorios", "user_text": utterance, "previous_state": previous,
        })
        assert response.status_code == 200
        previous = response.json["agent_state"]
    assert response.json["delete_conversation"] is expected
    parts = client.get("/incidencias/datos").json["incidents"]
    assert len(parts) == int(expected)
    if not expected:
        assert "¿Guardo el parte?" in response.json["voice_reply"]


def test_incidencias_interpreta_respuestas_naturales_con_brain(backend, monkeypatch, tmp_path):
    module, client = backend
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "partes.sqlite3"))
    monkeypatch.setattr(module, "get_farms", _pedido_api()["get_farms"])
    llm = Mock(side_effect=[
        {"intent": "open"},
        {"intent": "location", "farm": "Granja inventada"},
        {"intent": "location", "farm": "Los Olivos", "place": "al fondo del pasillo"},
        {"intent": "description", "description": "El motor se queda encendido todo el rato"},
        {"intent": "confirm", "evidence": "tienes luz verde"},
        {"intent": "confirm", "evidence": "Por mi parte tienes luz verde para darlo de alta."},
    ])
    monkeypatch.setattr(module, "call_llm_json", llm)
    previous = None

    def say(text):
        nonlocal previous
        result = client.post("/agent", json={
            "selected_agent": "Recordatorios", "user_text": text, "previous_state": previous,
        })
        assert result.status_code == 200
        previous = result.json["agent_state"]
        return result.json["voice_reply"]

    say("Quiero anotar un recordatorio")
    assert "¿Dónde" in say("Quiero dejar constancia de este fallo para el equipo.")
    assert "¿Dónde" in say("Se estropeó al encenderlo.")
    assert "¿Qué ha pasado?" in say("La granja se llama Los Olivos, al fondo del pasillo.")
    summary = say("El motor se queda encendido todo el rato.")
    assert "El motor se queda encendido todo el rato" in summary
    assert "Los Olivos, al fondo del pasillo" in summary
    assert "¿Guardo el parte?" in say("No tienes luz verde todavía.")
    assert "¿Guardo el parte?" in say("Tienes luz verde en algún momento.")
    assert client.get("/incidencias/datos").json["incidents"] == []
    assert say("Por mi parte tienes luz verde para darlo de alta.") == "Parte 1 registrado."
    assert [call.kwargs["previous_state"]["stage"] for call in llm.call_args_list] == [
        "entry", "location", "location", "description", "confirmation", "confirmation",
    ]


@pytest.mark.parametrize("options", [
    {"base_url": "https://public.example"},
    {"headers": {"X-Forwarded-For": "203.0.113.10"}},
    {"environ_overrides": {"REMOTE_ADDR": "203.0.113.10"}},
])
def test_panel_no_se_sirve_desde_el_tunel(backend, options):
    _, client = backend
    assert client.get("/incidencias", **options).status_code == 404
    assert client.get("/incidencias/datos", **options).status_code == 404
    assert client.post("/incidencias/1/resolver", json={}, **options).status_code == 404


def test_panel_del_reloj_muestra_datos_y_detalles_por_pagina(backend, monkeypatch, tmp_path):
    module, client = backend
    token = "a" * 64
    token_path = tmp_path / "watch.token"
    token_path.write_text(token, encoding="ascii")
    monkeypatch.setenv("NANOTEAM_WATCH_TOKEN_FILE", str(token_path))
    monkeypatch.setenv("NANOTEAM_PEDIDOS_DB", str(tmp_path / "orders.sqlite3"))
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "parts.sqlite3"))
    headers = {"X-Watch-Token": token, "X-Device-Id": "test-device"}
    records = [
        {"status": "pending", "scheduled_at": "2099-01-05T10:30:00+01:00", "text": "Revisar silo"},
        {"status": "pending", "scheduled_at": "2099-01-04T09:00:00+01:00", "text": "Cerrar almacén"},
        {"status": "dismissed", "scheduled_at": "2000-01-01T10:00:00+01:00", "text": "Aviso anterior"},
    ]
    reminders = Mock(side_effect=lambda include_closed, limit: {
        "reminders": records if include_closed else records[:2],
    })
    monkeypatch.setattr(module, "list_reminders", reminders)
    module.pedido_history_store().record(31, "0009", "20990108", [{"pienso": "M-01", "kilos": 5000, "silo": "2"}])
    incidents = module.incident_store()
    incidents.create("pending", "Granja 0009", "Se ha soltado una tubería")
    closed_id = incidents.create("closed", "Granja 0010", "Puerta atascada")
    incidents.resolve(closed_id)

    assert client.get("/watch/dashboard").status_code == 404
    assert client.get("/watch/dashboard", headers={**headers, "X-Device-Id": "otro"}).status_code == 404
    assert client.get("/watch/dashboard", base_url="https://public.example", headers=headers).status_code == 404
    reminders.assert_not_called()

    def data(view, index=0):
        reply = client.get(f"/watch/dashboard?view={view}&index={index}", headers=headers)
        assert reply.status_code == 200
        assert reply.headers["Cache-Control"] == "no-store"
        return reply.json

    assert [row["detail"] for row in data("home")["items"]] == ["Cerrar almacén", "Revisar silo"]
    assert data("alerts", 2)["items"][0]["detail"] == "Aviso anterior"
    assert data("statistics") == {"orders": 1, "pending": 1, "resolved": 1}
    order = data("orders")["items"][0]
    assert "5000 kg" in order["detail"] and "Silo 2" in order["detail"]
    assert data("pending")["items"][0]["status"] == "Pendiente"
    assert data("resolved")["items"][0]["detail"].startswith("Puerta atascada\nCierre: ")
    assert data("incidents", 9)["index"] == 1
    assert client.post("/watch/dashboard", headers=headers).status_code == 405


@pytest.fixture
def callback_de_brain(backend, monkeypatch, tmp_path):
    module, client = backend
    monkeypatch.setenv("NANOTEAM_BRAIN_CALLBACK_KEY_FILE", str(tmp_path / "callback.key"))
    monkeypatch.setenv("NANOTEAM_PEDIDOS_DB", str(tmp_path / "pedidos.sqlite3"))
    monkeypatch.setenv("NANOTEAM_INCIDENCIAS_DB", str(tmp_path / "incidencias.sqlite3"))
    register = Mock(side_effect=lambda _, body: {"registered": body["endpoint_url"]})
    monkeypatch.setattr(module, "brain_post", register)
    result = client.post("/register")
    assert result.status_code == 200
    url = register.call_args.args[1]["endpoint_url"]
    path = urlsplit(url).path
    assert path.startswith("/brain/") and path.endswith("/agent")
    assert url not in result.get_data(as_text=True)
    assert url not in client.get("/health").get_data(as_text=True)
    return path


def _panel_packet(response):
    assert response.status_code == 200
    reply = response.json["reply"]
    message, payload = reply.split("\n[[NTD1]]", 1)
    assert len(quote(reply, safe="")) <= 3600
    return message, json.loads(payload)


def test_panel_desde_brain_solo_para_el_dispositivo_registrado(backend, callback_de_brain, monkeypatch):
    module, client = backend
    reminders = Mock(return_value={"reminders": [
        {"reminder_id": "late", "text": "Revisar ventilación", "scheduled_at": "2099-01-05T08:30:00+01:00", "status": "scheduled"},
        {"reminder_id": "past", "text": "Cerrar la puerta", "scheduled_at": "2000-01-05T08:30:00+01:00", "status": "dismissed"},
        {"reminder_id": "soon", "text": "Revisar silo", "scheduled_at": "2099-01-04T09:00:00+01:00", "status": "pending"},
    ]})
    monkeypatch.setattr(module, "list_reminders", reminders)
    module.pedido_history_store().record(51, "0009", "20990108", [{"pienso": "A", "kilos": 3000, "silo": 2}])
    shared_path = module.pedido_history_store().path
    module.PedidoHistory(shared_path, "another-device").record(99, "0010", "20990108", [])
    incidents = module.incident_store()
    incidents.create("new", "Granja 0009", "Pierde agua la tubería principal")
    closed = incidents.create("old", "Granja 0009", "Puerta atascada")
    incidents.resolve(closed)
    draft = {"ModelName": "Recordatorios", "ModelParms": {"Estado": "REM_CONFIRM"}}
    payload = {"device_id": "test-device", "selected_agent": "Recordatorios",
               "user_text": "¿Puedes actualizar el panel, por favor?", "previous_state": draft}

    assert "[[NTD1]]" not in client.post("/agent", json=payload).json["reply"]
    assert client.post("/brain/incorrecto/agent", json=payload).status_code == 404
    assert client.post(callback_de_brain, json={**payload, "device_id": "otro"}).status_code == 403
    reminders.assert_not_called()

    result = client.post(callback_de_brain, json=payload)
    text, data = _panel_packet(result)
    assert text == result.json["voice_reply"] == "Panel actualizado."
    assert not result.json["delete_conversation"] and result.json["agent_state"] == draft
    windows = {key: (total, rows) for key, total, _, rows, _ in data["s"]}
    assert [row[0] for row in windows["h"][1]] == ["soon", "late"]
    assert [row[0] for row in windows["a"][1]] == ["soon", "late", "past"]
    assert [row[0] for row in windows["u"][1]] == ["soon", "late"]
    assert [row[0] for row in windows["c"][1]] == ["past"]
    assert windows["o"][0] == windows["p"][0] == windows["r"][0] == 1
    assert "Silo 2" in windows["o"][1][0][2]
    assert windows["p"][1][0][2] == "Pierde agua la tubería principal"
    assert "Cierre:" in windows["r"][1][0][2]
    reminders.assert_called_once_with(include_closed=True, limit=100)

    for user_text, identifier in (("Lee el aviso uno del historial", "past"),
                                  ("Lee el aviso dos de los próximos", "late")):
        result = client.post(callback_de_brain, json={**payload, "user_text": user_text})
        _, packet = _panel_packet(result)
        assert packet["v"] == identifier


def test_paginacion_del_panel_y_lectura_sin_llm(backend, callback_de_brain, monkeypatch):
    module, client = backend
    store = module.incident_store()
    for i in range(14):
        store.create(str(i), "Granja 0009", f"Pérdida {i}. " + "Revisar conducción. " * 21)
    monkeypatch.setattr(module, "list_reminders", lambda **_: {"reminders": [{
        "reminder_id": "R-12", "text": "Revisar el depósito número 3", "status": "pending",
        "scheduled_at": "2099-01-04T16:30:00+01:00",
    }]})
    llm = Mock(side_effect=AssertionError("Una consulta explícita no pasa por el LLM"))
    monkeypatch.setattr(module, "call_llm_json", llm)
    conversation = {"device_id": "test-device", "selected_agent": "Recordatorios"}
    page = client.post(callback_de_brain, json={**conversation, "user_text": "Actualiza incidencias desde el siete"})
    _, data = _panel_packet(page)
    key, total, start, rows, limited = data["s"][0]
    assert (key, total, start, limited) == ("i", 14, 6, False)
    assert 0 < len(rows) < total - start
    assert rows[0][1].startswith("Parte 8") and rows[0][2].startswith("Pérdida 7.")
    read = client.post(callback_de_brain, json={**conversation, "user_text": "Lee en voz alta el aviso número uno"})
    text, data = _panel_packet(read)
    assert text == "Aviso 1" and data["v"] == "R-12"
    assert read.json["voice_reply"] == "Revisar el depósito número 3"
    llm.assert_not_called()


def test_recordatorio_confirmado_actualiza_avisos_y_entrega_lectura(backend, callback_de_brain, monkeypatch):
    module, client = backend
    text = "Comprobar el indicador de presión en la nave"
    receipt = {"reminder_id": "saved-reminder", "text": text, "status": "pending",
               "scheduled_at": "2099-01-15T10:00:00+01:00"}
    create = Mock(return_value={"reminder": receipt})
    monkeypatch.setattr(module, "build_recordatorios_brain_api", lambda: {"create_reminder": create})
    monkeypatch.setattr(module, "list_reminders", lambda **_: {"reminders": [receipt]})
    proposal = {"ModelName": "Recordatorios", "ModelParms": {"Estado": "REM_CREATE", "Validado": "Si",
                "Reminder": {"ReminderId": "", "Texto": text, "Fecha": "15-01-2099", "Hora": "10:00", "Tono": "tono1"}}}
    monkeypatch.setattr(module, "call_llm_json", lambda **_: deepcopy(proposal))
    conversation = {"device_id": "test-device", "selected_agent": "Recordatorios"}

    pending = client.post(callback_de_brain, json={**conversation,
                          "user_text": "El 15 de enero de 2099 a las diez, recuérdame comprobar la presión de la nave"})
    create.assert_not_called()
    confirmed = client.post(callback_de_brain, json={**conversation, "user_text": "confirmo",
                            "previous_state": pending.json["agent_state"]})
    create.assert_called_once()
    message, data = _panel_packet(confirmed)
    assert message == "Recordatorio creado." and data["v"] == "saved-reminder"
    assert confirmed.json["voice_reply"] == text and confirmed.json["delete_conversation"]
    assert data["s"][0][3][0][2] == text
