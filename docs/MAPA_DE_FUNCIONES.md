# Mapa de funciones — Cat Cinema Studio Pro 2.0

Todas las funciones y apartados del programa, comparados con lo que se espera de un editor de video profesional:
qué hace cada parte, qué le falta y cómo se comprobó que funciona.

**Estado:** ✔ completo · ◐ funciona pero le falta algo · ○ no está todavía.

**Cómo se comprobó (diciembre de 2026):**

- Se abrió el programa con un proyecto real (dos clips con audio, un texto) y se ejecutaron **todas las acciones de
  todos los menús y submenús**, una por una: unas 210 acciones y **ningún error**. También las 108 opciones del
  clic derecho de la línea de tiempo, los paneles y los monitores.
- **Prueba de punta a punta:** un proyecto con disolvencia, efecto, imagen con keyframes, fundido, texto, música y
  capa de ajuste se guarda, se reabre, se exporta (completo, entre entrada y salida, solo audio, EDL/OTIO/XML) y el
  fotograma del visor en pausa se compara con el del archivo exportado: son iguales.
- Pasaron las 983 pruebas automáticas, incluidas exportaciones reales con FFmpeg y Cat AI en la GPU.
- El programa compilado (.exe) pasó su autoprueba: exportación, Cat AI recorta, escucha y detecta caras.

En esta revisión se añadió lo que faltaba de lo esencial: copias automáticas con recuperación, volver a enlazar
medios, guardado seguro, el diálogo completo de velocidad/duración, el clic derecho completo sobre un clip y
exportar solo audio.

---

## 1. Proyecto y archivos (menú Archivo)

| Función | Qué se espera | Estado |
|---|---|---|
| Nuevo / abrir / guardar / guardar como / guardar una copia / revertir | Lo básico de cualquier editor | ✔ |
| Proyectos recientes y medios recientes | Acceso rápido | ✔ |
| **Copias automáticas y recuperación** | Si el programa se cierra mal, no se pierde el trabajo | ✔ **nuevo**: cada 3 min (Preferencias), recupera al abrir, *Abrir una copia automática…* |
| **Guardado seguro** | Un corte de luz al guardar no debe estropear el proyecto | ✔ **nuevo** (archivo temporal + cambio al final) |
| **Volver a enlazar medios** | Archivos movidos o renombrados: buscarlos en otra carpeta | ✔ **nuevo** (al abrir y en *Archivo → Volver a enlazar medios que faltan…*) |
| Intercambio con otros editores (EDL, OpenTimelineIO, XML) | Exportar e importar líneas de tiempo | ✔ |
| Secuencias anidadas: anidar, abrir y editar dentro, desanidar a las pistas (Ctrl+Z deshace) | Proyectos grandes por partes | ✔ |
| Varias secuencias independientes por proyecto | Proyectos grandes por partes | ○ (2.1) |
| Abrir con doble clic (.ccsp) | Asociación de archivos | ✔ (instalador) |

## 2. Medios: Proyecto, Navegador de medios, Metadatos, Información

| Función | Qué se espera | Estado |
|---|---|---|
| Importar archivos y carpetas, arrastrar a la ventana | Básico | ✔ |
| Contenedores (bins) anidados, mover, renombrar, buscar | Organizar | ✔ |
| Miniaturas y forma de onda | Ver el contenido | ✔ |
| Información del medio (formato, códec, resolución, audio) | Saber qué es cada archivo | ✔ |
| Metadatos de registro (escena, toma, comentario…) | Rodajes organizados | ✔ |
| Proxies (copias ligeras) y aviso en equipos modestos | Editar material pesado con fluidez | ✔ |
| Subclips (trozos de un medio como elementos del proyecto) | Organizar tomas largas | ○ (2.0.x) |
| Elementos generados: color sólido, negro, barras | Fondos y pruebas | ○ (2.0.1) |

## 3. Monitores: Origen y Programa

| Función | Qué se espera | Estado |
|---|---|---|
| Reproducir, J/K/L, fotograma a fotograma, ir a cortes | Básico | ✔ |
| Marcas de entrada/salida, Insertar, Sobrescribir (edición de tres puntos básica) | Básico | ✔ |
| Campo de tiempo escribible, márgenes seguros, bucle, resolución de reproducción | Profesional | ✔ |
| Controles directos sobre la imagen (mover, escalar, girar, ancla) | Profesional | ✔ |
| Exportar fotograma, pantalla completa, fotograma de coincidencia (F) | Profesional | ✔ |
| Zonas que tapan las apps (vertical) | Shorts / Reels | ✔ |
| Modo de recorte con doble visor (trim) | Ajuste fino de cortes | ◐ (espacio *Recorte*; sin vista dividida del corte) |

