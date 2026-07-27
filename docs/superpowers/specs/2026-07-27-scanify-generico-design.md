# Scanify genérico — design

**Data:** 2026-07-27
**Status:** aprovado, pronto para plano de implementação

## Problema

O `scanify.py` atual só funciona bem para folhas A4 fotografadas em condições boas. Rodando na
conta da Sanepar (`scan.jpeg`), produziu um resultado **pior que o original**:

| Defeito | Causa | Evidência medida |
|---|---|---|
| Documento esticado ~35% na horizontal, coluna direita cortada fora da página | `warp_to_a4` força proporção A4 (1.414) | quad detectado tem proporção 1.905 |
| QR do PIX e código de barras apagados | máscara `bg_gray < 110` classifica blocos pretos densos como "mesa" e pinta de branco | 77.6% da região do QR foi mascarada |
| Texto torto, manchas pretas na borda esquerda | `find_page` incluiu sombra da mesa no contorno | canto superior-esquerdo em `x = −62` (fora da imagem) |

Além disso, `opencv` e `numpy` não constam no `requirements.txt`, apesar de `scanify.py`
importar `cv2` — o script não roda numa instalação limpa do projeto.

## Contexto de uso

- **Documentos:** contas/boletos (tiras estreitas), folhas A4 (contratos, petições) e documentos
  de identidade (RG, CNH — pequenos, plastificados, com foto colorida e orientação paisagem).
  Proporção varia de ~0.63 a ~2.4. **Proporção fixa é inviável.**
- **Objetivo:** melhorar o aspecto de fotos ruins que clientes enviam, para anexar no PROJUDI.
  Não é OCR, não exige fidelidade de cor. "Melhorar um pouco" é suficiente.
- **Recorte é requisito central**, não opcional: o excesso (toalha de mesa, pano, fundo
  estranho) precisa sair.
- **Volume:** ~10 fotos/dia, com humano conferindo o resultado.
- **Plataforma:** Linux é alvo possível (o projeto já usa systemd timers). Apple Vision foi
  avaliado — detecta o quad de `scan.jpeg` com 99% de confiança — mas **descartado por não
  existir em Linux**. Solução deve ser Python puro.

## Princípio norteador

O pecado capital não é "melhorar pouco" — é **piorar o documento sem avisar**. Um recorte
conservador que deixa sobrar um pouco de mesa é aceitável; um recorte agressivo que corta uma
coluna de valores e vai para o PROJUDI não é.

Toda decisão abaixo segue disso: **degradar com segurança e sinalizar a incerteza.**

## Arquitetura

```
foto
 ├─ 1. candidatos de recorte  ──► N quadriláteros
 ├─ 2. pontuação geométrica   ──► melhor candidato + confiança
 ├─ 3. recorte em 3 níveis    ──► conforme a confiança
 ├─ 4. limpeza                ──► sem a máscara `dark`
 └─ 5. revisão pelo Claude    ──► 🟢 ok / 🟡 suspeito / 🔴 ruim
```

### 1. Geração de candidatos (`detect.py`)

Três estratégias independentes, cada uma devolvendo zero ou mais quadriláteros:

- **Otsu** — a atual, mantida. Funciona bem com fundo escuro e uniforme.
- **Saturação** — papel é despigmentado (baixo S, alto V no HSV); toalha, madeira e pano são
  coloridos. Limiariza o canal S invertido. É o sinal que o Otsu em escala de cinza descarta,
  e é justamente o que separa documento de "fundo estranho de cliente".
- **Bordas retas (LSD/Hough)** — detecta segmentos longos e tenta fechar quadriláteros com
  eles. Cobre o caso de documento claro sobre fundo claro, onde limiarização falha.

Cada estratégia roda numa versão reduzida da imagem (lado maior ≈ 1000px) por velocidade; as
coordenadas são reescaladas para a resolução original ao final.

### 2. Pontuação (`geometry.py`)

**Rejeição dura** (candidato descartado, não pontuado):

