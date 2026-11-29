import math
import re
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from fractions import Fraction


_MINIMO, _MAXIMO = 5000, 27000
_CAMPOS_PEDIDO = ('Granja', 'FechaPedido', 'LoteGranja', 'Observaciones')


class PedidoInvalido(ValueError):
    """Error que se puede devolver al usuario durante la captura."""


class DatosBrainInvalidos(PedidoInvalido):
    def __init__(self):
        super().__init__('No he podido comprobar los datos oficiales de Brain. Inténtalo de nuevo.')


def _texto_utf8(valor):
    if not isinstance(valor, str):
        return False
    try:
        valor.encode('utf-8')
    except UnicodeError:
        return False
    return True


def _campos_de_texto(objeto, campos):
    if not isinstance(objeto, dict):
        raise PedidoInvalido('Revisa la estructura del pedido y sus líneas.')
    valores = {}
    for clave in campos:
        if clave in objeto:
            if not _texto_utf8(objeto[clave]):
                raise PedidoInvalido(f'El campo {clave} debe ser texto.')
            # Las observaciones forman parte del pedido tal como se han indicado.
            valores[clave] = objeto[clave] if clave == 'Observaciones' else objeto[clave].strip()
    return valores


def _reparto(objeto):
    reparto = _campos_de_texto(objeto, ('Silo',))
    if 'Kilos' in objeto:
        kilos = objeto['Kilos']
        if (type(kilos) not in (int, float, str) or (type(kilos) is float and not math.isfinite(kilos))
                or (isinstance(kilos, str) and not _texto_utf8(kilos))):
            raise PedidoInvalido('Indica una cantidad de kilos positiva y finita en cada reparto.')
        reparto['Kilos'] = kilos.strip() if isinstance(kilos, str) else kilos
    return reparto


def _grupo(objeto):
    grupo = _campos_de_texto(objeto, ('Pienso',))
    if 'LineasPienso' in objeto:
        if not isinstance(objeto['LineasPienso'], list):
            raise PedidoInvalido('Los repartos de cada pienso deben estar en una lista.')
        grupo['LineasPienso'] = [_reparto(reparto) for reparto in objeto['LineasPienso']]
    return grupo


def leer_pedidos(parametros):
    """Lee la edición sin incorporar campos fuera del contrato del pedido."""
    if 'Pedido' not in parametros:
        return None
    pedidos = parametros['Pedido']
    if not isinstance(pedidos, list) or len(pedidos) > 1:
        raise PedidoInvalido('Indica un solo pedido para una sola granja.')
    if not pedidos:
        return []
    objeto = pedidos[0]
    pedido = _campos_de_texto(objeto, _CAMPOS_PEDIDO)
    if 'Lineas' in objeto:
        if not isinstance(objeto['Lineas'], list):
            raise PedidoInvalido('Los piensos del pedido deben estar en una lista de líneas.')
        pedido['Lineas'] = [_grupo(linea) for linea in objeto['Lineas']]
    return [pedido]


def combinar_pedido(anterior, ediciones):
    """Conserva valores omitidos y aplica la pertenencia de las listas explícitas."""
    if ediciones is None:
        return anterior
    if not ediciones:
        return None
    anterior = anterior or {}
    cambios = ediciones[0]
    pedido = anterior | cambios
    if 'Lineas' not in cambios:
        return pedido
    grupos_anteriores = anterior.get('Lineas', [])
    grupos = []
    for indice, cambio in enumerate(cambios['Lineas']):
        anterior_grupo = grupos_anteriores[indice] if indice < len(grupos_anteriores) else {}
        grupo = anterior_grupo | cambio
        if 'LineasPienso' in cambio:
            anteriores = anterior_grupo.get('LineasPienso', [])
            grupo['LineasPienso'] = [
                (anteriores[pos] if pos < len(anteriores) else {}) | reparto
                for pos, reparto in enumerate(cambio['LineasPienso'])
            ]
        grupos.append(grupo)
    pedido['Lineas'] = grupos
    return pedido


def aplanar_lineas(pedido):
    return [
        {'pienso': grupo['Pienso'], 'kilos': reparto['Kilos'], 'silo': reparto['Silo']}
        for grupo in pedido['Lineas'] for reparto in grupo['LineasPienso']
    ]


