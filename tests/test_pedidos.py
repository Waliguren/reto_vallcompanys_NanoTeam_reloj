from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from PedidoPienso.PedidoPiensoAgent import PedidoPiensoAgent


AHORA = datetime(2027, 1, 5, 23, 30, tzinfo=timezone.utc)
OMITIDA = object()


@pytest.fixture(autouse=True)
def reloj_fijo(monkeypatch):
    monkeypatch.setattr(PedidoPiensoAgent, '_now', staticmethod(lambda: AHORA))


def lista(clave, filas):
    return {'count': len(filas), clave: filas}


def granja(codigo, nombre, circuito='MADRES', vigente=True):
    return {'Granja': codigo, 'Nombre': nombre, 'TipoGranja': circuito, 'Vigente': vigente, 'Localidad': 'Pruebas'}


def lote(codigo, activo=True, granja_codigo='0009'):
    return {'Granja': granja_codigo, 'Lote': codigo, 'Estado': activo,
            'FechaEntrada': '2027-01-01T08:00:00', 'Cantidad': 8}


def pienso(codigo, nombre, etapa=None, principal=True, medicado=False):
    return {'Pienso': codigo, 'Descripcion': nombre, 'Etapa': etapa, 'Principal': principal, 'Medicado': medicado}


def etapa(n, codigo, prevista, real=0, inferior=20, superior=20):
    return {'Granja': '0009', 'Etapa': n, 'Pienso': codigo, 'Descripcion': codigo,
            'Prevista': prevista, 'Real': real, 'DesvioInf': inferior, 'Desvio': superior}


@pytest.fixture
def brain():
    actual = granja('0009', 'Los Olivos')
    filas = [
        {'Granja': '0009', 'Pienso': codigo, 'Silo': silo, 'Descripcion': codigo}
        for codigo, silo in [('PM-10', 1), ('PM-10', 2), ('PM-11', 1), ('PM-11', 3)]
    ]
    return {
        'get_farms': Mock(return_value=lista('farms', [actual, granja('0040', 'Las Encinas', vigente=False)])),
        'get_farm': Mock(return_value={'farm': deepcopy(actual)}),
        'get_farm_lots': Mock(return_value=lista('lots', [lote('03'), lote('02', False)])),
        'get_farm_silos': Mock(return_value=lista('silos', [
            {'Granja': '0009', 'Silo': n, 'Capacidad': 30000} for n in (1, 2, 3)
        ])),
        'get_piensos': Mock(return_value=lista('piensos', [
            pienso('PM-10', 'Lactación'), pienso('PM-11', 'Gestación'),
            pienso('CC-21', 'Iniciación', 1), pienso('CC-31', 'Crecimiento engorde', 2),
            pienso('CC-32', 'Crecimiento secundario', 2, principal=False),
            pienso('CC-33', 'Crecimiento alternativo', 2), pienso('CC-41', 'Acabado', 3),
        ])),
        'get_farm_program': Mock(return_value={'program': {'farm': '0009', 'program_type': 'MADRES', 'rows': filas}}),
        'create_pedido': Mock(return_value={'pedido': {'pedido_id': 42}}),
    }


@pytest.fixture
def engorde(brain):
    brain['get_farms'].return_value['farms'][0]['TipoGranja'] = 'ENGORDE'
    brain['get_farm'].return_value['farm']['TipoGranja'] = 'ENGORDE'
    brain['get_farm_program'].return_value = {'program': {
        'farm': {'Granja': '0009'}, 'program_type': 'ENGORDE',
        'rows': [etapa(1, 'CC-21', 25000, 12700, 25, 40), etapa(2, 'CC-31', 10000), etapa(3, 'CC-41', 20000)],
    }}
    return brain


def linea(codigo, kilos, silo='1'):
    return {'Pienso': codigo, 'LineasPienso': [{'Kilos': kilos, 'Silo': silo}]}


def pedido(**cambios):
    return {'Granja': '0009', 'Lineas': [linea('PM-10', 5000)], **cambios}


def propuesta(*pedidos):
    return {'ModelName': 'PedidoPienso', 'ModelParms': {'Pedido': list(pedidos)}}


def agente(brain, mensaje, previo=None, llm=OMITIDA):
    control = PedidoPiensoAgent({'user_text': mensaje, 'previous_state': previo}, brain)
    control.set_llm_response({} if llm is OMITIDA else llm)
    return control


def turno(brain, mensaje, previo=None, llm=OMITIDA):
    control = agente(brain, mensaje, previo, llm)
    control.validateResponse()
    control.processResponse()
    return control.build_result()


def parms(resultado):
    return resultado['agent_state']['ModelParms']


def resumen(brain, datos=None):
    resultado = turno(brain, 'Quiero pedir pienso', llm=propuesta(pedido() if datos is None else datos))
    assert parms(resultado)['Estado'] == 'PP_CONFIRM', resultado['reply']
    assert parms(resultado)['Validado'] == 'Si'
    assert parms(resultado)['_confirmation_fingerprint']
    return resultado


def rechazo(brain, datos, texto):
    resultado = turno(brain, 'Confirmo', llm=propuesta(datos))
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert parms(resultado)['Validado'] == 'No'
    assert texto.lower() in resultado['reply'].lower()
    assert resultado['delete_conversation'] is False
    assert '_confirmation_fingerprint' not in parms(resultado)
    brain['create_pedido'].assert_not_called()
    return resultado


