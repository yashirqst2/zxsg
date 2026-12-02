"""
MP4文件重命名模块
按 runtime/state/threads.json 中记录的网盘文件名（如 TJSP-107447）找到解压出的视频，重命名为帖子标题。

- 只匹配文件名完全相同，或"文件名 + 分隔符"开头的视频（如 TJSP-107447_1.mp4），
  不会把 TJSP-1074470.mp4 之类的文件误认为 TJSP-107447。
- 每个文件的处理结果都会打印出来，并写入 runtime/reports/rename_report_<时间>.txt。

使用方法:
python 05_rename_mp4_files.py            # 执行重命名
python 05_rename_mp4_files.py --dry-run  # 只预览，不改文件
"""

import argparse
import os
import re
import stat
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from common import config
from common.config import REPORTS_DIR
from common.store import ThreadStore, clean_filename, is_junk_file, now

MP4_DIRECTORY = Path(config.get("paths.mp4_dir"))
VIDEO_EXTENSIONS = {e.lower() for e in config.get("rename.video_extensions", [".mp4"])}
JUNK_PATTERNS = config.get("extractor.junk_patterns", [])
# 每次运行生成一份带时间的报告，不覆盖之前的
REPORT_FILE = REPORTS_DIR / f"rename_report_{datetime.now():%Y%m%d_%H%M%S}.txt"
KEEP_REPORTS = 20


def find_videos(directory: Path, file_name: str) -> List[Path]:
    """
    找出属于 file_name 的视频：
    - 目录下主名完全相同，或以 file_name 加非字母数字分隔符开头的视频；
    - 压缩包解压出的同名子文件夹（如 TJSP-105555/1.mp4、2.mp4）里的视频。
    """
    pattern = re.compile(re.escape(file_name) + r"(?:$|[^0-9A-Za-z])", re.IGNORECASE)
    videos = [p for p in directory.iterdir()
              if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and pattern.match(p.stem)]
    folder = directory / file_name
    if folder.is_dir():
        videos += [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS]
    return sorted(videos, key=natural_key)


def natural_key(path: Path) -> list:
    """自然排序：2.mp4 排在 10.mp4 前面"""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(path))]


def video_tag(video: Path, file_name: str, directory: Path) -> Optional[str]:
    """
    多视频时用于区分的后缀：子文件夹里的取原文件名（meina.mp4 → meina），
    根目录的取 file_name 后面的部分（TJSP-1_xingtan.mp4 → xingtan）。
    纯数字的原样保留（2.mp4 → 2），保持分段顺序；为空则返回 None（改用编号）。
    """
    tag = video.stem if video.parent != directory else video.stem[len(file_name):]
    tag = clean_filename(tag.strip(" _-."))
    return tag or None


