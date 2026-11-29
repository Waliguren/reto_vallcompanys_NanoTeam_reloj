from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from Recordatorios.ReminderAgent import ReminderAgent


MADRID = ZoneInfo("Europe/Madrid")
AHORA = datetime(2027, 1, 5, 12, 0, tzinfo=MADRID)
SIN_PROPUESTA = object()


@pytest.fixture(autouse=True)
def reloj_fijo(monkeypatch):
    monkeypatch.setattr(ReminderAgent, "_now", staticmethod(lambda: AHORA))


@pytest.fixture
def brain():
    return {
        "create_reminder": Mock(return_value={"reminder": {"reminder_id": "brain-42"}}),
        "list_reminders": Mock(),
        "cancel_reminder": Mock(),
    }


def propuesta(**campos):
    return {"ModelName": "Recordatorios", "ModelParms": {"Reminder": campos}}


def agente_para(brain, mensaje, previo=None, llm=SIN_PROPUESTA):
    agente = ReminderAgent({"user_text": mensaje, "previous_state": previo}, brain)
    agente.set_llm_response(propuesta() if llm is SIN_PROPUESTA else llm)
    return agente


def turno(brain, mensaje, previo=None, llm=SIN_PROPUESTA):
    agente = agente_para(brain, mensaje, previo, llm)
    agente.validateResponse()
    agente.processResponse()
    return agente.build_result()


def parametros(resultado):
    return resultado["agent_state"]["ModelParms"]


def resumen(brain, **cambios):
    datos = {"Fecha": "20/08/2027", "Hora": "10:00", "Texto": "Reunión", "Tono": "tono2"}
    datos.update(cambios)
    resultado = turno(brain, "Quiero un recordatorio", llm=propuesta(**datos))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    return resultado


def test_captura_en_varios_turnos_y_creacion_con_texto(brain):
    primero = turno(brain, "Recuérdame la reunión", llm=propuesta(Texto="Reunión", Tono="tono3"))
    assert parametros(primero)["Estado"] == "REM_CAPTURE"
    assert "fecha" in primero["reply"].lower()
    segundo = turno(brain, "20-08-2027", primero["agent_state"], propuesta(Fecha="20-08-2027"))
    assert parametros(segundo)["Estado"] == "REM_CAPTURE"
    assert "hora" in segundo["reply"].lower()
    tercero = turno(brain, "Las 10:15:25", segundo["agent_state"], propuesta(Hora="10:15:25"))
    assert parametros(tercero)["Estado"] == "REM_CONFIRM"
    assert parametros(tercero)["Validado"] == "Si"
    assert parametros(tercero)["_confirmation_fingerprint"]
    for dato in ("Reunión", "2027-08-20", "10:15:25", "tono3"):
        assert dato in tercero["reply"] and dato in tercero["voice_reply"]
    brain["create_reminder"].assert_not_called()

    agente = agente_para(brain, "Sí, confirmo", tercero["agent_state"])
    agente.validateResponse()
    assert parametros(agente.build_result())["Estado"] == "REM_CREATE"
    brain["create_reminder"].assert_not_called()
    agente.processResponse()
    agente.processResponse()
    agente.validateResponse()
    agente.processResponse()
    resultado = agente.build_result()
    brain["create_reminder"].assert_called_once_with(
        text="Reunión", scheduled_at="2027-08-20 10:15:25", tone="tono3"
    )
    assert resultado["delete_conversation"] is True
    assert resultado["reply"] == resultado["voice_reply"] == "Recordatorio creado."
    assert parametros(resultado)["Reminder"]["ReminderId"] == "brain-42"
    assert "_confirmation_fingerprint" not in parametros(resultado)


@pytest.mark.parametrize("tono", [{}, {"Tono": "tono9"}, {"Tono": ""}])
def test_alarma_sin_texto_y_tono_por_defecto(brain, tono):
    inicial = turno(brain, "Avísame el 20-08-2027 a las 10:00", llm=propuesta(
        Fecha="20-08-2027", Hora="10:00", **tono
    ))
    assert "sin texto" in inicial["reply"].lower()
    assert "tono1" in inicial["reply"]
    brain["create_reminder"].assert_not_called()
    creado = turno(brain, "Adelante", inicial["agent_state"], propuesta(Hora="10:00:00"))
    assert creado["delete_conversation"] is True
    brain["create_reminder"].assert_called_once_with(
        text="", scheduled_at="2027-08-20 10:00", tone="tono1"
    )