def test_captura_persistente_matching_y_envio_exacto(brain):
    primero = turno(brain, 'Granja nueve', llm=propuesta({'Granja': 'granja 9'}))
    assert parms(primero)['Estado'] == 'PP_CAPTURE'
    segundo = turno(brain, 'Lactación en dos silos y gestación al tres', primero['agent_state'], propuesta({
        'Lineas': [
            {'Pienso': 'Lactación', 'LineasPienso': [{'Silo': 'silo uno'}, {'Silo': 'silo dos'}]},
            linea('Gestación', 1500, 'tres'),
        ],
        'Observaciones': 'Entregar por la puerta norte',
    }))
    assert parms(segundo)['Estado'] == 'PP_CAPTURE'
    tercero = turno(brain, '6000 al primero y 3500 al segundo', segundo['agent_state'], propuesta({
        'Lineas': [{'LineasPienso': [{'Kilos': '6000'}, {'Kilos': '3500,5'}]}, {}],
    }))
    assert parms(tercero)['Estado'] == 'PP_CONFIRM'
    assert parms(tercero)['Pedido'][0]['FechaPedido'] == '20270106'
    for dato in ('0009', '03', '06/01/2027', 'PM-10', 'PM-11', '3500.5', 'puerta norte'):
        assert dato in tercero['reply'] and dato in tercero['voice_reply']
    brain['get_farms'].assert_called_with(vigente_only=False)
    for nombre in ('get_farm', 'get_farm_lots', 'get_farm_silos', 'get_farm_program'):
        brain[nombre].assert_called_with('0009')
    brain['get_piensos'].assert_called_with()
    brain['create_pedido'].assert_not_called()
    control = agente(brain, 'Sí, confirmo', tercero['agent_state'])
    control.validateResponse()
    assert parms(control.build_result())['Estado'] == 'PP_CREATE'
    brain['create_pedido'].assert_not_called()
    control.processResponse()
    control.processResponse()
    control.validateResponse()
    control.processResponse()
    creado = control.build_result()
    assert creado['delete_conversation'] is True
    assert creado['reply'] == creado['voice_reply'] == 'Pedido 42 creado.'
    assert parms(creado)['PedidoId'] == 42
    brain['create_pedido'].assert_called_once_with(
        granja='0009', fecha_pedido='20270106', lote_granja='03', observaciones='Entregar por la puerta norte',
        lines=[{'pienso': 'PM-10', 'kilos': 6000, 'silo': '1'},
               {'pienso': 'PM-10', 'kilos': 3500.5, 'silo': '2'},
               {'pienso': 'PM-11', 'kilos': 1500, 'silo': '3'}],
    )


@pytest.mark.parametrize('kilos', [5000, '5000.01', '26999.99', 27000])
def test_acepta_bordes_inclusivos(brain, kilos):
    esperado = float(kilos) if isinstance(kilos, str) else kilos
    inicial = resumen(brain, pedido(Lineas=[linea('PM-10', kilos)]))
    assert parms(inicial)['Pedido'][0]['Lineas'][0]['LineasPienso'][0]['Kilos'] == esperado
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('kilos', ['4999.99', '27000.01', 30000])
def test_rechaza_fuera_de_limites_sin_dividir(brain, kilos):
    rechazo(brain, pedido(Lineas=[linea('PM-10', kilos)]), '5000 y 27000')


@pytest.mark.parametrize('kilos', [
    0, -1, True, False, float('nan'), float('inf'), 'NaN', 'Infinity', '',
    'cinco o seis', '-cinco mil', 'cinco kilos de pienso', None,
])
def test_rechaza_kilos_invalidos_aunque_el_total_de_otras_lineas_alcance(brain, kilos):
    datos = pedido(Lineas=[linea('PM-10', 6000), linea('PM-11', kilos)])
    rechazo(brain, datos, 'kilos')


@pytest.mark.parametrize(('valor', 'kilos'), [
    ('cinco mil kilos', 5000), ('seis mil doscientos cincuenta', 6250),
    ('cinco coma cinco toneladas', 5500), ('5,5 t', 5500),
    ('5 000,25 kg', 5000.25), ('5.000,25 kilos', 5000.25), ('5.000 kg', 5000),
    ('5000.125 kg', 5000.125),
])
def test_normaliza_cantidades_dichas_con_unidades(brain, valor, kilos):
    inicial = resumen(brain, pedido(Lineas=[linea('PM-10', valor)]))
    assert parms(inicial)['Pedido'][0]['Lineas'][0]['LineasPienso'][0]['Kilos'] == kilos
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('exacto', ['5000.01', '4999.99'])
def test_suma_decimal_no_cae_fuera_del_limite_por_redondeo(brain, exacto):
    datos = pedido(Lineas=[linea('PM-10', exacto), linea('PM-11', '0.01')])
    resumen(brain, datos)
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('fecha', ['', '20270229', '2027-12-10', '20271301', '00000101'])
def test_fecha_explicita_debe_ser_valida(brain, fecha):
    rechazo(brain, pedido(FechaPedido=fecha), 'fecha de entrega válida')


