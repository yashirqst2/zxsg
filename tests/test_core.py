"""不需要浏览器的核心逻辑测试：python -m pytest"""

import importlib.util
from pathlib import Path

import pytest

from common import store as store_mod
from common.store import ThreadStore, archive_base_name, thread_id

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    """根目录脚本以数字开头，不能直接 import，用 importlib 按路径加载。"""
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("url, tid", [
    ("https://www.zuxiashiguang.com/thread-157370-1-3.html", "157370"),
    ("https://www.zuxiashiguang.com/forum.php?mod=viewthread&tid=158172&highlight=x", "158172"),
    ("https://www.zuxiashiguang.com/forum.php?mod=forumdisplay&fid=2", None),
])
def test_thread_id(url, tid):
    assert thread_id(url) == tid


@pytest.mark.parametrize("name, base", [
    ("TJSP-102196.7z", "TJSP-102196"),
    ("TLZB-1.7z.001", "TLZB-1"),
    ("a.part2.rar", "a"),
    ("b.zip", "b"),
])
def test_archive_base_name(name, base):
    assert archive_base_name(name) == base


def test_concurrent_saves_do_not_overwrite_each_other(tmp_path, monkeypatch):
    """两个脚本各自持有旧数据时，后保存的一方不能覆盖先保存一方写入的字段"""
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    path = tmp_path / "threads.json"
    seed = ThreadStore(path)
    seed.upsert("1", title="T", extract_status="ok", baidu_link="L", extract_code="ABCD")
    seed.save()

    saver, unzipper = ThreadStore(path), ThreadStore(path)   # 同时启动的 03 和 04
    saver.upsert("1", save_status="ok")
    saver.save()
    unzipper.upsert("1", unzip_status="ok")
    unzipper.save()

    record = ThreadStore(path).get("1")
    assert record["save_status"] == "ok" and record["unzip_status"] == "ok"
    assert record["title"] == "T"
    assert not (tmp_path / "threads.json.lock").exists()


class TestExtractCode:
    extractor = load_script("02_extract_content.py").ContentExtractor()

    def test_labelled_code(self):
        text = "链接: https://pan.baidu.com/s/1abc 提取码: ab12 解压密码：www.x.com"
        assert self.extractor.extract_code(text) == "AB12"
        assert self.extractor.extract_password(text) == "www.x.com"

    def test_code_from_pwd_param(self):
        assert self.extractor.extract_code("https://pan.baidu.com/s/1abc?pwd=Zx9q") == "ZX9Q"

    def test_password_is_not_taken_as_code(self):
        assert self.extractor.extract_code("解压密码: abcd 链接 https://pan.baidu.com/s/1abc") is None


class TestTransferResponse:
    parse = staticmethod(load_script("03_save_to_panbaidu.py").BaiduPanSaver.parse_transfer_response)

    def test_success(self):
        body = '{"errno":0,"extra":{"list":[{"from":"/TJSP-1.7z","to":"/nztd/TJSP-1.7z"}]},"show_msg":""}'
        assert self.parse({"status": 200, "body": body}) == (True, "转存成功", "TJSP-1")

    def test_already_saved_counts_as_success(self):
        body = '{"errno":4,"duplicated":{"list":[{"path":"/nztd/TJSP-1.7z"}]},"show_msg":"文件已转存"}'
        ok, _, name = self.parse({"status": 200, "body": body})
        assert ok and name == "TJSP-1"

    def test_failure(self):
        ok, message, _ = self.parse({"status": 200, "body": '{"errno":-9,"show_msg":"分享已失效"}'})
        assert not ok and "分享已失效" in message


