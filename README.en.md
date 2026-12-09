# Cat Cinema Studio Pro

[Español](README.md) · **English**

**Professional video editing software, free and open source.** Same idea as Blender: a complete alternative that
anyone can download, use, study and share without paying anything.

Multitrack editing with **Source** and **Program** monitors, a **Project** panel, **Effect Controls** with keyframes,
colour correction with **Cat Color**, an audio mixer, **Cat AI** (local artificial intelligence for cut-outs, object tracking
and subtitles) and GPU export (NVIDIA, AMD or Intel). Written in Python + PySide6 on top of FFmpeg.

Made by **César Neftalí Ureña** · Label: **Kimera Studios** · License: [GNU GPL v3 or later](LICENSE).

The program's interface is in Spanish.

![Edit page](docs/capturas/edicion.png)

## Download (Windows)

The **Releases** page of this repository has two downloads. Both include FFmpeg: you don't need to install Python or anything else.

| Download | What it is |
|---|---|
| `Cat_Cinema_Studio_Pro_v2.0_Instalador.exe` | The usual choice. Installs the program, adds shortcuts and opens `.ccsp` projects with a double click. Uninstalling keeps your projects and settings. |
| `Cat_Cinema_Studio_Pro_v2.0_Portable.zip` | No install: unzip it and open **Cat Cinema Studio Pro.exe**. Settings and cache go to the `datos` folder next to it, so it can live on a USB stick. |

If Windows SmartScreen warns you ("Windows protected your PC"), click **More info → Run anyway**: the program is not signed yet.

## What's new in 2.0

**Cat AI: local artificial intelligence.** It runs on your computer, without internet; the models come inside the installer.

* **Scratching Cat** (`G`): paint over a person or an object and it is cut out and followed through the whole clip, even when
  something passes in front of it. To cover the whole clip, analyze in both directions from the frame you painted; if the mask
  only covers part of it, the Herramientas card says so («Máscara parcial (17/127)») and outside that stretch the clip shows whole.
* **Object tracking:** titles and clips that follow an object (*Vincular al seguimiento*, link to track); tracks are saved with the project.
* **Automatic subtitles:** Cat AI listens to the audio and writes the subtitles; with **EasyCap** they get a pop animation.
* **Auto reframe:** when a video is turned vertical, the frame follows the people in it.
* **Cat Clipper:** finds the best moments of a livestream and edits them for you, vertical and horizontal.
* If another application is keeping the GPU busy, Cat AI carries on with the processor instead of waiting.

**Editing**

* **Vertical mode (9:16)** with the areas covered by the apps' buttons and every Edit tool, in its own workspace.
* **Nested sequences and adjustment layers:** nest part of the edit and work inside it; an adjustment layer applies colour,
  effects and motion to everything below it.
* **Text tool:** draw the box on the monitor and type straight away. Titles can be dragged on the Program monitor, use the
  system fonts and can be animated.
* **EasyCut:** automatic editing that orders the clips, removes silences and adds zooms and dissolves.
* **Speed / duration** in a full dialog (audio keeps its pitch) and a **right-click menu** with every clip action.
* **Timeline:** fade handles, opacity and volume keyframes with Ctrl+click, smooth curves between keyframes, a waveform that
  follows the volume, Alt+drag to duplicate and Alt+arrows to nudge.
* **Clip tools** with real controls: chroma key of any colour, stabiliser (locked or smooth) and auto-reframe pace.
* **Properties:** *Transform* always on top and volume in dB with keyframes.

**Your work, safe**

* **Automatic backups** (every 3 minutes; change it in Settings) and recovery on startup if the program closed badly.
* **Safe saving:** a power cut while saving does not break the project.
* **Relink media** that was moved or renamed.

**Export**

* **New formats:** WebM (VP9 or AV1, Opus sound), ProRes 422 HQ in MOV to keep editing, animated GIF and **audio only**
  (WAV, FLAC, MP3 and M4A).
* **Choose the bitrate:** constant quality, variable (VBR) or constant (CBR), with a suggested rate and the approximate file size.
* **Audio section:** 96 to 320 kbps, 48 or 44.1 kHz, stereo or mono, and 16 or 24 bits in WAV and ProRes.
* Reorganised window: the queue explains what it is for; on the right, the playhead frame, the range and a summary in rows.
* Exporting to `.cat` was removed: the edit is saved in the project (`.ccsp`). An old `.cat` file is an MKV inside:
  rename it to `.mkv` to open it.

**Performance**

* **Smooth viewer** at the sequence frame rate (24, 30, 60…).
* **Any GPU brand:** NVIDIA, AMD or Intel for exporting and for decoding heavy footage, with the processor as a fallback.
* **Automatic tuning to your computer** (light, medium or powerful) based on memory, cores and VRAM; it tells you when proxies are a good idea.
* Steadier **Source** and **Program** monitors: video no longer starts playing by itself on load, audio stays with the picture
  and there are no black frames.

