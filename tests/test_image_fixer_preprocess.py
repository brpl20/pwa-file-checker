from pathlib import Path

import cv2
import numpy as np

from src.config.settings import IMAGE_FIXER_SCANS_DIR
from src.utils.image_fixer.preprocess import scan_images


def _foto_qualquer(caminho):
    img = np.random.RandomState(1).randint(0, 255, (400, 300, 3), dtype=np.uint8)
    cv2.imwrite(str(caminho), img)


def test_scan_images_processa_so_extensoes_de_imagem(tmp_path):
    _foto_qualquer(tmp_path / "foto.jpg")
    (tmp_path / "documento.pdf").write_bytes(b"%PDF-1.4 fake")
    (tmp_path / "notas.txt").write_text("nao e imagem")

    resultados = scan_images(tmp_path)

    assert len(resultados) == 1
    assert resultados[0]["arquivo"] == str(tmp_path / "foto.jpg")


def test_scan_images_nao_toca_no_original(tmp_path):
    origem = tmp_path / "foto.jpg"
    _foto_qualquer(origem)
    tamanho_original = origem.stat().st_size

    resultados = scan_images(tmp_path)

    saida = Path(resultados[0]["saida"])
    assert saida.parent == tmp_path / IMAGE_FIXER_SCANS_DIR
    assert origem.stat().st_size == tamanho_original


def test_scan_images_nao_reprocessa_a_propria_saida(tmp_path):
    _foto_qualquer(tmp_path / "foto.jpg")
    scan_images(tmp_path)
    resultados = scan_images(tmp_path)

    assert len(resultados) == 1
    assert Path(resultados[0]["arquivo"]).name == "foto.jpg"


def test_scan_images_pasta_vazia_devolve_lista_vazia(tmp_path):
    assert scan_images(tmp_path) == []
