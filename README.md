# Cat Cinema Studio Pro

**Español** · [English](README.en.md)

**Programa profesional de edición de video, libre y gratuito.** La idea es la misma que la de Blender: una alternativa
completa que cualquiera puede descargar, usar, estudiar y compartir sin pagar nada.

Edición multipista con monitores de **Origen** y **Programa**, panel **Proyecto**, **Controles de efectos** con keyframes,
corrección de color con **Cat Color**, mezclador de audio, **Cat AI** (inteligencia artificial local para recortar, seguir objetos
y subtitular) y exportación con la GPU (NVIDIA, AMD o Intel). Escrito en Python + PySide6 sobre FFmpeg.

Creado por **César Neftalí Ureña** · Sello: **Kimera Studios** · Licencia: [GNU GPL v3 o posterior](LICENSE).

![Página Edición](docs/capturas/edicion.png)

## Descargar (Windows)

En **Releases** de este repositorio hay dos descargas. Las dos traen FFmpeg dentro: no hace falta instalar Python ni nada más.

| Descarga | Para qué |
|---|---|
| `Cat_Cinema_Studio_Pro_v2.0_Instalador.exe` | Lo normal. Instala el programa, crea accesos directos y abre los proyectos `.ccsp` con doble clic. Al desinstalar no borra tus proyectos ni tus ajustes. |
| `Cat_Cinema_Studio_Pro_v2.0_Portable.zip` | Sin instalar: descomprime y abre **Cat Cinema Studio Pro.exe**. Guarda ajustes y caché en la carpeta `datos` de al lado, así que puedes llevarlo en una memoria USB. |

Si Windows SmartScreen avisa («Windows protegió su PC»), pulsa **Más información → Ejecutar de todas formas**: el programa aún no está firmado.

## Novedades de la 2.0

**Cat AI: inteligencia artificial local.** Funciona en tu equipo, sin internet; los modelos vienen dentro del instalador.

* **Scratching Cat** (`G`): pinta encima de una persona o un objeto y se recorta y se sigue en todo el clip, aunque algo se le cruce delante.
  Para cubrir el clip entero, analiza en ambos sentidos desde el fotograma donde pintaste; si la máscara cubre solo una parte,
  la tarjeta de Herramientas lo dice («Máscara parcial (17/127)») y fuera de ese tramo el clip se ve entero.
* **Seguimiento de objetos:** textos y clips que siguen a un objeto (*Vincular al seguimiento*); los seguimientos se guardan con el proyecto.
* **Subtítulos automáticos:** Cat AI escucha el audio y escribe los subtítulos; con **EasyCap** salen con animación pop.
* **Reencuadre automático:** al pasar un video a vertical, el cuadro sigue a las personas.
* **Cat Clipper:** busca los mejores momentos de un directo y los deja editados, en vertical y en horizontal.
* Si otra aplicación tiene la GPU ocupada, Cat AI sigue en el procesador en vez de quedarse esperando.

**Edición**

* **Modo vertical (9:16)** con las zonas que tapan las apps y todas las herramientas de Edición, en su propio espacio de trabajo.
* **Secuencias anidadas y capas de ajuste:** anida una parte del montaje y edítala por dentro; una capa de ajuste aplica color,
  efectos y movimiento a todo lo que tiene debajo.
* **Herramienta Texto:** dibuja el recuadro en el monitor y escribe directamente. Los textos se arrastran en el visor de Programa,
  usan las fuentes del sistema y se pueden animar.
* **EasyCut:** montaje automático que ordena los clips, quita silencios y añade zoom y disolvencias.
* **Velocidad / duración** en un diálogo completo (el audio conserva el tono) y **clic derecho** con todas las acciones del clip.
* **Línea de tiempo:** tiradores de fundido, keyframes de opacidad y volumen con Ctrl+clic, curvas suaves entre keyframes, onda que
  sigue al volumen, duplicar con Alt+arrastrar y empujar con Alt+flechas.
* **Herramientas del clip** con controles reales: clave de croma de cualquier color, estabilizador (fijo o suave) y ritmo del reencuadre.
* **Propiedades:** *Transformar* siempre arriba y volumen en dB con keyframes.

**Tu trabajo, a salvo**

