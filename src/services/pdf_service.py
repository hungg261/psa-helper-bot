import os
import asyncio
import tempfile
from pathlib import Path
from typing import List, Tuple, Optional

MAX_FILE_SIZE = 10 * 1024 * 1024


class PDFService:
    @staticmethod
    async def generate_pdf(selected_paths: List[Path]) -> Tuple[bool, Optional[str], str]:
        with tempfile.TemporaryDirectory() as temp_dir:
            formatted_args = ' '.join([f'"{str(p)}"' for p in selected_paths])
            cmd = f'son pdf {formatted_args}'

            try:
                process = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=temp_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )

                stdout, stderr = await process.communicate()
                output_log = stdout.decode('utf-8', errors='ignore') + "\n" + stderr.decode('utf-8', errors='ignore')

                if len(selected_paths) == 1:
                    expected_pdf_name = f"{selected_paths[0].name}.pdf"
                else:
                    expected_pdf_name = "contest.pdf"

                expected_pdf_path = Path(temp_dir) / expected_pdf_name

                if expected_pdf_path.exists():
                    file_size = expected_pdf_path.stat().st_size
                    if file_size > MAX_FILE_SIZE:
                        return False, None, f"Error: Generated PDF size ({file_size / (1024*1024):.2f} MB) exceeds 10 MB limit."

                    dest_path = Path(tempfile.gettempdir()) / expected_pdf_name
                    import shutil
                    shutil.copy(expected_pdf_path, dest_path)
                    return True, str(dest_path), f"PDF generation completed successfully ({len(selected_paths)} problem(s))."

                error_summary = f"```\n{output_log[-1000:]}\n```" if output_log.strip() else "No log output."
                return False, None, f"Compilation failed: Missing expected file '{expected_pdf_name}'.\nLog:\n{error_summary}"

            except Exception as e:
                return False, None, f"System error executing compilation command: {str(e)}"