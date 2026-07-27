# Scanify Genérico — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fazer o `scanify` recortar e limpar qualquer documento fotografado (boleto, A4, RG/CNH) sem esticar, sem cortar conteúdo e sem apagar QR/código de barras, sinalizando ao humano os casos duvidosos.

**Architecture:** Três detectores independentes geram quadriláteros candidatos; uma pontuação puramente geométrica escolhe o melhor e produz uma confiança; a confiança seleciona um de três níveis de recorte (perspectiva completa / endireitar+cortar caixa / só limpar). A limpeza perde a máscara `dark` que destruía blocos escuros. No fim, o Claude classifica o resultado via OpenRouter para poupar o olho do humano.

**Tech Stack:** Python 3.13, OpenCV (headless), NumPy, requests, pytest. LLM via OpenRouter, reusando `src/config/settings.py`.

**Spec:** `docs/superpowers/specs/2026-07-27-scanify-generico-design.md`

## Global Constraints

- Python puro e portável. **Nada de framework Apple** — Linux é alvo (o projeto usa systemd timers).
- Dependências novas: `opencv-python-headless>=4.9` e `numpy>=1.26`. `headless` porque não há GUI e o alvo é execução por systemd.
- Imports de configuração seguem o padrão do projeto: `from src.config.settings import ...`.
- Comentários, docstrings e mensagens de CLI em português, seguindo o código existente.
- Mensagens de commit em português, sem acentos (padrão do histórico do repositório).
- Nenhuma função pode levantar exceção não tratada por foto ruim: um arquivo problemático vira um resultado marcado, nunca um crash que derruba o lote.
- Ordem canônica de cantos em todo o código: `[topo-esquerdo, topo-direito, base-direita, base-esquerda]`. A recuperação de proporção (Task 2) usa uma ordem **diferente** internamente e converte na entrada — ver a nota naquela task.
- Rodar os testes com `.venv/bin/python -m pytest` se o venv existir; caso contrário `python3 -m pytest`.

---

### Task 1: Empacotamento e validação geométrica de quadriláteros

Cria o pacote e a regra que sozinha teria barrado o bug de hoje: rejeitar quad com canto fora da imagem.

**Files:**
- Modify: `requirements.txt`
- Create: `src/utils/scanify/__init__.py`
- Create: `src/utils/scanify/geometry.py`
- Create: `tests/__init__.py`
- Test: `tests/test_scanify_geometry.py`

**Interfaces:**
- Consumes: nada
- Produces:
  - `order_points(pts) -> np.ndarray` shape (4,2) float32, ordem `[TL, TR, BR, BL]`
  - `polygon_area(quad) -> float`
  - `quad_is_valid(quad, img_shape) -> bool`

- [ ] **Step 1: Adicionar as dependências**

Acrescentar ao final de `requirements.txt`:

```
opencv-python-headless>=4.9
numpy>=1.26
```

- [ ] **Step 2: Instalar as dependências**

Run: `.venv/bin/python -m pip install -r requirements.txt` (ou `python3 -m pip install -r requirements.txt`)
Expected: instala `opencv-python-headless` e `numpy` sem erro.

- [ ] **Step 3: Escrever o teste que falha**

Criar `tests/__init__.py` vazio e `tests/test_scanify_geometry.py`:

```python
import numpy as np

from src.utils.scanify.geometry import order_points, polygon_area, quad_is_valid


def test_order_points_ordena_no_sentido_horario():
    bagunca = np.array([[10, 200], [190, 10], [10, 10], [190, 200]], dtype="float32")
    q = order_points(bagunca)
    assert np.allclose(q[0], [10, 10])    # topo-esquerdo
    assert np.allclose(q[1], [190, 10])   # topo-direito
    assert np.allclose(q[2], [190, 200])  # base-direita
    assert np.allclose(q[3], [10, 200])   # base-esquerda


def test_polygon_area_de_retangulo():
    q = np.array([[0, 0], [100, 0], [100, 50], [0, 50]], dtype="float32")
    assert abs(polygon_area(q) - 5000.0) < 1e-6


def test_quad_com_canto_fora_da_imagem_e_rejeitado():
    """Regressao: o find_page antigo devolveu x=-62 numa imagem de 900px."""
    quad = np.array([[-62.3, 88.6], [707.8, 37.4],
                     [805.3, 1504.1], [35.2, 1555.2]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False


def test_quad_bom_e_aceito():
    quad = np.array([[118.8, 81.2], [712.5, 56.2],
                     [806.2, 1506.2], [112.5, 1518.8]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is True


def test_quad_pequeno_demais_e_rejeitado():
    quad = np.array([[10, 10], [100, 10], [100, 100], [10, 100]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False


def test_quad_nao_convexo_e_rejeitado():
    quad = np.array([[100, 100], [800, 100], [400, 400], [100, 1400]], dtype="float32")
    assert quad_is_valid(quad, (1600, 900)) is False
```

