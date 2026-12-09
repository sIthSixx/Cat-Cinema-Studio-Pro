"""
Paneles acoplables propios (SIN Qt): el árbol de la disposición y todo lo que se le puede hacer.

La disposición es un árbol pequeño de diccionarios (se guarda tal cual en los ajustes, en JSON):

  grupo   {"t": "tabs",  "panels": ["project", "browser"], "active": 0}
  división {"t": "split", "v": False, "a": nodo, "b": nodo, "size": {"mode": "ratio", "v": 0.5}}

* `v` = True apila a (arriba) y b (abajo); False los pone lado a lado (a a la izquierda).
* `size.mode`: «ratio» (a ocupa esa fracción), «fixed_a» (a mide v píxeles) o «fixed_b» (b mide v píxeles).
  Las columnas finas (Herramientas, Medidores) son fijas: al agrandar la ventana no se estiran.

Operaciones (cada una devuelve un árbol nuevo; el original no se toca): cerrar, abrir, mover un panel a otro grupo o a
un borde (dividiendo ese grupo), maximizar, cambiar un tamaño arrastrando, validar y reparar lo que venga de un archivo.
También los espacios de trabajo de fábrica y la lista de los del usuario.
"""
from __future__ import annotations

import copy
from typing import Dict, Iterable, List, Optional, Tuple

Node = dict
MIN_PANE = 60                                   # px mínimos de cada lado de una división
ZONES = ("center", "left", "right", "top", "bottom")

# ---- paneles -------------------------------------------------------------------------------------------

PANEL_TITLES: Dict[str, str] = {
    "project": "Proyecto", "browser": "Navegador de medios", "info": "Información", "effects": "Efectos",
    "markers": "Marcadores", "history": "Historial", "source": "Origen", "controls": "Controles de efectos",
    "mixer": "Mezclador de pistas de audio", "program": "Programa", "timeline": "Secuencia", "tools": "Herramientas",
    "meters": "Medidores de audio", "props": "Propiedades", "graphics": "Plantillas de gráficos",
    "essential": "Sonido esencial", "color": "Cat Color", "text": "Texto",
    "timecode": "Código de tiempo", "metadata": "Metadatos", "notes": "Notas del proyecto", "events": "Eventos",
    "progress": "Progreso", "scopes": "Ámbitos de video", "cliptools": "Herramientas del clip",
}
PANEL_KEYS: Tuple[str, ...] = tuple(PANEL_TITLES)
COMPACT = frozenset({"tools", "meters"})        # columnas finas: sin pestañas, solo un asa
# Atajos de «Ventana» (Mayús+1…9)
PANEL_SHORTCUTS: Dict[str, str] = {"project": "Shift+1", "source": "Shift+2", "timeline": "Shift+3", "program": "Shift+4",
                                   "controls": "Shift+5", "mixer": "Shift+6", "effects": "Shift+7", "browser": "Shift+8"}


# Nombre corto en la pestaña cuando el grupo tiene varias (el completo va en el tooltip y en «Ventana»)
SHORT_TITLES: Dict[str, str] = {
    "browser": "Medios", "controls": "Controles", "mixer": "Mezclador", "meters": "Medidores",
    "graphics": "Gráficos", "scopes": "Ámbitos", "timecode": "Tiempo", "notes": "Notas", "info": "Info",
    "essential": "Sonido", "cliptools": "Herramientas",
}
# Icono de cada panel: en un grupo con muchas pestañas, las que no se ven quedan solo con su icono (ver DockGroup)
PANEL_ICONS: Dict[str, str] = {
    "project": "folder", "browser": "drive", "effects": "fx", "info": "info", "markers": "marker", "history": "history",
    "source": "film", "controls": "fx", "mixer": "mixer", "program": "play", "timeline": "tracks", "props": "transform",
    "graphics": "graphics", "essential": "sound", "color": "color", "text": "text", "timecode": "stopwatch",
    "metadata": "info", "notes": "text", "events": "list", "progress": "list", "scopes": "scopes", "cliptools": "wand",
}
MAX_TABS = 7        # pestañas por grupo en los espacios de fábrica (el inspector de Vertical usa 7: el de Edición y Cat Color)