def test_find_videos_matches_exact_name_and_subfolder(tmp_path, monkeypatch):
    rename = load_script("05_rename_mp4_files.py")
    for name in ["TJSP-1.mp4", "TJSP-1_2.mp4", "TJSP-10.mp4", "TJSP-1.txt"]:
        (tmp_path / name).write_text("x")
    (tmp_path / "TJSP-2").mkdir()
    (tmp_path / "TJSP-2" / "1.mp4").write_text("x")

    assert [p.name for p in rename.find_videos(tmp_path, "TJSP-1")] == ["TJSP-1.mp4", "TJSP-1_2.mp4"]
    assert [p.name for p in rename.find_videos(tmp_path, "TJSP-2")] == ["1.mp4"]


@pytest.mark.parametrize("record, expected", [
    ({"extract_status": "failed", "extract_error": "缺少提取码"}, (2, "failed", "缺少提取码")),
    ({"extract_status": "ok"}, (3, "pending", None)),
    ({"extract_status": "ok", "save_status": "ok"}, (4, "pending", None)),
    ({"extract_status": "ok", "save_status": "ok", "unzip_status": "ok", "rename_status": "not_found"},
     (5, "not_found", None)),
    ({"extract_status": "ok", "save_status": "ok", "unzip_status": "ok", "rename_status": "ok"}, None),
])
def test_status_current_step(record, expected):
    import status
    assert status.current_step(record) == expected


def test_add_link_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "EXPORT_FILE", tmp_path / "export.txt")
    s = ThreadStore(tmp_path / "threads.json")
    assert s.add_link("https://www.zuxiashiguang.com/thread-1-1-1.html")
    assert [r["tid"] for r in s.pending_extraction()] == ["1"]
    s.upsert("1", extract_status="ok", title="T")
    assert not s.add_link("https://www.zuxiashiguang.com/forum.php?mod=viewthread&tid=1")
    assert s.get("1")["extract_status"] == "ok" and s.pending_extraction() == []


def test_select_redo():
    select = load_script("03_save_to_panbaidu.py").select_redo
    records = [
        {"tid": "1", "save_status": "ok", "saved_at": "2026-10-08T10:00:00"},
        {"tid": "2", "save_status": "ok", "saved_at": "2026-10-09T18:00:00"},
        {"tid": "3", "save_status": "ok", "saved_at": "2026-10-09T18:20:00"},
        {"tid": "4", "save_status": "failed"},
    ]
    tids = lambda rs: sorted(r["tid"] for r in rs)
    assert tids(select(records, "last")) == ["2", "3"]
    assert tids(select(records, "all")) == ["1", "2", "3"]
    assert tids(select(records, "2026-10-09 18:10")) == ["3"]
    assert tids(select(records, "1,4")) == ["1"]   # 未转存成功的不算重做


def test_share_key_matches_both_url_forms():
    key = load_script("03_save_to_panbaidu.py").share_key("https://pan.baidu.com/s/1TXItXt0fQv1TQHG4mLQTeg")
    assert key == "TXItXt0fQv1TQHG4mLQTeg"
    assert key in "https://pan.baidu.com/s/1TXItXt0fQv1TQHG4mLQTeg?pwd=X1WJ"
    assert key in "https://pan.baidu.com/share/init?surl=TXItXt0fQv1TQHG4mLQTeg&pwd=X1WJ"


def test_clean_filename():
    from common.store import clean_filename
    assert clean_filename(r'a\b/c:d*?"<>|  e.') == "a_b_c_d______ e"


def test_file_name_conflict_diagnosis(tmp_path):
    import status
    records = [
        {"tid": "1", "file_name": "TLZB-1", "baidu_link": "A", "title": "甲"},
        {"tid": "2", "file_name": "TLZB-1", "baidu_link": "B", "title": "乙"},
        {"tid": "3", "file_name": "TLZB-3", "baidu_link": "C", "title": "丙"},
        {"tid": "4", "file_name": "TLZB-4", "baidu_link": "D", "title": "丁"},
    ]
    conflicts = status.file_name_conflicts(records)
    assert sorted(conflicts) == ["1", "2"]

    downloads, videos = tmp_path / "dl", tmp_path / "mp4"
    downloads.mkdir(); videos.mkdir()
    (downloads / "TLZB-3.7z").write_text("x")
    assert "--redo 2" in status.diagnose_not_found(records[1], conflicts, downloads, videos)
    assert "还在下载目录" in status.diagnose_not_found(records[2], conflicts, downloads, videos)
    assert "还没在百度网盘客户端下载" in status.diagnose_not_found(records[3], conflicts, downloads, videos)


