# pyedit

Editor de video minimalista en Python. Describes la edición como datos (clips, textos, música) y `pyedit` la convierte en un solo comando de FFmpeg. Sin dependencias de Python: solo la librería estándar.

## Requisitos

- Python 3.9 o superior
- FFmpeg 5 o superior en el PATH (necesita `ffmpeg` y `ffprobe`)
  - Windows: `winget install ffmpeg`
  - Mac: `brew install ffmpeg`
  - Linux: `sudo apt install ffmpeg`

Comprueba con `ffmpeg -version`.

## Prueba rápida

```
python examples/demo.py
```

Genera clips de prueba y renderiza `examples/demo_out/resultado.mp4` (recortes, crossfade, fades, velocidad, textos y música).

## Uso desde Python

```python
from pyedit import Timeline

tl = Timeline(width=1920, height=1080, fps=30, crossfade=0.5)

tl.add("intro.mp4", start=2, end=10, fade_in=0.5)       # recortar
tl.add("toma2.mp4", volume=0.7)                          # bajar volumen
tl.add("toma3.mp4", speed=2.0, mute=True)                # el doble de rápido, sin audio

tl.add_text("Mi video", start=0.5, end=3, position="center", size=80)
tl.set_music("cancion.mp3", volume=0.2)                  # música de fondo (se repite sola)

tl.render("salida.mp4")
```

Si no pasas `width`/`height`/`fps`, se toman del primer clip.

### Opciones por clip

| Opción | Qué hace |
|---|---|
| `start`, `end` | Recorta (segundos). `end=None` = hasta el final |
| `volume` | 1.0 = original, 0.5 = mitad |
| `mute` | Silencia el clip |
| `speed` | 2.0 = doble de rápido, 0.5 = cámara lenta |
| `fade_in`, `fade_out` | Fundido de video y audio (segundos) |

### Textos

`add_text(texto, start, end, position=..., size=..., color=..., box=...)`

Posiciones: `center`, `top`, `bottom`, `top-left`, `top-right`, `bottom-left`, `bottom-right`.
Los tiempos son los de la línea de tiempo final (después de unir los clips).
Para otra tipografía: `font="C:/Windows/Fonts/impact.ttf"`.

### Transiciones

`crossfade=0.5` mezcla cada par de clips durante 0.5 s. Con `transition="wipeleft"`, `"slideleft"`, `"dissolve"`, etc. cambias el estilo (cualquiera de las transiciones de `xfade` de FFmpeg). `crossfade=0` = corte directo.

## Línea de comandos

```
python -m pyedit info video.mp4
python -m pyedit cut video.mp4 -s 5 -e 12 -o corte.mp4
python -m pyedit join a.mp4 b.mp4 c.mp4 --crossfade 0.5 -o unido.mp4
python -m pyedit project proyecto.json -o salida.mp4
```

## Proyectos guardados

`tl.save("proyecto.json")` guarda la edición; `Timeline.load("proyecto.json")` la recupera. Las rutas relativas del JSON se resuelven desde la carpeta del propio archivo.

## Cómo está organizado

```
pyedit/core.py   Clip, Text, Music, Timeline + generación del comando FFmpeg
pyedit/cli.py    comandos info / cut / join / project
examples/demo.py demo autocontenida
```

Para agregar una función nueva casi siempre basta con sumar un filtro a la cadena de `Timeline.build_command` y un campo al `dataclass` correspondiente.

## Ideas para escalar

- Cortar silencios automáticamente (`silencedetect`)
- Subtítulos desde un `.srt` (filtro `subtitles`)
- Imágenes y logos superpuestos (`overlay`), con animación de entrada
- Zoom/pan tipo Ken Burns y recorte (`zoompan`, `crop`)
- Corrección de color y exposición (`eq`, `curves`, `lut3d`)
- Varias pistas de audio y bajar la música cuando hay voz (ducking)
- Previsualización rápida en baja resolución y una interfaz gráfica encima del mismo `Timeline`
