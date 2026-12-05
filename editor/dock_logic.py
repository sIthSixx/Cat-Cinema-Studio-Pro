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
También los espacios de trabajo de fábrica (la disposición de Premiere) y la lista de los del usuario.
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
    "progress": "Progreso", "scopes": "Ámbitos de video",
}
PANEL_KEYS: Tuple[str, ...] = tuple(PANEL_TITLES)
COMPACT = frozenset({"tools", "meters"})        # columnas finas: sin pestañas, solo un asa
# Atajos de «Ventana» (los de Premiere: Mayús+1…9)
PANEL_SHORTCUTS: Dict[str, str] = {"project": "Shift+1", "source": "Shift+2", "timeline": "Shift+3", "program": "Shift+4",
                                   "controls": "Shift+5", "mixer": "Shift+6", "effects": "Shift+7", "browser": "Shift+8"}


def title(key: str) -> str:
    return PANEL_TITLES.get(key, key)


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


def open_panel(node: Optional[Node], key: str, near: Optional[str] = None) -> Node:
    """Abre un panel cerrado (junto a `near` si está abierto; si no, en el primer grupo) o lo trae al frente."""
    if key not in PANEL_TITLES:
        raise KeyError(f"Panel desconocido: {key}")
    if node is None:
        return tabs([key])
    if contains(node, key):
        return activate(node, key)
    tree = copy.deepcopy(node)
    path = find_group(tree, near) if near else None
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
    """El árbol que se ve al maximizar un panel (` en Premiere): solo su grupo, con ese panel delante."""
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


# ---- espacios de trabajo de fábrica (la disposición de Premiere) --------------------------------------

WORKSPACES: Tuple[str, ...] = ("Importar", "Edición", "Recorte", "Color", "Ensamblaje", "Efectos", "Audio",
                               "Subtítulos y gráficos", "Todos los paneles")
PAGES: Tuple[str, ...] = ("Importar", "Edición", "Recorte", "Color")        # los que van como pestañas arriba al centro
DEFAULT_WORKSPACE = "Edición"
BIN_GROUP = ("project", "browser", "info", "effects", "markers", "history")


def _bottom() -> Node:
    """Herramientas | Secuencia | Medidores (la franja de abajo de todos los espacios de trabajo)."""
    return hsplit(fixed_a(64), tabs(["tools"]), hsplit(fixed_b(116), tabs(["timeline"]), tabs(["meters"])))


def workspace(name: str) -> Node:
    """Disposición de fábrica de un espacio de trabajo (una copia nueva cada vez)."""
    if name == "Importar":
        return vsplit(ratio(0.62),
                      hsplit(ratio(0.5), tabs(["browser", "info"]),
                             vsplit(ratio(0.55), tabs(["source"]), tabs(["project", "markers", "history"]))),
                      _bottom())
    if name == "Recorte":
        return vsplit(ratio(0.6),
                      hsplit(ratio(0.5), tabs(["source", "controls"]), tabs(["program"])),
                      hsplit(ratio(0.22), tabs(["project", "effects", "markers", "history"]), _bottom()))
    if name == "Color":
        return hsplit(fixed_b(380),
                      vsplit(ratio(0.58),
                             hsplit(ratio(0.42), tabs(["source", "controls"]), tabs(["program"])),
                             hsplit(ratio(0.3), tabs(["project", "info", "markers", "history"]), _bottom())),
                      tabs(["color", "scopes", "effects"]))
    if name == "Ensamblaje":
        return vsplit(ratio(0.52),
                      hsplit(ratio(0.46), tabs(list(BIN_GROUP)),
                             hsplit(ratio(0.5), tabs(["source", "controls", "mixer"]), tabs(["program"]))),
                      _bottom())
    if name == "Efectos":
        return hsplit(fixed_b(320),
                      vsplit(ratio(0.5),
                             hsplit(ratio(0.5), tabs(["source", "controls", "mixer"], 1), tabs(["program"])),
                             hsplit(ratio(0.3), tabs(["project", "browser", "info", "markers", "history"]), _bottom())),
                      vsplit(ratio(0.5), tabs(["effects"]), tabs(["graphics"])))
    if name == "Audio":
        return hsplit(fixed_b(320),
                      vsplit(ratio(0.5),
                             hsplit(ratio(0.5), tabs(["mixer", "source", "controls"]), tabs(["program"])),
                             hsplit(ratio(0.3), tabs(["project", "browser", "effects", "markers", "history"]), _bottom())),
                      tabs(["essential"]))
    if name == "Subtítulos y gráficos":
        return hsplit(fixed_b(330),
                      vsplit(ratio(0.5),
                             hsplit(ratio(0.4), tabs(["text", "source", "controls"]), tabs(["program"])),
                             hsplit(ratio(0.3), tabs(["project", "browser"]), _bottom())),
                      tabs(["graphics", "props"]))
    if name == "Todos los paneles":
        return vsplit(ratio(0.5),
                      hsplit(ratio(0.5), tabs(["source", "controls", "mixer", "text"]),
                             hsplit(ratio(0.6), tabs(["program"]), tabs(["props", "color", "scopes", "graphics", "essential"]))),
                      hsplit(ratio(0.26), tabs(list(BIN_GROUP) + ["metadata", "timecode", "notes", "events", "progress"]), _bottom()))
    # Edición (la de la captura de Premiere): Origen y compañía | Programa | Propiedades, y abajo Proyecto | Secuencia
    return vsplit(ratio(0.57),
                  hsplit(fixed_b(430),
                         hsplit(ratio(0.5), tabs(["source", "controls", "mixer"]), tabs(["program"])),
                         tabs(["props", "graphics", "essential", "text"])),
                  hsplit(ratio(0.29), tabs(list(BIN_GROUP)), _bottom()))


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
