# Cat Cinema Studio Pro

**Programa profesional de edición de video, libre y gratuito.** La idea es la misma que la de Blender: una alternativa
completa que cualquiera puede descargar, usar, estudiar y compartir sin pagar nada. Escrito en Python + PySide6 sobre FFmpeg.

Creado por **César Neftalí Ureña** · Sello: **Vibe Code Lab** · Licencia: [GNU GPL v3 o posterior](LICENSE).

> **Versión 1.05.** El motor (efectos, transiciones, Cat Color, mezcla, exportación) está probado con FFmpeg real
> (540+ pruebas automáticas). La ventana se verificó con un simulador de Qt, pero **aún no se ha ejecutado con Qt real**
> por quien la escribió: pueden aparecer detalles visuales. Si pasa, manda `cat_cinema_studio_pro.log` y se corrige.
> Lo que aún no está figura en «Pendiente» al final.

## Descargar (Windows, sin instalar nada)

En la página **Releases** de este repositorio descarga `Cat_Cinema_Studio_Pro_<versión>_Windows.zip`, descomprímelo y abre
**Cat Cinema Studio Pro.exe** (FFmpeg ya viene incluido). Cada etiqueta `vX.YY` compila y publica una nueva versión sola.

## Instalar y abrir desde el código (PyCharm, Windows)

1. Instala FFmpeg: abre una terminal y escribe `winget install ffmpeg`. Ciérrala y ábrela de nuevo.
2. En PyCharm abre la carpeta del proyecto. En la terminal de PyCharm: `pip install -r requirements.txt`
3. Abre `cat_cinema_studio_pro.py` y pulsa **Run** (▶).

Comprobación opcional: `python -m unittest discover -s tests -v` (las pruebas de ventana se activan solas al
tener PySide6).

## Disposición

Páginas arriba: **Importar · Edición · Recorte · Color · Exportar**. Cada una tiene su disposición de paneles; la lista y el
detalle de cada panel están en `docs/PANELES.md`.

## Atajos

Son los atajos de siempre en la edición de video. Lista completa dentro del programa con **F1**. Los más usados:

`Espacio` reproducir · `J K L` atrás/stop/adelante (repetir = más rápido) · `I` `O` entrada/salida (en Origen o en la
Secuencia según el panel enfocado) · `,` `.` insertar/sobrescribir · `Ctrl+K` cortar · `Q` `W` recorte ripple ·
`E` extender edición · `;` `'` levantar/extraer · `M` marcador · `Ctrl+L` enlazar · `Mayús+E` activar/desactivar clip ·
`F` fotograma de coincidencia · `Ctrl+M` exportar · `Ctrl+Z` deshacer.

`T` añade un texto directamente en el cabezal.
Herramientas: A (pista hacia delante), B (ripple), Y (slip), H (mano), Z (zoom); N, U y R aún no existen. Los atajos se cambian en **Ayuda → Personalizar atajos…**

## Línea de tiempo

* Ondas de audio (también reflejan el volumen del clip), miniaturas, fundidos.
* **Línea amarilla de volumen** en los clips de audio: arrástrala arriba/abajo (se pega al 100 %).
* Mover clips entre pistas, recortar por los bordes, imán, selección por recuadro, ripple.
* `Ctrl + rueda` zoom horizontal · `Alt + rueda` (o botones ▮+ ▮−) altura de pistas · rueda del medio: desplazar.
* Marcadores de secuencia (verdes en la regla), clips desactivables, pistas con ojo/silencio y candado.

## GPU NVIDIA (NVENC / NVDEC)

Al abrir, el programa detecta en segundo plano si hay una GPU NVIDIA (GTX o RTX) y **prueba** de verdad cada codificador
de NVENC. Si funciona, exporta con **NVENC** (H.264, H.265/HEVC o AV1 según tu tarjeta) y decodifica con NVDEC; si no
hay GPU, o algo falla a mitad del render, reintenta solo con la CPU (libx264 / libx265 / SVT-AV1).
Puedes forzar «Solo CPU» en **Edición → Preferencias**, donde también ves qué GPU se detectó.