def title(key: str) -> str:
    return PANEL_TITLES.get(key, key)


def tab_label(key: str, full: str, alone: bool) -> str:
    """Texto de la pestaña: el título completo si va sola; si comparte grupo, el corto
    (y sin el «: nombre del proyecto» de Proyecto/Secuencia)."""
    if alone:
        return full
    return SHORT_TITLES.get(key) or full.split(":")[0].strip()


# ---- constructores -------------------------------------------------------------------------------------

def tabs(panels: Iterable[str], active: int = 0) -> Node:
    items = list(panels)
    return {"t": "tabs", "panels": items, "active": max(0, min(active, len(items) - 1))}


def ratio(v: float) -> dict:
    return {"mode": "ratio", "v": float(v)}


def fixed_a(px: float) -> dict:
    return {"mode": "fixed_a", "v": float(px)}


def fixed_b(px: float) -> dict:
    return {"mode": "fixed_b", "v": float(px)}


def hsplit(size: dict, a: Node, b: Node) -> Node:
    return {"t": "split", "v": False, "a": a, "b": b, "size": dict(size)}


def vsplit(size: dict, a: Node, b: Node) -> Node:
    return {"t": "split", "v": True, "a": a, "b": b, "size": dict(size)}


# ---- consultas -----------------------------------------------------------------------------------------

def is_tabs(node: Node) -> bool:
    return node.get("t") == "tabs"


def panels(node: Optional[Node]) -> List[str]:
    """Todos los paneles del árbol, de izquierda a derecha y de arriba abajo."""
    if node is None:
        return []
    if is_tabs(node):
        return list(node["panels"])
    return panels(node["a"]) + panels(node["b"])


def contains(node: Optional[Node], key: str) -> bool:
    return key in panels(node)


def groups(node: Optional[Node], path: str = "") -> List[Tuple[str, Node]]:
    """Todos los grupos de pestañas con su camino («» raíz, «a», «ab»…)."""
    if node is None:
        return []
    if is_tabs(node):
        return [(path, node)]
    return groups(node["a"], path + "a") + groups(node["b"], path + "b")


def get(node: Node, path: str) -> Node:
    for step in path:
        node = node[step]
    return node


def find_group(node: Optional[Node], key: str) -> Optional[str]:
    """Camino del grupo que contiene ese panel (None si no está abierto)."""
    for path, g in groups(node):
        if key in g["panels"]:
            return path
    return None


def visible_panel(node: Optional[Node], key: str) -> bool:
    """¿El panel está abierto Y es la pestaña que se ve de su grupo?"""
    path = find_group(node, key)
    if path is None:
        return False
    g = get(node, path)
    return g["panels"][g["active"]] == key


# ---- edición del árbol ---------------------------------------------------------------------------------

def _replace(node: Node, path: str, new: Optional[Node]) -> Optional[Node]:
    """Pone `new` en `path` (o quita ese nodo si es None, subiendo a su hermano). Trabaja sobre una copia."""
    if not path:
        return new
    head, rest = path[0], path[1:]
    other = "b" if head == "a" else "a"
    child = _replace(node[head], rest, new)
    if child is None:
        return node[other]
    node[head] = child
    return node


def close(node: Optional[Node], key: str) -> Optional[Node]:
    """Cierra un panel. Un grupo que se queda vacío desaparece y su hermano ocupa su lugar. None si no queda nada."""
    if node is None:
        return None
    path = find_group(node, key)
    if path is None:
        return copy.deepcopy(node)
    tree = copy.deepcopy(node)
    g = get(tree, path)
    index = g["panels"].index(key)
    g["panels"].remove(key)
    if not g["panels"]:
        return _replace(tree, path, None)
    if index < g["active"]:
        g["active"] -= 1                                               # la pestaña que se veía sigue siendo la misma
    g["active"] = min(g["active"], len(g["panels"]) - 1)
    return tree


def close_group(node: Optional[Node], key: str) -> Optional[Node]:
    """Cierra todo el grupo de pestañas que contiene ese panel."""
    if node is None:
        return None
    path = find_group(node, key)
    if path is None:
        return copy.deepcopy(node)
    return _replace(copy.deepcopy(node), path, None)