## 4. Línea de tiempo (Secuencia)

| Función | Qué se espera | Estado |
|---|---|---|
| Pistas de video y audio: añadir, quitar, renombrar, silenciar, solo, ocultar, candado | Básico | ✔ |
| Pista de destino y bloqueo de sincronía | Profesional | ✔ |
| Herramientas: selección, pista hacia delante, ripple, rolling, rate stretch, cuchilla, slip, slide, mano, zoom | Profesional | ✔ |
| Cortar / copiar / pegar / pegar insertando, borrar con ripple, levantar, extraer, cerrar huecos | Básico | ✔ |
| Empujar con Alt+flechas, duplicar con Alt+arrastrar, imán | Profesional | ✔ |
| Marcadores (de rango, de capítulo, con nombre y color), seguir a las ediciones ripple | Profesional | ✔ |
| Etiquetas de color de clip, activar/desactivar clip | Profesional | ✔ |
| Keyframes de volumen dibujados en el clip (Ctrl+clic) | Profesional | ✔ |
| **Clic derecho con las acciones del clip** | Velocidad, renombrar, congelar, color… a mano | ✔ **ampliado** |
| Fundido cruzado automático al solapar clips | Comodidad | ○ (2.0.x; hoy se arrastra la transición) |
| Agrupar clips (sin enlazar) | Mover bloques | ○ (2.1) |

## 5. Clip: velocidad, congelado, transformación

| Función | Qué se espera | Estado |
|---|---|---|
| **Velocidad / duración** | Velocidad y duración unidas, mover lo siguiente, varios clips | ✔ **nuevo diálogo** (el audio conserva el tono) |
| Rate stretch con el ratón | Ajustar al hueco | ✔ |
| Fotograma congelado | Básico | ✔ |
| Reproducir al revés | Efecto habitual | ○ (2.0.1: necesita un render intermedio para no gastar memoria) |
| Curvas de velocidad (rampas) | Profesional | ○ (2.1) |
| Rellenar el cuadro, convertir en vertical 9:16, reencuadre automático que sigue a las personas | Redes sociales | ✔ |

## 6. Propiedades y Controles de efectos (keyframes)

| Función | Qué se espera | Estado |
|---|---|---|
| Transformar (posición, escala, rotación, ancla, opacidad) siempre arriba | Profesional | ✔ |
| Keyframes con cronómetro ◀ ◆ ▶, interpolación, ir al anterior/siguiente | Profesional | ✔ |
| Audio del clip en dB con keyframes | Profesional | ✔ |
| Texto: fuente del sistema, negrita/cursiva, tamaño, color, fondo, opacidad | Profesional | ✔ |
| Rotar textos | Habitual | ○ (2.0.1) |
| Panorámica por clip con vista previa | Habitual | ◐ (efecto *Panorama* al exportar; la vista previa no panea) |

## 7. Efectos y transiciones

| Función | Qué se espera | Estado |
|---|---|---|
| Biblioteca de efectos de video (26) y de audio (23), pila por clip, preajustes | Profesional | ✔ |
| Clave de croma con gotero, clave de luminancia | Profesional | ✔ |
| Transiciones de video (disolver, fundidos, barridos, deslizamientos) con duración editable; fundidos de audio por clip | Profesional | ✔ |
| Capas de ajuste (color, efectos y movimiento para todo lo de abajo) | Profesional | ✔ |
| Transición de zoom | Habitual en redes | ○ |

## 8. Color: Cat Color y Ámbitos de video

| Función | Qué se espera | Estado |
|---|---|---|
| Básico, saturación/vibración, ruedas, HSL, curvas, creativo, viñeta | Profesional | ✔ |
| 18 looks con intensidad y miniaturas reales | Profesional | ✔ |
| Forma de onda, parada, histograma, vectorscopio | Profesional | ✔ |
| Importar LUT (.cube) | Muy habitual | ○ (2.0.1) |
| Igualar el color entre dos clips | Profesional | ○ (2.1) |
| Color por nodos | Avanzado | ○ (2.1) |

## 9. Audio: Mezclador, Medidores, Sonido esencial

| Función | Qué se espera | Estado |
|---|---|---|
| Mezclador por pista (fader, panorámica, silencio, solo) y maestro | Profesional | ✔ |
| Medidores con retención de pico | Profesional | ✔ |
| Sonido esencial: Diálogo / Música / Efectos / Ambiente, normalizar sonoridad | Profesional | ✔ |
| Bajar la música automáticamente cuando hay voz (ducking) | Muy habitual | ○ (2.1; Cat AI ya detecta la voz) |
| Buses / submezclas | Avanzado | ○ |