- qualquer canto fora dos limites da imagem, com tolerância de 2% do lado
  — *esta regra sozinha teria barrado o bug de hoje (`x = −62`), sem IA nenhuma*
- área do quad < 15% ou > 99% da área da imagem
- polígono não convexo

**Pontuação** (0–1, média ponderada):

| Critério | Peso | O que mede |
|---|---|---|
| Regularidade dos ângulos | 0.35 | quão perto de 90° estão os 4 cantos |
| Suporte de borda | 0.30 | fração do perímetro do quad que coincide com gradiente forte |
| Preenchimento | 0.20 | área do contorno original ÷ área do quad (detecta quad inflado) |
| Fração de área | 0.15 | penaliza quads muito pequenos ou colados na moldura |

O candidato de maior nota vence e sua nota vira a **confiança** que decide o nível de recorte.

### 3. Recorte em 3 níveis (`pipeline.py`)

| Confiança | Nível | Ação |
|---|---|---|
| ≥ 0.75 | **alto** | Correção de perspectiva completa, com proporção recuperada da geometria do quad |
| 0.45 – 0.75 | **médio** | `minAreaRect` → rotaciona para endireitar + corta a caixa. Tira a toalha sem risco de esticar |
| < 0.45 | **baixo** | Sem recorte. Só limpeza, e marca o arquivo para conferência |

**Recuperação da proporção** (nível alto): algoritmo de Zhang & He (*Whiteboard scanning and
image enhancement*, 2003). A partir dos 4 cantos projetados e do ponto principal assumido no
centro da imagem, recupera-se a distância focal e daí a razão largura/altura real do retângulo.

**A ordem dos cantos é obrigatória e não é a mesma de `order_points`:** `m1` = superior-esquerdo,
`m2` = superior-direito, `m3` = inferior-**esquerdo**, `m4` = inferior-**direito**. Trocar `m3`
por `m4` inverte a razão silenciosamente. `(u0, v0)` é o centro da imagem.

```
k2 = ((m1 × m4)·m3) / ((m2 × m4)·m3)
k3 = ((m1 × m4)·m2) / ((m3 × m4)·m2)
n2 = k2·m2 − m1 ;  n3 = k3·m3 − m1
f² = −1/(n2z·n3z) · [(n2x − n2z·u0)(n3x − n3z·u0) + (n2y − n2z·v0)(n3y − n3z·v0)]
razão = ‖A⁻¹n2‖ / ‖A⁻¹n3‖,  onde A = [[f,0,u0],[0,f,v0],[0,0,1]]
```

Se `f² ≤ 0` (configuração degenerada, quad quase frontal), o cálculo é numericamente instável —
**fallback** para a média das razões dos lados projetados. A proporção resultante é limitada ao
intervalo `[0.4, 3.0]` para conter erro grosseiro.

A orientação detectada é preservada: documentos em paisagem (CNH, RG) saem em paisagem, sem
rotação forçada para retrato.

### 4. Limpeza (`enhance.py`)

Duas mudanças em relação ao atual:

**A máscara `dark` é removida por completo.** Ela existia apenas para tapar sujeira de fundo
sobrada por um recorte ruim. Com o recorte corrigido, ela deixa de ter função e passa a ser
somente um destruidor de QR, código de barras e foto 3x4.

**A iluminação de fundo passa a ser estimada por fechamento morfológico** (`MORPH_CLOSE`,
filtro de máximo) em vez de `medianBlur(51)`. O `medianBlur` num bloco preto grande devolve
preto, então a divisão apaga o bloco. O fechamento com kernel ≈ largura/15 devolve o nível do
papel ao redor, preservando blocos escuros grandes — QR, código de barras e foto de documento
de identidade sobrevivem, enquanto o gradiente de sombra continua sendo corrigido.

O restante é mantido: ponto branco, reforço de traço e nitidez leve. A borda branca forçada
(`copyMakeBorder`) é reduzida para o nível médio/baixo de confiança apenas, onde ainda pode
sobrar franja de fundo.

