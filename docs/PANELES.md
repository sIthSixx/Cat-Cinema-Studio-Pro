# Paneles de Cat Cinema Studio Pro 1.05

Cada panel usa los nombres nativos de un editor profesional (Premiere Pro). Todo lo que hacen se aplica de verdad al video
(vista previa en el monitor + exportación con FFmpeg).

## Cómo funciona la ventana (1.01, ajustada en 1.02)

* **Barra superior:** a la izquierda el nombre del proyecto y el menú de espacios; **en el centro** las páginas
  (**Importar · Edición · Recorte · Color**); **en la esquina derecha** el botón **Exportar**.
* **Paneles acoplables propios:** cada panel vive en un grupo de pestañas. Se pueden **cerrar** (✕ de la pestaña),
  **redimensionar arrastrando cualquier divisor** (esquina o borde), **arrastrar una pestaña** a otro grupo (soltar al centro = pestaña;
  en un borde = divide el grupo), **maximizar** un grupo (menú ≡ del grupo) y reabrir desde **Ventana**.
* **Espacios de trabajo:** Importar, Edición, Recorte, Color, Ensamblaje, Efectos, Audio, Subtítulos y gráficos, Todos los paneles.
  Los cambios que haces en uno se recuerdan solos. Menú de espacios / **Ventana → Espacios de trabajo**: *Restablecer*, *Guardar cambios*,
  *Guardar como nuevo…*, *Editar espacios…* (renombrar y borrar los tuyos).
* Las columnas finas (Herramientas y Medidores) conservan su ancho al cambiar el tamaño de la ventana.

## Menús

**Archivo** (Nuevo, Abrir, reciente, Guardar, Guardar como, **Guardar una copia**, **Revertir**, Importar, **Exportar ▸** medios, fotograma, EDL,
OpenTimelineIO, Final Cut XML, subtítulos, marcadores CSV · **Importar desde otro editor ▸** EDL/OTIO) · **Edición** · **Clip** (insertar/sobrescribir, enlazar,
activar, texto, color, **Velocidad/duración**, **Fotograma congelado**, proxies) · **Secuencia** (render de vista previa, pistas, ediciones, **Cerrar hueco**,
Levantar/Extraer, zoom, herramientas) · **Marcadores** · **Gráficos y títulos** (plantillas, subtítulos .srt/.vtt) · **Ver** · **Ventana** · **Ayuda**.

## Novedades de la 1.02 en los monitores y Exportar

* **Monitor de Programa:** el tiempo es un campo (clic y escribe: `1000` = 00:00:10:00, `1.00` = 1 s, `+15` / `-1.00` = relativo; arrastrarlo mueve el cabezal por fotogramas). Menú **⚙**: *Márgenes seguros*, *Reproducir en bucle (lo marcado con I y O)*, *Resolución de reproducción*.
* **Exportar** (Ctrl+M o botón de la esquina): tres columnas. **Izquierda:** Destinos y *Cola de exportación* (↑ ↓ ⏹ ↻ ✕, *Iniciar la cola*, *Detener*, *Quitar los terminados*). **Centro:** preset y secciones plegables *Archivo de medios* y *Mejora de video*. **Derecha:** vista previa y rango (la misma minilínea de Origen). *Agregar a la cola* guarda una copia del proyecto con esos ajustes; *Exportar* sigue exportando al momento.
* **Secuencia ▸ Ajustar la secuencia al medio seleccionado** (también en el menú del panel Proyecto): copia resolución y fps de un medio, con deshacer.

## Páginas

| Página | Qué muestra |
|---|---|
| **Importar** | Proyecto/Navegador/Información/Marcadores/Historial, monitor de Origen y la Secuencia. |
| **Edición** | Origen·Controles·Mezclador | Programa, Propiedades·Gráficos·Sonido esencial·Texto, Proyecto/Efectos y la Secuencia con Herramientas y Medidores. |
| **Recorte** | Doble visor (Origen + Programa), Controles, Secuencia grande. |
| **Color** | **Cat Color**, Controles, Efectos y Secuencia. |

## Paneles