- [ ] **Step 4: Rodar o teste e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_geometry.py -v`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.utils.scanify'`

- [ ] **Step 5: Implementar `geometry.py`**

Criar `src/utils/scanify/__init__.py` vazio (será preenchido na Task 5) e `src/utils/scanify/geometry.py`:

```python
"""Geometria de quadrilateros: ordenacao, area, validacao."""
from __future__ import annotations

import numpy as np

# Tolerancia para o canto sair da moldura, como fracao do lado da imagem.
MARGEM_FRAC = 0.02
AREA_MIN_FRAC = 0.15
AREA_MAX_FRAC = 0.99


def order_points(pts) -> np.ndarray:
    """Ordena 4 pontos em [topo-esq, topo-dir, base-dir, base-esq]."""
    pts = np.asarray(pts, dtype="float32").reshape(4, 2)
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    d = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(d)]
    rect[3] = pts[np.argmax(d)]
    return rect


def polygon_area(quad) -> float:
    """Area pelo laco do sapateiro (shoelace)."""
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    x, y = q[:, 0], q[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _e_convexo(quad) -> bool:
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    sinais = []
    for i in range(4):
        a, b, c = q[i], q[(i + 1) % 4], q[(i + 2) % 4]
        cruz = np.cross(b - a, c - b)
        sinais.append(cruz > 0)
    return all(sinais) or not any(sinais)


def quad_is_valid(quad, img_shape) -> bool:
    """Rejeicao dura: cantos fora da moldura, area implausivel ou nao convexo."""
    h, w = img_shape[:2]
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    mx, my = MARGEM_FRAC * w, MARGEM_FRAC * h
    if q[:, 0].min() < -mx or q[:, 0].max() > w + mx:
        return False
    if q[:, 1].min() < -my or q[:, 1].max() > h + my:
        return False
    frac = polygon_area(q) / float(w * h)
    if frac < AREA_MIN_FRAC or frac > AREA_MAX_FRAC:
        return False
    return _e_convexo(q)
```

- [ ] **Step 6: Rodar o teste e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_geometry.py -v`
Expected: 6 passed

- [ ] **Step 7: Commit**

```bash
git add requirements.txt src/utils/scanify/ tests/
git commit -m "feat(scanify): validacao geometrica de quadrilateros

Rejeita quad com canto fora da moldura, area implausivel ou nao convexo.
Essa regra sozinha barra o bug do find_page antigo (canto em x=-62).
Adiciona opencv-headless e numpy ao requirements, que faltavam."
```

---

### Task 2: Recuperação da proporção real (Zhang & He)

Elimina a proporção A4 fixa, causa do documento esticado 35%.

**Files:**
- Modify: `src/utils/scanify/geometry.py`
- Test: `tests/test_scanify_geometry.py`

**Interfaces:**
- Consumes: `order_points` (Task 1)
- Produces: `recover_aspect_ratio(quad, img_shape, limites=(0.4, 3.0)) -> float` — devolve **largura/altura** do retângulo real

**Nota crítica sobre ordem de cantos:** o artigo usa `m1`=TL, `m2`=TR, `m3`=base-**esquerda**, `m4`=base-**direita**. A ordem canônica do projeto é `[TL, TR, BR, BL]`, ou seja `m3 = quad[3]` e `m4 = quad[2]`. Trocar os dois inverte a razão silenciosamente e ninguém percebe.

- [ ] **Step 1: Escrever o teste que falha**

Acrescentar a `tests/test_scanify_geometry.py`:

```python
import cv2

from src.utils.scanify.geometry import recover_aspect_ratio


def _projetar(razao_wh, angulos, f, tamanho):
    """Projeta um retangulo 3D de razao conhecida com ponto principal no centro."""
    w, h = razao_wh, 1.0
    pts3d = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0],
                      [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], dtype="float64")
    rvec = np.array(angulos, dtype="float64")
    tvec = np.array([0.0, 0.0, 4.0])
    K = np.array([[f, 0, tamanho[0] / 2.0],
                  [0, f, tamanho[1] / 2.0],
                  [0, 0, 1.0]])
    proj, _ = cv2.projectPoints(pts3d, rvec, tvec, K, None)
    return proj.reshape(4, 2).astype("float32")


def test_recupera_proporcao_de_boleto_inclinado():
    razao = 0.525  # boleto estreito: largura/altura
    quad = _projetar(razao, (0.30, -0.20, 0.05), 1200.0, (900, 1600))
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - razao) / razao < 0.05