### 5. Revisão pelo Claude (`review.py`)

Roda **depois** do processamento, sobre a imagem final. Não toca em pixel e não chuta
coordenada — VLM é ruim em geometria fina, e essa parte já foi resolvida por CV clássico.
A função dele é puramente **classificar para poupar o olho do humano**.

- Reusa o padrão existente do projeto: `requests.post` para OpenRouter `/chat/completions`,
  com `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` / `OPENROUTER_BASE_URL` de `src/config/settings.py`
  (mesmo caminho de `src/utils/audio_summarizer.py:152`).
- Envia a imagem final reduzida (~1000px, base64) e pede JSON estruturado:

```json
{"status": "ok|suspeito|ruim",
 "problemas": ["conteúdo cortado na borda direita", "..."],
 "confianca": 0.0}
```

- Verifica: conteúdo cortado nas bordas, inclinação residual, texto estourado/lavado,
  QR e código de barras íntegros, sobra de fundo.
- **Degrada em silêncio:** sem chave de API ou com erro de rede, o arquivo é marcado
  `sem revisão` e o processamento segue. A revisão nunca bloqueia a saída.
- Desligável com `--no-review`.

O veredito é impresso no terminal e gravado num `relatorio.json` no diretório de saída.

## Estrutura de arquivos

Segue o padrão do projeto (`src/utils/` com módulos por responsabilidade). O `scanify.py` na
raiz vira um invólucro fino de CLI, preservando a interface atual:

```
src/utils/scanify/
  __init__.py      — expõe process()
  geometry.py      — ordenação de cantos, recuperação de proporção, validação
  detect.py        — geração de candidatos + pontuação
  enhance.py       — efeito de scanner
  review.py        — revisão pelo Claude
  pipeline.py      — orquestração e escada de 3 níveis
scanify.py         — CLI (mantém `scanify.py <dir_saida> <arquivos...>`)
```

Cada módulo é testável isoladamente: `geometry` e `detect` são funções puras sobre arrays,
`review` é isolável por injeção do cliente HTTP.

## Testes

`pytest` já está no `requirements.txt`. Testes que importam:

1. **Regressão do bug de hoje** — imagem sintética com bloco preto denso (QR falso);
   após `enhance`, o bloco continua escuro. *Este é o teste que teria pego a falha.*
2. **Rejeição de quad inválido** — quad com canto em coordenada negativa é descartado
   na pontuação.
3. **Recuperação de proporção** — retângulos sintéticos de proporção conhecida, projetados
   por homografia também conhecida; a proporção recuperada bate dentro de 5%.
4. **Fallback degenerado** — quad frontal perfeito (`f² ≤ 0`) cai no fallback sem levantar
   exceção.
5. **Ponta a ponta em `scan.jpeg`** — nenhuma tinta encostando na borda da saída
   (prova de que nada foi cortado) e proporção final dentro de 10% da proporção real da conta.

## Empacotamento

Adicionar ao `requirements.txt`:

```
opencv-python-headless>=4.9
numpy>=1.26
```

`headless` em vez de `opencv-python` porque não há uso de janela de GUI e é a variante adequada
para execução via systemd.

## Fora de escopo

- **Pasta `/fotos` observada por agente** — desejada, mas é etapa 2. Este design entrega o
  `scanify` correto; o observador de diretório vira spec própria depois.
- **Modelo de segmentação profunda (u2net/rembg, ~170MB)** — deliberadamente omitido. Com a
  rejeição geométrica do passo 2 e o alerta do passo 5, ele é peso morto. Fica como escape
  hatch caso a geração de candidatos não dê conta na prática.
- **Preservação fiel de cor** — o usuário dispensou explicitamente.
- **Saída em PDF** — não solicitada.

## Limpeza

Remover `scan_scanified.jpg` da raiz (artefato de diagnóstico gerado durante a investigação).
`__pycache__/` e `*.pyc` já estão cobertos pelo `.gitignore` — nada a fazer ali.
