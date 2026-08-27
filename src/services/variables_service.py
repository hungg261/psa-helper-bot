import json
import os
import tempfile
from pathlib import Path
from typing import Dict


class VariablesService:
    _path = Path.cwd() / "data" / "variables.json"

    @classmethod
    def _load(cls) -> Dict[str, str]:
        try:
            with cls._path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}

    @classmethod
    def get(cls, name: str, default: str = "") -> str:
        return cls._load().get(name, default)

    @classmethod
    def set(cls, name: str, value: str) -> None:
        cls._path.parent.mkdir(parents=True, exist_ok=True)
        variables = cls._load()
        variables[name] = value

        fd, temp_path = tempfile.mkstemp(
            prefix="variables_",
            suffix=".tmp",
            dir=cls._path.parent,
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(variables, file, ensure_ascii=True, indent=2)
                file.write("\n")
            os.replace(temp_path, cls._path)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    @classmethod
    def is_debug_enabled(cls) -> bool:
        return cls.get("debug", "0").strip().lower() in {"1", "true", "on", "yes"}
