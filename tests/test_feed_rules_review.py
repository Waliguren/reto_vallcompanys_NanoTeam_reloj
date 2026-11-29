"""Casos independientes de umbrales agregados y resolución oficial de pedidos."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from PedidoPienso.PedidoPiensoAgent import PedidoPiensoAgent


def scenario(real=4000, medicated=False):
    farm = {'Granja': '0001', 'Nombre': 'Granja Norte', 'TipoGranja': 'ENGORDE', 'Vigente': True}
    rows = [{'Granja': '0001', 'Pienso': f'P-{stage}', 'Descripcion': f'Etapa {stage}',
             'Etapa': stage, 'Prevista': 10000, 'Real': real if stage == 1 else 0,
             'DesvioInf': 10, 'Desvio': 20} for stage in (1, 2, 3)]
    feeds = [{'Pienso': f'P-{stage}', 'Descripcion': f'Etapa {stage}', 'Etapa': stage,
              'Principal': True, 'Medicado': medicated and stage == 3} for stage in (1, 2, 3)]
    api = {
        'get_farms': Mock(return_value={'farms': [farm]}),
        'get_farm': Mock(return_value={'farm': farm}),
        'get_farm_lots': Mock(return_value={'lots': [{'Granja': '0001', 'Lote': '01', 'Estado': True}]}),
        'get_farm_silos': Mock(return_value={'silos': [{'Granja': '0001', 'Silo': 1, 'Capacidad': 40000}]}),
        'get_farm_program': Mock(return_value={'program': {'program_type': 'ENGORDE', 'farm': farm, 'rows': rows}}),
        'get_piensos': Mock(return_value={'piensos': feeds}),
        'create_pedido': Mock(return_value={'pedido': {'pedido_id': 31}}),
    }
    for helper, key in [('get_farms', 'farms'), ('get_farm_lots', 'lots'), ('get_farm_silos', 'silos'), ('get_piensos', 'piensos')]:
        api[helper].return_value['count'] = len(api[helper].return_value[key])
    return api, rows


def validate(api, lines):
    proposal = {'ModelName': 'PedidoPienso', 'ModelParms': {'Estado': 'PP_CREATE', 'Validado': 'Si', 'Pedido': [{
        'Granja': '0001', 'LoteGranja': '01', 'FechaPedido': '20990115', 'Observaciones': '',
        'Lineas': [{'Pienso': feed, 'LineasPienso': [{'Kilos': kilos, 'Silo': '1'}]} for feed, kilos in lines]}]}}
    agent = PedidoPiensoAgent({'user_text': 'Prepara este pedido'}, api)
    agent.set_llm_response(deepcopy(proposal))
    agent.validateResponse()
    agent.processResponse()
    api['create_pedido'].assert_not_called()
    return agent.build_result()['agent_state']['ModelParms']['Estado']


@pytest.mark.parametrize('lines', [[('P-1', 5000), ('P-2', 5000)], [('P-2', 5000), ('P-1', 5000)]])
def test_minimo_alcanzado_por_el_pedido_independiente_del_orden(lines):
    api, _ = scenario(real=4000)
    assert validate(api, lines) == 'PP_CONFIRM'


def test_un_kilo_por_debajo_del_minimo_impide_pasaje():
    api, _ = scenario(real=3999)
    assert validate(api, [('P-1', 5000), ('P-2', 5000)]) == 'PP_CAPTURE'


@pytest.mark.parametrize('real,expected', [(7000, 'PP_CONFIRM'), (7001, 'PP_CAPTURE')])
def test_maximo_inclusivo_con_consumo_proyectado(real, expected):
    api, _ = scenario(real=real)
    assert validate(api, [('P-1', 5000)]) == expected


def test_etapa_siguiente_permitida_si_el_minimo_ya_se_alcanzo():
    api, _ = scenario(real=9000)
    assert validate(api, [('P-2', 5000)]) == 'PP_CONFIRM'


def test_no_saltar_etapa_intermedia_sin_consumo_minimo():
    api, _ = scenario(real=9000)
    assert validate(api, [('P-3', 5000)]) == 'PP_CAPTURE'


def test_varias_etapas_con_minimos_cubiertos_en_el_pedido():
    api, _ = scenario(real=4000)
    assert validate(api, [('P-3', 5000), ('P-2', 9000), ('P-1', 5000)]) == 'PP_CONFIRM'


def test_etapa_actual_es_la_mayor_con_real_positivo():
    api, rows = scenario(real=9000)
    rows[1]['Real'] = 1
    assert validate(api, [('P-1', 5000)]) == 'PP_CAPTURE'


def test_ultima_etapa_rechaza_medicado():
    api, rows = scenario(real=9000, medicated=True)
    rows[1]['Real'] = 9000
    rows[2]['Real'] = 1000
    assert validate(api, [('P-3', 5000)]) == 'PP_CAPTURE'


@pytest.mark.parametrize('kilos', ['NaN', 'Infinity', True, -5000, 0])
def test_kilos_malformados_no_crean(kilos):
    api, _ = scenario()
    assert validate(api, [('P-1', kilos)]) == 'PP_CAPTURE'


def test_codigo_de_pienso_sin_separador_se_resuelve_si_es_unico():
    api, _ = scenario()
    assert validate(api, [('P1', 5000)]) == 'PP_CONFIRM'


def test_etapa_intermedia_con_minimo_cero_no_exige_kilos_inventados():
    api, rows = scenario(real=9000)
    rows[1]['Prevista'] = 0
    assert validate(api, [('P-3', 5000)]) == 'PP_CONFIRM'
