import os
import asyncio
import logging
import tempfile
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import List, Tuple, Optional

MAX_FILE_SIZE = 10 * 1024 * 1024


def _get_logger() -> logging.Logger:
    data_dir = Path.cwd() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("psa_helper_bot")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    log_path = log_dir / "bot.log"
    if not any(isinstance(handler, RotatingFileHandler) and getattr(handler, "baseFilename", None) == str(log_path) for handler in logger.handlers):
        handler = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        handler.setLevel(logging.INFO)
        logger.addHandler(handler)

    return logger


LOGGER = _get_logger()


class PDFService:
    @staticmethod
    async def generate_pdf(selected_paths: List[Path]) -> Tuple[bool, Optional[str], str]:
        LOGGER.info("PDF generation started for %s path(s)", len(selected_paths))

        with tempfile.TemporaryDirectory() as temp_dir:
            formatted_args = ' '.join([f'"{str(p)}"' for p in selected_paths])
            cmd = f'son pdf {formatted_args}'
            LOGGER.info("Executing PDF command: %s", cmd)

            try:
                process = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=temp_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )

                stdout, stderr = await process.communicate()
                output_log = stdout.decode('utf-8', errors='ignore') + "\n" + stderr.decode('utf-8', errors='ignore')
                LOGGER.info("PDF command exit code: %s", process.returncode)
                if output_log.strip():
                    LOGGER.info("PDF command output: %s", output_log.strip()[-2000:])

                if len(selected_paths) == 1:
                    expected_pdf_name = f"{selected_paths[0].name}.pdf"
                else:
                    expected_pdf_name = "contest.pdf"

                expected_pdf_path = Path(temp_dir) / expected_pdf_name

                if expected_pdf_path.exists():
                    file_size = expected_pdf_path.stat().st_size
                    if file_size > MAX_FILE_SIZE:
                        LOGGER.error("Generated PDF exceeds size limit: %.2f MB", file_size / (1024 * 1024))
                        return False, None, f"Error: Generated PDF size ({file_size / (1024*1024):.2f} MB) exceeds 10 MB limit."

                    dest_path = Path(tempfile.gettempdir()) / expected_pdf_name
                    import shutil
                    shutil.copy(expected_pdf_path, dest_path)
                    LOGGER.info("PDF saved to %s", dest_path)
                    return True, str(dest_path), f"PDF generation completed successfully ({len(selected_paths)} problem(s))."

                error_summary = f"```\n{output_log[-1000:]}\n```" if output_log.strip() else "No log output."
                LOGGER.error("PDF compilation failed: %s", error_summary)
                return False, None, f"Compilation failed: Missing expected file '{expected_pdf_name}'.\nLog:\n{error_summary}"

            except Exception as e:
                LOGGER.exception("System error executing compilation command: %s", cmd)
                return False, None, f"System error executing compilation command: {str(e)}"