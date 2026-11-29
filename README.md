# NanoTeam — reto Vall Companys

Backend Flask para PedidoPienso y Recordatorios. Brain recibe el audio del reloj, selecciona el agente, conserva el estado de conversación y devuelve texto y voz. El backend valida los datos y solicita confirmación antes de crear pedidos o recordatorios.

## Instalar y probar

```sh
python -m venv .venv
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Activa `.venv` antes de instalar dependencias o ejecutar las pruebas. Las pruebas usan respuestas simuladas y no registran dispositivos ni crean pedidos reales.

## Arrancar con el reloj

Sigue [la guía oficial](GUIA_PARTICIPANTES.md) para configurar localmente el dispositivo y la URL pública terminada en `/agent`. Usa el mismo puerto en Flask y ngrok y registra un solo backend por dispositivo. Arranca con `python app.py` y comprueba `GET /health`. No subas la configuración privada.

La demo física de Windows A verificó la conexión con Brain, el alta de un pedido y una alarma audible. Esta entrega incorpora la compatibilidad observada con las etapas de alimentación devueltas como texto. Las pruebas automáticas verifican la versión de este repositorio.

La demo del 28 de noviembre de 2026 se ejecutó con la implementación local de Windows A. Brain devolvió el recibo del pedido 35 y el operador confirmó que la alarma sonó. Si cambia la URL del túnel, actualiza la configuración y registra el endpoint nuevo una vez. Para comprobar el transporte tras un cambio de versión, basta iniciar una conversación desde el reloj y detenerse antes de confirmar.

## Consultas por voz y estadísticas de pedidos

Pregunta «¿Qué granjas hay?», «¿Qué piensos hay?» o «¿Qué puedo enviar al silo 1
de la granja 0001 y cuánto como máximo?». Los máximos comparan el programa de
alimentación, el límite del pedido y la capacidad nominal del silo. Brain no
expone el nivel de ocupación.

Pregunta «¿Cuántos pedidos se han enviado?», «¿Cuáles son los piensos más
demandados?» o «¿Qué piensos prefiere la granja 0001?». El ranking cuenta
pedidos distintos por pienso y desempata por kilos. Las preferencias reflejan
el historial observado. Cada alta se guarda localmente tras recibir su
identificador de Brain. El historial empieza al activar esta versión porque
la API del reto no ofrece una consulta de pedidos anteriores.

La base local está en `.nanoteam/pedidos.sqlite3`. Para conservar el historial
al mover el backend, guarda una copia con el servidor detenido y configura
`NANOTEAM_PEDIDOS_DB` con la ruta local deseada. Esa base queda fuera del fork.

## Partes de incidencias desde el reloj

1. Arranca el backend y el túnel como en la guía oficial. En el mismo ordenador,
   abre `http://127.0.0.1:5000/incidencias`. Si usas otro `LOCAL_PORT`, cambia
   el puerto en la dirección.
2. Si hay una conversación activa, di «salir». En una conversación nueva,
   di «quiero anotar un recordatorio». Cuando el reloj te dé las opciones,
   di «anota una incidencia». El agente interno `Incidencias` toma el control
   del diálogo y Brain conserva la conversación bajo `Recordatorios`.
   También puedes decir «necesito reportar un problema» o «apunta una avería».
   Si dices «tengo un problema», el reloj te pregunta si quieres abrir un parte.
3. Cuando el reloj pregunte dónde, di «granja 9, nave 2». Cuando pregunte qué
   ha pasado, di «el bebedero pierde agua». El agente comprueba el nombre o el
   código de la granja en el catálogo de Brain antes de aceptar la ubicación.
   Para frases menos directas, Brain interpreta la respuesta según el turno.
   Si falta información o no queda claro qué quieres hacer, el reloj repite la
   pregunta. El parte se guarda solo después de revisar el resumen y autorizarlo.
4. Comprueba el resumen y autoriza el guardado, por ejemplo con «sí, puedes
   registrar el parte». El reloj dará el número de parte y el
   panel mostrará el alta al actualizarse. Puedes decir «repite la pregunta»,
   «cambia la ubicación» o «cambia la descripción». Di «salir» para descartar
   el borrador.
5. En el panel, abre **Ver parte** y pulsa **Marcar como resuelta**. La tabla,
   los totales y el gráfico de estados reflejan el cambio.

El panel se actualiza cada diez segundos mientras está visible. Incluye el
histórico de estados, las altas por día y un registro con búsqueda y filtro por
estado. La base se crea en `.nanoteam/incidencias.sqlite3` y persiste entre
reinicios. Puedes usar otra ruta con `NANOTEAM_INCIDENCIAS_DB`.

## Datos de Hoy en granja en el reloj