## 10. Texto, títulos y subtítulos

| Función | Qué se espera | Estado |
|---|---|---|
| Texto en el cabezal, plantillas (título, tercio inferior, créditos…) | Básico | ✔ |
| Subtítulos: importar/exportar SRT y VTT, editor en el panel Texto | Profesional | ✔ |
| **Subtítulos automáticos con Cat AI** (en el equipo, sin internet) | Profesional | ✔ |
| Animación pop con EasyCap | Redes sociales | ✔ |
| Créditos que se desplazan (rodillo) | Habitual | ○ (2.1) |
| Editar el video borrando texto de la transcripción | Avanzado | ○ (2.1) |

## 11. Cat AI y herramientas propias

| Función | Qué hace | Estado |
|---|---|---|
| Scratching Cat (G) | Recorta un sujeto pintando encima y lo sigue en todo el clip | ✔ |
| Seguimiento de objetos y «Vincular al seguimiento» | Textos y clips que siguen a un objeto | ✔ |
| Estabilizar | Fijo o suave, con recorte | ✔ |
| Reencuadre automático | Sigue a las personas al pasar a vertical | ✔ |
| EasyCut | Montaje automático: ordenar, quitar silencios, zoom, disolvencias | ✔ |
| Cat Clipper | Los mejores momentos de un directo, ya editados | ✔ |
| GPU con vuelta automática al procesador si la GPU va lenta | Rendimiento | ✔ |
| Scratching Cat «un clic» y control de consistencia | Más rápido | ○ (2.0.1) |

## 12. Exportar

| Función | Qué se espera | Estado |
|---|---|---|
| MP4, MOV y MKV con H.264 / H.265 / AV1; la GPU (NVIDIA, AMD o Intel) con respaldo en la CPU | Profesional | ✔ |
| **Solo audio: WAV, FLAC, MP3, M4A** | Muy habitual | ✔ **nuevo** |
| Rango (todo, entrada/salida, personalizado) con minilínea | Profesional | ✔ |
| Cola de exportación | Profesional | ✔ |
| Mejora de video (reescalado y limpieza) | Avanzado | ✔ |
| Fotograma como imagen, EDL/OTIO/XML, subtítulos, marcadores | Profesional | ✔ |
| Preajustes por plataforma (YouTube, Shorts…) | Comodidad | ◐ (calidad por códec; vertical con *Convertir en vertical*) |
| **WebM (VP9 o AV1, sonido Opus), ProRes 422 HQ en MOV y GIF animado** | Habitual | ✔ **nuevo** (la lista de Calidad muestra solo lo que admite cada formato; GIF hasta 25 fps, sin sonido) |
| **Tasa de bits a elegir (video y audio)** | Habitual | ✔ **nuevo** (calidad constante, VBR o CBR con tasa sugerida y peso aproximado) |
| **Sección Audio en Exportar** | Habitual | ✔ **nuevo** (tasa de 96 a 320 kbps, 48 o 44,1 kHz, estéreo o mono, 16 o 24 bits en WAV y ProRes) |

## 13. Ventana, ajustes y extensiones

| Función | Qué se espera | Estado |
|---|---|---|
| Espacios de trabajo (10, editables), paneles acoplables y desacoplables | Profesional | ✔ |
| Atajos de teclado personalizables y su ayuda (F1) | Profesional | ✔ |
| Preferencias (tema, capturas, reproducción, copias automáticas, codificador, proxies) | Básico | ✔ |
| Ajuste automático al equipo (ligero / medio / potente) | Rendimiento | ✔ |
| Plugins de la comunidad (`docs/PLUGINS.md`) | Extensible | ✔ |
| Conexión opcional para agentes de IA (MCP, `docs/AGENTES_IA.md`) | Extensible | ✔ |
| Buscar actualizaciones | Básico | ✔ |
| Notas del proyecto, Historial, Eventos, Progreso, Código de tiempo | Profesional | ✔ |
| Multicámara | Avanzado | ○ (2.1+) |

---

## Plan por versiones

- **2.0.1 / 2.0.2 (parches):**
  - rotar textos y panorámica por clip con vista previa;
  - reproducir al revés y fundido cruzado automático;
  - importar LUT y elementos generados (color sólido, negro, barras);
  - Scratching Cat «un clic» y control de consistencia, «Duplicar en pista superior», Cat AI más ligero (fp16).
- **2.1:**
  - varias secuencias independientes, curvas de velocidad;
  - ducking automático, rodillo de créditos, edición por transcripción;
  - igualar color, color por nodos, motor 3D;
  - complemento EasyVidDW.
