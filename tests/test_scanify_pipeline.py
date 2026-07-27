import cv2
import numpy as np

from src.utils.scanify.pipeline import _aparar_franja, process


def test_apara_franja_so_do_lado_que_tem_fundo():
    """Na foto real sobrava 3.2% de bancada na esquerda e nada na direita,
    onde havia texto encostado na borda."""
    img = np.full((800, 500, 3), 240, dtype=np.uint8)
    img[:, :22] = 25                      # franja de bancada so na esquerda
    img[300:340, -12:] = 30               # texto encostado na borda direita
    out = _aparar_franja(img)
    assert out.shape[1] == 500 - 22       # tirou a franja
    assert (out[300:340, -12:] < 100).all()   # e preservou o texto da direita


def test_apara_franja_nao_come_conteudo_denso():
    """Uma faixa de codigo de barras e escura, mas nao e franja de fundo."""
    img = np.full((800, 500, 3), 240, dtype=np.uint8)
    for x in range(0, 500, 8):
        img[100:160, x:x + 4] = 0
    assert _aparar_franja(img).shape == img.shape


def _foto_de_documento(tmp_path, nome="doc.jpg"):
    """Documento claro e inclinado sobre bancada escura, com sombra."""
    img = np.zeros((1400, 900, 3), dtype=np.uint8)
    img[:, :] = (32, 30, 30)
    quad = np.array([[150, 140], [740, 105], [790, 1270], [130, 1300]],
                    dtype=np.int32)
    cv2.fillConvexPoly(img, quad, (240, 240, 240))
    for i in range(14):
        y = 210 + i * 70
        cv2.line(img, (200, y), (700, y), (35, 35, 35), 6)
    grad = np.linspace(0.6, 1.0, 900, dtype=np.float32)
    img = np.clip(img * grad[None, :, None], 0, 255).astype(np.uint8)
    caminho = str(tmp_path / nome)
    cv2.imwrite(caminho, img)
    return caminho


def test_documento_bom_usa_nivel_alto_e_recorta(tmp_path):
    entrada = _foto_de_documento(tmp_path)
    saida_dir = tmp_path / "out"
    saida_dir.mkdir()
    info = process(entrada, str(saida_dir))
    assert info["nivel"] == "alto"
    out = cv2.imread(info["saida"])
    assert out is not None
    # O fundo escuro da bancada tem que ter sumido do resultado.
    assert out.mean() > 180


def test_nada_e_cortado_nas_bordas(tmp_path):
    """O bug antigo empurrou a coluna da direita para fora da pagina."""
    entrada = _foto_de_documento(tmp_path)
    saida_dir = tmp_path / "out"
    saida_dir.mkdir()
    info = process(entrada, str(saida_dir))
    out = cv2.cvtColor(cv2.imread(info["saida"]), cv2.COLOR_BGR2GRAY)
    tinta = out < 128
    # Nenhuma tinta encostando na primeira/ultima linha ou coluna.
    assert not tinta[0, :].any() and not tinta[-1, :].any()
    assert not tinta[:, 0].any() and not tinta[:, -1].any()


def test_ruido_puro_cai_no_nivel_baixo_e_ainda_gera_saida(tmp_path):
    ruido = np.random.RandomState(2).randint(0, 255, (800, 600, 3), dtype=np.uint8)
    entrada = str(tmp_path / "ruido.jpg")
    cv2.imwrite(entrada, ruido)
    saida_dir = tmp_path / "out"
    saida_dir.mkdir()
    info = process(entrada, str(saida_dir))
    assert info["nivel"] in ("baixo", "medio")
    assert cv2.imread(info["saida"]) is not None


def test_arquivo_ilegivel_vira_erro_marcado_e_nao_excecao(tmp_path):
    entrada = str(tmp_path / "quebrado.jpg")
    with open(entrada, "wb") as fh:
        fh.write(b"isso nao e uma imagem")
    saida_dir = tmp_path / "out"
    saida_dir.mkdir()
    info = process(entrada, str(saida_dir))
    assert info["nivel"] == "erro"


def test_revisor_e_chamado_com_o_caminho_de_saida(tmp_path):
    entrada = _foto_de_documento(tmp_path)
    saida_dir = tmp_path / "out"
    saida_dir.mkdir()
    vistos = []

    def revisor_falso(caminho):
        vistos.append(caminho)
        return {"status": "ok", "problemas": [], "confianca": 0.9}

    info = process(entrada, str(saida_dir), revisor=revisor_falso)
    assert vistos == [info["saida"]]
    assert info["revisao"]["status"] == "ok"
