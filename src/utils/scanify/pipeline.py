"""Orquestracao: escolhe o nivel de recorte pela confianca e aplica a limpeza.

O principio e degradar com seguranca. Um recorte conservador que deixa sobrar
um pouco de mesa e aceitavel; um recorte agressivo que corta uma coluna de
valores e vai para o PROJUDI nao e.
"""
from __future__ import annotations

import os

import cv2
import numpy as np

from .detect import best_quad
from .enhance import scan_effect
from .geometry import recover_aspect_ratio

LIMIAR_ALTO = 0.75
LIMIAR_MEDIO = 0.45
LARGURA_MINIMA = 600
# Quanto, no maximo, cada lado pode ser aparado para tirar franja de fundo.
MAX_APARA_FRAC = 0.05
# Fracao da linha que precisa ser escura para ela contar como franja. Alto de
# proposito: so remove faixa de fundo praticamente solida.
#
# Um criterio relativo (aparar enquanto a borda for mais escura que o miolo)
# foi testado e REJEITADO na foto real do boleto: removia a franja da esquerda
# mas comia conteudo na direita, onde ha texto encostado na borda do papel --
# "0800-200-0115" virava "0800-200-011" e "44,0" virava "44,". Perder digito
# que vai para o PROJUDI e pior que deixar uma faixa escura cosmetica.
FRACAO_ESCURA = 0.85


def _encolher(quad, frac=0.005):
    """Recua os cantos 0.5% em direcao ao centro.

    Evita a franja escura da propria borda do papel entrar no resultado. E
    fracao pequena o bastante para nao comer conteudo: documento sempre tem
    margem maior que isso.
    """
    centro = quad.mean(axis=0)
    return (centro + (quad - centro) * (1.0 - frac)).astype("float32")


def _corrigir_perspectiva(img, quad):
    quad = _encolher(quad)
    razao = recover_aspect_ratio(quad, img.shape)  # largura/altura
    largura = max(
        float(np.linalg.norm(quad[1] - quad[0])),
        float(np.linalg.norm(quad[2] - quad[3])),
    )
    out_w = max(LARGURA_MINIMA, int(round(largura)))
    out_h = max(LARGURA_MINIMA, int(round(out_w / razao)))
    dst = np.array([[0, 0], [out_w - 1, 0],
                    [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
    M = cv2.getPerspectiveTransform(quad.astype("float32"), dst)
    return cv2.warpPerspective(img, M, (out_w, out_h), flags=cv2.INTER_CUBIC)


def _aparar_franja(img):
    """Apara a franja de fundo escuro que sobra quando o quad passa do papel.

    Cada lado e tratado separadamente, de proposito: na foto real do boleto
    sobrava 3.2% de bancada na esquerda e nada na direita, onde havia texto
    encostado na borda. Um recuo simetrico consertaria a esquerda cortando a
    direita.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    escuro = gray < 0.5 * float(np.percentile(gray, 90))
    h, w = gray.shape

    por_linha = escuro.mean(axis=1)
    por_coluna = escuro.mean(axis=0)

    def avanca(perfil, maximo):
        n = 0
        for valor in perfil:
            if n >= maximo or valor < FRACAO_ESCURA:
                break
            n += 1
        return n

    topo = avanca(por_linha, int(h * MAX_APARA_FRAC))
    base = avanca(por_linha[::-1], int(h * MAX_APARA_FRAC))
    esq = avanca(por_coluna, int(w * MAX_APARA_FRAC))
    dir_ = avanca(por_coluna[::-1], int(w * MAX_APARA_FRAC))

    if h - topo - base < 50 or w - esq - dir_ < 50:
        return img
    return img[topo:h - base, esq:w - dir_]


def _angulo_de_inclinacao(quad):
    """Angulo do lado superior, robusto entre versoes do OpenCV."""
    v = (quad[1] - quad[0]) + (quad[2] - quad[3])
    return float(np.degrees(np.arctan2(v[1], v[0])))


def _endireitar_e_cortar(img, quad):
    """Nivel medio: tira o fundo sem arriscar esticar o documento."""
    h, w = img.shape[:2]
    centro = (float(quad[:, 0].mean()), float(quad[:, 1].mean()))
    M = cv2.getRotationMatrix2D(centro, _angulo_de_inclinacao(quad), 1.0)
    rot = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC,
                         borderValue=(255, 255, 255))
    pts = cv2.transform(quad.reshape(-1, 1, 2).astype("float32"), M).reshape(-1, 2)
    x0 = max(0, int(np.floor(pts[:, 0].min())))
    x1 = min(w, int(np.ceil(pts[:, 0].max())))
    y0 = max(0, int(np.floor(pts[:, 1].min())))
    y1 = min(h, int(np.ceil(pts[:, 1].max())))
    if x1 - x0 < 50 or y1 - y0 < 50:
        return img
    return rot[y0:y1, x0:x1]


def process(caminho, dir_saida, revisor=None) -> dict:
    """Processa uma foto e devolve o registro do que foi feito."""
    img = cv2.imread(caminho)
    if img is None:
        return {"arquivo": caminho, "saida": None, "nivel": "erro",
                "confianca": 0.0, "mensagem": "nao consegui abrir o arquivo"}

    try:
        quad, confianca = best_quad(img)
    except cv2.error:
        quad, confianca = None, 0.0

    if quad is not None and confianca >= LIMIAR_ALTO:
        nivel = "alto"
        base = _aparar_franja(_corrigir_perspectiva(img, quad))
        borda = 0
    elif quad is not None and confianca >= LIMIAR_MEDIO:
        nivel = "medio"
        base = _aparar_franja(_endireitar_e_cortar(img, quad))
        borda = max(4, base.shape[0] // 200)
    else:
        nivel, base = "baixo", img
        borda = max(4, img.shape[0] // 200)

    resultado = scan_effect(base, borda=borda)
    nome = os.path.splitext(os.path.basename(caminho))[0] + ".jpg"
    saida = os.path.join(dir_saida, nome)
    cv2.imwrite(saida, resultado, [cv2.IMWRITE_JPEG_QUALITY, 92])

    info = {"arquivo": caminho, "saida": saida, "nivel": nivel,
            "confianca": round(float(confianca), 3)}
    if revisor is not None:
        info["revisao"] = revisor(saida)
    return info
