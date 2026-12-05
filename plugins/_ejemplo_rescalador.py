"""Ejemplo de plugin (el «_» del nombre hace que NO se cargue). Cópialo sin el «_» para activarlo."""
from pyedit.plugins import Upscaler


class EjemploRescalador(Upscaler):
    name = "Ejemplo (no hace nada)"
    scales = (2, 4)

    def available(self):
        return False                      # aquí comprobarías que existe la GPU RTX y tu modelo

    def process(self, src, dst, scale, on_progress=None, should_cancel=None):
        raise NotImplementedError("Aquí llamarías a tu herramienta de rescalado.")


def register(api):
    api.add_upscaler(EjemploRescalador())
