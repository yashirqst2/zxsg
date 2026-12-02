"""skipped 标记、配置读取、threads.json 重试、01 标签页过滤、run_pipeline 退出码：python -m pytest"""

import importlib.util
import json
import os
from pathlib import Path

import pytest

from common import config as config_mod
from common import store as store_mod
from common.store import ThreadStore

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    """根目录脚本以数字开头，不能直接 import，用 importlib 按路径加载。"""
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SAVED_NOT_UNZIPPED = {"extract_status": "ok", "baidu_link": "L", "extract_code": "ABCD",
                      "save_status": "ok", "file_name": "TJSP-1",
                      "saved_at": "2026-10-13T08:00:00"}


def test_skipped_is_done_and_not_forgotten():
    from datetime import datetime
    import status
    skipped = {"tid": "1", **SAVED_NOT_UNZIPPED, "skipped": True}
    pending = {"tid": "2", **SAVED_NOT_UNZIPPED, "file_name": "TJSP-2"}
    assert status.current_step(skipped) is None
    assert status.current_step(pending) == (4, "pending", None)
    now = datetime(2026, 10, 14, 12, 0)
    assert [r["tid"] for r in status.forgotten_downloads([skipped, pending], set(), now)] == ["2"]
    assert [r["tid"] for r in status.waiting_downloads([skipped, pending])] == ["2"]


def test_set_skipped_and_unskip(tmp_path, monkeypatch):
    import status
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    path = tmp_path / "threads.json"
    seed = ThreadStore(path)
    seed.upsert("1", **SAVED_NOT_UNZIPPED)
    seed.upsert("2", **SAVED_NOT_UNZIPPED)
    seed.save()

    assert status.parse_tids(["1, 2", "3"]) == ["1", "2", "3"]
    assert status.set_skipped(ThreadStore(path), ["1", "2", "9"], True) == ["9"]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["1"]["skipped"] is True and data["2"]["skipped"] is True and "9" not in data

    status.set_skipped(ThreadStore(path), ["2"], False)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["1"]["skipped"] is True and data["2"]["skipped"] is False


def test_status_rejects_unknown_flag(monkeypatch):
    import status
    monkeypatch.setattr("sys.argv", ["status.py", "--dryrun"])
    with pytest.raises(SystemExit) as e:
        status.main()
    assert e.value.code == 2   # argparse 用法错误，不会读取/写入 threads.json


def test_save_retries_replace_on_permission_error(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    monkeypatch.setattr(store_mod.time, "sleep", lambda _: None)
    real_replace, calls = os.replace, []

    def flaky_replace(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("[WinError 5] 拒绝访问")
        real_replace(src, dst)

    monkeypatch.setattr(store_mod.os, "replace", flaky_replace)
    s = ThreadStore(tmp_path / "threads.json")
    s.upsert("1", title="T")
    s.save()
    assert len(calls) == 3 and ThreadStore(tmp_path / "threads.json").get("1")["title"] == "T"


def test_retry_gives_up_after_attempts(monkeypatch):
    monkeypatch.setattr(store_mod.time, "sleep", lambda _: None)

    def always_fail():
        raise PermissionError("locked")

    with pytest.raises(PermissionError):
        store_mod._retry_on_permission_error(always_fail, attempts=3)


def test_config_with_bom_is_read(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"paths": {"mp4_dir": "E:/mp4"}}).encode("utf-8"))
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    cfg = config_mod.load_config()
    assert cfg["paths"]["mp4_dir"] == "E:/mp4"
    assert cfg["paths"]["baidu_download"] == config_mod.DEFAULTS["paths"]["baidu_download"]


@pytest.mark.parametrize("content", ['{"paths": {', '[1, 2]'])
def test_config_parse_error_is_fatal(tmp_path, monkeypatch, content):
    path = tmp_path / "config.json"
    path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    with pytest.raises(SystemExit) as e:
        config_mod.load_config()
    assert e.value.code == 1