def activate(node: Node, key: str) -> Node:
    """Pone ese panel como pestaña visible de su grupo."""
    tree = copy.deepcopy(node)
    path = find_group(tree, key)
    if path is not None:
        g = get(tree, path)
        g["active"] = g["panels"].index(key)
    return tree


# Dónde abrir un panel cerrado si no se dice otra cosa: junto al primero de estos que esté abierto
NEAR: Dict[str, Tuple[str, ...]] = {
    "source": ("program",), "scopes": ("program", "color"),
    "controls": ("props", "essential", "color"), "mixer": ("essential", "props", "controls"),
    "essential": ("props", "mixer"), "graphics": ("props", "text"), "text": ("props", "graphics"),
    "color": ("props", "scopes"), "props": ("essential", "graphics", "controls"), "cliptools": ("props", "controls"),
    "browser": ("project",), "effects": ("project", "browser"), "info": ("project",), "markers": ("project",),
    "history": ("project",), "metadata": ("project",), "notes": ("project",), "events": ("project",),
    "progress": ("project",), "timecode": ("program",),
}


def open_panel(node: Optional[Node], key: str, near: Optional[str] = None) -> Node:
    """Abre un panel cerrado (junto a `near` si está abierto; si no, junto a su vecino natural de NEAR; si no, en el
    primer grupo) o lo trae al frente."""
    if key not in PANEL_TITLES:
        raise KeyError(f"Panel desconocido: {key}")
    if node is None:
        return tabs([key])
    if contains(node, key):
        return activate(node, key)
    tree = copy.deepcopy(node)
    path = find_group(tree, near) if near else None
    for other in NEAR.get(key, ()) if path is None else ():
        path = find_group(tree, other)
        if path is not None:
            break
    if path is None:
        path = groups(tree)[0][0]
    g = get(tree, path)
    g["panels"].append(key)
    g["active"] = len(g["panels"]) - 1
    return tree


def _fresh_split(vertical: bool, first: bool, new: Node, old: Node) -> Node:
    a, b = (new, old) if first else (old, new)
    return {"t": "split", "v": vertical, "a": a, "b": b, "size": ratio(0.5)}


def move(node: Node, key: str, target: str, zone: str = "center", index: Optional[int] = None) -> Node:
    """Mueve `key` al grupo donde está `target`.

    zone «center»: como pestaña de ese grupo (en `index` si se da; al final si no).
    zone «left/right/top/bottom»: divide ese grupo y deja `key` solo en el lado indicado.
    Mover un panel sobre sí mismo (o sobre el borde de su propio grupo cuando está solo) no cambia nada.
    """
    if zone not in ZONES:
        raise ValueError(f"Zona desconocida: {zone}")
    if not contains(node, key) or not contains(node, target):
        raise KeyError("El panel de origen y el de destino tienen que estar abiertos.")
    if key == target:                                                  # soltado sobre su propio grupo
        others = [p for p in get(node, find_group(node, key) or "")["panels"] if p != key]
        if not others:
            return copy.deepcopy(node)                                 # está solo: no hay nada que mover
        target = others[0]
    src_path, dst_path = find_group(node, key), find_group(node, target)
    if zone == "center" and src_path == dst_path:                       # reordenar dentro del mismo grupo
        tree = copy.deepcopy(node)
        g = get(tree, src_path)
        g["panels"].remove(key)
        at = len(g["panels"]) if index is None else max(0, min(index, len(g["panels"])))
        g["panels"].insert(at, key)
        g["active"] = at
        return tree
    tree = close(node, key)
    assert tree is not None                                           # `target` sigue abierto
    dst_path = find_group(tree, target)
    assert dst_path is not None
    dst = get(tree, dst_path)
    if zone == "center":
        at = len(dst["panels"]) if index is None else max(0, min(index, len(dst["panels"])))
        dst["panels"].insert(at, key)
        dst["active"] = at
        return tree
    split = _fresh_split(zone in ("top", "bottom"), zone in ("left", "top"), tabs([key]), dst)
    return _replace(tree, dst_path, split)  # type: ignore[return-value]


