#!/usr/bin/env python3
"""Transforma foto de documento em imagem com aparencia de escaneado.

Detecta o documento, recorta conforme a confianca da deteccao e uniformiza a
iluminacao. Funciona com boleto, folha A4 e documento de identidade -- a
proporcao e recuperada da propria foto, nao assumida.

Uso:
    python scanify.py <dir_saida> <foto> [<foto> ...] [--no-review]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.utils.scanify import process  # noqa: E402

SIMBOLO = {"ok": "[OK]", "suspeito": "[?]", "ruim": "[!]",
           "sem revisao": "[-]"}


def _resumo(info: dict) -> str:
    if info["nivel"] == "erro":
        return f"ERRO: {info.get('mensagem', 'falhou')}"
    partes = [f"nivel={info['nivel']}", f"confianca={info['confianca']:.2f}"]
    revisao = info.get("revisao")
    if revisao:
        marca = SIMBOLO.get(revisao["status"], "[?]")
        partes.append(f"{marca} {revisao['status']}")
        for problema in revisao.get("problemas", [])[:3]:
            partes.append(f"\n    - {problema}")
    return " ".join(partes)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Deixa foto de documento com aparencia de escaneado.")
    parser.add_argument("dir_saida", help="diretorio onde gravar os resultados")
    parser.add_argument("fotos", nargs="*", help="fotos a processar")
    parser.add_argument("--no-review", action="store_true",
                        help="nao envia o resultado para revisao do Claude")
    args = parser.parse_args(argv)

    if not args.fotos:
        parser.error("informe pelo menos uma foto")

    revisor = None
    if not args.no_review:
        from src.utils.scanify.review import review_image
        revisor = review_image

    os.makedirs(args.dir_saida, exist_ok=True)
    relatorio, houve_erro = [], False
    for foto in args.fotos:
        info = process(foto, args.dir_saida, revisor=revisor)
        relatorio.append(info)
        if info["nivel"] == "erro":
            houve_erro = True
        print(f"{os.path.basename(foto)}: {_resumo(info)}")

    caminho_relatorio = os.path.join(args.dir_saida, "relatorio.json")
    with open(caminho_relatorio, "w", encoding="utf-8") as fh:
        json.dump(relatorio, fh, ensure_ascii=False, indent=2)
    print(f"\nRelatorio: {caminho_relatorio}")

    return 1 if houve_erro else 0


if __name__ == "__main__":
    raise SystemExit(main())
