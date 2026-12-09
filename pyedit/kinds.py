"""
pyedit.kinds - los tipos de clip de la línea de tiempo y a qué familia pertenece cada uno (sin dependencias).

- "video", "image", "text", "audio": los de siempre (un archivo o un texto).
- "adjust" (capa de ajuste): no tiene imagen propia; sus efectos, su opacidad y su movimiento se aplican a todo lo que
  se ve DEBAJO de ella, solo en su tramo. No suena.
- "nest" (secuencia anidada, parte de video): un clip que contiene otra secuencia del proyecto (Project.sequences),
  compuesta en vivo, sin renderizar. Va en una pista de video.
- "nest_audio": la parte de audio de esa misma secuencia anidada (la mezcla de dentro). Va en una pista de audio,
  enlazada a su "nest".
"""
from __future__ import annotations

NEST, NEST_AUDIO, ADJUST = "nest", "nest_audio", "adjust"

# Se ven como una imagen: Transformar, efectos de video, opacidad, color y fundidos
PICTURE = ("video", "image", NEST, ADJUST)
# Suenan: volumen, efectos de audio y fundidos
SOUND = ("audio", NEST_AUDIO)
# Tienen velocidad propia (avanzan por su fuente)
TIMED = ("video", "audio", NEST, NEST_AUDIO)
# Clips con fuente de archivo
FILE_BASED = ("video", "audio", "image")
NESTED = (NEST, NEST_AUDIO)


def is_picture(kind: str) -> bool:
    return kind in PICTURE


def is_sound(kind: str) -> bool:
    return kind in SOUND
