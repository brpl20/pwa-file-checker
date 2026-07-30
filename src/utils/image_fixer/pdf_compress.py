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
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
            stderr = getattr(e, 'stderr', None)
            error_msg = stderr.decode() if isinstance(stderr, bytes) else stderr
            logger.error(f"ghostscript falhou em {pdf_path.name} (dpi={dpi}): {error_msg or str(e)}")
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