@pytest.mark.parametrize(("fecha", "hora", "mensaje"), [
    ("", "10:00", "indica la fecha"),
    ("2027-08-20", "", "indica la hora"),
    ("31-02-2027", "10:00", "fecha válida"),
    ("29/02/2027", "10:00", "fecha válida"),
    ("2027/08/20", "10:00", "fecha válida"),
    ("20/08-2027", "10:00", "fecha válida"),
    ("2027-8-20", "10:00", "fecha válida"),
    ("2027-08-20", "9:00", "hora válida"),
    ("2027-08-20", "24:00", "hora válida"),
    ("2027-08-20", "10:60", "hora válida"),
    ("2027-08-20", "10:00:60", "hora válida"),
    ("2027-08-20", "10:00+02:00", "hora válida"),
    ("2027-01-04", "12:00", "futuro"),
    ("2027-01-05", "11:59:59", "futuro"),
    ("2027-01-05", "12:00", "futuro"),
    ("2027-03-28", "02:30", "no existe"),
    ("2027-10-31", "02:30", "dos veces"),
])
def test_rechaza_fechas_horas_y_transiciones_dst(brain, fecha, hora, mensaje):
    resultado = turno(brain, "Crear una alarma", llm=propuesta(Fecha=fecha, Hora=hora))
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Validado"] == "No"
    assert mensaje in resultado["reply"].lower()
    assert "_confirmation_fingerprint" not in parametros(resultado)
    assert resultado["delete_conversation"] is False
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize(("fecha", "hora", "local"), [
    ("2027-01-05", "12:00:01", "2027-01-05 12:00:01"),
    ("28/03/2027", "03:00", "2027-03-28 03:00"),
    ("31-10-2027", "03:00", "2027-10-31 03:00"),
    ("29/02/2028", "15:31", "2028-02-29 15:31"),
])
def test_acepta_instantes_futuros_concretos(brain, fecha, hora, local):
    inicial = resumen(brain, Fecha=fecha, Hora=hora)
    turno(brain, "Confirmo", inicial["agent_state"])
    assert brain["create_reminder"].call_args.kwargs["scheduled_at"] == local


def test_compara_instantes_en_el_cambio_de_hora_de_octubre(brain, monkeypatch):
    despues_del_cambio = datetime(2027, 10, 31, 2, 15, tzinfo=MADRID, fold=1)
    monkeypatch.setattr(ReminderAgent, "_now", staticmethod(lambda: despues_del_cambio))
    resultado = resumen(brain, Fecha="2027-10-31", Hora="03:00")
    assert "03:00" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize("llm", [
    None, [], "{respuesta rota", {"ModelName": "PedidoPienso"},
    {"ModelParms": None}, {"ModelParms": {"Estado": []}},
    {"ModelParms": {"Estado": "ESTADO_DESCONOCIDO"}},
    {"ModelParms": {"Reminder": None}}, {"ModelParms": {"Reminder": []}},
    propuesta(Texto=["Reunión"]), propuesta(Hora=True), propuesta(Fecha=20270820),
    propuesta(Hora=None), propuesta(Tono={}), {"Message_voice": None},
])
def test_propuestas_malformadas_preservan_datos_y_no_crean(brain, llm):
    inicial = resumen(brain)
    resultado = turno(brain, "Sí", inicial["agent_state"], llm)
    assert resultado["agent_state"]["ModelName"] == "Recordatorios"
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"] == parametros(inicial)["Reminder"]
    assert resultado["delete_conversation"] is False
    assert "_confirmation_fingerprint" not in parametros(resultado)
    brain["create_reminder"].assert_not_called()


