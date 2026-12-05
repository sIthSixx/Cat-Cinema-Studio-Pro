# Cat Cinema Studio Pro — Sondeo de lo pedido (2026-10-21)

Leyenda: ✔ hecho y probado · ◐ parcial · ○ pendiente · ⚠ sin verificar en Qt real (solo probado con el simulador de Qt).

> Nota: en tu lista maestra todas las casillas venían marcadas `[x]`. Eso era la plantilla de la lista, no un avance.
> Aquí el estado es el real, comprobado contra el código y las pruebas (490+ pruebas OK en la 1.0).

## 0. Principio rector — evolucionar, no reescribir
| Pedido | Estado |
|---|---|
| Mantener las funciones de la v1 que te gustan | ✔ El código de la v1 se editó en sitio; las 228 pruebas siguen pasando |
| Mantener los temas anteriores | ✔ «Gris Profesional» y «OLED Absoluto» con los colores exactos de la beta 0.0; «Negro Cyber» es el tema nuevo y el predeterminado |
| Mantener la pantalla de selección/personalización de temas | ✔ El diálogo de Configuración es el mismo de la v1 (selector «Tema visual»). Ahora tiene tres temas |
| Sin regresiones | ◐ Hay pruebas automáticas y un simulador de Qt, pero **no puedo abrir Qt real**: lo visual necesita tu captura |

## 1. Render y exportación avanzada
| Pedido | Estado |
|---|---|
| Analizar el rescalador | ✔ `docs/ANALISIS_RESCALADOR.md` (con la tabla de dónde quedó cada función) |
| Funciones del rescalador dentro del motor de render (sin su GUI) | ✔ `pyedit/enhance/` (config, models, post, pipeline, export, gpu, system, preview, diagnostics); 42 pruebas nuevas con FFmpeg real |
| Pestaña completa de exportación avanzada | ✔ «Mejora de video» dentro de Exportar ⚠ (verificada con el simulador de Qt; falta tu captura) |
| Preferencias globales en Ajustes | ✔ sección «Mejora de video» en Configuración (motor, perfil, carpeta de modelos, potencia, temperatura, avisos); el selector de tema sigue igual |
| Cada función opcional | ✔ interruptor general + cada ajuste se puede dejar apagado |
| Presets de exportación guardables | ✔ 4 de fábrica (no borrables) + los tuyos (guardar/cargar/borrar) |
| Rango de exportación con campos precisos | ✔ Toda la secuencia / marcas I-O / personalizado (inicio y fin exactos) |
| Minilínea visual del rango | ○ Va con el componente de línea de tiempo reutilizable (Fase 3) |
| Coherencia: lo elegido se aplica al render real | ✔ probado: grano, nitidez, rango y tamaño llegan al archivo exportado |
| Formato `.cat` con proyecto incrustado | ✔ también con la mejora activada |
| NVENC/NVDEC con respaldo CPU, detección GTX/RTX | ✔ (el respaldo está probado; NVENC en sí no se puede ejecutar aquí) |
| IA con Real-ESRGAN en tu GPU | ⚠ Código escrito y conectado; **necesita probarse en tu PC** (torch + CUDA no existen en mi entorno). Si falta algo, la pestaña lo dice y puedes usar el motor Clásico |

## 2. Línea de tiempo
| Pedido | Estado |
|---|---|
| Ondas de audio, zoom, varias pistas, imán | ✔ |
| Scroll vertical y regla fija, altura de pista automática | ✔ |
| Pistas extra de video y audio | ✔ |
| Colores: video amarillo, audio rojo, variaciones WAV/MP3/MP4, imágenes azul-magenta | ✔ |
| Miniaturas de video a lo largo del clip (tira de fotogramas) | ✔ una sola pasada de FFmpeg por archivo, en caché ⚠ dibujo verificado con simulador |
| Zoom adaptativo (bloques sólidos al alejarse o con pistas/clips diminutos) | ✔ lógica probada ⚠ |
| Componente reutilizable (monitor, exportar, principal) | ✔ `MediaStrip` + `strip_logic` + `strip_paint`; lo usan el monitor de origen y el rango de exportación; la línea principal comparte el dibujo |
| Silenciar/solo por pista | ✔ botones en la cabecera de cada pista; el render y la reproducción los respetan |
| Etiquetas de color de clip | ✔ clic derecho → «Etiqueta de color» (franja visible en el clip) |
| Alt+arrastrar duplica, Alt+flechas empuja | ○ |