def cleanup_folder(folder: Path) -> List[str]:
    """删除子文件夹里的广告文件；文件夹空了就删除。返回剩下的其它文件名（非空则保留文件夹）"""
    for path in folder.rglob("*"):
        if path.is_file() and is_junk_file(path.name, JUNK_PATTERNS):
            os.chmod(path, stat.S_IWRITE)  # 7z 解压出的文件可能带只读属性，Windows 下无法直接删除
            path.unlink()
    left = [str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()]
    if not left:
        for sub in sorted((p for p in folder.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            sub.rmdir()
        folder.rmdir()
    return left


def unique_path(directory: Path, name: str, ext: str) -> Path:
    path = directory / f"{name}{ext}"
    counter = 1
    while path.exists():
        path = directory / f"{name}_{counter}{ext}"
        counter += 1
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="按帖子标题重命名解压出的视频")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不改文件")
    dry_run = parser.parse_args().dry_run
    print("🎯 MP4文件重命名工具" + ("（预览模式，不会修改文件）" if dry_run else ""))
    print("=" * 50)

    if not MP4_DIRECTORY.exists():
        print(f"❌ 目录不存在: {MP4_DIRECTORY}")
        sys.exit(1)

    store = ThreadStore()
    candidates = [r for r in store if r.get("file_name") and r.get("title")
                  and r.get("rename_status") != "ok" and not r.get("skipped")]
    # 还没解压的视频肯定找不到，先跳过，免得被误记为"未找到"
    records = [r for r in candidates if r.get("unzip_status") == "ok"]
    if len(candidates) > len(records):
        print(f"ℹ️ 跳过 {len(candidates) - len(records)} 条还没解压的（先运行 04）")
    if not records:
        print("没有需要重命名的记录")
        return
    print(f"📁 目录: {MP4_DIRECTORY}")
    print(f"共 {len(records)} 条待处理记录\n")

    renamed, not_found, new_not_found, failed = [], [], [], []
    for i, record in enumerate(records, 1):
        file_name, title = record["file_name"], record["title"]
        print(f"[{i}/{len(records)}] {file_name} → {title}")

        new_base = clean_filename(title)
        if not new_base:
            failed.append((file_name, "(无)", "标题清理后为空"))
            print("  ❌ 标题无效")
            continue

        videos = find_videos(MP4_DIRECTORY, file_name)
        if not videos:
            # 记录连续找不到的次数：第一次出现才写进报告，多次找不到由 status.py 给出诊断
            count = (record.get("not_found_count") or 0) + 1
            if count == 1:
                new_not_found.append((file_name, title))
            not_found.append((file_name, title))
            print("  ⚠️ 未找到对应视频文件" + (f"（已连续 {count} 次，运行 status.py 查看可能原因）" if count > 1 else ""))
            if not dry_run:
                store.upsert(record["tid"], rename_status="not_found", rename_error="未找到对应视频文件",
                             not_found_count=count)
                store.save()
            continue

        new_names, errors = [], []
        for n, video in enumerate(videos, 1):
            # 一个压缩包里有多个视频时，保留原名（如 meina/xingtan 双视角、1/2/10 分段），原名为空才依次编号
            if len(videos) == 1:
                base = new_base
            else:
                base = f"{new_base}_{video_tag(video, file_name, MP4_DIRECTORY) or n}"
            # 子文件夹里的视频会移到目录根部
            target = unique_path(MP4_DIRECTORY, base, video.suffix)
            if dry_run:
                print(f"  🔍 {video.relative_to(MP4_DIRECTORY)} → {target.name}")
                continue
            try:
                video.rename(target)
                new_names.append(target.name)
                source = str(video.relative_to(MP4_DIRECTORY))
                renamed.append((source, target.name))
                print(f"  ✅ {source} → {target.name}")
            except OSError as e:
                errors.append(f"{video.name}: {e}")
                failed.append((video.name, target.name, str(e)))
                print(f"  ❌ {video.name} → {target.name} 失败: {e}")

        # 视频都移出子文件夹后，删掉剩下的广告文件和空文件夹
        if not dry_run and not errors:
            for folder in {v.parent for v in videos if v.parent != MP4_DIRECTORY}:
                try:
                    left = cleanup_folder(folder)
                except OSError as e:
                    # 视频已经移出，重命名仍算成功，只提示手动删除文件夹
                    print(f"  ⚠️ 清理文件夹失败，请手动删除 {folder.name}: {e}")
                    continue
                if left:
                    print(f"  ℹ️ 保留文件夹 {folder.name}（里面还有其它文件: {'、'.join(left[:3])}）")
                else:
                    print(f"  🧹 已删除空文件夹 {folder.name}（含广告文件）")

        if not dry_run:
            store.upsert(record["tid"], rename_status="failed" if errors else "ok",
                         renamed_to=new_names or None, rename_error="; ".join(errors) or None,
                         not_found_count=None, **({} if errors else {"renamed_at": now()}))
            store.save()  # 每条都保存，中途出错或 Ctrl+C 也不会丢失已完成的重命名记录

    print("\n" + "=" * 50)
    print("📊 重命名完成" + ("（预览）" if dry_run else ""))
    print("=" * 50)
    print(f"✅ 成功: {len(renamed)} 个文件")
    print(f"⚠️ 未找到: {len(not_found)} 条")
    print(f"❌ 失败: {len(failed)} 个")
    if dry_run:
        return

    write_report(renamed, not_found, new_not_found, failed)
    if failed:
        sys.exit(2)


def write_report(renamed, not_found, new_not_found, failed) -> None:
    # 没有新结果（只是重复之前就找不到的那些）时不生成报告，避免报告越积越多
    if not (renamed or failed or new_not_found):
        print("ℹ️ 本次没有新的结果，不生成报告。未找到的条目可运行 status.py 查看可能原因")
        return

    lines = [f"重命名报告  {datetime.now():%Y-%m-%d %H:%M:%S}", f"目录: {MP4_DIRECTORY}", ""]
    lines.append(f"== 成功 ({len(renamed)}) ==")
    lines += [f"{old} → {new}" for old, new in renamed]
    lines.append(f"\n== 未找到对应视频 ({len(not_found)}) ==")
    lines += [f"{name}（{title}）" for name, title in not_found]
    lines.append(f"\n== 重命名失败 ({len(failed)}) ==")
    lines += [f"{old} → {new}：{err}" for old, new, err in failed]
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"📄 报告已写入: {REPORT_FILE}")
    prune_reports(REPORT_FILE.parent)


def prune_reports(directory: Path, keep: int = KEEP_REPORTS) -> None:
    """只保留最近的若干份重命名报告（文件名里的时间可以直接按字符串排序）"""
    for old in sorted(directory.glob("rename_report_*.txt"))[:-keep]:
        old.unlink()


if __name__ == "__main__":
    main()