def test_ignora_decisiones_ids_y_metadatos_que_propone_el_llm(brain):
    inicial = resumen(brain)
    huella = parametros(inicial)["_confirmation_fingerprint"]
    llm = propuesta(Fecha="20-08-2027", Hora="10:00", ReminderId="inventado")
    llm["ModelParms"].update({
        "Estado": "REM_CREATE", "Validado": "Si", "_confirmation_fingerprint": huella,
        "_uncertain_creation_fingerprints": [huella], "permiso": True,
    })
    llm["Message_text"] = "Recordatorio creado."
    resultado = turno(brain, "Sí", llm=llm)
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["ReminderId"] == ""
    assert "_uncertain_creation_fingerprints" not in parametros(resultado)
    assert "permiso" not in parametros(resultado)
    assert resultado["reply"] != llm["Message_text"]
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize("mensaje", ["No", "Sí, pero cambia la hora", "Creo que sí", "Gracias"])
def test_confirmacion_no_explicita_no_crea(brain, mensaje):
    inicial = resumen(brain)
    resultado = turno(brain, mensaje, inicial["agent_state"])
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize("cambio", [
    {"Hora": "11:00"}, {"Fecha": "21-08-2027"}, {"Texto": ""}, {"Tono": "tono3"},
])
def test_edicion_invalida_confirmacion_y_exige_nuevo_resumen(brain, cambio):
    inicial = resumen(brain)
    editado = turno(brain, "Sí", inicial["agent_state"], propuesta(**cambio))
    assert parametros(editado)["Estado"] == "REM_CONFIRM"
    assert parametros(editado)["_confirmation_fingerprint"] != parametros(inicial)["_confirmation_fingerprint"]
    if cambio == {"Texto": ""}:
        assert "sin texto" in editado["reply"]
    brain["create_reminder"].assert_not_called()
    creado = turno(brain, "Confirmar", editado["agent_state"])
    assert creado["delete_conversation"] is True
    brain["create_reminder"].assert_called_once()


@pytest.mark.parametrize("campo", ["Fecha", "Hora"])
def test_correccion_vacia_vuelve_a_captura_y_persiste(brain, campo):
    inicial = resumen(brain)
    editado = turno(brain, "Borra ese dato", inicial["agent_state"], propuesta(**{campo: ""}))
    resultado = turno(brain, "Sí", editado["agent_state"])
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"][campo] == ""
    assert parametros(resultado)["Reminder"]["Texto"] == "Reunión"
    assert parametros(resultado)["Reminder"]["Tono"] == "tono2"
    brain["create_reminder"].assert_not_called()


def test_datos_previos_distintos_invalidan_la_huella_aunque_la_propuesta_los_restaure(brain):
    inicial = resumen(brain)
    previo = deepcopy(inicial["agent_state"])
    previo["ModelParms"]["Reminder"]["Hora"] = "11:00"
    resultado = turno(brain, "Sí", previo, propuesta(Hora="10:00"))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert "10:00" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize("huella", [None, "inventada"])
def test_estado_previo_sin_huella_valida_no_autoriza_crear(brain, huella):
    inicial = resumen(brain)
    previo = inicial["agent_state"]
    previo["ModelParms"]["_confirmation_fingerprint"] = huella
    resultado = turno(brain, "Sí", previo)
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    brain["create_reminder"].assert_not_called()


def test_propuesta_y_payload_se_copian_en_profundidad(brain):
    inicial = resumen(brain)
    previo = inicial["agent_state"]
    llm = propuesta(Hora="11:00")
    agente = agente_para(brain, "Cambia la hora", previo, llm)
    previo["ModelParms"]["Reminder"]["Texto"] = "Cambio externo"
    llm["ModelParms"]["Reminder"]["Hora"] = "12:00"
    copia_previa, copia_llm = deepcopy(previo), deepcopy(llm)
    agente.validateResponse()
    resultado = agente.build_result()
    assert parametros(resultado)["Reminder"]["Texto"] == "Reunión"
    assert parametros(resultado)["Reminder"]["Hora"] == "11:00"
    assert previo == copia_previa and llm == copia_llm
    parametros(resultado)["Reminder"]["Hora"] = "13:00"
    assert parametros(agente.build_result())["Reminder"]["Hora"] == "11:00"
    brain["create_reminder"].assert_not_called()


def test_process_response_directo_sin_validar_no_crea(brain):
    inicial = resumen(brain)
    estado = deepcopy(inicial["agent_state"])
    estado["ModelParms"]["Estado"] = "REM_CREATE"
    agente = agente_para(brain, "Confirmo", estado, estado)
    agente.chatGPTResponse = deepcopy(estado)
    agente.processResponse()
    agente.createReminder(estado["ModelParms"]["Reminder"])
    assert agente.build_result()["delete_conversation"] is False
    brain["create_reminder"].assert_not_called()


def test_revalida_el_futuro_justo_antes_de_crear(brain, monkeypatch):
    inicial = resumen(brain, Fecha="2027-01-05", Hora="12:01")
    agente = agente_para(brain, "Sí", inicial["agent_state"])
    agente.validateResponse()
    assert parametros(agente.build_result())["Estado"] == "REM_CREATE"
    tarde = datetime(2027, 1, 5, 12, 1, tzinfo=MADRID)
    monkeypatch.setattr(ReminderAgent, "_now", staticmethod(lambda: tarde))
    agente.processResponse()
    resultado = agente.build_result()
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert "futuro" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