def datos_del_efecto(pedido):
    """Identifica un intento aun si se reordenan o se desglosan sus repartos."""
    kilos = defaultdict(Fraction)
    for linea in aplanar_lineas(pedido):
        kilos[linea['pienso'], linea['silo']] += Fraction(str(linea['kilos']))
    return {
        **{campo: pedido[campo] for campo in _CAMPOS_PEDIDO},
        'Repartos': [[pienso, silo, cantidad.numerator, cantidad.denominator]
                     for (pienso, silo), cantidad in sorted(kilos.items())],
    }


def _texto_busqueda(texto):
    separado = unicodedata.normalize('NFD', texto.casefold())
    sin_tildes = ''.join(c for c in separado if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[a-z0-9]+', sin_tildes))


_UNIDADES = ('cero', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve')
_NUMEROS = {texto: str(n) for n, texto in enumerate(_UNIDADES)}
_NUMEROS.update({
    'un': '1', 'una': '1', 'diez': '10', 'once': '11', 'doce': '12',
    'trece': '13', 'catorce': '14', 'quince': '15', 'veinte': '20', 'veintiun': '21',
})
for _unidad, _texto in enumerate(_UNIDADES[1:], 1):
    _NUMEROS['veinti' + _texto] = str(20 + _unidad)
    if _unidad >= 6:
        _NUMEROS['dieci' + _texto] = str(10 + _unidad)
for _decena, _texto in enumerate(('treinta', 'cuarenta', 'cincuenta', 'sesenta', 'setenta', 'ochenta', 'noventa'), 3):
    _NUMEROS[_texto] = str(10 * _decena)
    for _unidad, _nombre in enumerate(_UNIDADES[1:], 1):
        _NUMEROS[f'{_texto} y {_nombre}'] = str(10 * _decena + _unidad)

_DIGITOS = {texto: str(n) for n, texto in enumerate(_UNIDADES)}
_DIGITOS.update({'un': '1', 'una': '1'})
_ORDINALES = {
    'primer': '1', 'primero': '1', 'segundo': '2', 'tercer': '3', 'tercero': '3',
    'cuarto': '4', 'quinto': '5', 'sexto': '6', 'septimo': '7', 'octavo': '8',
    'noveno': '9', 'decimo': '10',
}
_LETRAS = {
    'be': 'b', 'ce': 'c', 'de': 'd', 'efe': 'f', 'ge': 'g', 'hache': 'h', 'jota': 'j',
    'ka': 'k', 'ele': 'l', 'eme': 'm', 'ene': 'n', 'pe': 'p', 'cu': 'q', 'erre': 'r',
    'ese': 's', 'te': 't', 'uve': 'v', 'equis': 'x', 'zeta': 'z',
}


def _numero(texto):
    if re.fullmatch(r'[0-9]+', texto):
        return texto.lstrip('0') or '0'
    return _NUMEROS.get(texto)


def _digitos_hablados(texto):
    palabras = texto.split()
    if not palabras:
        return None
    partes = [_DIGITOS.get(palabra, palabra) for palabra in palabras]
    if all(re.fullmatch(r'[0-9]', parte) for parte in partes):
        return ''.join(partes)
    return None


def _referencia_busqueda(valor, tipo):
    consulta = _texto_busqueda(valor)
    consulta = re.sub(rf'^(?:(?:a|al|de|del|el|en|la|para) )*{tipo} ', '', consulta)
    consulta = re.sub(r'^(?:(?:con )?(?:el )?codigo|numero|n o|n) ', '', consulta)
    if tipo == 'silo':
        consulta = re.sub(r'^(?:a|al|el|en el) ', '', consulta)
        if consulta.endswith(' silo') and consulta[:-5] in _ORDINALES:
            consulta = consulta[:-5]
    return consulta


def _referencia_pienso(consulta, permitir_serie):
    """Descompone un código leído en voz alta o un nombre seguido de número."""
    palabras = consulta.split()
    for corte in range(1, len(palabras)):
        sufijo = ' '.join(palabras[corte:])
        digitos = _digitos_hablados(sufijo) if permitir_serie else None
        numero = _numero(sufijo)
        if digitos is not None:
            numero = _numero(digitos)
        if numero is not None:
            prefijo = palabras[:corte]
            letras = ''.join(_LETRAS.get(palabra, palabra) for palabra in prefijo)
            return letras, set(prefijo), numero
    return None


def es_eco_lote(valor, mostrado):
    """Reconoce el mismo lote automático, no una edición distinta ni vacía."""
    if not isinstance(valor, str) or not isinstance(mostrado, str) or not valor.strip():
        return False
    consulta, codigo = _referencia_busqueda(valor, 'lote'), _texto_busqueda(mostrado)
    if consulta.replace(' ', '') == codigo.replace(' ', ''):
        return True
    numero = _numero(_digitos_hablados(consulta) or consulta)
    return numero is not None and numero == _numero(codigo)


def _sufijo_codigo(codigo, tipo):
    if tipo != 'pienso':
        return _numero(codigo) if re.fullmatch(r'[0-9]+', codigo) else None
    final = re.search(r'([0-9]+)$', codigo)
    return _numero(final[1]) if final else None


def _pedir_opcion(tipo, opciones):
    etiquetas = ', '.join(f'{codigo} ({nombre})' if nombre else codigo for codigo, nombre in opciones[:6])
    if etiquetas:
        raise PedidoInvalido(f'Indica qué {tipo} quieres usar. Opciones: {etiquetas}.')
    raise PedidoInvalido(f'No encuentro una coincidencia fiable para {tipo}. Indica su código oficial.')


def _resolver(valor, opciones, tipo, *, aproximar=True):
    """Prioriza códigos exactos y solo acepta aproximaciones claras de nombres."""
    exactos = [(codigo, nombre) for codigo, nombre in opciones if codigo.casefold() == valor.casefold()]
    if len(exactos) == 1:
        return exactos[0][0]
    if exactos:
        _pedir_opcion(tipo, exactos)

    consulta = _referencia_busqueda(valor, tipo)
    digitos = _digitos_hablados(consulta) if re.fullmatch(r'[\w\s]+', valor) else None
    # Los ceros dictados pueden distinguir dos códigos numéricos oficiales.
    if digitos is not None and digitos.startswith('0') and len(digitos) > 1:
        literales = [(codigo, nombre) for codigo, nombre in opciones if codigo == digitos]
        if len(literales) == 1:
            return literales[0][0]
    numero = _numero(digitos or consulta)
    if tipo == 'silo' and numero is None:
        numero = _ORDINALES.get(consulta)
    coincidencias = []
    if numero is not None:
        coincidencias = [(codigo, nombre) for codigo, nombre in opciones
                         if _sufijo_codigo(codigo, tipo) == numero]
    # Un nombre exacto y un alias numérico pueden señalar entidades diferentes.
    for codigo, nombre in opciones:
        cod, nom = _texto_busqueda(codigo), _texto_busqueda(nombre)
        alias = _referencia_busqueda(nombre, tipo) if tipo == 'granja' and not aproximar else nom
        if consulta and (consulta.replace(" ", "") == cod.replace(" ", "")
                         or consulta in {cod, nom, alias, f'{cod} {nom}'.strip()}):
            if (codigo, nombre) not in coincidencias:
                coincidencias.append((codigo, nombre))
    referencia = _referencia_pienso(consulta, bool(re.fullmatch(r'[-\w\s]+', valor))) if tipo == 'pienso' else None
    if referencia is not None:
        letras, palabras, sufijo_dicho = referencia
        for codigo, nombre in opciones:
            base = re.sub(r'[0-9]+$', '', _texto_busqueda(codigo)).replace(' ', '')
            sufijo = _sufijo_codigo(codigo, tipo)
            descripcion = set(_texto_busqueda(nombre).split())
            if (codigo, nombre) not in coincidencias and sufijo == sufijo_dicho and (
                    base == letras or palabras <= descripcion):
                coincidencias.append((codigo, nombre))
    if len(coincidencias) == 1:
        return coincidencias[0][0]
    if coincidencias:
        _pedir_opcion(tipo, coincidencias)
    if not aproximar:
        _pedir_opcion(tipo, [])

    # Un identificador numérico que no coincide no se aproxima a otro código.
    if numero is not None or referencia is not None or any(c.isdigit() for c in consulta) or tipo == 'lote':
        _pedir_opcion(tipo, opciones if tipo == 'lote' else [])
    if tipo in {'granja', 'pienso'} and len(consulta) >= 5:
        fragmentos = [(codigo, nombre) for codigo, nombre in opciones
                      if f' {consulta} ' in f' {_texto_busqueda(nombre)} ']
        if len(fragmentos) == 1:
            return fragmentos[0][0]
        if fragmentos:
            _pedir_opcion(tipo, fragmentos)
    puntuadas = sorted(
        ((SequenceMatcher(None, consulta, _texto_busqueda(nombre), autojunk=False).ratio(), codigo, nombre)
         for codigo, nombre in opciones if nombre),
        key=lambda fila: (-fila[0], fila[1]),
    )
    if len(consulta) >= 5 and puntuadas:
        mejor, codigo, _ = puntuadas[0]
        segunda = puntuadas[1][0] if len(puntuadas) > 1 else 0
        if mejor >= 0.90 and mejor - segunda >= 0.10:
            return codigo
    _pedir_opcion(tipo, [(codigo, nombre) for nota, codigo, nombre in puntuadas if nota >= 0.60])


_CENTENAS = {
    'cien': 100, 'ciento': 100, 'doscientos': 200, 'trescientos': 300,
    'cuatrocientos': 400, 'quinientos': 500, 'seiscientos': 600,
    'setecientos': 700, 'ochocientos': 800, 'novecientos': 900,
}


def _menos_de_mil(texto):
    cientos, _, resto = texto.partition(' ')
    if cientos not in _CENTENAS:
        return int(_NUMEROS[texto]) if texto in _NUMEROS else None
    resto = _NUMEROS.get(resto, '0' if not resto else None)
    if resto is not None:
        return _CENTENAS[cientos] + int(resto)
    return None


def _cardinal(texto):
    prefijo, marca, sufijo = f' {texto} '.partition(' mil ')
    if not marca:
        return _menos_de_mil(texto)
    miles = _menos_de_mil(prefijo.strip()) if prefijo.strip() else 1
    resto = _menos_de_mil(sufijo.strip()) if sufijo.strip() else 0
    if miles is not None and miles > 0 and resto is not None:
        return 1000 * miles + resto
    return None


def _cantidad_en_palabras(texto):
    if not re.fullmatch(r'[^\W\d_]+(?:\s+[^\W\d_]+)*', texto):
        return None
    partes = re.split(r' (?:coma|punto) ', _texto_busqueda(texto))
    if len(partes) > 2:
        return None
    entero = _cardinal(partes[0])
    if entero is None:
        return None
    if len(partes) == 1:
        return str(entero)
    decimales = _digitos_hablados(partes[1])
    if decimales is None:
        decimales = _NUMEROS.get(partes[1])
    return f'{entero}.{decimales}' if decimales is not None else None


def _cantidad(valor):
    aviso = 'Indica kilos positivos y finitos en cada reparto.'
    if type(valor) not in (str, int, float):
        raise PedidoInvalido(aviso)
    texto = str(valor).strip()
    peso = re.search(r'(?:\s+|(?<=[0-9]))(kilogramos?|kilos?|kg|toneladas?|t)$', texto, re.IGNORECASE)
    unidad = peso[1].lower() if peso else None
    if peso:
        texto = texto[:peso.start()].strip()
    toneladas = unidad in {'t', 'tonelada', 'toneladas'}
    if re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]+)?', texto) and (
            ',' in texto or (unidad is not None and not toneladas)):
        texto = texto.replace('.', '')
    if re.fullmatch(r'[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+(?:[,.][0-9]+)?', texto):
        texto = re.sub(r'\s', '', texto)
    texto = _cantidad_en_palabras(texto) or texto.replace(',', '.')
    if not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', texto):
        raise PedidoInvalido(aviso)
    try:
        cantidad = Decimal(texto)
        if toneladas:
            cantidad = Decimal((cantidad.as_tuple().sign, cantidad.as_tuple().digits,
                                cantidad.as_tuple().exponent + 3))
    except InvalidOperation:
        raise PedidoInvalido(aviso) from None
    if not cantidad.is_finite() or cantidad <= 0:
        raise PedidoInvalido(aviso)
    if cantidad > _MAXIMO:
        raise PedidoInvalido('El total del pedido debe estar entre 5000 y 27000 kg.')
    if cantidad == cantidad.to_integral_value():
        return int(cantidad)
    kilos = float(cantidad)
    if Decimal(str(kilos)) != cantidad:
        raise PedidoInvalido('Reduce la precisión de los kilos para que Brain reciba la cantidad indicada.')
    return kilos


