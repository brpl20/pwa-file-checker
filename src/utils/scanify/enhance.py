"""Efeito de scanner: nivela iluminacao e reforca o traco.

Sem a mascara `dark` da versao antiga: ela existia para tapar sujeira de um
recorte ruim e, de quebra, apagava QR, codigo de barras e foto 3x4.
"""
from __future__ import annotations

import cv2
import numpy as np

# Divisor da largura para o kernel do fechamento morfologico.
KERNEL_FRAC = 15
# O fundo estimado nunca cai abaixo desta fracao do nivel do papel. Impede que
# regioes escuras grandes (foto de RG) sejam normalizadas ate o branco.
PISO_FUNDO_FRAC = 0.5


def _fundo(gray: np.ndarray) -> np.ndarray:
    """Estima a iluminacao por fechamento morfologico (filtro de maximo).

    O medianBlur da versao antiga devolvia preto dentro de um bloco preto
    grande; o fechamento devolve o nivel do papel ao redor, preservando o bloco.
    """
    k = max(31, (gray.shape[1] // KERNEL_FRAC) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    fundo = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel).astype(np.float32)
    papel = float(np.percentile(gray, 90))
    return np.clip(fundo, max(1.0, PISO_FUNDO_FRAC * papel), None)


def scan_effect(img, strength=1.35, ponto_branco=238, borda=0) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    fundo = _fundo(gray)

    norm = img.astype(np.float32) / fundo[:, :, None]
    norm = np.clip(norm * 255.0, 0, 255)
    # Ponto branco: elimina sombra leve e vazamento do verso sem apagar
    # logos em cinza-claro.
    norm = np.clip(norm * (255.0 / ponto_branco), 0, 255)

    out = 255.0 - np.clip((255.0 - norm) * strength, 0, 255)
    out = np.clip(out, 0, 255).astype(np.uint8)

    desfoque = cv2.GaussianBlur(out, (0, 0), 1.0)
    out = cv2.addWeighted(out, 1.4, desfoque, -0.4, 0)

    if borda > 0:
        m = int(borda)
        out = cv2.copyMakeBorder(out[m:-m, m:-m], m, m, m, m,
                                 cv2.BORDER_CONSTANT, value=(255, 255, 255))
    return out