def test_split_thread_links_only_counts_threads():
    split = load_script("01_cleanup_and_extract.py").split_thread_links
    tabs = [
        {"url": "https://www.zuxiashiguang.com/thread-1-1-1.html"},
        {"url": "https://www.zuxiashiguang.com/forum.php?mod=viewthread&tid=2&extra=page%3D1"},
        {"url": "https://www.zuxiashiguang.com/thread-1-2-1.html"},            # 同一帖子的第 2 页
        {"url": "https://www.zuxiashiguang.com/forum-2-1.html"},               # 版块列表
        {"url": "https://www.zuxiashiguang.com/forum.php?mod=forumdisplay&fid=2"},
        {"url": "https://www.example.com/thread-3-1-1.html"},                  # 其它网站
        {"url": "edge://newtab/"},
        {},
    ]
    links, ignored = split(tabs)
    assert links == ["https://www.zuxiashiguang.com/thread-1-1-1.html",
                     "https://www.zuxiashiguang.com/forum.php?mod=viewthread&tid=2&extra=page%3D1"]
    assert ignored == 2


def test_print_status_prints_once(capsys):
    mod = load_script("01_cleanup_and_extract.py")
    mod.print_status("你好", "INFO")
    assert capsys.readouterr().out.count("你好") == 1


@pytest.mark.parametrize("argv, code", [(["--help"], 0), (["--dryrun"], 2)])
def test_01_args_do_not_run(monkeypatch, argv, code):
    mod = load_script("01_cleanup_and_extract.py")

    def boom(*a, **k):
        raise AssertionError("不应真的执行清理/提取")
    monkeypatch.setattr(mod, "CleanupAndExtractManager", boom)
    monkeypatch.setattr("sys.argv", ["01_cleanup_and_extract.py", *argv])
    with pytest.raises(SystemExit) as e:
        mod.main()
    assert e.value.code == code


@pytest.mark.parametrize("codes, exit_code, ran", [
    ([0, 0, 0], None, 3),
    ([0, 2, 0], 2, 3),    # 部分失败：继续后面的步骤，最后退出码 2
    ([0, 1, 0], 1, 2),    # 严重错误：立即停止
])
def test_pipeline_exit_codes(monkeypatch, codes, exit_code, ran):
    import run_pipeline
    results = iter(codes)
    calls = []
    monkeypatch.setattr(run_pipeline, "run", lambda title, script: calls.append(title) or next(results))
    monkeypatch.setattr(run_pipeline, "wait_for_download", lambda: None)
    monkeypatch.setattr("sys.argv", ["run_pipeline.py", "--to", "3"])
    if exit_code is None:
        run_pipeline.main()
    else:
        with pytest.raises(SystemExit) as e:
            run_pipeline.main()
        assert e.value.code == exit_code
    assert len(calls) == ran


def test_pipeline_skips_pause_when_nothing_to_download(monkeypatch, capsys):
    import run_pipeline
    monkeypatch.setattr(run_pipeline, "ThreadStore",
                        lambda: [{"tid": "1", **SAVED_NOT_UNZIPPED, "skipped": True}])
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("不应暂停"))
    run_pipeline.wait_for_download()
    assert "跳过暂停" in capsys.readouterr().out


def test_pipeline_lists_waiting_downloads(monkeypatch, capsys, tmp_path):
    import run_pipeline
    monkeypatch.setattr(run_pipeline, "ThreadStore",
                        lambda: [{"tid": "1", **SAVED_NOT_UNZIPPED, "title": "标题甲"}])
    monkeypatch.setattr(run_pipeline.config, "get", lambda path, default=None: str(tmp_path / "dl"))
    prompts = []
    monkeypatch.setattr("builtins.input", lambda prompt="": prompts.append(prompt))
    run_pipeline.wait_for_download()
    out = capsys.readouterr().out
    assert "TJSP-1" in out and "标题甲" in out and len(prompts) == 1
