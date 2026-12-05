"""pyedit.srt - lector de subtitulos .srt (version robusta del parser del reproductor)."""
from __future__ import annotations

import re
from typing import List, Tuple

_TIME = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?")


def _seconds(text: str) -> float:
    m = _TIME.search(text)
    if not m:
        raise ValueError(f"tiempo invalido: {text!r}")
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + (int((ms or "0").ljust(3, "0")) / 1000.0)


def parse_srt(text: str) -> List[Tuple[float, float, str]]:
    """Devuelve [(inicio_s, fin_s, texto), ...]. Tolera BOM, \\r\\n y numeracion faltante."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    out: List[Tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [ln for ln in block.strip().split("\n")]
        for i, ln in enumerate(lines):
            if "-->" in ln:
                left, _, right = ln.partition("-->")
                try:
                    start, end = _seconds(left), _seconds(right)
                except ValueError:
                    break
                body = re.sub(r"<[^>]+>", "", "\n".join(lines[i + 1:])).strip()
                if body and end > start:
                    out.append((start, end, body))
                break
    return out


def load_srt(path: str) -> List[Tuple[float, float, str]]:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return parse_srt(fh.read())


def format_time(seconds: float) -> str:
    """Segundos -> «HH:MM:SS,mmm» (el formato del .srt)."""
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues) -> str:
    """[(inicio_s, fin_s, texto), ...] -> texto de un archivo .srt (ordenado; se descartan los vacíos)."""
    blocks = []
    n = 0
    for start, end, text in sorted(cues, key=lambda c: (c[0], c[1])):
        body = (text or "").strip()
        if not body or end <= start:
            continue
        n += 1
        blocks.append(f"{n}\n{format_time(start)} --> {format_time(end)}\n{body}\n")
    return "\n".join(blocks)


def save_srt(path: str, cues) -> int:
    """Escribe el .srt en UTF-8. Devuelve cuántos subtítulos guardó."""
    text = to_srt(cues)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return text.count("-->")


# ---- WebVTT ----------------------------------------------------------------------------------------------

_VTT_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})")


def _vtt_seconds(text: str) -> float:
    m = _VTT_TIME.search(text)
    if not m:
        raise ValueError(f"tiempo invalido: {text!r}")
    h, mi, s, ms = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_vtt(text: str) -> List[Tuple[float, float, str]]:
    """Subtítulos de un .vtt (WebVTT): [(inicio_s, fin_s, texto), ...]. Ignora cabecera, NOTE, STYLE y ajustes de posición."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    out: List[Tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().split("\n")
        if not lines or lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        for i, ln in enumerate(lines):
            if "-->" in ln:
                left, _, right = ln.partition("-->")
                try:
                    start, end = _vtt_seconds(left), _vtt_seconds(right.strip().split()[0])
                except (ValueError, IndexError):
                    break
                body = re.sub(r"<[^>]+>", "", "\n".join(lines[i + 1:])).strip()
                if body and end > start:
                    out.append((start, end, body))
                break
    return out


def format_vtt_time(seconds: float) -> str:
    return format_time(seconds).replace(",", ".")


def to_vtt(cues) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, text in sorted(cues, key=lambda c: (c[0], c[1])):
        body = (text or "").strip()
        if body and end > start:
            blocks.append(f"{format_vtt_time(start)} --> {format_vtt_time(end)}\n{body}\n")
    return "\n".join(blocks)


def load_subtitles(path: str) -> List[Tuple[float, float, str]]:
    """Lee un .srt o un .vtt según la extensión."""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read()
    return parse_vtt(text) if path.lower().endswith(".vtt") else parse_srt(text)


def save_subtitles(path: str, cues) -> int:
    """Escribe un .srt o un .vtt (UTF-8) según la extensión. Devuelve cuántos subtítulos guardó."""
    text = to_vtt(cues) if path.lower().endswith(".vtt") else to_srt(cues)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return text.count("-->")