* **Proyecto** — medios y contenedores (bins) como pestañas, búsqueda, importar, arrastrar a la secuencia.
* **Controles de efectos** — Movimiento, Opacidad, Volumen y la pila de efectos del clip (cronómetro, keyframes, interpolación, activar/desactivar, mover, quitar). Incluye las **Transiciones** de entrada/salida del clip.
* **Propiedades** — cabecera con el color de etiqueta y el nombre del clip y **secciones plegables** (se recuerda cuáles): **Clip** (nombre, velocidad, duración, fundidos), **Texto** (texto, tamaño, color, posición, fondo; solo clips de texto), **Transformar** (Posición, Anclaje, Escala, Rotación, Opacidad; videos e imágenes) y **Audio** (nivel del clip de audio, también el audio enlazado de un video). Las filas animables tienen **◀ ◆ ▶** (keyframe anterior / agregar o quitar / siguiente) y **↺**; son las mismas propiedades que Controles de efectos.
* **Código de tiempo** — filas que muestran la hora del monitor activo, del Programa o del Origen en timecode, pies+fotogramas (35 y 16 mm), fotogramas, muestras o segundos, como tiempo actual, del medio, duración, entrada/salida o restante.
* **Metadatos** — campos de registro por medio (descripción, escena, toma, nota de registro, comentario, cinta, cliente, ángulo) guardados en el proyecto y clonados con él.
* **Notas del proyecto** — texto libre guardado en el proyecto (con deshacer).
* **Eventos** — registro de avisos y errores del programa con filtro.
* **Ámbitos de video** — forma de onda, parada, histograma y vectorscopios YUV/HLS del fotograma del monitor de Programa (⚙: tipos, espacio de color, brillo, marcas 75/100 %, limitar señal).
* **Progreso** — trabajos en segundo plano (exportaciones, cola, proxies) con barra y tiempo.
* **Cat Color** — corrección y estilo de color propios (ver abajo).
* **Plantillas de gráficos** — títulos listos (inferior, centrado, rótulo…) que crean clips de texto reales en el cabezal.
* **Sonido esencial** — paquetes Diálogo / Música / Efectos / Ambiente que añaden al clip los efectos de audio reales (ecualizador, filtro de graves, antizumbido, reducción de ruido, compresor, normalización…).
* **Mezclador de pistas de audio** — fader (−60…+6 dB), panorámica, silencio y solo por pista, maestro. Los medidores leen el nivel real (onda × volumen × fundidos × fader).
* **Medidores de audio** — barras con retención de pico.
* **Efectos** — biblioteca de efectos, looks de Cat Color, preajustes y transiciones. Se aplican con doble clic o **arrastrando sobre el clip** (las transiciones, sobre el borde del clip).
* **Texto** — lista de subtítulos/rótulos de la secuencia: añadir, editar, saltar, **importar y exportar .srt / .vtt**.
* **Marcadores**, **Historial** (deshacer por pasos) e **Información**.

## Pistas: destino y sincronía

Cada cabecera de pista tiene **D** (pista de destino) y **⇄** (bloqueo de sincronía), además de solo, ver/silenciar y candado.
Levantar → pistas de destino. Extraer → destino + sincronía. Insertar, Extraer, Borrar con ripple y Cerrar hueco mueven las pistas con sincronía
(y la pista donde se hace la edición). Una pista bloqueada con candado nunca cambia.

## Monitores

* **Origen**: marcas de entrada/salida, Insertar, Sobrescribir, arrastre de video/audio/ambos.
* **Programa**: reproducción, J/K/L, proxies, controles directos (mover, escalar, girar, ancla), **Levantar** y **Extraer**, **gotero** para Cat Color.
  Con el video en pausa se ve el fotograma exacto que saldrá en la exportación; para ver los efectos en movimiento está la **vista previa renderizada**.

## Herramientas (barra vertical de la secuencia)

Selección (V) · Cuchilla (C) · Seleccionar pista hacia delante (A) · Edición ripple (B) · Slip (Y) · Mano (H) · Zoom (Z) · Texto (T) · Imán (S).
Atajos personalizables en **Ayuda → Personalizar atajos…**

## Cat Color

Módulo de color propio (inspirado en los clásicos de estilización, sin usar nada de Lumetri): Básico (exposición, contraste, luces, sombras,
blancos, negros, temperatura, tinte) → Saturación/Vibración → Ruedas (sombras, medios, luces) → HSL → Curvas → Creativo (grano, nitidez, desenfoque,
resplandor, sepia, blanco y negro) → Viñeta. 18 looks con intensidad, miniaturas reales de cada look sobre el fotograma del cabezal.

**Quitar color (croma) con gotero:** activa el gotero, haz clic en un color del Programa y ese color se elimina **solo en ese clip**
(se pueden añadir varios colores, quitarlos uno a uno, y cada fragmento tras la cuchilla es independiente).

## Fuentes consultadas

Evergreen Help Wiki (Lumetri y keyframes), lista de efectos de Adobe, guía de interfaz de Noble Desktop, Adobe Essential Sound y reseñas de Color Efex.