def test_acepta_fecha_explicita_sin_ajuste_de_fin_de_semana(brain):
    # El 29 de febrero de 2020 fue sábado y el funcionamiento básico conserva la fecha.
    inicial = resumen(brain, pedido(FechaPedido='20200229'))
    turno(brain, 'Confirmar', inicial['agent_state'])
    assert brain['create_pedido'].call_args.kwargs['fecha_pedido'] == '20200229'


def test_rechaza_granja_inexistente_y_granja_no_vigente(brain):
    rechazo(brain, pedido(Granja='9999'), 'coincidencia fiable')
    brain['get_farm'].assert_not_called()
    brain['get_farm'].return_value = {'farm': granja('0040', 'Las Encinas', vigente=False)}
    rechazo(brain, pedido(Granja='0040'), 'no está vigente')
    brain['get_farm_lots'].assert_not_called()


def test_matching_por_nombre_aproximado_y_ambiguo(brain):
    resultado = resumen(brain, pedido(Granja='Granja los olivoss'))
    assert parms(resultado)['Pedido'][0]['Granja'] == '0009'
    brain['get_farms'].return_value = lista('farms', [granja('0009', 'Los Olivos'), granja('0019', 'Los Olivos')])
    brain['get_farm'].reset_mock()
    dudoso = rechazo(brain, pedido(Granja='los olivos'), 'opciones')
    assert '0009' in dudoso['reply'] and '0019' in dudoso['reply']
    brain['get_farm'].assert_not_called()


def test_alias_numerico_ambiguo_exige_codigo_literal(brain):
    brain['get_farms'].return_value = lista('farms', [granja('0009', 'Los Olivos'), granja('009', 'La Vega')])
    rechazo(brain, pedido(Granja='granja 9'), 'opciones')
    inicial = resumen(brain, pedido(Granja='0009'))
    assert parms(inicial)['Pedido'][0]['Granja'] == '0009'


@pytest.mark.parametrize('silo', ['al segundo', 'segundo silo', 'al dos', 'silo número dos'])
def test_resuelve_codigos_dictados_y_silos_ordinales(engorde, silo):
    inicial = resumen(engorde, pedido(
        Granja='granja cero cero cero nueve',
        Lineas=[linea('pienso ce ce veintiuno', 'tres toneladas', silo),
                linea('CC dos uno', 'dos mil kilos', 'silo número uno')],
    ))
    assert 'CC-21 3000 kg en silo 2, CC-21 2000 kg en silo 1' in inicial['reply']
    assert parms(inicial)['Pedido'][0]['Granja'] == '0009'
    engorde['create_pedido'].assert_not_called()


def test_fragmento_de_nombre_se_resuelve_solo_si_es_unico(brain):
    inicial = resumen(brain, pedido(Granja='para la granja Olivos'))
    assert parms(inicial)['Pedido'][0]['Granja'] == '0009'
    brain['get_farms'].return_value = lista('farms', [
        granja('0009', 'Los Olivos'), granja('0019', 'Olivos del Norte'),
    ])
    resultado = rechazo(brain, pedido(Granja='Olivos'), 'opciones')
    assert '0009' in resultado['reply'] and '0019' in resultado['reply']


def test_numero_dictado_no_se_corrige_con_matching_difuso(brain):
    catalogo = brain['get_piensos'].return_value
    catalogo['piensos'][0]['Descripcion'] = 'Lactación intensiva cinco'
    rechazo(brain, pedido(Lineas=[linea('Lactación intensiva seis', 5000)]), 'coincidencia fiable')


def test_pienso_dictado_pide_opciones_si_nombre_y_numero_colisionan(brain):
    catalogo = brain['get_piensos'].return_value
    catalogo['piensos'].extend([pienso('XP-10', 'Lactación intensiva'), pienso('PM-12', 'Lactación diez')])
    catalogo['count'] += 2
    resultado = rechazo(brain, pedido(Lineas=[linea('Lactación diez', 5000)]), 'opciones')
    assert all(codigo in resultado['reply'] for codigo in ('PM-10', 'XP-10', 'PM-12'))


def test_pienso_ambiguo_y_codigo_desconocido_no_se_imputan(brain):
    catalogo = brain['get_piensos'].return_value['piensos']
    catalogo[1]['Descripcion'] = catalogo[0]['Descripcion']
    resultado = rechazo(brain, pedido(Lineas=[linea('Lactación', 5000)]), 'opciones')
    assert 'PM-10' in resultado['reply'] and 'PM-11' in resultado['reply']
    rechazo(brain, pedido(Lineas=[linea('PM-12', 5000)]), 'coincidencia fiable')


def test_lotes_sin_activos_y_eleccion_explicita_con_varios(brain):
    brain['get_farm_lots'].return_value = lista('lots', [lote('02', False)])
    rechazo(brain, pedido(), 'no tiene lotes activos')
    brain['get_farm_lots'].return_value = lista('lots', [lote('03'), lote('07'), lote('02', False)])
    inicial = rechazo(brain, pedido(), 'opciones')
    assert '03' in inicial['reply'] and '07' in inicial['reply'] and '02' not in inicial['reply']
    rechazo(brain, pedido(LoteGranja='02'), 'opciones')
    elegido = turno(brain, 'El siete', inicial['agent_state'], propuesta({'LoteGranja': 'siete'}))
    assert parms(elegido)['Estado'] == 'PP_CONFIRM'
    turno(brain, 'Sí', elegido['agent_state'])
    assert brain['create_pedido'].call_args.kwargs['lote_granja'] == '07'


