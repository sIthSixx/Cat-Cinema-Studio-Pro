"""
Intercambio de líneas de tiempo con otros editores (SIN Qt): EDL CMX 3600, OpenTimelineIO y XML de línea de tiempo (xmeml).

* Exportar: EDL (una pista de video, o todas), OTIO (todas las pistas, con huecos, transiciones y velocidad) y XML de FCP7.
* Importar: EDL y OTIO. Devuelve una lista de «elementos» (dict) que `editor.controller` coloca en la secuencia; los archivos
  que no existen en este equipo se cuentan aparte para avisar.

Todo trabaja en fotogramas enteros de la secuencia (`round(segundos * fps)`), como los demás editores.
"""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from .project import Project, TClip

START_TC = 3600.0                       # convención: la secuencia empieza en 01:00:00:00
Item = Dict[str, Any]


# ---- tiempo ------------------------------------------------------------------------------------------

def nominal_fps(fps: float) -> int:
    """29.97 -> 30, 23.976 -> 24, 59.94 -> 60 (la base de tiempo de los códigos de tiempo)."""
    return max(1, int(round(fps)))


def is_ntsc(fps: float) -> bool:
    return abs(fps - nominal_fps(fps)) > 0.001


def is_drop(fps: float) -> bool:
    """El código de tiempo con salto de fotogramas solo existe en 29.97 y 59.94."""
    return is_ntsc(fps) and nominal_fps(fps) in (30, 60)


def to_frames(seconds: float, fps: float) -> int:
    return int(round(seconds * fps))


def to_seconds(frames: int, fps: float) -> float:
    return frames / fps if fps > 0 else 0.0