def test_prune_reports_keeps_latest(tmp_path):
    rename = load_script("05_rename_mp4_files.py")
    for day in range(1, 26):
        (tmp_path / f"rename_report_202610{day:02d}_120000.txt").write_text("x")
    rename.prune_reports(tmp_path, keep=20)
    remaining = sorted(p.name for p in tmp_path.glob("rename_report_*.txt"))
    assert len(remaining) == 20 and remaining[0] == "rename_report_20261006_120000.txt"


def test_video_tag_and_cleanup(tmp_path):
    rename = load_script("05_rename_mp4_files.py")
    sub = tmp_path / "TJSP-1"
    sub.mkdir()
    for name in ["meina.mp4", "2.mp4", "ZXSG.jpg", "资源来自于足下时光.txt", "广告.url"]:
        (sub / name).write_text("x", encoding="utf-8")
    assert rename.video_tag(sub / "meina.mp4", "TJSP-1", tmp_path) == "meina"
    assert rename.video_tag(sub / "2.mp4", "TJSP-1", tmp_path) == "2"   # 纯数字保留原编号
    assert rename.video_tag(tmp_path / "TJSP-1_xingtan.mp4", "TJSP-1", tmp_path) == "xingtan"
    assert rename.video_tag(tmp_path / "TJSP-1_2.mp4", "TJSP-1", tmp_path) == "2"
    assert rename.video_tag(tmp_path / "TJSP-1.mp4", "TJSP-1", tmp_path) is None

    (sub / "meina.mp4").unlink(); (sub / "2.mp4").unlink()   # 视频已被移走
    assert rename.cleanup_folder(sub) == [] and not sub.exists()

    keep = tmp_path / "TJSP-2"; keep.mkdir()
    (keep / "ZXSG.jpg").write_text("x"); (keep / "说明.txt").write_text("x", encoding="utf-8")
    assert rename.cleanup_folder(keep) == ["说明.txt"] and keep.exists()


def test_forgotten_downloads():
    from datetime import datetime
    import status
    now = datetime(2026, 10, 14, 12, 0)
    records = [
        {"tid": "1", "file_name": "OLD", "save_status": "ok", "saved_at": "2026-10-13T08:00:00"},
        {"tid": "2", "file_name": "NEW", "save_status": "ok", "saved_at": "2026-10-14T10:00:00"},
        {"tid": "3", "file_name": "HAVE", "save_status": "ok", "saved_at": "2026-10-13T08:00:00"},
        {"tid": "4", "file_name": "DONE", "save_status": "ok", "saved_at": "2026-10-13T08:00:00", "unzip_status": "ok"},
    ]
    assert [r["tid"] for r in status.forgotten_downloads(records, {"have"}, now)] == ["1"]


def test_dump_failure_saves_page_text(tmp_path, monkeypatch):
    saver_mod = load_script("03_save_to_panbaidu.py")
    monkeypatch.setattr(saver_mod, "DEBUG_DIR", tmp_path)

    class FakeDriver:
        current_url, title = "https://pan.baidu.com/s/1abc", "百度网盘"
        def execute_script(self, _):
            return "\n访问过于频繁，请稍后再试\n其它内容"
        def save_screenshot(self, path):
            Path(path).write_bytes(b"png")

    saver = saver_mod.BaiduPanSaver()
    saver.driver = FakeDriver()
    note = saver.dump_failure({"tid": "61599"})
    assert "访问过于频繁" in note
    assert len(list(tmp_path.glob("61599_*.png"))) == 1
    assert "访问过于频繁" in next(tmp_path.glob("61599_*.txt")).read_text(encoding="utf-8")
