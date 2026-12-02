"""03_save_to_panbaidu 的纯逻辑测试（不启动浏览器）：python -m pytest"""

import importlib.util
import os
import time
from pathlib import Path

import pytest
from selenium.common.exceptions import TimeoutException

from common import store as store_mod
from common.store import ThreadStore

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def m(monkeypatch):
    mod = load_script("03_save_to_panbaidu.py")
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    return mod


URL = "https://pan.baidu.com/share/init?surl=AbC"
CAPTCHA_BODY = "百度安全验证\n请完成下方验证后继续操作\n拖动左侧滑块使图片为正"


class CaptchaDriver:
    current_url = URL

    def __init__(self):
        self.scripts = []

    def execute_script(self, script, *args):
        self.scripts.append(script)
        return {"save": False, "extract": True, "body": CAPTCHA_BODY}


def make_saver(m, driver, headless=True):
    saver = m.BaiduPanSaver()
    saver.driver = driver
    saver.headless = headless
    return saver


def test_captcha_headless_fails_fast_without_resubmitting(m):
    driver = CaptchaDriver()
    saver = make_saver(m, driver)
    saver.submit_extract_code = lambda code: pytest.fail("滑块验证时不应提交提取码")
    ready, error = saver.wait_for_share_page("abcd", URL)
    assert not ready and error.startswith(m.CAPTCHA_ERROR)
    assert not error.startswith(m.PERMANENT_ERRORS)   # 仍可重试