def maximized(node: Node, key: str) -> Node:
    """El árbol que se ve al maximizar un panel (tecla `): solo su grupo, con ese panel delante."""
    path = find_group(node, key)
    if path is None:
        return copy.deepcopy(node)
    g = copy.deepcopy(get(node, path))
    g["active"] = g["panels"].index(key)
    return g


# ---- tamaños -------------------------------------------------------------------------------------------

def sizes_for(size: dict, total: float) -> Tuple[int, int]:
    """Píxeles de (a, b) para una división de `total` px (sin contar el asa), respetando un mínimo en cada lado."""
    total = max(0.0, float(total))
    lo = min(MIN_PANE, total / 2.0)
    mode, v = size.get("mode", "ratio"), float(size.get("v", 0.5))
    if mode == "fixed_a":
        a = v
    elif mode == "fixed_b":
        a = total - v
    else:
        a = total * v
    a = min(max(a, lo), total - lo)
    return int(round(a)), int(round(total - a))


def set_size(node: Node, path: str, a_px: float, total: float) -> Node:
    """El usuario arrastró el asa de la división en `path`: `a` quedó en `a_px` de `total`. Conserva el modo."""
    tree = copy.deepcopy(node)
    split = get(tree, path)
    if split.get("t") != "split" or total <= 0:
        return tree
    a_px = min(max(a_px, 0.0), total)
    mode = split["size"].get("mode", "ratio")
    if mode == "fixed_a":
        split["size"]["v"] = round(a_px, 1)
    elif mode == "fixed_b":
        split["size"]["v"] = round(total - a_px, 1)
    else:
        split["size"] = ratio(round(a_px / total, 4))
    return tree


# ---- validar y reparar ---------------------------------------------------------------------------------

def validate(node: Optional[Node]) -> None:
    """Lanza ValueError si el árbol no es una disposición válida (para no guardar ni restaurar basura)."""
    seen: List[str] = []

    def walk(n) -> None:
        if not isinstance(n, dict):
            raise ValueError("nodo no válido")
        if n.get("t") == "tabs":
            items = n.get("panels")
            if not isinstance(items, list) or not items:
                raise ValueError("un grupo de pestañas está vacío")
            if not isinstance(n.get("active"), int) or not 0 <= n["active"] < len(items):
                raise ValueError("pestaña activa fuera de rango")
            for k in items:
                if k not in PANEL_TITLES:
                    raise ValueError(f"panel desconocido: {k}")
                if k in seen:
                    raise ValueError(f"panel repetido: {k}")
                seen.append(k)
        elif n.get("t") == "split":
            if not isinstance(n.get("v"), bool) or not isinstance(n.get("size"), dict):
                raise ValueError("división incompleta")
            if n["size"].get("mode") not in ("ratio", "fixed_a", "fixed_b"):
                raise ValueError("modo de tamaño desconocido")
            if not isinstance(n["size"].get("v"), (int, float)) or n["size"]["v"] <= 0:
                raise ValueError("tamaño no válido")
            walk(n.get("a"))
            walk(n.get("b"))
        else:
            raise ValueError("tipo de nodo desconocido")

    if node is None:
        raise ValueError("disposición vacía")
    walk(node)


def repair(node: object) -> Optional[Node]:
    """Quita lo desconocido o repetido de una disposición cargada de un archivo. None si no queda nada utilizable."""
    seen: List[str] = []

    def walk(n) -> Optional[Node]:
        if not isinstance(n, dict):
            return None
        if n.get("t") == "tabs":
            items = []
            for k in n.get("panels") or []:
                if k in PANEL_TITLES and k not in seen and k not in items:
                    items.append(k)
            seen.extend(items)
            if not items:
                return None
            active = n.get("active")
            return tabs(items, active if isinstance(active, int) else 0)
        if n.get("t") == "split":
            a, b = walk(n.get("a")), walk(n.get("b"))
            if a is None or b is None:
                return a or b
            size = n.get("size") if isinstance(n.get("size"), dict) else {}
            mode = size.get("mode") if size.get("mode") in ("ratio", "fixed_a", "fixed_b") else "ratio"
            v = size.get("v") if isinstance(size.get("v"), (int, float)) and size.get("v") > 0 else 0.5
            if mode == "ratio":
                v = min(max(float(v), 0.05), 0.95)
            return {"t": "split", "v": bool(n.get("v")), "a": a, "b": b, "size": {"mode": mode, "v": float(v)}}
        return None

    return walk(node)


