"""Casos adversarios independientes de los tests del implementador."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from PedidoPienso.PedidoPiensoAgent import PedidoPiensoAgent
from Recordatorios.ReminderAgent import ReminderAgent


def setup_case(name):
    """Catálogo mínimo realista y propuesta válida, sin llamadas de red."""
    if name == 'Recordatorios':
        create = Mock(return_value={'reminder': {'reminder_id': 'R-17'}})
        return ReminderAgent, {'create_reminder': create}, {'ModelName': name, 'ModelParms': {
            'Estado': 'REM_CREATE', 'Validado': 'Si', 'Reminder': {
                'Texto': '', 'Fecha': '2099-01-15', 'Hora': '10:00', 'Tono': 'tono1'}}}, create
    create = Mock(return_value={'pedido': {'pedido_id': 17}})
    farm = {'Granja': '0009', 'Nombre': 'Los Olivos', 'Vigente': True, 'TipoGranja': 'MADRES'}
    api = {
        'get_farms': Mock(return_value={'farms': [farm]}),
        'get_farm': Mock(return_value={'farm': farm}),
        'get_farm_lots': Mock(return_value={'lots': [{'Granja': '0009', 'Lote': '01', 'Estado': True}]}),
        'get_farm_silos': Mock(return_value={'silos': [{'Granja': '0009', 'Silo': 1, 'Capacidad': 15000}]}),
        'get_piensos': Mock(return_value={'piensos': [{'Pienso': 'M-01', 'Descripcion': 'Madres', 'Etapa': None, 'Principal': True, 'Medicado': False}]}),
        'get_farm_program': Mock(return_value={'program': {'program_type': 'MADRES', 'farm': farm, 'rows': [{'Granja': '0009', 'Silo': 1, 'Pienso': 'M-01'}]}}),
        'create_pedido': create,
    }
    proposal = {'ModelName': name, 'ModelParms': {'Estado': 'PP_CREATE', 'Validado': 'Si', 'Pedido': [{
        'Granja': '0009', 'LoteGranja': '01', 'FechaPedido': '20990115', 'Observaciones': 'Puerta norte',
        'Lineas': [{'Pienso': 'M-01', 'LineasPienso': [{'Kilos': 6000, 'Silo': '1'}]}]}]}}
    for helper, key in [('get_farms', 'farms'), ('get_farm_lots', 'lots'), ('get_farm_silos', 'silos'), ('get_piensos', 'piensos')]:
        api[helper].return_value['count'] = len(api[helper].return_value[key])
    return PedidoPiensoAgent, api, proposal, create


def turn(cls, api, proposal, text, previous=None):
    payload = {'user_text': text, 'previous_state': deepcopy(previous)}
    agent = cls(payload, api)
    agent.set_llm_response(deepcopy(proposal))
    agent.validateResponse()
    agent.processResponse()
    return agent.build_result()


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_process_response_sin_validacion_no_crea(name):
    cls, api, proposal, create = setup_case(name)
    agent = cls({'user_text': 'sí'}, api)
    agent.set_llm_response(proposal)
    agent.processResponse()
    create.assert_not_called()


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
@pytest.mark.parametrize('proposal', [None, [], 12, 'texto', {}, {'ModelParms': []}, {'ModelParms': {'Pedido': True, 'Reminder': True}}])
def test_propuesta_malformada_no_rompe_ni_crea(name, proposal):
    cls, api, _, create = setup_case(name)
    result = turn(cls, api, proposal, 'quiero preparar una solicitud')
    create.assert_not_called()
    assert result['delete_conversation'] is False
    assert result['reply']
    assert result['agent_state']['ModelName'] == name


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_salida_con_llm_malformado_tiene_prioridad(name):
    cls, api, _, create = setup_case(name)
    result = turn(cls, api, None, 'salir')
    assert result['delete_conversation'] is True
    create.assert_not_called()


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_datos_previos_no_se_mutan(name):
    cls, api, proposal, _ = setup_case(name)
    previous = turn(cls, api, proposal, 'prepara la solicitud')['agent_state']
    original = deepcopy(previous)
    agent = cls({'user_text': 'no', 'previous_state': previous}, api)
    agent.set_llm_response(deepcopy(proposal))
    agent.validateResponse()
    agent.processResponse()
    assert previous == original


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_confirmacion_con_correcciones_no_ejecuta(name):
    cls, api, proposal, create = setup_case(name)
    first = turn(cls, api, proposal, 'prepara la solicitud')
    result = turn(cls, api, proposal, 'sí, pero cambia la fecha', first['agent_state'])
    create.assert_not_called()
    assert result['delete_conversation'] is False


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_cambiar_datos_tras_resumen_exige_confirmar_de_nuevo(name):
    cls, api, proposal, create = setup_case(name)
    first = turn(cls, api, proposal, 'prepara la solicitud')
    changed = deepcopy(proposal)
    if name == 'PedidoPienso':
        changed['ModelParms']['Pedido'][0]['Observaciones'] = 'Puerta sur'
    else:
        changed['ModelParms']['Reminder']['Texto'] = 'Visitar la granja'
    result = turn(cls, api, changed, 'sí', first['agent_state'])
    create.assert_not_called()
    assert result['agent_state']['ModelParms']['Estado'].endswith('_CONFIRM')
    turn(cls, api, changed, 'confirmo', result['agent_state'])
    create.assert_called_once()


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_llm_no_puede_falsificar_snapshot_de_confirmacion(name):
    cls, api, proposal, create = setup_case(name)
    first = turn(cls, api, proposal, 'prepara la solicitud')
    forged = deepcopy(proposal)
    forged['ModelParms']['_confirmation_fingerprint'] = first['agent_state']['ModelParms'].get('_confirmation_fingerprint')
    # No hay resumen previo suministrado por Brain: solo una propuesta que dice tenerlo.
    turn(cls, api, forged, 'sí', None)
    create.assert_not_called()


@pytest.mark.parametrize('name', ['PedidoPienso', 'Recordatorios'])
def test_fallo_incierto_no_repite_creacion_en_siguiente_confirmacion(name):
    cls, api, proposal, create = setup_case(name)
    first = turn(cls, api, proposal, 'prepara la solicitud')
    create.side_effect = TimeoutError('Resultado de la creación desconocido')
    failed = turn(cls, api, proposal, 'sí', first['agent_state'])
    assert failed['delete_conversation'] is False
    assert create.call_count == 1
    turn(cls, api, proposal, 'sí', failed['agent_state'])
    assert create.call_count == 1


@pytest.mark.parametrize('as_previous', [False, True])
def test_unicode_defectuoso_de_recordatorio_no_rompe(as_previous):
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = None
    if as_previous:
        previous = turn(cls, api, proposal, 'prepara')['agent_state']
        previous['ModelParms']['Reminder']['Texto'] = '\ud800'
        proposal['ModelParms']['Reminder'] = {}
    else:
        proposal['ModelParms']['Reminder']['Texto'] = '\ud800'
    result = turn(cls, api, proposal, 'prepara', previous)
    create.assert_not_called()
    assert result['reply']
    result['reply'].encode('utf-8')
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'


def test_cancelacion_pronominal_no_reabre_una_creacion():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    cancel = {'ModelName': 'Recordatorios', 'ModelParms': {'Estado': 'REM_CANCEL', 'Reminder': {}}}
    cancelled = turn(cls, api, cancel, 'Cancélalo', previous)
    assert cancelled['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'
    turn(cls, api, {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {}}}, 'sí', cancelled['agent_state'])
    create.assert_not_called()


def test_fecha_previa_y_texto_que_contiene_hoy():
    cls, api, proposal, create = setup_case('Recordatorios')
    proposal['ModelParms']['Reminder']['Hora'] = ''
    previous = turn(cls, api, proposal, 'el 15-01-2099')['agent_state']
    edit = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Hora': '10:00', 'Texto': 'hoy toca revisar el silo'}}}
    result = turn(cls, api, edit, 'A las 10:00, con el texto “hoy toca revisar el silo”', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CONFIRM'
    assert result['agent_state']['ModelParms']['Reminder']['Texto'] == 'hoy toca revisar el silo'
    create.assert_not_called()


def test_consulta_del_extractor_invalida_confirmacion():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    query = {'ModelName': 'Recordatorios', 'ModelParms': {'Estado': 'REM_INFO_LIST', 'Reminder': {}}}
    result = turn(cls, api, query, '¿Hay alguna alarma programada?', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'
    turn(cls, api, {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {}}}, 'sí', result['agent_state'])
    create.assert_not_called()


def test_correccion_relativa_de_fecha_no_reutiliza_fecha_vieja():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Hora': '11:00'}}}
    result = turn(cls, api, edit, 'Mejor el próximo lunes a las 11:00', previous)
    reminder = result['agent_state']['ModelParms']['Reminder']
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'
    assert reminder['Fecha'] == ''
    assert reminder['Hora'] == '11:00'
    turn(cls, api, {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {}}}, 'sí', result['agent_state'])
    create.assert_not_called()


def test_correccion_relativa_con_hora_retirada_no_la_restaura():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Hora': ''}}}
    result = turn(cls, api, edit, 'Mejor el próximo lunes, pero borra la hora', previous)
    assert result['agent_state']['ModelParms']['Reminder']['Hora'] == ''
    date_only = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Fecha': '2099-01-16'}}}
    result = turn(cls, api, date_only, 'el 16-01-2099', result['agent_state'])
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'
    create.assert_not_called()


@pytest.mark.parametrize('as_previous', [False, True])
def test_unicode_defectuoso_de_pedido_no_rompe(as_previous):
    cls, api, proposal, create = setup_case('PedidoPienso')
    previous = None
    if as_previous:
        previous = turn(cls, api, proposal, 'prepara')['agent_state']
        previous['ModelParms']['Pedido'][0]['Observaciones'] = '\ud800'
    else:
        proposal['ModelParms']['Pedido'][0]['Observaciones'] = '\ud800'
    result = turn(cls, api, proposal, 'prepara', previous)
    create.assert_not_called()
    result['reply'].encode('utf-8')


def test_consulta_de_pedidos_invalida_confirmacion():
    cls, api, proposal, create = setup_case('PedidoPienso')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    query = {'ModelName': 'PedidoPienso', 'ModelParms': {'Estado': 'PP_INFO_FARMS'}}
    result = turn(cls, api, query, '¿Hay alguna granja disponible?', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CAPTURE'
    turn(cls, api, {'ModelName': 'PedidoPienso', 'ModelParms': {}}, 'sí', result['agent_state'])
    create.assert_not_called()


@pytest.mark.parametrize('echo', ['01', '1', 'uno'])
def test_lote_automatico_no_pasa_a_eleccion_por_un_eco_del_llm(echo):
    cls, api, proposal, create = setup_case('PedidoPienso')
    proposal['ModelParms']['Pedido'][0].pop('LoteGranja')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    lots = api['get_farm_lots'].return_value
    lots['lots'].append({'Granja': '0009', 'Lote': '07', 'Estado': True})
    lots['count'] = 2
    echo_proposal = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'LoteGranja': echo}]}}
    result = turn(cls, api, echo_proposal, 'sí', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CAPTURE'
    create.assert_not_called()


def test_alias_numerico_y_nombre_exacto_de_otra_granja_son_ambiguos():
    cls, api, proposal, create = setup_case('PedidoPienso')
    farms = api['get_farms'].return_value
    farms['farms'].append({'Granja': '0040', 'Nombre': 'Nueve', 'TipoGranja': 'MADRES', 'Vigente': True})
    farms['count'] = 2
    proposal['ModelParms']['Pedido'][0]['Granja'] = 'Nueve'
    result = turn(cls, api, proposal, 'prepara')['agent_state']
    assert result['ModelParms']['Estado'] == 'PP_CAPTURE'
    assert '0009' in result['Message_text'] and '0040' in result['Message_text']
    create.assert_not_called()


def _api_dos_granjas():
    cls, api, proposal, create = setup_case('PedidoPienso')
    farm = api['get_farm'].return_value['farm']
    other = {**farm, 'Granja': '0040', 'Nombre': 'Sur'}
    api['get_farms'].return_value = {'count': 2, 'farms': [farm, other]}
    api['get_farm'].side_effect = lambda code: {'farm': farm if code == '0009' else other}
    api['get_farm_lots'].side_effect = lambda code: {'count': 2, 'lots': [
        {'Granja': code, 'Lote': '01', 'Estado': True}, {'Granja': code, 'Lote': '07', 'Estado': True}]}
    api['get_farm_silos'].side_effect = lambda code: {'count': 1, 'silos': [{'Granja': code, 'Silo': 1, 'Capacidad': 15000}]}
    api['get_farm_program'].side_effect = lambda code: {'program': {'farm': {'Granja': code}, 'program_type': 'MADRES', 'rows': [{'Granja': code, 'Pienso': 'M-01', 'Silo': 1}]}}
    return cls, api, proposal, create


def test_cambio_de_granja_no_reutiliza_lote_elegido_en_la_anterior():
    cls, api, proposal, create = _api_dos_granjas()
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'Granja': '0040'}]}}
    result = turn(cls, api, edit, 'Cambia la granja a 0040', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CAPTURE'
    result = turn(cls, api, {'ModelName': 'PedidoPienso', 'ModelParms': {}}, 'sí', result['agent_state'])
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CAPTURE'
    create.assert_not_called()


def test_alias_de_la_misma_granja_conserva_su_lote_elegido():
    cls, api, proposal, create = _api_dos_granjas()
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'Granja': 'granja 9'}]}}
    result = turn(cls, api, edit, 'La misma granja nueve', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CONFIRM'
    assert result['agent_state']['ModelParms']['Pedido'][0]['LoteGranja'] == '01'
    create.assert_not_called()


def test_cambio_de_fecha_automatica_antes_de_procesar_se_conserva_en_resumen():
    cls, api, proposal, create = setup_case('PedidoPienso')
    proposal['ModelParms']['Pedido'][0].pop('FechaPedido')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    agent = cls({'user_text': 'sí', 'previous_state': previous}, api)
    agent.set_llm_response({'ModelName': 'PedidoPienso', 'ModelParms': {}})
    agent.validateResponse()
    assert agent.chatGPTResponse['ModelParms']['Estado'] == 'PP_CREATE'
    agent.chatGPTResponse['ModelParms']['Pedido'][0]['FechaPedido'] = '20990120'
    agent.processResponse()
    result = agent.build_result()['agent_state']['ModelParms']
    assert result['Estado'] == 'PP_CONFIRM'
    assert result['Pedido'][0]['FechaPedido'] == '20990120'
    create.assert_not_called()


def test_hora_dentro_de_texto_no_cambia_hora_de_programacion():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Texto': 'llamar a las 17:00'}}}
    result = turn(cls, api, edit, 'Mejor el próximo lunes, con el texto llamar a las 17:00', previous)
    assert result['agent_state']['ModelParms']['Reminder']['Hora'] == '10:00'
    assert result['agent_state']['ModelParms']['Reminder']['Texto'] == 'llamar a las 17:00'
    create.assert_not_called()


@pytest.mark.parametrize('lote,expected', [('', 'PP_CAPTURE'), ('07', 'PP_CONFIRM')])
def test_retirar_o_cambiar_lote_explicito_invalida_resumen(lote, expected):
    cls, api, proposal, create = _api_dos_granjas()
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'LoteGranja': lote}]}}
    result = turn(cls, api, edit, 'sí', previous)
    assert result['agent_state']['ModelParms']['Estado'] == expected
    create.assert_not_called()


def test_correccion_con_varias_horas_pide_aclaracion_no_restaura_anterior():
    cls, api, proposal, create = setup_case('Recordatorios')
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'Recordatorios', 'ModelParms': {'Reminder': {'Hora': '11:00'}}}
    result = turn(cls, api, edit, 'Mejor el próximo lunes a las 11:00 en vez de las 10:00', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'REM_CAPTURE'
    assert result['agent_state']['ModelParms']['Reminder']['Hora'] == ''
    create.assert_not_called()


def test_cambio_de_granja_con_lote_repetido_tambien_exige_eleccion():
    cls, api, proposal, create = _api_dos_granjas()
    previous = turn(cls, api, proposal, 'prepara')['agent_state']
    edit = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'Granja': '0040', 'LoteGranja': '01'}]}}
    result = turn(cls, api, edit, 'Cambia la granja a 0040', previous)
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CAPTURE'
    assert not result['agent_state']['ModelParms']['Pedido'][0].get('LoteGranja')
    create.assert_not_called()
    chosen = {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': [{'LoteGranja': '07'}]}}
    result = turn(cls, api, chosen, 'Lote 07', result['agent_state'])
    assert result['agent_state']['ModelParms']['Estado'] == 'PP_CONFIRM'
    assert result['agent_state']['ModelParms']['Pedido'][0]['LoteGranja'] == '07'
    create.assert_not_called()
