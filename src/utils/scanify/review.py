"""Revisao do resultado pelo Claude, via OpenRouter.

Roda DEPOIS do processamento e nao toca em pixel nem chuta coordenada: VLM e
ruim em geometria fina, e essa parte ja foi resolvida por visao computacional
classica. A funcao dele e classificar para poupar o olho do humano.

Nota LGPD: diferente de src/utils/audio_summarizer.py, que envia apenas o
TEXTO da transcricao, aqui a IMAGEM do documento do cliente (RG, CNH, conta
com nome e CPF) e enviada a um terceiro. Avalie sua postura de protecao de
dados e o modelo escolhido antes de deixar a revisao ligada. Desligue com
--no-review ou deixando OPENROUTER_API_KEY vazia.
"""
from __future__ import annotations

import base64
import json
import re

import cv2
import requests

from src.config.settings import (
    OPENROUTER_API_KEY,
    OPENROUTER_BASE_URL,
    OPENROUTER_MODEL,
)

LADO_MAXIMO = 1000
STATUS_VALIDOS = ("ok", "suspeito", "ruim")

PROMPT = """Voce esta conferindo o resultado de um "scanify": uma foto de \
documento que foi recortada, endireitada e limpa para ser anexada em processo \
judicial.

Responda SOMENTE com JSON, sem texto em volta, neste formato:
{"status": "ok|suspeito|ruim", "problemas": ["..."], "confianca": 0.0}

Verifique, nesta ordem de gravidade:
1. Algum conteudo foi cortado? Texto, numero ou coluna encostando ou saindo \
pela borda da imagem.
2. Codigo de barras ou QR code apagado, lavado ou incompleto.
3. Documento visivelmente torto ou esticado (proporcao errada).
4. Texto estourado de tanto contraste, ou ilegivel.
5. Sobra de fundo: mesa, pano, toalha, dedo.

Use "ruim" se houver perda de conteudo, "suspeito" para defeito estetico \
relevante, "ok" se estiver aceitavel para juntar ao processo. Escreva os \
problemas em portugues, curtos e concretos."""


def _codificar(caminho: str) -> str | None:
    img = cv2.imread(caminho)
    if img is None:
        return None
    h, w = img.shape[:2]
    escala = LADO_MAXIMO / float(max(h, w))
    if escala < 1.0:
        img = cv2.resize(img, (int(round(w * escala)), int(round(h * escala))),
                         interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        return None
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _sem_revisao(motivo: str = "") -> dict:
    return {"status": "sem revisao",
            "problemas": [motivo] if motivo else [],
            "confianca": 0.0}


def _interpretar(conteudo: str) -> dict:
    """Aceita JSON puro ou embrulhado em bloco markdown."""
    texto = (conteudo or "").strip()
    bloco = re.search(r"```(?:json)?\s*(.*?)```", texto, re.DOTALL)
    if bloco:
        texto = bloco.group(1).strip()
    try:
        dados = json.loads(texto)
    except (ValueError, TypeError):
        return _sem_revisao("resposta do modelo nao era JSON")
    if not isinstance(dados, dict):
        return _sem_revisao("resposta do modelo nao era JSON")

    status = str(dados.get("status", "")).strip().lower()
    if status not in STATUS_VALIDOS:
        status = "suspeito"
    problemas = dados.get("problemas") or []
    if not isinstance(problemas, list):
        problemas = [str(problemas)]
    try:
        confianca = float(dados.get("confianca", 0.0))
    except (TypeError, ValueError):
        confianca = 0.0
    return {"status": status,
            "problemas": [str(p) for p in problemas],
            "confianca": confianca}


def review_image(caminho, post=requests.post, api_key=None, model=None) -> dict:
    chave = OPENROUTER_API_KEY if api_key is None else api_key
    if not chave:
        return _sem_revisao("OPENROUTER_API_KEY nao configurada")

    b64 = _codificar(caminho)
    if b64 is None:
        return _sem_revisao("nao consegui ler a imagem de saida")

    corpo = {
        "model": model or OPENROUTER_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ],
        }],
        "temperature": 0,
    }
    try:
        resp = post(f"{OPENROUTER_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {chave}",
                             "Content-Type": "application/json"},
                    json=corpo, timeout=60)
        resp.raise_for_status()
        conteudo = resp.json()["choices"][0]["message"]["content"]
    except Exception as exc:  # rede, HTTP, formato inesperado
        return _sem_revisao(f"falha na revisao: {exc}")
    return _interpretar(conteudo)
