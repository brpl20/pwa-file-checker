import cv2
import numpy as np

from src.utils.scanify.detect import best_quad


def _cena(fundo_bgr, quad_pts, tamanho=(1200, 800)):
    """Documento branco sobre um fundo, com texto falso para dar gradiente."""
    w, h = tamanho
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = fundo_bgr
    cv2.fillConvexPoly(img, quad_pts.astype(np.int32), (245, 245, 245))
    for i in range(6):
        y = int(quad_pts[:, 1].min() + 60 + i * 45)
        x0 = int(quad_pts[:, 0].min() + 40)
        x1 = int(quad_pts[:, 0].max() - 40)
        cv2.line(img, (x0, y), (x1, y), (40, 40, 40), 5)
    return img


def _erro_medio(quad, esperado):
    return float(np.mean(np.linalg.norm(np.asarray(quad) - esperado, axis=1)))


def test_detecta_documento_sobre_fundo_escuro():
    esperado = np.array([[180, 120], [1010, 150], [990, 690], [200, 660]],
                        dtype="float32")
    img = _cena((35, 30, 28), esperado)
    quad, conf = best_quad(img)
    assert quad is not None
    assert conf > 0.45
    assert _erro_medio(quad, esperado) < 25


def test_detecta_documento_sobre_toalha_colorida():
    """O canal de saturacao e o que separa papel de pano colorido."""
    esperado = np.array([[200, 140], [980, 130], [1000, 680], [190, 670]],
                        dtype="float32")
    img = _cena((60, 90, 200), esperado)   # toalha alaranjada e clara
    ruido = np.random.RandomState(0).randint(-18, 18, img.shape, dtype=int)
    img = np.clip(img.astype(int) + ruido, 0, 255).astype(np.uint8)
    quad, conf = best_quad(img)
    assert quad is not None
    assert conf > 0.45
    assert _erro_medio(quad, esperado) < 40


def test_imagem_sem_documento_nao_inventa_quad():
    ruido = np.random.RandomState(1).randint(0, 255, (800, 1200, 3), dtype=np.uint8)
    quad, conf = best_quad(ruido)
    assert quad is None or conf < 0.45


def test_confianca_fica_entre_zero_e_um():
    esperado = np.array([[180, 120], [1010, 150], [990, 690], [200, 660]],
                        dtype="float32")
    quad, conf = best_quad(_cena((35, 30, 28), esperado))
    assert 0.0 <= conf <= 1.0