def _texto(fila, campo):
    valor = fila.get(campo)
    if not _texto_utf8(valor):
        raise DatosBrainInvalidos()
    return valor


def _codigo(fila, campo):
    codigo = _texto(fila, campo)
    if not codigo or codigo != codigo.strip():
        raise DatosBrainInvalidos()
    return codigo


def _entero(fila, campo, minimo=0):
    valor = fila.get(campo)
    if type(valor) is not int or valor < minimo:
        raise DatosBrainInvalidos()
    return valor


def _silo(fila):
    valor = fila.get('Silo')
    if isinstance(valor, str) and re.fullmatch(r'0|[1-9][0-9]*', valor):
        return valor
    return str(_entero(fila, 'Silo'))


def _medida_programa(fila, campo):
    valor = fila.get(campo)
    if type(valor) is int and valor >= 0:
        return valor
    if type(valor) is float and math.isfinite(valor) and valor >= 0:
        return int(valor) if valor.is_integer() else valor
    raise DatosBrainInvalidos()


def _etapa(fila):
    valor = fila.get('Etapa')
    if isinstance(valor, str) and re.fullmatch(r'[0-9]+', valor):
        try:
            valor = int(valor)
        except ValueError:
            raise DatosBrainInvalidos() from None
    if type(valor) is not int or valor < 1:
        raise DatosBrainInvalidos()
    return valor


