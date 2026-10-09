# src/config/settings.py
from pathlib import Path
from dotenv import load_dotenv
import os

load_dotenv()

# Base Directory
#
# Sem default apontando para um caminho real: o valor anterior era a pasta
# OneDrive de outra maquina, entao em qualquer outro computador o programa
# reclamava de um caminho que o usuario nunca escolheu. Este placeholder nao
# existe em lugar nenhum, o que faz validate_paths() dar uma mensagem clara.
#
# expanduser() para que BASE_DIR=~/OneDrive funcione no .env.
BASE_DIR = Path(os.getenv('BASE_DIR', '/BASE_DIR-NAO-CONFIGURADA')).expanduser()

# Pastas dos clientes ativos. Desde out/2026 elas nao ficam mais soltas na
# raiz do BASE_DIR, e sim dentro desta subpasta -- e e aqui que a conferencia,
# a transcricao de audio e o IMAGE-FIXER trabalham.
ATIVOS_DIR = BASE_DIR / os.getenv('ATIVOS_SUBDIR', 'AA --- ATIVOS ESCRITORIO')

# Model Directories
ZMODELOS_DIR = BASE_DIR / 'AAA --- NAO CLIENTE' / 'ZMODELOS'
MODELOS_DIR = BASE_DIR / 'AAA --- NAO CLIENTE' / 'MODELOS'

# Constants
EXCLUDED_DIRS = [
    'AAA --- NAO CLIENTE',
    'AAA --- CONSULTAS',
    'AAA --- ARQUIVO MORTO',
    'onedrive'
]

SYSTEM_FILES = [
    'checker.py',
    '.DS_Store',
    'checkerWindows.py',
    '.xdg-volume-info',
    '.Trash-1000',
    '.checker.py.swp'
]

# Junk folders that OneDrive/system creates in BASE_DIR - auto-removed on each run
AUTOREMOVE_DIRS = [
    'Imagens',
    'Anexos',
    'Documentos',
    'Arquivos de Microsoft Copilot Chat',
    'Attachments',
    'Documents',
    'Desktop',
    'Pictures',
]

# === IMAGE-FIXER (listener + pipeline) ===
IMAGE_FIXER_DIR = ATIVOS_DIR / 'IMAGE-FIXER (0000)'
IMAGE_FIXER_DEBOUNCE_SECONDS = int(os.getenv('IMAGE_FIXER_DEBOUNCE_SECONDS', '300'))
# Teto duro do agente que processa as imagens do job. Fica aqui, na raiz, e nao
# no prompt: o prompt so informa o agente do orcamento, quem corta e o timeout
# do subprocess. Somado ao debounce da o ciclo maximo de um job (5min + 10min).
IMAGE_FIXER_AGENT_TIMEOUT_SECONDS = int(
    os.getenv('IMAGE_FIXER_AGENT_TIMEOUT_SECONDS', '600'))
IMAGE_FIXER_PDF_MAX_MB = 5
IMAGE_FIXER_PROMPT_STEMS = ['prompt']
IMAGE_FIXER_PROMPT_EXTS = ['', '.txt', '.md']
IMAGE_FIXER_STATE_FILE = '.image-fixer-state.json'
IMAGE_FIXER_REPORT_FILE = '_RELATORIO-IMAGE-FIXER.md'
IMAGE_FIXER_SCANS_DIR = '.image-fixer-scans'
IMAGE_FIXER_IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp']
IMAGE_FIXER_RENAMER_SUBDIR = '000-RENAMER'
# Arquivo de status na raiz de IMAGE_FIXER_DIR: o nome muda conforme o estado
# (ONLINE / OFFLINE / SEM CREDITOS...) para o usuario ver sem abrir nada.
IMAGE_FIXER_STATUS_PREFIX = '_STATUS DO SISTEMA'
IMAGE_FIXER_HEARTBEAT_SECONDS = int(os.getenv('IMAGE_FIXER_HEARTBEAT_SECONDS', '600'))

# Thresholds
INACTIVE_DAYS_THRESHOLD = 730  # 2 years
SIZE_THRESHOLD_MB = 1000  # Flag folders larger than 1GB

# Derived Paths
EXCLUDED_CONSULTAS_FOLDERS = os.getenv('EXCLUDED_CONSULTAS_FOLDERS', '#ENCERRADOS').split(',')
CONSULTAS_DIR = BASE_DIR / 'AAA --- CONSULTAS'

# === Audio transcription / summarization (daily runner) ===
ATENDIMENTO_DIR_NAME = 'ATENDIMENTO'
AUDIO_EXTENSIONS = ['.m4a', '.mp3', '.wav', '.ogg', '.aac', '.flac']
TRANSCRIPT_SUFFIX = '.transcricao.txt'
REPORT_SUFFIX = '.relatorio.md'

WHISPER_MODEL = os.getenv('WHISPER_MODEL', 'small')
WHISPER_DEVICE = os.getenv('WHISPER_DEVICE', 'cpu')
WHISPER_COMPUTE_TYPE = os.getenv('WHISPER_COMPUTE_TYPE', 'int8')
WHISPER_LANGUAGE = os.getenv('WHISPER_LANGUAGE', 'pt')

OPENROUTER_API_KEY = os.getenv('OPENROUTER_API_KEY', '')
OPENROUTER_MODEL = os.getenv('OPENROUTER_MODEL', 'anthropic/claude-sonnet-4')
OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1'


# Validation
def validate_paths():
    """Valida que os caminhos de trabalho existem.

    Chamada pelos pontos de entrada que mexem em BASE_DIR -- NAO no import
    deste modulo. Importar settings apenas para ler OPENROUTER_* (como o
    scanify faz) nao deve disparar validacao de pastas do OneDrive.

    Nao e so ruido: src/main.py roda shutil.rmtree(BASE_DIR / <pasta>) nas
    pastas de AUTOREMOVE_DIRS. Com BASE_DIR errado apontando para um lugar
    que existe, isso apaga pasta de verdade. Falhar cedo e barato.
    """
    obrigatorios = {
        'BASE_DIR': BASE_DIR,
        'ATIVOS_DIR': ATIVOS_DIR,
        'ZMODELOS_DIR': ZMODELOS_DIR,
        'MODELOS_DIR': MODELOS_DIR,
        'CONSULTAS_DIR': CONSULTAS_DIR,
    }
    faltando = [f"{nome}: {caminho}"
                for nome, caminho in obrigatorios.items() if not caminho.exists()]
    if faltando:
        raise FileNotFoundError(
            "Caminhos de trabalho nao encontrados:\n  "
            + "\n  ".join(faltando)
            + "\n\nDefina BASE_DIR no arquivo .env na raiz do projeto."
              " Veja .env.example."
        )
