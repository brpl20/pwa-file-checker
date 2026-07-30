# IMAGE-FIXER Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a persistent listener that watches `IMAGE-FIXER (0000)/<job>/` subfolders, waits 5 minutes of inactivity per job, deterministically fixes images (scan effect) and oversized PDFs (compress/split), then hands off to a headless Claude Code agent that organizes each job's final files per its `PROMPT` file.

**Architecture:** `watchdog`-based observer with a per-job debounce timer feeds ready jobs into a pipeline: deterministic pre-processing (scanify for images, ghostscript for PDF compression, pypdf for splitting) writes non-destructive side files, then `claude -p` runs headless, scoped to the job folder via `--add-dir` and `cwd`, to execute the PROMPT's actual instructions. A report is written per job and posted to the existing N8N webhook. Runs as a `systemd --user` service (`Type=simple`, no timer).

**Tech Stack:** Python 3, `watchdog` (inotify), `pypdf`, `ghostscript` (`gs`, already installed), `claude` CLI (already installed, headless `-p` mode), existing `src.utils.scanify` module.

## Global Constraints

- Debounce window: exactly 300 seconds (`IMAGE_FIXER_DEBOUNCE_SECONDS`), per job, reset on every filesystem event in that job.
- PDF size target: 5MB (`IMAGE_FIXER_PDF_MAX_MB`). PDFs at or under this are left untouched.
- PROMPT file match: filename stem `prompt` (case-insensitive) with extension in `''`, `.txt`, `.md`.
- Pre-processing is **non-destructive**: never overwrite or delete a job's original input files. Scan-effect output goes to a `.image-fixer-scans/` subfolder; PDF compression output goes to a `-comprimido.pdf` sibling file.
- The pipeline never hardcodes "always merge" or "always keep separate" — that decision belongs to the agent, reading the PROMPT.
- Runs as `systemd --user`, `Type=simple`, persistent (no timer unit) — matches the already-running `insync.service` pattern on this machine.
- New dependencies pinned in `requirements.txt`: `watchdog>=4.0`, `pypdf>=4.0`.
- Claude Code headless invocation uses `--permission-mode bypassPermissions` (documented, deliberate trust decision for this single-user machine — see Task 6) with `--tools Read,Write,Edit,Bash` and `--add-dir <job_dir>` to scope file-tool access.

---

### Task 1: Config and dependencies

**Files:**
- Modify: `requirements.txt`
- Modify: `src/config/settings.py`
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces: `IMAGE_FIXER_DIR: Path`, `IMAGE_FIXER_DEBOUNCE_SECONDS: int`, `IMAGE_FIXER_PDF_MAX_MB: int`, `IMAGE_FIXER_PROMPT_STEMS: list[str]`, `IMAGE_FIXER_PROMPT_EXTS: list[str]`, `IMAGE_FIXER_STATE_FILE: str`, `IMAGE_FIXER_REPORT_FILE: str`, `IMAGE_FIXER_SCANS_DIR: str`, `IMAGE_FIXER_IMAGE_EXTENSIONS: list[str]` — all consumed by every later task.

- [ ] **Step 1: Add dependencies to `requirements.txt`**

Append to the end of `requirements.txt`:

```
watchdog>=4.0
pypdf>=4.0
```

- [ ] **Step 2: Install them**

Run: `.venv/bin/pip install -r requirements.txt`
Expected: `watchdog` and `pypdf` install successfully (no compiler errors).

- [ ] **Step 3: Write the failing config test**

Add to `tests/test_settings.py`:

```python
def test_image_fixer_dir_is_under_base_dir():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert settings.IMAGE_FIXER_DIR == settings.BASE_DIR / "IMAGE-FIXER (0000)"


def test_image_fixer_prompt_matching_constants():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert "prompt" in settings.IMAGE_FIXER_PROMPT_STEMS
    assert set(settings.IMAGE_FIXER_PROMPT_EXTS) == {"", ".txt", ".md"}


def test_image_fixer_debounce_and_pdf_limit():
    settings = importlib.reload(importlib.import_module("src.config.settings"))
    assert settings.IMAGE_FIXER_DEBOUNCE_SECONDS == 300
    assert settings.IMAGE_FIXER_PDF_MAX_MB == 5
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_settings.py -k image_fixer -v`
Expected: FAIL with `AttributeError: module 'src.config.settings' has no attribute 'IMAGE_FIXER_DIR'`

- [ ] **Step 5: Add the constants to `src/config/settings.py`**

Insert after the `AUTOREMOVE_DIRS` block (before `# Thresholds`):

```python
# === IMAGE-FIXER (listener + pipeline) ===
IMAGE_FIXER_DIR = BASE_DIR / 'IMAGE-FIXER (0000)'
IMAGE_FIXER_DEBOUNCE_SECONDS = int(os.getenv('IMAGE_FIXER_DEBOUNCE_SECONDS', '300'))
IMAGE_FIXER_PDF_MAX_MB = 5
IMAGE_FIXER_PROMPT_STEMS = ['prompt']
IMAGE_FIXER_PROMPT_EXTS = ['', '.txt', '.md']
IMAGE_FIXER_STATE_FILE = '.image-fixer-state.json'
IMAGE_FIXER_REPORT_FILE = '_RELATORIO-IMAGE-FIXER.md'
IMAGE_FIXER_SCANS_DIR = '.image-fixer-scans'
IMAGE_FIXER_IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp']
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_settings.py -k image_fixer -v`
Expected: PASS (3 tests)

- [ ] **Step 7: Commit**

```bash
git add requirements.txt src/config/settings.py tests/test_settings.py
git commit -m "feat(image-fixer): add config constants and dependencies"
```

---

### Task 2: Package skeleton + idempotency state

**Files:**
- Create: `src/utils/image_fixer/__init__.py`
- Create: `src/utils/image_fixer/state.py`
- Test: `tests/test_image_fixer_state.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_STATE_FILE`, `IMAGE_FIXER_REPORT_FILE`, `IMAGE_FIXER_SCANS_DIR` from `src.config.settings` (Task 1).
- Produces: `state.source_files(job_dir: Path) -> list[Path]`, `state.needs_processing(job_dir: Path) -> bool`, `state.mark_processed(job_dir: Path) -> None`, `state.state_path_for(job_dir: Path) -> Path` — consumed by Task 7 (`pipeline.py`).