def test_un_lote_automatico_requiere_eleccion_si_aparece_otro(brain):
    inicial = resumen(brain)
    brain['get_farm_lots'].return_value = lista('lots', [lote('03'), lote('07')])
    eco = propuesta(parms(inicial)['Pedido'][0])
    resultado = turno(brain, 'Sí', inicial['agent_state'], eco)
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert '03' in resultado['reply'] and '07' in resultado['reply']
    brain['create_pedido'].assert_not_called()


def test_silo_fuera_de_granja_y_capacidad_agregada_inclusiva(brain):
    rechazo(brain, pedido(Lineas=[linea('PM-10', 5000, '9')]), 'silo')
    brain['get_farm_silos'].return_value['silos'][0]['Capacidad'] = 10000
    exacto = pedido(Lineas=[linea('PM-10', '6000.1'), linea('PM-11', '3999.9')])
    resumen(brain, exacto)
    rechazo(brain, pedido(Lineas=[linea('PM-10', '6000.1'), linea('PM-11', '3999.91')]), 'capacidad')
    brain['get_farm_silos'].return_value['silos'][0]['Granja'] = '9999'
    rechazo(brain, exacto, 'datos oficiales')


def test_madres_exige_pareja_de_programa_y_catalogo_sin_etapa(brain):
    rechazo(brain, pedido(Lineas=[linea('PM-10', 5000, '3')]), 'silo 3 de MADRES')
    rechazo(brain, pedido(Lineas=[linea('CC-21', 5000)]), 'MADRES')


@pytest.mark.parametrize('inverso', [False, True])
def test_engorde_minimo_inclusivo_con_kilos_del_pedido(engorde, inverso):
    lineas = [linea('CC-21', '3000.25'), linea('CC-21', '3049.75', '2'), linea('pienso crecimiento 31', 3000)]
    if inverso:
        lineas.reverse()
    inicial = resumen(engorde, pedido(Lineas=lineas))
    creado = turno(engorde, 'Adelante', inicial['agent_state'])
    assert creado['delete_conversation'] is True
    engorde['create_pedido'].assert_called_once()
    assert [item['pienso'] for item in engorde['create_pedido'].call_args.kwargs['lines']].count('CC-31') == 1


@pytest.mark.parametrize('fuente', ['programa', 'catalogo', 'ambas'])
def test_engorde_acepta_etapas_enteras_en_texto(engorde, fuente):
    if fuente in ('programa', 'ambas'):
        for fila in engorde['get_farm_program'].return_value['program']['rows']:
            fila['Etapa'] = str(fila['Etapa'])
    if fuente in ('catalogo', 'ambas'):
        for ficha in engorde['get_piensos'].return_value['piensos']:
            if ficha['Etapa'] is not None:
                ficha['Etapa'] = str(ficha['Etapa'])

    resumen(engorde, pedido(Lineas=[linea('CC-21', 6050), linea('CC-31', 5000)]))
    engorde['create_pedido'].assert_not_called()


@pytest.mark.parametrize('valor', ['0', '-1', '1.0', ' 1 ', '1_0', True, 1.0])
@pytest.mark.parametrize('fuente', ['programa', 'catalogo'])
def test_engorde_rechaza_etapas_invalidas(engorde, fuente, valor):
    if fuente == 'programa':
        fila = engorde['get_farm_program'].return_value['program']['rows'][0]
    else:
        catalogo = engorde['get_piensos'].return_value['piensos']
        fila = next(ficha for ficha in catalogo if ficha['Pienso'] == 'CC-21')
    fila['Etapa'] = valor

    rechazo(engorde, pedido(Lineas=[linea('CC-21', 5000)]), 'datos oficiales')


def test_engorde_acepta_formatos_del_backend_real(engorde):
    for silo in engorde['get_farm_silos'].return_value['silos']:
        silo['Silo'] = str(silo['Silo'])
    for fila in engorde['get_farm_program'].return_value['program']['rows']:
        fila['Etapa'] = str(fila['Etapa'])
        for campo in ('Prevista', 'Real', 'DesvioInf', 'Desvio'):
            fila[campo] = float(fila[campo])
    catalogo = engorde['get_piensos'].return_value
    ficha = next(fila for fila in catalogo['piensos'] if fila['Pienso'] == 'CC-32')
    catalogo['piensos'].append(dict(ficha, Etapa=3))
    catalogo['count'] += 1

    resumen(engorde, pedido(Lineas=[linea('CC-21', 6050), linea('CC-31', 5000)]))
    rechazo(engorde, pedido(Lineas=[linea('CC-32', 5000)]), 'secundarios')


def test_engorde_rechaza_fichas_duplicadas_con_datos_contradictorios(engorde):
    catalogo = engorde['get_piensos'].return_value
    ficha = next(fila for fila in catalogo['piensos'] if fila['Pienso'] == 'CC-32')
    catalogo['piensos'].append(dict(ficha, Etapa=3, Medicado=True))
    catalogo['count'] += 1

    rechazo(engorde, pedido(Lineas=[linea('CC-21', 5000)]), 'datos oficiales')


