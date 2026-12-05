"""pyedit - motor de edición de video sobre FFmpeg (sin interfaz gráfica)."""
from .core import Clip, EditorError, MediaInfo, Music, Text, Timeline, probe
from .project import (Project, RenderCancelled, TClip, Track,
                      build_render_command, render_project)

__version__ = "0.2.0"
__all__ = [
    "Clip", "EditorError", "MediaInfo", "Music", "Text", "Timeline", "probe",
    "Project", "RenderCancelled", "TClip", "Track", "build_render_command", "render_project",
]