def _booleano(fila, campo):
    valor = fila.get(campo)
    if type(valor) is not bool:
        raise DatosBrainInvalidos()
    return valor


def _filas(valor):
    if not isinstance(valor, list) or any(not isinstance(fila, dict) for fila in valor):
        raise DatosBrainInvalidos()
    return valor


def _agregar_unico(indice, clave, valor):
    if clave in indice:
        raise DatosBrainInvalidos()
    indice[clave] = valor


def _pertenece(fila, granja):
    if _codigo(fila, 'Granja') != granja:
        raise DatosBrainInvalidos()


def _fecha_pedido(pedido, hoy):
    if 'FechaPedido' not in pedido:
        return hoy.isoformat().replace('-', '')
    fecha = pedido['FechaPedido']
    if re.fullmatch(r'[0-9]{8}', fecha):
        try:
            return date.fromisoformat(fecha).isoformat().replace('-', '')
        except ValueError:
            pass
    raise PedidoInvalido('Indica una fecha de entrega válida en formato AAAAMMDD.')


def _cantidades(pedido):
    """Valida cantidades y total exactos antes de consultar catálogos."""
    total = Fraction()
    grupos = []
    if not pedido.get('Lineas'):
        raise PedidoInvalido('Indica el pienso, los kilos y el silo de cada reparto.')
    for grupo in pedido['Lineas']:
        pienso = grupo.get('Pienso')
        if not pienso or not grupo.get('LineasPienso'):
            raise PedidoInvalido('Indica un pienso y al menos un reparto por línea.')
        repartos = []
        for reparto in grupo['LineasPienso']:
            silo = reparto.get('Silo')
            if not silo:
                raise PedidoInvalido('Indica el silo de cada reparto.')
            kilos = _cantidad(reparto.get('Kilos'))
            total += Fraction(str(kilos))
            repartos.append((silo, kilos))
        grupos.append((pienso, repartos))
    if not _MINIMO <= total <= _MAXIMO:
        raise PedidoInvalido('El total del pedido debe estar entre 5000 y 27000 kg.')
    return grupos


