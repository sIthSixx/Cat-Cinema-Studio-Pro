"""Descarga los modelos de Cat AI para incluirlos en la compilación (o para probar en local).

Uso:  python packaging/fetch_catai.py <carpeta destino>
      (la compilación usa «dist/Cat Cinema Studio Pro/catai»; para probar en local, «catai» en la raíz)

Los archivos van fijos a una revisión concreta y se comprueba su SHA-256: si cambian, la compilación falla en lugar
de meter en el instalador algo que no se ha probado. Subir de revisión es una decisión: hay que volver a probar.
Junto a los modelos se copian sus licencias y un archivo de créditos.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import urllib.request

HF = "https://huggingface.co/{repo}/resolve/{rev}/{path}"
GH = "https://raw.githubusercontent.com/{repo}/{rev}/{path}"

SEG_REPO, SEG_REV = "square-zero-labs/sam2.1-tiny-video-onnx", "3b2984dd865f6e9d2cc6aed0be6a5a5c2eb352ce"
VOICE_REPO, VOICE_REV = "onnx-community/whisper-large-v3-turbo", "360ebcde2559d60bb474678be3c1de9ef347d01a"
VAD_REPO, VAD_REV = "snakers4/silero-vad", "446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4"
FACE_REPO, FACE_REV = "opencv/face_detection_yunet", "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310"

# carpeta/nombre local: (plantilla, repositorio, revisión, ruta en el repositorio, SHA-256)
FILES = {
    # Scratching Cat y seguimiento
    "segmenter/vision_encoder.onnx": (HF, SEG_REPO, SEG_REV, "onnx/vision_encoder.onnx",
                                      "aa7a8542942f042e235a993a1ab0ccf5f049918500577802a7f10ec1b39bb873"),
    "segmenter/mask_decoder.onnx": (HF, SEG_REPO, SEG_REV, "onnx/mask_decoder.onnx",
                                    "0461896de3db00936fe1643506f129d71cb6d5d2ae15754811756b7ea1b070c6"),
    "segmenter/memory_encoder.onnx": (HF, SEG_REPO, SEG_REV, "onnx/memory_encoder.onnx",
                                      "580d246c109de88838f600ba7c1c0d03d1fe267f7641b06f8c88c5f0dc5834cd"),
    "segmenter/memory_attention.onnx": (HF, SEG_REPO, SEG_REV, "onnx/memory_attention.onnx",
                                        "791e648ce8f5ef91ad00ba06e83066ff261ae5a645f0b042b4f46a89fd054baf"),
    "segmenter/pointer_tpos.onnx": (HF, SEG_REPO, SEG_REV, "onnx/pointer_tpos.onnx",
                                    "7e71df1d75dba09bc18dd4ae745c2a2cceebdd14d84eadea2fe65d0205f101fc"),
    "segmenter/constants.json": (HF, SEG_REPO, SEG_REV, "constants.json",
                                 "172edc70e892aab0aef6caedf97b8e4091fbf6c5d26dac5fd9ea69d093d927d3"),
    "segmenter/README.md": (HF, SEG_REPO, SEG_REV, "README.md",
                            "d651015806f2d9998d0fed4fecf843d5d1b8ebfb27ddc8a5780488166cf192b0"),
    # Subtítulos automáticos
    "voice/encoder.onnx": (HF, VOICE_REPO, VOICE_REV, "onnx/encoder_model_q4.onnx",
                           "7e64b20dd7b556cb7a2c1c65d9fbf31af985323c006f993d2a9dd10083547d78"),
    "voice/decoder.onnx": (HF, VOICE_REPO, VOICE_REV, "onnx/decoder_model_merged_q4.onnx",
                           "8b933ac24074a24a1635084d06a4ed37e387ef22d980f184a5fc27418e9ceeb8"),
    "voice/vocab.json": (HF, VOICE_REPO, VOICE_REV, "vocab.json",
                         "e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387"),
    "voice/added_tokens.json": (HF, VOICE_REPO, VOICE_REV, "added_tokens.json",
                                "3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0"),
    "voice/generation_config.json": (HF, VOICE_REPO, VOICE_REV, "generation_config.json",
                                     "16f95291d2f47c944d3c2b19390bba7965666555c1ea2a0bdc850d1fab45612f"),
    "voice/preprocessor_config.json": (HF, VOICE_REPO, VOICE_REV, "preprocessor_config.json",
                                       "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
    "voice/vad.onnx": (GH, VAD_REPO, VAD_REV, "src/silero_vad/data/silero_vad.onnx",
                       "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"),
    # Reencuadre automático (seguir a las personas)
    "face/yunet.onnx": (HF, FACE_REPO, FACE_REV, "face_detection_yunet_2023mar.onnx",
                        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
}
HERE = os.path.dirname(os.path.abspath(__file__))
LICENSES = ("LICENSE-Apache-2.0.txt", "LICENSE-Whisper-MIT.txt", "LICENSE-SileroVAD-MIT.txt", "LICENSE-YuNet-MIT.txt",
            "LICENSE-RealESRGAN-BSD-3.txt")
CREDITS_TXT = f"""Cat AI · modelos de terceros

