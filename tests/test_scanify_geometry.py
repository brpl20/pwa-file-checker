import numpy as np

from src.utils.scanify.geometry import order_points, polygon_area, quad_is_valid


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
