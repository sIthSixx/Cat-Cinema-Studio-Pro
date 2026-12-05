"""Atajos de teclado personalizables (SIN Qt): qué cambió el usuario, conflictos y cómo se guardan en los ajustes."""
from __future__ import annotations

from typing import Dict, List


def normalize(keys) -> List[str]:
    """Lista limpia de atajos («Ctrl+K», «Space»…): sin vacíos ni repetidos, conservando el orden."""
    out: List[str] = []
    for k in keys or []:
        k = str(k).strip()
        if k and k not in out:
            out.append(k)
    return out


def effective(defaults: Dict[str, List[str]], overrides: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Atajos vigentes: los de fábrica con los cambios del usuario encima (una lista vacía = sin atajo)."""
    out = {k: normalize(v) for k, v in defaults.items()}
    for k, v in (overrides or {}).items():
        if k in out:
            out[k] = normalize(v)
    return out


def diff(defaults: Dict[str, List[str]], current: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Solo lo que se aparta de fábrica: es lo único que se guarda."""
    return {k: normalize(v) for k, v in current.items() if k in defaults and normalize(v) != normalize(defaults[k])}


def conflicts(current: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """{atajo: [acciones que lo usan]} para los atajos repetidos."""
    users: Dict[str, List[str]] = {}
    for ident, keys in current.items():
        for k in normalize(keys):
            users.setdefault(k.lower(), []).append(ident)
    return {k: v for k, v in users.items() if len(v) > 1}