Alcance actual: NVENC/NVDEC. Los filtros (escalado, capas, textos) siguen en CPU; moverlos a CUDA es parte del
motor de render final, que se hará al final.

## Proxies

**Clip → Crear proxies…** genera copias ligeras (360p–1080p, a elección en Preferencias) en segundo plano, con NVENC si
hay GPU. El botón **Proxy** del monitor de Programa (o *Clip → Usar proxies*) alterna entre proxies y originales.
**La exportación siempre usa los originales.**

## Línea de tiempo reutilizable y arrastre desde el monitor (Beta 0.2)

- El **monitor de origen** y el **rango de exportación** usan la misma minilínea: miniaturas de video + onda de audio, banderas de Entrada/Salida
  arrastrables, rueda = zoom alrededor del cursor, botón derecho = desplazar. Al alejarte, los clips pasan a bloques de color sólido.
- Desde el monitor de origen puedes arrastrar **solo video** o **solo audio** con los botones, o **mantener el clic sobre la pantalla** (≈0,35 s) y
  arrastrar para llevar **video + audio juntos y sincronizados**. La línea de tiempo marca la pista destino de cada componente.

## Controles del clip y keyframes (Beta 0.3)

Selecciona un clip y abre **Controles del clip → Movimiento y animación**:

- **Posición, Escala** (casilla «Escala uniforme»), **Rotación**, **Punto de anclaje** y **Opacidad**; el **Volumen** aparece con los clips de audio
  (y con los videos que tienen audio enlazado). La escala 100 % es el clip ajustado al encuadre, como se veía siempre.
- El **cronómetro** de cada fila activa la animación (apagarlo borra sus keyframes). **◀ ◆ ▶** va al keyframe anterior, agrega o quita uno,
  va al siguiente; **↺** restablece. Si cambias un valor en una propiedad animada se crea un keyframe en el cabezal.
- El carril de cada fila muestra los keyframes: arrástralos para moverlos en el tiempo; clic derecho = interpolación
  (Lineal, Bézier, Bézier automático, Entrada suave, Salida suave, Mantener) o eliminar.
- En el **monitor de Programa** el botón de controles directos muestra la caja del clip: arrastra dentro para mover, las esquinas para escalar,
  el círculo de arriba para girar (Mayús = de 15° en 15°) y la cruz para mover el punto de anclaje (la imagen se queda quieta).
- Al cortar con la cuchilla cada fragmento conserva la misma animación; también al recortar el borde izquierdo o cambiar la velocidad.
- Con el video en pausa, el monitor muestra el fotograma exacto que saldrá en la exportación; en reproducción se ven posición y escala.

## Mejora de video (reescalado con IA o clásico) — opcional

*Archivo → Exportar → pestaña **Mejora de video*** (se activa con un interruptor; apagada, exporta como siempre).
Reúne todas las funciones de tu rescalador sin su interfaz: resolución final 1080p/2K/4K, perfiles de IA (Real-ESRGAN),
limpieza previa, intensidad, estabilizador de parpadeo, nitidez, grano, modo de potencia, pausa por temperatura de la GPU,
modo prueba de 5 s, vista previa de un fotograma (original vs. mejorado) y diagnóstico. Hay presets de fábrica y los tuyos
(«Guardar preset…»). Las preferencias que se recuerdan entre proyectos están en **Configuración → Mejora de video**.

* Funciona en dos etapas: se renderiza la secuencia a su resolución nativa (solo el rango elegido) y luego se mejora.
* **Motor Clásico** (Lanczos): necesita `pip install numpy opencv-python`; no requiere GPU.
* **Motor IA**: además `pip install torch --index-url https://download.pytorch.org/whl/cu121` y `pip install basicsr realesrgan`,
  y una GPU NVIDIA. Los modelos `.pth` se buscan en la carpeta elegida en Configuración, en `weights/` de los datos del
  usuario y en `weights/` junto al programa; si falta el modelo, se descarga la primera vez.
