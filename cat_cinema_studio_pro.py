"""
Cat Cinema Studio Pro — editor de video profesional, libre y gratuito.
Creado por César Neftalí Ureña · Software libre (GNU GPL v3 o posterior, ver LICENSE) · Sello: Kimera Studios

Para abrirlo: python cat_cinema_studio_pro.py

Requisitos:
    pip install PySide6
    FFmpeg instalado (winget install ffmpeg)
"""
import sys


def main() -> int:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print("Falta PySide6. Instálalo con:  pip install PySide6")
        return 1
    from editor.app import run
    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