* **Copias automáticas** (cada 3 minutos; se cambia en Configuración) y recuperación al abrir si el programa se cerró mal.
* **Guardado seguro:** un corte de luz mientras guardas no estropea el proyecto.
* **Volver a enlazar medios** que se movieron o cambiaron de nombre.

**Exportar**

* **Formatos nuevos:** WebM (VP9 o AV1, sonido Opus), ProRes 422 HQ en MOV para seguir editando, GIF animado y **solo audio**
  (WAV, FLAC, MP3 y M4A).
* **Tasa de bits a elegir:** calidad constante, variable (VBR) o fija (CBR), con una tasa sugerida y el peso aproximado del archivo.
* **Sección Audio:** de 96 a 320 kbps, 48 o 44,1 kHz, estéreo o mono, y 16 o 24 bits en WAV y ProRes.
* Ventana reordenada: la cola explica para qué sirve; a la derecha, el fotograma del cabezal, el rango y un resumen en filas.
* La exportación a `.cat` se retiró: el montaje se guarda en el proyecto (`.ccsp`). Un `.cat` antiguo es un MKV por dentro:
  cámbiale la extensión a `.mkv` para abrirlo.

**Rendimiento**

* **Visor fluido** a los fps de la secuencia (24, 30, 60…).
* **GPU de cualquier marca:** NVIDIA, AMD o Intel para exportar y para decodificar el material pesado, con respaldo en el procesador.
* **Ajuste automático al equipo** (ligero, medio o potente) según la memoria, los núcleos y la VRAM; avisa cuando conviene usar proxies.
* Monitores **Origen** y **Programa** más estables: el video no suena solo al cargarlo, el audio va con la imagen y sin cuadros negros.

**Aspecto y ventana**

* **Aspecto nuevo:** negro con morado y rojo, esquinas redondeadas y paneles como tarjetas; el tema **Black Cat Cinema** es el predeterminado y los tres fondos (Black Cat Cinema,
  Gris Profesional y OLED Absoluto) comparten la misma identidad.
* **Espacios de trabajo reorganizados:** diez, cada uno con lo suyo; se editan y se guardan, y los paneles se desacoplan en ventanas aparte.
* **Actualización automática:** cuando hay una versión nueva aparece un botón junto a Exportar; un clic la descarga
  (comprobando su huella SHA-256) y otro la instala y vuelve a abrir el programa. Sin ventanas emergentes.
* **Valores arrastrables** en Controles de efectos, Propiedades, Cat Color y Sonido esencial: arrastra el número a izquierda o derecha
  (Mayús = rápido, Ctrl = fino) o haz doble clic para escribirlo (acepta `75 %`, comas y `+=10`, `*2`). Cada arrastre es un solo paso de deshacer.
* **Paneles más limpios:** como mucho tres pestañas por grupo, nombres cortos cuando comparten espacio y la ✕ solo en la pestaña activa.
* **Cat Color reorganizado:** tres pestañas (Corrección · Looks · Croma); Ruedas y Curvas abiertas arriba y el resto en secciones plegables.
* **Monitor de Programa** con la barra en dos filas (el tiempo ya no se encima) y **cabeceras de pista** más discretas.
* **Página Importar** nueva: tarjetas con ícono y descripción y proyectos recientes con carpeta y fecha.
* **Configuración** por secciones con iconos y tarjetas (General · Reproducción · Exportación y rendimiento · Mejora de video · Actualizaciones).

**Extensiones, instalación y licencia**

* **Menú Herramientas:** plugins de la comunidad y una conexión opcional para agentes de IA (MCP), apagada por defecto.
* **Instalador .exe y versión portable**, con una autoprueba del ejecutable antes de publicarlo.
* **Arreglos:** los efectos vuelven a funcionar con FFmpeg 9; audio y monitor de Origen sin congelarse (PySide6 6.12.1).
* **Software libre:** licencia GNU GPL v3 o posterior.

Lo de versiones anteriores está en [docs/HISTORIAL.md](docs/HISTORIAL.md).

## Capturas

| | |
|---|---|
| ![Importar](docs/capturas/importar.png) | ![Color](docs/capturas/color.png) |
| **Importar:** tarjetas y proyectos recientes | **Color:** Cat Color con ruedas y curvas |
| ![Exportar](docs/capturas/exportar.png) | ![Configuración](docs/capturas/preferencias.png) |
| **Exportar:** cola, ajustes y resumen | **Configuración** por secciones |