* Si falta algo, la pestaña lo dice con claridad (no se simula nada).
* **Rango de exportación:** toda la secuencia, marcas I/O o personalizado (inicio y fin exactos).

## Plugins (rescalador RTX y herramientas propias)

Mira `plugins/_ejemplo_rescalador.py` y `pyedit/plugins.py`: un archivo `.py` en la carpeta `plugins/` con
`register(api)` se carga al arrancar; si falla, el editor abre igual y anota el error en el log.

## Archivos importantes

* Proyecto: extensión **`.ccsp`**. Datos del usuario (ajustes, caché, proxies, log): `%LOCALAPPDATA%\VibeCodeLab\CatCinemaStudioPro`
  (el log es `cat_cinema_studio_pro.log`).
* `editor/` interfaz (Qt) · `pyedit/` motor sin interfaz (`docs/MOTOR_pyedit.md`) · `tests/` pruebas.

## Novedades de la 1.05

* **Selección de huecos:** clic en un tramo vacío de una pista lo selecciona (se ve con borde punteado); **Mayús+Supr** o «Eliminar y cerrar hueco» lo cierra (con las reglas de sincronía), Supr a secas no toca nada. Se puede deshacer.
* **Ámbitos de video** (panel nuevo, en las páginas Color y «Todos los paneles»): forma de onda (RGB, Luma, YC, YC sin croma), parada (RGB, YUV, RGB-blanco), histograma y vectorscopios YUV (con marcas 75/100 % y línea de tono de piel) y HLS, sobre el fotograma del monitor de Programa. Menú ⚙: qué ámbitos ver, espacio de color (Rec. 601/709/2020), brillo, limitar señal. Solo analiza la imagen, no la cambia.

## Novedades de la 1.04

* **Bloqueo de sincronía y pista de destino por pista:** en la cabecera de cada pista hay dos botones nuevos (**D** = destino, **⇄** = sincronía; también en el menú de clic derecho de la pista). **Levantar** actúa solo sobre las pistas de destino; **Extraer** sobre las de destino y las de sincronía; **Insertar, Extraer, Borrar con ripple y Cerrar hueco** desplazan solo las pistas con sincronía (más la pista donde se borra/inserta). Una pista bloqueada (candado) no se toca nunca. Todo viene activado por defecto, así que nada cambia hasta que lo uses; los proyectos viejos se abren igual.
* **Propiedades en secciones plegables** (Clip · Texto · Transformar · Audio): cabecera con el color de etiqueta y el nombre del clip, filas de Posición / Anclaje / Escala / Rotación / Opacidad y Nivel de audio con valor, **◀ ◆ ▶** de keyframes bajo el cabezal y **↺ restablecer**; lo plegado se recuerda. Los cambios modifican el video de verdad (son los mismos keyframes que Controles de efectos) y cada uno es un paso de deshacer.
* **Cinco paneles nuevos:** **Código de tiempo** (varias filas: monitor activo/Programa/Origen, formatos timecode, pies+fotogramas 35/16 mm, fotogramas, muestras, segundos; modos actual/medio/duración/entrada-salida/restante), **Metadatos** (campos de registro por medio: escena, toma, cliente…; se guardan en el proyecto), **Notas del proyecto**, **Eventos** (avisos y errores del programa) y **Progreso** (exportaciones, cola y proxies en segundo plano). Todos en «Todos los paneles» y en el menú de paneles.

## Novedades de la 1.03

* **Reproductor nuevo en el monitor de Programa (servidor de fotogramas):** una sola superficie que pinta fotogramas compuestos por FFmpeg con la misma ruta que la exportación (lo que ves es lo que exportas: efectos, transiciones, movimiento y textos). Caché de fotogramas con presupuesto de memoria, fotograma más cercano mientras llega el exacto (sin destellos en negro), precarga por delante del cabezal al reproducir y reloj que espera a los primeros fotogramas. Se activa/desactiva en el menú ⚙ («Servidor de fotogramas»); si falla dos veces vuelve solo al reproductor clásico. El audio sigue saliendo del sistema de siempre.
* **Página Importar rehecha** (completa, con tarjetas y recientes; ya no queda una pestaña bajo el reproductor) y **Barras y tono** generadas por el programa.

