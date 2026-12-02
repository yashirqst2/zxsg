"""02_extract_content.py / check_zxsg_login.py 的纯逻辑测试（不启动浏览器）：python -m pytest"""

import importlib.util
import itertools
from pathlib import Path

import pytest

import check_zxsg_login
from common import store as store_mod
from common.store import ThreadStore

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    """根目录脚本以数字开头，不能直接 import，用 importlib 按路径加载。"""
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m02 = load_script("02_extract_content.py")


class FakeElement:
    def __init__(self, text):
        self.text = text


class FakeDriver:
    """只模拟 02 用到的几个接口：楼主帖子 HTML/文本、整页源码、标题元素"""

    def __init__(self, post_html="", post_text="", page_source="", elements=None, title=""):
        self.post_html, self.post_text = post_html, post_text
        self.page_source = page_source
        self.elements = elements or {}
        self.title = title
        self.waited = False

    def execute_script(self, script, *args):
        if "postmessage_" in script:
            return self.post_html if args[0] == "innerHTML" else self.post_text
        if "免费额度" in str(args) or "vipfreeread_submit" in script:
            return None   # 没有免费额度按钮
        return None

    def find_elements(self, by, selector):
        return [FakeElement(t) for t in self.elements.get(selector, [])]


@pytest.mark.parametrize("raw, expected", [
    ("【仙女殿下】调教【上部分】", "【仙女殿下】调教【上部分】"),
    ("【第二部分】续集", "【第二部分】续集"),
    ("【分分S】踩踏【45分钟】", "【分分S】踩踏"),
    ("24979.【A】标题【1:05:02】", "【A】标题"),
    ("标题【 45.5 分钟 】", "标题"),
    ("标题【12:30】", "标题"),
    ("标题【时长66分钟】", "标题"),
])
def test_process_title_only_strips_durations(raw, expected):
    assert m02.ContentExtractor().process_title(raw) == expected


def test_extract_title_prefers_thread_subject_without_waiting():
    driver = FakeDriver(elements={"#thread_subject": ["24979.标题A【66分钟】"], "h1": ["别的"]},
                        title="页面标题 - 足下时光")
    assert m02.ContentExtractor().extract_title(driver) == "标题A"


def test_extract_title_falls_back_to_h1_then_page_title():
    extractor = m02.ContentExtractor()
    assert extractor.extract_title(FakeDriver(elements={"h1": ["H1标题"]}, title="T - 站点")) == "H1标题"
    assert extractor.extract_title(FakeDriver(title="页面标题 - 足下时光")) == "页面标题"


def test_link_in_reply_or_sidebar_is_ignored(monkeypatch):
    """楼主帖子被锁、回复里有别人的链接：不能当成已显示，也不能从整页源码里取链接"""
    other = "https://pan.baidu.com/s/1OTHER 提取码: zzzz"
    driver = FakeDriver(post_html="<div class='locked'>购买主题</div>", post_text="购买主题 才能浏览",
                        page_source="<div>购买主题</div><div class='reply'>" + other + "</div>")
    extractor = m02.ContentExtractor()
    assert not extractor.has_baidu_link(driver)
    assert extractor.unlock_paid_content(driver) == m02.UNLOCK_QUOTA

    extractor.wait_for_page_load = lambda d: True
    extractor.is_logged_in = lambda d: True
    monkeypatch.setattr(m02, "safe_get", lambda d, url: True)
    result = extractor.extract_all_content(driver, "u")
    assert result["baidu_link"] is None and not result["success"]
    assert result["unlock"] == m02.UNLOCK_QUOTA


def test_link_from_first_post_html_fallback(monkeypatch):
    """链接只在楼主帖子的 href 里（文本里没有）时从楼主帖子源码取"""
    html = "<a href='https://pan.baidu.com/s/1ABC'>点此下载</a> 提取码: abcd"
    driver = FakeDriver(post_html=html, post_text="点此下载 提取码: abcd",
                        page_source=html + "<div>https://pan.baidu.com/s/1OTHER</div>")
    extractor = m02.ContentExtractor()
    extractor.wait_for_page_load = lambda d: True
    extractor.is_logged_in = lambda d: True
    monkeypatch.setattr(m02, "safe_get", lambda d, url: True)
    result = extractor.extract_all_content(driver, "u")
    assert result["success"]
    assert result["baidu_link"] == "https://pan.baidu.com/s/1ABC"
    assert result["extract_code"] == "ABCD"
    assert result["unlock"] == m02.UNLOCK_SHOWN


def test_not_paid_without_button():
    driver = FakeDriver(post_text="普通帖子", page_source="<div>普通帖子</div>")
    assert m02.ContentExtractor().unlock_paid_content(driver) == m02.UNLOCK_NOT_PAID


# ---------- BatchProcessor ----------

