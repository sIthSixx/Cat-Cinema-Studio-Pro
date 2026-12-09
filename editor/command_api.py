"""
editor.command_api - the single command surface of Cat Cinema Studio Pro (no Qt).

Everything an AI agent (through the local connection, see editor.agent_server) or a community plugin (see
pyedit.plugins) can do goes through here, so both see exactly the same, documented commands:

    api = CommandAPI(controller)
    api.call("insert_clip", {"path": "C:/clips/a.mp4", "start": 0})
    api.describe()            # list of {name, description, input_schema} (JSON Schema, as MCP expects)

Each command is one undo step in the editor. Results are plain JSON values. Errors raise CommandError with a
message meant for a person.

Threading: the editor's state lives on the GUI thread. `main` (given by the window) runs a function there and
returns its result; heavy commands (render, transcription, analysis) do their slow part on the calling thread and
only touch the project through `main`. Without a window (tests, scripts) `main` just calls the function.
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from pyedit import EditorError

VERSION = "1.0"


class CommandError(Exception):
    """A command could not run. The message is for the person using the agent or plugin."""


@dataclass
class Command:
    name: str
    description: str
    params: Dict[str, dict] = field(default_factory=dict)      # JSON Schema of each argument
    required: List[str] = field(default_factory=list)
    fn: Callable[..., Any] = None                              # fn(api, **args)
    heavy: bool = False                                        # True: runs on the caller's thread, uses api.main()
    writes: bool = True                                        # False: only reads

    def schema(self) -> dict:
        return {"type": "object", "properties": self.params, "required": list(self.required),
                "additionalProperties": False}


def _num(desc: str, **kw) -> dict:
    return {"type": "number", "description": desc, **kw}


def _int(desc: str, **kw) -> dict:
    return {"type": "integer", "description": desc, **kw}


def _str(desc: str, **kw) -> dict:
    return {"type": "string", "description": desc, **kw}


def _bool(desc: str) -> dict:
    return {"type": "boolean", "description": desc}


def _ids(desc: str = "Clip ids (from get_project).") -> dict:
    return {"type": "array", "items": {"type": "string"}, "description": desc}


# ----------------------------------------------------------------------------------------------------------
# Snapshots of the state, as plain JSON
# ----------------------------------------------------------------------------------------------------------

def clip_info(c) -> dict:
    out = {"id": c.id, "kind": c.kind, "track": c.track, "start": round(c.start, 4), "end": round(c.end, 4),
           "duration": round(c.duration, 4), "name": c.name, "enabled": c.enabled}
    if c.kind in ("video", "audio", "image"):
        out.update(path=c.path, src_in=round(c.src_in, 4), src_out=round(c.src_out, 4), speed=c.speed)
    if c.kind in ("video", "audio"):
        out["linked"] = bool(c.link)
    if c.kind == "text":
        out.update(text=c.text, size=c.size, color=c.color, position=c.position, box=c.box,
                   animation=dict(c.anim) if c.anim else None)
    if c.kind in ("audio", "nest_audio"):
        out["volume"] = c.volume
    if c.kind in ("video", "image", "nest", "adjust"):
        out["opacity"] = c.opacity
    if c.kind in ("nest", "nest_audio"):
        out.update(sequence=c.nest, src_in=round(c.src_in, 4), src_out=round(c.src_out, 4), speed=c.speed)
    if c.effects:
        out["effects"] = [e.get("type") for e in c.effects]
    if getattr(c, "trans_in", None):
        out["transition_in"] = dict(c.trans_in)
    out["fade_in"], out["fade_out"] = c.fade_in, c.fade_out
    return out


def project_info(controller) -> dict:
    p = controller.project
    return {
        "app_api": VERSION, "path": controller.path, "name": p.name,
        "width": p.width, "height": p.height, "fps": round(p.fps, 3), "duration": round(p.duration, 4),
        "playhead": round(controller.playhead, 4), "in": p.seq_in, "out": p.seq_out,
        "tracks": [{"index": i, "kind": t.kind, "name": t.name, "enabled": t.enabled, "locked": t.locked}
                   for i, t in enumerate(p.tracks)],
        "clips": [clip_info(c) for c in sorted(p.clips, key=lambda c: (c.track, c.start))],
        "selection": sorted(controller.selection),
        "markers": [dict(m) for m in p.markers],
        "media": list(p.media),
    }


# ----------------------------------------------------------------------------------------------------------
# The API
# ----------------------------------------------------------------------------------------------------------

class CommandAPI:
    def __init__(self, controller, main: Optional[Callable[[Callable[[], Any]], Any]] = None) -> None:
        self.c = controller
        self.main = main or (lambda fn: fn())
        self.commands: Dict[str, Command] = {}
        for cmd in _builtin_commands():
            self.add(cmd)

    # ---- registry ----

    def add(self, cmd: Command) -> None:
        if not cmd.name or len(cmd.name) > 128 or not cmd.name.replace("_", "").replace(".", "").replace("-", "").isalnum():
            raise ValueError(f"Invalid command name: {cmd.name!r}")
        if cmd.name in self.commands:
            raise ValueError(f"The command {cmd.name} already exists")
        self.commands[cmd.name] = cmd

    def remove(self, name: str) -> None:
        self.commands.pop(name, None)

    def describe(self) -> List[dict]:
        return [{"name": c.name, "description": c.description, "input_schema": c.schema(), "read_only": not c.writes}
                for c in self.commands.values()]

    # ---- calling ----

    def call(self, name: str, args: Optional[dict] = None) -> Any:
        cmd = self.commands.get(name)
        if cmd is None:
            raise CommandError(f"Unknown command: {name}. Use list_commands to see them all.")
        args = dict(args or {})
        unknown = set(args) - set(cmd.params)
        if unknown:
            raise CommandError(f"{name}: unknown argument(s): {', '.join(sorted(unknown))}")
        missing = [k for k in cmd.required if k not in args]
        if missing:
            raise CommandError(f"{name}: missing argument(s): {', '.join(missing)}")
        try:
            if cmd.heavy:
                return cmd.fn(self, **args)
            return self.main(lambda: cmd.fn(self, **args))
        except CommandError:
            raise
        except (EditorError, KeyError, ValueError, TypeError) as exc:
            raise CommandError(f"{name}: {exc}") from exc

    # ---- helpers for commands ----

    def clip(self, cid: str):
        c = self.c.project.clip(cid)
        if c is None:
            raise CommandError(f"There is no clip with id {cid}")
        return c

    def ids(self, ids: Optional[List[str]]) -> List[str]:
        if ids is None:
            return sorted(self.c.selection)
        for i in ids:
            self.clip(i)
        return list(ids)


# ----------------------------------------------------------------------------------------------------------
# Built-in commands
# ----------------------------------------------------------------------------------------------------------

def _get_project(api):
    return project_info(api.c)


def _list_commands(api):
    return api.describe()


def _list_effects(api):
    from pyedit import effects as fx
    out = []
    for media in ("video", "audio"):
        for d in fx.defs_for(media):
            if not fx.usable(d):
                continue
            out.append({"type": d.type, "name": d.label, "media": media, "category": d.category,
                        "params": [{"key": p.key, "label": p.label, "default": p.default, "min": p.lo, "max": p.hi,
                                    "kind": p.kind} for p in d.params if p.kind not in ("text",)]})
    return out


def _list_fonts(api):
    from pyedit import fonts
    return fonts.family_names()


def _list_transitions(api):
    from pyedit import transitions
    return [{"type": k, "name": label, "description": tip} for k, label, tip in transitions.TRANSITIONS]


def _import_media(api, paths):
    paths = [os.path.abspath(p) for p in paths]
    for p in paths:
        if not os.path.isfile(p):
            raise CommandError(f"File not found: {p}")
    return api.c.add_media(paths)


def _insert_clip(api, path, start=None, track=None, src_in=0.0, src_out=None, parts="both"):
    from pyedit.project import is_image
    from .studio_state import target_track
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise CommandError(f"File not found: {path}")
    c = api.c
    if track is None:
        info = None if is_image(path) else c.info(path)
        track = target_track(c.project, path, True if info is None else info.has_video)
    t = c.project.duration if start is None else float(start)
    return c.insert_media(path, int(track), t, float(src_in), None if src_out is None else float(src_out),
                          parts=parts)


def _delete_clips(api, ids, ripple=False):
    api.c.select(api.ids(ids))
    api.c.delete_selection(ripple=bool(ripple))
    return {"deleted": len(ids)}


def _move_clips(api, ids, seconds=0.0, tracks=0):
    ids = api.ids(ids)
    with api.c.transaction("Mover clips"):
        dt, dtrack = api.c.project.move(set(ids), float(seconds), int(tracks), ids[0] if ids else None)
    return {"moved_seconds": dt, "moved_tracks": dtrack}


def _split(api, time, ids=None):
    p = api.c.project
    with api.c.transaction("Cortar"):
        rights = p.split(float(time), api.ids(ids) if ids else None)
    return {"new_clips": rights}


def _trim_clip(api, id, edge, seconds):
    if edge not in ("start", "end"):
        raise CommandError("edge must be 'start' or 'end'")
    api.clip(id)
    with api.c.transaction("Recortar"):
        applied = api.c.project.trim(id, edge, float(seconds))
    return {"applied_seconds": applied}


_PROPS = ("name", "speed", "volume", "opacity", "fade_in", "fade_out", "text", "size", "color", "position", "box",
          "duration", "enabled")


def _set_clip(api, id, **props):
    api.clip(id)
    if "speed" in props:
        api.c.set_speed(id, float(props.pop("speed")))
    if props:
        api.c.set_props(id, **props)
    return clip_info(api.clip(id))


def _add_text(api, text, start=None, duration=3.0, size=None, position="bottom", color="white", box=True,
              track=None, pop=False, font="", bold=True, italic=False):
    from pyedit import easycap
    c = api.c
    t = c.playhead if start is None else float(start)
    with c.transaction("Añadir texto"):
        cid = c.project.add_text(t, float(duration), str(text), track)
        h = max(c.project.height, 1)
        c.project.set_props(cid, position=position, color=color, box=bool(box),
                            size=int(size) if size else max(18, round(64 * min(c.project.width, h) / 1080)),
                            name=str(text).split("\n")[0][:28], font=str(font or ""), bold=bool(bold),
                            italic=bool(italic))
        if pop:
            c.project.set_props(cid, anim=easycap.text_anim())
    return clip_info(c.project.clip(cid))


def _add_effect(api, ids, effect, params=None):
    c = api.c
    before = set(c.selection)
    c.select(api.ids(ids))
    try:
        done = c.apply_effect_to_selection(effect, params or {})
    finally:
        c.select(before)
    return {"clips": done}


def _remove_effects(api, ids):
    c = api.c
    with c.transaction("Quitar efectos"):
        for i in api.ids(ids):
            if api.clip(i).effects:
                c.project.fx_edit(i, "replace", value=[])
    return {"clips": ids}


def _set_transition(api, ids, type="dissolve", side="in", duration=0.5):
    if type and type != "none":
        from pyedit import transitions
        if type not in transitions.TYPES:
            raise CommandError(f"Unknown transition {type}. Use list_transitions.")
    n = api.c.set_transition(api.ids(ids), side, "" if type == "none" else type, float(duration))
    return {"changed": n}


def _add_marker(api, time, name="", comment="", color="verde", duration=0.0):
    with api.c.transaction("Añadir marcador"):
        m = api.c.project.add_marker(float(time), name, color=color, comment=comment, dur=float(duration))
    return m


def _set_in_out(api, start=None, end=None):
    c = api.c
    with c.transaction("Marcas de entrada y salida"):
        c.project.seq_in = None if start is None else max(0.0, float(start))
        c.project.seq_out = None if end is None else max(0.0, float(end))
    return {"in": c.project.seq_in, "out": c.project.seq_out}


def _select(api, ids):
    api.c.select(api.ids(ids))
    return sorted(api.c.selection)


def _set_playhead(api, time):
    api.c.set_playhead(max(0.0, float(time)))
    return api.c.playhead


def _undo(api):
    if not api.c.can_undo:
        return False
    api.c.undo()
    return True


def _redo(api):
    if not api.c.can_redo:
        return False
    api.c.redo()
    return True


def _new_project(api, width=1920, height=1080, fps=30.0):
    if api.c.dirty:
        raise CommandError("The current project has unsaved changes. Save it first (save_project).")
    api.c.new_project(int(width) // 2 * 2, int(height) // 2 * 2, float(fps))
    api.c.size_locked = True
    return project_info(api.c)


def _open_project(api, path):
    if api.c.dirty:
        raise CommandError("The current project has unsaved changes. Save it first (save_project).")
    api.c.open_project(os.path.abspath(path))
    return project_info(api.c)


def _save_project(api, path=None):
    return api.c.save_project(os.path.abspath(path) if path else None)


def _set_sequence(api, width=None, height=None, fps=None):
    c = api.c
    with c.transaction("Configuración de la secuencia"):
        if width:
            c.project.width = max(2, int(width) // 2 * 2)
        if height:
            c.project.height = max(2, int(height) // 2 * 2)
        if fps:
            c.project.fps = max(1.0, min(120.0, float(fps)))
    c.size_locked = True
    return {"width": c.project.width, "height": c.project.height, "fps": c.project.fps}


def _make_vertical(api, fill=True):
    return {"reframed": api.c.make_vertical(fill=bool(fill))}


def _fill_frame(api, ids):
    return {"reframed": api.c.fill_frame(api.ids(ids))}


def run_reframe(api, ids=None, progress=None, pace: str = "normal") -> dict:
    """Reencuadre automático de los clips (todos los de video si ids es None): analiza fuera del hilo de la ventana
    y aplica en un solo deshacer."""
    from pyedit import reframe
    if not reframe.available():
        raise CommandError("The face detector of Cat AI is not installed (catai/face).")
    jobs = api.main(lambda: api.c.reframe_jobs(api.ids(ids) if ids is not None
                                               else [c.id for c in api.c.project.clips]))
    results, faces, shots = {}, 0, 0
    for k, job in enumerate(jobs):
        part = (lambda f, t, k=k: progress((k + f) / len(jobs), t)) if progress else None
        keys, info = reframe.follow(job["path"], job["start"], job["end"], job["width"], job["height"],
                                    job["visible"], part, pace)
        results[job["id"]] = (job, keys)
        faces += info.get("faces", 0)
        shots += info.get("shots", 0)
    n = api.main(lambda: api.c.apply_reframe(results)) if results else 0
    return {"reframed": n, "shots": shots, "frames_with_faces": faces}


def _auto_reframe(api, ids=None, pace="normal"):
    return run_reframe(api, ids, pace=pace)


def _easycap(api, ids, pop=0.2, fade_out=True, remove=False):
    if remove:
        return {"removed": api.c.remove_easycap(api.ids(ids))}
    done, skipped = api.c.apply_easycap(float(pop), bool(fade_out), api.ids(ids))
    return {"animated": done, "skipped_audio": skipped}


def _easycut(api, paths, order="date", remove_silence=True, threshold_db=-35.0, min_silence=0.6, zoom="alt",
             transition=0.2):
    from pyedit import easycut
    items = easycut.plan([os.path.abspath(p) for p in paths], order, bool(remove_silence), float(threshold_db),
                         float(min_silence))
    ids = api.main(lambda: api.c.build_montage(items, zoom, float(transition)))
    return {"clips": ids, "summary": easycut.summary(items)}


def _auto_subtitles(api, language="auto", style=None, translate=False, start=None, end=None, pop=None,
                    lyrics=None):
    from pyedit import easycap, subtitler, transcribe
    from .subtitles_dialog import look
    if not transcribe.available():
        raise CommandError("Cat AI's voice models are not installed (catai/voice).")
    snap = api.main(lambda: (api.c.project.clone(), api.c.project.width, api.c.project.height))
    project, w, h = snap
    style = style or ("corto" if h > w else "normal")
    a = 0.0 if start is None else float(start)
    b = project.duration if end is None else float(end)
    whole = a <= 1e-6 and b >= project.duration - 1e-6
    try:
        audio = transcribe.project_audio(project, None if whole else (a, b))
        result = transcribe.transcribe_audio(audio, language, "translate" if translate else "transcribe",
                                             lyrics=lyrics)
    finally:
        transcribe.release()
    cues = subtitler.build(result.segments, result.speech, style, offset=a)
    size, position = look(style, w, h)
    anim = easycap.text_anim() if (pop if pop is not None else h > w) else None
    n = api.main(lambda: api.c.add_subtitles(cues, size, position, anim)) if cues else 0
    return {"language": result.language, "subtitles": n,
            "text": [{"start": round(s, 3), "end": round(e, 3), "text": t} for s, e, t in cues]}


def _transcribe(api, path, language="auto", start=0.0, duration=None):
    from pyedit import transcribe
    if not transcribe.available():
        raise CommandError("Cat AI's voice models are not installed (catai/voice).")
    try:
        r = transcribe.transcribe(os.path.abspath(path), language, start=float(start),
                                  duration=None if duration is None else float(duration))
    finally:
        transcribe.release()
    return {"language": r.language,
            "segments": [{"start": round(s.start + float(start), 3), "end": round(s.end + float(start), 3),
                          "text": s.text} for s in r.segments]}                  # tiempos del archivo


def _render(api, path, start=None, end=None, quality="high"):
    from pyedit import render_project
    project = api.main(lambda: api.c.project.clone())
    in_out = None
    if start is not None or end is not None:
        in_out = (0.0 if start is None else float(start), project.duration if end is None else float(end))
    crf, preset = {"draft": (30, "veryfast"), "normal": (23, "medium"), "high": (18, "slow")}.get(quality, (18, "slow"))
    out = os.path.abspath(path)
    render_project(project, out, in_out=in_out, crf=crf, preset=preset)
    return {"path": out}


def _media_path(path) -> str:
    p = os.path.abspath(str(path))
    if not os.path.isfile(p):
        raise CommandError(f"File not found: {p}")
    return p


def _moments(moments) -> list:
    from pyedit import clipper
    out = []
    for k, m in enumerate(moments or [], 1):
        try:
            a, b = float(m["start"]), float(m["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CommandError("Each moment needs start and end (seconds).") from exc
        if b - a < 1.0:
            raise CommandError(f"Moment {k} is shorter than 1 second.")
        out.append(clipper.Highlight(a, b, a, 0.0, [], str(m.get("title") or f"Momento {k}")))
    if not out:
        raise CommandError("No moments given.")
    return out


def _clipper_find(api, path, format="short", count=8, length=None, speech=False, keywords=None):
    from pyedit import clipper
    found, sig = clipper.find(_media_path(path), format, int(count), length, bool(speech), keywords or [])
    return {"duration": round(sig.duration, 2), "moments": [h.as_dict() for h in found]}


def _clipper_export(api, path, moments, folder, formats=None, jumpcuts=True, subtitles=False, quality="high",
                    follow=True):
    from .clipper_export import export
    done = export(_media_path(path), _moments(moments), os.path.abspath(folder), formats or ["short"],
                  bool(jumpcuts), bool(subtitles), quality=quality, follow=bool(follow))
    return {"files": done}


def _clipper_place(api, path, moments):
    p = _media_path(path)
    hs = _moments(moments)
    return api.c.place_highlights(p, [(h.start, h.end, h.title) for h in hs])


def _get_frame(api, time=None, path=None, width=640):
    """Picture of the sequence at a moment (what the Program monitor shows), as a PNG file."""
    import subprocess
    from pyedit import render_project
    from pyedit.core import NO_WINDOW, _bin
    project, t = api.main(lambda: (api.c.project.clone(), api.c.playhead))
    t = t if time is None else float(time)
    if project.duration <= 0:
        raise CommandError("The sequence is empty.")
    t = min(max(0.0, t), max(0.0, project.duration - 1.0 / max(project.fps, 1)))
    out = os.path.abspath(path) if path else os.path.join(tempfile.gettempdir(), f"catcinema_frame_{os.getpid()}.png")
    with tempfile.TemporaryDirectory(prefix="catcinema_frame_") as d:
        clip = os.path.join(d, "f.mp4")
        render_project(project, clip, in_out=(t, min(project.duration, t + 2.0 / max(project.fps, 1))),
                       crf=18, preset="ultrafast")
        subprocess.run([_bin("ffmpeg"), "-y", "-loglevel", "error", "-i", clip, "-frames:v", "1",
                        "-vf", f"scale={int(width)}:-2", out], check=True, **NO_WINDOW)
    return {"path": out, "time": t}


def _builtin_commands() -> List[Command]:
    ids = _ids()
    return [
        Command("get_project", "Everything about the open project: size, fps, tracks, clips (with ids), markers, "
                "selection and imported media. Call this first.", fn=_get_project, writes=False),
        Command("list_commands", "All commands with their arguments (JSON Schema).", fn=_list_commands, writes=False),
        Command("list_effects", "Video and audio effects that can be added, with their parameters.",
                fn=_list_effects, writes=False),
        Command("list_transitions", "Transition types.", fn=_list_transitions, writes=False),
        Command("list_fonts", "Font families installed on this computer (for texts).", fn=_list_fonts, writes=False),
        Command("import_media", "Add files to the project panel (does not put them in the sequence).",
                {"paths": {"type": "array", "items": {"type": "string"}, "description": "Absolute file paths."}},
                ["paths"], _import_media),
        Command("insert_clip", "Put a file (or a range of it) in the sequence, overwriting what is there. Video "
                "with sound creates a linked video+audio pair. Returns the new clip ids.",
                {"path": _str("Absolute path of the video, audio or image."),
                 "start": _num("Sequence time in seconds (default: end of the sequence)."),
                 "track": _int("Track index (default: first video track, or first audio track)."),
                 "src_in": _num("Start inside the file, seconds."), "src_out": _num("End inside the file, seconds."),
                 "parts": _str("both | video | audio", enum=["both", "video", "audio"])}, ["path"], _insert_clip),
        Command("delete_clips", "Delete clips. With ripple, later clips move left to close the gap.",
                {"ids": ids, "ripple": _bool("Close the gap.")}, ["ids"], _delete_clips),
        Command("move_clips", "Move clips (and their linked partners) in time and/or between tracks of the same "
                "kind. Overwrites what is at the destination.",
                {"ids": ids, "seconds": _num("Time offset."), "tracks": _int("Track offset.")}, ["ids"], _move_clips),
        Command("split", "Cut at a sequence time: all clips under it, or only the given ones.",
                {"time": _num("Seconds."), "ids": ids}, ["time"], _split),
        Command("trim_clip", "Move the start or end edge of a clip (positive = to the right).",
                {"id": _str("Clip id."), "edge": _str("start | end", enum=["start", "end"]),
                 "seconds": _num("Offset.")}, ["id", "edge", "seconds"], _trim_clip),
        Command("set_clip", "Change clip properties. Texts: text, size, color, position, box. Video/image: opacity. "
                "Audio: volume. All: name, speed, fade_in, fade_out, duration (images/texts), enabled.",
                {"id": _str("Clip id."), "name": _str(""), "speed": _num("1 = normal."), "volume": _num("1 = 0 dB."),
                 "opacity": _num("0..1"), "fade_in": _num("Seconds."), "fade_out": _num("Seconds."),
                 "text": _str(""), "size": _int("Font size in sequence pixels."), "color": _str("e.g. white, #ffcc00"),
                 "position": _str("center | top | bottom | top-left | top-right | bottom-left | bottom-right"),
                 "box": _bool("Dark box behind the text."), "duration": _num("Seconds (images and texts)."),
                 "font": _str("Text font family (see list_fonts)."), "bold": _bool("Bold text."),
                 "italic": _bool("Italic text."),
                 "enabled": _bool("False hides/mutes the clip.")}, ["id"], _set_clip),
        Command("add_text", "Add a text (title or caption) to the sequence.",
                {"text": _str("The text; use \\n for a second line."), "start": _num("Seconds (default: playhead)."),
                 "duration": _num("Seconds."), "size": _int("Font size (default depends on the sequence)."),
                 "position": _str("center | top | bottom | …"), "color": _str(""), "box": _bool(""),
                 "font": _str("Font family installed on this computer (see list_fonts). Empty = default."),
                 "bold": _bool("Bold (default true)."), "italic": _bool("Italic."),
                 "track": _int("Video track index (default V2)."), "pop": _bool("EasyCap pop animation.")},
                ["text"], _add_text),
        Command("add_effect", "Add an effect (see list_effects) to clips, with optional parameter values.",
                {"ids": ids, "effect": _str("Effect type."), "params": {"type": "object",
                                                                         "description": "{param key: value}"}},
                ["ids", "effect"], _add_effect),
        Command("remove_effects", "Remove all effects from clips.", {"ids": ids}, ["ids"], _remove_effects),
        Command("set_transition", "Put (or remove with type 'none') a transition at the start ('in') or end ('out') "
                "of video/image clips.",
                {"ids": ids, "type": _str("See list_transitions, or 'none'."), "side": _str("in | out"),
                 "duration": _num("Seconds.")}, ["ids"], _set_transition),
        Command("add_marker", "Add a sequence marker.",
                {"time": _num("Seconds."), "name": _str(""), "comment": _str(""), "color": _str(""),
                 "duration": _num("Seconds (0 = a point).")}, ["time"], _add_marker),
        Command("set_in_out", "Set (or clear with null) the sequence In and Out marks.",
                {"start": _num("Seconds."), "end": _num("Seconds.")}, [], _set_in_out),
        Command("select", "Select clips in the timeline (the person sees it).", {"ids": ids}, ["ids"], _select,
                writes=False),
        Command("set_playhead", "Move the playhead (the Program monitor shows that moment).",
                {"time": _num("Seconds.")}, ["time"], _set_playhead, writes=False),
        Command("undo", "Undo the last change.", fn=_undo),
        Command("redo", "Redo.", fn=_redo),
        Command("new_project", "Start a new empty project (fails if there are unsaved changes).",
                {"width": _int(""), "height": _int(""), "fps": _num("")}, [], _new_project),
        Command("open_project", "Open a project file (fails if there are unsaved changes).",
                {"path": _str("Absolute path.")}, ["path"], _open_project),
        Command("save_project", "Save the project (to `path`, or where it was saved before).",
                {"path": _str("Absolute path, .ccsp")}, [], _save_project),
        Command("set_sequence", "Change the sequence resolution and/or frame rate.",
                {"width": _int(""), "height": _int(""), "fps": _num("")}, [], _set_sequence),
        Command("make_vertical", "Turn the sequence into vertical 9:16 (1080x1920) for Shorts/Reels/TikTok; with "
                "fill, every clip fills the frame (centered).", {"fill": _bool("Default true.")}, [], _make_vertical),
        Command("fill_frame", "Scale video/image clips so they fill the frame without black bars.",
                {"ids": ids}, ["ids"], _fill_frame),
        Command("auto_reframe", "Automatic reframing: video clips wider than the frame (a horizontal video filling a "
                "vertical sequence) follow the people in them (faces; on-screen motion if there are none), with "
                "steady shots, cuts and gentle pans. One undo step. Without ids: every video clip.",
                {"ids": ids, "pace": {"type": "string", "enum": ["calm", "normal", "lively"],
                                      "description": "Camera pace: calm (fewer, longer shots), normal, lively."}},
                [], _auto_reframe, heavy=True),
        Command("easycap", "EasyCap pop animation on texts, videos and images (or remove it).",
                {"ids": ids, "pop": _num("Entry length, 0.05–1 s."), "fade_out": _bool("Fade out at the end."),
                 "remove": _bool("Remove the animation instead.")}, ["ids"], _easycap),
        Command("easycut", "EasyCut automatic montage: orders files, removes silences and places the pieces at the "
                "end of the sequence with zoom and dissolves.",
                {"paths": {"type": "array", "items": {"type": "string"}}, "order": _str("date | name"),
                 "remove_silence": _bool(""), "threshold_db": _num("Silence threshold, e.g. -35."),
                 "min_silence": _num("Seconds."), "zoom": _str("alt | push | none"),
                 "transition": _num("Dissolve seconds, 0 = cut.")}, ["paths"], _easycut, heavy=True),
        Command("auto_subtitles", "Cat AI listens to the sequence (or start..end) and adds subtitles as texts on V3. "
                "Local, offline. Returns the subtitle text too.",
                {"language": _str("auto, es, en, pt, fr…"), "style": _str("normal | corto (short, for vertical)"),
                 "translate": _bool("Write them in English."), "start": _num(""), "end": _num(""),
                 "pop": _bool("EasyCap pop (default: on in vertical sequences)."),
                 "lyrics": _bool("Song lyrics mode (default: automatic).")}, [], _auto_subtitles, heavy=True),
        Command("transcribe", "Transcribe a media file with Cat AI (local) without touching the project: segments "
                "with times. Useful to decide where to cut.",
                {"path": _str("Absolute path."), "language": _str("auto, es, en…"), "start": _num("Seconds."),
                 "duration": _num("Seconds (default: to the end).")}, ["path"], _transcribe, heavy=True, writes=False),
        Command("render", "Export the sequence (or start..end). The extension picks the format: .mp4/.mov/.mkv "
                "(H.264 + AAC), .webm (VP9 + Opus), .gif (no sound), or sound only .wav/.flac/.mp3/.m4a.",
                {"path": _str("Absolute output path (.mp4, .mov, .mkv, .webm, .gif, .wav, .flac, .mp3, .m4a)"),
                 "start": _num(""), "end": _num(""),
                 "quality": _str("draft | normal | high")}, ["path"], _render, heavy=True, writes=False),
        Command("get_frame", "Save a PNG of what the sequence looks like at a time (default: playhead), to look at it.",
                {"time": _num("Seconds."), "path": _str("Absolute .png path (default: temp)."),
                 "width": _int("Pixels, default 640.")}, [], _get_frame, heavy=True, writes=False),
        Command("clipper_find", "Cat Clipper: find the best moments of a livestream recording (loudness peaks, "
                "excitement, on-screen action; with speech=true Cat AI also listens for laughs, reactions and "
                "keywords). Does not touch the project. Returns moments with start/end in file seconds.",
                {"path": _str("Absolute path of the recording."),
                 "format": _str("short (vertical, ~30 s) | horizontal (~75 s)"),
                 "count": _int("How many moments (default 8)."), "length": _num("Seconds per clip (optional)."),
                 "speech": {"type": "boolean", "description": "Also listen with Cat AI (slower)."},
                 "keywords": {"type": "array", "items": {"type": "string"},
                              "description": "Words that make a moment better (with speech)."}},
                ["path"], _clipper_find, heavy=True, writes=False),
        Command("clipper_export", "Cat Clipper: edit and export moments as finished clips (jump cuts without pauses, "
                "vertical 9:16 filling the frame for shorts, optional Cat AI subtitles with pop). Does not touch the "
                "project. Returns the files.",
                {"path": _str("Absolute path of the recording."),
                 "moments": {"type": "array", "description": "From clipper_find (or your own).",
                             "items": {"type": "object", "properties": {"start": {"type": "number"},
                                                                        "end": {"type": "number"},
                                                                        "title": {"type": "string"}},
                                       "required": ["start", "end"]}},
                 "folder": _str("Output folder."),
                 "formats": {"type": "array", "items": {"type": "string", "enum": ["short", "horizontal"]}},
                 "jumpcuts": {"type": "boolean"}, "subtitles": {"type": "boolean"},
                 "follow": {"type": "boolean", "description": "Shorts follow the people (default true)."},
                 "quality": _str("draft | normal | high")},
                ["path", "moments", "folder"], _clipper_export, heavy=True, writes=False),
        Command("clipper_place", "Cat Clipper: put moments of a recording at the end of the sequence, one after another, "
                "with a marker titled like each moment. One undo step.",
                {"path": _str("Absolute path of the recording."),
                 "moments": {"type": "array", "items": {"type": "object"}, "description": "{start, end, title}"}},
                ["path", "moments"], _clipper_place),
    ]
