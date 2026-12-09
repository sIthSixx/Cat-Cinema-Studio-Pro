"""Autoprueba del programa ya compilado (CAT_CINEMA_SELFTEST=1).

La usa la compilación de GitHub Actions para comprobar que el .exe de verdad funciona antes de publicarlo:
arranca la ventana, crea barras con tono con el FFmpeg incluido, las pone en la secuencia, aplica un efecto,
exporta 2 segundos, revisa el archivo y prueba Cat AI (recorte, voz y caras). Escribe «SELFTEST OK» o «SELFTEST FALLO: …» en el registro y, si
existe la variable CAT_CINEMA_SELFTEST_LOG, también en ese archivo. Sale con código 0 si todo fue bien.
"""
from __future__ import annotations

import logging
import os
import traceback
from typing import List


def run_checks(window, data_dir: str) -> List[str]:
    """Hace la prueba completa y devuelve la lista de pasos superados (lanza una excepción en el primero que falla)."""
    from pyedit import effects, probe, render_project
    from pyedit.testmedia import make_bars_and_tone

    done: List[str] = []
    usable = [d for _, ds in effects.categories("video") for d in ds if effects.usable(d)]
    if not usable:
        raise RuntimeError("no hay efectos de video disponibles (¿FFmpeg incompleto?)")
    done.append(f"{len(usable)} efectos de video")

    clip = make_bars_and_tone(os.path.join(data_dir, "barras.mp4"), seconds=2.0, width=640, height=360)
    done.append("barras y tono creados")
    window.import_paths([clip])
    ids = window._place(clip, 0.0)
    if not ids:
        raise RuntimeError("no se pudo poner el clip en la secuencia")
    c = window.controller
    c.select(ids[:1])
    if not c.apply_effect_to_selection("black_white"):
        raise RuntimeError("no se pudo aplicar el efecto Blanco y negro")
    done.append("clip en la secuencia con efecto")

    out = os.path.join(data_dir, "export.mp4")
    render_project(c.project, out)
    info = probe(out)
    if not info.has_video or info.duration < 1.5:
        raise RuntimeError(f"la exportación salió mal (duración {info.duration:.2f} s)")
    done.append(f"exportación de {info.duration:.1f} s")
    done.append(_check_catai())
    done.append(_check_voice())
    done.append(_check_face())
    done.append(_check_enhance())
    return done


def _check_enhance() -> str:
    """La IA de la Mejora de video va dentro del programa: cada red de reescalado carga y reescala un fotograma
    pequeño en la CPU (existe en cualquier equipo) y el resultado se parece al original."""
    import numpy as np
    from pyedit.enhance import models
    frame = np.full((40, 56, 3), 120, np.uint8)
    frame[10:30, 14:42] = (60, 170, 230)
    for key, spec in models.MODEL_SPECS.items():
        if models.local_model_path(spec["file"]) is None:
            raise RuntimeError(f"Mejora de video: falta el modelo {spec['file']} (carpeta enhance de Cat AI)")
        net = models.ModelManager(device="cpu")
        try:
            net.use(key)
            out = net.enhance(frame, 56 * key[1], 40 * key[1])
        finally:
            del net
        diff = float(np.abs(out.reshape(-1, 3).mean(0) - frame.reshape(-1, 3).mean(0)).max())
        if out.shape != (40 * key[1], 56 * key[1], 3) or diff > 25:
            raise RuntimeError(f"Mejora de video: {spec['file']} reescaló mal ({out.shape}, {diff:.1f})")
    return f"Cat AI mejora video ({len(models.MODEL_SPECS)} redes)"


def _check_face() -> str:
    """El reencuadre automático encuentra su detector de caras y lo puede usar."""
    import numpy as np
    from pyedit import reframe
    if not reframe.available():
        raise RuntimeError("Cat AI: no encuentra el detector de caras (carpeta face)")
    det = reframe._detector(320, 180)
    if det is None:
        raise RuntimeError("Cat AI: el detector de caras no carga")
    det.detect(np.full((180, 320, 3), 90, np.uint8))
    return "Cat AI ve caras (reencuadre)"


def _check_voice() -> str:
    """La red de voz de Cat AI carga y escucha: con un tono puro (sin voz) no debe inventarse subtítulos."""
    import numpy as np
    from pyedit import transcribe
    if not transcribe.installed():
        raise RuntimeError("Cat AI: no encuentra la red de voz (carpeta voice)")
    t = np.arange(transcribe.SR * 3) / transcribe.SR
    tone = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    try:
        net = transcribe.listener("cpu")
        lang = net.detect_language(net.encode(tone))
        result = transcribe.transcribe_audio(tone, "es", device="cpu", lyrics=False)
    finally:
        transcribe.release()
    if result.segments:
        raise RuntimeError(f"Cat AI: la red de voz escribió algo sobre un tono ({result.segments[0].text!r})")
    return f"Cat AI escucha (idioma probado: {lang})"


def _check_catai() -> str:
    """Cat AI va dentro del programa: tiene que encontrar sus modelos y recortar un fotograma de verdad (en la CPU,
    que existe en cualquier equipo; la GPU se elige sola al usarlo)."""
    import numpy as np
    from pyedit import catai
    if catai.ort is None:
        raise RuntimeError("Cat AI: falta onnxruntime en la compilación")
    if not catai.installed():
        raise RuntimeError(f"Cat AI: no encuentra los modelos (busca en {catai.model_dir()})")
    frame = np.full((180, 320, 3), 30, np.uint8)
    frame[50:130, 120:200] = (40, 200, 240)                  # un cuadrado claro sobre fondo oscuro
    net = catai.Segmenter("cpu")
    try:
        point = np.array([[160 * net.SIZE / 320, 90 * net.SIZE / 180]], np.float32)
        logits = net.prompt(net.new_track(1), 0, net.encode(frame), point, np.array([1], np.int32))
        mask = catai._to_mask(logits, 320, 180)
    finally:
        del net
    inside, outside = mask[90, 160], mask[10, 10]
    if not (inside > 127 and outside < 128):
        raise RuntimeError(f"Cat AI: el recorte de prueba salió mal ({inside}, {outside})")
    return "Cat AI recorta (" + ", ".join(catai.ort.get_available_providers()) + ")"


def _report(text: str) -> None:
    logging.info(text)
    path = os.environ.get("CAT_CINEMA_SELFTEST_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def schedule(app, window, data_dir: str) -> None:
    """Lanza la prueba cuando la ventana ya está a la vista y cierra el programa con el resultado."""
    from PySide6.QtCore import QTimer

    def go() -> None:
        code = 0
        try:
            steps = run_checks(window, data_dir)
            _report("SELFTEST OK: " + "; ".join(steps))
        except Exception as exc:                                  # noqa: BLE001 - todo fallo cuenta
            code = 1
            _report(f"SELFTEST FALLO: {exc}\n{traceback.format_exc()}")
        window.controller.dirty = False          # sin la pregunta «¿Guardar cambios?», que nadie contestaría
        window.close()
        app.exit(code)

    QTimer.singleShot(1500, go)
