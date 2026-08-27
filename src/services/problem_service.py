import os
import json
from pathlib import Path
from typing import List, Dict, Any, Optional

ARCHIVE_PATH = os.getenv("ARCHIVE_PATH")


class ProblemService:
    @staticmethod
    def get_archive_path() -> Optional[str]:
        return ARCHIVE_PATH

    @staticmethod
    def find_generator_problems(base_path: str) -> List[Dict[str, Any]]:
        valid_problems = []
        if not base_path:
            return valid_problems

        base_dir = Path(base_path)
        if not base_dir.exists():
            return valid_problems

        for root, _, files in os.walk(base_dir):
            if "problem.json" in files:
                json_path = Path(root) / "problem.json"
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and data.get("generator_args"):
                            tags = data.get("tags", [])
                            if not isinstance(tags, list):
                                tags = [tags]
                            valid_problems.append({
                                "path": Path(root),
                                "name": data.get("problem_name", Path(root).name),
                                "tags": [str(tag).strip() for tag in tags if str(tag).strip()],
                                "generator_args": data["generator_args"],
                                "solution_file": data.get("solution_file"),
                                "validator_file": data.get("validator_file")
                            })
                except Exception:
                    pass

        valid_problems.sort(key=lambda x: str(x["path"]))
        return valid_problems

    @staticmethod
    def find_statement_directories(base_path: str) -> List[Path]:
        valid_dirs = []
        if not base_path:
            return valid_dirs

        base_dir = Path(base_path)
        if not base_dir.exists():
            return valid_dirs

        for root, _, files in os.walk(base_dir):
            if "statement.tex" in files:
                valid_dirs.append(Path(root))

        valid_dirs.sort(key=lambda p: str(p))
        return valid_dirs