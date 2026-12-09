# Plugins para Cat Cinema Studio Pro

*English below.*

Un plugin añade herramientas al menú **Herramientas** y comandos que también pueden usar los agentes de IA. Se escribe
en Python, sin instalar nada aparte: el programa ya trae lo necesario.

## Lo mínimo

Un plugin es una **carpeta** dentro de la carpeta de plugins (**Herramientas → Plugins… → Abrir la carpeta de
plugins**) con dos archivos:

```
mi-plugin/
    plugin.json
    main.py
```

`plugin.json`:

```json
{
  "id": "mi-plugin",
  "name": "Mi plugin",
  "version": "1.0.0",
  "author": "Tu nombre",
  "description": "Qué hace, en una frase.",
  "entry": "main.py",
  "api": 1
}
```

- `id`: corto, en minúsculas, con letras, números, `-` o `_`. No puede repetirse.
- `api`: la versión de esta guía (ahora **1**). Si algún día cambia, el programa avisa en vez de cargar algo roto.
- `homepage` (opcional): la página del plugin.

`main.py` define `register(cat)`:

```python
def register(cat):
    cat.add_tool("Poner un marcador cada minuto", marcadores)


def marcadores(cat):
    info = cat.call("get_project")
    for t in range(60, int(info["duration"]) + 1, 60):
        cat.call("add_marker", time=t, name=f"{t // 60} min")
    cat.notify("Listo")
```

Para empezar rápido: **Herramientas → Plugins… → Crear un plugin de ejemplo…** crea una carpeta lista para editar.

Los plugins están **apagados** hasta que la persona los marca en **Herramientas → Plugins…**. Si un plugin falla al
cargar, el editor abre igual y la lista muestra el error.

## Lo que recibe `cat`

| Función | Para qué |
|---|---|
| `cat.add_tool(nombre, funcion, descripcion="")` | Una entrada en **Herramientas → (tu plugin)**. Al pulsarla se llama `funcion(cat)`. |
| `cat.add_command(nombre, descripcion, params, funcion, required=[])` | Un comando que pueden usar los agentes de IA y otros plugins. Se llama `«id».«nombre»`. `params` es JSON Schema de cada argumento; se llama `funcion(cat, **args)` y lo que devuelva (JSON) es la respuesta. |
| `cat.call(comando, **args)` | Usa cualquier comando del editor (tabla de abajo). Cada uno es **un paso de deshacer**. |
| `cat.commands()` | La lista de comandos con sus argumentos. |
| `cat.notify(texto)` | Mensaje en la barra de estado y en el panel Eventos. |
| `cat.choose_file(titulo, filtros, save=False)` | Ventana para elegir archivo. Devuelve la ruta o `None`. |
| `cat.ask_text(titulo, etiqueta, valor="")` | Pide un texto. Devuelve el texto o `None`. |
| `cat.settings()` / `cat.save_settings(dict)` | Ajustes propios del plugin (`settings.json` en su carpeta). |
| `cat.add_upscaler(obj)` | Un rescalador de video (subclase de `pyedit.plugins.Upscaler`). |
| `cat.folder`, `cat.info`, `cat.log` | Su carpeta, sus datos de `plugin.json` y un `logging.Logger`. |

Tiempos en **segundos**. Los clips se identifican por su `id` (lo da `get_project`).

## Comandos del editor

