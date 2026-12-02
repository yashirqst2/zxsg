r"""
清理和提取模块
用于清理下载文件和从浏览器提取链接
适配 zuxiashiguang.com/thread 与 forum.php?mod=viewthread 链接提取（只登记带帖子ID的页面）

清理时只删除 04 已确认解压成功的压缩包，未解压或解压失败的会保留。

使用方法:
start msedge.exe --remote-debugging-port=9333 --user-data-dir="D:\projects\zxsg\runtime\profiles\browser_data_debug"
"""

import argparse
import sys
import re
import time
import traceback
import requests
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse

from common import config
from common.config import DEBUG_PROFILE_DIR, LINKS_FILE
from common.store import ThreadStore, archive_base_name, thread_id

# 配置常量
SITE_HOST = "zuxiashiguang.com"
# 调试浏览器端口（默认 9333，与 wckbot 共用同一个调试浏览器），可在 config.json 的 browser.debug_port 修改
DEBUG_PORT = int(config.get("browser.debug_port", 9333))
PORT_CHECK_TIMEOUT = 1


def print_status(message: str, status: str = "INFO"):
    """打印带状态的消息"""
    status_colors = {
        "INFO": "\033[94m",
        "SUCCESS": "\033[92m",
        "WARNING": "\033[93m",
        "ERROR": "\033[91m",
    }
    reset_color = "\033[0m"
    color = status_colors.get(status.upper(), "")
    print(f"{color}[{status}] {message}{reset_color}")


def format_time_duration(seconds: float) -> str:
    """格式化时间持续时间"""
    if seconds < 60:
        return f"{seconds:.1f}秒"
    elif seconds < 3600:
        minutes = seconds / 60
        return f"{minutes:.1f}分钟"
    else:
        hours = seconds / 3600
        return f"{hours:.1f}小时"


class Timer:
    """简单的计时器类"""
    def __init__(self):
        self.start_time = None
        self.end_time = None

    def start(self):
        self.start_time = time.time()
        self.end_time = None

    def stop(self):
        if self.start_time is not None:
            self.end_time = time.time()

    def elapsed(self) -> float:
        if self.start_time is None:
            return 0.0
        end = self.end_time if self.end_time is not None else time.time()
        return end - self.start_time

    def elapsed_formatted(self) -> str:
        return format_time_duration(self.elapsed())


def split_thread_links(tabs: List[dict]) -> Tuple[List[str], int]:
    """
    从标签页中挑出带帖子ID的足下时光链接（同一帖子只取一次）。
    返回 (帖子链接, 被忽略的足下时光非帖子页面数，如版块列表)。
    """
    links, seen_tids, ignored = [], set(), 0
    for tab in tabs:
        url = tab.get('url') or ''
        if not url.startswith(('http://', 'https://')) or not urlparse(url).netloc.endswith(SITE_HOST):
            continue
        tid = thread_id(url)
        if not tid:
            ignored += 1
            continue
        if tid in seen_tids:
            continue
        seen_tids.add(tid)
        links.append(url)
    return links, ignored


class BrowserDebugPortManager:
    """浏览器调试端口管理器：只连接配置的端口，避免连到其它脚本启动的浏览器"""

    def verify_debug_port(self, port: int) -> bool:
        """验证调试端口是否可用"""
        try:
            response = requests.get(f"http://localhost:{port}/json", timeout=PORT_CHECK_TIMEOUT)
            return response.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def find_debug_port(self) -> Optional[int]:
        """配置的调试端口可用就返回，否则提示启动方法"""
        if self.verify_debug_port(DEBUG_PORT):
            return DEBUG_PORT

        print(f"❌ 端口 {DEBUG_PORT} 上没有调试浏览器")
        print("💡 请使用以下命令启动浏览器，并打开要下载的帖子:")
        print(f"   start msedge.exe --remote-debugging-port={DEBUG_PORT} --user-data-dir=\"{DEBUG_PROFILE_DIR}\"")
        print("   （端口可在 config.json 的 browser.debug_port 修改）")
        return None


class LinkExtractorManager:
    """链接提取管理器"""

    def extract_tabs_info(self, debug_port: int) -> List[dict]:
        """从浏览器获取标签页信息"""
        try:
            response = requests.get(f"http://localhost:{debug_port}/json", timeout=5)
            response.raise_for_status()
            return response.json()
        except (requests.exceptions.RequestException, ValueError) as e:
            print_status(f"获取浏览器标签页信息失败: {e}", "ERROR")
            return []

    def save_links_to_file(self, links: List[str], output_file: Path) -> bool:
        """保存链接到文件"""
        if not links:
            return True

        try:
            # 确保输出目录存在
            output_file.parent.mkdir(parents=True, exist_ok=True)

            # 保存链接
            with open(output_file, 'w', encoding='utf-8') as f:
                for link in links:
                    f.write(link + '\n')

            return True

        except Exception as e:
            print(f"❌ 保存链接失败: {e}")
            return False

    def extract_and_save_links(self, debug_port: int) -> int:
        """提取并保存链接"""
        tabs = self.extract_tabs_info(debug_port)
        if not tabs:
            print("❌ 未获取到浏览器标签页信息")
            return 0
        links, ignored = split_thread_links(tabs)

        # 登记到 threads.json：只新增、不覆盖，没处理完的链接不会因为再次运行 01 而丢失
        store = ThreadStore()
        added = sum(store.add_link(link) for link in links)
        if added:
            store.save()
        message = f"新登记 {added} 个待处理帖子，{len(links) - added} 个之前已登记"
        if ignored:
            message += f"，忽略 {ignored} 个非帖子页面（如版块列表）"
        print_status(message, "INFO")

        # links.txt 只是本次抓取结果的记录
        if self.save_links_to_file(links, LINKS_FILE):
            return len(links)

        return 0