def test_engorde_rechaza_debajo_del_minimo_y_salto(engorde):
    rechazo(engorde, pedido(Lineas=[linea('CC-31', 5000), linea('CC-21', '6049.99')]), 'mínimo de la etapa 1')
    rechazo(engorde, pedido(Lineas=[linea('CC-41', 5000), linea('CC-21', 6050)]), 'mínimo de la etapa 2')
    filas = engorde['get_farm_program'].return_value['program']['rows']
    filas.pop(1)
    rechazo(engorde, pedido(Lineas=[linea('CC-41', 5000), linea('CC-21', 6050)]), 'falta la etapa intermedia 2')


def test_engorde_maximo_agregado_exacto_y_por_encima(engorde):
    engorde['get_farm_program'].return_value['program']['rows'][0]['Real'] = 33000
    maximo = [linea('CC-21', '1000.5'), linea('CC-21', '999.5', '2'), linea('CC-31', 3000)]
    resumen(engorde, pedido(Lineas=maximo))
    maximo[1]['LineasPienso'][0]['Kilos'] = '999.51'
    rechazo(engorde, pedido(Lineas=maximo), 'máximo de la etapa 1')


def test_engorde_etapa_actual_y_pienso_de_referencia(engorde):
    filas = engorde['get_farm_program'].return_value['program']['rows']
    filas[1]['Real'] = 1000
    rechazo(engorde, pedido(Lineas=[linea('CC-21', 5000)]), 'ya está en la etapa 2')
    rechazo(engorde, pedido(Lineas=[linea('CC-33', 5000)]), 'programa de esta granja')
    rechazo(engorde, pedido(Lineas=[linea('CC-32', 5000)]), 'secundarios')
    rechazo(engorde, pedido(Lineas=[linea('PM-10', 5000)]), 'programa de esta granja')
    filas[0]['Real'] = filas[1]['Real'] = 0
    resumen(engorde, pedido(Lineas=[linea('CC-21', 5000)]))
    rechazo(engorde, pedido(Lineas=[linea('CC-31', 5000)]), 'mínimo de la etapa 1')


def test_quitar_pienso_anterior_corrige_el_borrador_sin_decision_del_modelo(engorde):
    engorde['get_farm_program'].return_value['program']['rows'][1]['Real'] = 1000
    datos = pedido(Lineas=[linea('CC21', 5000), linea('CC-31', 5000)])
    anterior = rechazo(engorde, datos, 'el borrador aún incluye CC-21')
    assert 'granja 0009' in anterior['reply']
    assert 'cámbialo por CC-31' in anterior['reply']

    resultado = turno(engorde, 'Quita CC-21, por favor.', anterior['agent_state'], propuesta(datos))
    assert parms(resultado)['Estado'] == 'PP_CONFIRM'
    assert parms(resultado)['Pedido'][0]['Lineas'] == [linea('CC-31', 5000)]
    engorde['create_pedido'].assert_not_called()


def test_empezar_de_cero_descarta_todo_el_borrador_y_su_confirmacion(brain):
    anterior = resumen(brain)
    resultado = turno(brain, 'Empecemos de cero.', anterior['agent_state'], propuesta(pedido()))
    assert parms(resultado)['Pedido'] == []
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert 'para qué granja' in resultado['reply'].lower()
    assert '_confirmation_fingerprint' not in parms(resultado)
    brain['create_pedido'].assert_not_called()


def test_engorde_permite_pasar_si_el_consumo_real_ya_alcanza_minimo(engorde):
    filas = engorde['get_farm_program'].return_value['program']['rows']
    filas[0]['Real'] = 18750
    resumen(engorde, pedido(Lineas=[linea('CC-31', 5000)]))


def test_engorde_ultima_etapa_rechaza_medicado_incluso_si_se_pide_junto_con_la_anterior(engorde):
    filas = engorde['get_farm_program'].return_value['program']['rows']
    filas[1]['Real'] = 7500
    catalogo = engorde['get_piensos'].return_value['piensos']
    catalogo[-1]['Medicado'] = True
    datos = pedido(Lineas=[linea('CC-31', 500), linea('CC-41', 4500)])
    rechazo(engorde, datos, 'última etapa')
    catalogo[-1]['Medicado'] = False
    resumen(engorde, datos)


@pytest.mark.parametrize('campos', [
    {'Lineas': []}, {'Lineas': [{}]}, {'Lineas': [{'Pienso': 'PM-10', 'LineasPienso': []}]},
    {'Lineas': [linea('PM-10', 5000, '')]}, {'Granja': ''},
])
def test_pedido_incompleto_se_mantiene_en_captura(brain, campos):
    resultado = turno(brain, 'Sí', llm=propuesta(pedido(**campos)))
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert resultado['delete_conversation'] is False
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('malformada', [
    None, [], '{json roto', {'ModelName': 'Recordatorios'}, {'ModelParms': []},
    {'ModelParms': {'Estado': []}}, {'ModelParms': {'Estado': 'INVENTADO'}},
    {'ModelParms': {'Pedido': {}}}, propuesta(None), propuesta(pedido(), pedido(Granja='0040')),
    propuesta({'Granja': ['0009', '0040']}), propuesta({'Lineas': [False]}),
    propuesta({'Lineas': [{'LineasPienso': [None]}]}),
])
def test_propuesta_malformada_no_sobrescribe_borrador_ni_crea(brain, malformada):
    datos = pedido(Observaciones='Puerta norte')
    inicial = resumen(brain, datos)
    resultado = turno(brain, 'Sí', inicial['agent_state'], malformada)
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert parms(resultado)['Pedido'] == [datos]
    assert resultado['agent_state']['ModelName'] == 'PedidoPienso'
    brain['create_pedido'].assert_not_called()