| Comando | Argumentos | Qué hace |
|---|---|---|
| `get_project` | — | Todo el proyecto: tamaño, fps, pistas, clips (con id), marcadores, selección y medios |
| `list_commands` | — | Todos los comandos con sus argumentos (JSON Schema) |
| `list_effects` | — | Efectos de video y audio, con sus parámetros |
| `list_transitions` | — | Tipos de transición |
| `import_media` | paths | Añade archivos al panel Proyecto |
| `insert_clip` | path, start, track, src_in, src_out, parts | Pone un archivo (o un tramo) en la secuencia |
| `delete_clips` | ids, ripple | Borra clips |
| `move_clips` | ids, seconds, tracks | Mueve clips en el tiempo o entre pistas |
| `split` | time, ids | Corta en un instante |
| `trim_clip` | id, edge, seconds | Mueve el inicio o el final de un clip |
| `set_clip` | id, name, speed, volume, opacity, fade_in, fade_out, text, size, color, position, box, duration, enabled | Cambia propiedades |
| `add_text` | text, start, duration, size, position, color, box, track, pop | Añade un texto (con animación pop si quieres) |
| `add_effect` | ids, effect, params | Añade un efecto |
| `remove_effects` | ids | Quita los efectos |
| `set_transition` | ids, type, side, duration | Pone o quita una transición |
| `add_marker` | time, name, comment, color, duration | Añade un marcador |
| `set_in_out` | start, end | Marcas de entrada y salida |
| `select` | ids | Selecciona clips |
| `set_playhead` | time | Mueve el cabezal |
| `undo` / `redo` | — | Deshacer / rehacer |
| `new_project` / `open_project` / `save_project` | … | Proyecto (no pisa cambios sin guardar) |
| `set_sequence` | width, height, fps | Resolución y fps de la secuencia |
| `make_vertical` | fill | Secuencia vertical 9:16 |
| `fill_frame` | ids | Rellena el cuadro sin bandas negras |
| `easycap` | ids, pop, fade_out, remove | Animación pop de EasyCap |
| `easycut` | paths, order, remove_silence, threshold_db, min_silence, zoom, transition | Montaje automático de EasyCut |
| `auto_subtitles` | language, style, translate, start, end, pop, lyrics | Subtítulos con Cat AI |
| `transcribe` | path, language, start, duration | Transcribe un archivo con Cat AI |
| `render` | path, start, end, quality | Exporta; la extensión elige el formato (MP4, MOV, MKV, WebM, GIF, WAV, FLAC, MP3, M4A) |
| `get_frame` | time, path, width | PNG de un instante de la secuencia |
| `clipper_find` | path, format, count, length, speech, keywords | Cat Clipper: los mejores momentos de un directo |
| `clipper_export` | path, moments, folder, formats, jumpcuts, subtitles, quality | Cat Clipper: edita y exporta los momentos |
| `clipper_place` | path, moments | Cat Clipper: pone los momentos en la secuencia, con marcadores |

`cat.commands()` da siempre la lista exacta de la versión instalada.

## Consejos

- Un error dentro de una herramienta se muestra en una ventana y no cierra el editor.
- Las tareas largas (`render`, `auto_subtitles`…) bloquean la ventana mientras corren si se llaman desde una
  herramienta: avisa a la persona antes.
- Para compartir tu plugin, comprime su carpeta en un .zip. Quien lo use la descomprime en su carpeta de plugins y lo
  activa en **Herramientas → Plugins…**.
- Un plugin es un programa con los mismos permisos que el editor: instala solo plugins de gente de confianza.

---

# Plugins for Cat Cinema Studio Pro (English)

A plugin adds tools to the **Herramientas** (Tools) menu and commands that AI agents can use too. Plugins are written
in Python and need nothing extra installed.

**Layout:** a folder inside the plugins folder (**Herramientas → Plugins… → Abrir la carpeta de plugins**) with
`plugin.json` (`id`, `name`, `version`, `author`, `description`, `entry`, `api: 1`) and `main.py` defining
`register(cat)`. **Herramientas → Plugins… → Crear un plugin de ejemplo…** creates a ready-to-edit one.

Plugins are **off** until the person ticks them in **Herramientas → Plugins…**. A plugin that fails to load never
stops the editor: its error is shown in the list.

**`cat` API:** `add_tool(label, fn, description)`, `add_command(name, description, params, fn, required)`
(registered as `<id>.<name>`, `params` is JSON Schema, `fn(cat, **args)`), `call(command, **args)` (every editor
command in the table above; each one is one undo step), `commands()`, `notify(text)`, `choose_file(...)`,
`ask_text(...)`, `settings()` / `save_settings(dict)`, `add_upscaler(obj)`, plus `folder`, `info` and `log`.

Times are in seconds; clips are referenced by the `id` that `get_project` returns. To share a plugin, zip its folder.
A plugin runs with the editor's permissions: only install plugins from people you trust.
