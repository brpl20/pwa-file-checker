"""Geometria de quadrilateros: ordenacao, area, validacao."""
from __future__ import annotations

import numpy as np

# Tolerancia para o canto sair da moldura, como fracao do lado da imagem.
MARGEM_FRAC = 0.02
AREA_MIN_FRAC = 0.15
# Teto proposital abaixo de 1.0: um quad que ocupa quase o quadro inteiro nao e
# deteccao, e ausencia de fundo para recortar. Nesse caso o nivel "baixo" (so
# limpar) e a resposta correta, nao um recorte inventado.
AREA_MAX_FRAC = 0.92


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


def _razao_projetada(q) -> float:
    """Fallback: media dos lados projetados. Ignora a perspectiva."""
    topo = np.linalg.norm(q[1] - q[0])
    base = np.linalg.norm(q[2] - q[3])
    esq = np.linalg.norm(q[3] - q[0])
    dir_ = np.linalg.norm(q[2] - q[1])
    largura = (topo + base) / 2.0
    altura = (esq + dir_) / 2.0
    return float(largura / altura) if altura > 1e-9 else 1.0


def _limitar(v, limites) -> float:
    lo, hi = limites
    return float(min(max(v, lo), hi))


def recover_aspect_ratio(quad, img_shape, limites=(0.4, 3.0)) -> float:
    """Razao largura/altura real do retangulo (Zhang & He, 2003).

    Recupera a distancia focal a partir dos 4 cantos projetados, assumindo o
    ponto principal no centro da imagem, e daí a proporcao verdadeira.
    Cai no fallback projetado quando a configuracao e degenerada.
    """
    h, w = img_shape[:2]
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    u0, v0 = w / 2.0, h / 2.0
    fallback = _razao_projetada(q)

    # Ordem do artigo: m3 e a base-ESQUERDA e m4 a base-DIREITA. A ordem
    # canonica do projeto e [TL, TR, BR, BL], entao m3=q[3] e m4=q[2].
    # Trocar os dois inverte a razao silenciosamente.
    m1 = np.array([q[0][0], q[0][1], 1.0])
    m2 = np.array([q[1][0], q[1][1], 1.0])
    m3 = np.array([q[3][0], q[3][1], 1.0])
    m4 = np.array([q[2][0], q[2][1], 1.0])

    den_k2 = np.dot(np.cross(m2, m4), m3)
    den_k3 = np.dot(np.cross(m3, m4), m2)
    if abs(den_k2) < 1e-9 or abs(den_k3) < 1e-9:
        return _limitar(fallback, limites)

    k2 = np.dot(np.cross(m1, m4), m3) / den_k2
    k3 = np.dot(np.cross(m1, m4), m2) / den_k3
    n2 = k2 * m2 - m1
    n3 = k3 * m3 - m1
    if abs(n2[2]) < 1e-9 or abs(n3[2]) < 1e-9:
        return _limitar(fallback, limites)

    f2 = -1.0 / (n2[2] * n3[2]) * (
        (n2[0] - n2[2] * u0) * (n3[0] - n3[2] * u0)
        + (n2[1] - n2[2] * v0) * (n3[1] - n3[2] * v0)
    )
    if not np.isfinite(f2) or f2 <= 0:
        return _limitar(fallback, limites)

    f = float(np.sqrt(f2))
    A = np.array([[f, 0.0, u0], [0.0, f, v0], [0.0, 0.0, 1.0]])
    A_inv = np.linalg.inv(A)
    razao = np.linalg.norm(A_inv @ n2) / np.linalg.norm(A_inv @ n3)
    if not np.isfinite(razao) or razao <= 0:
        return _limitar(fallback, limites)
    return _limitar(float(razao), limites)