class CleanupAndExtractManager:
    """清理和提取主管理器"""

    def __init__(self):
        self.timer = Timer()
        self.port_manager = BrowserDebugPortManager()
        self.link_extractor = LinkExtractorManager()
        self.download_dir = Path(config.get("paths.baidu_download"))
        self.archive_extensions = ['.7z', '.zip', '.rar', '.tar', '.gz', '.bz2']

    def cleanup_archive_files(self) -> int:
        """删除下载目录中的压缩文件"""
        try:
            if not self.download_dir.exists():
                print_status(f"下载目录不存在: {self.download_dir}", "WARNING")
                return 0

            deleted_count = 0
            deleted_files = []
            kept_files = []
            store = ThreadStore()

            print_status(f"扫描目录: {self.download_dir}", "INFO")

            for file_path in self.download_dir.rglob('*'):
                if not file_path.is_file():
                    continue
                name = file_path.name.lower()
                is_archive = (file_path.suffix.lower() in self.archive_extensions
                              or re.search(r'\.(7z|zip|rar)\.\d{3}$', name))
                if not is_archive:
                    continue
                # 只删除 04 已确认解压成功的压缩包（含其分卷）
                record = store.find_by_file_name(archive_base_name(file_path.name))
                if not record or record.get("unzip_status") != "ok":
                    kept_files.append(file_path.name)
                    continue
                try:
                    file_size = file_path.stat().st_size / (1024 * 1024)  # MB
                    file_path.unlink()
                    deleted_files.append(f"{file_path.name} ({file_size:.2f} MB)")
                    deleted_count += 1
                except Exception as e:
                    print_status(f"删除文件失败 {file_path.name}: {e}", "ERROR")

            if kept_files:
                print_status(f"保留 {len(kept_files)} 个未确认解压成功的压缩包:", "WARNING")
                for name in kept_files:
                    print(f"  - {name}")

            if deleted_count > 0:
                print_status(f"已删除 {deleted_count} 个压缩文件:", "SUCCESS")
                for file_info in deleted_files:
                    print(f"  - {file_info}")
            else:
                print_status("没有找到需要删除的压缩文件", "INFO")

            return deleted_count

        except Exception as e:
            print_status(f"清理压缩文件时出错: {e}", "ERROR")
            traceback.print_exc()
            return 0

    def run_link_extraction(self) -> int:
        """运行链接提取"""
        debug_port = self.port_manager.find_debug_port()
        if not debug_port:
            print_status("未找到浏览器调试端口，跳过链接提取", "WARNING")
            return 0

        print_status(f"找到浏览器调试端口: {debug_port}", "SUCCESS")
        return self.link_extractor.extract_and_save_links(debug_port)

    def run(self):
        """运行完整的清理和提取流程（未预期的异常交给 main 处理）"""
        self.timer.start()

        print("🧹 清理和链接提取工具")
        print(f"📁 下载目录: {self.download_dir}")
        print(f"🎯 目标: {SITE_HOST} 上带帖子ID的标签页")
        print(f"📄 输出文件: {LINKS_FILE}")

        # 1. 清理压缩文件
        print("\n🧹 开始清理压缩文件...")
        deleted_count = self.cleanup_archive_files()

        # 2. 链接提取
        print("\n🔗 开始链接提取...")
        links_count = self.run_link_extraction()

        # 总结
        self.timer.stop()
        print(f"\n{'='*50}")
        print("📊 执行结果")
        print(f"{'='*50}")
        print(f"🗑️  删除压缩文件: {deleted_count} 个")
        print(f"🔗 提取链接: {links_count} 个")
        if links_count > 0:
            print(f"📄 保存位置: {LINKS_FILE}")
        print(f"⏱️  总耗时: {self.timer.elapsed_formatted()}")
        print(f"{'='*50}")

        return deleted_count, links_count


def main():
    """主函数"""
    argparse.ArgumentParser(
        description="删除已解压成功的压缩包，并从调试浏览器标签页登记帖子链接（无参数）"
    ).parse_args()
    try:
        CleanupAndExtractManager().run()
    except KeyboardInterrupt:
        print("\n⚠️  用户中断操作")
        sys.exit(1)
    except Exception as e:
        print(f"❌ 执行过程中出现未预期的错误: {e}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
