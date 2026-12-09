"""
pyedit.core - motor del editor.

La idea: describimos la edicion (clips, textos, musica) como datos de Python
y eso se traduce a UN solo comando de FFmpeg con filter_complex. Asi el editor
es pequeno, rapido y facil de escalar: agregar una funcion nueva casi siempre
es agregar un filtro mas a la cadena.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections import deque
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import Callable, Optional, Union

__all__ = [
    "EditorError", "MediaInfo", "probe",
    "Clip", "Text", "Music", "Timeline",
]


class EditorError(Exception):
    """Error de uso o de FFmpeg, con un mensaje legible."""


# En Windows evita que aparezca una ventana de consola cada vez que se llama a FFmpeg
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


# --------------------------------------------------------------------------
# Utilidades de FFmpeg
# --------------------------------------------------------------------------

def _bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise EditorError(
            f"No encontre '{name}'. Instala FFmpeg y verifica que este en el PATH "
            "(Windows: winget install ffmpeg | Mac: brew install ffmpeg | "
            "Linux: sudo apt install ffmpeg)."
        )
    return path


@dataclass
class MediaInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_video: bool
    has_audio: bool
    vcodec: str = ""            # h264, hevc… (para mostrar el formato en Propiedades)
    acodec: str = ""            # aac, mp3, pcm_s16le…
    sample_rate: int = 0
    channels: int = 0


def _parse_rate(rate: str) -> float:
    try:
        num, den = rate.split("/")
        return float(num) / float(den) if float(den) else 0.0
    except (ValueError, AttributeError):
        return 0.0


def _rotation(stream: dict) -> int:
    """Rotacion en grados (videos de celular suelen traerla en metadatos)."""
    rot = (stream.get("tags") or {}).get("rotate")
    if rot is None:
        for side in stream.get("side_data_list") or []:
            if "rotation" in side:
                rot = side["rotation"]
                break
    try:
        return int(float(rot)) % 360 if rot is not None else 0
    except (TypeError, ValueError):
        return 0


def probe(path: Union[str, os.PathLike]) -> MediaInfo:
    """Lee duración, resolución, fps y si hay audio (usa ffprobe)."""
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise EditorError(f"No existe el archivo: {path}")
    res = subprocess.run(
        [_bin("ffprobe"), "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", **NO_WINDOW,
    )
    if res.returncode != 0:
        raise EditorError(f"ffprobe no pudo leer {path}:\n{res.stderr.strip()}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams
                  if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float((data.get("format") or {}).get("duration") or 0.0)
    if duration <= 0 and video:
        duration = float(video.get("duration") or 0.0)

    width = height = 0
    fps = 0.0
    if video:
        width, height = int(video.get("width", 0)), int(video.get("height", 0))
        if _rotation(video) in (90, 270):
            width, height = height, width
        fps = _parse_rate(video.get("avg_frame_rate") or video.get("r_frame_rate") or "")
    try:
        rate = int((audio or {}).get("sample_rate") or 0)
    except (TypeError, ValueError):
        rate = 0
    return MediaInfo(path, duration, width, height, fps, video is not None, audio is not None,
                     vcodec=str((video or {}).get("codec_name") or ""), acodec=str((audio or {}).get("codec_name") or ""),
                     sample_rate=rate, channels=int((audio or {}).get("channels") or 0))


_FONT_CANDIDATES = [
    # Windows
    "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def default_font() -> Optional[str]:
    return next((f for f in _FONT_CANDIDATES if os.path.isfile(f)), None)


def _fpath(path: str) -> str:
    """Escapa una ruta para usarla dentro de un filtro de FFmpeg (C:/ -> C\\:/)."""
    return str(path).replace("\\", "/").replace(":", "\\:")


def _fps_expr(fps: float) -> str:
    frac = Fraction(fps).limit_denominator(1001)
    return f"{frac.numerator}/{frac.denominator}"


def _atempo_chain(speed: float) -> list:
    """atempo solo acepta 0.5-2.0 por filtro; encadenamos si hace falta."""
    if abs(speed - 1.0) < 1e-6:
        return []
    chain = []
    while speed > 2.0:
        chain.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        chain.append("atempo=0.5")
        speed /= 0.5
    chain.append(f"atempo={speed:.5f}")
    return chain


# --------------------------------------------------------------------------
# Modelo de datos
# --------------------------------------------------------------------------

@dataclass
class Clip:
    """Un segmento de un archivo de video dentro de la linea de tiempo."""
    path: str
    start: float = 0.0               # segundo donde empieza el recorte
    end: Optional[float] = None      # segundo donde termina (None = hasta el final)
    volume: float = 1.0              # 1.0 = original, 0.5 = mitad
    mute: bool = False
    speed: float = 1.0               # 2.0 = el doble de rapido
    fade_in: float = 0.0             # segundos (video y audio)
    fade_out: float = 0.0

    def __post_init__(self):
        self.path = os.fspath(self.path)
        if self.speed <= 0:
            raise EditorError("speed debe ser mayor que 0.")
        if self.volume < 0:
            raise EditorError("volume no puede ser negativo.")
        if self.start < 0:
            raise EditorError("start no puede ser negativo.")


_POS = {
    "center":       ("(w-text_w)/2", "(h-text_h)/2"),
    "top":          ("(w-text_w)/2", "h*0.08"),
    "bottom":       ("(w-text_w)/2", "h-text_h-h*0.08"),
    "top-left":     ("w*0.05", "h*0.08"),
    "top-right":    ("w-text_w-w*0.05", "h*0.08"),
    "bottom-left":  ("w*0.05", "h-text_h-h*0.08"),
    "bottom-right": ("w-text_w-w*0.05", "h-text_h-h*0.08"),
}


@dataclass
class Text:
    """Texto sobre el video. Los tiempos son de la linea de tiempo final."""
    text: str
    start: float
    end: float
    position: str = "bottom"         # center, top, bottom, top-left, ...
    size: int = 56                   # en pixeles
    color: str = "white"
    box: bool = True                 # fondo semitransparente detras del texto
    box_color: str = "black@0.5"
    x: Optional[str] = None          # expresion de FFmpeg para posicion manual
    y: Optional[str] = None
    font: Optional[str] = None       # ruta a un .ttf/.otf

    def __post_init__(self):
        if self.end <= self.start:
            raise EditorError(f"Texto '{self.text}': end debe ser mayor que start.")
        if self.position not in _POS:
            raise EditorError(
                f"position '{self.position}' no existe. Opciones: {', '.join(_POS)}.")

    def xy(self):
        base_x, base_y = _POS[self.position]
        return (self.x or base_x, self.y or base_y)


@dataclass
class Music:
    """Pista de música de fondo que se mezcla con el audio de los clips."""
    path: str
    volume: float = 0.25
    loop: bool = True                # repetir si la cancion es mas corta que el video
    fade_out: float = 1.5

    def __post_init__(self):
        self.path = os.fspath(self.path)


# --------------------------------------------------------------------------
# Linea de tiempo
# --------------------------------------------------------------------------

_PROGRESS_KEYS = {
    "frame", "fps", "bitrate", "total_size", "out_time_us", "out_time_ms",
    "out_time", "dup_frames", "drop_frames", "speed", "progress",
}


@dataclass
class Timeline:
    """
    Conjunto de clips en orden + textos + musica.

    width/height/fps en None = se toman del primer clip.
    crossfade > 0 = transicion entre clips (segundos); 0 = corte directo.
    transition = nombre de transicion de xfade (fade, dissolve, wipeleft, slideleft...).
    """
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    crossfade: float = 0.0
    transition: str = "fade"
    crf: int = 20                    # calidad x264: menor = mejor y mas pesado
    preset: str = "medium"           # ultrafast ... veryslow
    clips: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    music: Optional[Music] = None

    # ---- construccion ----------------------------------------------------

    def add(self, clip: Union[Clip, str, os.PathLike], **opts) -> "Timeline":
        if isinstance(clip, Clip):
            if opts:
                raise TypeError("Si pasas un Clip ya armado, no pases opciones extra.")
        else:
            clip = Clip(os.fspath(clip), **opts)
        self.clips.append(clip)
        return self

    def add_text(self, text: str, start: float, end: float, **opts) -> "Timeline":
        self.texts.append(Text(text, start, end, **opts))
        return self

    def set_music(self, path: Union[str, os.PathLike], **opts) -> "Timeline":
        self.music = Music(os.fspath(path), **opts)
        return self

    # ---- guardar / cargar proyecto ---------------------------------------

    def to_dict(self) -> dict:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict, base_dir: Optional[str] = None) -> "Timeline":
        data = dict(data)

        def fix(item: dict) -> dict:
            item = dict(item)
            p = item.get("path")
            if base_dir and p and not os.path.isabs(p):
                item["path"] = os.path.join(base_dir, p)
            return item

        try:
            clips = [Clip(**fix(c)) for c in data.pop("clips", [])]
            texts = [Text(**t) for t in data.pop("texts", [])]
            music = data.pop("music", None)
            music = Music(**fix(music)) if music else None
            return cls(clips=clips, texts=texts, music=music, **data)
        except TypeError as exc:
            raise EditorError(f"Proyecto inválido: {exc}") from exc

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, path: str) -> "Timeline":
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return cls.from_dict(data, base_dir=os.path.dirname(os.path.abspath(path)))

    # ---- planificacion ---------------------------------------------------

    def _plan(self) -> list:
        """Por cada clip: (clip, info, start, end, duracion_final)."""
        if not self.clips:
            raise EditorError("La linea de tiempo esta vacia: agrega al menos un clip.")
        plan = []
        for i, clip in enumerate(self.clips, start=1):
            info = probe(clip.path)
            if not info.has_video:
                raise EditorError(f"Clip {i} ({clip.path}) no tiene video.")
            start = clip.start
            end = info.duration if clip.end is None else min(clip.end, info.duration)
            if end <= start:
                raise EditorError(
                    f"Clip {i} ({clip.path}): rango inválido "
                    f"(inicio={start:.2f}s, fin={end:.2f}s, el archivo dura {info.duration:.2f}s).")
            plan.append((clip, info, start, end, (end - start) / clip.speed))

        d, n = float(self.crossfade), len(plan)
        if d > 0 and n > 1:
            for i, (_, _, _, _, dur) in enumerate(plan, start=1):
                needed = d * (2 if 1 < i < n else 1)
                if dur <= needed:
                    raise EditorError(
                        f"El clip {i} dura {dur:.2f}s y no alcanza para un crossfade de "
                        f"{d}s (necesita mas de {needed:.2f}s). Baja el crossfade o alarga el clip.")
        return plan

    # ---- construccion del comando ----------------------------------------

    def build_command(self, output: str, workdir: str):
        """Devuelve (lista_de_argumentos, duracion_total_en_segundos)."""
        plan = self._plan()
        n = len(plan)
        first = plan[0][1]
        W = (self.width or first.width)
        H = (self.height or first.height)
        W -= W % 2
        H -= H % 2
        if W <= 0 or H <= 0:
            raise EditorError("Resolución inválida.")
        fps = _fps_expr(self.fps or first.fps or 30.0)
        d = float(self.crossfade)

        cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
               "-progress", "pipe:1", "-nostats"]
        parts = []

        # 1) Cada clip: recorte (en la entrada, rapido), escala, fps, velocidad, fades
        for i, (clip, info, start, end, dur) in enumerate(plan):
            cmd += ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", os.path.abspath(clip.path)]

            v = [
                f"[{i}:v:0]setpts=(PTS-STARTPTS)/{clip.speed:.5f}",
                f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black",
                "setsar=1",
                f"fps={fps}",
                f"trim=duration={dur:.3f}",
                "setpts=PTS-STARTPTS",
                "format=yuv420p",
            ]
            if clip.fade_in > 0:
                v.append(f"fade=t=in:st=0:d={clip.fade_in:.3f}")
            if clip.fade_out > 0:
                v.append(f"fade=t=out:st={max(dur - clip.fade_out, 0):.3f}:d={clip.fade_out:.3f}")
            parts.append(",".join(v) + f"[v{i}]")

            if info.has_audio and not clip.mute:
                a = [f"[{i}:a:0]asetpts=PTS-STARTPTS", *_atempo_chain(clip.speed)]
                if abs(clip.volume - 1.0) > 1e-6:
                    a.append(f"volume={clip.volume:.3f}")
                a += [
                    "aresample=48000",
                    "aformat=sample_fmts=fltp:channel_layouts=stereo",
                    f"apad=whole_dur={dur:.3f}",       # exacto: rellena o recorta al largo del video
                    f"atrim=duration={dur:.3f}",
                    "asetpts=PTS-STARTPTS",
                ]
            else:  # sin audio (o silenciado): silencio, para que todos los clips encajen
                a = [
                    f"anullsrc=r=48000:cl=stereo:d={dur:.3f}",
                    "aformat=sample_fmts=fltp:channel_layouts=stereo",
                    "asetpts=PTS-STARTPTS",
                ]
            if clip.fade_in > 0:
                a.append(f"afade=t=in:st=0:d={clip.fade_in:.3f}")
            if clip.fade_out > 0:
                a.append(f"afade=t=out:st={max(dur - clip.fade_out, 0):.3f}:d={clip.fade_out:.3f}")
            parts.append(",".join(a) + f"[a{i}]")

        # 2) Unir clips: corte directo (concat) o con transicion (xfade/acrossfade)
        if n == 1:
            vcur, acur, total = "[v0]", "[a0]", plan[0][4]
        elif d <= 0:
            inputs = "".join(f"[v{i}][a{i}]" for i in range(n))
            parts.append(f"{inputs}concat=n={n}:v=1:a=1[vcat][acat]")
            vcur, acur, total = "[vcat]", "[acat]", sum(p[4] for p in plan)
        else:
            length = plan[0][4]
            vcur, acur = "[v0]", "[a0]"
            for k in range(1, n):
                offset = length - d
                parts.append(
                    f"{vcur}[v{k}]xfade=transition={self.transition}:"
                    f"duration={d:.3f}:offset={offset:.3f}[vx{k}]")
                parts.append(f"{acur}[a{k}]acrossfade=d={d:.3f}:c1=tri:c2=tri[ax{k}]")
                length += plan[k][4] - d
                vcur, acur = f"[vx{k}]", f"[ax{k}]"
            total = length

        # 3) Textos (tiempos absolutos de la linea de tiempo final)
        for j, text in enumerate(self.texts):
            fname = f"text{j}.txt"   # en workdir; FFmpeg corre con cwd=workdir
            # newline="\n": con \r\n FFmpeg dibuja una línea vacía de más entre cada línea
            with open(os.path.join(workdir, fname), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text.text)
            x, y = text.xy()
            opts = []
            font = text.font or default_font()
            if font:
                opts.append(f"fontfile='{_fpath(font)}'")
            opts += [
                f"textfile={fname}", "expansion=none",
                f"fontsize={text.size}", f"fontcolor={text.color}",
                f"x='{x}'", f"y='{y}'",
                f"enable='between(t,{text.start:.3f},{text.end:.3f})'",
            ]
            if text.box:
                opts += ["box=1", f"boxcolor={text.box_color}", "boxborderw=16"]
            else:
                opts += ["borderw=3", "bordercolor=black@0.8"]
            parts.append(f"{vcur}drawtext={':'.join(opts)}[vt{j}]")
            vcur = f"[vt{j}]"

        # 4) Musica de fondo
        if self.music:
            music = self.music
            if not probe(music.path).has_audio:
                raise EditorError(f"La música ({music.path}) no tiene audio.")
            if music.loop:
                cmd += ["-stream_loop", "-1"]
            cmd += ["-i", os.path.abspath(music.path)]
            fade = min(music.fade_out, total)
            chain = [
                f"[{n}:a:0]aresample=48000",
                "aformat=sample_fmts=fltp:channel_layouts=stereo",
                f"volume={music.volume:.3f}",
                f"atrim=duration={total:.3f}",
                "asetpts=PTS-STARTPTS",
            ]
            if fade > 0:
                chain.append(f"afade=t=out:st={total - fade:.3f}:d={fade:.3f}")
            parts.append(",".join(chain) + "[mus]")
            parts.append(f"{acur}[mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]")
            acur = "[aout]"

        cmd += [
            "-filter_complex", ";".join(parts),
            "-map", vcur, "-map", acur,
            "-c:v", "libx264", "-preset", self.preset, "-crf", str(self.crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            "-t", f"{total:.3f}",
            output,
        ]
        return cmd, total

    # ---- exportar --------------------------------------------------------

    def render(self, output: Union[str, os.PathLike],
               on_progress: Optional[Callable[[float], None]] = None) -> str:
        """Renderiza el video. on_progress recibe un número de 0.0 a 1.0."""
        out = os.path.abspath(os.fspath(output))
        os.makedirs(os.path.dirname(out), exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="pyedit_") as work:
            cmd, total = self.build_command(out, work)
            proc = subprocess.Popen(
                cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
            )
            errors = deque(maxlen=30)
            for raw in proc.stdout:
                line = raw.strip()
                key, _, value = line.partition("=")
                if key in ("out_time_us", "out_time_ms"):
                    # out_time_ms de FFmpeg en realidad viene en microsegundos
                    try:
                        seconds = int(value) / 1_000_000
                    except ValueError:
                        continue
                    if on_progress and total > 0:
                        on_progress(max(0.0, min(seconds / total, 1.0)))
                elif key in _PROGRESS_KEYS or key.startswith("stream_"):
                    continue
                elif line:
                    errors.append(line)
            code = proc.wait()

        if code != 0:
            raise EditorError("FFmpeg fallo:\n" + "\n".join(errors))
        if on_progress:
            on_progress(1.0)
        return out