def _programa_madres(filas, granja, catalogo, silos):
    permitidos = set()
    for fila in filas:
        _pertenece(fila, granja)
        pienso = _codigo(fila, 'Pienso')
        silo = _silo(fila)
        if pienso not in catalogo or catalogo[pienso][1] is not None or silo not in silos:
            raise DatosBrainInvalidos()
        permitidos.add((pienso, silo))
    return permitidos


def _programa_engorde(filas, granja, catalogo):
    etapas = {}
    for fila in filas:
        _pertenece(fila, granja)
        etapa = _etapa(fila)
        pienso = _codigo(fila, 'Pienso')
        if pienso not in catalogo or catalogo[pienso][1] != etapa:
            raise DatosBrainInvalidos()
        prevista = _medida_programa(fila, 'Prevista')
        real = _medida_programa(fila, 'Real')
        desvio_inf = _medida_programa(fila, 'DesvioInf')
        desvio = _medida_programa(fila, 'Desvio')
        if desvio_inf > 100:
            raise DatosBrainInvalidos()
        _agregar_unico(etapas, etapa, (pienso, prevista, real, desvio_inf, desvio))
    return etapas


def _etapa_actual(etapas):
    actual = max((etapa for etapa, fila in etapas.items() if fila[2] > 0), default=1)
    if actual not in etapas:
        raise DatosBrainInvalidos()
    return actual