def timecode(frames: int, fps: float, drop: Optional[bool] = None) -> str:
    """Fotogramas -> «HH:MM:SS:FF» (con «;» antes de los fotogramas si es drop-frame)."""
    drop = is_drop(fps) if drop is None else drop
    base = nominal_fps(fps)
    frames = max(0, int(frames))
    if drop:
        d = 2 if base == 30 else 4
        per_10 = base * 600 - d * 9
        per_min = base * 60 - d
        tens, rem = divmod(frames, per_10)
        frames += d * 9 * tens
        if rem > d:
            frames += d * ((rem - d) // per_min)
    ff = frames % base
    ss = (frames // base) % 60
    mm = (frames // (base * 60)) % 60
    hh = frames // (base * 3600)
    sep = ";" if drop else ":"
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"


_TC = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})([:;])(\d{1,2})$")


def parse_timecode(text: str, fps: float, drop: Optional[bool] = None) -> int:
    """«HH:MM:SS:FF» (o «;») -> fotogramas. `drop` fuerza el modo drop-frame aunque use «:» (algunos EDL lo hacen).
    Lanza ValueError si no es un código de tiempo."""
    m = _TC.match(text.strip())
    if not m:
        raise ValueError(f"código de tiempo no válido: {text!r}")
    hh, mm, ss, sep, ff = int(m[1]), int(m[2]), int(m[3]), m[4], int(m[5])
    base = nominal_fps(fps)
    total = (hh * 3600 + mm * 60 + ss) * base + ff
    if (sep == ";" or drop) and is_drop(fps):
        d = 2 if base == 30 else 4
        minutes = hh * 60 + mm
        total -= d * (minutes - minutes // 10)
    return total


# ---- lectura de la secuencia -------------------------------------------------------------------------

def _clips_of(project: Project, kind: str) -> List[Tuple[int, str, List[TClip]]]:
    """[(índice de pista, nombre, clips por orden)] de las pistas de ese tipo (video/audio) con contenido exportable."""
    out = []
    for idx in project.track_indices(kind):
        clips = [c for c in project.clips_on(idx) if c.enabled and c.kind != "text" and c.duration > 1e-6]
        if kind == "video":
            clips = [c for c in clips if c.kind in ("video", "image")]
        else:
            clips = [c for c in clips if c.kind == "audio"]
        if clips:
            out.append((idx, project.tracks[idx].name, sorted(clips, key=lambda c: c.start)))
    return out


def _dissolve_into(prev: Optional[TClip], clip: TClip, fps: float) -> int:
    """Fotogramas de disolvencia con la que entra `clip` pegado a `prev` (0 si es un corte)."""
    t = clip.trans_in or {}
    if prev is None or t.get("type") not in ("dissolve", "dip") or abs(prev.end - clip.start) > 1.0 / fps:
        return 0
    return max(1, to_frames(float(t.get("dur", 0.5)), fps))


def _reel(path: str, name: str) -> str:
    stem = os.path.splitext(os.path.basename(path or name or ""))[0]
    clean = re.sub(r"[^A-Za-z0-9]", "", stem).upper()[:8]
    return clean or "AX"


# ---- EDL CMX 3600 ------------------------------------------------------------------------------------

def to_edl(project: Project, track: Optional[int] = None, title: str = "") -> str:
    """Texto de un EDL CMX 3600. `track`: índice de una pista de video (o None = todas las de video, luego las de audio)."""
    fps = project.fps
    drop = is_drop(fps)
    start_tc = to_frames(START_TC, fps)
    lines = [f"TITLE: {(title or project.name or 'Secuencia')[:60]}", f"FCM: {'DROP FRAME' if drop else 'NON-DROP FRAME'}", ""]
    groups: List[Tuple[str, List[TClip]]] = []
    for idx, _name, clips in _clips_of(project, "video"):
        if track is None or idx == track:
            groups.append(("V", clips))
    if track is None:
        for _idx, _name, clips in _clips_of(project, "audio"):
            groups.append(("AA", clips))
    n = 0

    def tc(frames: int) -> str:
        return timecode(frames, fps, drop)

    for kind, clips in groups:
        prev: Optional[TClip] = None
        for c in clips:
            rec_in = start_tc + to_frames(c.start, fps)
            rec_out = start_tc + to_frames(c.end, fps)
            src_in = to_frames(c.src_in, fps)
            src_out = src_in + (to_frames(c.end, fps) - to_frames(c.start, fps)) if c.speed == 1.0 else to_frames(c.src_out, fps)
            if c.kind == "image":
                src_in, src_out = 0, rec_out - rec_in
            reel = _reel(c.path, c.name)
            d = _dissolve_into(prev, c, fps) if kind == "V" else 0
            n += 1
            if d:
                prev_reel = _reel(prev.path, prev.name)
                p_out = to_frames(prev.src_out, fps)
                lines.append(f"{n:03d}  {prev_reel:<8} {kind:<5} C        {tc(p_out)} {tc(p_out)} {tc(rec_in)} {tc(rec_in)}")
                lines.append(f"{n:03d}  {reel:<8} {kind:<5} D    {d:03d} {tc(src_in)} {tc(src_out)} {tc(rec_in)} {tc(rec_out)}")
            else:
                lines.append(f"{n:03d}  {reel:<8} {kind:<5} C        {tc(src_in)} {tc(src_out)} {tc(rec_in)} {tc(rec_out)}")
            if abs(c.speed - 1.0) > 1e-6 and c.kind != "image":
                lines.append(f"M2   {reel:<8} {fps * c.speed:07.1f}            {tc(src_in)}")
            lines.append(f"* FROM CLIP NAME: {c.name or os.path.basename(c.path)}")
            if c.path:
                lines.append(f"* SOURCE FILE: {c.path}")
            lines.append("")
            prev = c
    return "\n".join(lines).rstrip() + "\n"


_EVENT = re.compile(r"^(\d{1,6})\s+(\S+)\s+(\S+)\s+(C|D|W\d*|K\w*)\s*(\d{1,4})?\s+"
                    r"(\d+:\d\d:\d\d[:;]\d\d)\s+(\d+:\d\d:\d\d[:;]\d\d)\s+(\d+:\d\d:\d\d[:;]\d\d)\s+(\d+:\d\d:\d\d[:;]\d\d)\s*$")


def parse_edl(text: str, fps: float) -> List[Item]:
    """Eventos de un EDL como elementos: {kind, track, start, dur, src_in, name, path, reel, speed, dissolve}."""
    events: List[Item] = []
    drop_declared = False
    pending_zero: Dict[str, bool] = {}
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        upper = line.strip().upper()
        if upper.startswith("FCM:"):
            drop_declared = "NON" not in upper and "DROP" in upper
            continue
        if upper.startswith("TITLE:"):
            continue
        if line.lstrip().startswith("*"):
            body = line.lstrip()[1:].strip()
            if events and body.upper().startswith("FROM CLIP NAME:"):
                events[-1]["name"] = body.split(":", 1)[1].strip()
            elif events and body.upper().startswith("SOURCE FILE:"):
                events[-1]["path"] = body.split(":", 1)[1].strip()
            continue
        if upper.startswith("M2"):
            parts = line.split()
            if events and len(parts) >= 3:
                try:
                    events[-1]["speed"] = float(parts[2]) / fps
                except ValueError:
                    pass
            continue
        m = _EVENT.match(line.strip())
        if not m:
            continue
        number, reel, chan, trans, dur, s_in, s_out, r_in, r_out = m.groups()
        si, so, ri, ro = (parse_timecode(x, fps, drop_declared) for x in (s_in, s_out, r_in, r_out))
        if trans == "C" and si == so and ri == ro:
            pending_zero[number] = True                                  # media línea «saliente» de una transición
            continue
        kind = "audio" if chan.upper().startswith("A") and "V" not in chan.upper() else "video"
        events.append({"kind": kind, "both": chan.upper() == "B", "chan": chan, "reel": reel, "start_f": ri, "end_f": ro,
                       "src_in_f": si, "src_out_f": so, "name": "", "path": "", "speed": 1.0,
                       "dissolve": int(dur or 0) if trans.startswith("D") and number in pending_zero else 0})
    if not events:
        return []
    base = min(e["start_f"] for e in events)
    hour = to_frames(3600.0, fps)
    offset = (base // hour) * hour                                   # la hora de inicio (01:00:00:00) no cuenta; los huecos sí
    items: List[Item] = []
    for e in events:
        start = to_seconds(e["start_f"] - offset, fps)
        dur = to_seconds(e["end_f"] - e["start_f"], fps)
        if dur <= 0:
            continue
        items.append({"kind": e["kind"], "both": e["both"], "track_name": e["chan"], "start": start, "dur": dur,
                      "src_in": to_seconds(e["src_in_f"], fps), "name": e["name"] or e["reel"], "path": e["path"],
                      "reel": e["reel"], "speed": e["speed"], "dissolve": to_seconds(e["dissolve"], fps)})
    return items


# ---- OpenTimelineIO -------------------------------------------------------------------------------------

def _rt(frames: float, fps: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": float(frames)}


def _tr(start_frames: float, dur_frames: float, fps: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(start_frames, fps), "duration": _rt(dur_frames, fps)}


def _file_url(path: str) -> str:
    if not path:
        return ""
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p
    return "file://" + quote(p, safe="/:")


def to_otio(project: Project) -> dict:
    """La secuencia como un documento OpenTimelineIO (Timeline.1 → Stack.1 → Track.1…)."""
    fps = project.fps
    tracks = []
    for kind, label in (("video", "Video"), ("audio", "Audio")):
        for idx, name, clips in _clips_of(project, kind):
            children: List[dict] = []
            cursor = 0
            prev: Optional[TClip] = None
            for c in clips:
                start_f = to_frames(c.start, fps)
                end_f = to_frames(c.end, fps)
                if start_f > cursor:
                    children.append({"OTIO_SCHEMA": "Gap.1", "name": "", "source_range": _tr(0, start_f - cursor, fps),
                                     "effects": [], "markers": [], "metadata": {}})
                d = _dissolve_into(prev, c, fps) if kind == "video" else 0
                if d:
                    half = d / 2.0
                    children.append({"OTIO_SCHEMA": "Transition.1", "name": "Cross Dissolve",
                                     "transition_type": "SMPTE_Dissolve", "in_offset": _rt(half, fps),
                                     "out_offset": _rt(half, fps), "metadata": {}})
                effects = []
                if abs(c.speed - 1.0) > 1e-6:
                    effects.append({"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "", "effect_name": "LinearTimeWarp",
                                    "time_scalar": c.speed, "metadata": {}})
                src_start = to_frames(c.src_in, fps)
                src_dur = max(1, to_frames(c.src_out - c.src_in, fps))
                if c.kind == "image":
                    src_start, src_dur = 0, max(1, end_f - start_f)
                ref = {"OTIO_SCHEMA": "ExternalReference.1", "target_url": _file_url(c.path), "available_range": None,
                       "metadata": {}}
                children.append({"OTIO_SCHEMA": "Clip.2", "name": c.name or os.path.basename(c.path),
                                 "source_range": _tr(src_start, src_dur, fps), "effects": effects, "markers": [],
                                 "enabled": True, "metadata": {"cat_cinema": {"volume": c.volume, "opacity": c.opacity,
                                                                              "kind": c.kind}},
                                 "media_references": {"DEFAULT_MEDIA": ref},
                                 "active_media_reference_key": "DEFAULT_MEDIA"})
                cursor = end_f
                prev = c
            tracks.append({"OTIO_SCHEMA": "Track.1", "name": name, "kind": label, "children": children, "effects": [],
                           "markers": [], "enabled": True, "metadata": {}})
    markers = [{"OTIO_SCHEMA": "Marker.2", "name": m.get("name", ""), "color": "GREEN",
                "marked_range": _tr(to_frames(float(m.get("t", 0.0)), fps), max(0, to_frames(float(m.get("dur", 0.0)), fps)), fps),
                "metadata": {}} for m in project.markers]
    return {"OTIO_SCHEMA": "Timeline.1", "name": project.name or "Secuencia", "global_start_time": _rt(to_frames(START_TC, fps), fps),
            "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": tracks, "effects": [], "markers": markers,
                       "enabled": True, "metadata": {}},
            "metadata": {"cat_cinema": {"width": project.width, "height": project.height, "fps": fps}}}


def _seconds(rt: Optional[dict]) -> float:
    if not isinstance(rt, dict):
        return 0.0
    rate = float(rt.get("rate") or 0)
    return float(rt.get("value") or 0.0) / rate if rate > 0 else 0.0


def _path_of(url: str) -> str:
    if not url:
        return ""
    if url.startswith("file:"):
        p = unquote(urlparse(url).path)
        if re.match(r"^/[A-Za-z]:", p):                                  # file:///C:/x -> C:/x
            p = p[1:]
        return os.path.normpath(p) if os.name == "nt" else p      # en Windows, como guarda el proyecto sus medios
    return url


def from_otio(data: Any) -> List[Item]:
    """Elementos de un documento OTIO (JSON ya cargado). Solo pistas planas: lo anidado se ignora."""
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict) or not str(data.get("OTIO_SCHEMA", "")).startswith("Timeline"):
        raise ValueError("No es un archivo OpenTimelineIO (falta Timeline).")
    stack = data.get("tracks") or {}
    items: List[Item] = []
    for track in stack.get("children", []):
        if not str(track.get("OTIO_SCHEMA", "")).startswith("Track"):
            continue
        kind = "audio" if str(track.get("kind", "")).lower() == "audio" else "video"
        cursor = 0.0
        pending_dissolve = 0.0
        for child in track.get("children", []):
            schema = str(child.get("OTIO_SCHEMA", ""))
            rng = child.get("source_range") or {}
            if schema.startswith("Gap"):
                cursor += _seconds(rng.get("duration"))
            elif schema.startswith("Transition"):
                if "dissolve" in str(child.get("transition_type", "")).lower():
                    pending_dissolve = _seconds(child.get("in_offset")) + _seconds(child.get("out_offset"))
            elif schema.startswith("Clip"):
                refs = child.get("media_references") or {}
                ref = refs.get(child.get("active_media_reference_key") or "DEFAULT_MEDIA") or child.get("media_reference") or {}
                speed = 1.0
                for eff in child.get("effects", []):
                    if str(eff.get("OTIO_SCHEMA", "")).startswith("LinearTimeWarp"):
                        speed = float(eff.get("time_scalar") or 1.0) or 1.0
                src_dur = _seconds(rng.get("duration"))
                if src_dur <= 0:
                    continue
                dur = src_dur / speed
                meta = (child.get("metadata") or {}).get("cat_cinema") or {}
                items.append({"kind": kind, "both": False, "track_name": track.get("name", ""), "start": cursor, "dur": dur,
                              "src_in": _seconds(rng.get("start_time")), "name": child.get("name", ""),
                              "path": _path_of(str(ref.get("target_url") or "")), "reel": "", "speed": speed,
                              "dissolve": pending_dissolve, "item_kind": meta.get("kind", "")})
                pending_dissolve = 0.0
                cursor += dur
    return items


# ---- XML de línea de tiempo (xmeml) ------------------------------------------------------------------------

def _sub(parent: ET.Element, tag: str, text: Any = None, **attrs) -> ET.Element:
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if text is not None:
        el.text = str(text)
    return el


def _rate(parent: ET.Element, fps: float) -> None:
    r = _sub(parent, "rate")
    _sub(r, "timebase", nominal_fps(fps))
    _sub(r, "ntsc", "TRUE" if is_ntsc(fps) else "FALSE")


def to_fcp7_xml(project: Project) -> str:
    """XML «xmeml» versión 4 (formato de intercambio estándar entre editores)."""
    fps = project.fps
    root = ET.Element("xmeml", {"version": "4"})
    seq = _sub(root, "sequence", id="sequence-1")
    _sub(seq, "name", project.name or "Secuencia")
    _sub(seq, "duration", to_frames(project.duration, fps))
    _rate(seq, fps)
    tcel = _sub(seq, "timecode")
    _rate(tcel, fps)
    _sub(tcel, "string", timecode(to_frames(START_TC, fps), fps))
    _sub(tcel, "frame", to_frames(START_TC, fps))
    _sub(tcel, "displayformat", "DF" if is_drop(fps) else "NDF")
    media = _sub(seq, "media")
    video = _sub(media, "video")
    fmt = _sub(_sub(video, "format"), "samplecharacteristics")
    _rate(fmt, fps)
    _sub(fmt, "width", project.width)
    _sub(fmt, "height", project.height)
    _sub(fmt, "anamorphic", "FALSE")
    _sub(fmt, "pixelaspectratio", "square")
    _sub(fmt, "fielddominance", "none")
    audio = _sub(media, "audio")
    _sub(audio, "numOutputChannels", 2)
    files: Dict[str, str] = {}
    counter = [0, 0]

    def file_el(parent: ET.Element, c: TClip) -> None:
        key = c.path or c.name
        if key in files:
            _sub(parent, "file", id=files[key])
            return
        fid = f"file-{len(files) + 1}"
        files[key] = fid
        f = _sub(parent, "file", id=fid)
        _sub(f, "name", os.path.basename(c.path) or c.name)
        if c.path:
            _sub(f, "pathurl", _file_url(c.path).replace("file://", "file://localhost", 1))
        _rate(f, fps)
        total = c.src_len if c.src_len > 0 else max(c.src_out, c.duration)
        _sub(f, "duration", to_frames(total, fps))
        fm = _sub(f, "media")
        if c.kind == "audio":
            _sub(_sub(_sub(fm, "audio"), "samplecharacteristics"), "samplerate", 48000)
        else:
            _sub(_sub(fm, "video"), "duration", to_frames(total, fps))

    for kind, parent in (("video", video), ("audio", audio)):
        for idx, _name, clips in _clips_of(project, kind):
            track = _sub(parent, "track")
            prev: Optional[TClip] = None
            for c in clips:
                counter[0 if kind == "video" else 1] += 1
                start_f, end_f = to_frames(c.start, fps), to_frames(c.end, fps)
                d = _dissolve_into(prev, c, fps) if kind == "video" else 0
                if d:
                    ti = _sub(track, "transitionitem")
                    _sub(ti, "start", max(0, start_f - d // 2))
                    _sub(ti, "end", start_f + (d - d // 2))
                    _sub(ti, "alignment", "center")
                    _rate(ti, fps)
                    ef = _sub(ti, "effect")
                    _sub(ef, "name", "Cross Dissolve")
                    _sub(ef, "effectid", "Cross Dissolve")
                    _sub(ef, "effectcategory", "Dissolve")
                    _sub(ef, "effecttype", "transition")
                    _sub(ef, "mediatype", "video")
                item = _sub(track, "clipitem", id=f"clipitem-{kind[0]}{counter[0 if kind == 'video' else 1]}")
                _sub(item, "name", c.name or os.path.basename(c.path))
                _sub(item, "enabled", "TRUE")
                _sub(item, "duration", to_frames(c.src_len if c.src_len > 0 else c.src_out, fps))
                _rate(item, fps)
                _sub(item, "start", start_f)
                _sub(item, "end", end_f)
                _sub(item, "in", to_frames(c.src_in, fps))
                _sub(item, "out", to_frames(c.src_out, fps))
                file_el(item, c)
                if abs(c.speed - 1.0) > 1e-6 and c.kind != "image":
                    flt = _sub(item, "filter")
                    ef = _sub(flt, "effect")
                    _sub(ef, "name", "Time Remap")
                    _sub(ef, "effectid", "timeremap")
                    _sub(ef, "effecttype", "motion")
                    _sub(ef, "mediatype", "video" if kind == "video" else "audio")
                    p = _sub(ef, "parameter")
                    _sub(p, "parameterid", "speed")
                    _sub(p, "name", "speed")
                    _sub(p, "value", round(c.speed * 100, 3))
                prev = c
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + "\n"


# ---- guardar ------------------------------------------------------------------------------------------------

def write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


FORMATS = {"edl": "Lista de decisiones de edición (EDL CMX 3600)", "otio": "OpenTimelineIO (.otio)",
           "xml": "XML de línea de tiempo (.xml)"}
