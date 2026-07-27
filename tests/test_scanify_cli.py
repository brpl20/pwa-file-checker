import json

import cv2
import numpy as np
import pytest

import scanify


def _foto(tmp_path, nome):
    img = np.zeros((1400, 900, 3), dtype=np.uint8)
    img[:, :] = (32, 30, 30)
    quad = np.array([[150, 140], [740, 105], [790, 1270], [130, 1300]],
                    dtype=np.int32)
    cv2.fillConvexPoly(img, quad, (240, 240, 240))
    for i in range(14):
        cv2.line(img, (200, 210 + i * 70), (700, 210 + i * 70), (35, 35, 35), 6)
    caminho = str(tmp_path / nome)
    cv2.imwrite(caminho, img)
    return caminho


def test_cli_processa_e_grava_relatorio(tmp_path):
    entrada = _foto(tmp_path, "a.jpg")
    saida = tmp_path / "out"
    codigo = scanify.main([str(saida), entrada, "--no-review"])
    assert codigo == 0
    assert (saida / "a.jpg").exists()
    relatorio = json.loads((saida / "relatorio.json").read_text(encoding="utf-8"))
    assert len(relatorio) == 1
    assert relatorio[0]["nivel"] in ("alto", "medio", "baixo")


def test_cli_cria_o_diretorio_de_saida(tmp_path):
    entrada = _foto(tmp_path, "b.jpg")
    saida = tmp_path / "nao" / "existe"
    assert scanify.main([str(saida), entrada, "--no-review"]) == 0
    assert (saida / "b.jpg").exists()


def test_cli_sem_arquivos_devolve_erro(tmp_path):
    with pytest.raises(SystemExit) as exc:
        scanify.main([str(tmp_path / "out")])
    assert exc.value.code == 2


def test_cli_segue_o_lote_mesmo_com_arquivo_quebrado(tmp_path):
    bom = _foto(tmp_path, "bom.jpg")
    ruim = str(tmp_path / "ruim.jpg")
    with open(ruim, "wb") as fh:
        fh.write(b"nao e imagem")
    saida = tmp_path / "out"
    codigo = scanify.main([str(saida), ruim, bom, "--no-review"])
    assert codigo == 1  # houve erro, mas o lote seguiu
    assert (saida / "bom.jpg").exists()