## Abrir desde el código (Windows)

1. Instala Python 3.11 o más nuevo y FFmpeg (`winget install ffmpeg`; cierra y abre la terminal después).
2. En la carpeta del proyecto: `pip install -r requirements.txt`
3. Abre el programa: `python cat_cinema_studio_pro.py`

Pruebas: `python -m unittest discover -s tests` (las de ventana se activan solas si está PySide6).

## Disposición

Páginas arriba: **Importar · Edición · Recorte · Color**, y el botón **Exportar** a la derecha. En el menú **Espacio de trabajo**
hay seis más (Ensamblaje, Efectos, Audio, Subtítulos y gráficos, Vertical y Todos los paneles); todos se pueden cambiar, guardar y
restablecer, y cualquier panel se desacopla en una ventana aparte. La lista de paneles está en `docs/PANELES.md`.

## Atajos

Son los atajos de siempre en la edición de video. Lista completa dentro del programa con **F1**. Los más usados:

`Espacio` reproducir · `J K L` atrás/stop/adelante (repetir = más rápido) · `I` `O` entrada/salida (en Origen o en la
Secuencia según el panel enfocado) · `,` `.` insertar/sobrescribir · `Ctrl+K` cortar · `Q` `W` recorte ripple ·
`E` extender edición · `;` `'` levantar/extraer · `M` marcador · `Ctrl+L` enlazar · `Mayús+E` activar/desactivar clip ·
`F` fotograma de coincidencia · `Ctrl+M` exportar · `Ctrl+Z` deshacer.

`T` añade un texto directamente en el cabezal.
Herramientas: A (pista hacia delante), B (ripple), N (rolling), R (rate stretch), Y (slip), U (slide), H (mano), Z (zoom). Los atajos se cambian en **Ayuda → Personalizar atajos…**

## Línea de tiempo

* Ondas de audio (también reflejan el volumen del clip), miniaturas, fundidos.
* **Línea blanca de volumen** en los clips de audio: arrástrala arriba/abajo (se pega al 100 %); **Ctrl+clic** sobre ella (o sobre
  la de opacidad en los de video) pone o quita un keyframe.
* **Tiradores de fundido** en las esquinas de arriba del clip (salen al pasar el ratón): arrástralos para el fundido de entrada o de salida.
* `Alt + arrastrar` duplica un clip · `Alt + flechas` lo empuja.
* Mover clips entre pistas, recortar por los bordes, imán, selección por recuadro, ripple.
* `Ctrl + rueda` zoom horizontal · `Alt + rueda` (o botones ▮+ ▮−) altura de pistas · rueda del medio: desplazar.
* **Alto de una sola pista:** arrastra el borde de abajo de su cabecera (`Mayús`: todas las de su tipo) o haz doble clic
  en la cabecera (alta / normal). El botón «Pistas» las devuelve todas a la altura estándar. Es solo vista: no entra en
  deshacer ni hace recalcular el visor, y se guarda con el proyecto.
* Marcadores de secuencia (verdes en la regla), clips desactivables, pistas con ojo/silencio y candado.

## GPU (NVIDIA, AMD o Intel)

Al abrir, el programa detecta en segundo plano las tarjetas gráficas y **prueba** de verdad cada codificador: **NVENC** (NVIDIA),
**AMF** (AMD) o **Quick Sync** (Intel), empezando por la gráfica con más memoria. Si funciona, exporta con ella (H.264,
H.265/HEVC o AV1 según la tarjeta); si no hay GPU, o algo falla a mitad del render, reintenta solo con la CPU
(libx264 / libx265 / SVT-AV1). Al reproducir material pesado (4K, H.265, 60 fps…) la gráfica también decodifica
(NVDEC en NVIDIA, D3D11VA en AMD e Intel). Puedes forzar «Solo CPU» en **Configuración → Exportación y rendimiento**,
donde también ves qué GPU se detectó.

Los filtros (escalado, capas, textos) van en la CPU, repartidos en varios hilos; moverlos a la GPU es parte del
motor de render final, que se hará al final.

## Proxies

**Clip → Crear proxies…** genera copias ligeras (360p–1080p, a elección en Configuración) en segundo plano, con la GPU si
la hay. El botón **Proxy** del monitor de Programa (o *Clip → Usar proxies*) alterna entre proxies y originales.
**La exportación siempre usa los originales.**

