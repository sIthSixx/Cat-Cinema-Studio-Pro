# Hoja de ruta — Cat Cinema Studio Pro

Funciones esenciales de un editor de video profesional, ordenadas **de lo más fácil a lo más difícil** de construir
en este proyecto (Python + PySide6 + FFmpeg). Estado: ✔ hecho · ◐ parcial · ○ pendiente.

## Nivel 1 — fácil (base de uso diario)

| Función | Estado |
|---|---|
| Importar, bins/carpetas, buscar en el proyecto | ✔ |
| Insertar / sobrescribir / levantar / extraer, marcas I/O | ✔ |
| Cortar, ripple delete, mover entre pistas, imán | ✔ |
| Deshacer / rehacer ilimitado, guardar/abrir proyecto | ✔ |
| Marcadores de secuencia | ✔ |
| Espacios de trabajo (paneles móviles) | ✔ |
| Atajos de edición estándar (J/K/L, I/O, Q/W…) | ✔ (herramientas A/B/N/R/Y/U/H/Z) |
| Añadir / quitar pistas de video y audio | ✔ |
| Silenciar / solo por pista, renombrar pistas | ✔ |
| Fundido cruzado automático al solapar clips | ○ |
| Cerrar huecos, velocidad con ripple, fotograma congelado | ✔ (1.01) |
| Intercambio EDL / OpenTimelineIO / XML de línea de tiempo | ✔ (1.01) |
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
