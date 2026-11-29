import re
import sqlite3
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

from PedidoPienso.consultas import ESTADOS, RespuestaConsulta, filtros, responder, tipo_consulta
from PedidoPienso.state_machine import fingerprint, is_confirmation, is_exit_request, next_state
from PedidoPienso.validation import (
    PedidoInvalido,
    ValidadorPedido,
    aplanar_lineas,
    combinar_pedido,
    datos_del_efecto,
    es_eco_lote,
    leer_pedidos,
)


_MADRID = ZoneInfo('Europe/Madrid')
_HUELLA = '_confirmation_fingerprint'
_CONTEXT = '_validation_fingerprint'
_BORRADOR = '_pedido_draft'
_INCIERTOS = '_uncertain_creation_fingerprints'
_LOTE_ORIGEN = '_lote_granja_origen'
_MENSAJE_INCIERTO = (
    'Brain no confirmó la creación. Comprueba si el pedido ya existe antes de reintentarlo.'
)
_CONSULTA = re.compile(
    r'^\s*[¿¡]?\s*(?:(?:por favor|quiero|quisiera|me puedes|puedes|podrías)\s+)*'
    r'(?:consulta|consultar|lista|listar|ver|muestra|muéstrame|dime|qué|cuáles|cuántos)'
    r'\b[^.!?]*\b(?:granjas?|silos?|programas?|piensos?|pedidos?)\b',
    re.IGNORECASE,
)

_REINICIO = re.compile(
    r"(?:por favor[, ]+)?(?:empecemos de (?:cero|nuevo)|empieza de (?:cero|nuevo)|"
    r"borra (?:el )?borrador|reinicia (?:el )?pedido)(?:[, ]+por favor)?[.!]*",
    re.IGNORECASE,
)
_QUITAR_PIENSO = re.compile(
    r"(?:por favor[, ]+)?(?:quita|borra|elimina|retira) (?:el pienso )?"
    r"([a-z]{1,5}[- ]?[0-9]{1,5})(?: del (?:pedido|borrador))?(?:[, ]+por favor)?[.!]*",
    re.IGNORECASE,
)


def _sin_pienso(borrador, texto):
    orden = _QUITAR_PIENSO.fullmatch(texto)
    if not orden or borrador is None:
        return None
    codigo = re.sub(r"[- ]", "", orden[1]).casefold()
    lineas = borrador.get("Lineas", [])
    restantes = [linea for linea in lineas
                 if re.sub(r"[- ]", "", linea.get("Pienso", "")).casefold() != codigo]
    if len(restantes) == len(lineas):
        return None
    return borrador | {"Lineas": restantes}



