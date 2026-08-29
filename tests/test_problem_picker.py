import asyncio
from pathlib import Path
from types import SimpleNamespace

import os
import zipfile
from tempfile import TemporaryDirectory

from src.cogs.admin import AdminCog
from src.cogs.problem_cog import ActiveProcessActionView, ProblemPickerView, ProblemSearchView
from services.variables_service import VariablesService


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
        view = ProblemPickerView(problems, 1, 123, SimpleNamespace(logger=DummyLogger(), active_picker_by_user={}))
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
        picker = ProblemPickerView(problems, 1, 123, SimpleNamespace(logger=DummyLogger(), active_picker_by_user={}))
        picker.selected_problem_paths = [str(problems[0]["path"]), str(problems[1]["path"])]
        search_view = ProblemSearchView(picker, [])

        labels = {child.label for child in search_view.children if hasattr(child, "label")}
        assert "Search" in labels
        assert "Clear selection" in labels

    asyncio.run(run_test())


def test_active_process_view_has_cancel_and_rerun_buttons():
    async def run_test():
        cog = SimpleNamespace(
            active_users=set(),
            active_picker_by_user={},
            cancel_active_process=lambda user_id: None,
            _send_picker=lambda *args, **kwargs: None,
        )
        view = ActiveProcessActionView(cog, 123, source=SimpleNamespace(), initial_count=1)
        labels = {child.label for child in view.children if hasattr(child, "label")}
        assert "Cancel & Rerun" in labels
        assert "Cancel" in labels

    asyncio.run(run_test())


def test_problem_picker_rejects_other_users_interactions():
    async def run_test():
        cog = SimpleNamespace(active_users=set(), active_picker_by_user={}, logger=DummyLogger())
        picker = ProblemPickerView([{"path": Path("a/b/A.cpp"), "name": "A", "tags": [], "test_path": "a/b/A.cpp", "pdf_path": "a/b/A.pdf"}], 1, 123, cog)

        async def send_message(*args, **kwargs):
            return None

        interaction = SimpleNamespace(
            user=SimpleNamespace(id=456),
            response=SimpleNamespace(send_message=send_message),
        )
        assert await picker._ensure_owner(interaction) is False

    asyncio.run(run_test())


def test_admin_builds_zip_for_log_files_and_rejects_too_large_files():
    admin = AdminCog(SimpleNamespace())
    with TemporaryDirectory() as temp_dir:
        logs_dir = Path(temp_dir) / "logs"
        logs_dir.mkdir()

        (logs_dir / "first.log").write_text("first log line\n", encoding="utf-8")
        (logs_dir / "second.log").write_text("second log line\n", encoding="utf-8")

        zip_path = admin._build_logs_zip(logs_dir)
        assert zip_path is not None
        assert zipfile.is_zipfile(zip_path)
        os.remove(zip_path)

        max_allowed = 25 * 1024 * 1024
        huge_path = logs_dir / "huge.log"
        huge_path.write_bytes(b"x" * (max_allowed + 1))

        assert admin._build_logs_zip(logs_dir) is None


def test_admin_get_accepts_log_and_variable_requests():
    admin = AdminCog(SimpleNamespace())
    original_path = VariablesService._path
    with TemporaryDirectory() as temp_dir:
        variables_path = Path(temp_dir) / "variables.json"
        variables_path.write_text('{"debug": "1", "owner": "admin"}\n', encoding="utf-8")
        VariablesService._path = variables_path

        async def run_test():
            sent_messages = []

            async def send(message=None, **kwargs):
                if message is not None:
                    sent_messages.append(message)
                elif kwargs:
                    sent_messages.append(str(kwargs))

            ctx = SimpleNamespace(send=send)

            admin._get_logs_dir = lambda: Path(temp_dir) / "logs-empty"
            await admin.get_logs.callback(admin, ctx, "logs")
            assert any("No log files available" in message for message in sent_messages)

            admin._get_logs_dir = lambda: Path(temp_dir) / "logs-empty"
            await admin.get_logs.callback(admin, ctx, "var:debug")
            assert any("debug" in message and "1" in message for message in sent_messages)

            admin._get_logs_dir = lambda: Path(temp_dir) / "logs-empty"
            await admin.get_logs.callback(admin, ctx, "var:missing")
            assert any("does not exist" in message for message in sent_messages)

            await admin.get_logs.callback(admin, ctx, "bad")
            assert any("Invalid" in message and "log" in message and "var:" in message for message in sent_messages)

        asyncio.run(run_test())
    VariablesService._path = original_path
