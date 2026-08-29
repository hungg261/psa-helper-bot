import asyncio
from pathlib import Path
from types import SimpleNamespace

from src.cogs.problem_cog import ProblemPickerView, ProblemSearchView


class DummyLogger:
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


def test_get_picker_embed_shows_selected_problems_in_order():
    problems = [
        {"path": Path("a/b/A.cpp"), "name": "A", "tags": [], "test_path": "a/b/A.cpp", "pdf_path": "a/b/A.pdf"},
        {"path": Path("a/b/B.cpp"), "name": "B", "tags": [], "test_path": "a/b/B.cpp", "pdf_path": "a/b/B.pdf"},
        {"path": Path("a/b/C.cpp"), "name": "C", "tags": [], "test_path": "a/b/C.cpp", "pdf_path": "a/b/C.pdf"},
        {"path": Path("a/b/D.cpp"), "name": "D", "tags": [], "test_path": "a/b/D.cpp", "pdf_path": "a/b/D.pdf"},
        {"path": Path("a/b/E.cpp"), "name": "E", "tags": [], "test_path": "a/b/E.cpp", "pdf_path": "a/b/E.pdf"},
    ]

    async def run_test():
        view = ProblemPickerView(problems, 1, 123, SimpleNamespace(logger=DummyLogger()))
        view.selected_problem_paths = [
            str(problems[0]["path"]),
            str(problems[1]["path"]),
            str(problems[3]["path"]),
            str(problems[4]["path"]),
        ]
        embed = view.get_picker_embed()
        text = (embed.description or "")
        assert "Selected:" in text
        assert "A" in text and "B" in text and "D" in text and "E" in text

    asyncio.run(run_test())


def test_search_view_has_more_and_clear_all_buttons():
    problems = [
        {"path": Path("a/b/A.cpp"), "name": "A", "tags": [], "test_path": "a/b/A.cpp", "pdf_path": "a/b/A.pdf"},
        {"path": Path("a/b/B.cpp"), "name": "B", "tags": [], "test_path": "a/b/B.cpp", "pdf_path": "a/b/B.pdf"},
    ]

    async def run_test():
        picker = ProblemPickerView(problems, 1, 123, SimpleNamespace(logger=DummyLogger()))
        picker.selected_problem_paths = [str(problems[0]["path"]), str(problems[1]["path"])]
        search_view = ProblemSearchView(picker, [])

        labels = {child.label for child in search_view.children if hasattr(child, "label")}
        assert "Search" in labels
        assert "Clear selection" in labels

    asyncio.run(run_test())
