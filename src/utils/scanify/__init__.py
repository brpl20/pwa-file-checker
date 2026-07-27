"""Transforma foto de documento em imagem com aparencia de escaneado."""
from .pipeline import LIMIAR_ALTO, LIMIAR_MEDIO, process

__all__ = ["process", "LIMIAR_ALTO", "LIMIAR_MEDIO"]