def test_llm_no_decide_creacion_ni_introduce_permisos_huellas_o_recibos(brain):
    inicial = resumen(brain)
    falso = propuesta(pedido())
    falso['ModelParms'].update(Estado='PP_CREATE', Validado='Si', PedidoId=99, permiso=True)
    for campo in ('_confirmation_fingerprint', '_validation_fingerprint', '_pedido_draft'):
        falso['ModelParms'][campo] = parms(inicial)[campo]
    falso['ModelParms']['_uncertain_creation_fingerprints'] = ['0' * 64]
    falso['Message_text'] = 'Pedido 99 creado.'
    resultado = turno(brain, 'Sí', llm=falso)
    assert parms(resultado)['Estado'] == 'PP_CONFIRM'
    assert 'permiso' not in parms(resultado) and 'PedidoId' not in parms(resultado)
    assert '_uncertain_creation_fingerprints' not in parms(resultado)
    assert resultado['reply'] != falso['Message_text']
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('mensaje', ['No', 'Creo que sí', 'Sí pero cambia los kilos', 'No quiero salir'])
def test_confirmacion_debe_ser_explicita(brain, mensaje):
    inicial = resumen(brain)
    resultado = turno(brain, mensaje, inicial['agent_state'], {'ModelParms': {'Estado': 'PP_CREATE'}})
    assert parms(resultado)['Estado'] == 'PP_CONFIRM'
    assert resultado['delete_conversation'] is False
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize('cambio', [
    {'Observaciones': 'Cambio de acceso'}, {'Observaciones': ''}, {'FechaPedido': '20270211'},
    {'Lineas': [{'LineasPienso': [{'Kilos': 5100}]}]},
])
def test_correccion_invalida_el_resumen_incluso_si_el_texto_confirma(brain, cambio):
    inicial = resumen(brain, pedido(Observaciones='Puerta norte'))
    revisado = turno(brain, 'Sí', inicial['agent_state'], propuesta(cambio))
    assert parms(revisado)['Estado'] == 'PP_CONFIRM'
    assert parms(revisado)['_confirmation_fingerprint'] != parms(inicial)['_confirmation_fingerprint']
    brain['create_pedido'].assert_not_called()
    turno(brain, 'Confirmo', revisado['agent_state'])
    brain['create_pedido'].assert_called_once()


def test_vaciar_un_dato_explicito_persiste_y_vuelve_a_captura(brain):
    inicial = resumen(brain, pedido(FechaPedido='20270112'))
    correccion = turno(brain, 'Quita la fecha', inicial['agent_state'], propuesta({'FechaPedido': ''}))
    resultado = turno(brain, 'Sí', correccion['agent_state'])
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert parms(resultado)['Pedido'][0]['FechaPedido'] == ''
    assert parms(resultado)['Pedido'][0]['Lineas'] == pedido()['Lineas']
    brain['create_pedido'].assert_not_called()


def test_huella_previa_invalida_si_los_datos_de_brain_cambiaron(brain):
    inicial = resumen(brain, pedido(Observaciones='Norte'))
    previo = deepcopy(inicial['agent_state'])
    previo['ModelParms']['Pedido'][0]['Observaciones'] = 'Sur'
    restaurado = turno(brain, 'Sí', previo, propuesta({'Observaciones': 'Norte'}))
    assert parms(restaurado)['Estado'] == 'PP_CONFIRM'
    assert 'Norte' in restaurado['reply']
    brain['create_pedido'].assert_not_called()


def test_copias_profundas_de_propuesta_estado_y_resultado(brain):
    inicial = resumen(brain, pedido(Observaciones='Norte'))
    previo = inicial['agent_state']
    llm = propuesta({'Lineas': [{'LineasPienso': [{'Kilos': 6000}]}]})
    control = agente(brain, 'Corrige los kilos', previo, llm)
    previo['ModelParms']['_pedido_draft']['Observaciones'] = 'Cambio externo'
    llm['ModelParms']['Pedido'][0]['Lineas'][0]['LineasPienso'][0]['Kilos'] = 6200
    copia_previa, copia_llm = deepcopy(previo), deepcopy(llm)
    control.validateResponse()
    resultado = control.build_result()
    assert 'Norte' in resultado['reply'] and '6000' in resultado['reply']
    parms(resultado)['Pedido'][0]['Observaciones'] = 'Cambio del resultado'
    assert parms(control.build_result())['Pedido'][0]['Observaciones'] == 'Norte'
    assert previo == copia_previa and llm == copia_llm


