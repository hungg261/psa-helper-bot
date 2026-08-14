import os
import json
import asyncio
import logging
import shlex
import random
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import List, Dict, Any, Optional, Callable, Awaitable

GENERATOR_TIMEOUT = 5.0
SOLUTION_TIMEOUT = 5.0
VALIDATOR_TIMEOUT = 5.0
MAX_VALIDATOR_RETRIES = 3
CONCURRENCY_LIMITER = asyncio.Semaphore(3)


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


class TestService:
    @staticmethod
    async def compile_cpp(src_path: Path, target_exe: Path) -> tuple[bool, str]:
        cmd = f"g++ -O2 \"{str(src_path)}\" -o \"{str(target_exe)}\""
        LOGGER.info("Compiling C++ source: %s -> %s", src_path, target_exe)
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            _, stderr = await proc.communicate()
            if proc.returncode == 0:
                LOGGER.info("Compilation succeeded for %s", src_path)
                return True, ""
            error_text = stderr.decode('utf-8', errors='ignore')
            LOGGER.error("Compilation failed for %s: %s", src_path, error_text[-1000:])
            return False, error_text
        except Exception as e:
            LOGGER.exception("Compilation exception for %s", src_path)
            return False, str(e)

    @classmethod
    async def generate_tests(
        cls,
        problem_path_str: str,
        test_count: int,
        log_callback: Callable[[str], Awaitable[None]]
    ) -> List[Dict[str, Any]]:
        
        async with CONCURRENCY_LIMITER:
            LOGGER.info("Starting test generation for %s with count=%s", problem_path_str, test_count)
            await log_callback("Initializing...")

            prob_path = Path(problem_path_str)
            json_path = prob_path / "problem.json"

            if not json_path.exists():
                LOGGER.warning("problem.json missing for %s", prob_path)
                await log_callback("Error: 'problem.json' no longer exists.")
                return []

            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    generator_args_str = data.get("generator_args", "")
                    solution_file_rel = data.get("solution_file")
                    validator_file_rel = data.get("validator_file")
                LOGGER.info("Loaded problem metadata from %s", json_path)
            except Exception as e:
                LOGGER.exception("Failed to read problem.json for %s", prob_path)
                await log_callback(f"Error reading 'problem.json': {str(e)}")
                return []

            exe_ext = ".exe" if os.name == "nt" else ""

            gen_exe_path = None
            possible_gen_exes = [
                prob_path / f"gen{exe_ext}",
                prob_path / "generators" / f"gen{exe_ext}"
            ]
            for p_exe in possible_gen_exes:
                if p_exe.exists():
                    gen_exe_path = p_exe
                    break

            if not gen_exe_path:
                cpp_path = None
                possible_cpps = [
                    prob_path / "generators" / "gen.cpp",
                    prob_path / "gen.cpp"
                ]
                for p_cpp in possible_cpps:
                    if p_cpp.exists():
                        cpp_path = p_cpp
                        break

                if not cpp_path:
                    LOGGER.warning("No generator executable found in %s", prob_path)
                    await log_callback("Error: No 'gen' executable or 'gen.cpp' found.")
                    return []

                gen_exe_target = cpp_path.with_suffix(exe_ext)
                LOGGER.info("Compiling generator from %s", cpp_path)
                await log_callback("Compiling generator...")
                success, err = await cls.compile_cpp(cpp_path, gen_exe_target)
                if not success:
                    LOGGER.error("Generator compilation failed for %s: %s", prob_path, err[-500:])
                    await log_callback(f"Generator Compilation Error:\n{err[-500:]}")
                    return []
                gen_exe_path = gen_exe_target
                await log_callback("Generator compiled successfully.")

            sol_exe_path = None
            if solution_file_rel:
                target_sol_exe = prob_path / f"solution{exe_ext}"
                if target_sol_exe.exists():
                    sol_exe_path = target_sol_exe
                else:
                    full_sol_src = prob_path / solution_file_rel
                    if full_sol_src.exists():
                        LOGGER.info("Compiling solution from %s", full_sol_src)
                        await log_callback("Compiling solution...")
                        success, _ = await cls.compile_cpp(full_sol_src, target_sol_exe)
                        if success:
                            sol_exe_path = target_sol_exe
                            await log_callback("Solution compiled successfully.")
                        else:
                            LOGGER.warning("Solution compilation failed for %s", full_sol_src)
                            await log_callback("Solution compilation failed. Proceeding without solution output.")

            val_exe_path = None
            possible_val_sources = []
            if validator_file_rel:
                possible_val_sources.append(prob_path / validator_file_rel)
            possible_val_sources.extend([
                prob_path / "val.cpp",
                prob_path / "validator.cpp",
                prob_path / "files" / "val.cpp",
                prob_path / "files" / "validator.cpp"
            ])

            target_val_exe = prob_path / f"validator{exe_ext}"
            if target_val_exe.exists():
                val_exe_path = target_val_exe
            else:
                for v_src in possible_val_sources:
                    if v_src.exists():
                        LOGGER.info("Compiling validator from %s", v_src)
                        await log_callback(f"Compiling validator ({v_src.name})...")
                        success, _ = await cls.compile_cpp(v_src, target_val_exe)
                        if success:
                            val_exe_path = target_val_exe
                            await log_callback("Validator compiled successfully.")
                            break

            parsed_args = shlex.split(generator_args_str)
            gen_name = gen_exe_path.name
            results = []

            for i in range(1, test_count + 1):
                test_passed = False
                attempts = 0

                while attempts < MAX_VALIDATOR_RETRIES and not test_passed:
                    attempts += 1
                    seed = random.randint(1, 2147483647)
                    exec_cmd = [str(gen_exe_path)] + parsed_args + [str(seed)]
                    args_joined = " ".join(parsed_args)
                    cli_display = f"{gen_name} {args_joined} {seed}".strip()

                    retry_str = f" (Attempt {attempts}/{MAX_VALIDATOR_RETRIES})" if attempts > 1 else ""
                    await log_callback(f"Generating test case {i}/{test_count}{retry_str}...")
                    LOGGER.info("Running generator for %s: %s", prob_path, cli_display)

                    try:
                        proc_gen = await asyncio.create_subprocess_exec(
                            *exec_cmd,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                            cwd=str(prob_path)
                        )
                        stdout_gen, stderr_gen = await asyncio.wait_for(proc_gen.communicate(), timeout=GENERATOR_TIMEOUT)
                        
                        if proc_gen.returncode != 0:
                            err_text = stderr_gen.decode('utf-8', errors='ignore').strip()
                            LOGGER.error("Generator failed for %s with seed=%s: %s", prob_path, seed, err_text[-1000:])
                            if attempts == MAX_VALIDATOR_RETRIES:
                                results.append({
                                    "seed": seed,
                                    "cmd": cli_display,
                                    "error": f"Generator Exit Code {proc_gen.returncode}\n{err_text}"
                                })
                            continue

                        input_bytes = stdout_gen
                        input_display = input_bytes.decode('utf-8', errors='ignore')

                        if val_exe_path:
                            proc_val = await asyncio.create_subprocess_exec(
                                str(val_exe_path),
                                stdin=asyncio.subprocess.PIPE,
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                                cwd=str(prob_path)
                            )
                            try:
                                _, stderr_val = await asyncio.wait_for(
                                    proc_val.communicate(input=input_bytes),
                                    timeout=VALIDATOR_TIMEOUT
                                )
                                if proc_val.returncode != 0:
                                    val_err = stderr_val.decode('utf-8', errors='ignore').strip()
                                    LOGGER.warning("Validator rejected case for %s (seed=%s): %s", prob_path, seed, val_err[-1000:])
                                    await log_callback(f"Validator rejected test (code {proc_val.returncode}). Retrying...")
                                    if attempts == MAX_VALIDATOR_RETRIES:
                                        results.append({
                                            "seed": seed,
                                            "cmd": cli_display,
                                            "error": f"Validator Failed (Exit Code {proc_val.returncode})\n{val_err}"
                                        })
                                    continue
                            except asyncio.TimeoutError:
                                proc_val.kill()
                                LOGGER.warning("Validator timed out for %s (seed=%s)", prob_path, seed)
                                await log_callback("Validator Timed Out. Retrying...")
                                if attempts == MAX_VALIDATOR_RETRIES:
                                    results.append({
                                        "seed": seed,
                                        "cmd": cli_display,
                                        "error": f"Validator Timed Out (> {VALIDATOR_TIMEOUT}s)"
                                    })
                                continue

                        output_display = ""
                        if sol_exe_path:
                            proc_sol = await asyncio.create_subprocess_exec(
                                str(sol_exe_path),
                                stdin=asyncio.subprocess.PIPE,
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                                cwd=str(prob_path)
                            )
                            try:
                                stdout_sol, _ = await asyncio.wait_for(
                                    proc_sol.communicate(input=input_bytes),
                                    timeout=SOLUTION_TIMEOUT
                                )
                                if proc_sol.returncode == 0:
                                    output_display = stdout_sol.decode('utf-8', errors='ignore').rstrip()
                                else:
                                    output_display = f"Solution Exit Code: {proc_sol.returncode}"
                            except asyncio.TimeoutError:
                                proc_sol.kill()
                                output_display = f"Solution Timed Out (> {SOLUTION_TIMEOUT}s)"
                        else:
                            output_display = "No valid solution file or executable available."

                        results.append({
                            "seed": seed,
                            "cmd": cli_display,
                            "input": input_display,
                            "output": output_display
                        })
                        LOGGER.info("Generated test case successfully for %s seed=%s", prob_path, seed)
                        test_passed = True

                    except asyncio.TimeoutError:
                        LOGGER.warning("Generator timed out for %s seed=%s", prob_path, seed)
                        if attempts == MAX_VALIDATOR_RETRIES:
                            results.append({
                                "seed": seed,
                                "cmd": cli_display,
                                "error": f"Generator Timed Out (> {GENERATOR_TIMEOUT}s)"
                            })
                    except Exception as e:
                        LOGGER.exception("Unhandled generator execution exception for %s", prob_path)
                        if attempts == MAX_VALIDATOR_RETRIES:
                            results.append({
                                "seed": seed,
                                "cmd": cli_display,
                                "error": str(e)
                            })

            LOGGER.info("Completed test generation for %s with %s result(s)", problem_path_str, len(results))
            return results