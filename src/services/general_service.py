import sys
import math
import subprocess
from datetime import datetime


def get_python_info():
    py_version = sys.version.split()[0]
    return f"**Python Version:** `v{py_version}`"


def get_gcc_info():
    try:
        output = subprocess.check_output("g++ --version", shell=True, stderr=subprocess.STDOUT).decode('utf-8')
        first_line = output.split('\n')[0]
        return f"```\n{first_line}\n```"
    except Exception:
        return "g++ command not found or failed to execute."


def get_server_info():
    try:
        os_name = subprocess.check_output("wmic os get Caption /value", shell=True).decode('utf-8').split('=')[1].strip()
        cpu_name = subprocess.check_output("wmic cpu get Name /value", shell=True).decode('utf-8').split('=')[1].strip()
        
        cpu_cores_info = subprocess.check_output("wmic cpu get NumberOfCores,NumberOfLogicalProcessors /value", shell=True).decode('utf-8')
        cores, threads = "4", "8"
        for line in cpu_cores_info.split('\n'):
            if 'NumberOfCores' in line: cores = line.split('=')[1].strip()
            if 'NumberOfLogicalProcessors' in line: threads = line.split('=')[1].strip()

        ram_bytes = int(subprocess.check_output("wmic computersystem get TotalPhysicalMemory /value", shell=True).decode('utf-8').split('=')[1].strip())
        ram_gb = math.ceil(ram_bytes / (1024 ** 3))

        boot_str = subprocess.check_output("wmic os get LastBootUpTime /value", shell=True).decode('utf-8').split('=')[1].strip()
        boot_time = datetime.strptime(boot_str[:14], "%Y%m%d%H%M%S")
        uptime = datetime.now() - boot_time
        days = uptime.days
        hours, remainder = divmod(uptime.seconds, 3600)
        minutes, _ = divmod(remainder, 60)
        uptime_text = f"{days}d {hours}h {minutes}m" if days > 0 else f"{hours}h {minutes}m"

        disk_info = subprocess.check_output('wmic logicaldisk where "DeviceID=\'C:\'" get FreeSpace,Size /value', shell=True).decode('utf-8')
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
        raw_output = subprocess.check_output("tex --version", shell=True, stderr=subprocess.STDOUT).decode('utf-8').strip()
        return (
            f"**LATEX INFO**\n"
            f"```\n"
            f"{raw_output}\n"
            f"```"
        )
    except Exception:
        return "Failed to retrieve LaTeX information."