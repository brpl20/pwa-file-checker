import json

import cv2
import numpy as np

from src.utils.scanify.review import review_image


class _RespostaFalsa:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _imagem(tmp_path):
    caminho = str(tmp_path / "saida.jpg")
    cv2.imwrite(caminho, np.full((900, 600, 3), 240, dtype=np.uint8))
    return caminho


def _resposta_com(conteudo):
    return _RespostaFalsa({"choices": [{"message": {"content": conteudo}}]})


def test_interpreta_json_do_modelo(tmp_path):
    conteudo = json.dumps({"status": "suspeito",
                           "problemas": ["conteudo cortado na borda direita"],
                           "confianca": 0.4})
    resultado = review_image(_imagem(tmp_path),
                             post=lambda *a, **k: _resposta_com(conteudo),
                             api_key="chave-de-teste")
    assert resultado["status"] == "suspeito"
    assert resultado["problemas"] == ["conteudo cortado na borda direita"]
    assert resultado["confianca"] == 0.4


def test_interpreta_json_embrulhado_em_bloco_markdown(tmp_path):
    conteudo = '```json\n{"status": "ok", "problemas": [], "confianca": 0.95}\n```'
    resultado = review_image(_imagem(tmp_path),
                             post=lambda *a, **k: _resposta_com(conteudo),
                             api_key="chave-de-teste")
    assert resultado["status"] == "ok"


def test_sem_chave_de_api_nao_chama_a_rede(tmp_path):
    def explodir(*a, **k):
        raise AssertionError("nao deveria chamar a rede sem chave")

    resultado = review_image(_imagem(tmp_path), post=explodir, api_key="")
    assert resultado["status"] == "sem revisao"


def test_falha_de_rede_degrada_em_silencio(tmp_path):
    def explodir(*a, **k):
        raise OSError("conexao recusada")

    resultado = review_image(_imagem(tmp_path), post=explodir,
                             api_key="chave-de-teste")
    assert resultado["status"] == "sem revisao"
    assert any("conexao recusada" in p for p in resultado["problemas"])


def test_resposta_sem_sentido_degrada_em_silencio(tmp_path):
    resultado = review_image(_imagem(tmp_path),
                             post=lambda *a, **k: _resposta_com("oi, tudo bem?"),
                             api_key="chave-de-teste")
    assert resultado["status"] == "sem revisao"


def test_status_desconhecido_do_modelo_vira_suspeito(tmp_path):
    conteudo = json.dumps({"status": "otimo", "problemas": [], "confianca": 0.9})
    resultado = review_image(_imagem(tmp_path),
                             post=lambda *a, **k: _resposta_com(conteudo),
                             api_key="chave-de-teste")
    assert resultado["status"] == "suspeito"
