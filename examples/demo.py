"""
Demo: genera clips de prueba con FFmpeg (sin necesitar tus videos) y arma un
video con recortes, crossfade, fades, velocidad, textos y musica de fondo.

    python examples/demo.py
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import Clip, Timeline  # noqa: E402

OUT = Path(__file__).resolve().parent / "demo_out"
OUT.mkdir(exist_ok=True)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def make_samples():
    # Clip 1: 1280x720 @30, con audio (tono 440 Hz)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
           "-f", "lavfi", "-i", "sine=frequency=440",
           "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(OUT / "clip1.mp4"))
    # Clip 2: 1280x720 @30, con audio (tono 660 Hz)
    ffmpeg("-f", "lavfi", "-i", "smptebars=size=1280x720:rate=30",
           "-f", "lavfi", "-i", "sine=frequency=660",
           "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(OUT / "clip2.mp4"))
    # Clip 3: otra resolucion y fps, SIN audio (para probar que todo encaja)
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=640x480:rate=25",
           "-t", "5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(OUT / "clip3.mp4"))
    # Musica corta (se repite sola con loop=True)
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220", "-t", "4", str(OUT / "musica.mp3"))


def progress(frac):
    print(f"\rRenderizando... {frac * 100:5.1f}%", end="", flush=True)


def main():
    make_samples()

    tl = Timeline(width=1280, height=720, fps=30, crossfade=0.5)
    tl.add(OUT / "clip1.mp4", start=0.5, end=5.0, fade_in=0.5)
    tl.add(OUT / "clip2.mp4", end=4.0, volume=0.6)
    tl.add(OUT / "clip3.mp4", speed=1.5, fade_out=0.5)

    tl.add_text("PyEdit", start=0.5, end=3.0, position="center", size=80)
    tl.add_text("Segundo clip: recorte + volumen", start=4.2, end=7.0, position="bottom")

    tl.set_music(OUT / "musica.mp3", volume=0.15)

    tl.save(OUT / "demo_project.json")   # el proyecto se puede guardar y volver a renderizar
    out = tl.render(OUT / "resultado.mp4", on_progress=progress)
    print(f"\nListo: {out}")


if __name__ == "__main__":
    main()
