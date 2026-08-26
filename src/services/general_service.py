import sys
import math
import subprocess
import logging
from datetime import datetime

LOGGER = logging.getLogger("psa_helper_bot.commands")


def _run_checked(command: str) -> str:
    LOGGER.info("Starting system command: %s", command)
    try:
        output = subprocess.check_output(
            command,
            shell=True,
            stderr=subprocess.STDOUT,
            text=True,
        )
        LOGGER.info("System command completed: %s\n%s", command, output.strip())
        return output
    except Exception:
        LOGGER.exception("System command failed: %s", command)
        raise


def get_python_info():
    py_version = sys.version.split()[0]
    return f"**Python Version:** `v{py_version}`"


def get_gcc_info():
    try:
        output = _run_checked("g++ --version")
        first_line = output.split('\n')[0]
        return f"```\n{first_line}\n```"
    except Exception:
        return "g++ command not found or failed to execute."


def get_server_info():
    try:
        os_name = _run_checked("wmic os get Caption /value").split('=')[1].strip()
        cpu_name = _run_checked("wmic cpu get Name /value").split('=')[1].strip()
        
        cpu_cores_info = _run_checked("wmic cpu get NumberOfCores,NumberOfLogicalProcessors /value")
        cores, threads = "4", "8"
        for line in cpu_cores_info.split('\n'):
            if 'NumberOfCores' in line: cores = line.split('=')[1].strip()
            if 'NumberOfLogicalProcessors' in line: threads = line.split('=')[1].strip()

        ram_bytes = int(_run_checked("wmic computersystem get TotalPhysicalMemory /value").split('=')[1].strip())
        ram_gb = math.ceil(ram_bytes / (1024 ** 3))

        boot_str = _run_checked("wmic os get LastBootUpTime /value").split('=')[1].strip()
        boot_time = datetime.strptime(boot_str[:14], "%Y%m%d%H%M%S")
        uptime = datetime.now() - boot_time
        days = uptime.days
        hours, remainder = divmod(uptime.seconds, 3600)
        minutes, _ = divmod(remainder, 60)
        uptime_text = f"{days}d {hours}h {minutes}m" if days > 0 else f"{hours}h {minutes}m"

        disk_info = _run_checked('wmic logicaldisk where "DeviceID=\'C:\'" get FreeSpace,Size /value')
        free_bytes, total_bytes = 0, 0
        for line in disk_info.split('\n'):
            if 'FreeSpace' in line: free_bytes = int(line.split('=')[1].strip())
            if 'Size' in line: total_bytes = int(line.split('=')[1].strip())
        free_gb = round(free_bytes / (1024 ** 3), 1)
        total_gb = round(total_bytes / (1024 ** 3), 0)

        return (
            f"**SERVER SYSTEM INFO**\n"
            f"* OS: {os_name}\n"
            f"* CPU: {cpu_name} ({cores} Cores / {threads} Threads)\n"
            f"* RAM: {ram_gb} GB\n"
            f"* Disk (C:): {free_gb} GB free / {total_gb:.0f} GB total\n"
            f"* Uptime: {uptime_text}"
        )
    except Exception:
        return "Failed to retrieve server information."


def get_latex_info():
    try:
        raw_output = _run_checked("tex --version").strip()
        return (
            f"**LATEX INFO**\n"
            f"```\n"
            f"{raw_output}\n"
            f"```"
        )
    except Exception:
        return "Failed to retrieve LaTeX information."