def test_recupera_proporcao_de_a4_inclinado():
    razao = 210.0 / 297.0
    quad = _projetar(razao, (-0.25, 0.18, -0.04), 1400.0, (900, 1600))
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - razao) / razao < 0.05


def test_recupera_proporcao_de_documento_paisagem():
    razao = 85.6 / 54.0  # cartao tipo CNH
    quad = _projetar(razao, (0.20, 0.22, 0.02), 1300.0, (1600, 900))
    obtida = recover_aspect_ratio(quad, (900, 1600))
    assert abs(obtida - razao) / razao < 0.05


def test_quad_frontal_degenerado_cai_no_fallback_sem_explodir():
    """Sem perspectiva, f^2 <= 0 e o calculo e instavel: usa a razao projetada."""
    quad = np.array([[100, 100], [700, 100], [700, 1300], [100, 1300]],
                    dtype="float32")
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert abs(obtida - 0.5) < 0.05


def test_proporcao_e_limitada_aos_extremos():
    quad = np.array([[100, 100], [110, 100], [110, 1500], [100, 1500]],
                    dtype="float32")
    obtida = recover_aspect_ratio(quad, (1600, 900))
    assert obtida >= 0.4
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_geometry.py -k proporcao -v`
Expected: FAIL com `ImportError: cannot import name 'recover_aspect_ratio'`

- [ ] **Step 3: Implementar a recuperação de proporção**

Acrescentar a `src/utils/scanify/geometry.py`:

```python
def _razao_projetada(q) -> float:
    """Fallback: media dos lados projetados. Ignora a perspectiva."""
    topo = np.linalg.norm(q[1] - q[0])
    base = np.linalg.norm(q[2] - q[3])
    esq = np.linalg.norm(q[3] - q[0])
    dir_ = np.linalg.norm(q[2] - q[1])
    largura = (topo + base) / 2.0
    altura = (esq + dir_) / 2.0
    return float(largura / altura) if altura > 1e-9 else 1.0


def _limitar(v, limites) -> float:
    lo, hi = limites
    return float(min(max(v, lo), hi))


def recover_aspect_ratio(quad, img_shape, limites=(0.4, 3.0)) -> float:
    """Razao largura/altura real do retangulo (Zhang & He, 2003).

    Recupera a distancia focal a partir dos 4 cantos projetados, assumindo o
    ponto principal no centro da imagem, e daí a proporcao verdadeira.
    Cai no fallback projetado quando a configuracao e degenerada.
    """
    h, w = img_shape[:2]
    q = np.asarray(quad, dtype="float64").reshape(4, 2)
    u0, v0 = w / 2.0, h / 2.0
    fallback = _razao_projetada(q)

    # Ordem do artigo: m3 e a base-ESQUERDA e m4 a base-DIREITA.
    m1 = np.array([q[0][0], q[0][1], 1.0])
    m2 = np.array([q[1][0], q[1][1], 1.0])
    m3 = np.array([q[3][0], q[3][1], 1.0])
    m4 = np.array([q[2][0], q[2][1], 1.0])

    den_k2 = np.dot(np.cross(m2, m4), m3)
    den_k3 = np.dot(np.cross(m3, m4), m2)
    if abs(den_k2) < 1e-9 or abs(den_k3) < 1e-9:
        return _limitar(fallback, limites)

    k2 = np.dot(np.cross(m1, m4), m3) / den_k2
    k3 = np.dot(np.cross(m1, m4), m2) / den_k3
    n2 = k2 * m2 - m1
    n3 = k3 * m3 - m1
    if abs(n2[2]) < 1e-9 or abs(n3[2]) < 1e-9:
        return _limitar(fallback, limites)

    f2 = -1.0 / (n2[2] * n3[2]) * (
        (n2[0] - n2[2] * u0) * (n3[0] - n3[2] * u0)
        + (n2[1] - n2[2] * v0) * (n3[1] - n3[2] * v0)
    )
    if not np.isfinite(f2) or f2 <= 0:
        return _limitar(fallback, limites)

    f = float(np.sqrt(f2))
    A = np.array([[f, 0.0, u0], [0.0, f, v0], [0.0, 0.0, 1.0]])
    A_inv = np.linalg.inv(A)
    razao = np.linalg.norm(A_inv @ n2) / np.linalg.norm(A_inv @ n3)
    if not np.isfinite(razao) or razao <= 0:
        return _limitar(fallback, limites)
    return _limitar(float(razao), limites)
```

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_geometry.py -v`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add src/utils/scanify/geometry.py tests/test_scanify_geometry.py
git commit -m "feat(scanify): recupera proporcao real do documento

