"""Interfaz de linea de comandos:  python -m pyedit <comando> ..."""
from __future__ import annotations

import argparse
import sys

from .core import Clip, EditorError, Timeline, probe


def _bar(frac: float) -> None:
    width = 30
    filled = int(frac * width)
    sys.stdout.write(f"\r[{'#' * filled}{'.' * (width - filled)}] {frac * 100:5.1f}%")
    sys.stdout.flush()
    if frac >= 1.0:
        print()


def _common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("-o", "--output", required=True, help="archivo de salida (.mp4)")
    sub.add_argument("--width", type=int, help="ancho (por defecto: el del primer clip)")
    sub.add_argument("--height", type=int, help="alto (por defecto: el del primer clip)")
    sub.add_argument("--fps", type=float, help="fps (por defecto: los del primer clip)")
    sub.add_argument("--crf", type=int, default=20, help="calidad x264, menor = mejor (def. 20)")


def _timeline(args) -> Timeline:
    return Timeline(width=args.width, height=args.height, fps=args.fps, crf=args.crf)


def _render(tl: Timeline, output: str) -> int:
    out = tl.render(output, on_progress=_bar)
    print(f"Listo: {out}")
    return 0


def cmd_info(args) -> int:
    info = probe(args.input)
    print(f"Archivo : {info.path}")
    print(f"Duración: {info.duration:.2f} s")
    if info.has_video:
        print(f"Video   : {info.width}x{info.height} @ {info.fps:.2f} fps")
    else:
        print("Video   : no")
    print(f"Audio   : {'sí' if info.has_audio else 'no'}")
    return 0


def cmd_cut(args) -> int:
    tl = _timeline(args)
    tl.add(Clip(args.input, start=args.start, end=args.end))
    return _render(tl, args.output)


def cmd_join(args) -> int:
    tl = _timeline(args)
    tl.crossfade = args.crossfade
    tl.transition = args.transition
    for path in args.inputs:
        tl.add(path)
    return _render(tl, args.output)


def cmd_project(args) -> int:
    return _render(Timeline.load(args.file), args.output)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pyedit", description="Editor de video mínimo sobre FFmpeg.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info", help="muestra duración, resolución y audio de un archivo")
    s.add_argument("input")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("cut", help="recorta un segmento de un video")
    s.add_argument("input")
    s.add_argument("-s", "--start", type=float, default=0.0, help="segundo de inicio (def. 0)")
    s.add_argument("-e", "--end", type=float, help="segundo de fin (def. hasta el final)")
    _common(s)
    s.set_defaults(func=cmd_cut)

    s = sub.add_parser("join", help="une varios videos en orden")
    s.add_argument("inputs", nargs="+")
    s.add_argument("--crossfade", type=float, default=0.0, help="segundos de transición (def. 0 = corte directo)")
    s.add_argument("--transition", default="fade", help="fade, dissolve, wipeleft, slideleft... (def. fade)")
    _common(s)
    s.set_defaults(func=cmd_join)

    s = sub.add_parser("project", help="renderiza un proyecto guardado en .json")
    s.add_argument("file")
    s.add_argument("-o", "--output", required=True)
    s.set_defaults(func=cmd_project)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except EditorError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