def test_process_response_exige_otro_resumen_si_cambian_los_datos(brain):
    inicial = resumen(brain)
    agente = agente_para(brain, "Sí", inicial["agent_state"])
    agente.validateResponse()
    agente.chatGPTResponse["ModelParms"]["Reminder"]["Hora"] = "11:00"
    agente.processResponse()
    agente.processResponse()
    resultado = agente.build_result()
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert "11:00" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize("respuesta", [
    TimeoutError("Brain no respondió"), None, [], {}, {"reminder": []},
    {"reminder": {}}, {"reminder": {"reminder_id": "  "}},
    {"reminder": {"reminder_id": True}}, {"reminder": {"reminder_id": 42}},
])
def test_fallo_o_recibo_invalido_bloquea_reenvio_del_mismo_efecto(brain, respuesta):
    crear = brain["create_reminder"]
    if isinstance(respuesta, Exception):
        crear.side_effect = respuesta
    else:
        crear.return_value = respuesta
    inicial = resumen(brain)
    agente = agente_para(brain, "Confirmo", inicial["agent_state"])
    agente.validateResponse()
    agente.processResponse()
    agente.processResponse()
    resultado = agente.build_result()
    assert resultado["delete_conversation"] is False
    assert "comprueba" in resultado["reply"].lower()
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"]["ReminderId"] == ""
    assert len(parametros(resultado)["_uncertain_creation_fingerprints"]) == 1
    assert "_confirmation_fingerprint" not in parametros(resultado)

    llm = propuesta(Hora="10:00:00", ReminderId="inventado")
    llm["ModelParms"]["_uncertain_creation_fingerprints"] = []
    despues = turno(brain, "Sí", resultado["agent_state"], llm)
    assert "comprueba" in despues["reply"].lower()
    assert despues["delete_conversation"] is False
    assert parametros(despues)["_uncertain_creation_fingerprints"] == parametros(resultado)["_uncertain_creation_fingerprints"]
    crear.assert_called_once()


def test_un_intento_incierto_se_conserva_tras_una_correccion(brain):
    brain["create_reminder"].side_effect = TimeoutError()
    inicial = resumen(brain)
    fallo = turno(brain, "Sí", inicial["agent_state"])
    editado = turno(brain, "A las 11:00", fallo["agent_state"], propuesta(Hora="11:00"))
    assert parametros(editado)["Estado"] == "REM_CONFIRM"
    restaurado = turno(brain, "A las 10:00", editado["agent_state"], propuesta(Hora="10:00"))
    assert parametros(restaurado)["Estado"] == "REM_CAPTURE"
    assert "comprueba" in restaurado["reply"].lower()
    brain["create_reminder"].assert_called_once()


@pytest.mark.parametrize("estado", sorted(ReminderAgent.VALID_STATES))
def test_salida_explicita_desde_cualquier_estado_con_llm_malformado(brain, estado):
    inicial = resumen(brain)
    inicial["agent_state"]["ModelParms"]["Estado"] = estado
    resultado = turno(brain, "Salir", inicial["agent_state"], [])
    assert parametros(resultado)["Estado"] == "REM_EXIT"
    assert resultado["delete_conversation"] is True
    brain["create_reminder"].assert_not_called()


def test_una_salida_propuesta_por_el_llm_no_cierra(brain):
    inicial = resumen(brain)
    resultado = turno(brain, "No quiero salir", inicial["agent_state"], {
        "ModelParms": {"Estado": "REM_EXIT", "Validado": "Si"}
    })
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert resultado["delete_conversation"] is False
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize(("mensaje", "texto_esperado"), [
    ("¿Qué recordatorios tengo?", "consulta"),
    ("Quiero cancelar mi recordatorio", "cancelación"),
    ("Avísame en 3 minutos o en 5 minutos", "fecha y una hora concretas"),
    ("Avísame el próximo lunes a las 09:00", "fecha y una hora concretas"),
])
def test_funciones_opcionales_no_provocan_una_creacion(brain, mensaje, texto_esperado):
    inicial = resumen(brain)
    llm = propuesta(Fecha="2027-09-20", Hora="13:00")
    llm["ModelParms"]["Estado"] = "REM_CREATE"
    resultado = turno(brain, mensaje, inicial["agent_state"], llm)
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert texto_esperado in resultado["reply"].lower()
    if texto_esperado == "fecha y una hora concretas":
        assert parametros(resultado)["Reminder"]["Fecha"] == ""
        assert parametros(resultado)["Reminder"]["Hora"] == ("09:00" if "09:00" in mensaje else "10:00")
    else:
        assert parametros(resultado)["Reminder"] == parametros(inicial)["Reminder"]
    siguiente = turno(brain, "Sí", resultado["agent_state"])
    assert parametros(siguiente)["Estado"] == ("REM_CAPTURE" if texto_esperado == "fecha y una hora concretas" else "REM_CONFIRM")
    for helper in brain.values():
        helper.assert_not_called()


