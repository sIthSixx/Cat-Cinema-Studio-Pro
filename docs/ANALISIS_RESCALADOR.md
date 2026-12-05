# Análisis de «RTX AI Video Enhancer Pro» (fase 1)

Herramienta de César (v4.0, tkinter + Real-ESRGAN). Se toman **solo sus funciones**; su interfaz queda como herramienta personal.

## Funciones reales encontradas y qué se hace con cada una

| Función de la herramienta | Dónde vive en el editor |
|---|---|
| Resolución de salida 1080p / 2K / 4K conservando proporción (`compute_output_size`) | `pyedit/enhance/config.py` |
| Perfiles de IA (General/Real, General rápido, Anime, Anime video) y archivos de modelo (`MODEL_SPECS`, `choose_model_key`, carpeta `weights`) | `pyedit/enhance/models.py` |
| Carga del modelo en VRAM, tile automático por VRAM, prueba FP16, recuperación ante falta de memoria (`ModelManager`) | `pyedit/enhance/models.py` |
| Limpieza de compresión previa (fastNlMeans «Suave/Medio») | `pyedit/enhance/post.py` + canalización |
| Posproceso: intensidad de IA, estabilizador de parpadeo, nitidez, grano (`PostProcessor`) | `pyedit/enhance/post.py` |
| Preajustes Fiel / Balance / Detalle / Manual | `pyedit/enhance/config.py` |
| Canalización decodificar → IA → posproceso → codificar con hilos y colas, color BT.709/601, audio en una pasada (`RenderJob`) | `pyedit/enhance/pipeline.py` |
| Codificación NVENC H.264/HEVC con respaldo x264 / MPEG-4 | se reutiliza `pyedit/hardware.py` (ya detecta NVENC y tiene respaldo) |
| Monitor de GPU (nvidia-smi), pausa de seguridad por temperatura, modos Eco/Equilibrado/Máximo | `pyedit/enhance/gpu.py` + canalización |
| Mantener el equipo despierto, aviso sonoro, abrir carpeta al terminar | `pyedit/enhance/system.py` |
| Modo prueba (5 s) y fotograma de prueba con comparación | pestaña «Mejora con RTX» del diálogo Exportar |
| Informe de diagnóstico (GPU, driver, FFmpeg, modelos) | `pyedit/enhance/diagnostics.py` |
| Línea de tiempo con miniaturas, onda, marcas IN/OUT, zoom (`TimelineCanvas`) | fase 3: componente reutilizable (monitor de origen, rango de exportación, línea principal) |

## Cómo encaja en un editor multipista

La herramienta procesa **un archivo de video**. El editor tiene una secuencia con muchas capas, así que la exportación con mejora va en **dos etapas**:

1. La secuencia se renderiza a resolución nativa en un archivo intermedio de alta calidad (solo el rango elegido).
2. La canalización de mejora lee ese intermedio, reescala/limpia fotograma a fotograma y escribe el archivo final con el audio.

Es opcional: con «Mejora» desactivada la exportación sigue siendo de una sola pasada, igual que antes.

## Dependencias (todas opcionales)

`numpy`, `opencv-python`, `torch` (con CUDA), `basicsr`, `realesrgan`. Si falta algo, el panel lo dice con claridad y desactiva solo lo que no puede funcionar. Hay además un motor **clásico (Lanczos, sin IA)** que funciona sin GPU con solo numpy + opencv.

## Dónde quedó cada función en el editor (Fase 2)

| Función del rescalador | Ahora vive en | Estado |
|---|---|---|
| Objetivos 1080p/2K/4K, tamaño par, rechazo si la escala < 1 | `pyedit/enhance/config.py` (`compute_output_size`, `plan_for`) | ✔ probado |
| 4 perfiles de IA y sus modelos `.pth`, búsqueda local, descarga | `pyedit/enhance/models.py` (`MODEL_SPECS`, `local_model_path`, `choose_model_key`) | ✔ lógica probada · ⚠ la carga con torch no se puede ejecutar en este entorno |
| Tile según la VRAM, prueba de FP16, recuperación al quedarse sin VRAM | `ModelManager` (`pick_tile`, `_fp16_ok`, reducción ×0.7 hasta 128) | ✔ `pick_tile` probado · ⚠ el resto necesita tu GPU |
| Limpieza previa (Suave/Medio) | `pyedit/enhance/post.py` (`denoise_frame`) | ✔ probado |
| Intensidad de la IA, estabilizador, nitidez, grano | `PostProcessor` | ✔ probado (cada ajuste cambia el archivo exportado) |
| Lectura → proceso → escritura en tuberías de FFmpeg, color BT.709/601, audio | `pyedit/enhance/pipeline.py` | ✔ probado con FFmpeg real |
| Codificadores NVENC/CPU con prueba y respaldo | `export.py` + `pyedit/hardware.py` | ✔ el respaldo está probado · ⚠ NVENC no se puede ejecutar aquí |
| Monitor de GPU y pausa por temperatura (reanuda a límite − 7 °C) | `pyedit/enhance/gpu.py` + `pipeline.wait_if_hot` | ✔ lógica probada con temperaturas simuladas |
| Modos de potencia Eco/Equilibrado/Máximo | `config.POWER_PAUSE` + `pipeline` | ✔ |
| Mantener el equipo despierto, aviso sonoro, abrir carpeta | `pyedit/enhance/system.py`, botón «Abrir carpeta» | ✔ |
| Modo prueba de 5 s | `export.effective_range` | ✔ probado |
| Vista previa de un fotograma con comparación | `pyedit/enhance/preview.py` + ventana «Original / Mejorado» | ✔ probado (motor clásico) |
| Informe de diagnóstico | `pyedit/enhance/diagnostics.py` + botón «Copiar diagnóstico» | ✔ |
| Presets Fiel/Balance/Detalle/Manual y ajustes guardados | `config.PRESETS`, `editor/enhance_logic.py` | ✔ probado |
| Su interfaz tkinter | No se migra (como pediste) | — |
| Su línea de tiempo (miniaturas, onda, In/Out) | Pendiente: Fase 3 | ○ |