Zhang & He 2003: estima a focal pelos 4 cantos projetados e daí a razao
largura/altura verdadeira, com fallback para a razao projetada quando a
configuracao e degenerada. Substitui a proporcao A4 fixa, que esticava
boleto em 35% e empurrava conteudo para fora da pagina."
```

---

### Task 3: Limpeza que não destrói blocos escuros

Mata a máscara `dark`, que apagou 77.6% do QR do PIX.

**Files:**
- Create: `src/utils/scanify/enhance.py`
- Test: `tests/test_scanify_enhance.py`

**Interfaces:**
- Consumes: nada
- Produces: `scan_effect(img, strength=1.35, ponto_branco=238, borda=0) -> np.ndarray` (BGR uint8)

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_scanify_enhance.py`:

```python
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
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_enhance.py -v`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.utils.scanify.enhance'`

- [ ] **Step 3: Implementar `enhance.py`**

```python
"""Efeito de scanner: nivela iluminacao e reforca o traco.

Sem a mascara `dark` da versao antiga: ela existia para tapar sujeira de um
recorte ruim e, de quebra, apagava QR, codigo de barras e foto 3x4.
"""
from __future__ import annotations

import cv2
import numpy as np

# Divisor da largura para o kernel do fechamento morfologico.
KERNEL_FRAC = 15
# O fundo estimado nunca cai abaixo desta fracao do nivel do papel. Impede que
# regioes escuras grandes (foto de RG) sejam normalizadas ate o branco.
PISO_FUNDO_FRAC = 0.5


def _fundo(gray: np.ndarray) -> np.ndarray:
    """Estima a iluminacao por fechamento morfologico (filtro de maximo).

    O medianBlur da versao antiga devolvia preto dentro de um bloco preto
    grande; o fechamento devolve o nivel do papel ao redor, preservando o bloco.
    """
    k = max(31, (gray.shape[1] // KERNEL_FRAC) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    fundo = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel).astype(np.float32)
    papel = float(np.percentile(gray, 90))
    return np.clip(fundo, max(1.0, PISO_FUNDO_FRAC * papel), None)


def scan_effect(img, strength=1.35, ponto_branco=238, borda=0) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    fundo = _fundo(gray)

    norm = img.astype(np.float32) / fundo[:, :, None]
    norm = np.clip(norm * 255.0, 0, 255)
    # Ponto branco: elimina sombra leve e vazamento do verso sem apagar
    # logos em cinza-claro.
    norm = np.clip(norm * (255.0 / ponto_branco), 0, 255)

    out = 255.0 - np.clip((255.0 - norm) * strength, 0, 255)
    out = np.clip(out, 0, 255).astype(np.uint8)

    desfoque = cv2.GaussianBlur(out, (0, 0), 1.0)
    out = cv2.addWeighted(out, 1.4, desfoque, -0.4, 0)

    if borda > 0:
        m = int(borda)
        out = cv2.copyMakeBorder(out[m:-m, m:-m], m, m, m, m,
                                 cv2.BORDER_CONSTANT, value=(255, 255, 255))
    return out
```

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_enhance.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/utils/scanify/enhance.py tests/test_scanify_enhance.py
git commit -m "feat(scanify): limpeza que preserva QR e codigo de barras

Remove a mascara `dark`, que classificava bloco preto denso como mesa e
pintava de branco (77.6% do QR do PIX apagado no scan.jpeg). Troca o
medianBlur por fechamento morfologico com piso, que estima a iluminacao
sem engolir regioes escuras grandes."
```

---

### Task 4: Detecção multi-candidato com pontuação

Substitui o palpite único do Otsu por três estratégias pontuadas.

**Files:**
- Create: `src/utils/scanify/detect.py`
- Test: `tests/test_scanify_detect.py`

**Interfaces:**
- Consumes: `order_points`, `polygon_area`, `quad_is_valid` (Task 1)
- Produces: `best_quad(bgr) -> tuple[np.ndarray | None, float]` — quad em coordenadas da imagem original e confiança 0–1

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_scanify_detect.py`:

```python
import cv2
import numpy as np

from src.utils.scanify.detect import best_quad


def _cena(fundo_bgr, quad_pts, tamanho=(1200, 800)):
    """Documento branco sobre um fundo, com texto falso para dar gradiente."""
    w, h = tamanho
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = fundo_bgr
    cv2.fillConvexPoly(img, quad_pts.astype(np.int32), (245, 245, 245))
    for i in range(6):
        y = int(quad_pts[:, 1].min() + 60 + i * 45)
        x0 = int(quad_pts[:, 0].min() + 40)
        x1 = int(quad_pts[:, 0].max() - 40)
        cv2.line(img, (x0, y), (x1, y), (40, 40, 40), 5)
    return img


def _erro_medio(quad, esperado):
    return float(np.mean(np.linalg.norm(np.asarray(quad) - esperado, axis=1)))


def test_detecta_documento_sobre_fundo_escuro():
    esperado = np.array([[180, 120], [1010, 150], [990, 690], [200, 660]],
                        dtype="float32")
    img = _cena((35, 30, 28), esperado)
    quad, conf = best_quad(img)
    assert quad is not None
    assert conf > 0.45
    assert _erro_medio(quad, esperado) < 25


def test_detecta_documento_sobre_toalha_colorida():
    """O canal de saturacao e o que separa papel de pano colorido."""
    esperado = np.array([[200, 140], [980, 130], [1000, 680], [190, 670]],
                        dtype="float32")
    img = _cena((60, 90, 200), esperado)   # toalha alaranjada e clara
    ruido = np.random.RandomState(0).randint(-18, 18, img.shape, dtype=int)
    img = np.clip(img.astype(int) + ruido, 0, 255).astype(np.uint8)
    quad, conf = best_quad(img)
    assert quad is not None
    assert conf > 0.45
    assert _erro_medio(quad, esperado) < 40


def test_imagem_sem_documento_nao_inventa_quad():
    ruido = np.random.RandomState(1).randint(0, 255, (800, 1200, 3), dtype=np.uint8)
    quad, conf = best_quad(ruido)
    assert quad is None or conf < 0.45


def test_confianca_fica_entre_zero_e_um():
    esperado = np.array([[180, 120], [1010, 150], [990, 690], [200, 660]],
                        dtype="float32")
    quad, conf = best_quad(_cena((35, 30, 28), esperado))
    assert 0.0 <= conf <= 1.0
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_detect.py -v`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.utils.scanify.detect'`

- [ ] **Step 3: Implementar `detect.py`**

```python
"""Geracao e pontuacao de quadrilateros candidatos.

Tres estrategias independentes, porque nenhuma cobre todos os fundos que
clientes usam para fotografar documento.
"""
from __future__ import annotations

import cv2
import numpy as np

from .geometry import order_points, polygon_area, quad_is_valid

LADO_TRABALHO = 1000
PESOS = {"angulos": 0.35, "borda": 0.30, "preenchimento": 0.20, "area": 0.15}


def _reduzir(img):
    h, w = img.shape[:2]
    escala = LADO_TRABALHO / float(max(h, w))
    if escala >= 1.0:
        return img, 1.0
    novo = (int(round(w * escala)), int(round(h * escala)))
    return cv2.resize(img, novo, interpolation=cv2.INTER_AREA), escala


def _quads_da_mascara(mask):
    """Devolve pares (quad, contorno) dos maiores componentes da mascara."""
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    contornos, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_SIMPLE)
    saida = []
    for c in sorted(contornos, key=cv2.contourArea, reverse=True)[:3]:
        if cv2.contourArea(c) < 100:
            continue
        peri = cv2.arcLength(c, True)
        aprox = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(aprox) == 4:
            saida.append((order_points(aprox.reshape(4, 2)), c))
        # minAreaRect sempre entra como alternativa: cobre contorno recortado.
        saida.append((order_points(cv2.boxPoints(cv2.minAreaRect(c))), c))
    return saida


def candidatos_otsu(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return _quads_da_mascara(th)


def candidatos_saturacao(bgr):
    """Papel e despigmentado e claro; toalha, madeira e pano sao coloridos."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    s_inv = cv2.bitwise_not(hsv[:, :, 1])
    v = hsv[:, :, 2]
    _, th_s = cv2.threshold(cv2.GaussianBlur(s_inv, (5, 5), 0), 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, th_v = cv2.threshold(cv2.GaussianBlur(v, (5, 5), 0), 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return _quads_da_mascara(cv2.bitwise_and(th_s, th_v))


def candidatos_bordas(bgr):
    """Cobre documento claro sobre fundo claro, onde limiarizar falha."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bordas = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    bordas = cv2.dilate(bordas, np.ones((5, 5), np.uint8))
    return _quads_da_mascara(bordas)


def _nota_angulos(q):
    notas = []
    for i in range(4):
        a, b, c = q[(i - 1) % 4], q[i], q[(i + 1) % 4]
        v1, v2 = a - b, c - b
        cos = np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
        ang = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
        notas.append(max(0.0, 1.0 - abs(ang - 90.0) / 45.0))
    return float(np.mean(notas))


def _nota_borda(q, grad):
    mask = np.zeros(grad.shape, np.uint8)
    cv2.polylines(mask, [q.astype(np.int32)], True, 255, 3)
    vals = grad[mask > 0]
    if vals.size == 0:
        return 0.0
    return float(np.clip(vals.mean() / 64.0, 0.0, 1.0))


def _nota_preenchimento(q, contorno):
    area_q = polygon_area(q)
    if area_q <= 0:
        return 0.0
    return float(np.clip(cv2.contourArea(contorno) / area_q, 0.0, 1.0))


def _nota_area(q, shape):
    frac = polygon_area(q) / float(shape[0] * shape[1])
    if frac < 0.30:
        return float(frac / 0.30)
    if frac > 0.90:
        return float(max(0.0, (1.0 - frac) / 0.10))
    return 1.0


def pontuar(q, contorno, shape, grad):
    return float(
        PESOS["angulos"] * _nota_angulos(q)
        + PESOS["borda"] * _nota_borda(q, grad)
        + PESOS["preenchimento"] * _nota_preenchimento(q, contorno)
        + PESOS["area"] * _nota_area(q, shape)
    )


def best_quad(bgr):
    """Melhor quadrilatero e sua confianca, em coordenadas da imagem original."""
    trabalho, escala = _reduzir(bgr)
    gray = cv2.cvtColor(trabalho, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)

    melhor, melhor_nota = None, 0.0
    for gerar in (candidatos_otsu, candidatos_saturacao, candidatos_bordas):
        try:
            candidatos = gerar(trabalho)
        except cv2.error:
            continue
        for q, contorno in candidatos:
            if not quad_is_valid(q, trabalho.shape):
                continue
            nota = pontuar(q, contorno, trabalho.shape, grad)
            if nota > melhor_nota:
                melhor, melhor_nota = q, nota

    if melhor is None:
        return None, 0.0
    if escala != 1.0:
        melhor = melhor / escala
    return melhor.astype("float32"), melhor_nota
```

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_detect.py -v`
Expected: 4 passed

Se `test_detecta_documento_sobre_toalha_colorida` falhar por pouco, verifique que `candidatos_saturacao` está sendo alcançado — depure com `print` das notas de cada estratégia antes de mexer nos pesos. Não afrouxe os limiares dos testes.

- [ ] **Step 5: Commit**

```bash
git add src/utils/scanify/detect.py tests/test_scanify_detect.py
git commit -m "feat(scanify): deteccao multi-candidato com pontuacao geometrica