def test_process_response_directo_no_crea_aunque_el_estado_diga_create(brain):
    inicial = resumen(brain)
    previo = inicial['agent_state']
    previo['ModelParms']['Estado'] = 'PP_CREATE'
    control = agente(brain, 'Confirmo', previo, previo)
    control.chatGPTResponse = deepcopy(previo)
    control.processResponse()
    control.createPedido(previo['ModelParms']['Pedido'][0])
    brain['create_pedido'].assert_not_called()
    assert control.build_result()['delete_conversation'] is False


def test_capacidad_revalidada_justo_antes_de_crear(brain):
    inicial = resumen(brain)
    control = agente(brain, 'Sí', inicial['agent_state'])
    control.validateResponse()
    assert parms(control.build_result())['Estado'] == 'PP_CREATE'
    brain['get_farm_silos'].return_value['silos'][0]['Capacidad'] = 4999
    control.processResponse()
    resultado = control.build_result()
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert 'capacidad' in resultado['reply']
    brain['create_pedido'].assert_not_called()


def test_cambio_oficial_valido_obliga_a_confirmar_otra_vez(brain):
    inicial = resumen(brain)
    control = agente(brain, 'Sí', inicial['agent_state'])
    control.validateResponse()
    brain['get_farm_silos'].return_value['silos'][0]['Capacidad'] = 6000
    control.processResponse()
    actualizado = control.build_result()
    assert parms(actualizado)['Estado'] == 'PP_CONFIRM'
    brain['create_pedido'].assert_not_called()
    turno(brain, 'Sí', actualizado['agent_state'])
    brain['create_pedido'].assert_called_once()


