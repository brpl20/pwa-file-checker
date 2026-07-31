import json
import subprocess
from pathlib import Path

import pytest

from src.utils.image_fixer.agent import (
    build_instructions,
    find_prompt_file,
    result_summary,
    run_agent,
)

# Payloads copiados da saida real de
# `claude -p ... --output-format json --permission-mode bypassPermissions`
# (campos irrelevantes -- usage, modelUsage, session_id -- omitidos).
PAYLOAD_SUCESSO = {
    "is_error": False,
    "num_turns": 1,
    "stop_reason": "end_turn",
    "terminal_reason": "completed",
    "subtype": "success",
    "api_error_status": None,
    "result": "OK",
    "type": "result",
    "duration_ms": 1835,
}

PAYLOAD_COM_ERRO = {
    "is_error": True,
    "num_turns": 2,
    "stop_reason": "tool_use",
    "terminal_reason": "max_turns",
    "subtype": "error_max_turns",
    "errors": ["Reached maximum number of turns (1)"],
    "type": "result",
    "duration_ms": 9674,
}


@pytest.mark.parametrize("nome", ["PROMPT", "prompt.txt", "Prompt.md"])
def test_find_prompt_file_reconhece_variacoes(tmp_path, nome):
    (tmp_path / nome).write_text("faca algo")
    assert find_prompt_file(tmp_path) == tmp_path / nome


def test_find_prompt_file_none_quando_ausente(tmp_path):
    (tmp_path / "notas.txt").write_text("nao e prompt")
    assert find_prompt_file(tmp_path) is None


def test_build_instructions_inclui_prompt_e_resumo():
    texto = build_instructions(
        Path("/job"), "junte tudo em ordem", "- imagem a.jpg: nivel=alto")
    assert "junte tudo em ordem" in texto
    assert "nivel=alto" in texto


def test_build_instructions_renamer_menciona_lote_e_stat():
    texto = build_instructions(
        Path("/job"), "2026.07.NF (numero).(tomador)", "(nada)", is_renamer=True)
    assert "RENOMEACAO EM LOTE" in texto
    assert "stat" in texto


def test_build_instructions_sem_renamer_nao_menciona_lote():
    texto = build_instructions(
        Path("/job"), "junte tudo em ordem", "(nada)")
    assert "RENOMEACAO EM LOTE" not in texto


def test_run_agent_parseia_saida_json(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True}), stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado == {"sucesso": True, "resultado": {"ok": True}}


def test_run_agent_restringe_add_dir_a_pasta_do_job(monkeypatch, tmp_path):
    capturado = {}

    def fake_run(cmd, **kwargs):
        capturado["cmd"] = cmd
        capturado["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    run_agent(tmp_path, "instrucoes")

    idx = capturado["cmd"].index("--add-dir")
    assert capturado["cmd"][idx + 1] == str(tmp_path)
    assert capturado["cwd"] == str(tmp_path)


def test_run_agent_marca_falha_em_returncode_nao_zero(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="deu ruim")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado["sucesso"] is False
    assert "deu ruim" in resultado["erro"]


def test_run_agent_marca_falha_em_timeout(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 600)

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado == {"sucesso": False, "erro": "timeout"}


def test_run_agent_marca_falha_em_json_invalido(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="isso nao e json", stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado["sucesso"] is False
    assert resultado["erro"] == "saida invalida"


def test_run_agent_sucesso_com_payload_real_de_sucesso(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(PAYLOAD_SUCESSO), stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")

    assert resultado == {"sucesso": True, "resultado": PAYLOAD_SUCESSO}


def test_run_agent_marca_falha_quando_o_payload_diz_erro_apesar_do_exit_zero(
        monkeypatch, tmp_path):
    """Exit code 0 + JSON valido nao significa que a rodada deu certo: o proprio
    payload traz is_error/subtype."""
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(PAYLOAD_COM_ERRO), stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")

    assert resultado["sucesso"] is False
    assert "error_max_turns" in resultado["erro"]
    assert "Reached maximum number of turns" in resultado["erro"]
    assert resultado["resultado"] == PAYLOAD_COM_ERRO


def test_run_agent_marca_falha_com_is_error_sem_subtype_de_erro(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 0,
            stdout=json.dumps({"is_error": True, "type": "result",
                               "result": "API Error: 500"}),
            stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")

    assert resultado["sucesso"] is False
    assert "API Error: 500" in resultado["erro"]


def test_run_agent_usa_o_payload_quando_o_exit_nao_e_zero_e_o_stderr_esta_vazio(
        monkeypatch, tmp_path):
    """Foi o que o CLI real fez em error_max_turns: exit 1, stderr vazio, motivo
    so no JSON."""
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 1, stdout=json.dumps(PAYLOAD_COM_ERRO), stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")

    assert resultado["sucesso"] is False
    assert "error_max_turns" in resultado["erro"]


def test_result_summary_devolve_o_texto_do_agente():
    assert result_summary({"sucesso": True, "resultado": PAYLOAD_SUCESSO}) == "OK"


def test_result_summary_vazio_quando_nao_ha_texto():
    assert result_summary({"sucesso": False, "erro": "timeout"}) == ""
    assert result_summary({"sucesso": True, "resultado": {}}) == ""
