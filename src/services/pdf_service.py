import os
import asyncio
import logging
import tempfile
from pathlib import Path
from typing import List, Tuple, Optional, Callable, Awaitable

from services.command_runner import run_command

MAX_FILE_SIZE = 10 * 1024 * 1024


LOGGER = logging.getLogger("psa_helper_bot")


class PDFService:
    @staticmethod
    async def generate_pdf(
        selected_paths: List[Path],
        log_callback: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> Tuple[bool, Optional[str], str]:
        LOGGER.info("PDF generation started for %s path(s)", len(selected_paths))

        with tempfile.TemporaryDirectory() as temp_dir:
            command = ["son", "pdf", *[str(path) for path in selected_paths]]
            LOGGER.info("Executing PDF command for %s path(s)", len(selected_paths))

            try:
                if log_callback:
                    await log_callback(f"Preparing PDF for {len(selected_paths)} problem(s)...")
                    await log_callback("Running son pdf...")

                return_code, stdout_text, stderr_text = await run_command(command, cwd=Path(temp_dir))
                output_log = stdout_text + "\n" + stderr_text
                LOGGER.info("PDF command completed with exit code: %s", return_code)

                if log_callback:
                    await log_callback("PDF command finished. Checking generated file...")

                if len(selected_paths) == 1:
                    expected_pdf_name = f"{selected_paths[0].name}.pdf"
                else:
                    expected_pdf_name = "contest.pdf"

                expected_pdf_path = Path(temp_dir) / expected_pdf_name

                if return_code == 0 and expected_pdf_path.exists():
                    file_size = expected_pdf_path.stat().st_size
                    if file_size > MAX_FILE_SIZE:
                        LOGGER.error("Generated PDF exceeds size limit: %.2f MB", file_size / (1024 * 1024))
                        if log_callback:
                            await log_callback("Generated PDF is too large.")
                        return False, None, f"Error: Generated PDF size ({file_size / (1024*1024):.2f} MB) exceeds 10 MB limit."

                    dest_path = Path(tempfile.gettempdir()) / expected_pdf_name
                    import shutil
                    if log_callback:
                        await log_callback("Copying PDF for Discord upload...")
                    shutil.copy(expected_pdf_path, dest_path)
                    LOGGER.info("PDF saved to %s", dest_path)
                    return True, str(dest_path), f"PDF generation completed successfully ({len(selected_paths)} problem(s))."

                error_summary = f"```\n{output_log[-1000:]}\n```" if output_log.strip() else "No log output."
                LOGGER.error("PDF compilation failed: %s", error_summary)
                if log_callback:
                    await log_callback("PDF generation failed: expected output file was not found.")
                return False, None, f"Compilation failed: Missing expected file '{expected_pdf_name}'.\nLog:\n{error_summary}"

            except Exception as e:
                LOGGER.exception("System error executing compilation command: %s", command)
                if log_callback:
                    await log_callback(f"PDF generation error: {str(e)}")
                return False, None, f"System error executing compilation command: {str(e)}"