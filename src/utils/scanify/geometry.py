"""Geometria de quadrilateros: ordenacao, area, validacao."""
from __future__ import annotations

import numpy as np

# Tolerancia para o canto sair da moldura, como fracao do lado da imagem.
MARGEM_FRAC = 0.02
AREA_MIN_FRAC = 0.15
AREA_MAX_FRAC = 0.99


def order_points(pts) -> np.ndarray:
    """Ordena 4 pontos em [topo-esq, topo-dir, base-dir, base-esq]."""
    pts = np.asarray(pts, dtype="float32").reshape(4, 2)
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    d = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(d)]
    rect[3] = pts[np.argmax(d)]
    return rect


def polygon_area(quad) -> float:
    """Area pelo laco do sapateiro (shoelace)."""
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    x, y = q[:, 0], q[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _cruz_2d(u, v) -> float:
    """Componente z do produto vetorial. Manual porque np.cross com vetores
    2D foi descontinuado no NumPy 2."""
    return float(u[0] * v[1] - u[1] * v[0])


def _e_convexo(quad) -> bool:
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    sinais = []
    for i in range(4):
        a, b, c = q[i], q[(i + 1) % 4], q[(i + 2) % 4]
        sinais.append(_cruz_2d(b - a, c - b) > 0)
    return all(sinais) or not any(sinais)


def quad_is_valid(quad, img_shape) -> bool:
    """Rejeicao dura: cantos fora da moldura, area implausivel ou nao convexo."""
    h, w = img_shape[:2]
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    mx, my = MARGEM_FRAC * w, MARGEM_FRAC * h
    if q[:, 0].min() < -mx or q[:, 0].max() > w + mx:
        return False
    if q[:, 1].min() < -my or q[:, 1].max() > h + my:
        return False
    frac = polygon_area(q) / float(w * h)
    if frac < AREA_MIN_FRAC or frac > AREA_MAX_FRAC:
        return False
    return _e_convexo(q)
