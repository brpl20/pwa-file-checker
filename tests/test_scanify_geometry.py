import cv2
import numpy as np

from src.utils.scanify.geometry import (
    order_points,
    polygon_area,
    quad_is_valid,
    recover_aspect_ratio,
)


def test_order_points_ordena_no_sentido_horario():
    bagunca = np.array([[10, 200], [190, 10], [10, 10], [190, 200]], dtype="float32")
    q = order_points(bagunca)
    assert np.allclose(q[0], [10, 10])    # topo-esquerdo
    assert np.allclose(q[1], [190, 10])   # topo-direito
    assert np.allclose(q[2], [190, 200])  # base-direita
    assert np.allclose(q[3], [10, 200])   # base-esquerda


def test_polygon_area_de_retangulo():
    q = np.array([[0, 0], [100, 0], [100, 50], [0, 50]], dtype="float32")
    assert abs(polygon_area(q) - 5000.0) < 1e-6


def test_quad_com_canto_fora_da_imagem_e_rejeitado():
    """Regressao: o find_page antigo devolveu x=-62 numa imagem de 900px."""
    quad = np.array([[-62.3, 88.6], [707.8, 37.4],
                     [805.3, 1504.1], [35.2, 1555.2]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False


def test_quad_bom_e_aceito():
    quad = np.array([[118.8, 81.2], [712.5, 56.2],
                     [806.2, 1506.2], [112.5, 1518.8]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is True


def test_quad_pequeno_demais_e_rejeitado():
    quad = np.array([[10, 10], [100, 10], [100, 100], [10, 100]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False


def test_quad_nao_convexo_e_rejeitado():
    quad = np.array([[100, 100], [800, 100], [400, 400], [100, 1400]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False


def _projetar(razao_wh, angulos, f, tamanho):
    """Projeta um retangulo 3D de razao conhecida com ponto principal no centro."""
    w, h = razao_wh, 1.0
    pts3d = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0],
                      [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], dtype="float64")
    rvec = np.array(angulos, dtype="float64")
    tvec = np.array([0.0, 0.0, 4.0])
    K = np.array([[f, 0, tamanho[0] / 2.0],
                  [0, f, tamanho[1] / 2.0],
                  [0, 0, 1.0]])
    proj, _ = cv2.projectPoints(pts3d, rvec, tvec, K, None)
    return proj.reshape(4, 2).astype("float32")


def test_recupera_proporcao_de_boleto_inclinado():
    razao = 0.525  # boleto estreito: largura/altura
    quad = _projetar(razao, (0.30, -0.20, 0.05), 1200.0, (900, 1600))
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - razao) / razao < 0.05


def test_recupera_proporcao_de_a4_inclinado():
    razao = 210.0 / 297.0
    quad = _projetar(razao, (-0.25, 0.18, -0.04), 1400.0, (900, 1600))
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - razao) / razao < 0.05


def test_recupera_proporcao_de_documento_paisagem():
    razao = 85.6 / 54.0  # cartao tipo CNH
    quad = _projetar(razao, (0.20, 0.22, 0.02), 1300.0, (1600, 900))
    obtida = recover_aspect_ratio(quad, (900, 1600))
    assert abs(obtida - razao) / razao < 0.05


def test_quad_frontal_degenerado_cai_no_fallback_sem_explodir():
    """Sem perspectiva, f^2 <= 0 e o calculo e instavel: usa a razao projetada."""
    quad = np.array([[100, 100], [700, 100], [700, 1300], [100, 1300]],
                    dtype="float32")
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - 0.5) < 0.05


def test_proporcao_e_limitada_aos_extremos():
    quad = np.array([[100, 100], [110, 100], [110, 1500], [100, 1500]],
                    dtype="float32")
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert obtida >= 0.4