class PedidoPiensoAgent:
    AGENT_NAME = 'PedidoPienso'
    EXIT_STATES = {'PP_EXIT'}
    INFO_STATES = ESTADOS
    VALID_STATES = {'PP_WAITING_REQUEST', 'PP_CAPTURE', 'PP_CONFIRM', 'PP_CREATE'} | EXIT_STATES | INFO_STATES

    def __init__(self, payload, brain_api, logger=None):
        self.payload = deepcopy(payload) if isinstance(payload, dict) else {}
        self.brain_api = brain_api
        self.logger = logger
        texto = self.payload.get('user_text')
        self.userMessageText = texto.strip() if isinstance(texto, str) else ''
        self.prevState = self.load_previous_state()
        self.chatGPTResponse = self.build_default_state()
        self.delete_conversation_requested = False
        self._propuesta = None
        self._permiso_creacion = None
        self._borrador_del_turno = None
        self._creacion_intentada = False
        self._lote_granja_origen = None
        self._borrador_revalidado = None
        self._pedido_autorizado = None

    @staticmethod
    def _now():
        """Devuelve la hora de Madrid y permite fijarla en pruebas."""
        return datetime.now(_MADRID)

    def run(self):
        raise NotImplementedError('app.py debe orquestar el flujo del agente.')

    def end_conversation(self):
        """Solicita a Brain que borre la conversación tras responder."""
        self.delete_conversation_requested = True

    def build_default_pedido(self):
        return {'Granja': '', 'FechaPedido': '', 'LoteGranja': '', 'Lineas': [], 'Observaciones': ''}

    def build_default_state(self):
        saludo = 'Indica la granja y el pienso que quieres pedir.'
        return {
            'ModelName': self.AGENT_NAME,
            'ModelParms': {'Pedido': [], 'Estado': 'PP_WAITING_REQUEST', 'Validado': 'No'},
            'Message_text': saludo,
            'Message_voice': saludo,
        }

    def load_previous_state(self):
        previo = self.payload.get('previous_state')
        if isinstance(previo, dict):
            nombre = previo.get('ModelName')
            if isinstance(nombre, str) and nombre.strip() == self.AGENT_NAME:
                return deepcopy(previo)
        return self.build_default_state()

    def set_llm_response(self, llm_response):
        self._permiso_creacion = None
        self._borrador_del_turno = None
        self._borrador_revalidado = None
        self._pedido_autorizado = None
        self._propuesta = deepcopy(llm_response)

    def _leer_propuesta(self):
        propuesta = self._propuesta
        if not isinstance(propuesta, dict) or propuesta.get('ModelName', self.AGENT_NAME) != self.AGENT_NAME:
            raise PedidoInvalido('La propuesta del pedido no tiene un formato válido.')
        parametros = propuesta.get('ModelParms', {})
        if not isinstance(parametros, dict):
            raise PedidoInvalido('La propuesta del pedido no tiene un formato válido.')
        for objeto, campos in ((propuesta, ('Message_text', 'Message_voice')),
                              (parametros, ('Estado', 'Validado'))):
            if any(campo in objeto and not isinstance(objeto[campo], str) for campo in campos):
                raise PedidoInvalido('La propuesta del pedido no tiene un formato válido.')
        if 'Estado' in parametros and parametros['Estado'] not in self.VALID_STATES:
            raise PedidoInvalido('La propuesta contiene un estado desconocido.')
        return leer_pedidos(parametros)

    def _leer_estado_previo(self):
        anterior = self.prevState.get('ModelParms')
        if not isinstance(anterior, dict):
            anterior = {}
        estado = anterior.get('Estado')
        if not isinstance(estado, str) or estado not in self.VALID_STATES:
            estado = 'PP_WAITING_REQUEST'
        try:
            pedidos = leer_pedidos(anterior) or []
        except PedidoInvalido:
            pedidos = []
        visible = pedidos[0] if pedidos else None
        borrador, resumen_previo = visible, None
        if estado == 'PP_CONFIRM' and visible is not None:
            huella = anterior.get(_HUELLA)
            contexto = anterior.get(_CONTEXT)
            if (isinstance(huella, str) and fingerprint(visible) == huella
                    and isinstance(contexto, str) and re.fullmatch(r'[0-9a-f]{64}', contexto)):
                try:
                    guardado = leer_pedidos({'Pedido': [anterior.get(_BORRADOR)]})
                except PedidoInvalido:
                    pass
                else:
                    borrador = guardado[0]
                    resumen_previo = (huella, contexto)
        inciertos = anterior.get(_INCIERTOS, [])
        if not isinstance(inciertos, list):
            inciertos = []
        huellas_inciertas = sorted({
            valor for valor in inciertos if isinstance(valor, str) and re.fullmatch(r'[0-9a-f]{64}', valor)
        })
        origen = anterior.get(_LOTE_ORIGEN)
        self._lote_granja_origen = origen if isinstance(origen, str) and origen else None
        if self._lote_granja_origen is None and resumen_previo:
            self._lote_granja_origen = visible.get('Granja')
        return estado, visible, borrador, resumen_previo, huellas_inciertas

    def validatePedido(self, pedido):
        """Devuelve el pedido normalizado y los datos oficiales usados para validarlo."""
        validador = ValidadorPedido(self.brain_api, self._now().astimezone(_MADRID).date())
        self._borrador_revalidado = None
        try:
            return validador.validar(pedido, self._lote_granja_origen)
        finally:
            self._borrador_revalidado = validador.borrador
            if validador.granja_resuelta is not None:
                self._lote_granja_origen = validador.granja_resuelta

    def validateResponse(self):
        """Aplica las ediciones y concede el permiso solo tras una transición autorizada."""
        self._permiso_creacion = None
        self._borrador_del_turno = None
        self._borrador_revalidado = None
        self._pedido_autorizado = None
        if self._creacion_intentada or self.delete_conversation_requested:
            return
        estado, visible, anterior, resumen_previo, inciertos = self._leer_estado_previo()
        self.chatGPTResponse = self.build_default_state()
        parametros = self.chatGPTResponse['ModelParms']
        if inciertos:
            parametros[_INCIERTOS] = inciertos

        if is_exit_request(self.userMessageText):
            parametros['Estado'] = next_state(estado, self.userMessageText, False, fingerprint({}), prefix='PP')
            self.set_message('Has salido de PedidoPienso.')
            return
        if _REINICIO.fullmatch(self.userMessageText):
            self._lote_granja_origen = None
            self._captura(None, 'He borrado el borrador. ¿Para qué granja quieres pedir pienso?')
            return
        sin_pienso = _sin_pienso(anterior, self.userMessageText)
        parametros_propuesta = self._propuesta.get('ModelParms') if isinstance(self._propuesta, dict) else None
        consulta = tipo_consulta(self.userMessageText, parametros_propuesta, _CONSULTA.match(self.userMessageText))
        if sin_pienso is None and consulta:
            self.handle_info_state(consulta, anterior, parametros_propuesta)
            return

        borrador = anterior
        try:
            ediciones = self._leer_propuesta() if sin_pienso is None else None
            if ediciones and resumen_previo and is_confirmation(self.userMessageText):
                # Un eco del resumen no convierte un lote o fecha automáticos en una elección.
                edicion = ediciones[0]
                for campo in ('LoteGranja', 'FechaPedido'):
                    if campo not in anterior and campo in edicion and (
                        (campo == 'LoteGranja' and es_eco_lote(edicion[campo], visible.get(campo)))
                        or (campo == 'FechaPedido' and edicion[campo] == visible.get(campo))
                    ):
                        edicion.pop(campo)
            # Un campo repetido por el extractor no cambia la granja de origen del lote.
            # Cambiar la granja oficial invalida esa selección; se elige de nuevo después.
            borrador = combinar_pedido(anterior, ediciones) if sin_pienso is None else sin_pienso
            pedido, datos_oficiales = self.validatePedido(borrador)
            borrador = self._borrador_revalidado
        except PedidoInvalido as error:
            if self._borrador_revalidado is not None:
                borrador = self._borrador_revalidado
            self._captura(borrador, str(error))
            return

        huella = fingerprint(pedido)
        contexto = fingerprint(datos_oficiales)
        if fingerprint(datos_del_efecto(pedido)) in inciertos:
            self._captura(borrador, _MENSAJE_INCIERTO)
            return
        previa = resumen_previo[0] if resumen_previo and resumen_previo[1] == contexto else None
        siguiente = next_state(estado, self.userMessageText, True, huella, previa, prefix='PP')
        if siguiente == 'PP_CREATE':
            self._permiso_creacion = (huella, contexto)
            self._pedido_autorizado = deepcopy(pedido)
            self._borrador_del_turno = deepcopy(borrador)
            parametros.update(Estado=siguiente, Validado='Si', Pedido=[pedido])
            self.set_message('Voy a crear el pedido de pienso.')
        else:
            self._mostrar_resumen(borrador, pedido, huella, contexto)

    def _guardar_borrador(self, borrador):
        parametros = self.chatGPTResponse['ModelParms']
        parametros['Pedido'] = [] if borrador is None else [deepcopy(borrador)]

    def _captura(self, borrador, mensaje, voz=None):
        parametros = self.chatGPTResponse['ModelParms']
        parametros.update(Estado='PP_CAPTURE', Validado='No')
        for clave in (_HUELLA, _CONTEXT, _BORRADOR):
            parametros.pop(clave, None)
        self._guardar_borrador(borrador)
        if self._lote_granja_origen:
            parametros[_LOTE_ORIGEN] = self._lote_granja_origen
        self.set_message(mensaje, voz)

    def _mostrar_resumen(self, borrador, pedido, huella, contexto):
        parametros = self.chatGPTResponse['ModelParms']
        parametros.update(Estado='PP_CONFIRM', Validado='Si', Pedido=[pedido])
        parametros.update({_HUELLA: huella, _CONTEXT: contexto, _BORRADOR: deepcopy(borrador),
                           _LOTE_ORIGEN: pedido['Granja']})
        lineas = ', '.join(
            f"{linea['pienso']} {linea['kilos']} kg en silo {linea['silo']}"
            for linea in aplanar_lineas(pedido)
        )
        fecha = pedido['FechaPedido']
        fecha_legible = f'{fecha[6:8]}/{fecha[4:6]}/{fecha[:4]}'
        observaciones = pedido['Observaciones']
        detalle = f'Observaciones «{observaciones}».' if observaciones else 'Sin observaciones.'
        self.set_message(
            f"Granja {pedido['Granja']}, lote {pedido['LoteGranja']}, entrega {fecha_legible}. "
            f'{lineas}. {detalle} ¿Confirmas el pedido?'
        )

    def handle_info_state(self, estado, borrador, propuesta):
        campos = filtros(self.userMessageText, propuesta)
        validador = ValidadorPedido(self.brain_api, self._now().astimezone(_MADRID).date())
        try:
            respuesta = responder(estado, campos, borrador, validador, self.brain_api.get('pedido_history'))
        except PedidoInvalido as error:
            respuesta = RespuestaConsulta(str(error))
        except (OSError, sqlite3.Error):
            if self.logger:
                self.logger.exception('No se pudo consultar el historial de pedidos')
            respuesta = RespuestaConsulta('No he podido consultar el historial. Inténtalo más tarde.')
        self._captura(borrador, respuesta.texto, respuesta.voz)
        if respuesta.texto.startswith('¿Para qué granja?'):
            self.chatGPTResponse['ModelParms']['ConsultaPendiente'] = estado

    def processResponse(self):
        parametros = self.chatGPTResponse['ModelParms']
        if parametros['Estado'] in self.EXIT_STATES and is_exit_request(self.userMessageText):
            self.end_conversation()
        elif parametros['Estado'] == 'PP_CREATE' and self._permiso_creacion is not None:
            pedidos = parametros.get('Pedido')
            self.createPedido(pedidos[0] if isinstance(pedidos, list) and len(pedidos) == 1 else None)

    def createPedido(self, pedido):
        """Consume el permiso antes de consultar de nuevo y llamar al helper de creación."""
        parametros = self.chatGPTResponse['ModelParms']
        permiso = self._permiso_creacion
        self._permiso_creacion = None
        if (permiso is None or self._creacion_intentada or self.delete_conversation_requested
                or parametros['Estado'] != 'PP_CREATE' or parametros['Validado'] != 'Si'):
            return None

        borrador = self._borrador_del_turno
        try:
            actual = leer_pedidos({'Pedido': [pedido]})[0]
            cambiado = fingerprint(actual) != permiso[0]
            if cambiado:
                # Los cambios efectivos se vuelven a resumir conservando el origen de los campos automáticos.
                borrador = deepcopy(actual)
                for campo in ('FechaPedido', 'LoteGranja'):
                    if campo not in self._borrador_del_turno and actual.get(campo) == self._pedido_autorizado.get(campo):
                        borrador.pop(campo, None)
            normalizado, oficiales = self.validatePedido(borrador)
            borrador = self._borrador_revalidado
        except PedidoInvalido as error:
            if self._borrador_revalidado is not None:
                borrador = self._borrador_revalidado
            self._captura(borrador, str(error))
            return None

        huella = fingerprint(normalizado)
        contexto = fingerprint(oficiales)
        efecto = fingerprint(datos_del_efecto(normalizado))
        if efecto in parametros.get(_INCIERTOS, ()):
            self._captura(borrador, _MENSAJE_INCIERTO)
            return None
        if cambiado or (huella, contexto) != permiso:
            self._mostrar_resumen(borrador, normalizado, huella, contexto)
            return None

        self._creacion_intentada = True
        try:
            resultado = self.brain_api['create_pedido'](
                granja=normalizado['Granja'],
                fecha_pedido=normalizado['FechaPedido'],
                lote_granja=normalizado['LoteGranja'],
                lines=aplanar_lineas(normalizado),
                observaciones=normalizado['Observaciones'],
            )
        except Exception:
            # Brain puede haber recibido el pedido aunque la respuesta se haya perdido.
            resultado = None
        recibo = resultado.get('pedido') if isinstance(resultado, dict) else None
        pedido_id = recibo.get('pedido_id') if isinstance(recibo, dict) else None
        if type(pedido_id) is not int or pedido_id <= 0:
            parametros.setdefault(_INCIERTOS, []).append(efecto)
            self._captura(borrador, _MENSAJE_INCIERTO)
            return None

        parametros['Pedido'] = [normalizado]
        parametros['PedidoId'] = pedido_id
        mensaje = f'Pedido {pedido_id} creado.'
        registrar = self.brain_api.get('record_pedido')
        if registrar is not None:
            try:
                registrar(pedido_id, normalizado['Granja'], normalizado['FechaPedido'], aplanar_lineas(normalizado))
            except (OSError, sqlite3.Error):
                if self.logger:
                    self.logger.exception('No se pudo guardar en el historial el pedido %s', pedido_id)
                mensaje += ' No se pudo guardar en el historial local.'
        self.set_message(mensaje)
        if self.should_end_conversation_after_create(resultado):
            self.end_conversation()
        return resultado

    def should_end_conversation_after_create(self, created_result):
        return True

    def set_message(self, message_text, message_voice=None):
        texto = (message_text.strip() if isinstance(message_text, str) else '') or 'Indícame qué necesitas.'
        voz = (message_voice.strip() if isinstance(message_voice, str) else '') or texto
        self.chatGPTResponse.update(Message_text=texto, Message_voice=voz)

    def build_result(self):
        estado = deepcopy(self.chatGPTResponse)
        return {
            'reply': estado['Message_text'],
            'voice_reply': estado['Message_voice'],
            'delete_conversation': self.delete_conversation_requested,
            'agent_state': estado,
        }