## Novedades de la 1.02

* **Línea de tiempo:** herramientas **Rolling (N)**, **Rate stretch (R)**, **Slip (Y)** y **Slide (U)**; los bordes de los clips se agarran según dónde haces clic (recorte, rolling entre dos clips, rate stretch con Ctrl); ripple de **marcadores** (opcional) y marcadores de **rango**, **capítulo** y con etiqueta de color; clic en un marcador de la regla = ir a él.
* **Monitor de Programa:** el **timecode es un campo** (clic, escribe `1000` = 00:00:10:00, `1.00` = 1 s, `+15` / `-1.00` = relativo; arrastrarlo avanza fotogramas); menú ⚙ con **márgenes seguros**, **reproducir en bucle** lo marcado con I y O y **resolución de reproducción** (1, 1/2, 1/4, 1/8); los fotogramas exactos ya calculados se guardan y no se vuelven a calcular.
* **Exportar rehecho en tres columnas:** Destinos y **cola de exportación** (agregar varios trabajos, subir/bajar, cancelar, reintentar, iniciar/detener, quitar terminados) · ajustes en **secciones plegables** (Archivo de medios, Mejora de video) · vista previa con el rango. Los motores (reescalado, mejora, NVENC, .cat) son los de siempre.
* **Secuencias:** el primer clip fija la resolución y los fps como **un solo paso de deshacer**; nuevo **Secuencia ▸ Ajustar la secuencia al medio seleccionado** y, en el panel Proyecto, *Nueva secuencia a partir del clip*.

## Novedades de la 1.01

* **Ventana rehecha:** paneles acoplables que se cierran, se redimensionan por cualquier borde y se arrastran como pestañas; páginas al centro, **Exportar** arriba a la derecha; nueve espacios de trabajo que se guardan y restablecen (`docs/PANELES.md`).
* **Panel Texto** con subtítulos .srt y .vtt (importar/exportar). El SRT ya no cuelga de Archivo.
* **Intercambio con otros editores:** exportar EDL (CMX 3600), OpenTimelineIO y XML de línea de tiempo; importar EDL/OTIO como secuencia; marcadores a CSV.
* **Edición:** Cerrar hueco / cerrar todos, Velocidad/duración con ripple (Ctrl+R), Fotograma congelado, botón Solo por pista, etiquetas de color, Guardar una copia, Revertir.

## Novedades de la 1.0

* Páginas de trabajo, paneles nativos, Mezclador, Sonido esencial, Plantillas de gráficos (`docs/PANELES.md`).
* **Cat Color** con looks, curvas, ruedas, HSL y **croma con gotero** por clip.
* **Transiciones** (disolver, fundido a negro, barridos y deslizamientos) arrastrables al borde de un clip, y **vista previa renderizada**.
* Efectos de video y audio reales en el render; Levantar/Extraer; solo/silencio por pista; etiquetas de color (clic derecho en un clip).

## Pendiente

Tracking (Fase 5) · Alt+arrastrar para duplicar · gráfica de velocidad y manijas Bézier ·
menús Ajustar/Calidad del monitor de Programa · herramientas pluma y rectángulo · fundido de audio dentro de las transiciones (hoy usan fotogramas congelados
como margen) · **motor de render final** (GPU de punta a punta, caché de render, previsualización en tiempo real).

## Licencia

Cat Cinema Studio Pro es **software libre** bajo la [GNU General Public License v3 o posterior](LICENSE), la misma familia
de licencias que usa Blender. Puedes usarlo gratis para lo que quieras (también para trabajos comerciales), estudiar el
código, cambiarlo y compartirlo. Si compartes una versión cambiada, tiene que seguir siendo libre y con su código.
Se ofrece sin ninguna garantía.