@pytest.mark.parametrize(("mensaje", "fecha", "hora"), [
    ("Pon una alarma dentro de 3 minutos", "2027-01-05", "12:03"),
    ("Avísame en tres minutos", "2027-01-05", "12:03"),
    ("Avísame dentro de una hora", "2027-01-05", "13:00"),
    ("Avísame en dos días", "2027-01-07", "12:00"),
    ("Recuérdamelo dentro de media hora", "2027-01-05", "12:30"),
    ("Ponme una alarma en treinta y cinco minutos", "2027-01-05", "12:35"),
])
def test_duracion_relativa_calculada_por_el_backend(brain, mensaje, fecha, hora):
    anterior = resumen(brain)
    resultado = turno(brain, mensaje, anterior["agent_state"], propuesta(Fecha="2028-01-01", Hora="23:00"))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == fecha
    assert parametros(resultado)["Reminder"]["Hora"] == hora
    brain["create_reminder"].assert_not_called()

    turno(brain, "Sí", resultado["agent_state"])
    brain["create_reminder"].assert_called_once_with(
        text="Reunión", scheduled_at=f"{fecha} {hora}", tone="tono2"
    )


@pytest.mark.parametrize(("mensaje", "fecha", "hora"), [
    ("Un recordatorio para hoy a las 8 de la tarde.", "2027-01-05", "20:00"),
    ("Pon un recordatorio a las ocho de la tarde.", "2027-01-05", "20:00"),
    ("Pon una alarma hoy a las ocho y media de la tarde", "2027-01-05", "20:30"),
    ("Avísame el 6 de enero de 2027 a las 8:15", "2027-01-06", "08:15"),
    ("Pon una alarma el 6/1/2027 a las 20:05", "2027-01-06", "20:05"),
    ("Pon una alarma el 2027-01-06 a las 20:05", "2027-01-06", "20:05"),
    ("¿Me avisas mañana por la mañana a las nueve menos cuarto?", "2027-01-06", "08:45"),
    ("Para pasado mañana a mediodía, pon una alarma", "2027-01-07", "12:00"),
    ("Sobre las seis y veinticinco esta tarde, avísame", "2027-01-05", "18:25"),
    ("Recuérdamelo para las ocho y cuarto p. m.", "2027-01-05", "20:15"),
    ("8:30 p. m.", "2027-01-05", "20:30"),
    ("Avísame el primero de febrero de 2027 a las dieciocho y treinta y cinco", "2027-02-01", "18:35"),
])
def test_fecha_y_hora_explicitas_funcionan_sin_propuesta_temporal(brain, mensaje, fecha, hora):
    resultado = turno(brain, mensaje)
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == fecha
    assert parametros(resultado)["Reminder"]["Hora"] == hora
    brain["create_reminder"].assert_not_called()


def test_hoy_sustituye_una_fecha_previa_y_conserva_la_hora(brain):
    inicial = resumen(brain, Hora="20:00")
    resultado = turno(brain, "Mejor hoy", inicial["agent_state"])
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-01-05"
    assert parametros(resultado)["Reminder"]["Hora"] == "20:00"
    brain["create_reminder"].assert_not_called()


def test_hora_de_hoy_pasada_exige_correccion(brain):
    resultado = turno(brain, "Una alarma para hoy a las 8 de la mañana")
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert "futuro" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


def test_hora_sin_dia_ignora_una_fecha_inventada_por_el_extractor(brain):
    resultado = turno(brain, "Recuérdame llamar, sobre las seis de la tarde", llm=propuesta(
        Fecha="2027-01-06", Hora="18:00", Texto="Llamar",
    ))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-01-05"
    assert parametros(resultado)["Reminder"]["Texto"] == "Llamar"
    brain["create_reminder"].assert_not_called()