def _limites_etapa(fila):
    prevista, real, inferior, superior = (Fraction(str(valor)) for valor in fila[1:])
    return real, prevista * (100 - inferior) / 100, prevista * (100 + superior) / 100


def _validar_engorde(lineas, etapas, catalogo, granja):
    actual = _etapa_actual(etapas)
    ultima = max(etapas)
    por_etapa = defaultdict(Fraction)
    for linea in lineas:
        pienso = linea['pienso']
        _, etapa, principal, medicado = catalogo[pienso]
        if etapa is None or etapa not in etapas or etapas[etapa][0] != pienso:
            if etapa is not None and not principal:
                raise PedidoInvalido('Los piensos secundarios de ENGORDE no están disponibles.')
            raise PedidoInvalido(f'El pienso {pienso} no está permitido en el programa de esta granja.')
        if not principal:
            raise PedidoInvalido('Los piensos secundarios de ENGORDE no están disponibles.')
        if etapa < actual:
            permitido = etapas[actual][0]
            raise PedidoInvalido(
                f'La granja {granja} ya está en la etapa {actual}. El borrador aún incluye {pienso}, de etapa {etapa}. '
                f'Di «quita {pienso}» o cámbialo por {permitido}.'
            )
        if etapa == ultima and medicado:
            raise PedidoInvalido(f'La última etapa no admite el pienso medicado {pienso}.')
        por_etapa[etapa] += Fraction(str(linea['kilos']))

    ultima_pedida = max(por_etapa)
    for etapa in range(actual, ultima_pedida + 1):
        if etapa not in etapas:
            raise PedidoInvalido(f'Falta la etapa intermedia {etapa} en el programa de la granja.')
        pienso = etapas[etapa][0]
        real, minimo, maximo = _limites_etapa(etapas[etapa])
        pedida = por_etapa.get(etapa, 0)
        proyectado = real + pedida
        if pedida and proyectado > maximo:
            raise PedidoInvalido(f'El pienso {pienso} supera el máximo de la etapa {etapa}. Corrige los kilos o el pienso.')
        if etapa < ultima_pedida and proyectado < minimo:
            raise PedidoInvalido(f'Completa el mínimo de la etapa {etapa} antes de pasar a la siguiente.')


