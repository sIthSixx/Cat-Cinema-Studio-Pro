"""
Cat Cinema Studio Pro — editor de video estilo Premiere Pro.
Creado por César Neftalí Ureña · Todos los derechos reservados · Sello: Vibe Code Lab

Para abrirlo: ejecuta ESTE archivo (clic derecho > Run 'cat_cinema_studio_pro' en PyCharm).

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