class FakeBrowser:
    def __init__(self, ok=True):
        self.ok, self.driver, self.closed = ok, object(), False

    def start_browser(self, headless=None):
        return self.ok

    def close_browser(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close_browser()


@pytest.fixture
def processor(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    monkeypatch.setattr(m02, "LINKS_FILE", tmp_path / "links.txt")
    monkeypatch.setattr(m02.time, "sleep", lambda s: None)
    path = tmp_path / "threads.json"
    monkeypatch.setattr(m02, "ThreadStore", lambda: ThreadStore(path))
    seed = ThreadStore(path)
    for tid in ("1", "2", "3", "4"):
        seed.add_link(f"https://www.zuxiashiguang.com/thread-{tid}-1-1.html")
    seed.save()
    p = m02.BatchProcessor()
    p.browser_manager = FakeBrowser()
    return p


def fake_result(url, success=False, unlock=None, need_login=False):
    return {"url": url, "title": "T", "baidu_link": "L" if success else None,
            "extract_code": "ABCD" if success else None, "password": None,
            "success": success, "need_login": need_login, "unlock": unlock}


def test_browser_start_failure_returns_1(processor):
    processor.browser_manager = FakeBrowser(ok=False)
    assert processor.process_all_links() == 1


def test_login_abort_returns_1_and_closes_browser(processor):
    processor.extractor.extract_all_content = lambda d, url: fake_result(url, need_login=True)
    processor.wait_for_manual_login = lambda: False
    assert processor.process_all_links() == 1
    assert processor.browser_manager.closed


def test_some_failed_returns_2_all_ok_returns_0(processor):
    processor.extractor.extract_all_content = lambda d, url: fake_result(url, success="thread-1-" not in url)
    assert processor.process_all_links() == 2
    processor.extractor.extract_all_content = lambda d, url: fake_result(url, success=True)
    assert processor.process_all_links() == 0
    assert processor.process_all_links() == 0   # 没有待提取的帖子


def test_quota_exhausted_recorded_and_batch_stops(processor):
    calls = []

    def extract(d, url):
        calls.append(url)
        return fake_result(url, unlock=m02.UNLOCK_QUOTA)

    processor.extractor.extract_all_content = extract
    assert processor.process_all_links() == 2
    assert len(calls) == m02.QUOTA_STOP_AFTER
    errors = [r.get("extract_error") for r in ThreadStore(processor.store.path) if r.get("extract_status") == "failed"]
    assert errors == [m02.QUOTA_EXHAUSTED_ERROR] * m02.QUOTA_STOP_AFTER


def test_quota_streak_resets_on_other_results(processor):
    results = iter([m02.UNLOCK_QUOTA, m02.UNLOCK_SHOWN, m02.UNLOCK_QUOTA, m02.UNLOCK_SHOWN])
    calls = []

    def extract(d, url):
        calls.append(url)
        return fake_result(url, unlock=next(results))

    processor.extractor.extract_all_content = extract
    processor.process_all_links()
    assert len(calls) == 4


def test_skipped_records_are_not_extracted(processor):
    processor.store.upsert("2", skipped=True)
    processor.store.save()
    calls = []
    processor.extractor.extract_all_content = lambda d, url: calls.append(url) or fake_result(url, success=True)
    assert processor.process_all_links() == 0
    assert len(calls) == 3 and not any("thread-2-" in u for u in calls)


# ---------- check_zxsg_login ----------

class QuitDriver:
    def __init__(self):
        self.quit_called = False

    def quit(self):
        self.quit_called = True


def test_check_login_page_timeout_exits_1(monkeypatch):
    driver = QuitDriver()
    monkeypatch.setattr(check_zxsg_login, "start_browser", lambda: driver)
    monkeypatch.setattr(check_zxsg_login, "safe_get", lambda d, url: True)
    monkeypatch.setattr(check_zxsg_login, "wait_for_ready", lambda d, t: False)
    with pytest.raises(SystemExit) as exc:
        check_zxsg_login.main()
    assert exc.value.code == 1 and driver.quit_called


def test_check_login_timeout_exits_1(monkeypatch):
    driver = QuitDriver()
    clock = itertools.count(0, 100)
    monkeypatch.setattr(check_zxsg_login, "start_browser", lambda: driver)
    monkeypatch.setattr(check_zxsg_login, "safe_get", lambda d, url: True)
    monkeypatch.setattr(check_zxsg_login, "wait_for_ready", lambda d, t: True)
    monkeypatch.setattr(check_zxsg_login, "is_logged_in", lambda d: False)
    monkeypatch.setattr(check_zxsg_login, "quick_logged_in", lambda d: False)
    monkeypatch.setattr(check_zxsg_login.time, "sleep", lambda s: None)
    monkeypatch.setattr(check_zxsg_login.time, "time", lambda: next(clock))
    with pytest.raises(SystemExit) as exc:
        check_zxsg_login.main()
    assert exc.value.code == 1 and driver.quit_called


def test_check_login_detected_by_quick_poll(monkeypatch):
    driver = QuitDriver()
    monkeypatch.setattr(check_zxsg_login, "start_browser", lambda: driver)
    monkeypatch.setattr(check_zxsg_login, "safe_get", lambda d, url: True)
    monkeypatch.setattr(check_zxsg_login, "wait_for_ready", lambda d, t: True)
    monkeypatch.setattr(check_zxsg_login, "is_logged_in", lambda d: False)
    monkeypatch.setattr(check_zxsg_login, "quick_logged_in", lambda d: True)
    monkeypatch.setattr(check_zxsg_login.time, "sleep", lambda s: None)
    check_zxsg_login.main()   # 正常返回，退出码 0
    assert driver.quit_called


def test_check_login_ready_on_interactive_login_page(monkeypatch):
    """未登录时页面停在 interactive：只要登录表单在，wait_for_ready 也应视为就绪"""
    class InteractiveLoginPage:
        def execute_script(self, js):
            # 模拟：readyState 为 interactive，页面只有 #lsform（无 #um/#postlist）
            return "#lsform" in js and "interactive" in js

    monkeypatch.setattr(check_zxsg_login.time, "sleep", lambda s: None)
    assert check_zxsg_login.wait_for_ready(InteractiveLoginPage(), 1) is True
    for marker in ("#um", "#lsform", 'form[name="login"]', '[id^="loginform_"]'):
        assert marker in check_zxsg_login.READY_SELECTOR