def missing(node: Optional[Node], required: Iterable[str]) -> List[str]:
    have = set(panels(node))
    return [k for k in required if k not in have]


# ---- espacios de trabajo de fábrica ------------------------------------------------------------------

WORKSPACES: Tuple[str, ...] = ("Importar", "Edición", "Recorte", "Color", "Ensamblaje", "Efectos", "Audio",
                               "Subtítulos y gráficos", "Todos los paneles", "Vertical")
PAGES: Tuple[str, ...] = ("Importar", "Edición", "Recorte", "Color")        # los que van como pestañas arriba al centro
DEFAULT_WORKSPACE = "Edición"
LAYOUT_VERSION = 3              # súbelo al cambiar las disposiciones de fábrica: las recordadas se descartan una vez
BIN_GROUP = ("project", "browser", "effects")                                 # abajo a la izquierda en Edición
BIN_EXTRA = ("info", "markers", "history")
# El módulo del inspector de Edición: los ajustes del clip y, en pestañas propias, todo lo que se le puede hacer
INSPECTOR_GROUP = ("props", "cliptools", "controls", "essential", "text", "graphics")
# El del espacio Vertical (Shorts / Reels / TikTok): es editar igual, así que trae TODO lo de Edición y, además,
# Cat Color para los looks
VERTICAL_GROUP = INSPECTOR_GROUP + ("color",)
VERTICAL_PROGRAM_W = 380        # la columna del Programa en Vertical: el 9:16 se ve alto, de arriba abajo


TOOLS_W, METERS_W = 56, 84                                                    # columnas finas de la franja de abajo


def _bottom() -> Node:
    """Herramientas | Secuencia | Medidores (la franja de abajo de todos los espacios de trabajo)."""
    return hsplit(fixed_a(TOOLS_W), tabs(["tools"]), hsplit(fixed_b(METERS_W), tabs(["timeline"]), tabs(["meters"])))


LIBRARY_W, INSPECTOR_W = 300, 400                                            # columnas de arriba (px)


def _studio(library: Node, inspector: Node, top: float = 0.5) -> Node:
    """El esqueleto común: biblioteca | inspector | Programa arriba, y la Secuencia a todo lo ancho debajo.
    Cada espacio de trabajo pone en la biblioteca y el inspector SOLO lo que su tarea necesita."""
    return vsplit(ratio(top),
                  hsplit(fixed_a(LIBRARY_W), library, hsplit(fixed_a(INSPECTOR_W), inspector, tabs(["program"]))),
                  _bottom())


