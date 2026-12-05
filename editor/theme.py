"""Temas visuales de Cat Cinema Studio Pro: Negro Cyber (nuevo, acento amarillo), Gris Profesional y OLED Absoluto (los de la v1).
Solo texto/colores, sin importar Qt."""
from __future__ import annotations

from typing import Dict

from .studio_state import THEMES

_CYBER = dict(accent="#f5c400", accent_hi="#ffd84a", on_accent="#0b0b0c")
_BLUE = dict(accent="#2d8ceb", accent_hi="#5aa9ff", on_accent="#ffffff")

# Los dos temas de la versión 1 se conservan tal cual (Gris Profesional y OLED Absoluto); «Negro Cyber» es el nuevo.
_PALETTES: Dict[str, Dict[str, str]] = {
    THEMES[0]: dict(bg="#0b0b0c", panel="#121214", panel2="#17171a", field="#0d0d0f",
                    border="#26262b", border2="#34343b", text="#d6d6da", muted="#8a8a93",
                    btn="#1c1c20", btn_hover="#27272d", **_CYBER),
    THEMES[1]: dict(bg="#1b1b1b", panel="#232323", panel2="#2a2a2a", field="#1a1a1a",
                    border="#383838", border2="#4b4b4b", text="#d9d9d9", muted="#9b9b9b",
                    btn="#303030", btn_hover="#3b3b3b", **_BLUE),
    THEMES[2]: dict(bg="#000000", panel="#0a0a0a", panel2="#101010", field="#000000",
                    border="#1f1f1f", border2="#363636", text="#d9d9d9", muted="#8a8a8a",
                    btn="#141414", btn_hover="#1e1e1e", **_BLUE),
}

