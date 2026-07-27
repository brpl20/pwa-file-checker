import numpy as np

from src.utils.scanify.enhance import scan_effect


def _papel_com_sombra(h=600, w=400):
    """Papel claro com gradiente de sombra da esquerda para a direita."""
    base = np.full((h, w, 3), 235, dtype=np.float32)
    grad = np.linspace(0.55, 1.0, w, dtype=np.float32)
    return np.clip(base * grad[None, :, None], 0, 255).astype(np.uint8)


def test_bloco_preto_denso_sobrevive():
    """Regressao: a mascara `dark` antiga pintava o QR do PIX de branco."""
    img = _papel_com_sombra()
    img[380:500, 240:360] = 0  # QR falso
    out = scan_effect(img)
    assert out[380:500, 240:360].mean() < 100


def test_codigo_de_barras_mantem_contraste():
    img = _papel_com_sombra()
    for x in range(60, 340, 8):
        img[200:260, x:x + 4] = 0
    out = scan_effect(img)
    faixa = out[200:260, 60:340]
    assert faixa.min() < 60      # barras continuam pretas
    assert faixa.max() > 200     # espacos continuam brancos


def test_sombra_e_nivelada_no_papel_vazio():
    img = _papel_com_sombra()
    out = scan_effect(img).astype(np.float32)
    esquerda = out[:, :80].mean()
    direita = out[:, -80:].mean()
    assert abs(esquerda - direita) < 12   # antes o gradiente era ~100
    assert esquerda > 230                 # e virou papel branco


def test_borda_zero_nao_corta_a_imagem():
    img = _papel_com_sombra()
    out = scan_effect(img, borda=0)
    assert out.shape == img.shape
