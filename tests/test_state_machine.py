import hashlib
from copy import deepcopy

import pytest

from PedidoPienso.state_machine import (
    fingerprint,
    is_confirmation,
    is_exit_request,
    next_state,
)


def test_huella_canonica_en_utf8_sin_mutar_datos():
    data = {"observación": "mañana", "lineas": [{"silo": "01", "kilos": 5000}]}
    original = deepcopy(data)
    canonical = '{"lineas":[{"kilos":5000,"silo":"01"}],"observación":"mañana"}'
    reordered = {"lineas": [{"kilos": 5000, "silo": "01"}], "observación": "mañana"}

    assert fingerprint(data) == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert fingerprint(data) == fingerprint(reordered)
    assert data == original


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_huella_rechaza_numeros_no_finitos_anidados(number):
    with pytest.raises(ValueError):
        fingerprint({"lineas": [{"kilos": number}]})


def test_huella_rechaza_datos_no_serializables():
    with pytest.raises(TypeError):
        fingerprint({"kilos": {5000}})


@pytest.mark.parametrize("text", [
    "sí", " ¡SÍ! ", "confirmo.", "Sí,\tconfirmo", "Adelante", "CONFIRMAR",
    "Sí, por favor", "Sí, adelante", "Sí, hazlo", "Sí, confírmalo",
])
def test_alias_de_confirmacion(text):
    assert is_confirmation(text)


@pytest.mark.parametrize("text", [
    "", "no", "no confirmo", "sí, pero cambia el silo", "sí, 5000 kg",
    "sí, a las 10:00", "¿sí?", "si puedes", "confirma",
    "sí, adelante, pero cambia la hora", "sí, hazlo si cabe", "por favor, no confirmo",
])
def test_rechaza_confirmaciones_ambiguas_o_con_datos(text):
    assert not is_confirmation(text)


@pytest.mark.parametrize("text", [
    " ¡SALIR! ", "Cancelar la conversación.", "cerrar\tconversación",
    "Vuelve al menú principal, por favor.", "Por favor, sal de este agente",
])
def test_ordenes_de_salida(text):
    assert is_exit_request(text)


@pytest.mark.parametrize("text", [
    "", "no salir", "no quiero cancelar", "¿salir?", "cancelar el pedido",
    "cancelar el recordatorio", "sí, pero quiero salir",
])
def test_rechaza_salidas_ambiguas_o_dirigidas_a_un_recurso(text):
    assert not is_exit_request(text)


@pytest.mark.parametrize("prefix", ["PP", "REM"])
@pytest.mark.parametrize("previous_suffix", [None, "CAPTURE", "CONFIRM", "CREATE", "EXIT", "DESCONOCIDO"])
def test_salir_tiene_prioridad(prefix, previous_suffix):
    previous = None if previous_suffix is None else f"{prefix}_{previous_suffix}"
    assert next_state(previous, "salir", False, None, prefix=prefix) == f"{prefix}_EXIT"


def test_salida_con_datos_validos_y_resumen_vigente():
    snapshot = fingerprint({"kilos": 5000})
    assert next_state("PP_CONFIRM", "cancelar", True, snapshot, snapshot) == "PP_EXIT"


@pytest.mark.parametrize("prefix,original,correction", [
    ("PP", {"silo": "01", "observaciones": "puerta norte"}, {"silo": "01", "observaciones": "puerta sur"}),
    ("REM", {"hora": "10:00", "texto": ""}, {"hora": "10:30", "texto": ""}),
])
def test_flujo_con_captura_resumen_cambio_y_confirmacion(prefix, original, correction):
    first_snapshot = fingerprint(original)
    corrected_snapshot = fingerprint(correction)
    state = next_state(None, "sí", False, None, prefix=prefix)
    assert state == f"{prefix}_CAPTURE"

    state = next_state(state, "sí", True, first_snapshot, prefix=prefix)
    assert state == f"{prefix}_CONFIRM"

    state = next_state(state, "sí", True, corrected_snapshot, first_snapshot, prefix)
    assert state == f"{prefix}_CONFIRM"

    state = next_state(state, "Sí, confirmo.", True, corrected_snapshot, corrected_snapshot, prefix)
    assert state == f"{prefix}_CREATE"


@pytest.mark.parametrize("previous", [None, "PP_CAPTURE", "PP_CREATE", "PP_EXIT", "REM_CONFIRM", "arbitrario"])
def test_confirmacion_requiere_estado_anterior_del_prefijo(previous):
    snapshot = fingerprint({"kilos": 5000})
    assert next_state(previous, "sí", True, snapshot, snapshot) == "PP_CONFIRM"


@pytest.mark.parametrize("text", ["no", "sí, pero cambia el silo", "sí, 5000 kg", ""])
def test_resumen_vigente_no_autoriza_texto_no_confirmatorio(text):
    snapshot = fingerprint({"kilos": 5000})
    assert next_state("PP_CONFIRM", text, True, snapshot, snapshot) == "PP_CONFIRM"


def test_resumen_sin_huella_anterior_pide_confirmacion():
    snapshot = fingerprint({"kilos": 5000})
    assert next_state("PP_CONFIRM", "sí", True, snapshot) == "PP_CONFIRM"


def test_validacion_fallida_vuelve_a_captura_aunque_coincidan_las_huellas():
    snapshot = fingerprint({"kilos": 5000})
    assert next_state("PP_CONFIRM", "sí", False, snapshot, snapshot) == "PP_CAPTURE"


@pytest.mark.parametrize("classifier", [is_exit_request, is_confirmation])
def test_clasificador_rechaza_texto_de_tipo_incorrecto(classifier):
    with pytest.raises(TypeError):
        classifier(None)


@pytest.mark.parametrize("previous,text,valid,current,prior,prefix,error", [
    ("PP_CONFIRM", "salir", True, "abc", "abc", "OTRO", ValueError),
    ("PP_CONFIRM", "sí", True, "abc", "abc", None, TypeError),
    ({"Estado": "PP_CONFIRM"}, "sí", True, "abc", "abc", "PP", TypeError),
    ("PP_CONFIRM", None, True, "abc", "abc", "PP", TypeError),
    ("PP_CONFIRM", "sí", 1, "abc", "abc", "PP", TypeError),
    ("PP_CONFIRM", "sí", True, None, None, "PP", ValueError),
    ("PP_CONFIRM", "sí", True, "", "", "PP", ValueError),
    ("PP_CONFIRM", "sí", True, " ", " ", "PP", ValueError),
    ("PP_CONFIRM", "sí", True, 1, 1, "PP", TypeError),
    ("PP_CONFIRM", "sí", True, "abc", [], "PP", TypeError),
])
def test_argumentos_invalidos_fallan_explicitamente(previous, text, valid, current, prior, prefix, error):
    with pytest.raises(error):
        next_state(previous, text, valid, current, prior, prefix)


@pytest.mark.parametrize("text", ["terminar", "Terminar la conversación.", "volver al selector", "Volver al menú", "salir de este agente"])
def test_salidas_del_flujo_documentado(text):
    assert is_exit_request(text)
    assert next_state("PP_CONFIRM", text, True, "actual", "actual") == "PP_EXIT"
