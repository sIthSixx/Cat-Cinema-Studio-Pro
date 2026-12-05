"""Ajustes preestablecidos del usuario (grupos de efectos con nombre) — SIN Qt. Se guardan en presets.json."""
from __future__ import annotations

import os
from typing import List, Optional

from pyedit import effects

from .studio_state import read_json, write_json_atomic


class PresetStore:
    def __init__(self, folder: str):
        self.path = os.path.join(folder, "presets.json")
        data = read_json(self.path, [])
        self.items: List[dict] = [p for p in data if isinstance(p, dict) and p.get("name") and isinstance(p.get("effects"), list)] \
            if isinstance(data, list) else []

    def save(self) -> bool:
        try:
            write_json_atomic(self.path, self.items)
            return True
        except OSError:
            return False

    def names(self) -> List[str]:
        return [p["name"] for p in self.items]

    def get(self, name: str) -> Optional[dict]:
        return next((p for p in self.items if p["name"] == name), None)

    def add_from_clip(self, name: str, clip) -> dict:
        """Guarda los efectos del clip (encendidos o no) con ese nombre; si ya existe, lo reemplaza."""
        name = name.strip()
        if not name:
            raise ValueError("El ajuste necesita un nombre.")
        if not clip.effects:
            raise ValueError("El clip no tiene efectos que guardar.")
        item = {"name": name, "media": effects.media_of_clip(clip.kind), "effects": effects.clone_entries(clip.effects)}
        self.items = [p for p in self.items if p["name"] != name] + [item]
        self.save()
        return item

    def remove(self, name: str) -> bool:
        before = len(self.items)
        self.items = [p for p in self.items if p["name"] != name]
        if len(self.items) != before:
            self.save()
            return True
        return False
