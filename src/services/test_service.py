import os
import json
import asyncio
import logging
import shlex
import random
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable, Awaitable

from services.command_runner import run_command

GENERATOR_TIMEOUT = 5.0
SOLUTION_TIMEOUT = 5.0
VALIDATOR_TIMEOUT = 5.0
MAX_VALIDATOR_RETRIES = 3
CONCURRENCY_LIMITER = asyncio.Semaphore(3)


LOGGER = logging.getLogger("psa_helper_bot")


class TestService:
    @staticmethod
    async def compile_cpp(src_path: Path, target_exe: Path) -> tuple[bool, str]:
        command = ["g++", "-O2", str(src_path), "-o", str(target_exe)]
        LOGGER.info("Compiling C++ source: %s -> %s", src_path, target_exe)
        try:
            return_code, _, stderr = await run_command(command)
            if return_code == 0:
                LOGGER.info("Compilation succeeded for %s", src_path)
                return True, ""
            LOGGER.error("Compilation failed for %s: %s", src_path, stderr[-1000:])
            return False, stderr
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
                        await log_callback(f"Compiling validator...")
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
                        return_code, stdout_text, stderr_text = await run_command(
                            exec_cmd,
                            cwd=prob_path,
                            timeout=GENERATOR_TIMEOUT,
                            raw_output=True,
                        )
                        
                        if return_code != 0:
                            err_text = stderr_text.decode("utf-8", errors="ignore").strip()
                            LOGGER.error("Generator failed for %s with seed=%s: %s", prob_path, seed, err_text[-1000:])
                            if attempts == MAX_VALIDATOR_RETRIES:
                                results.append({
                                    "seed": seed,
                                    "cmd": cli_display,
                                    "error": f"Generator Exit Code {return_code}\n{err_text}"
                                })
                            continue

                        input_bytes = stdout_text
                        input_display = input_bytes.decode("utf-8", errors="ignore")

                        if val_exe_path:
                            try:
                                val_code, _, val_stderr = await run_command(
                                    [str(val_exe_path)],
                                    cwd=prob_path,
                                    input_data=input_bytes,
                                    timeout=VALIDATOR_TIMEOUT,
                                )
                                if val_code != 0:
                                    val_err = val_stderr.strip()
                                    LOGGER.warning("Validator rejected case for %s (seed=%s): %s", prob_path, seed, val_err[-1000:])
                                    await log_callback(f"Validator rejected test (code {val_code}). Retrying...")
                                    if attempts == MAX_VALIDATOR_RETRIES:
                                        results.append({
                                            "seed": seed,
                                            "cmd": cli_display,
                                            "error": f"Validator Failed (Exit Code {val_code})\n{val_err}"
                                        })
                                    continue
                            except asyncio.TimeoutError:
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
                            try:
                                sol_code, sol_stdout, _ = await run_command(
                                    [str(sol_exe_path)],
                                    cwd=prob_path,
                                    input_data=input_bytes,
                                    timeout=SOLUTION_TIMEOUT,
                                )
                                if sol_code == 0:
                                    output_display = sol_stdout.rstrip()
                                else:
                                    output_display = f"Solution Exit Code: {sol_code}"
                            except asyncio.TimeoutError:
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