def test_captcha_headed_waits_for_user(m, monkeypatch):
    driver = CaptchaDriver()
    saver = make_saver(m, driver, headless=False)
    saver.submit_extract_code = lambda code: pytest.fail("滑块验证时不应提交提取码")
    clock = [1000.0]
    monkeypatch.setattr(m.time, "time", lambda: clock[0])
    monkeypatch.setattr(m.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    ready, error = saver.wait_for_share_page("abcd", URL)
    assert not ready and error.startswith(m.CAPTCHA_ERROR)
    assert clock[0] - 1000 >= m.CAPTCHA_WAIT   # 超过原来的 40 秒，等用户拖滑块


def test_captcha_skips_browser_restart(m, monkeypatch):
    saver = make_saver(m, CaptchaDriver())
    monkeypatch.setattr(m, "safe_get", lambda driver, url: True)
    saver.restart = lambda: pytest.fail("滑块验证不应重启浏览器")
    saver.dump_failure = lambda record: ""
    ok, message, _ = saver.save_entry({"tid": "1", "baidu_link": "https://pan.baidu.com/s/1AbC",
                                       "extract_code": "abcd"})
    assert not ok and message.startswith(m.CAPTCHA_ERROR)


def test_direct_transfer_timeout_does_not_fall_back(m):
    class Driver:
        timeouts = []

        def set_script_timeout(self, t):
            self.timeouts.append(t)

        def execute_async_script(self, *args):
            raise TimeoutException("timeout")

    saver = make_saver(m, Driver())
    assert saver.direct_transfer() == (False, m.TRANSFER_UNKNOWN_ERROR, None)
    assert Driver.timeouts == [m.TRANSFER_TIMEOUT + 5, m.DEFAULT_SCRIPT_TIMEOUT]


def test_direct_transfer_falls_back_only_when_not_attempted(m):
    class Driver:
        def set_script_timeout(self, t):
            pass

        def execute_async_script(self, *args):
            return {"attempted": False, "reason": "缺少参数: bdstoken"}

    assert make_saver(m, Driver()).direct_transfer() is None


def test_dump_failure_prunes_by_mtime_and_keeps_new_file(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "DEBUG_DIR", tmp_path)
    monkeypatch.setattr(m, "KEEP_DEBUG_FILES", 3)
    old = time.time() - 1000
    for i, tid in enumerate(["59695", "74921", "80000"]):   # 名字比新 tid 大，但更旧
        png = tmp_path / f"{tid}_20261015_13000{i}.png"
        png.write_bytes(b"x")
        png.with_suffix(".txt").write_text("t", encoding="utf-8")
        os.utime(png, (old + i, old + i))

    class Driver:
        current_url, title = URL, "t"

        def execute_script(self, script):
            return "页面"

        def save_screenshot(self, path):
            Path(path).write_bytes(b"png")

    note = make_saver(m, Driver()).dump_failure({"tid": "100199"})
    names = sorted(p.name.split("_")[0] for p in tmp_path.glob("*.png"))
    assert names == ["100199", "74921", "80000"]
    assert not (tmp_path / "59695_20261015_130000.txt").exists()
    assert "100199_" in note


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    return ThreadStore(tmp_path / "threads.json")


class FakeSaver:
    def __init__(self, result):
        self.result = result

    def save_entry(self, record):
        return self.result

    def restart(self):
        pass


DOWNSTREAM = {"unzip_status": "ok", "unzip_error": None, "unzipped_at": "t", "rename_status": "ok",
              "rename_error": None, "renamed_to": "x.mp4", "renamed_at": "t", "not_found_count": 2}


def test_redo_with_new_file_name_clears_downstream(m, store):
    record = store.upsert("1", baidu_link="L1", file_name="OLD", save_status="ok", **DOWNSTREAM)
    ok, _ = m.process(FakeSaver((True, "转存成功", "NEW")), store, record, "[1/1]")
    record = store.get("1")
    assert ok and record["file_name"] == "NEW"
    assert all(record[k] is None for k in m.DOWNSTREAM_FIELDS)


def test_redo_failed_attempt_with_new_name_still_clears_downstream(m, store):
    record = store.upsert("1", baidu_link="L1", file_name="OLD", save_status="ok", **DOWNSTREAM)
    ok, _ = m.process(FakeSaver((False, "转存请求超时，结果未知", "NEW")), store, record, "[1/2]")
    record = store.get("1")
    assert not ok and record["file_name"] == "NEW"
    assert all(record[k] is None for k in m.DOWNSTREAM_FIELDS)
    # 下一次重试同名成功：下游状态保持清空
    ok, _ = m.process(FakeSaver((True, "转存成功", "new")), store, record, "[2/2]")
    record = store.get("1")
    assert ok and all(record[k] is None for k in m.DOWNSTREAM_FIELDS)


def test_redo_with_same_file_name_keeps_downstream(m, store):
    record = store.upsert("1", baidu_link="L1", file_name="Same", save_status="ok", **DOWNSTREAM)
    m.process(FakeSaver((True, "已转存", "same")), store, record, "[1/1]")
    assert store.get("1")["unzip_status"] == "ok" and store.get("1")["rename_status"] == "ok"


def test_summary_keeps_permanent_failures_from_earlier_rounds(m, store, monkeypatch, capsys):
    a = {"tid": "A", "title": "过期", "baidu_link": "LA"}
    b = {"tid": "B", "title": "超时", "baidu_link": "LB"}
    calls = []

    def fake_process(saver, store, record, label):
        calls.append(record["tid"])
        if record["tid"] == "A":
            return False, "分享已失效：啊哦，你来晚了"
        return len(calls) > 2, "超时"

    monkeypatch.setattr(m, "process", fake_process)
    success, permanent, failed = m.save_all(FakeSaver(None), store, [a, b])
    assert calls == ["A", "B", "B"]
    assert success == 1 and [r["tid"] for r, _ in permanent] == ["A"] and failed == []
    m.print_summary(success, permanent, failed, headless=True)
    out = capsys.readouterr().out
    assert "失败: 1" in out and "过期" in out and "需要换新的分享链接" in out


def test_summary_hints_headed_mode_for_captcha(m, capsys):
    m.print_summary(0, [], [({"title": "T"}, m.CAPTCHA_ERROR + "：无头模式下无法通过")], headless=True)
    assert '$env:HEADLESS="false"' in capsys.readouterr().out


def test_select_redo_ignores_skipped(m):
    records = [{"tid": "1", "save_status": "ok", "skipped": True}, {"tid": "2", "save_status": "ok"}]
    assert [r["tid"] for r in m.select_redo(records, "all")] == ["2"]


def run_main(m, monkeypatch, store, saver_cls, argv=()):
    monkeypatch.setattr(m, "ThreadStore", lambda: store)
    monkeypatch.setattr(m, "BaiduPanSaver", saver_cls)
    monkeypatch.setattr("sys.argv", ["03", *argv])
    with pytest.raises(SystemExit) as exc:
        m.main()
    return exc.value.code


class MainSaver:
    logged_in = True
    closed = False
    headless = True

    def start(self):
        pass

    def close(self):
        MainSaver.closed = True

    def is_logged_in(self):
        return self.logged_in


def test_main_exits_1_when_not_logged_in(m, store, monkeypatch):
    store.upsert("1", extract_status="ok", baidu_link="L", extract_code="c")
    monkeypatch.setattr(MainSaver, "logged_in", False)
    MainSaver.closed = False
    assert run_main(m, monkeypatch, store, MainSaver) == 1
    assert MainSaver.closed


def test_main_exits_2_when_links_still_fail(m, store, monkeypatch):
    store.upsert("1", extract_status="ok", baidu_link="L", extract_code="c")
    store.upsert("2", extract_status="ok", baidu_link="L2", extract_code="c", skipped=True)
    seen = []
    monkeypatch.setattr(m, "save_all", lambda saver, store, pending: (
        seen.extend(r["tid"] for r in pending) or (0, [], [({"title": "T"}, "超时")])))
    assert run_main(m, monkeypatch, store, MainSaver) == 2
    assert seen == ["1"]   # skipped 的不处理
