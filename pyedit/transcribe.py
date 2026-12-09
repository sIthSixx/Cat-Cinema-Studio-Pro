"""
pyedit.transcribe - subtítulos automáticos con Cat AI (SIN Qt, sin internet).

Escucha el audio de un archivo y devuelve lo que se dice con sus tiempos, todo en el equipo:

  1. FFmpeg saca el audio a 16 kHz mono.
  2. Un detector de voz marca dónde se habla. Los silencios y la música sola no se transcriben: así el modelo no se
     inventa frases donde no hay voz.
  3. Los tramos con voz se agrupan en bloques de hasta 30 s y la red de voz los pasa a texto con puntuación, con la
     marca de tiempo de cada frase.
  4. `pyedit.subtitler` corta ese texto en subtítulos legibles.

Adaptativo como el resto de Cat AI: GPU (DirectML, cualquier marca) si la hay, y si no, la mitad de los núcleos
del procesador. Los modelos van en la carpeta de Cat AI (`catai.model_dir()`), subcarpeta «voice».
Créditos de los modelos: ver `CREDITS`.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .core import NO_WINDOW, EditorError, _bin
from . import catai

log = logging.getLogger(__name__)

try:
    import numpy as np
except Exception:                                      # noqa: BLE001
    np = None                                          # type: ignore[assignment]

VOICE = "voice"
VOICE_FILES = ("encoder.onnx", "decoder.onnx", "vad.onnx", "vocab.json", "added_tokens.json",
               "generation_config.json", "preprocessor_config.json")
CREDITS = (
    ("Whisper large-v3-turbo, OpenAI — exportación ONNX (4 bits) por onnx-community", "MIT License",
     "https://github.com/openai/whisper"),
    ("Silero VAD, Silero Team", "MIT License", "https://github.com/snakers4/silero-vad"),
)

SR = 16000
CHUNK = 30.0                                           # lo que la red escucha de una vez
N_FFT, HOP = 400, 160
MAX_TOKENS = 220
Progress = Callable[[float, str], bool]                # (0..1, texto) -> False para cancelar

_lock = threading.Lock()


# --------------------------------------------------------------------------
# Modelos
# --------------------------------------------------------------------------

def voice_dir() -> str:
    return os.path.join(catai.model_dir(), VOICE)


def _complete(folder: str) -> bool:
    return all(os.path.isfile(os.path.join(folder, VOICE, f)) for f in VOICE_FILES)


def installed() -> bool:
    return any(_complete(c) for c in catai._candidates())


def available() -> bool:
    return catai.ort is not None and np is not None and installed()


def _folder() -> str:
    return next(os.path.join(c, VOICE) for c in catai._candidates() if _complete(c))


def _config() -> dict:
    with open(os.path.join(_folder(), "generation_config.json"), encoding="utf-8") as fh:
        return json.load(fh)


def languages() -> Dict[str, int]:
    """Código de idioma («es», «en», …) -> token."""
    return {k.strip("<|>"): int(v) for k, v in _config()["lang_to_id"].items()}


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------

def load_audio(path: str, start: float = 0.0, duration: Optional[float] = None) -> "np.ndarray":
    """Audio del archivo a 16 kHz mono en float32 (-1..1)."""
    from .core import probe
    try:
        has_audio = probe(path).has_audio
    except Exception:                                   # noqa: BLE001 - que lo diga FFmpeg abajo
        has_audio = True
    if not has_audio:
        raise EditorError("Este clip no tiene audio: no hay nada que transcribir.")
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration is not None:
        cmd += ["-t", f"{max(0.0, duration):.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    res = subprocess.run(cmd, capture_output=True, **NO_WINDOW)
    if res.returncode != 0:
        msg = res.stderr.decode("utf-8", "replace").strip().splitlines()
        raise EditorError("No pude leer el audio: " + (msg[-1] if msg else "FFmpeg falló"))
    return np.frombuffer(res.stdout, np.float32).copy()


def project_audio(project, in_out: Optional[Tuple[float, float]] = None) -> "np.ndarray":
    """La mezcla de audio de la secuencia (o de un tramo), tal como se exportaría, a 16 kHz mono."""
    import tempfile
    from .project import build_render_command
    with tempfile.TemporaryDirectory(prefix="catvoz_") as work:
        cmd, _ = build_render_command(project, os.path.join(work, "x.wav"), work, in_out=in_out, stream="audio")
        k = len(cmd) - 1 - cmd[::-1].index("-f")
        cmd[k:k + 6] = ["-f", "f32le", "-ar", str(SR), "-ac", "1"]
        res = subprocess.run(cmd, cwd=work, capture_output=True, **NO_WINDOW)
    if res.returncode != 0:
        msg = res.stderr.decode("utf-8", "replace").strip().splitlines()
        raise EditorError("No pude mezclar el audio de la secuencia: " + (msg[-1] if msg else "FFmpeg falló"))
    return np.frombuffer(res.stdout, np.float32).copy()


def _mel_filters(n_mels: int) -> "np.ndarray":
    """Banco de filtros mel (escala y normalización «slaney», las del modelo): [n_mels, 201]."""
    def hz_to_mel(f):
        f = np.asarray(f, np.float64)
        lin = f / (200.0 / 3)
        return np.where(f >= 1000.0, 15.0 + np.log(np.maximum(f, 1e-9) / 1000.0) / (np.log(6.4) / 27.0), lin)

    def mel_to_hz(m):
        m = np.asarray(m, np.float64)
        return np.where(m >= 15.0, 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)), m * (200.0 / 3))

    freqs = np.linspace(0, SR / 2, N_FFT // 2 + 1)
    pts = mel_to_hz(np.linspace(hz_to_mel(0.0), hz_to_mel(SR / 2), n_mels + 2))
    fdiff = np.diff(pts)
    ramps = pts[:, None] - freqs[None, :]
    lower = -ramps[:-2] / fdiff[:-1, None]
    upper = ramps[2:] / fdiff[1:, None]
    weights = np.maximum(0, np.minimum(lower, upper))
    weights *= (2.0 / (pts[2:n_mels + 2] - pts[:n_mels]))[:, None]
    return weights.astype(np.float32)


_MEL: Dict[int, "np.ndarray"] = {}


def log_mel(audio: "np.ndarray", n_mels: int = 80) -> "np.ndarray":
    """30 s de audio (se rellena con silencio) -> espectrograma log-mel normalizado [1, n_mels, 3000]."""
    if n_mels not in _MEL:
        _MEL[n_mels] = _mel_filters(n_mels)
    n = int(CHUNK * SR)
    x = np.zeros(n, np.float32)
    x[:min(n, len(audio))] = audio[:n]
    x = np.pad(x, N_FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, N_FFT)[::HOP]
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
    spec = spec[:-1].T                                                   # [201, 3000]
    mel = np.log10(np.maximum(_MEL[n_mels] @ spec, 1e-10))
    mel = np.maximum(mel, mel.max() - 8.0)
    return ((mel + 4.0) / 4.0).astype(np.float32)[None]


# --------------------------------------------------------------------------
# Detector de voz
# --------------------------------------------------------------------------

def speech_regions(audio: "np.ndarray", vad, threshold: float = 0.5, min_speech: float = 0.25,
                   min_silence: float = 0.35, pad: float = 0.15) -> List[Tuple[float, float]]:
    """Tramos con voz [(inicio_s, fin_s)]. Un hueco más corto que `min_silence` no corta la frase."""
    win, ctx = 512, 64
    state = np.zeros((2, 1, 128), np.float32)
    context = np.zeros(ctx, np.float32)
    sr = np.array(SR, np.int64)
    probs = []
    for i in range(0, len(audio), win):
        chunk = audio[i:i + win]
        if len(chunk) < win:
            chunk = np.pad(chunk, (0, win - len(chunk)))
        x = np.concatenate([context, chunk])[None].astype(np.float32)
        out, state = vad.run(None, {"input": x, "state": state, "sr": sr})
        context = chunk[-ctx:]
        probs.append(float(out.reshape(-1)[0]))
    step = win / SR
    regions: List[List[float]] = []
    on, start, quiet = False, 0.0, 0.0
    for k, p in enumerate(probs):
        t = k * step
        if p >= threshold:
            if not on:
                on, start = True, t
            quiet = 0.0
        elif on and p < threshold - 0.15:
            quiet += step
            if quiet >= min_silence:
                regions.append([start, t - quiet + step])
                on, quiet = False, 0.0
    if on:
        regions.append([start, len(probs) * step])
    total = len(audio) / SR
    out = []
    for a, b in regions:
        if b - a < min_speech:
            continue
        a, b = max(0.0, a - pad), min(total, b + pad)
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def chunks_for(regions: Sequence[Tuple[float, float]], limit: float = CHUNK - 1.0) -> List[Tuple[float, float]]:
    """Agrupa los tramos con voz en bloques de hasta `limit` segundos. Un tramo más largo queda entero: se escucha
    por partes y cada parte empieza donde terminó la última frase completa (ver `transcribe`)."""
    out: List[Tuple[float, float]] = []
    for a, b in regions:
        if out and b - out[-1][0] <= limit and a - out[-1][1] < 2.0:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


# --------------------------------------------------------------------------
# Texto
# --------------------------------------------------------------------------

def _byte_decoder() -> Dict[str, int]:
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {chr(c): b for b, c in zip(bs, cs)}


class Tokenizer:
    def __init__(self, folder: str):
        with open(os.path.join(folder, "vocab.json"), encoding="utf-8") as fh:
            vocab = json.load(fh)
        with open(os.path.join(folder, "added_tokens.json"), encoding="utf-8") as fh:
            vocab.update(json.load(fh))
        self.text = {i: t for t, i in vocab.items()}
        self.ids = vocab
        self.bytes = _byte_decoder()
        self.eot = vocab["<|endoftext|>"]

    def decode(self, ids: Sequence[int]) -> str:
        s = "".join(self.text.get(int(i), "") for i in ids if int(i) < self.eot)
        return bytes(self.bytes.get(c, 32) for c in s).decode("utf-8", "replace")


# --------------------------------------------------------------------------
# Red de voz
# --------------------------------------------------------------------------

@dataclass
class Segment:
    start: float
    end: float
    text: str
    logprob: float = 0.0


@dataclass
class Transcript:
    language: str
    segments: List[Segment] = field(default_factory=list)
    speech: List[Tuple[float, float]] = field(default_factory=list)     # tramos con voz (para afinar cortes)
    device: str = "cpu"
    lyrics: bool = False


class Listener:
    """Las redes de voz cargadas (una sola copia por programa: ver `listener`)."""

    def __init__(self, device: str = "auto"):
        if not available():
            raise EditorError("Faltan los modelos de voz de Cat AI.")
        folder = _folder()
        self.device = catai.pick_device(device)
        load = lambda name, dev: catai._session(os.path.join(folder, name), dev)   # noqa: E731
        try:
            self.enc = load("encoder.onnx", self.device)
        except Exception:                                                     # noqa: BLE001
            if self.device == "cpu":
                raise
            log.warning("Cat AI: la GPU no pudo cargar la red de voz; se usa el procesador", exc_info=True)
            self.device = "cpu"
            self.enc = load("encoder.onnx", "cpu")
        self.dec = load("decoder.onnx", "cpu")        # el decodificador cuantizado va más rápido en el procesador
        self.vad = load("vad.onnx", "cpu")
        self.tok = Tokenizer(folder)
        cfg = _config()
        with open(os.path.join(folder, "preprocessor_config.json"), encoding="utf-8") as fh:
            self.n_mels = int(json.load(fh).get("feature_size", 80))
        ids = self.tok.ids                                   # los números cambian entre tamaños de modelo
        self.eot, self.sot = ids["<|endoftext|>"], ids["<|startoftranscript|>"]
        self.translate_id, self.transcribe_id = ids["<|translate|>"], ids["<|transcribe|>"]
        self.no_ts, self.ts0 = ids["<|notimestamps|>"], ids["<|0.00|>"]
        specials = {self.sot, self.translate_id, self.transcribe_id}
        specials |= {ids[k] for k in ("<|startoflm|>", "<|startofprev|>", "<|nospeech|>", "<|nocaptions|>") if k in ids}
        self.langs = {k.strip("<|>"): int(v) for k, v in cfg["lang_to_id"].items()}
        self.suppress = np.array(sorted(set(cfg["suppress_tokens"]) | specials), np.int64)
        self.begin_suppress = np.array(cfg.get("begin_suppress_tokens", [220, self.eot]), np.int64)
        shape = next(i.shape for i in self.dec.get_inputs() if i.name.startswith("past_key_values"))
        self.heads, self.head_dim = int(shape[1]), int(shape[3])
        self.past_names = [i.name for i in self.dec.get_inputs() if i.name.startswith("past_key_values")]
        self.layers = len(self.past_names) // 4

    def encode(self, audio: "np.ndarray") -> "np.ndarray":
        return self.enc.run(None, {"input_features": log_mel(audio, self.n_mels)})[0]

    def _step(self, ids: List[int], hidden, past: Optional[Dict[str, "np.ndarray"]]):
        feed = {"input_ids": np.array([ids], np.int64), "encoder_hidden_states": hidden,
                "use_cache_branch": np.array([past is not None])}
        if past is None:
            empty = np.zeros((1, self.heads, 0, self.head_dim), np.float32)
            for n in self.past_names:
                feed[n] = empty
        else:
            feed.update(past)
        outs = self.dec.run(None, feed)
        names = [o.name for o in self.dec.get_outputs()]
        res = dict(zip(names, outs))
        new = {}
        for n in self.past_names:
            p = "present" + n[len("past_key_values"):]
            if ".encoder." in n and past is not None:
                new[n] = past[n]                       # la parte del audio no cambia al avanzar
            else:
                new[n] = res[p]
        return res["logits"][0, -1].astype(np.float64), new

    def detect_language(self, hidden) -> str:
        logits, _ = self._step([self.sot], hidden, None)
        codes = list(self.langs)
        ids = np.array([self.langs[c] for c in codes])
        return codes[int(np.argmax(logits[ids]))]

    def decode(self, hidden, language: str, task: str = "transcribe", length: float = CHUNK,
               temperature: float = 0.0, rng=None) -> Tuple[List[Tuple[float, float, List[int], bool]], float]:
        """Texto con marcas de tiempo de un bloque. Devuelve ([(inicio, fin, tokens)], logprob medio)."""
        prompt = [self.sot, self.langs[language], self.translate_id if task == "translate" else self.transcribe_id]
        TS0, EOT = self.ts0, self.eot
        logits, past = self._step(prompt, hidden, None)
        tokens: List[int] = []
        total = 0.0
        max_ts = TS0 + int(round(min(length, CHUNK) / 0.02))
        for _ in range(MAX_TOKENS):
            logits[self.suppress] = -np.inf
            logits[self.no_ts] = -np.inf
            if not tokens:
                logits[self.begin_suppress] = -np.inf
                logits[:TS0] = -np.inf                                     # empieza con una marca de tiempo
                logits[TS0 + 51:] = -np.inf                                # y no más tarde de 1 s
            else:
                last_ts = tokens[-1] >= TS0
                prev_ts = len(tokens) < 2 or tokens[-2] >= TS0
                if last_ts:
                    if prev_ts:
                        logits[TS0:] = -np.inf                             # tras un par de marcas, texto
                    else:
                        logits[:EOT] = -np.inf                             # cierra la frase: marca o fin
                stamps = [t for t in tokens if t >= TS0]
                if stamps:
                    floor = stamps[-1] if (last_ts and not prev_ts) else stamps[-1] + 1
                    logits[TS0:floor] = -np.inf                            # el tiempo no retrocede
            logits[max_ts + 1:] = -np.inf
            m = np.max(logits)
            logp = logits - (m + np.log(np.sum(np.exp(logits - m))))
            ts_mass = np.logaddexp.reduce(logp[TS0:])
            if ts_mass > np.max(logp[:TS0]):
                logp[:TS0] = -np.inf
            if temperature > 0:
                q = np.exp((logp - np.max(logp)) / temperature)
                nxt = int((rng or np.random.default_rng(0)).choice(len(q), p=q / q.sum()))
            else:
                nxt = int(np.argmax(logp))
            total += float(logp[nxt])
            if nxt == EOT:
                break
            tokens.append(nxt)
            if _looping(tokens, TS0):
                break
            logits, past = self._step([nxt], hidden, past)
        return _segments(tokens, length, TS0), total / max(1, len(tokens))


def _looping(tokens: List[int], ts0: int, n: int = 6, times: int = 3) -> bool:
    """La red se repite (la misma frase una y otra vez): se corta."""
    text = [t for t in tokens if t < ts0]
    if len(text) < n * times:
        return False
    tail = text[-n:]
    return all(text[-n * (k + 1):len(text) - n * k] == tail for k in range(times))


def _segments(tokens: List[int], length: float, ts0: int) -> List[Tuple[float, float, List[int], bool]]:
    """Frases con sus marcas: (inicio, fin, tokens, cerrada). La última queda abierta si el audio se cortó."""
    out = []
    start: Optional[float] = None
    words: List[int] = []
    for t in tokens:
        if t >= ts0:
            stamp = (t - ts0) * 0.02
            if start is None:
                start = stamp
            elif words:
                out.append((start, stamp, words, True))
                words, start = [], None
            else:
                start = stamp
        else:
            words.append(t)
    if words:
        out.append((start if start is not None else 0.0, length, words, False))
    return out


def _listen(net: "Listener", hidden, language: str, task: str, length: float):
    """Escucha un bloque. Si el texto sale repetitivo o con poca confianza (la red «se inventa» cuando no entiende),
    vuelve a escucharlo con algo de variación y se queda con el mejor intento (la receta del modelo original)."""
    rng = np.random.default_rng(1234)
    best = None
    for temp in (0.0, 0.2, 0.4, 0.6, 0.8):
        segs, logprob = net.decode(hidden, language, task, length, temperature=temp, rng=rng)
        text = " ".join(net.tok.decode(x[2]) for x in segs)
        ratio = _compression(text) if text.strip() else 1.0
        good = ratio <= 2.4 and logprob >= -1.0
        score = (ratio <= 2.4, logprob)
        if best is None or score > best[0]:
            best = (score, segs, logprob)
        if good:
            break
    return best[1], best[2]


# Frases que la red escribe sola cuando hay silencio o música al final (aprendidas de subtítulos de internet)
_PHANTOMS = {"gracias", "gracias por ver", "gracias por ver el video", "muchas gracias", "suscríbete",
             "subtítulos realizados por la comunidad de amara.org", "subtítulos por la comunidad de amara.org",
             "thank you", "thanks for watching", "thank you for watching", "thank you so much for watching",
             "please subscribe", "you", "bye", "adiós", "music", "música", "musica", "instrumental",
             "música de fondo", "applause", "aplausos"}


def _overlap(seg: "Segment", speech: Sequence[Tuple[float, float]]) -> float:
    return sum(max(0.0, min(seg.end, b) - max(seg.start, a)) for a, b in speech)


def _phantom(seg: "Segment", speech: Optional[Sequence[Tuple[float, float]]]) -> bool:
    """Texto que no viene de voz real: una frase típica de relleno, algo que cae fuera de toda voz o, en una
    canción, dos palabras para medio minuto de música (eso no es letra)."""
    dur = max(0.01, seg.end - seg.start)
    plain = seg.text.lower().strip(" .,!¡?¿…[]()♪")
    if speech is None:                                 # canción: no hay detector de voz que mirar
        return plain in _PHANTOMS or (dur > 6.0 and len(plain.split()) / dur < 0.3)
    heard = _overlap(seg, speech) / dur
    if plain in _PHANTOMS and (dur < 1.5 or heard < 0.5):
        return True
    return heard < 0.1


def _drop_repeats(segments: List["Segment"], times: int = 3) -> List["Segment"]:
    """Una misma frase corta seguida muchas veces es un error de la red, no lo que se dijo: queda una."""
    out: List[Segment] = []
    run = 0
    for seg in segments:
        same = out and seg.text.lower().strip(" .,!?¡¿") == out[-1].text.lower().strip(" .,!?¡¿")
        run = run + 1 if same else 0
        if same and run >= times - 1:
            out[-1] = Segment(out[-1].start, out[-1].start + min(2.0, out[-1].end - out[-1].start),
                              out[-1].text, out[-1].logprob)
            continue
        out.append(seg)
    return out


def _compression(text: str) -> float:
    raw = text.encode("utf-8")
    return len(raw) / max(1, len(zlib.compress(raw)))


_listener: Optional[Listener] = None


def listener(device: str = "auto") -> Listener:
    global _listener
    with _lock:
        if _listener is None or (device == "cpu" and _listener.device != "cpu"):
            _listener = Listener(device)
        return _listener


def release() -> None:
    global _listener
    with _lock, catai.GPU_LOCK:                        # se suelta cuando nadie la está usando en la GPU
        _listener = None


def transcribe(path: str, language: str = "auto", task: str = "transcribe", start: float = 0.0,
               duration: Optional[float] = None, progress: Optional[Progress] = None,
               device: str = "auto", lyrics: Optional[bool] = None) -> Transcript:
    """Lo que se dice en el archivo (o en el tramo start..start+duration). Tiempos relativos a `start`.

    `lyrics`: True para canciones (se escucha todo, también el canto sobre la música); None lo decide solo: si casi
    no hay voz hablada pero sí sonido, se trata como canción."""
    if not available():
        raise EditorError("Los subtítulos automáticos de Cat AI no están instalados.")
    (progress or (lambda f, t: True))(0.0, "Leyendo el audio…")
    return transcribe_audio(load_audio(path, start, duration), language, task, progress, device, lyrics)


def transcribe_audio(audio: "np.ndarray", language: str = "auto", task: str = "transcribe",
                     progress: Optional[Progress] = None, device: str = "auto",
                     lyrics: Optional[bool] = None) -> Transcript:
    """Como `transcribe`, con el audio ya cargado (16 kHz mono)."""
    if not available():
        raise EditorError("Los subtítulos automáticos de Cat AI no están instalados.")
    say = progress or (lambda f, t: True)
    if len(audio) < SR // 4:
        raise EditorError("El clip no tiene audio (o es demasiado corto).")
    net = listener(device)
    say(0.03, "Buscando dónde se habla…")
    regions = speech_regions(audio, net.vad)
    total = len(audio) / SR
    spoken = sum(b - a for a, b in regions)
    loud = float(np.sqrt(np.mean(audio ** 2))) > 0.02
    if lyrics is None:
        lyrics = spoken < 0.15 * total and loud and total > 5.0
    result = Transcript(language=language, speech=list(regions), device=net.device, lyrics=bool(lyrics))
    if lyrics:
        regions = [(0.0, total)]                       # el detector es para voz hablada: en canciones se escucha todo
    if not regions:
        return result
    blocks = chunks_for(regions)
    if language == "auto" or language not in net.langs:
        a, _ = blocks[0]
        result.language = net.detect_language(net.encode(audio[int(a * SR):int((a + CHUNK) * SR)]))
    limit = CHUNK - 1.0
    speech_total = sum(b - a for a, b in blocks)
    heard = 0.0
    queue = list(blocks)
    while queue:
        a, b = queue.pop(0)
        cut = b - a > limit
        if cut:                                            # se escucha lo que cabe y el resto vuelve a la cola
            queue.insert(0, (a + limit, b))
            b = a + limit
        if not say(0.05 + 0.95 * min(1.0, heard / speech_total), "Escuchando…"):
            raise EditorError("Cancelado.")
        hidden = net.encode(audio[int(a * SR):int(b * SR)])
        segs, logprob = _listen(net, hidden, result.language, task, b - a)
        if result.lyrics and logprob < -1.2:
            segs = []                                      # tramo instrumental: la red no oye letra clara
        if cut:
            # la siguiente parte empieza donde terminó la última frase completa (o donde empezó la que quedó a
            # medias): así no se pierde lo que se dijo justo en el corte
            if segs and not segs[-1][3]:
                resume = segs[-1][0]
                segs = segs[:-1]
            else:
                resume = segs[-1][1] if segs else limit
            if resume < 5.0:
                resume = limit
            queue[0] = (a + resume, queue[0][1])
        heard = min(speech_total, heard + (queue[0][0] - a if cut and queue else b - a))
        for s0, s1, ids, _ in segs:
            text = " ".join(net.tok.decode(ids).split())
            if not text or _compression(text) > 2.4:
                continue                                   # vacío o una repetición sin sentido
            seg = Segment(a + s0, min(b, a + max(s1, s0 + 0.2)), text, logprob)
            if _phantom(seg, None if result.lyrics else result.speech):
                continue
            result.segments.append(seg)
    result.segments = _drop_repeats(result.segments)
    say(1.0, "Listo")
    return result