Tres estrategias (Otsu, saturacao, bordas) geram candidatos; a pontuacao
por angulos, suporte de borda, preenchimento e area escolhe o melhor e
produz a confianca que decide o nivel de recorte. O canal de saturacao e
o que separa papel de toalha e pano colorido."
```

---

### Task 5: Escada de três níveis e orquestração

Amarra tudo: confiança alta corta com perspectiva, média endireita e corta a caixa, baixa só limpa.

**Files:**
- Create: `src/utils/scanify/pipeline.py`
- Modify: `src/utils/scanify/__init__.py`
- Test: `tests/test_scanify_pipeline.py`

**Interfaces:**
- Consumes: `best_quad` (Task 4), `recover_aspect_ratio` (Task 2), `scan_effect` (Task 3)
- Produces:
  - `process(caminho, dir_saida, revisor=None) -> dict` com chaves `arquivo`, `saida`, `nivel` (`"alto"|"medio"|"baixo"|"erro"`), `confianca`, e opcionalmente `revisao` e `mensagem`
  - Constantes `LIMIAR_ALTO = 0.75`, `LIMIAR_MEDIO = 0.45`
  - Reexport em `__init__.py`: `from .pipeline import process`

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_scanify_pipeline.py`:

```python
import cv2
import numpy as np

from src.utils.scanify.pipeline import process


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
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_pipeline.py -v`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.utils.scanify.pipeline'`

- [ ] **Step 3: Implementar `pipeline.py`**