def test_hora_sin_dia_ya_pasada_no_salta_a_manana(brain):
    resultado = turno(brain, "09:15", llm=propuesta(Fecha="2027-01-06"))
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-01-05"
    assert "futuro" in resultado["reply"]
    brain["create_reminder"].assert_not_called()


def test_cambio_de_hora_sin_fecha_conserva_el_dia_capturado(brain):
    inicial = resumen(brain)
    resultado = turno(brain, "Sobre las diecinueve y media", inicial["agent_state"], propuesta(Fecha="2027-01-05"))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-08-20"
    assert parametros(resultado)["Reminder"]["Hora"] == "19:30"
    brain["create_reminder"].assert_not_called()


def test_fecha_y_hora_citadas_no_se_usan_para_programar(brain):
    resultado = turno(brain, "A las 18:00, avísame con el texto «mañana a las ocho»",
                      llm=propuesta(Texto="mañana a las ocho"))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-01-05"
    assert parametros(resultado)["Reminder"]["Hora"] == "18:00"
    brain["create_reminder"].assert_not_called()


@pytest.mark.parametrize(("tono", "esperado"), [("dos", "tono2"), ("3", "tono3"), ("9", "tono1")])
def test_texto_citado_antes_de_la_hora_y_tono_hablado(brain, tono, esperado):
    mensaje = f"Recuérdame con el texto «Mañana comprueba el tono tres», a las 20:00 con tono {tono}"
    resultado = turno(brain, mensaje, llm=propuesta(Texto="Mañana comprueba el tono tres"))
    assert parametros(resultado)["Estado"] == "REM_CONFIRM"
    assert parametros(resultado)["Reminder"]["Fecha"] == "2027-01-05"
    assert parametros(resultado)["Reminder"]["Tono"] == esperado
    brain["create_reminder"].assert_not_called()


def test_dia_y_mes_sin_anio_no_se_convierten_en_hoy(brain):
    resultado = turno(brain, "Avísame el 6/1 a las 20:00")
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"]["Fecha"] == ""
    brain["create_reminder"].assert_not_called()


def test_no_elige_entre_hoy_y_manana(brain):
    resultado = turno(brain, "Pon una alarma hoy o mañana a las 20:00")
    assert parametros(resultado)["Estado"] == "REM_CAPTURE"
    assert parametros(resultado)["Reminder"]["Fecha"] == ""
    brain["create_reminder"].assert_not_called()


def test_recordar_cancelar_una_cita_es_una_creacion_normal(brain):
    inicial = turno(brain, "Recuérdame cancelar mi cita el 20-08-2027 a las 10:00", llm=propuesta(
        Fecha="2027-08-20", Hora="10:00", Texto="Cancelar mi cita"
    ))
    assert parametros(inicial)["Estado"] == "REM_CONFIRM"
    turno(brain, "Sí", inicial["agent_state"])
    brain["create_reminder"].assert_called_once_with(
        text="Cancelar mi cita", scheduled_at="2027-08-20 10:00", tone="tono1"
    )
    brain["cancel_reminder"].assert_not_called()


def test_contrato_http_con_cliente_flask_y_dobles(brain):
    """Ejercita el intercambio JSON documentado con un adaptador local de prueba."""
    from flask import Flask, jsonify, request

    app = Flask(__name__)
    app.config.update(TESTING=True)
    llm = Mock(side_effect=[propuesta(Fecha="2027-08-20", Hora="10:00"), propuesta()])

    @app.post("/agent")
    def agent():
        payload = request.get_json()
        controlador = ReminderAgent(payload, brain, logger=app.logger)
        controlador.set_llm_response(llm(payload))
        controlador.validateResponse()
        controlador.processResponse()
        return jsonify(controlador.build_result())

    with app.test_client() as cliente:
        primera = cliente.post("/agent", json={"user_text": "Crea una alarma"})
        assert primera.status_code == 200
        guardado = primera.get_json()
        assert set(guardado) == {"reply", "voice_reply", "delete_conversation", "agent_state"}
        assert parametros(guardado)["Estado"] == "REM_CONFIRM"
        assert guardado["delete_conversation"] is False
        brain["create_reminder"].assert_not_called()
        segunda = cliente.post("/agent", json={
            "user_text": "Sí", "previous_state": guardado["agent_state"],
        })
        assert segunda.status_code == 200
        creado = segunda.get_json()
        assert creado["delete_conversation"] is True
        assert parametros(creado)["Reminder"]["ReminderId"] == "brain-42"
    brain["create_reminder"].assert_called_once_with(
        text="", scheduled_at="2027-08-20 10:00", tone="tono1"
    )
