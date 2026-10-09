"""Regressao das dividas de configuracao.

Antes: importar settings rodava validate_paths() como efeito colateral, entao
qualquer coisa que so quisesse OPENROUTER_* (o scanify, por exemplo) imprimia
"Path validation error" apontando para a pasta OneDrive de outra maquina.
"""
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent


def test_importar_settings_nao_imprime_nada():
    """O import tem que ser silencioso, mesmo com BASE_DIR inexistente."""
    saida = subprocess.run(
        [sys.executable, "-c", "import src.config.settings"],
        cwd=str(RAIZ), capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "BASE_DIR": "/nao/existe/em/lugar/nenhum"},
    )
    assert saida.returncode == 0, saida.stderr
    assert saida.stdout == ""
    assert saida.stderr == ""


def test_importar_scanify_nao_valida_pastas_de_trabalho():
    """O scanify so precisa das chaves do OpenRouter, nao do BASE_DIR."""
    saida = subprocess.run(
        [sys.executable, "-c", "import src.utils.scanify.review"],
        cwd=str(RAIZ), capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "BASE_DIR": "/nao/existe/em/lugar/nenhum"},
    )
    assert saida.returncode == 0, saida.stderr
    assert "validation" not in (saida.stdout + saida.stderr).lower()


def test_validate_paths_explica_o_que_fazer(monkeypatch):
    monkeypatch.setenv("BASE_DIR", "/nao/existe/em/lugar/nenhum")
    settings = importlib.reload(
        importlib.import_module("src.config.settings"))
    with pytest.raises(FileNotFoundError) as exc:
        settings.validate_paths()
    mensagem = str(exc.value)
    assert "BASE_DIR" in mensagem
    assert ".env" in mensagem


def test_base_dir_expande_til(monkeypatch):
    """BASE_DIR=~/algo no .env tem que virar caminho absoluto."""
    monkeypatch.setenv("BASE_DIR", "~/pasta-de-teste")
    settings = importlib.reload(
        importlib.import_module("src.config.settings"))
    assert settings.BASE_DIR.is_absolute()
    assert "~" not in str(settings.BASE_DIR)


def test_base_dir_padrao_nao_aponta_para_maquina_de_ninguem(monkeypatch):
    """O default antigo era a pasta OneDrive de outro usuario."""
    monkeypatch.delenv("BASE_DIR", raising=False)
    settings = importlib.reload(
        importlib.import_module("src.config.settings"))
    assert not settings.BASE_DIR.exists()
    assert "/Users/" not in str(settings.BASE_DIR)


def test_image_fixer_dir_fica_dentro_dos_ativos():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert settings.ATIVOS_DIR == settings.BASE_DIR / "AA --- ATIVOS ESCRITORIO"
    assert settings.IMAGE_FIXER_DIR == settings.ATIVOS_DIR / "IMAGE-FIXER (0000)"


def test_image_fixer_prompt_matching_constants():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert "prompt" in settings.IMAGE_FIXER_PROMPT_STEMS
    assert set(settings.IMAGE_FIXER_PROMPT_EXTS) == {"", ".txt", ".md"}


def test_image_fixer_debounce_and_pdf_limit():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert settings.IMAGE_FIXER_DEBOUNCE_SECONDS == 300
    assert settings.IMAGE_FIXER_PDF_MAX_MB == 5
