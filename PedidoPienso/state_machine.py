"""Transiciones puras para PedidoPienso y Recordatorios."""

import hashlib
import json
import unicodedata


_CONFIRMATIONS = frozenset({
    "si", "confirmo", "si confirmo", "adelante", "confirmar",
    "si adelante", "si hazlo", "si confirmalo",
})
_EXIT_REQUESTS = frozenset({
    "salir",
    "quiero salir",
    "salir del agente",
    "salir de este agente",
    "sal del agente",
    "sal de este agente",
    "quiero salir del agente",
    "terminar",
    "terminar conversacion",
    "terminar la conversacion",
    "volver al selector",
    "volver al menu",
    "vuelve al menu",
    "volver al menu principal",
    "vuelve al menu principal",
    "regresar al menu",
    "quiero volver al menu",
    "cancelar",
    "cancelar conversacion",
    "cancelar la conversacion",
    "cerrar conversacion",
    "cerrar la conversacion",
    "cierra la conversacion",
    "termina la conversacion",
})
_PUNCTUATION = str.maketrans({",": " ", ".": " ", "¡": " ", "!": " ", "…": " "})


def fingerprint(data):
    """Calcula la huella SHA-256 del JSON canónico de los datos normalizados."""
    serialized = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _normalize_text(text):
    """Normaliza mayúsculas, tildes, espacios y puntuación de dictado."""
    if not isinstance(text, str):
        raise TypeError("El texto del usuario debe ser una cadena")
    decomposed = unicodedata.normalize("NFD", text.lower())
    unaccented = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(unaccented.translate(_PUNCTUATION).split())


def _normalize_command(text):
    return _normalize_text(text).removeprefix("por favor ").removesuffix(" por favor")


def is_exit_request(text):
    """Reconoce órdenes completas de salida o de cierre de la conversación."""
    return _normalize_command(text) in _EXIT_REQUESTS


def is_confirmation(text):
    """Reconoce órdenes completas de confirmación sin correcciones ni dudas."""
    return _normalize_command(text) in _CONFIRMATIONS


def _validate_fingerprint(value, name):
    """Valida una huella suministrada por el controlador, si está presente."""
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} debe ser una cadena o None")
    if not value or any(char.isspace() for char in value):
        raise ValueError(f"{name} debe contener una huella sin espacios")


def next_state(
    previous_state,
    user_text,
    valid,
    current_fingerprint,
    previous_fingerprint=None,
    prefix="PP",
):
    """Devuelve el estado siguiente con la validación y las huellas del controlador."""
    if not isinstance(prefix, str):
        raise TypeError("El prefijo debe ser una cadena")
    if prefix not in ("PP", "REM"):
        raise ValueError("El prefijo debe ser PP o REM")
    if is_exit_request(user_text):
        return f"{prefix}_EXIT"

    if previous_state is not None and not isinstance(previous_state, str):
        raise TypeError("El estado anterior debe ser una cadena o None")
    if type(valid) is not bool:
        raise TypeError("El resultado de la validación debe ser booleano")
    _validate_fingerprint(current_fingerprint, "La huella actual")
    _validate_fingerprint(previous_fingerprint, "La huella anterior")
    if not valid:
        return f"{prefix}_CAPTURE"
    if current_fingerprint is None:
        raise ValueError("Los datos válidos requieren una huella actual")
    if (
        previous_state == f"{prefix}_CONFIRM"
        and current_fingerprint == previous_fingerprint
        and is_confirmation(user_text)
    ):
        return f"{prefix}_CREATE"
    return f"{prefix}_CONFIRM"