La portada muestra los dos avisos futuros más cercanos. En **Estadística**,
cada total abre la lista de pedidos enviados, incidencias pendientes o
incidencias resueltas. En **Más → Recordatorios** puedes consultar los próximos
avisos o el historial. **Más → Incidencias** ofrece todas las incidencias y las
listas por estado.

Abre **Ver ficha** para entrar en el detalle. Usa **Anterior** y **Siguiente** o
desliza a izquierda o derecha para cambiar de registro o de vista de ficha.
**Atrás** vuelve al menú desde el que entraste. En el chat, toca **Hablar** o
pulsa BOOT para iniciar y terminar una grabación.

En **Más → Ajustes → Tema**, elige **Luz de día**, **Monocromo** o **Sombra**. El tema
se aplica a los menús, el chat y los avisos, y queda guardado al reiniciar.

En **Más → Ajustes → Idioma**, elige **Español** o **English**. El reloj aplica
el idioma al instante a los menús, los detalles del panel y los mensajes del
sistema. La elección se guarda al reiniciar. Para volver al español, abre
**More → Settings → Language**. El chat y las descripciones muestran los textos
en el idioma en que se recibieron o se guardaron. Las consultas del panel al
Brain se inician con los comandos en español que aparecen en la ayuda del reloj.

1. Arranca el agente con su configuración habitual y el firmware actualizado.
2. En el reloj, pulsa BOOT y di «Quiero anotar un recordatorio» para entrar en
   Recordatorios. En el siguiente turno di «Actualiza el panel». Abre Inicio
   para consultar los datos guardados en el reloj.
3. Para consultar un listado concreto, di «Actualiza los avisos próximos»,
   «Actualiza el historial de avisos», «Actualiza los pedidos» o «Actualiza las
   incidencias». Si una ficha indica «Por descargar», **Actualizar** muestra
   cómo pedir ese tramo.

Brain transcribe la consulta y la entrega al agente Recordatorios. El agente
consulta los avisos mediante el GET de Brain, los recibos de pedidos guardados
por NanoTeam y la misma base de datos que usa el portal de incidencias. Brain
entrega los resultados en la respuesta del chat. Los menús conservan la última
consulta en la SD y reciben su listado actualizado cuando el agente confirma
un alta. Si alguien cambia un parte desde la web, vuelve a consultar ese listado.

**Escuchar descripción** reproduce el texto cuando ya está guardado en el reloj. Para
un recordatorio anterior, el botón indica qué número pedir por voz. Una vez
recibida la lectura de Brain, se guarda y sonará también al dispararse el aviso,
después del primer tono. Los recordatorios nuevos con texto guardan su lectura
al crearse. Las alarmas sin descripción usan el tono configurado.

La URL que configuras sigue terminada en `/agent`. Al registrar el backend se
genera `.nanoteam/brain-callback.key` y se entrega a Brain la ruta autenticada
del agente. Los datos del panel solo se añaden a las respuestas de esa ruta
cuando Brain identifica al dispositivo configurado. El panel web y la ruta de
diagnóstico `/watch/dashboard` siguen restringidos a la máquina local.

## Simulación SOS por voz

1. Abre **Más → Ajustes → SOS por voz** y toca **Aprender y activar**.
2. Di «Simular emergencia» tres veces a tu ritmo normal. Deja aproximadamente
   medio segundo de silencio entre frases. El reloj indicará **Escucha activa**
   cuando haya guardado el perfil de tu voz.
3. Con la escucha activa, repite la frase tres veces seguidas en menos de doce
   segundos. Puedes hacerlo con la pantalla encendida o apagada. El reloj
   enciende la pantalla y muestra **SOS SIMULADO** y **Llamada de prueba**.

La detección se ejecuta en el reloj y guarda un perfil acústico local. El
simulacro muestra el aviso en pantalla y usa el tono local del reloj. Pulsa
**Cerrar simulación** para salir de la pantalla o **Pausar escucha** en Ajustes
para desactivar el detector.

Con la interfaz en inglés, la frase que se enseña es «Simulate emergency».
Cambiar el idioma conserva la frase ya aprendida. Para cambiarla después,
toca **Learn phrase**.

Para compilarlo en la partición original, prepara el identificador del reloj
según la [guía del firmware](watch_chatbot/GUIA_PERSONALIZACION_RELOJ.md) y usa
Arduino CLI con el core `esp32:esp32` 3.3.7.

```powershell
arduino-cli compile --fqbn 'esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=4M,FlashMode=dio,PSRAM=opi,PartitionScheme=default,EraseFlash=none' `
  --build-property 'compiler.cpp.extra_flags=-flto' `
  --build-property 'compiler.c.elf.extra_flags=-flto -fuse-linker-plugin' `
  --build-property 'compiler.ar.cmd=xtensa-esp32s3-elf-gcc-ar' `
  --output-dir .build/firmware .\watch_chatbot
```