- [ ] **Step 1: Create the package**

```bash
mkdir -p src/utils/image_fixer
```

Create `src/utils/image_fixer/__init__.py`:

```python
"""Listener + pipeline que observa IMAGE-FIXER (0000)/<job>/ e organiza cada
job (fotos, PDFs) conforme o PROMPT deixado dentro da pasta."""
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_image_fixer_state.py`:

```python
import json
import time

from src.utils.image_fixer import state


def test_source_files_ignora_arquivos_do_proprio_pipeline(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    (tmp_path / state.IMAGE_FIXER_STATE_FILE).write_text("{}")
    (tmp_path / state.IMAGE_FIXER_REPORT_FILE).write_text("relatorio")
    scans = tmp_path / state.IMAGE_FIXER_SCANS_DIR
    scans.mkdir()
    (scans / "foto.jpg").write_bytes(b"y")

    arquivos = state.source_files(tmp_path)

    assert [p.name for p in arquivos] == ["foto.jpg"]


def test_needs_processing_false_para_pasta_vazia(tmp_path):
    assert state.needs_processing(tmp_path) is False


def test_needs_processing_true_sem_estado_salvo(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    assert state.needs_processing(tmp_path) is True


def test_mark_processed_depois_needs_processing_fica_false(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    assert state.needs_processing(tmp_path) is False


def test_arquivo_novo_depois_de_marcado_volta_a_precisar(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    time.sleep(0.01)
    (tmp_path / "foto2.jpg").write_bytes(b"y")
    assert state.needs_processing(tmp_path) is True


def test_state_file_grava_json_valido(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    conteudo = json.loads(state.state_path_for(tmp_path).read_text())
    assert "last_processed_mtime" in conteudo
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_state.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.state'`

- [ ] **Step 4: Implement `src/utils/image_fixer/state.py`**

```python
"""Marcador de idempotencia por job -- so reprocessa se algo mudou desde a
ultima rodada."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from src.config.settings import (
    IMAGE_FIXER_REPORT_FILE,
    IMAGE_FIXER_SCANS_DIR,
    IMAGE_FIXER_STATE_FILE,
)

OWNED_NAMES = {IMAGE_FIXER_STATE_FILE, IMAGE_FIXER_REPORT_FILE, IMAGE_FIXER_SCANS_DIR}


def state_path_for(job_dir: Path) -> Path:
    return job_dir / IMAGE_FIXER_STATE_FILE


def source_files(job_dir: Path) -> list[Path]:
    """Arquivos que contam como entrada do job -- tudo que o pipeline nao gerou."""
    resultado = []
    for path in job_dir.rglob('*'):
        if not path.is_file():
            continue
        if OWNED_NAMES & set(path.relative_to(job_dir).parts):
            continue
        resultado.append(path)
    return resultado


def _latest_mtime(paths: Iterable[Path]) -> float:
    mtimes = [p.stat().st_mtime for p in paths]
    return max(mtimes) if mtimes else 0.0


def needs_processing(job_dir: Path) -> bool:
    """True se houver arquivo de entrada mais novo que a ultima rodada registrada."""
    arquivos = source_files(job_dir)
    if not arquivos:
        return False
    estado = state_path_for(job_dir)
    if not estado.exists():
        return True
    try:
        ultima = json.loads(estado.read_text(encoding='utf-8'))['last_processed_mtime']
    except (json.JSONDecodeError, KeyError, OSError):
        return True
    return _latest_mtime(arquivos) > ultima


def mark_processed(job_dir: Path) -> None:
    arquivos = source_files(job_dir)
    state_path_for(job_dir).write_text(
        json.dumps({'last_processed_mtime': _latest_mtime(arquivos)}),
        encoding='utf-8',
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_state.py -v`
Expected: PASS (6 tests)

- [ ] **Step 6: Commit**

```bash
git add src/utils/image_fixer/__init__.py src/utils/image_fixer/state.py tests/test_image_fixer_state.py
git commit -m "feat(image-fixer): per-job idempotency state"
```

---

### Task 3: Deterministic image pre-processing

**Files:**
- Create: `src/utils/image_fixer/preprocess.py`
- Test: `tests/test_image_fixer_preprocess.py`