## Propiedades, Controles de efectos y keyframes

Selecciona un clip y abre **Propiedades** (sección *Transformar*, siempre arriba) o **Controles de efectos**:

- **Posición, Escala** (casilla «Escala uniforme»), **Rotación**, **Punto de anclaje** y **Opacidad**; el **Volumen** (en dB) aparece con los clips de audio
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

*Exportar → sección **Mejora de video*** (se activa con una casilla; apagada, exporta como siempre).
Reúne todas las funciones de tu rescalador sin su interfaz: resolución final 1080p/2K/4K, perfiles de IA (Real-ESRGAN),
limpieza previa, intensidad, estabilizador de parpadeo, nitidez, grano, modo de potencia, pausa por temperatura de la GPU,
modo prueba de 5 s, vista previa de un fotograma (original vs. mejorado) y diagnóstico. Hay presets de fábrica y los tuyos
(«Guardar preset…»). Las preferencias que se recuerdan entre proyectos están en **Configuración → Mejora de video**.

* Funciona en dos etapas: se renderiza la secuencia a su resolución nativa (solo el rango elegido) y luego se mejora.
* **Motor Clásico** (Lanczos): no usa IA ni necesita GPU.
* **Motor IA**: lo hace Cat AI y ya viene dentro del instalador y de la versión portable (no hay que instalar ni descargar
  nada). Usa la tarjeta gráfica de cualquier marca o, si no hay, el procesador (más lento). Desde el código, los modelos
  se preparan una vez con `python packaging/convert_enhance.py catai` (pide PyTorch para CPU y `onnx`, solo para eso).
* Si falta algo, la pestaña lo dice con claridad (no se simula nada).
* **Rango de exportación:** toda la secuencia, marcas I/O o personalizado (inicio y fin exactos).

## Plugins (rescalador RTX y herramientas propias)

Mira `plugins/_ejemplo_rescalador.py` y `pyedit/plugins.py`: un archivo `.py` en la carpeta `plugins/` con
`register(api)` se carga al arrancar; si falla, el editor abre igual y anota el error en el log. La guía completa está en
[docs/PLUGINS.md](docs/PLUGINS.md).

En el menú **Herramientas** están los plugins de la comunidad y la **conexión para agentes de IA (MCP)**, apagada por
defecto: con ella, un asistente de IA puede manejar el programa desde tu equipo ([docs/AGENTES_IA.md](docs/AGENTES_IA.md)).

## Archivos importantes

* Proyecto: extensión **`.ccsp`**. Datos del usuario (ajustes, caché, proxies, log): `%LOCALAPPDATA%\KimeraStudios\CatCinemaStudioPro`
  (el log es `cat_cinema_studio_pro.log`); en la versión portable, la carpeta `datos` junto al .exe.
* `editor/` interfaz (Qt) · `pyedit/` motor sin interfaz (`docs/MOTOR_pyedit.md`) · `tests/` pruebas.

## Pendiente

Lo que falta y en qué versión llega está en el [mapa de funciones](docs/MAPA_DE_FUNCIONES.md) (al final, *Plan por versiones*).
Lo principal:

* **2.0.1 / 2.0.2:** rotar textos, panorámica con vista previa, reproducir al revés, fundido cruzado automático, importar LUT y
  elementos generados (color sólido, negro, barras).
* **2.1:** varias secuencias independientes, curvas de velocidad, bajar la música sola cuando hay voz, rodillo de créditos y
  edición por transcripción.
* **Más adelante:** menú Ajustar (zoom) del monitor de Programa, herramientas pluma y rectángulo, fundido de audio dentro de las
  transiciones (hoy usan fotogramas congelados como margen) y el **motor de render final** (GPU de punta a punta, caché de render,
  previsualización en tiempo real).

## Licencia

Cat Cinema Studio Pro es **software libre** bajo la [GNU General Public License v3 o posterior](LICENSE), la misma familia
de licencias que usa Blender. Puedes usarlo gratis para lo que quieras (también para trabajos comerciales), estudiar el
código, cambiarlo y compartirlo. Si compartes una versión cambiada, tiene que seguir siendo libre y con su código.
Se ofrece sin ninguna garantía.

El FFmpeg incluido en las descargas tiene su propia licencia (GPL), en `ffmpeg/LICENSE.txt`.
