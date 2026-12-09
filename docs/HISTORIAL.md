# Historial de versiones (1.0 – 1.05)

Lo nuevo de cada versión anterior a la 2.0. Lo de la 2.0 está en el README.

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