class ValidadorPedido:
    """Resuelve los datos oficiales y valida un pedido sin efectuar la creación."""

    def __init__(self, brain_api, hoy):
        self.brain_api = brain_api
        self.hoy = hoy
        self.borrador = None
        self.granja_resuelta = None

    def _consultar(self, helper, *args, **kwargs):
        try:
            respuesta = self.brain_api[helper](*args, **kwargs)
        except Exception as error:
            raise DatosBrainInvalidos() from error
        if not isinstance(respuesta, dict):
            raise DatosBrainInvalidos()
        return respuesta

    def _coleccion(self, helper, clave, *args, **kwargs):
        respuesta = self._consultar(helper, *args, **kwargs)
        filas = _filas(respuesta.get(clave))
        if _entero(respuesta, 'count') != len(filas):
            raise DatosBrainInvalidos()
        return filas

    def _granja(self, valor):
        granjas = {}
        for fila in self._coleccion('get_farms', 'farms', vigente_only=False):
            codigo = _codigo(fila, 'Granja')
            _agregar_unico(granjas, codigo, (_texto(fila, 'Nombre'), _booleano(fila, 'Vigente')))
        granja = _resolver(valor, [(codigo, datos[0]) for codigo, datos in granjas.items()], 'granja')
        oficial = self._consultar('get_farm', granja).get('farm')
        if not isinstance(oficial, dict):
            raise DatosBrainInvalidos()
        _pertenece(oficial, granja)
        vigente = _booleano(oficial, 'Vigente')
        if vigente is not True or granjas[granja][1] is not True:
            raise PedidoInvalido(f'La granja {granja} no está vigente. Indica una granja vigente.')
        circuito = _codigo(oficial, 'TipoGranja')
        if circuito not in {'MADRES', 'ENGORDE'}:
            raise DatosBrainInvalidos()
        return granja, circuito

    def _lote(self, granja, pedido):
        lotes = {}
        for fila in self._coleccion('get_farm_lots', 'lots', granja):
            _pertenece(fila, granja)
            _agregar_unico(lotes, _codigo(fila, 'Lote'), _booleano(fila, 'Estado'))
        activos = sorted(lote for lote, activo in lotes.items() if activo is True)
        if not activos:
            raise PedidoInvalido(f'La granja {granja} no tiene lotes activos. Indica otra granja.')
        opciones = [(lote, '') for lote in activos]
        if 'LoteGranja' not in pedido and len(activos) == 1:
            return activos[0], activos
        if not pedido.get('LoteGranja'):
            _pedir_opcion('lote', opciones)
        return _resolver(pedido['LoteGranja'], opciones, 'lote'), activos

    def _silos(self, granja):
        silos = {}
        for fila in self._coleccion('get_farm_silos', 'silos', granja):
            _pertenece(fila, granja)
            _agregar_unico(silos, _silo(fila), _entero(fila, 'Capacidad'))
        return silos

    def _catalogo(self):
        piensos = {}
        for fila in self._coleccion('get_piensos', 'piensos'):
            codigo = _codigo(fila, 'Pienso')
            if 'Etapa' not in fila:
                raise DatosBrainInvalidos()
            etapa = None if fila['Etapa'] is None else _etapa(fila)
            descripcion = _texto(fila, 'Descripcion')
            principal = _booleano(fila, 'Principal')
            medicado = _booleano(fila, 'Medicado')
            anterior = piensos.get(codigo)
            # Brain repite fichas de algunos piensos secundarios en diferentes etapas.
            # La fase obligatoria conserva su código para el matching y rechaza su uso.
            if (anterior is not None and not principal and etapa is not None
                    and anterior[1] is not None and anterior[1] != etapa
                    and (anterior[0], anterior[2], anterior[3]) == (descripcion, False, medicado)):
                continue
            _agregar_unico(piensos, codigo, (descripcion, etapa, principal, medicado))
        return piensos

    def _programa(self, granja, circuito):
        programa = self._consultar('get_farm_program', granja).get('program')
        if not isinstance(programa, dict) or _codigo(programa, 'program_type') != circuito:
            raise DatosBrainInvalidos()
        granja_programa = programa.get('farm')
        if isinstance(granja_programa, dict):
            granja_programa = _codigo(granja_programa, 'Granja')
        if granja_programa != granja:
            raise DatosBrainInvalidos()
        filas = _filas(programa.get('rows'))
        if not filas:
            raise PedidoInvalido(f'La granja {granja} no tiene un programa de alimentación disponible.')
        return filas

    def granjas_vigentes(self):
        filas = self._coleccion('get_farms', 'farms', vigente_only=True)
        return [(_codigo(fila, 'Granja'), _texto(fila, 'Nombre')) for fila in filas
                if _booleano(fila, 'Vigente')]

    def resolver_granja_vigente(self, referencia):
        return _resolver(referencia, self.granjas_vigentes(), 'granja', aproximar=False)

    def catalogo(self):
        return self._catalogo()

    def consultar_granja(self, referencia):
        return self._granja(referencia)[0]

    def silos(self, referencia):
        granja = self.consultar_granja(referencia)
        return granja, self._silos(granja)

    def capacidad_silo(self, silos, referencia):
        silo = _resolver(referencia, [(s, f'Silo {s}') for s in silos], 'silo')
        return silo, silos[silo]

    def compatibilidad(self, referencia, silo=None, pienso=None):
        granja, circuito = self._granja(referencia)
        silos = self._silos(granja)
        catalogo = self._catalogo()
        filas = self._programa(granja, circuito)
        if silo:
            elegido, capacidad = self.capacidad_silo(silos, silo)
            seleccion = {elegido: capacidad}
        else:
            seleccion = silos
        elegido_pienso = (_resolver(pienso, [(p, f[0]) for p, f in catalogo.items()], 'pienso')
                          if pienso else None)
        if circuito == 'MADRES':
            permitidos = _programa_madres(filas, granja, catalogo, silos)
            limites = {p: _MAXIMO for p, _ in permitidos}
        else:
            etapas = _programa_engorde(filas, granja, catalogo)
            limites = {}
            actual = _etapa_actual(etapas)
            ultima = max(etapas)
            for etapa in range(actual, ultima + 1):
                if etapa not in etapas:
                    break
                codigo = etapas[etapa][0]
                real, minimo, maximo = _limites_etapa(etapas[etapa])
                _, _, principal, medicado = catalogo[codigo]
                if principal and (etapa != ultima or not medicado):
                    limites[codigo] = max(0, (maximo - real) // 1)
                if real < minimo:
                    break
            permitidos = {(p, s) for p in limites for s in silos}
        maximos = [(s, p, min(_MAXIMO, seleccion[s], limites[p]))
                   for p, s in sorted(permitidos, key=lambda par: (par[1], par[0]))
                   if s in seleccion and (elegido_pienso is None or p == elegido_pienso)]
        return granja, maximos

    def validar(self, pedido, granja_del_lote=None):
        pedido = leer_pedidos({'Pedido': [pedido]})[0] if pedido is not None else {}
        self.borrador = pedido
        if not pedido.get('Granja'):
            raise PedidoInvalido('Indica una sola granja para el pedido.')
        fecha = _fecha_pedido(pedido, self.hoy)
        granja, circuito = self._granja(pedido['Granja'])
        self.granja_resuelta = granja
        if granja_del_lote is not None and granja_del_lote != granja:
            pedido.pop('LoteGranja', None)
        lote, activos = self._lote(granja, pedido)
        grupos = _cantidades(pedido)
        silos = self._silos(granja)
        piensos = self._catalogo()
        opciones_silo = [(codigo, f'Silo {codigo}') for codigo in silos]
        opciones_pienso = [(codigo, datos[0]) for codigo, datos in piensos.items()]
        lineas = []
        por_silo = defaultdict(Fraction)
        for valor, repartos in grupos:
            pienso = _resolver(valor, opciones_pienso, 'pienso')
            normalizados = []
            for valor_silo, kilos in repartos:
                silo = _resolver(valor_silo, opciones_silo, 'silo')
                por_silo[silo] += Fraction(str(kilos))
                normalizados.append({'Kilos': kilos, 'Silo': silo})
            lineas.append({'Pienso': pienso, 'LineasPienso': normalizados})
        for silo, total in por_silo.items():
            if total > silos[silo]:
                kilos = format(Decimal(total.numerator) / Decimal(total.denominator), 'f')
                raise PedidoInvalido(
                    f'El borrador suma {kilos} kg en el silo {silo}. Su capacidad es de {silos[silo]} kg. '
                    'Reduce los kilos o cambia el silo.'
                )

        normalizado = {
            'Granja': granja, 'FechaPedido': fecha, 'LoteGranja': lote,
            'Lineas': lineas, 'Observaciones': pedido.get('Observaciones', ''),
        }
        filas = self._programa(granja, circuito)
        planas = aplanar_lineas(normalizado)
        if circuito == 'MADRES':
            programa = _programa_madres(filas, granja, piensos, silos)
            for linea in planas:
                pienso, silo = linea['pienso'], linea['silo']
                if piensos[pienso][1] is not None or (pienso, silo) not in programa:
                    raise PedidoInvalido(f'El pienso {pienso} no está permitido en el silo {silo} de MADRES.')
            contexto_programa = sorted(programa)
        else:
            programa = _programa_engorde(filas, granja, piensos)
            _validar_engorde(planas, programa, piensos, granja)
            contexto_programa = sorted(programa.items())
        contexto = {
            'Circuito': circuito, 'LotesActivos': activos,
            'Capacidades': {silo: silos[silo] for silo in por_silo},
            'Piensos': {grupo['Pienso']: piensos[grupo['Pienso']][1:] for grupo in lineas},
            'Programa': contexto_programa,
        }
        return normalizado, contexto