## 3. Monitores y arrastre
| Pedido | Estado |
|---|---|
| Monitor de origen / de programa, J-K-L, marcas I/O | ✔ |
| Línea de tiempo nueva (miniaturas + onda + I/O + zoom) en el monitor de origen | ✔ banderas arrastrables, la barra inferior mueve el rango, rueda = zoom, botón derecho = desplazar ⚠ |
| Minilínea del rango de exportación | ✔ sincronizada con los campos de inicio/fin |
| Arrastrar solo video / solo audio | ✔ botones en el monitor de origen |
| Agarre: mantener el clic sobre la pantalla y arrastrar = video + audio juntos | ✔ (350 ms de espera) |
| Sincronía e indicadores de destino | ✔ mismo instante y rango para ambos; la línea de tiempo marca la pista de cada componente |

## 4. Controles del clip y keyframes (Beta 0.3)
| Pedido | Estado |
|---|---|
| Panel con posición, escala (candado uniforme / no uniforme), rotación, punto de anclaje, opacidad | ✔ «Controles del clip → Movimiento y animación» ⚠ (probado con simulador de Qt) |
| Cronómetro por propiedad (apagarlo borra los keyframes) | ✔ |
| Agregar/quitar keyframe, anterior/siguiente, restablecer | ✔ botones ◀ ◆ ▶ ↺ |
| Cambiar un valor en una propiedad animada crea un keyframe | ✔ (en posición y anclaje se crean los dos ejes) |
| Interpolación: lineal, Bézier, Bézier automático (spline monótona), entrada suave, salida suave, mantener | ✔ las mismas curvas en la interfaz y en el render (probado) |
| Arrastrar un keyframe en el tiempo; soltarlo sobre otro lo reemplaza | ✔ en el carril de cada fila |
| Arrastrar un keyframe en valor / manijas Bézier / gráfica de velocidad | ○ pendiente |
| Controles directos en el monitor (mover, escalar con esquinas, girar, mover el anclaje; Mayús = eje / 15°) | ✔ ⚠ un solo paso de deshacer por arrastre |
| Cada fragmento tras la cuchilla conserva sus propiedades y la curva continúa sin saltos | ✔ probado en el render; recortar el borde izquierdo, cambiar la velocidad y mover también conservan la curva |
| Controles según el tipo de medio | ✔ video/imagen: movimiento y opacidad; audio: volumen (con keyframes, también en el render y en la vista previa); video con audio enlazado: ambos; texto: sus propiedades de siempre |
| Exportación coincide con lo que se ve | ✔ el render usa un solo grafo de FFmpeg; la vista previa en pausa es el fotograma exacto de ese mismo motor |
| Rotación/opacidad en vivo durante la reproducción | ◐ en reproducción se ven posición y escala; con el video en pausa se muestra el fotograma exacto con todo |
| Límite conocido | la posición final se redondea al píxel de la secuencia (un movimiento muy lento avanza de 1 px en 1 px) |

## 5. Tracking
| Pedido | Estado |
|---|---|
| Todo (cursor «+», análisis adelante/atrás, diálogo de nombre, carpeta Tracks, «Enlazar tracking con…», posición/escala/rotación/perspectiva, corrección manual, gestión) | ○ |

## 6. Interfaz
| Pedido | Estado |
|---|---|
| Estilo Premiere, tema oscuro/amarillo, íconos planos SVG | ✔ ⚠ |
| Logo gatito negro, splash, ícono | ✔ provisional (el definitivo lo diseñas tú) |
| Atajos de Premiere | ✔ edición, J/K/L, Q/W/E, `;` `'`, Ctrl+K y herramientas A/B/Y/H/Z (faltan N/U/R, que no tienen herramienta aún) |
| Atajos personalizables | ✔ Ayuda → Personalizar atajos… |
| Limpiar botones inútiles o duplicados | ○ |
| Paneles desacoplables, reacoplables, distribución guardada | ◐ Ya existen como docks de Qt con guardado del estado; falta revisarlos con tu captura |
| Diseño adaptable (ventanas estrechas) | ○ |
| Gestión de archivos del proyecto como Premiere (carpetas/bins) | ✔ contenedores como pestañas |

## 7. Créditos
| Pedido | Estado |
|---|---|
| Tú, creador y titular de todos los derechos | ✔ provisional (splash, Acerca de, copyright) |
| Vibe Code Lab solo como sello secundario | ✔ |
| Créditos definitivos | ○ Al final, como pediste |

