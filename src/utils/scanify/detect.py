"""Geracao e pontuacao de quadrilateros candidatos.

Tres estrategias independentes, porque nenhuma cobre todos os fundos que
clientes usam para fotografar documento.
"""
from __future__ import annotations

import cv2
import numpy as np

from .geometry import order_points, polygon_area, quad_is_valid

LADO_TRABALHO = 1000
PESOS = {"angulos": 0.35, "borda": 0.30, "preenchimento": 0.20, "area": 0.15}
# Niveis de cinza que o interior do quad precisa ter a mais que o exterior.
# Papel e mais claro que mesa, pano ou madeira em praticamente toda foto real.
# Sem isso, ruido puro produz um quad de nota alta com bordas fortes em tudo.
CONTRASTE_MINIMO = 6.0
# Tolerancias do approxPolyDP, como fracao do perimetro.
EPSILONS = (0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08)


def _reduzir(img):
    h, w = img.shape[:2]
    escala = LADO_TRABALHO / float(max(h, w))
    if escala >= 1.0:
        return img, 1.0
    novo = (int(round(w * escala)), int(round(h * escala)))
    return cv2.resize(img, novo, interpolation=cv2.INTER_AREA), escala


def _quads_da_mascara(mask):
    """Devolve pares (quad, contorno) dos maiores componentes da mascara."""
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    contornos, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_SIMPLE)
    saida = []
    for c in sorted(contornos, key=cv2.contourArea, reverse=True)[:3]:
        if cv2.contourArea(c) < 100:
            continue
        peri = cv2.arcLength(c, True)
        vistos = set()
        # Varredura de epsilon, sobre o contorno e sobre o casco convexo. Um
        # epsilon fixo e arbitrario: na foto real do boleto, 0.02 devolvia um
        # poligono de 8 vertices e a deteccao caía no minAreaRect, que
        # extrapolava a moldura. Com 0.04 sai o quadrilatero correto.
        for base in (c, cv2.convexHull(c)):
            for eps in EPSILONS:
                aprox = cv2.approxPolyDP(base, eps * peri, True)
                if len(aprox) != 4:
                    continue
                q = order_points(aprox.reshape(4, 2))
                chave = tuple((q.ravel() / 4.0).astype(int))
                if chave in vistos:
                    continue
                vistos.add(chave)
                saida.append((q, c))
        # minAreaRect sempre entra como alternativa: cobre contorno recortado.
        saida.append((order_points(cv2.boxPoints(cv2.minAreaRect(c))), c))
    return saida


def candidatos_otsu(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return _quads_da_mascara(th)


def candidatos_saturacao(bgr):
    """Papel e despigmentado e claro; toalha, madeira e pano sao coloridos."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    s_inv = cv2.bitwise_not(hsv[:, :, 1])
    v = hsv[:, :, 2]
    _, th_s = cv2.threshold(cv2.GaussianBlur(s_inv, (5, 5), 0), 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, th_v = cv2.threshold(cv2.GaussianBlur(v, (5, 5), 0), 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return _quads_da_mascara(cv2.bitwise_and(th_s, th_v))


def candidatos_bordas(bgr):
    """Cobre documento claro sobre fundo claro, onde limiarizar falha."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bordas = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    bordas = cv2.dilate(bordas, np.ones((5, 5), np.uint8))
    return _quads_da_mascara(bordas)


def _nota_angulos(q):
    notas = []
    for i in range(4):
        a, b, c = q[(i - 1) % 4], q[i], q[(i + 1) % 4]
        v1, v2 = a - b, c - b
        cos = np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
        ang = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
        notas.append(max(0.0, 1.0 - abs(ang - 90.0) / 45.0))
    return float(np.mean(notas))


def _nota_borda(q, grad):
    """Suporte de borda do LADO MAIS FRACO, nao da media dos quatro.

    A media esconde o defeito que mais importa: um quad que acerta tres lados
    e deixa o quarto flutuando no fundo vazio pontua igual a um quad perfeito.
    Medido no caso de teste, o quad certo e o errado davam media 1.00 os dois,
    enquanto o minimo os separava em 1.00 contra 0.22. E a mesma assinatura do
    bug original, onde um unico canto saiu 180px fora do papel.
    """
    piores = []
    for i in range(4):
        mask = np.zeros(grad.shape, np.uint8)
        a = tuple(int(v) for v in q[i])
        b = tuple(int(v) for v in q[(i + 1) % 4])
        cv2.line(mask, a, b, 255, 3)
        vals = grad[mask > 0]
        piores.append(0.0 if vals.size == 0
                      else float(np.clip(vals.mean() / 64.0, 0.0, 1.0)))
    return min(piores)


def _nota_preenchimento(q, contorno):
    area_q = polygon_area(q)
    if area_q <= 0:
        return 0.0
    return float(np.clip(cv2.contourArea(contorno) / area_q, 0.0, 1.0))


def _nota_area(q, shape):
    frac = polygon_area(q) / float(shape[0] * shape[1])
    if frac < 0.30:
        return float(frac / 0.30)
    if frac > 0.90:
        return float(max(0.0, (1.0 - frac) / 0.10))
    return 1.0


def contraste_dentro_fora(gray, q) -> float:
    """Quanto o interior do quad e mais claro que o exterior, em niveis de cinza."""
    dentro = np.zeros(gray.shape, np.uint8)
    cv2.fillConvexPoly(dentro, q.astype(np.int32), 255)
    if not dentro.any() or dentro.all():
        return 0.0
    return float(gray[dentro > 0].mean() - gray[dentro == 0].mean())


def pontuar(q, contorno, shape, grad):
    return float(
        PESOS["angulos"] * _nota_angulos(q)
        + PESOS["borda"] * _nota_borda(q, grad)
        + PESOS["preenchimento"] * _nota_preenchimento(q, contorno)
        + PESOS["area"] * _nota_area(q, shape)
    )


def best_quad(bgr):
    """Melhor quadrilatero e sua confianca, em coordenadas da imagem original."""
    trabalho, escala = _reduzir(bgr)
    gray = cv2.cvtColor(trabalho, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)

    melhor, melhor_nota = None, 0.0
    for gerar in (candidatos_otsu, candidatos_saturacao, candidatos_bordas):
        try:
            candidatos = gerar(trabalho)
        except cv2.error:
            continue
        for q, contorno in candidatos:
            if not quad_is_valid(q, trabalho.shape):
                continue
            if contraste_dentro_fora(gray, q) < CONTRASTE_MINIMO:
                continue
            nota = pontuar(q, contorno, trabalho.shape, grad)
            if nota > melhor_nota:
                melhor, melhor_nota = q, nota

    if melhor is None:
        return None, 0.0
    if escala != 1.0:
        melhor = melhor / escala
    return melhor.astype("float32"), melhor_nota