Cat AI, la IA local de Cat Cinema Studio Pro, usa estos modelos abiertos. Se incluyen sin modificar.

- Segment Anything 2.1 (Hiera-Tiny), Meta AI. Exportación ONNX de video por square-zero-labs.
  https://huggingface.co/{SEG_REPO} (revisión {SEG_REV})
  Licencia: Apache License 2.0 (LICENSE-Apache-2.0.txt). Carpeta: segmenter.

- Whisper large-v3-turbo, OpenAI. Exportación ONNX (4 bits) por onnx-community.
  https://github.com/openai/whisper · https://huggingface.co/{VOICE_REPO} (revisión {VOICE_REV})
  Licencia: MIT (LICENSE-Whisper-MIT.txt). Carpeta: voice (encoder, decoder y tablas de texto).

- Silero VAD, Silero Team.
  https://github.com/{VAD_REPO} (revisión {VAD_REV})
  Licencia: MIT (LICENSE-SileroVAD-MIT.txt). Carpeta: voice (vad.onnx).

- YuNet (detección de caras), Shiqi Yu. Publicado en OpenCV Zoo.
  https://huggingface.co/{FACE_REPO} (revisión {FACE_REV})
  Licencia: MIT (LICENSE-YuNet-MIT.txt). Carpeta: face (yunet.onnx).

- Real-ESRGAN, Xintao Wang et al. Pesos publicados (x4plus, x2plus, anime 6B, general v3 y animevideo v3),
  pasados a formato ONNX al compilar con packaging/convert_enhance.py: los pesos no cambian.
  https://github.com/xinntao/Real-ESRGAN
  Licencia: BSD 3-Clause (LICENSE-RealESRGAN-BSD-3.txt). Carpeta: enhance.
"""


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(dest: str) -> None:
    for name, (template, repo, rev, remote, digest) in FILES.items():
        path = os.path.join(dest, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path) and sha256(path) == digest:
            print(f"{name}: ya estaba")
            continue
        url = template.format(repo=repo, rev=rev, path=remote)
        tmp = path + ".part"
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as fh:
                    shutil.copyfileobj(r, fh, 1 << 20)
                break
            except OSError as exc:
                if attempt == 2:
                    raise
                print(f"{name}: reintento ({exc})")
        got = sha256(tmp)
        if got != digest:
            os.remove(tmp)
            raise SystemExit(f"{name}: SHA-256 distinto ({got}); no se incluye")
        os.replace(tmp, path)
        print(f"{name}: {os.path.getsize(path) / 1e6:.1f} MB")
    for lic in LICENSES:
        shutil.copy(os.path.join(HERE, "catai", lic), dest)
    with open(os.path.join(dest, "CREDITOS.txt"), "w", encoding="utf-8") as fh:
        fh.write(CREDITS_TXT)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    fetch(sys.argv[1])