**Look and window**

* **New look:** black with purple and red, rounded corners and card-like panels; the **Black Cat Cinema** theme is the default and the three backgrounds (Black Cat Cinema,
  Gris Profesional and OLED Absoluto) share the same identity.
* **Workspaces reorganised:** ten, each with its own purpose; they can be edited and saved, and panels can float in their own windows.
* **Automatic updates:** when a new version is out, a button appears next to Export; one click downloads it
  (checking its SHA-256 fingerprint) and another installs it and reopens the program. No pop-up windows.
* **Draggable values** in Effect Controls, Properties, Cat Color and Essential Sound: drag the number left or right
  (Shift = fast, Ctrl = fine) or double-click to type it (accepts `75 %`, decimal commas, `+=10`, `*2`). Each drag is a single undo step.
* **Cleaner panels:** at most three tabs per group, short names when tabs share space, and the ✕ only on the active tab.
* **Cat Color reorganised:** three tabs (Correction · Looks · Chroma); Wheels and Curves open at the top, the rest in collapsible sections.
* **Program monitor** controls in two rows (the timecode no longer overlaps) and quieter **track headers**.
* **New Import page:** cards with an icon and a description, and recent projects with folder and date.
* **Settings** split into sections with icons and cards (General · Playback · Export and performance · Video enhancement · Updates).

**Extensions, installation and license**

* **Tools menu (Herramientas):** community plugins and an optional connection for AI agents (MCP), off by default.
* **Installer .exe and portable version**, with a self-test of the built program before it is published.
* **Fixes:** effects work again with FFmpeg 9; audio and the Source monitor no longer freeze (PySide6 6.12.1).
* **Free software:** GNU GPL v3 or later.

Older versions are listed in [docs/HISTORIAL.md](docs/HISTORIAL.md) (Spanish).

## Screenshots

| | |
|---|---|
| ![Import](docs/capturas/importar.png) | ![Color](docs/capturas/color.png) |
| **Import:** cards and recent projects | **Color:** Cat Color with wheels and curves |
| ![Export](docs/capturas/exportar.png) | ![Settings](docs/capturas/preferencias.png) |
| **Export:** queue, settings and summary | **Settings** by section |

## Run from source (Windows)

1. Install Python 3.11 or newer and FFmpeg (`winget install ffmpeg`; close and reopen the terminal afterwards).
2. In the project folder: `pip install -r requirements.txt`
3. Start the program: `python cat_cinema_studio_pro.py`

Tests: `python -m unittest discover -s tests` (the window tests turn on by themselves when PySide6 is installed).

## Layout

Pages at the top: **Importar (Import) · Edición (Edit) · Recorte (Trim) · Color**, plus the **Exportar (Export)** button on the right.
The **Espacio de trabajo** (Workspace) menu has six more (Ensamblaje, Efectos, Audio, Subtítulos y gráficos, Vertical and
Todos los paneles: assembly, effects, audio, captions and graphics, vertical and all panels); all of them can be changed, saved and
reset, and any panel can float in its own window. The panel list is in `docs/PANELES.md`.

## Shortcuts

They are the usual video editing shortcuts. The full list is inside the program (**F1**). The most used:

`Space` play · `J K L` back/stop/forward (press again = faster) · `I` `O` in/out (in Source or the Sequence, depending on
the focused panel) · `,` `.` insert/overwrite · `Ctrl+K` cut · `Q` `W` ripple trim · `E` extend edit · `;` `'` lift/extract ·
`M` marker · `Ctrl+L` link · `Shift+E` enable/disable clip · `F` match frame · `Ctrl+M` export · `Ctrl+Z` undo.

`T` adds a text clip right at the playhead. Shortcuts can be changed in
**Ayuda → Personalizar atajos…** (Help → Customize shortcuts).

## Timeline

* Audio waveforms (they follow the clip volume), thumbnails, fades.
* **White volume line** on audio clips: drag it up or down (it snaps to 100 %); **Ctrl+click** on it (or on the opacity line
  of video clips) adds or removes a keyframe.
* **Fade handles** on the top corners of the clip (they show up on hover): drag them for the fade in or fade out.
* `Alt + drag` duplicates a clip · `Alt + arrows` nudges it.
* Move clips between tracks, trim by the edges, snapping, marquee selection, ripple, roll, slip, slide and rate stretch.
* `Ctrl + wheel` horizontal zoom · `Alt + wheel` track height · middle wheel: scroll.
* **Height of a single track:** drag the bottom edge of its header (`Shift`: every track of that kind) or double-click the
  header (tall / normal). The «Pistas» button brings them all back to the standard height. It only changes the view: it
  is not an undo step, the viewer does not recompute anything, and it is saved with the project.