def workspace(name: str) -> Node:
    """Disposición de fábrica de un espacio de trabajo (una copia nueva cada vez). Cada uno trae solo los paneles de
    su tarea (como mucho MAX_TABS pestañas por grupo); el resto se abre desde «Ventana»."""
    if name == "Importar":
        return vsplit(ratio(0.62),
                      hsplit(ratio(0.5), tabs(["browser", "info"]),
                             vsplit(ratio(0.55), tabs(["source"]), tabs(["project", "markers", "history"]))),
                      _bottom())
    if name == "Recorte":
        # Montaje: revisar el material en Origen, marcar entrada/salida y llevarlo a la secuencia junto al Programa
        return vsplit(ratio(0.56),
                      hsplit(fixed_a(280), tabs(["project", "browser", "markers"]),
                             hsplit(ratio(0.5), tabs(["source"]), tabs(["program"]))),
                      _bottom())
    if name == "Ensamblaje":
        # Organizar el material: la biblioteca grande, Origen para revisarlo y sus datos al lado
        return vsplit(ratio(0.62),
                      hsplit(ratio(0.44), tabs(["project", "browser"]),
                             vsplit(ratio(0.66), hsplit(ratio(0.5), tabs(["source"]), tabs(["program"])),
                                    tabs(["info", "metadata", "markers"]))),
                      _bottom())
    if name == "Color":
        # Programa y Ámbitos lado a lado; Cat Color a todo lo alto
        return hsplit(fixed_b(400),
                      vsplit(ratio(0.6), hsplit(ratio(0.64), tabs(["program"]), tabs(["scopes"])), _bottom()),
                      tabs(["color"]))
    if name == "Efectos":
        return _studio(tabs(["effects"]), tabs(["controls", "props"]))
    if name == "Audio":
        # Mezclador y Sonido esencial; la secuencia alta para ver las pistas de audio
        return vsplit(ratio(0.5),
                      hsplit(fixed_b(340), hsplit(ratio(0.5), tabs(["mixer"]), tabs(["program"])), tabs(["essential"])),
                      _bottom())
    if name == "Subtítulos y gráficos":
        return _studio(tabs(["graphics"]), tabs(["text", "props"]))
    if name == "Vertical":
        # Shorts / Reels / TikTok: el Programa es una columna a todo lo alto a la derecha (el 9:16 se ve grande) y a
        # la izquierda biblioteca | inspector arriba y la Secuencia debajo
        return hsplit(fixed_b(VERTICAL_PROGRAM_W),
                      vsplit(ratio(0.5), hsplit(fixed_a(LIBRARY_W - 20), tabs(list(BIN_GROUP)), tabs(list(VERTICAL_GROUP))),
                             _bottom()),
                      tabs(["program"]))
    if name == "Todos los paneles":
        return vsplit(ratio(0.5),
                      hsplit(ratio(0.5), tabs(["source", "controls", "mixer"]),
                             hsplit(ratio(0.55), tabs(["program"]),
                                    vsplit(ratio(0.5), tabs(["props", "cliptools", "color", "text"]),
                                           tabs(["scopes", "graphics", "essential"])))),
                      hsplit(ratio(0.36),
                             hsplit(ratio(0.5), vsplit(ratio(0.5), tabs(list(BIN_GROUP)), tabs(list(BIN_EXTRA))),
                                    vsplit(ratio(0.5), tabs(["metadata", "notes", "events"]), tabs(["timecode", "progress"]))),
                             _bottom()))
    # Edición: Proyecto | Propiedades y compañía | Programa (grande), y la Secuencia a todo lo ancho debajo.
    # Sin Origen: se abre como pestaña junto al Programa al hacer doble clic en un medio (ver NEAR).
    return _studio(tabs(list(BIN_GROUP)), tabs(list(INSPECTOR_GROUP)))


def is_builtin(name: str) -> bool:
    return name in WORKSPACES


def workspace_names(saved: Dict[str, Node]) -> List[str]:
    """Los de fábrica en su orden y, después, los del usuario por orden alfabético."""
    mine = sorted((n for n in saved if not is_builtin(n)), key=str.lower)
    return list(WORKSPACES) + mine


def layout_of(name: str, saved: Dict[str, Node]) -> Node:
    """La disposición guardada de ese espacio de trabajo (si es válida) o la de fábrica."""
    if name in saved:
        fixed = repair(saved[name])
        if fixed is not None:
            return fixed
    if is_builtin(name):
        return workspace(name)
    return workspace(DEFAULT_WORKSPACE)


def check_new_name(name: str, saved: Dict[str, Node]) -> str:
    """Nombre limpio para un espacio de trabajo nuevo o lanza ValueError con el motivo."""
    clean = " ".join(name.split())
    if not clean:
        raise ValueError("El espacio de trabajo necesita un nombre.")
    if any(clean.lower() == n.lower() for n in workspace_names(saved)):
        raise ValueError(f"Ya existe un espacio de trabajo llamado «{clean}».")
    return clean


def rename(saved: Dict[str, Node], old: str, new: str) -> Dict[str, Node]:
    if is_builtin(old):
        raise ValueError(f"«{old}» es de fábrica y conserva su nombre.")
    if old not in saved:
        raise KeyError(old)
    clean = check_new_name(new, saved)
    out = {k: v for k, v in saved.items() if k != old}
    out[clean] = saved[old]
    return out


def delete(saved: Dict[str, Node], name: str) -> Dict[str, Node]:
    """Borra un espacio de trabajo del usuario; en uno de fábrica solo descarta tus cambios (vuelve el original)."""
    if name not in saved:
        raise ValueError(f"«{name}» no tiene cambios guardados." if is_builtin(name) else f"No existe «{name}».")
    return {k: v for k, v in saved.items() if k != name}