def test_cambio_de_fecha_automatica_entre_validar_y_crear(brain, monkeypatch):
    inicial = resumen(brain)
    control = agente(brain, 'Sí', inicial['agent_state'])
    control.validateResponse()
    manana = datetime(2027, 1, 6, 23, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(PedidoPiensoAgent, '_now', staticmethod(lambda: manana))
    control.processResponse()
    actualizado = control.build_result()
    assert parms(actualizado)['Estado'] == 'PP_CONFIRM'
    assert '07/01/2027' in actualizado['reply']
    brain['create_pedido'].assert_not_called()


@pytest.mark.parametrize(('helper', 'respuesta'), [
    ('get_farms', {'count': 1, 'farms': []}), ('get_farm', {'farm': []}),
    ('get_farm_lots', lista('lots', [lote('03', 1)])), ('get_farm_silos', {'count': 1, 'silos': [None]}),
    ('get_piensos', lista('piensos', [{'Pienso': 'PM-10'}])),
    ('get_farm_program', {'program': {'farm': '0009', 'program_type': 'ENGORDE', 'rows': []}}),
    ('get_farm_program', TimeoutError('sin respuesta')),
])
def test_catalogo_malformado_o_error_de_consulta_rechaza(brain, helper, respuesta):
    if isinstance(respuesta, Exception):
        brain[helper].side_effect = respuesta
    else:
        brain[helper].return_value = respuesta
    rechazo(brain, pedido(), 'datos oficiales')


@pytest.mark.parametrize('respuesta', [TimeoutError(), None, [], {}, {'pedido': []}, {'pedido': {}},
                                      {'pedido': {'pedido_id': True}}, {'pedido': {'pedido_id': '42'}},
                                      {'pedido': {'pedido_id': 0}}])
def test_creacion_incierta_no_anuncia_exito_ni_reintenta_el_mismo_efecto(brain, respuesta):
    if isinstance(respuesta, Exception):
        brain['create_pedido'].side_effect = respuesta
    else:
        brain['create_pedido'].return_value = respuesta
    inicial = resumen(brain, pedido(Lineas=[linea('PM-10', 5000), linea('PM-11', 1000)]))
    resultado = turno(brain, 'Confirmo', inicial['agent_state'])
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert resultado['delete_conversation'] is False
    assert 'comprueba' in resultado['reply'].lower()
    assert 'PedidoId' not in parms(resultado) and '_confirmation_fingerprint' not in parms(resultado)
    assert len(parms(resultado)['_uncertain_creation_fingerprints']) == 1
    llm = propuesta({'Lineas': [linea('PM-11', 1000), linea('PM-10', 3000), linea('PM-10', 2000)]})
    llm['ModelParms']['_uncertain_creation_fingerprints'] = []
    despues = turno(brain, 'Sí', resultado['agent_state'], llm)
    assert parms(despues)['Estado'] == 'PP_CAPTURE'
    assert 'comprueba' in despues['reply'].lower()
    brain['create_pedido'].assert_called_once()


@pytest.mark.parametrize('estado', sorted(PedidoPiensoAgent.VALID_STATES))
def test_salida_prioritaria_en_cualquier_estado(brain, estado):
    inicial = resumen(brain)
    inicial['agent_state']['ModelParms']['Estado'] = estado
    resultado = turno(brain, 'Salir', inicial['agent_state'], None)
    assert parms(resultado)['Estado'] == 'PP_EXIT'
    assert resultado['delete_conversation'] is True
    brain['create_pedido'].assert_not_called()


def test_consulta_opcional_no_crea_ni_cierra(brain):
    inicial = resumen(brain)
    resultado = turno(brain, '¿Qué silos tiene la granja?', inicial['agent_state'])
    assert parms(resultado)['Estado'] == 'PP_CAPTURE'
    assert 'capacidad máxima' in resultado['reply'].lower()
    assert resultado['delete_conversation'] is False
    brain['create_pedido'].assert_not_called()


def test_consultas_de_catalogo_y_granjas_no_hacen_pedidos(brain):
    assert '0009' in turno(brain, '¿Qué granjas hay?')['reply']
    assert '0040' not in turno(brain, '¿Qué granjas hay?')['reply']
    assert 'PM-10' in turno(brain, 'Lista los piensos')['reply']
    brain['create_pedido'].assert_not_called()


def test_voz_de_listas_conserva_detalle_en_pantalla_sin_leerlo_todo(brain):
    farms = brain['get_farms'].return_value
    farms['farms'].extend([granja('0010', 'Los Pinos'), granja('0011', 'La Font')])
    farms['count'] += 2
    resultado = turno(brain, '¿Qué granjas hay?')
    assert '0011 La Font' in resultado['reply']
    assert '3 granjas' in resultado['voice_reply']
    assert 'La Font' not in resultado['voice_reply']

    catalogo = turno(brain, 'Lista los piensos')
    assert 'PM-11' in catalogo['reply']
    assert 'PM-11' not in catalogo['voice_reply']
    assert 'Dime la granja' in catalogo['voice_reply']


def test_voz_da_el_maximo_solicitado_y_abrevia_si_falta_el_silo(engorde):
    general = turno(engorde, 'Dime qué pienso puedo enviar a la granja 0009')
    assert 'silo 3' in general['reply']
    assert 'Dime el silo' in general['voice_reply']

    concreto = turno(engorde, 'Dime cuánto puedo enviar de pienso a la granja 0009 en el silo 1')
    assert concreto['voice_reply'] == 'CC-21, hasta 22300 kilos.'
    engorde['create_pedido'].assert_not_called()


def test_consulta_de_madres_filtra_por_silo_y_respeta_capacidad(brain):
    llm = {'ModelName': 'PedidoPienso', 'ModelParms': {
        'Estado': 'PP_INFO_PROGRAM', 'Consulta': {'Granja': 'Los Olivos', 'Silo': 'dos'},
    }}
    resultado = turno(brain, '¿Qué puedo enviar al silo dos de Los Olivos?', llm=llm)
    assert 'PM-10: silo 2, 27000 kg' in resultado['reply']
    assert 'PM-11' not in resultado['reply']
    brain['create_pedido'].assert_not_called()


def test_consulta_engorde_muestra_maximo_aplicable_a_un_pienso(engorde):
    resultado = turno(engorde, 'Dime cuánto puedo enviar de pienso a la granja 0009 en el silo 1')
    assert 'CC-21: silo 1, 22300 kg' in resultado['reply']
    assert 'CC-31' not in resultado['reply']
    engorde['create_pedido'].assert_not_called()


def test_historial_se_registra_solo_tras_recibo_y_permite_consultar_preferencias(brain, tmp_path):
    from PedidoPienso.history import PedidoHistory

    historial = PedidoHistory(tmp_path / 'pedidos.sqlite3', 'raton3')
    brain.update(record_pedido=historial.record, pedido_history=historial.summary)
    inicial = resumen(brain, pedido(Lineas=[linea('PM-10', 2500), linea('PM-10', 2500, '2')]))
    assert historial.summary()['total'] == 0
    turno(brain, 'Sí, confirmo', inicial['agent_state'])
    historial.record(42, '0009', '20270106', [{'pienso': 'PM-10', 'kilos': 5000}])

    assert 'Pedidos registrados: 1' in turno(brain, '¿Cuántos pedidos se han enviado?')['reply']
    assert '0009' in turno(brain, 'Preferencias de la granja 0009')['reply']
    assert 'PM-10: 1 pedido, 5000 kg' in turno(brain, 'Top piensos')['reply']
    assert '0009: PM-10 (1)' in turno(brain, 'Preferencias de cada granja')['reply']
    assert PedidoHistory(tmp_path / 'pedidos.sqlite3', 'otro').summary()['total'] == 0
    brain['create_pedido'].assert_called_once()


def test_contrato_http_con_cliente_flask_y_dobles(brain):
    """Comprueba el contrato JSON con un adaptador de prueba sin red."""
    from flask import Flask, jsonify, request

    app = Flask(__name__)
    app.config.update(TESTING=True)
    llm = Mock(side_effect=[propuesta(pedido()), {}])

    @app.post('/agent')
    def agent():
        payload = request.get_json()
        control = PedidoPiensoAgent(payload, brain, logger=app.logger)
        control.set_llm_response(llm(payload))
        control.validateResponse()
        control.processResponse()
        return jsonify(control.build_result())

    with app.test_client() as cliente:
        primero = cliente.post('/agent', json={'user_text': 'Pide pienso'})
        assert primero.status_code == 200
        captura = primero.get_json()
        assert set(captura) == {'reply', 'voice_reply', 'delete_conversation', 'agent_state'}
        assert parms(captura)['Estado'] == 'PP_CONFIRM'
        brain['create_pedido'].assert_not_called()
        siguiente = cliente.post('/agent', json={'user_text': 'Sí', 'previous_state': captura['agent_state']})
        assert siguiente.status_code == 200
        creado = siguiente.get_json()
        assert creado['delete_conversation'] is True
        assert parms(creado)['PedidoId'] == 42
    brain['create_pedido'].assert_called_once()