* Sequence markers, clips you can disable, tracks with eye/mute, lock, target and sync lock.

## GPU (NVIDIA, AMD or Intel)

At startup the program detects the graphics cards in the background and **really tests** each encoder: **NVENC** (NVIDIA),
**AMF** (AMD) or **Quick Sync** (Intel), starting with the card that has the most memory. If it works, export uses it (H.264,
H.265/HEVC or AV1 depending on the card); without a GPU, or if something fails mid-render, it retries on the CPU
(libx264 / libx265 / SVT-AV1). When playing heavy footage (4K, H.265, 60 fps…) the card also decodes (NVDEC on NVIDIA,
D3D11VA on AMD and Intel). You can force "CPU only" in **Configuración → Exportación y rendimiento**, which also shows the
detected GPU.

Filters (scaling, layers, titles) run on the CPU across several threads; moving them to the GPU is part of the final render
engine, which comes last.

## Proxies

**Clip → Crear proxies…** makes light copies (360p–1080p, chosen in Settings) in the background, on the GPU when there is one.
The **Proxy** button on the Program monitor switches between proxies and originals. **Export always uses the originals.**

## Effect controls and keyframes

Select a clip and open **Propiedades** (Properties; the *Transformar* section is always on top) or **Controles de efectos**:
Position, Scale, Rotation, Anchor point and Opacity, plus Volume (in dB) for clips with audio.
The stopwatch on each row turns animation on; **◀ ◆ ▶** jumps to or adds keyframes; drag keyframes on each row's lane and
right-click to change the interpolation (Linear, Bézier, Auto Bézier, Ease in, Ease out, Hold). On the Program monitor the
direct-manipulation button shows the clip's box: drag inside to move, the corners to scale and the top circle to rotate.
When paused, the monitor shows the exact frame that will be exported.

## Video enhancement (AI or classic upscaling) — optional

*Exportar → **Mejora de video*** section (turned on with a checkbox; when off, export works as usual): final resolution
1080p/2K/4K, AI profiles (Real-ESRGAN), pre-cleaning, strength, flicker stabiliser, sharpness, grain, power mode,
pause by GPU temperature, 5-second test mode, single-frame preview (original vs. enhanced) and diagnostics.

* **Classic engine** (Lanczos): no AI and no GPU needed.
* **AI engine**: runs on Cat AI and comes inside the installer and the portable version (nothing to install or download).
  It uses a graphics card of any brand or, without one, the processor (slower). From source, prepare the models once with
  `python packaging/convert_enhance.py catai` (it needs CPU PyTorch and `onnx`, only for that).
* If something is missing, the section says so clearly (nothing is faked).

## Plugins

See `plugins/_ejemplo_rescalador.py` and `pyedit/plugins.py`: a `.py` file in the `plugins/` folder with `register(api)` is
loaded at startup; if it fails, the editor still opens and writes the error to the log. The full guide is in
[docs/PLUGINS.md](docs/PLUGINS.md).

The **Herramientas** (Tools) menu lists the community plugins and turns on the **connection for AI agents (MCP)**, off by
default: with it, an AI assistant can drive the program from your computer ([docs/AGENTES_IA.md](docs/AGENTES_IA.md)).

## Important files

* Projects use the **`.ccsp`** extension. User data (settings, cache, proxies, log): `%LOCALAPPDATA%\KimeraStudios\CatCinemaStudioPro`
  (the log is `cat_cinema_studio_pro.log`); in the portable version, the `datos` folder next to the .exe.
* `editor/` interface (Qt) · `pyedit/` engine without UI (`docs/MOTOR_pyedit.md`) · `tests/` tests.

## Not done yet

What is missing, and in which version it arrives, is in the [feature map](docs/MAPA_DE_FUNCIONES.md) (Spanish; at the end,
*Plan por versiones*). The main items:

* **2.0.1 / 2.0.2:** rotating titles, per-clip pan with preview, reverse playback, automatic crossfade, LUT import and
  generated items (solid colour, black, bars).
* **2.1:** several independent sequences, speed curves, music that ducks by itself under speech, credit rolls and
  transcript-based editing.
* **Later:** Fit (zoom) menu on the Program monitor, pen and rectangle tools, audio fades inside transitions (today they use
  frozen frames as a margin) and the **final render engine** (GPU end to end, render cache, real-time preview).

## License

Cat Cinema Studio Pro is **free software** under the [GNU General Public License v3 or later](LICENSE), the same family of
licenses Blender uses. You can use it for free for anything (commercial work included), study the code, change it and
share it. If you share a modified version, it has to stay free and come with its source code. It comes with no warranty.

The FFmpeg bundled in the downloads has its own license (GPL), in `ffmpeg/LICENSE.txt`.