```python
"""Orquestracao: escolhe o nivel de recorte pela confianca e aplica a limpeza.

O principio e degradar com seguranca. Um recorte conservador que deixa sobrar
um pouco de mesa e aceitavel; um recorte agressivo que corta uma coluna de
valores e vai para o PROJUDI nao e.
"""
from __future__ import annotations

import os

import cv2
import numpy as np

from .detect import best_quad
from .enhance import scan_effect
from .geometry import recover_aspect_ratio

LIMIAR_ALTO = 0.75
LIMIAR_MEDIO = 0.45
LARGURA_MINIMA = 600


def _encolher(quad, frac=0.005):
    """Recua os cantos 0.5% em direcao ao centro.

    Evita a franja escura da propria borda do papel entrar no resultado. E
    fracao pequena o bastante para nao comer conteudo: documento sempre tem
    margem maior que isso.
    """
    centro = quad.mean(axis=0)
    return (centro + (quad - centro) * (1.0 - frac)).astype("float32")


def _corrigir_perspectiva(img, quad):
    quad = _encolher(quad)
    razao = recover_aspect_ratio(quad, img.shape)  # largura/altura
    largura = max(
        float(np.linalg.norm(quad[1] - quad[0])),
        float(np.linalg.norm(quad[2] - quad[3])),
    )
    out_w = max(LARGURA_MINIMA, int(round(largura)))
    out_h = max(LARGURA_MINIMA, int(round(out_w / razao)))
    dst = np.array([[0, 0], [out_w - 1, 0],
                    [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
    M = cv2.getPerspectiveTransform(quad.astype("float32"), dst)
    return cv2.warpPerspective(img, M, (out_w, out_h), flags=cv2.INTER_CUBIC)


def _angulo_de_inclinacao(quad):
    """Angulo do lado superior, robusto entre versoes do OpenCV."""
    v = (quad[1] - quad[0]) + (quad[2] - quad[3])
    return float(np.degrees(np.arctan2(v[1], v[0])))


def _endireitar_e_cortar(img, quad):
    """Nivel medio: tira o fundo sem arriscar esticar o documento."""
    h, w = img.shape[:2]
    centro = (float(quad[:, 0].mean()), float(quad[:, 1].mean()))
    M = cv2.getRotationMatrix2D(centro, _angulo_de_inclinacao(quad), 1.0)
    rot = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC,
                         borderValue=(255, 255, 255))
    pts = cv2.transform(quad.reshape(-1, 1, 2).astype("float32"), M).reshape(-1, 2)
    x0 = max(0, int(np.floor(pts[:, 0].min())))
    x1 = min(w, int(np.ceil(pts[:, 0].max())))
    y0 = max(0, int(np.floor(pts[:, 1].min())))
    y1 = min(h, int(np.ceil(pts[:, 1].max())))
    if x1 - x0 < 50 or y1 - y0 < 50:
        return img
    return rot[y0:y1, x0:x1]


def process(caminho, dir_saida, revisor=None) -> dict:
    """Processa uma foto e devolve o registro do que foi feito."""
    img = cv2.imread(caminho)
    if img is None:
        return {"arquivo": caminho, "saida": None, "nivel": "erro",
                "confianca": 0.0, "mensagem": "nao consegui abrir o arquivo"}

    try:
        quad, confianca = best_quad(img)
    except cv2.error:
        quad, confianca = None, 0.0

    if quad is not None and confianca >= LIMIAR_ALTO:
        nivel, base, borda = "alto", _corrigir_perspectiva(img, quad), 0
    elif quad is not None and confianca >= LIMIAR_MEDIO:
        nivel, base = "medio", _endireitar_e_cortar(img, quad)
        borda = max(4, base.shape[0] // 200)
    else:
        nivel, base = "baixo", img
        borda = max(4, img.shape[0] // 200)

    resultado = scan_effect(base, borda=borda)
    nome = os.path.splitext(os.path.basename(caminho))[0] + ".jpg"
    saida = os.path.join(dir_saida, nome)
    cv2.imwrite(saida, resultado, [cv2.IMWRITE_JPEG_QUALITY, 92])

    info = {"arquivo": caminho, "saida": saida, "nivel": nivel,
            "confianca": round(float(confianca), 3)}
    if revisor is not None:
        info["revisao"] = revisor(saida)
    return info
```

Substituir o conteúdo de `src/utils/scanify/__init__.py` por:

```python
"""Transforma foto de documento em imagem com aparencia de escaneado."""
from .pipeline import LIMIAR_ALTO, LIMIAR_MEDIO, process

__all__ = ["process", "LIMIAR_ALTO", "LIMIAR_MEDIO"]
```

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_pipeline.py -v`
Expected: 5 passed

- [ ] **Step 5: Rodar a suíte inteira**

Run: `.venv/bin/python -m pytest tests/ -v`
Expected: 24 passed (6 + 5 + 4 + 4 + 5)

- [ ] **Step 6: Commit**

```bash
git add src/utils/scanify/pipeline.py src/utils/scanify/__init__.py tests/test_scanify_pipeline.py
git commit -m "feat(scanify): escada de tres niveis de recorte pela confianca

Confianca alta corrige perspectiva com a proporcao real; media endireita e
corta a caixa envolvente, tirando o fundo sem risco de esticar; baixa so
limpa e marca para conferencia. Arquivo ilegivel vira registro de erro, nunca
excecao que derruba o lote."
```

---

### Task 6: Revisão pelo Claude via OpenRouter

Classifica o resultado para o humano saber quais dos 10 do dia merecem atenção.

**Files:**
- Create: `src/utils/scanify/review.py`
- Test: `tests/test_scanify_review.py`

**Interfaces:**
- Consumes: nada dos módulos anteriores (recebe um caminho de arquivo)
- Produces: `review_image(caminho, post=requests.post, api_key=None, model=None) -> dict` com chaves `status` (`"ok"|"suspeito"|"ruim"|"sem revisao"`), `problemas` (lista de str), `confianca` (float)

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_scanify_review.py`:

```python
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
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_review.py -v`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.utils.scanify.review'`

- [ ] **Step 3: Implementar `review.py`**

```python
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
    texto = conteudo.strip()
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
```

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_review.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/utils/scanify/review.py tests/test_scanify_review.py
git commit -m "feat(scanify): revisao do resultado pelo Claude via OpenRouter

Classifica a saida em ok/suspeito/ruim para o humano saber quais conferir.
Degrada em silencio sem chave de API ou com falha de rede: a revisao nunca
bloqueia a saida. Inclui nota LGPD - aqui vai a IMAGEM do documento a um
terceiro, exposicao maior que a do transcript do audio_summarizer."
```

---

### Task 7: CLI, relatório e aposentadoria do script antigo

**Files:**
- Modify: `scanify.py` (substituição completa do conteúdo atual)
- Modify: `README.md`
- Test: `tests/test_scanify_cli.py`

**Interfaces:**
- Consumes: `process` (Task 5), `review_image` (Task 6)
- Produces: `main(argv) -> int` e o arquivo `relatorio.json` no diretório de saída

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_scanify_cli.py`:

```python
import json

import cv2
import numpy as np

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
    import pytest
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
```

- [ ] **Step 2: Rodar e confirmar que falha**

Run: `.venv/bin/python -m pytest tests/test_scanify_cli.py -v`
Expected: FAIL com `AttributeError: module 'scanify' has no attribute 'main'`

- [ ] **Step 3: Substituir `scanify.py` inteiro**

```python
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
```

Nota: `parser.error` levanta `SystemExit(2)` em vez de retornar — por isso o teste do Step 1 usa `pytest.raises(SystemExit)`.

- [ ] **Step 4: Rodar e confirmar que passa**

Run: `.venv/bin/python -m pytest tests/test_scanify_cli.py -v`
Expected: 4 passed

- [ ] **Step 5: Rodar a suíte inteira**

Run: `.venv/bin/python -m pytest tests/ -v`
Expected: 34 passed (24 + 6 da Task 6 + 4 desta)

- [ ] **Step 6: Validar na foto real**

Run: `.venv/bin/python scanify.py /tmp/scanify-check scan.jpeg --no-review`
Expected: `nivel=alto` ou `nivel=medio`. Abra `/tmp/scanify-check/scan.jpg` e confirme visualmente:
- o QR do PIX está presente e legível
- o código de barras está íntegro
- a coluna da direita (`ESGOTO`, `44,0`, `SANEPAR(R$`) aparece inteira
- o documento não está esticado na horizontal

- [ ] **Step 7: Documentar no README**

Acrescentar ao `README.md`, antes da seção de agendamento:

```markdown
## Scanify — foto de documento com cara de escaneado

Recorta, endireita e limpa fotos de documentos (boleto, A4, RG/CNH) para
anexar no PROJUDI. A proporcao e recuperada da propria foto, nao assumida.

```bash
.venv/bin/python scanify.py <dir_saida> <foto> [<foto> ...] [--no-review]
```

O resultado sai com um nivel de confianca:

| Nivel | O que foi feito |
|---|---|
| `alto` | perspectiva corrigida com a proporcao real do documento |
| `medio` | apenas endireitado e cortado na caixa envolvente |
| `baixo` | sem recorte, so limpeza — **confira esse a mao** |

Com a revisao ligada (padrao), o Claude classifica cada saida em
`ok` / `suspeito` / `ruim` e o veredito vai para `relatorio.json` no
diretorio de saida.

> **LGPD:** a revisao envia a IMAGEM do documento para o OpenRouter. Use
> `--no-review` para processar sem enviar nada a terceiros.
```

- [ ] **Step 8: Commit**

```bash
git add scanify.py tests/test_scanify_cli.py README.md
git commit -m "feat(scanify): CLI com relatorio e nivel de confianca por foto

Substitui o script antigo por um involucro fino sobre src/utils/scanify.
Grava relatorio.json com nivel, confianca e veredito da revisao. Arquivo
quebrado nao derruba o lote: vira registro de erro e o codigo de saida 1.
Documenta o uso e a nota LGPD no README."
```

---

## Verificação final

- [ ] `.venv/bin/python -m pytest tests/ -v` → 34 passed
- [ ] `.venv/bin/python scanify.py /tmp/scanify-check scan.jpeg --no-review` roda sem erro
- [ ] Inspeção visual de `/tmp/scanify-check/scan.jpg`: QR vivo, código de barras íntegro, coluna da direita inteira, sem esticamento
- [ ] `git log --oneline` mostra 7 commits, um por task
