"""04 解压步骤的选择逻辑、参数和退出码测试（不调用 7z）"""

import importlib.util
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
def m04(tmp_path, monkeypatch):
    module = load_script("04_open_and_decrypt_files.py")
    src, out = tmp_path / "download", tmp_path / "mp4"
    src.mkdir()
    seven = tmp_path / "7z.exe"
    seven.write_text("")
    monkeypatch.setattr(module, "SOURCE_DIR", src)
    monkeypatch.setattr(module, "EXTRACT_TO", out)
    monkeypatch.setattr(module, "SEVEN_ZIP", str(seven))
    monkeypatch.setattr(module, "DELETE_AFTER_EXTRACT", False)
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    path = tmp_path / "threads.json"
    seed = ThreadStore(path)
    seed.upsert("1", title="已解压", file_name="A", unzip_status="ok")
    seed.upsert("2", title="失败过", file_name="B", unzip_status="failed")
    seed.upsert("3", title="新的", file_name="C")
    seed.upsert("4", title="跳过的", file_name="D", skipped=True)
    seed.save()
    monkeypatch.setattr(module, "ThreadStore", lambda: ThreadStore(path))
    for name in ["A.7z", "B.7z", "C.7z", "D.7z", "other.zip"]:
        (src / name).write_text("")
    calls = []

    def fake_extract(archive, passwords):
        calls.append(archive.name)
        return archive.name != "B.7z", "Wrong password", passwords[0]
    monkeypatch.setattr(module, "extract", fake_extract)
    module.calls = calls
    module.store_path = path
    return module


def actions(m04, **kw):
    store = m04.ThreadStore()
    return {a.name: act for a, _, act in m04.plan(m04.find_archives(), store, **kw)}


def test_plan_default(m04):
    assert actions(m04) == {"A.7z": "done", "B.7z": "extract", "C.7z": "extract",
                            "D.7z": "skipped", "other.zip": "unmatched"}


def test_plan_force_and_all(m04):
    acts = actions(m04, force=True, include_all=True)
    assert acts["A.7z"] == "extract" and acts["other.zip"] == "extract"
    assert acts["D.7z"] == "skipped"


def test_main_skips_done_and_exits_2_on_failure(m04, capsys):
    with pytest.raises(SystemExit) as e:
        m04.main([])
    assert e.value.code == 2
    assert sorted(m04.calls) == ["B.7z", "C.7z"]
    out = capsys.readouterr().out
    assert "跳过 1 个已解压的（下次运行 01 会清理）" in out
    assert "不是流程转存的文件" in out
    saved = ThreadStore(m04.store_path)
    assert saved.get("3")["unzip_status"] == "ok"
    assert saved.get("2")["unzip_status"] == "failed"


def test_main_success_exits_0(m04):
    (m04.SOURCE_DIR / "B.7z").unlink()
    m04.main([])
    assert sorted(m04.calls) == ["C.7z"]


def test_dry_run_does_not_extract(m04, capsys):
    m04.main(["--dry-run"])
    assert m04.calls == []
    out = capsys.readouterr().out
    assert "A.7z（已解压）" in out and "other.zip（未找到对应帖子）" in out
    assert ThreadStore(m04.store_path).get("3").get("unzip_status") is None


def test_missing_source_or_7z_exits_1(m04, tmp_path, monkeypatch):
    monkeypatch.setattr(m04, "SEVEN_ZIP", str(tmp_path / "no-7z.exe"))
    with pytest.raises(SystemExit) as e:
        m04.main([])
    assert e.value.code == 1
    monkeypatch.setattr(m04, "SOURCE_DIR", tmp_path / "missing")
    with pytest.raises(SystemExit) as e:
        m04.main([])
    assert e.value.code == 1


def test_unknown_flag_errors(m04):
    with pytest.raises(SystemExit) as e:
        m04.parse_args(["--dryrun"])
    assert e.value.code == 2
    assert m04.calls == []
