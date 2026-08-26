import asyncio
import logging
import shlex
from pathlib import Path
from typing import Optional, Sequence, Tuple

LOGGER = logging.getLogger("psa_helper_bot.commands")


async def run_command(
    command: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    input_data: Optional[bytes] = None,
    timeout: Optional[float] = None,
    raw_output: bool = False,
) -> Tuple[int, str, str]:
    command_display = shlex.join([str(part) for part in command])
    LOGGER.info("Starting external command: %s%s", command_display, f" (cwd={cwd})" if cwd else "")
    process = await asyncio.create_subprocess_exec(
        *[str(part) for part in command],
        cwd=str(cwd) if cwd else None,
        stdin=asyncio.subprocess.PIPE if input_data is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        stdout_data, stderr_data = await asyncio.wait_for(
            process.communicate(input=input_data),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        LOGGER.error("External command timed out after %ss: %s", timeout, command_display)
        raise

    stdout_text = stdout_data.decode("utf-8", errors="replace") if stdout_data else ""
    stderr_text = stderr_data.decode("utf-8", errors="replace") if stderr_data else ""
    LOGGER.info("External command exit code %s: %s", process.returncode, command_display)
    if stdout_text.strip():
        LOGGER.info("External command stdout for %s:\n%s", command_display, stdout_text.rstrip())
    if stderr_text.strip():
        LOGGER.warning("External command stderr for %s:\n%s", command_display, stderr_text.rstrip())
    if raw_output:
        return process.returncode, stdout_data, stderr_data
    return process.returncode, stdout_text, stderr_text