_TEMPLATE = """
QMainWindow, QWidget, QDialog {
    background-color: @bg@;
    color: @text@;
    font-family: 'Segoe UI', 'Inter', -apple-system, sans-serif;
    font-size: 11px;
}
QToolTip { background-color: @panel2@; color: @text@; border: 1px solid @border2@; padding: 3px; }

/* ---- menús ---- */
QMenuBar { background-color: @panel2@; color: @muted@; border-bottom: 1px solid @border@; padding: 2px; }
QMenuBar::item { background: transparent; padding: 4px 10px; border-radius: 3px; }
QMenuBar::item:selected { background-color: @btn_hover@; color: #ffffff; }
QMenu { background-color: @panel2@; color: @text@; border: 1px solid @border2@; }
QMenu::item { padding: 6px 26px; }
QMenu::item:selected { background-color: @accent@; color: @on_accent@; }
QMenu::item:disabled { color: #5f5f5f; }
QMenu::separator { height: 1px; background: @border@; margin: 4px 8px; }

/* ---- barra superior: marca | páginas al centro | Exportar a la derecha ---- */
QWidget#AppHeader { background-color: @panel2@; border-bottom: 1px solid @border@; }
QWidget#AppHeader QWidget { background: transparent; }
QLabel#Brand { color: @text@; font-weight: bold; font-size: 12px; padding: 0 12px 0 2px; background: transparent; }
QPushButton#Workspace { background: transparent; border: none; border-bottom: 2px solid transparent;
                        border-radius: 0; color: @muted@; padding: 8px 14px; font-size: 12px; }
QPushButton#Workspace:hover { color: @text@; background: transparent; }
QPushButton#Workspace:checked { color: #ffffff; border-bottom: 2px solid @accent@; background: transparent; }
QPushButton#ExportButton { background-color: @accent@; border: 1px solid @accent_hi@; color: @on_accent@;
                           font-weight: bold; padding: 6px 20px; border-radius: 4px; }
QPushButton#ExportButton:hover { background-color: @accent_hi@; }
QToolButton#WorkspaceMenu { background: transparent; border: 1px solid transparent; color: @muted@; padding: 5px 8px; }
QToolButton#WorkspaceMenu:hover { color: @text@; background-color: @btn_hover@; }
QToolButton#WorkspaceMenu::menu-indicator { image: none; width: 0px; }
QPushButton#Accent { background-color: @accent@; border: 1px solid @accent_hi@; color: @on_accent@;
                     font-weight: bold; padding: 5px 18px; }
QPushButton#Accent:hover { background-color: @accent_hi@; }

/* ---- paneles acoplables propios: grupos, pestañas y divisores ---- */
QFrame#DockGroup { background-color: @panel@; border: 1px solid @border@; }
QFrame#DockGroup[focused="true"] { border: 1px solid @accent@; }
QWidget#DockHeader { background-color: @panel2@; border-bottom: 1px solid @border@; }
QTabBar#DockTabBar { background: transparent; }
QTabBar#DockTabBar::tab { background: transparent; color: @muted@; padding: 6px 4px 5px 12px; border: none;
                          border-bottom: 2px solid transparent; font-size: 11px; }
QTabBar#DockTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid @muted@; }
QTabBar#DockTabBar::tab:hover { color: @text@; }
QFrame#DockGroup[focused="true"] QTabBar#DockTabBar::tab:selected { border-bottom: 2px solid @accent@; }
QToolButton#DockClose { background: transparent; border: none; color: @muted@; padding: 0 5px; font-size: 9px; min-width: 14px; }
QToolButton#DockClose:hover { color: #ffffff; background-color: @btn_hover@; }
QToolButton#DockMenu { background: transparent; border: none; color: @muted@; padding: 2px 8px; font-size: 14px; }
QToolButton#DockMenu:hover { color: #ffffff; background-color: @btn_hover@; }
QToolButton#DockMenu::menu-indicator { image: none; width: 0px; }
QLabel#MonitorTitle { color: @text@; padding: 5px 10px; background-color: @panel2@; border-bottom: 1px solid @border@; }
QLabel#Timecode { color: @accent@; font-family: 'Consolas', 'Courier New', monospace; font-size: 15px; font-weight: bold; }
QLabel#Hint { color: @muted@; }
QFrame#ToolsPanel { background-color: @panel2@; border-right: 1px solid @border@; }

/* ---- botones ---- */
QPushButton, QToolButton {
    background-color: @btn@; color: #f0f0f0; border: 1px solid @border2@;
    border-radius: 3px; padding: 5px 10px;
}
QPushButton:hover, QToolButton:hover { background-color: @btn_hover@; border-color: @accent@; }
QPushButton:pressed, QToolButton:pressed { background-color: @accent@; color: @on_accent@; }
QToolButton:checked { background-color: @accent@; border-color: @accent_hi@; color: @on_accent@; }
QPushButton:disabled, QToolButton:disabled { color: #5f5f5f; border-color: @border@; }
QPushButton#Transport { background: transparent; border: none; padding: 4px 9px; font-size: 13px; color: @text@; }
QPushButton#Transport:hover { background-color: @btn_hover@; }
QPushButton#Transport:pressed { background-color: @accent@; color: @on_accent@; }
QPushButton#PlayButton { background: transparent; border: none; font-size: 16px; font-weight: bold;
                         padding: 3px 14px; color: #ffffff; }
QPushButton#PlayButton:hover { background-color: @btn_hover@; }
QPushButton#MuteButton { background: transparent; border: none; padding: 4px 8px; font-size: 13px; }
QToolButton#Tool { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 3px;
                   font-size: 15px; color: @muted@; min-width: 26px; min-height: 26px; }
QToolButton#Tool:hover { background-color: @btn_hover@; color: @text@; border-color: transparent; }
QToolButton#Tool:checked { background-color: @accent@; color: @on_accent@; border-color: transparent; }

/* ---- campos ---- */
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: @field@; color: @text@; border: 1px solid @border2@;
    border-radius: 3px; padding: 3px 5px; selection-background-color: @accent@;
}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: @accent@; }
QComboBox QAbstractItemView { background-color: @panel2@; color: @text@; selection-background-color: @accent@; }

/* ---- listas y pestañas (planas, con subrayado como Premiere) ---- */
QListWidget { background-color: @field@; color: #d4d4d4; border: 1px solid @border@; padding: 3px; }
QListWidget::item { padding: 4px; border-radius: 2px; }
QListWidget::item:selected { background-color: @accent@; color: @on_accent@; }
QTabWidget::pane { border: 1px solid @border@; background: @panel@; top: -1px; }
QTabBar::tab { background: @panel2@; color: @muted@; padding: 6px 14px; border: none; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid @accent@; }
QTabBar::tab:hover { color: @text@; }

QSlider::groove:horizontal { height: 4px; background: @border2@; border-radius: 2px; }
QSlider::sub-page:horizontal { background: @accent@; border-radius: 2px; }
QSlider::handle:horizontal { background: #f2f2f2; width: 11px; margin: -4px 0; border-radius: 5px; }

QScrollBar:horizontal { background: @panel@; height: 14px; margin: 0; }
QScrollBar::handle:horizontal { background: #444444; min-width: 30px; border-radius: 6px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background: @accent@; }
QScrollBar:vertical { background: @panel@; width: 14px; margin: 0; }
QScrollBar::handle:vertical { background: #444444; min-height: 30px; border-radius: 6px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: @accent@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }

QSplitter::handle { background-color: @bg@; }
QSplitter::handle:horizontal { width: 5px; }
QSplitter::handle:vertical { height: 5px; }
QSplitter::handle:hover { background-color: @accent@; }
QSplitter::handle:pressed { background-color: @accent_hi@; }

QStatusBar { background-color: @panel2@; color: @muted@; border-top: 1px solid @border@; }
QProgressBar { background-color: @field@; border: 1px solid @border2@; border-radius: 3px; text-align: center; }
QProgressBar::chunk { background-color: @accent@; }
QCheckBox::indicator { width: 14px; height: 14px; }
QScrollArea { border: none; }
"""