## 8. Reglas generales
| Pedido | Estado |
|---|---|
| Nada decorativo ni simulado | ✔ por ahora: lo no hecho figura como pendiente |
| Análisis/miniaturas fuera del hilo de la interfaz | ○ (aplica a lo que falta) |
| Errores sin perder el proyecto | ◐ |

---

# Cómo funciona un editor profesional (lo que tomo como regla)

Fuentes: documentación y guías de Adobe/Avid/Vegas ya listadas en `HOJA_DE_RUTA.md`, más las consultadas hoy:
[Export settings — Wipster](https://wipster.io/blog/understanding-premiere-pros-confusing-export-settings) ·
[Keyframes — Evergreen Help Wiki](https://helpwiki.evergreen.edu/wiki/index.php/Keyframe_Editing_-_PP).

**Exportar (Premiere):** rango de origen (secuencia entera, entrada/salida de secuencia, área de trabajo, personalizado), escalado de origen,
formato/códec/preset, pestañas de Video / Audio / Efectos, «calidad máxima de render», «profundidad de bits máxima», «usar previsualizaciones»,
interpolación de tiempo (muestreo de fotogramas, mezcla, flujo óptico) y cola. → Mi pestaña de exportación sigue ese orden y añade «Mejora».

**Controles de efectos y keyframes (Premiere):** Movimiento (Posición, Escala, Escala uniforme, Rotación, Punto de anclaje), Opacidad; cronómetro por
propiedad (apagarlo borra sus keyframes); botón agregar/quitar keyframe; flechas anterior/siguiente keyframe; cambiar un valor sin keyframe en un
punto con animación crea uno; interpolación Lineal, Bézier, Bézier automático, Bézier continuo, Mantener (hold), Ease in/out; arrastrar en el
tiempo y en valor; soltar sobre otro lo reemplaza. → Este es el contrato de la Fase 4.

**Lógica de edición profesional que aún falta y entra en la lista:** apuntar pistas de origen (patching) y pistas objetivo, bloqueo de sincronía (sync lock),
edición de tres puntos, modos de recorte (ripple, rolling, slip, slide), Alt+arrastrar duplica, marcado de clips con etiquetas de color.

---

# Versión 1.0 — qué entra y qué no

**Entra (verificado con FFmpeg real y/o el simulador de Qt):** páginas Importar/Edición/Recorte/Color/Exportar con paneles nativos;
Controles de efectos, Propiedades, Cat Color, Plantillas de gráficos, Sonido esencial, Mezclador y Medidores; efectos y looks reales en el render;
croma por gotero por clip (cada fragmento independiente); transiciones y vista previa renderizada; Levantar/Extraer; herramientas A/B/Y/H/Z;
atajos personalizables; solo/silencio y etiquetas de color.

**Límites conocidos:** la interfaz no se ha abierto con Qt real ⚠; la IA de mejora y NVENC necesitan tu PC; durante la reproducción en vivo los efectos
se ven con la vista previa renderizada (o en el fotograma exacto en pausa); las transiciones usan fotogramas congelados como margen y no mezclan el audio;
la posición se redondea al píxel.

**Después de la 1.0:** tracking (Fase 5), herramientas N/U/R, Alt+arrastrar duplica, gráfica de velocidad/manijas Bézier, menús Ajustar/Calidad del monitor,
pluma/rectángulo, buses de audio, LUT .cube, scopes, motor de render final (GPU de punta a punta).


---

# Versión 1.05 — qué cambia

**Entra:** selección de huecos (Controller.select_gap / selected_gap, borrar con ripple cierra el hueco) y el panel Ámbitos de video
(`editor/scopes_logic.py` + `editor/scopes_panel.py`, fotograma tomado del servidor de fotogramas). 648 pruebas, incluida una con barras
SMPTE reales que comprueba que cada barra cae sobre su marca del vectorscopio. **Límite:** el cálculo es Python puro sobre una señal
diezmada a 240×135 (suficiente para leer niveles y tonos, menos fino que en FilmCraft); Qt real sin ejecutar aquí.

# Versión 1.04 — qué cambia

**Entra:** bloqueo de sincronía y pista de destino por pista (modelo `Track.sync_lock` / `Track.target`, operaciones de `pyedit/project.py`, botones en la cabecera de la secuencia);
Propiedades en secciones plegables con filas de keyframes (`editor/props_logic.py`, `editor/props_rows.py`); cinco paneles nuevos (Código de tiempo, Metadatos, Notas, Eventos, Progreso,
lógica en `editor/inspector_logic.py`); tablero de trabajos para exportación, cola y proxies. 618 pruebas lógicas + simuladores de Qt sin errores.

**Límites honestos:** ⚠ Qt real sigue sin ejecutarse aquí (botones D/⇄ y secciones de Propiedades solo con simulador). **Diferencia con FilmCraft:** al cerrar un hueco o borrar con ripple, FilmCraft rechaza la
edición si otra pista con sincronía tiene material en el tramo; aquí se cierra solo lo que cabe en todas (más tolerante, nunca desincroniza). La pista Crop y el Pan por clip de su panel no existen en nuestro motor (el panorama es por pista, en el Mezclador).
Siguen sin portarse: selección de huecos, Source monitor sobre el servidor de fotogramas, audio mezclado nativo en lugar de un reproductor por pista, y las opciones de Video/Audio de Exportar que nuestro motor no tiene.
Pendientes antiguos (tracking, Alt+arrastrar, render final GPU, Bézier/gráfico de velocidad, pluma/rectángulo, buses, LUT, scopes) siguen igual.

# Versión 1.03 — qué cambia

**Entra:** servidor de fotogramas (`pyedit/framesrv.py`) conectado al monitor de Programa; modo `stream` de `build_render_command`; reloj con precarga (`PlayClock.hold/release`);
página Importar completa; barras y tono. Probado con FFmpeg real (ráfaga, contrapresión, huecos = negro, fallos) y con el simulador de Qt.

**Límites honestos:** ⚠ Qt real sigue sin ejecutarse aquí; el rendimiento real de reproducción (si FFmpeg llega a tiempo a tu resolución) depende de tu equipo.
Si no da abasto, el cabezal salta (se pierden fotogramas) en vez de ir lento. **El monitor de Origen sigue con el reproductor clásico**; el audio del Programa también.
Para afinarlo hace falta tu `cat_cinema_studio_pro.log` y cómo se comporta.

# Versión 1.02 — qué cambia

**Entra (todo con pruebas lógicas; ver «Límites»):** Rolling / Rate stretch / Slip / Slide con las reglas de agarre de FilmCraft; marcadores de rango/capítulo/color y ripple de marcadores;
campo de timecode escribible, márgenes seguros, bucle I/O y resolución de reproducción en el monitor de Programa, con caché de fotogramas exactos; pestaña Exportar en tres columnas con
**cola de exportación real** (probada con FFmpeg: tres trabajos seguidos, sin pisar archivos con el mismo destino); creación de la secuencia a partir del primer clip como un único paso de deshacer y
«Ajustar la secuencia al medio».

**Límites conocidos (honestos):** ⚠ **Qt real sigue sin ejecutarse aquí**: lo visual (columnas de Exportar, menú ⚙, campo de timecode, márgenes seguros) solo se probó con un simulador de Qt.
**No se reescribió el motor de reproducción** (un QMediaPlayer para el video visible + uno por pista de audio): si «la ventana del video» falla en tu equipo, hace falta el
`cat_cinema_studio_pro.log` o una captura para saber exactamente dónde. Sigue sin portarse de FilmCraft: bloqueo de sincronía por pista y selección de huecos, el aspecto nuevo de la línea de tiempo
(el tuyo no se tocó), Source monitor con minilínea propia, y las opciones de la sección Video/Audio de Exportar que nuestro motor no tiene (tamaño/fps/bitrate libres, canales…).
La cola no se guarda entre sesiones.

# Versión 1.01 — qué cambia

**Entra:** sistema de paneles propio (cerrar, redimensionar, mover pestañas, maximizar, espacios guardables) con cabecera Premiere (páginas al centro, Exportar a la derecha);
panel Texto + .srt/.vtt; EDL / OpenTimelineIO / Final Cut XML (exportar; EDL/OTIO también importar) con pruebas de ida y vuelta; Cerrar hueco, Velocidad con ripple, Fotograma congelado,
Guardar copia, Revertir, solo por pista, etiquetas de color.

**Límites conocidos:** ⚠ la nueva ventana **solo se ha verificado con pruebas lógicas y un simulador de Qt**, no con Qt real: el arrastre de pestañas, la colocación de la cabecera y los tamaños
iniciales pueden necesitar ajuste visual. Importar EDL/OTIO solo coloca clips planos (sin anidados) y exige que los archivos existan. No hay AAF/OMF/FCPXML nuevo.
Siguen pendientes los de la 1.0 (tracking, N/U/R, Alt+arrastrar, Bézier, pluma/rectángulo, buses, LUT, scopes, render final GPU).