**Interfaces:**
- Consumes: `src.utils.scanify.process(caminho: str, dir_saida: str, revisor=None) -> dict` (existing, returns dict with keys `arquivo`, `saida`, `nivel`, `confianca`); `IMAGE_FIXER_IMAGE_EXTENSIONS`, `IMAGE_FIXER_SCANS_DIR` from settings.
- Produces: `preprocess.scan_images(job_dir: Path) -> list[dict]` — consumed by Task 7 (`pipeline.py`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_preprocess.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_preprocess.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.preprocess'`

- [ ] **Step 3: Implement `src/utils/image_fixer/preprocess.py`**

```python
"""Efeito de scanner nas imagens de um job -- roda antes do agente, e barato
e nao precisa de julgamento."""
from __future__ import annotations

import logging
from pathlib import Path

from src.config.settings import IMAGE_FIXER_IMAGE_EXTENSIONS, IMAGE_FIXER_SCANS_DIR
from src.utils.scanify import process as scanify_process

logger = logging.getLogger(__name__)


def scan_images(job_dir: Path) -> list[dict]:
    """Roda o scanify em toda imagem diretamente dentro de job_dir (nao entra
    em subpastas -- inclusive ignora .image-fixer-scans/ por nao ser arquivo
    no nivel de job_dir). Devolve a lista de dicts que o scanify retorna."""
    out_dir = job_dir / IMAGE_FIXER_SCANS_DIR
    out_dir.mkdir(exist_ok=True)
    resultados = []
    for path in sorted(job_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in IMAGE_FIXER_IMAGE_EXTENSIONS:
            continue
        info = scanify_process(str(path), str(out_dir))
        resultados.append(info)
        if info['nivel'] == 'erro':
            logger.warning(f"scanify falhou em {path.name}: {info.get('mensagem')}")
        else:
            logger.info(f"scanify: {path.name} -> {info['saida']} (nivel={info['nivel']})")
    return resultados
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_preprocess.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/preprocess.py tests/test_image_fixer_preprocess.py
git commit -m "feat(image-fixer): scan-effect pre-processing for job images"
```

---

### Task 4: PDF compression

**Files:**
- Create: `src/utils/image_fixer/pdf_compress.py`
- Test: `tests/test_image_fixer_pdf_compress.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_PDF_MAX_MB` from settings.
- Produces: `pdf_compress.compress_pdf(pdf_path: Path, run_gs=_compress_at) -> dict` with keys `arquivo`, `saida`, `tamanho_final_mb`, `comprimido` — consumed by Task 7 (`pipeline.py`) and Task 5 (receives `saida` as input to `split_pdf` when `comprimido` is `False`). `pdf_compress.compressed_path_for(pdf_path: Path) -> Path`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_pdf_compress.py`:

```python
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB
from src.utils.image_fixer.pdf_compress import compress_pdf, compressed_path_for

_UM_MB = 1024 * 1024


def test_pdf_abaixo_do_limite_nao_e_tocado(tmp_path):
    pdf = tmp_path / "pequeno.pdf"
    pdf.write_bytes(b"0" * _UM_MB)

    info = compress_pdf(pdf)

    assert info["comprimido"] is False
    assert info["saida"] is None
    assert not compressed_path_for(pdf).exists()


def test_pdf_acima_do_limite_comprime_no_primeiro_nivel(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)
    chamadas = []

    def gs_fake(src, dst, dpi):
        chamadas.append(dpi)
        dst.write_bytes(b"0" * _UM_MB)  # 1MB, abaixo do limite

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert chamadas == [72]
    assert info["comprimido"] is True
    assert info["saida"] == str(compressed_path_for(pdf))
    assert pdf.stat().st_size == (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB  # original intacto


def test_pdf_escala_para_o_segundo_nivel_se_o_primeiro_nao_bastar(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)
    chamadas = []

    def gs_fake(src, dst, dpi):
        chamadas.append(dpi)
        tamanho = (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB if dpi == 72 else _UM_MB
        dst.write_bytes(b"0" * tamanho)

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert chamadas == [72, 50]
    assert info["comprimido"] is True


def test_pdf_nao_cabe_nem_no_nivel_mais_agressivo(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        dst.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)  # continua grande

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False
    assert info["saida"] == str(compressed_path_for(pdf))  # melhor tentativa preservada


def test_ghostscript_falhando_nao_derruba_o_pipeline(tmp_path):
    import subprocess

    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        raise subprocess.CalledProcessError(1, "gs", stderr="deu ruim")

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_pdf_compress.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.pdf_compress'`

- [ ] **Step 3: Implement `src/utils/image_fixer/pdf_compress.py`**

```python
"""Compressao de PDF via ghostscript. Nunca sobrescreve o original -- grava
sempre num arquivo '-comprimido.pdf' ao lado."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB

logger = logging.getLogger(__name__)

# do mais conservador (72dpi) ao mais agressivo (50dpi)
_GS_LEVELS = [72, 50]


def _compress_at(src: Path, dst: Path, dpi: int) -> None:
    subprocess.run(
        [
            'gs', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=1.4',
            '-dPDFSETTINGS=/screen', '-dNOPAUSE', '-dQUIET', '-dBATCH',
            '-dDetectDuplicateImages=true', '-dEmbedAllFonts=false',
            '-dSubsetFonts=true', '-dConvertCMYKImagesToRGB=true',
            '-dCompressFonts=true',
            '-dDownsampleColorImages=true', f'-dColorImageResolution={dpi}',
            '-dDownsampleGrayImages=true', f'-dGrayImageResolution={dpi}',
            '-dDownsampleMonoImages=true', f'-dMonoImageResolution={dpi}',
            f'-sOutputFile={dst}', str(src),
        ],
        check=True, capture_output=True, timeout=120,
    )


def compressed_path_for(pdf_path: Path) -> Path:
    return pdf_path.with_name(pdf_path.stem + '-comprimido.pdf')


def compress_pdf(pdf_path: Path, run_gs=_compress_at) -> dict:
    """Comprime pdf_path se estiver acima do limite. Nunca mexe no original.

    run_gs e injetavel para teste -- assinatura (src: Path, dst: Path, dpi: int).
    """
    size_mb = pdf_path.stat().st_size / (1024 * 1024)
    if size_mb <= IMAGE_FIXER_PDF_MAX_MB:
        return {'arquivo': str(pdf_path), 'saida': None,
                'tamanho_final_mb': round(size_mb, 2), 'comprimido': False}

    dst = compressed_path_for(pdf_path)
    final_mb = size_mb
    for dpi in _GS_LEVELS:
        try:
            run_gs(pdf_path, dst, dpi)
        except subprocess.CalledProcessError as e:
            logger.error(f"ghostscript falhou em {pdf_path.name} (dpi={dpi}): {e.stderr}")
            continue
        final_mb = dst.stat().st_size / (1024 * 1024)
        if final_mb <= IMAGE_FIXER_PDF_MAX_MB:
            logger.info(f"{pdf_path.name}: {size_mb:.1f}MB -> {final_mb:.1f}MB (dpi={dpi})")
            break

    coube = final_mb <= IMAGE_FIXER_PDF_MAX_MB
    if not coube:
        logger.warning(
            f"{pdf_path.name}: nao coube em {IMAGE_FIXER_PDF_MAX_MB}MB mesmo comprimido "
            f"({final_mb:.1f}MB)")
    return {'arquivo': str(pdf_path), 'saida': str(dst) if dst.exists() else None,
            'tamanho_final_mb': round(final_mb, 2), 'comprimido': coube}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_pdf_compress.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/pdf_compress.py tests/test_image_fixer_pdf_compress.py
git commit -m "feat(image-fixer): non-destructive PDF compression via ghostscript"
```

---

### Task 5: PDF splitting fallback

**Files:**
- Create: `src/utils/image_fixer/pdf_split.py`
- Test: `tests/test_image_fixer_pdf_split.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_PDF_MAX_MB` from settings; receives the `Path` from `pdf_compress.compress_pdf(...)['saida']` as input (Task 4).
- Produces: `pdf_split.split_pdf(pdf_path: Path) -> list[Path]` — consumed by Task 7 (`pipeline.py`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_pdf_split.py`:

```python
from pypdf import PdfReader, PdfWriter

from src.utils.image_fixer.pdf_split import split_pdf


def _pdf_com_paginas(caminho, n):
    writer = PdfWriter()
    for _ in range(n):
        writer.add_blank_page(width=200, height=200)
    with open(caminho, "wb") as fh:
        writer.write(fh)


def test_split_pdf_divide_em_pelo_menos_duas_partes(tmp_path):
    pdf = tmp_path / "grande.pdf"
    _pdf_com_paginas(pdf, 10)

    partes = split_pdf(pdf)

    assert len(partes) == 2
    assert pdf.exists()
    total_paginas = sum(len(PdfReader(str(p)).pages) for p in partes)
    assert total_paginas == 10
    assert partes[0].name == "grande-parte1-de-2.pdf"
    assert partes[1].name == "grande-parte2-de-2.pdf"


def test_split_pdf_pagina_unica_nao_divide(tmp_path, caplog):
    pdf = tmp_path / "unica.pdf"
    _pdf_com_paginas(pdf, 1)

    with caplog.at_level("WARNING"):
        partes = split_pdf(pdf)

    assert partes == [pdf]
    assert "1 pagina" in caplog.text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_pdf_split.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.pdf_split'`

- [ ] **Step 3: Implement `src/utils/image_fixer/pdf_split.py`**

```python
"""Divide um PDF em partes quando a compressao sozinha nao basta. Nao apaga
o original."""
from __future__ import annotations

import logging
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB

logger = logging.getLogger(__name__)

_MAX_BYTES = IMAGE_FIXER_PDF_MAX_MB * 1024 * 1024


def split_pdf(pdf_path: Path) -> list[Path]:
    """Divide pdf_path em partes de paginas contiguas. Sempre pelo menos 2
    partes quando ha mais de 1 pagina -- esta funcao so e chamada quando a
    compressao ja provou que nao basta."""
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)
    if total_pages <= 1:
        logger.warning(f"{pdf_path.name}: 1 pagina so, nao da pra dividir mais")
        return [pdf_path]

    size = pdf_path.stat().st_size
    n_parts = min(total_pages, max(2, -(-size // _MAX_BYTES)))
    pages_per_part = -(-total_pages // n_parts)
    chunks = [reader.pages[i:i + pages_per_part]
              for i in range(0, total_pages, pages_per_part)]

    partes = []
    for idx, chunk in enumerate(chunks, start=1):
        writer = PdfWriter()
        for page in chunk:
            writer.add_page(page)
        dst = pdf_path.with_name(f"{pdf_path.stem}-parte{idx}-de-{len(chunks)}.pdf")
        with open(dst, 'wb') as fh:
            writer.write(fh)
        partes.append(dst)

    logger.info(f"{pdf_path.name}: dividido em {len(partes)} parte(s)")
    return partes
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_pdf_split.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/pdf_split.py tests/test_image_fixer_pdf_split.py
git commit -m "feat(image-fixer): PDF split fallback when compression isn't enough"
```

---

### Task 6: Claude Code headless agent

**Files:**
- Create: `src/utils/image_fixer/agent.py`
- Test: `tests/test_image_fixer_agent.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_PROMPT_STEMS`, `IMAGE_FIXER_PROMPT_EXTS` from settings.
- Produces: `agent.find_prompt_file(job_dir: Path) -> Path | None`, `agent.build_instructions(job_dir: Path, prompt_text: str, preprocess_summary: str) -> str`, `agent.run_agent(job_dir: Path, instructions: str) -> dict` with keys `sucesso: bool` and either `resultado` (parsed JSON) or `erro` (str) — all consumed by Task 7 (`pipeline.py`).

**Security note (resolves the open risk from the design spec):** the agent runs with `--permission-mode bypassPermissions` so it never blocks waiting for interactive approval (this is an unattended daemon). `--tools Read,Write,Edit,Bash` limits the tool surface (no web access, no subagent spawning), and `--add-dir`/`cwd` scope Read/Write/Edit to the job folder. **Bash itself is not filesystem-sandboxed by Claude Code** — a command inside Bash could act outside the job folder. This is accepted as a deliberate trade-off for a single-user personal machine with no other tenants; do not reuse this pattern on a shared or internet-exposed host without revisiting it.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_agent.py`:

```python
import json
import subprocess
from pathlib import Path

import pytest

from src.utils.image_fixer.agent import build_instructions, find_prompt_file, run_agent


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_agent.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.agent'`

- [ ] **Step 3: Implement `src/utils/image_fixer/agent.py`**

```python
"""Chama o Claude Code headless para organizar um job conforme o PROMPT."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PROMPT_EXTS, IMAGE_FIXER_PROMPT_STEMS

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 600


def find_prompt_file(job_dir: Path) -> Path | None:
    for path in sorted(job_dir.iterdir()):
        if not path.is_file():
            continue
        stem, ext = path.stem.lower(), path.suffix.lower()
        if stem in IMAGE_FIXER_PROMPT_STEMS and ext in IMAGE_FIXER_PROMPT_EXTS:
            return path
    return None


def build_instructions(job_dir: Path, prompt_text: str, preprocess_summary: str) -> str:
    return (
        "Voce esta restrito a esta pasta e so pode organizar arquivos dentro dela.\n"
        "Ignore .image-fixer-state.json, _RELATORIO-IMAGE-FIXER.md e a pasta "
        ".image-fixer-scans -- sao gerados pelo pipeline.\n\n"
        f"Instrucoes do usuario para este job:\n{prompt_text}\n\n"
        f"Pre-processamento ja feito nesta pasta:\n{preprocess_summary}\n\n"
        "Execute o que as instrucoes pedirem (renomear, ordenar, juntar PDFs, "
        "descartar versao que ficou ruim etc.). Ao final, responda em JSON "
        "com um resumo curto do que voce fez."
    )


def run_agent(job_dir: Path, instructions: str) -> dict:
    """Roda `claude -p` restrito a job_dir. Ver nota de seguranca no plano de
    implementacao (Task 6) sobre --permission-mode bypassPermissions."""
    try:
        result = subprocess.run(
            [
                'claude', '-p', instructions,
                '--add-dir', str(job_dir),
                '--tools', 'Read,Write,Edit,Bash',
                '--permission-mode', 'bypassPermissions',
                '--output-format', 'json',
            ],
            cwd=str(job_dir),
            capture_output=True, text=True, timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        logger.error(f"claude -p estourou o timeout em {job_dir}")
        return {'sucesso': False, 'erro': 'timeout'}

    if result.returncode != 0:
        logger.error(f"claude -p falhou em {job_dir}: {result.stderr}")
        return {'sucesso': False, 'erro': result.stderr}

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        logger.error(f"claude -p devolveu saida nao-JSON em {job_dir}")
        return {'sucesso': False, 'erro': 'saida invalida', 'bruto': result.stdout}

    return {'sucesso': True, 'resultado': payload}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_agent.py -v`
Expected: PASS (8 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/agent.py tests/test_image_fixer_agent.py
git commit -m "feat(image-fixer): headless Claude Code agent scoped to job folder"
```

---

### Task 7: Job orchestration (pipeline)

**Files:**
- Create: `src/utils/image_fixer/pipeline.py`
- Test: `tests/test_image_fixer_pipeline.py`

**Interfaces:**
- Consumes: `state.needs_processing`, `state.mark_processed` (Task 2); `preprocess.scan_images` (Task 3); `pdf_compress.compress_pdf` (Task 4); `pdf_split.split_pdf` (Task 5); `agent.find_prompt_file`, `agent.build_instructions`, `agent.run_agent` (Task 6); `IMAGE_FIXER_REPORT_FILE`, `IMAGE_FIXER_PDF_MAX_MB` from settings.
- Produces: `pipeline.process_job(job_dir: Path) -> dict` with key `status` in `{'pulado', 'sem_prompt', 'ok', 'erro_agente'}` and key `job: str` — consumed by Task 9 (`image_fixer_daemon.py`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_pipeline.py`:

```python
import subprocess as sp

from src.config.settings import IMAGE_FIXER_REPORT_FILE
from src.utils.image_fixer import pipeline


def test_process_job_pula_se_nao_precisa_processar(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: False)
    resultado = pipeline.process_job(tmp_path)
    assert resultado == {"job": tmp_path.name, "status": "pulado"}


def test_process_job_pula_se_sem_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: None)
    resultado = pipeline.process_job(tmp_path)
    assert resultado == {"job": tmp_path.name, "status": "sem_prompt"}


def test_process_job_fluxo_completo_grava_relatorio_e_marca_estado(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("junte tudo")

    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    marcados = []
    monkeypatch.setattr(
        pipeline.state, "mark_processed", lambda job_dir: marcados.append(job_dir))

    resultado = pipeline.process_job(tmp_path)

    assert resultado["status"] == "ok"
    assert marcados == [tmp_path]
    assert (tmp_path / IMAGE_FIXER_REPORT_FILE).exists()


def test_process_job_sem_pdfs_nao_chama_compressao(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("ok")
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    chamadas = []
    monkeypatch.setattr(pipeline, "compress_pdf", lambda p: chamadas.append(p))
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(tmp_path)

    assert chamadas == []


def test_process_job_pdf_nao_comprimido_e_dividido(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("ok")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "compress_pdf",
        lambda p: {"arquivo": str(p), "saida": str(p) + "-comprimido.pdf",
                   "tamanho_final_mb": 9.0, "comprimido": False})
    partes_chamadas = []
    monkeypatch.setattr(
        pipeline, "split_pdf",
        lambda p: partes_chamadas.append(p) or [p])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    resultado = pipeline.process_job(tmp_path)

    assert len(partes_chamadas) == 1
    assert resultado["pdf_results"][0]["partes"] == [str(partes_chamadas[0])]


def test_post_webhook_retorna_true_em_2xx(monkeypatch):
    def fake_run(cmd, **kwargs):
        return sp.CompletedProcess(cmd, 0, stdout="corpo200", stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    ok = pipeline._post_webhook(
        {"job": "x", "status": "ok", "scan_results": [], "pdf_results": [],
         "agent_result": {"sucesso": True}})
    assert ok is True


def test_post_webhook_retorna_false_em_erro(monkeypatch):
    def fake_run(cmd, **kwargs):
        return sp.CompletedProcess(cmd, 0, stdout="corpo500", stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    ok = pipeline._post_webhook(
        {"job": "x", "status": "ok", "scan_results": [], "pdf_results": [],
         "agent_result": {"sucesso": True}})
    assert ok is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.pipeline'`

- [ ] **Step 3: Implement `src/utils/image_fixer/pipeline.py`**

```python
"""Orquestra um job do IMAGE-FIXER: pre-processamento -> agente -> relatorio
-> webhook. Idempotente via src.utils.image_fixer.state."""
from __future__ import annotations

import json
import logging
import subprocess
import tempfile
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB, IMAGE_FIXER_REPORT_FILE
from src.utils.image_fixer import state
from src.utils.image_fixer.agent import build_instructions, find_prompt_file, run_agent
from src.utils.image_fixer.pdf_compress import compress_pdf
from src.utils.image_fixer.pdf_split import split_pdf
from src.utils.image_fixer.preprocess import scan_images

logger = logging.getLogger(__name__)

N8N_WEBHOOK_URL = "https://n8n.srv921079.hstgr.cloud/webhook/b657fab8-c7ff-4a0c-90cc-0b49ce9a7411"


def _preprocess_summary(scan_results: list[dict], pdf_results: list[dict]) -> str:
    linhas = []
    for r in scan_results:
        linhas.append(f"- imagem {Path(r['arquivo']).name}: nivel={r['nivel']}, "
                       f"saida={r.get('saida')}")
    for r in pdf_results:
        if r['comprimido']:
            linhas.append(f"- pdf {Path(r['arquivo']).name}: comprimido para "
                           f"{r['tamanho_final_mb']}MB em {r['saida']}")
        elif r.get('partes'):
            linhas.append(f"- pdf {Path(r['arquivo']).name}: nao coube em "
                           f"{IMAGE_FIXER_PDF_MAX_MB}MB mesmo comprimido, "
                           f"dividido em {len(r['partes'])} partes")
    return "\n".join(linhas) if linhas else "(nada precisou de pre-processamento)"


def process_job(job_dir: Path) -> dict:
    if not state.needs_processing(job_dir):
        logger.info(f"{job_dir.name}: nada novo, pulando")
        return {'job': job_dir.name, 'status': 'pulado'}

    prompt_file = find_prompt_file(job_dir)
    if prompt_file is None:
        logger.warning(f"{job_dir.name}: sem arquivo PROMPT, pulando")
        return {'job': job_dir.name, 'status': 'sem_prompt'}

    scan_results = scan_images(job_dir)

    pdf_results = []
    for pdf_path in sorted(job_dir.glob('*.pdf')):
        info = compress_pdf(pdf_path)
        if info['saida'] and not info['comprimido']:
            partes = split_pdf(Path(info['saida']))
            info['partes'] = [str(p) for p in partes]
        pdf_results.append(info)

    prompt_text = prompt_file.read_text(encoding='utf-8')
    summary = _preprocess_summary(scan_results, pdf_results)
    instructions = build_instructions(job_dir, prompt_text, summary)
    agent_result = run_agent(job_dir, instructions)

    report = {
        'job': job_dir.name,
        'status': 'ok' if agent_result['sucesso'] else 'erro_agente',
        'scan_results': scan_results,
        'pdf_results': pdf_results,
        'agent_result': agent_result,
    }
    _write_report(job_dir, report)
    _post_webhook(report)
    state.mark_processed(job_dir)
    return report


def _write_report(job_dir: Path, report: dict) -> None:
    linhas = [f"# IMAGE-FIXER — {report['job']}", "", f"Status: {report['status']}", ""]
    for r in report['scan_results']:
        linhas.append(f"- imagem {Path(r['arquivo']).name}: nivel={r['nivel']}")
    for r in report['pdf_results']:
        extra = f", partes={len(r['partes'])}" if 'partes' in r else ""
        linhas.append(f"- pdf {Path(r['arquivo']).name}: comprimido={r['comprimido']}{extra}")
    if report['agent_result']['sucesso']:
        linhas.append("\nAgente concluiu com sucesso.")
    else:
        linhas.append(f"\nAgente falhou: {report['agent_result'].get('erro')}")
    (job_dir / IMAGE_FIXER_REPORT_FILE).write_text("\n".join(linhas), encoding='utf-8')


def _post_webhook(report: dict) -> bool:
    """POST do resumo pro N8N -- mesmo padrao de cron_runner.py/audio_daily_runner.py."""
    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            json.dump(report, f, ensure_ascii=False, default=str)
            tmp_path = f.name
        result = subprocess.run(
            ['curl', '-s', '-w', '%{http_code}', '-X', 'POST',
             '-H', 'Content-Type: application/json',
             '-d', f'@{tmp_path}', '--max-time', '30', N8N_WEBHOOK_URL],
            capture_output=True, text=True, timeout=35,
        )
        status_code = result.stdout[-3:] if len(result.stdout) >= 3 else '000'
        if result.returncode == 0 and status_code.startswith('2'):
            logger.info(f"Webhook POST ok: HTTP {status_code}")
            return True
        logger.error(f"Webhook POST falhou: HTTP {status_code}, stderr={result.stderr}")
        return False
    except Exception as e:
        logger.error(f"Webhook POST falhou: {e}")
        return False
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_pipeline.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/pipeline.py tests/test_image_fixer_pipeline.py
git commit -m "feat(image-fixer): job orchestration, report, webhook"
```

---

### Task 8: Watcher with per-job debounce

**Files:**
- Create: `src/utils/image_fixer/watcher.py`
- Test: `tests/test_image_fixer_watcher.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_DIR`, `IMAGE_FIXER_DEBOUNCE_SECONDS`, `IMAGE_FIXER_STATE_FILE`, `IMAGE_FIXER_REPORT_FILE`, `IMAGE_FIXER_SCANS_DIR` from settings.
- Produces: `watcher.job_root_for(event_path: str) -> Path | None`, `watcher.is_owned_path(event_path: str) -> bool`, `watcher.DebouncedJobHandler(on_ready, debounce_seconds=IMAGE_FIXER_DEBOUNCE_SECONDS)`, `watcher.start_watching(on_ready) -> watchdog.observers.Observer` — consumed by Task 9 (`image_fixer_daemon.py`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_watcher.py`:

```python
import threading
import time

from src.utils.image_fixer import watcher


def test_job_root_for_mapeia_caminho_aninhado_para_filho_direto(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    evento = str(tmp_path / "job-x" / "sub" / "arquivo.jpg")
    assert watcher.job_root_for(evento) == tmp_path / "job-x"


def test_job_root_for_none_fora_da_base(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    assert watcher.job_root_for("/outro/lugar/arquivo.jpg") is None


def test_job_root_for_none_para_nome_de_topo_proprio_do_pipeline(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-scans"})
    evento = str(tmp_path / ".image-fixer-scans" / "foto.jpg")
    assert watcher.job_root_for(evento) is None


def test_is_owned_path_true_para_arquivo_de_estado(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-state.json"})
    evento = str(tmp_path / "job-x" / ".image-fixer-state.json")
    assert watcher.is_owned_path(evento) is True


def test_is_owned_path_false_para_arquivo_normal(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-state.json"})
    evento = str(tmp_path / "job-x" / "foto.jpg")
    assert watcher.is_owned_path(evento) is False


def test_debounced_handler_dispara_apos_periodo_de_silencio(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", set())
    chamado = threading.Event()
    jobs_recebidos = []

    def on_ready(job_dir):
        jobs_recebidos.append(job_dir)
        chamado.set()

    handler = watcher.DebouncedJobHandler(on_ready, debounce_seconds=0.05)
    handler._handle(str(tmp_path / "job-x" / "foto.jpg"))

    assert chamado.wait(timeout=1.0)
    assert jobs_recebidos == [tmp_path / "job-x"]


def test_debounced_handler_reinicia_o_timer_a_cada_evento(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", set())
    chamadas = []

    handler = watcher.DebouncedJobHandler(chamadas.append, debounce_seconds=0.1)
    handler._handle(str(tmp_path / "job-x" / "a.jpg"))
    time.sleep(0.06)
    handler._handle(str(tmp_path / "job-x" / "b.jpg"))  # reinicia antes dos 0.1s originais vencerem
    time.sleep(0.06)
    assert chamadas == []  # ainda nao passou 0.1s desde o segundo evento

    time.sleep(0.1)
    assert chamadas == [tmp_path / "job-x"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_watcher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.image_fixer.watcher'`

- [ ] **Step 3: Implement `src/utils/image_fixer/watcher.py`**

```python
"""Observer + debounce por job: so processa depois de N segundos sem novidade."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from src.config.settings import (
    IMAGE_FIXER_DEBOUNCE_SECONDS,
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_REPORT_FILE,
    IMAGE_FIXER_SCANS_DIR,
    IMAGE_FIXER_STATE_FILE,
)

logger = logging.getLogger(__name__)

_OWNED_NAMES = {IMAGE_FIXER_STATE_FILE, IMAGE_FIXER_REPORT_FILE, IMAGE_FIXER_SCANS_DIR}


def job_root_for(event_path: str) -> Path | None:
    """Mapeia o caminho de um evento para a subpasta de job (filho direto de
    IMAGE_FIXER_DIR). None se o evento for na propria IMAGE_FIXER_DIR, fora
    dela, ou num nome de topo que o pipeline possui."""
    path = Path(event_path)
    try:
        rel = path.relative_to(IMAGE_FIXER_DIR)
    except ValueError:
        return None
    if not rel.parts:
        return None
    if rel.parts[0] in _OWNED_NAMES:
        return None
    return IMAGE_FIXER_DIR / rel.parts[0]


def is_owned_path(event_path: str) -> bool:
    """True se o evento veio de arquivo/pasta que o proprio pipeline gera."""
    path = Path(event_path)
    try:
        rel = path.relative_to(IMAGE_FIXER_DIR)
    except ValueError:
        return False
    return bool(_OWNED_NAMES & set(rel.parts))


class DebouncedJobHandler(FileSystemEventHandler):
    """Reinicia um temporizador por job a cada evento; dispara on_ready(job_dir)
    quando um job fica debounce_seconds sem novidade."""

    def __init__(self, on_ready, debounce_seconds: float = IMAGE_FIXER_DEBOUNCE_SECONDS):
        self._on_ready = on_ready
        self._debounce_seconds = debounce_seconds
        self._timers: dict[Path, threading.Timer] = {}
        self._lock = threading.Lock()

    def _handle(self, event_path: str) -> None:
        if is_owned_path(event_path):
            return
        job_dir = job_root_for(event_path)
        if job_dir is None:
            return
        with self._lock:
            existente = self._timers.get(job_dir)
            if existente is not None:
                existente.cancel()
            timer = threading.Timer(self._debounce_seconds, self._fire, args=(job_dir,))
            timer.daemon = True
            self._timers[job_dir] = timer
            timer.start()

    def _fire(self, job_dir: Path) -> None:
        with self._lock:
            self._timers.pop(job_dir, None)
        self._on_ready(job_dir)

    def on_created(self, event):
        self._handle(event.src_path)

    def on_modified(self, event):
        self._handle(event.src_path)

    def on_moved(self, event):
        self._handle(event.dest_path)


def start_watching(on_ready) -> Observer:
    """Sobe o observer recursivo em IMAGE_FIXER_DIR. Quem chamar deve chamar
    .stop() e .join() no Observer devolvido ao encerrar."""
    IMAGE_FIXER_DIR.mkdir(parents=True, exist_ok=True)
    handler = DebouncedJobHandler(on_ready)
    observer = Observer()
    observer.schedule(handler, str(IMAGE_FIXER_DIR), recursive=True)
    observer.start()
    logger.info(f"Observando {IMAGE_FIXER_DIR} (debounce={IMAGE_FIXER_DEBOUNCE_SECONDS}s)")
    return observer
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_watcher.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/watcher.py tests/test_image_fixer_watcher.py
git commit -m "feat(image-fixer): watchdog observer with per-job debounce"
```

---

### Task 9: Daemon entrypoint

**Files:**
- Create: `image_fixer_daemon.py`
- Test: `tests/test_image_fixer_daemon.py`

**Interfaces:**
- Consumes: `watcher.start_watching(on_ready)` (Task 8), `pipeline.process_job(job_dir)` (Task 7), `src.config.settings.validate_paths()`.
- Produces: `_on_job_ready(job_dir: Path) -> None`, `_stop(signum, frame) -> None`, `main() -> None` — this is the process entrypoint, nothing downstream consumes it in-process.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_image_fixer_daemon.py` (matches the existing `tests/test_scanify_cli.py`
pattern of importing a root-level script directly — no `sys.path` needed, pytest runs from
the repo root):

```python
import image_fixer_daemon as daemon


def test_on_job_ready_nao_propaga_excecao_do_pipeline(monkeypatch, tmp_path):
    def explode(job_dir):
        raise RuntimeError("falhou feio")

    monkeypatch.setattr(daemon, "process_job", explode)
    daemon._on_job_ready(tmp_path)  # nao deve levantar


def test_on_job_ready_chama_process_job_com_o_job_dir(monkeypatch, tmp_path):
    recebido = []
    monkeypatch.setattr(
        daemon, "process_job",
        lambda job_dir: recebido.append(job_dir) or {"job": job_dir.name, "status": "ok"})
    daemon._on_job_ready(tmp_path)
    assert recebido == [tmp_path]


def test_stop_desliga_a_flag_de_execucao():
    daemon._running = True
    daemon._stop(None, None)
    assert daemon._running is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_image_fixer_daemon.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'image_fixer_daemon'`

- [ ] **Step 3: Implement `image_fixer_daemon.py`**

```python
#!/usr/bin/env python3
"""Daemon persistente do IMAGE-FIXER: observa IMAGE_FIXER_DIR e processa jobs
com debounce de 5 minutos. Roda para sempre (systemd --user, Type=simple).
"""
import logging
import signal
import sys
import time
from pathlib import Path

script_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(script_dir))

from src.config.settings import validate_paths  # noqa: E402
from src.utils.image_fixer.pipeline import process_job  # noqa: E402
from src.utils.image_fixer.watcher import start_watching  # noqa: E402

LOG_FILE = script_dir / "image_fixer_daemon.log"
logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logging.getLogger().addHandler(logging.StreamHandler(sys.stdout))
logger = logging.getLogger(__name__)

_running = True


def _stop(signum, frame):
    global _running
    logger.info("Sinal de parada recebido, encerrando...")
    _running = False


def _on_job_ready(job_dir: Path) -> None:
    logger.info(f"Job pronto para processar: {job_dir.name}")
    try:
        report = process_job(job_dir)
        logger.info(f"Job {job_dir.name}: status={report['status']}")
    except Exception:
        logger.exception(f"Falha processando job {job_dir.name}")


def main() -> None:
    validate_paths()
    logger.info("=== IMAGE-FIXER daemon iniciado ===")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    observer = start_watching(_on_job_ready)
    try:
        while _running:
            time.sleep(1)
    finally:
        observer.stop()
        observer.join()
        logger.info("=== IMAGE-FIXER daemon encerrado ===")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_image_fixer_daemon.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add image_fixer_daemon.py tests/test_image_fixer_daemon.py
git commit -m "feat(image-fixer): persistent daemon entrypoint"
```

---

### Task 10: systemd service and docs

**Files:**
- Create: `~/.config/systemd/user/pwa-image-fixer.service` (outside the repo — matches how the other two services are deployed on this machine)
- Modify: `README.md`

**Interfaces:** none (deployment/docs task, nothing else depends on this).

- [ ] **Step 1: Create the systemd unit**

```bash
cat > ~/.config/systemd/user/pwa-image-fixer.service <<'EOF'
[Unit]
Description=PWA IMAGE-FIXER — persistent watcher for IMAGE-FIXER (0000)/<job>/
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/brpl/code/pwa-file-checker
ExecStart=/home/brpl/code/pwa-file-checker/.venv/bin/python /home/brpl/code/pwa-file-checker/image_fixer_daemon.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
```

- [ ] **Step 2: Reload systemd and enable the service**

Run: `systemctl --user daemon-reload && systemctl --user enable --now pwa-image-fixer.service`
Expected: no error output.

- [ ] **Step 3: Verify it's running**

Run: `systemctl --user status pwa-image-fixer.service`
Expected: `Active: active (running)`, and `image_fixer_daemon.log` shows `=== IMAGE-FIXER daemon iniciado ===`.

- [ ] **Step 4: Document it in README.md**

Add a new section to `README.md`, right after the existing "Audio Daily Runner" section (before "Configuração geral"):

```markdown
## IMAGE-FIXER (listener persistente de documentos)

Observa `BASE_DIR/IMAGE-FIXER (0000)/<job>/`. Cada subpasta é um job
independente: o usuário solta fotos/PDFs e um arquivo `PROMPT` (ou
`prompt.txt`/`prompt.md`) dizendo o que fazer. Depois de 5 minutos sem
nenhuma mudança naquele job, o pipeline roda:

1. Fotos ganham efeito de scanner (`scanify`), gravado em
   `.image-fixer-scans/` — original nunca é tocado.
2. PDFs acima de 5MB são comprimidos via ghostscript; se não couber, são
   divididos em partes.
3. O `claude` CLI roda em modo headless, restrito à pasta do job, e executa
   de fato o que o PROMPT pediu (renomear, ordenar, juntar).
4. Um relatório é gravado em `_RELATORIO-IMAGE-FIXER.md` dentro do job e um
   resumo é postado no mesmo webhook N8N dos outros runners.

Processo persistente (não é cron) — roda como serviço systemd sempre de pé.

### Comandos úteis

```bash
# Rodar manualmente em primeiro plano (Ctrl+C para parar)
.venv/bin/python image_fixer_daemon.py

# Serviço
systemctl --user status pwa-image-fixer.service
systemctl --user restart pwa-image-fixer.service
tail -f image_fixer_daemon.log
```
```

- [ ] **Step 5: Commit the docs change**

```bash
git add README.md
git commit -m "docs: document IMAGE-FIXER daemon and systemd service"
```

---

## Post-implementation checklist

- [ ] Run the full test suite once: `.venv/bin/pytest -v` — all IMAGE-FIXER tests plus existing scanify/settings tests pass.
- [ ] Create the actual `IMAGE-FIXER (0000)` folder under `BASE_DIR` if it doesn't exist yet (the daemon creates it on startup via `start_watching`, but confirm it landed at `/home/brpl/odd/IMAGE-FIXER (0000)`).
- [ ] Drop a test job (one photo + a `PROMPT.txt` saying something simple like "renomeie para doc-final.jpg") into a subfolder and confirm end-to-end: wait 5 minutes, check `image_fixer_daemon.log`, check the job folder for `_RELATORIO-IMAGE-FIXER.md` and the agent's actual file changes.
