# Hoja de ruta — Cat Cinema Studio Pro

Funciones esenciales de un editor de video profesional, tomando como referencia **Premiere Pro**, **Avid Media Composer**
y **Vegas Pro**, ordenadas **de lo más fácil a lo más difícil** de construir en este proyecto (Python + PySide6 + FFmpeg).
Estado: ✔ hecho · ◐ parcial · ○ pendiente.

## Fuentes de la investigación

* [Media Composer vs Premiere Pro (Editors Keys, 2026)](https://www.editorskeys.com/blogs/news/media-composer-vs-premiere-pro-which-video-editing-software-is-best-in-2026)
* [Avid: Media Composer vs Adobe Premiere](https://www.avid.com/resource-center/media-composer-vs-adobe-premiere)
* [Funciones de Vegas Pro](https://vegascreativesoftware.com/vegas-pro/features/)
* [Novedades de Premiere Pro (Adobe)](https://helpx.adobe.com/premiere-pro/using/whats-new/2025-5.html)

Qué aporta cada uno (resumen de esas fuentes):

* **Premiere Pro:** espacios de trabajo y atajos personalizables, herramientas de recorte (ripple, roll, slip, slide),
  edición de tres puntos, multicámara, edición por transcripción, subtítulos, Lumetri (color), proxies, formatos amplios, pistas ilimitadas.
* **Avid Media Composer:** bins y clips maestros para proyectos enormes, edición Origen/Registro (insertar, sobrescribir,
  levantar, extraer), modo Trim fotograma a fotograma, edición dirigida por teclado, multicámara, proxies con vínculo a originales.
* **Vegas Pro:** línea de tiempo muy directa (arrastrar y soltar), fundidos cruzados automáticos al solapar clips, anidar
  secuencias, pistas reordenables/recoloreables/agrupables con silencio y solo, mezclador de audio con buses y automatización,
  efectos guardables, composición con modos de mezcla, máscaras, corrección de color con LUT y scopes.

## Nivel 1 — fácil (base de uso diario)

| Función | Estado |
|---|---|
| Importar, bins/carpetas, buscar en el proyecto | ✔ |
| Insertar / sobrescribir / levantar / extraer, marcas I/O | ✔ |
| Cortar, ripple delete, mover entre pistas, imán | ✔ |
| Deshacer / rehacer ilimitado, guardar/abrir proyecto | ✔ |
| Marcadores de secuencia | ✔ |
| Espacios de trabajo (paneles móviles) | ✔ |
| Atajos como Premiere | ✔ (herramientas A/B/N/R/Y/U/H/Z) |
| Añadir / quitar pistas de video y audio | ✔ |
| Silenciar / solo por pista, renombrar pistas | ✔ |
| Fundido cruzado automático al solapar clips (Vegas) | ○ |
| Cerrar huecos, velocidad con ripple, fotograma congelado | ✔ (1.01) |
| Intercambio EDL / OpenTimelineIO / Final Cut XML | ✔ (1.01) |
| Subtítulos .srt / .vtt | ✔ (1.01) |
| Rolling (N), Slide (U), Rate stretch (R), Slip (Y) | ✔ (1.02) |
| Cola de exportación (varios trabajos) | ✔ (1.02) |
| Timecode escribible, márgenes seguros, bucle, resolución de reproducción | ✔ (1.02) |
| Bloqueo de sincronía por pista y pista de destino | ✔ (1.04) |
| Selección de huecos | ✔ (1.05) |
| Duplicar clip (Alt+arrastrar), empujar con Alt+flechas | ○ |
| Etiquetas de color de clip | ✔ |
| Ayuda de atajos y atajos personalizables | ✔ |

## Nivel 2 — medio (lo que lo hace "profesional")

| Función | Estado |
|---|---|
| Herramientas de recorte: ripple edit (B), slip (Y) ✔; rolling (N), slide (U), rate stretch (R) ✔ (1.02) |
| Edición de tres puntos y modo Trim con doble monitor | ○ |
| Transiciones (disolver, fundido a negro, barridos, deslizamientos) con duración editable | ✔ (zoom ○) |
| Keyframes (posición, escala, rotación, opacidad, volumen) | ✔ (gráfica de velocidad ○) |
| Efectos de video y audio (biblioteca, preajustes, pila por clip) | ✔ |
| Mezclador de audio: fader/panorámica por pista, medidores | ✔ (buses ○) |
| Títulos: fuente, estilos, animación, rodillo de créditos | ◐ (texto simple) |
| Subtítulos: importar SRT ✔, editor y exportar | ◐ |
| Exportar con presets por plataforma (YouTube, TikTok/Shorts vertical, etc.) | ◐ |
| Formato propio `.cat` | ✔ |
| Proxies | ✔ |
| Anidar secuencias (varias secuencias por proyecto) | ○ |
| Corrección de color (Cat Color: básico, ruedas, HSL, curvas, looks) | ✔ (LUT .cube ○) |
| Estabilización, quitar fondo, auto-reframe (horizontal → vertical) | ○ |

## Nivel 3 — difícil

| Función | Estado |
|---|---|
| Multicámara (sincronizar por audio y cortar entre ángulos) | ○ |
| Edición por transcripción (voz a texto) y subtítulos automáticos | ○ |
| Corrección de color avanzada: curvas, ruedas ✔; scopes ✔ (1.05); HDR ○ |
| Máscaras y seguimiento de movimiento | ○ |
| Reproducción en tiempo real con efectos (motor de render propio, caché de render) | ○ (al final) |
| Filtros en GPU de punta a punta (CUDA) y rescalador RTX | ○ (preparado: plugins y NVENC/NVDEC) |
| Colaboración / proyectos compartidos | ○ (probablemente fuera de alcance) |

## Versión 1.0

Cerró: páginas y paneles nativos, Cat Color con croma por gotero, transiciones, vista previa renderizada, mezclador, Sonido esencial, gráficos, herramientas de recorte básicas y atajos personalizables. Lo demás queda como ○ arriba.

## Orden propuesto de trabajo

1. **Ya:** tema negro/amarillo, íconos planos, logo y pantalla de inicio, pistas extra, formato `.cat`, línea de tiempo sólida.
2. Nivel 1 restante (silencio/solo, fundido cruzado, duplicar, etiquetas de color).
3. Herramientas de recorte y atajos personalizables.
4. Transiciones, keyframes, mezclador de audio, títulos.
5. Color básico y presets de exportación por plataforma.
6. Bins/carpetas y proyectos con varias secuencias.
7. Integrar el rescalador RTX; después GPU de punta a punta y motor de render final.
8. Multicámara, transcripción y color avanzado (según prioridad).
