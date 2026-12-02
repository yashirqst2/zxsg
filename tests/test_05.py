"""05 重命名的测试：python -m pytest tests/test_05.py"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from common import store as store_mod
from common.store import ThreadStore

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def rename(tmp_path, monkeypatch):
    """加载 05，并把视频目录、状态文件、报告都指向 tmp_path"""
    module = load_script("05_rename_mp4_files.py")
    mp4_dir = tmp_path / "mp4"
    mp4_dir.mkdir()
    state = tmp_path / "threads.json"
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    monkeypatch.setattr(module, "MP4_DIRECTORY", mp4_dir)
    monkeypatch.setattr(module, "VIDEO_EXTENSIONS", {".mp4"})
    monkeypatch.setattr(module, "JUNK_PATTERNS", ["*.url"])
    monkeypatch.setattr(module, "REPORT_FILE", tmp_path / "reports" / "rename_report_x.txt")
    monkeypatch.setattr(module, "ThreadStore", lambda: ThreadStore(state))
    monkeypatch.setattr(sys, "argv", ["05_rename_mp4_files.py"])
    module.mp4_dir, module.state = mp4_dir, state
    return module


def write_records(path: Path, *records):
    path.write_text(json.dumps({r["tid"]: r for r in records}, ensure_ascii=False), encoding="utf-8")


def record(tid, file_name, title, **extra):
    return {"tid": tid, "file_name": file_name, "title": title, "unzip_status": "ok", **extra}


def test_cleanup_failure_still_saves_rename_ok(rename, monkeypatch):
    folder = rename.mp4_dir / "TJSP-1"
    folder.mkdir()
    (folder / "1.mp4").write_text("x")
    (folder / "2.mp4").write_text("x")
    write_records(rename.state, record("1", "TJSP-1", "标题"))

    def boom(_folder):
        raise PermissionError("[WinError 32] 文件被占用")
    monkeypatch.setattr(rename, "cleanup_folder", boom)

    rename.main()  # 不应抛出异常

    saved = json.loads(rename.state.read_text(encoding="utf-8"))["1"]
    assert saved["rename_status"] == "ok"
    assert sorted(saved["renamed_to"]) == ["标题_1.mp4", "标题_2.mp4"]


def test_rmdir_failure_does_not_abort(rename, monkeypatch):
    folder = rename.mp4_dir / "TJSP-1"
    folder.mkdir()
    (folder / "a.mp4").write_text("x")
    (folder / "ad.url").write_text("x")
    write_records(rename.state, record("1", "TJSP-1", "标题"))

    def boom(self):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "rmdir", boom)

    rename.main()

    saved = json.loads(rename.state.read_text(encoding="utf-8"))["1"]
    assert saved["rename_status"] == "ok"
    assert not (folder / "ad.url").exists()


def test_cleanup_removes_read_only_junk(rename, tmp_path):
    import os
    import stat
    folder = tmp_path / "f"
    folder.mkdir()
    junk = folder / "ad.url"
    junk.write_text("x")
    os.chmod(junk, stat.S_IREAD)
    assert rename.cleanup_folder(folder) == []
    assert not folder.exists()


def test_save_after_each_record(rename, monkeypatch):
    (rename.mp4_dir / "A-1.mp4").write_text("x")
    (rename.mp4_dir / "B-1.mp4").write_text("x")
    write_records(rename.state, record("1", "A-1", "甲"), record("2", "B-1", "乙"))

    calls = []
    real_rename = Path.rename

    def rename_then_crash(self, target):
        if calls:
            raise KeyboardInterrupt
        calls.append(self)
        return real_rename(self, target)
    monkeypatch.setattr(Path, "rename", rename_then_crash)

    with pytest.raises(KeyboardInterrupt):
        rename.main()
    saved = json.loads(rename.state.read_text(encoding="utf-8"))
    assert saved["1"]["rename_status"] == "ok"
    assert "rename_status" not in saved["2"]


def test_natural_sort_and_numeric_tags(rename):
    folder = rename.mp4_dir / "TJSP-1"
    folder.mkdir()
    for n in [1, 2, 10, 3]:
        (folder / f"{n}.mp4").write_text(str(n))
    write_records(rename.state, record("1", "TJSP-1", "标题"))

    assert [p.name for p in rename.find_videos(rename.mp4_dir, "TJSP-1")] == ["1.mp4", "2.mp4", "3.mp4", "10.mp4"]
    rename.main()
    for n in [1, 2, 3, 10]:
        assert (rename.mp4_dir / f"标题_{n}.mp4").read_text() == str(n)


@pytest.mark.parametrize("stem, tag", [("meina", "meina"), ("2", "2"), ("", None)])
def test_video_tag(rename, stem, tag):
    assert rename.video_tag(rename.mp4_dir / f"TJSP-1{'_' + stem if stem else ''}.mp4", "TJSP-1",
                            rename.mp4_dir) == tag


def test_skipped_records_ignored(rename):
    (rename.mp4_dir / "A-1.mp4").write_text("x")
    write_records(rename.state, record("1", "A-1", "甲", skipped=True))
    rename.main()
    assert (rename.mp4_dir / "A-1.mp4").exists()
    assert "rename_status" not in json.loads(rename.state.read_text(encoding="utf-8"))["1"]


def test_unknown_flag_errors(rename, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["05_rename_mp4_files.py", "--dryrun"])
    with pytest.raises(SystemExit) as exc:
        rename.main()
    assert exc.value.code == 2  # argparse 报错


def test_dry_run_changes_nothing(rename, monkeypatch):
    (rename.mp4_dir / "A-1.mp4").write_text("x")
    write_records(rename.state, record("1", "A-1", "甲"))
    monkeypatch.setattr(sys, "argv", ["05_rename_mp4_files.py", "--dry-run"])
    rename.main()
    assert (rename.mp4_dir / "A-1.mp4").exists()


def test_exit_2_when_rename_fails(rename, monkeypatch):
    (rename.mp4_dir / "A-1.mp4").write_text("x")
    write_records(rename.state, record("1", "A-1", "甲"))

    def boom(self, target):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "rename", boom)
    with pytest.raises(SystemExit) as exc:
        rename.main()
    assert exc.value.code == 2
    assert json.loads(rename.state.read_text(encoding="utf-8"))["1"]["rename_status"] == "failed"


def test_missing_dir_exits_1(rename, monkeypatch, tmp_path):
    monkeypatch.setattr(rename, "MP4_DIRECTORY", tmp_path / "nope")
    with pytest.raises(SystemExit) as exc:
        rename.main()
    assert exc.value.code == 1