def build_stylesheet(theme: str) -> str:
    pal = _PALETTES.get(theme, _PALETTES[THEMES[0]])
    css = _TEMPLATE
    for key, value in pal.items():
        css = css.replace(f"@{key}@", value)
    return css


# Colores del dibujo de la línea de tiempo por tema. Los clips del tema nuevo: video amarillo, audio rojo (cyberpunk).
_OLD_CLIPS = dict(video="#5877b8", audio="#3f9c6b", audio_linked="#3f9c6b", audio_wav="#3f9c6b",
                  audio_mp3="#3f9c6b", audio_other="#3f9c6b", image="#8a5fb8", textclip="#c0508a", clip_text="#ffffff",
                  playhead="#4a9eff", snap="#facc15", accent="#2d8ceb", wave="#d8f5e6", on_accent="#ffffff")
_CYBER_CLIPS = dict(video="#f5c400", audio="#ff2d55", audio_linked="#c9243f", audio_wav="#ff4d73",
                    audio_mp3="#ff5a3c", audio_other="#e2347a",
                    image="#6a5cff", textclip="#2ee6d6", clip_text="#0b0b0c",
                    playhead="#f5c400", snap="#ff4fa3", accent="#f5c400", wave="#ffd5dc", on_accent="#0b0b0c")

_TIMELINE: Dict[str, Dict[str, str]] = {
    THEMES[0]: dict(bg="#0b0b0c", ruler="#121214", header="#141417", lane_a="#0f0f11", lane_b="#0c0c0e",
                    grid="#222226", text="#d6d6da", muted="#7e7e87", **_CYBER_CLIPS),
    THEMES[1]: dict(bg="#1b1b1b", ruler="#232323", header="#262626", lane_a="#202020", lane_b="#1c1c1c",
                    grid="#333333", text="#d9d9d9", muted="#8d8d8d", **_OLD_CLIPS),
    THEMES[2]: dict(bg="#000000", ruler="#0a0a0a", header="#0e0e0e", lane_a="#050505", lane_b="#020202",
                    grid="#1c1c1c", text="#d9d9d9", muted="#7d7d7d", **_OLD_CLIPS),
}


def timeline_palette(theme: str) -> Dict[str, str]:
    """Todos los colores que usa el dibujo de la línea de tiempo, como texto '#rrggbb'."""
    return dict(_TIMELINE.get(theme, _TIMELINE[THEMES[0]]))


def accent_colors(theme: str) -> Dict[str, str]:
    """Acento del tema: {'accent', 'accent_hi', 'on_accent'} (para íconos y dibujos propios)."""
    pal = _PALETTES.get(theme, _PALETTES[THEMES[0]])
    return {k: pal[k] for k in ("accent", "accent_hi", "on_accent")}
