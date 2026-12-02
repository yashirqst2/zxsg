"""
按顺序运行整条流程。

  python run_pipeline.py              # 运行 1~5 步
  python run_pipeline.py --from 3     # 从第 3 步开始
  python run_pipeline.py --to 3       # 运行到第 3 步为止
  python run_pipeline.py --only 5     # 只运行第 5 步
  python run_pipeline.py --login      # 先检查足下时光和百度网盘的登录状态

各步骤的退出码：0 成功；2 运行完但有部分帖子失败（提示后继续下一步）；
1 或其它 严重错误（未登录、浏览器起不来等，流程停止）。

步骤：
  1 清理已解压的压缩包 + 从调试浏览器提取帖子链接（需先用 --remote-debugging-port=9333 启动浏览器）
  2 提取帖子内容（标题/百度链接/提取码/解压密码）
  3 转存到百度网盘
  4 解压（需先在百度网盘客户端下载完成）
  5 重命名视频
"""

import argparse
import subprocess
import sys
from pathlib import Path

from common import config
from common.store import ThreadStore

ROOT = Path(__file__).resolve().parent
LOGIN_STEPS = [
    ("登录检查：足下时光", ROOT / "check_zxsg_login.py"),
    ("登录检查：百度网盘", ROOT / "check_baidu_login.py"),
]
STEPS = {
    1: ("清理压缩包 + 提取链接", ROOT / "01_cleanup_and_extract.py"),
    2: ("提取帖子内容", ROOT / "02_extract_content.py"),
    3: ("转存到百度网盘", ROOT / "03_save_to_panbaidu.py"),
    4: ("解压", ROOT / "04_open_and_decrypt_files.py"),
    5: ("重命名视频", ROOT / "05_rename_mp4_files.py"),
}
EXIT_PARTIAL = 2   # 运行完但有部分帖子失败


def run(title: str, script: Path) -> int:
    print(f"\n{'#' * 60}\n# {title}\n{'#' * 60}")
    return subprocess.run([sys.executable, str(script)], cwd=script.parent).returncode


def wait_for_download() -> None:
    """列出需要在百度网盘客户端下载的文件；没有就不暂停"""
    import status
    waiting = status.waiting_downloads(ThreadStore())
    if not waiting:
        print("\n没有等待下载的文件，跳过暂停")
        return
    downloaded = status.downloaded_names(Path(config.get("paths.baidu_download")))
    print(f"\n📥 需要在百度网盘客户端下载的文件 ({len(waiting)})：")
    for r in waiting:
        mark = " ✔已下载" if r["file_name"].lower() in downloaded else ""
        print(f"  {r['file_name']}  {r.get('title') or ''}{mark}")
    print("  不想要的可用 python status.py --skip <帖子ID> 跳过")
    input("\n⏸️ 请下载完成后，按回车继续解压...")


def main() -> None:
    parser = argparse.ArgumentParser(description="zxsg 下载流程")
    parser.add_argument("--from", dest="start", type=int, default=1, choices=STEPS)
    parser.add_argument("--to", dest="end", type=int, default=5, choices=STEPS)
    parser.add_argument("--only", type=int, choices=STEPS)
    parser.add_argument("--login", action="store_true", help="先运行登录检查")
    args = parser.parse_args()

    steps = [args.only] if args.only else range(args.start, args.end + 1)
    plan = (LOGIN_STEPS if args.login else []) + [STEPS[n] for n in steps]
    partial = []
    for title, script in plan:
        code = run(title, script)
        if code == EXIT_PARTIAL:
            partial.append(title)
            print(f"\n⚠️ “{title}”有部分帖子失败，继续下一步（python status.py 查看原因）")
        elif code != 0:
            print(f"\n❌ “{title}”失败（退出码 {code}），流程已停止")
            sys.exit(1)
        if title == STEPS[3][0] and 4 in steps:
            wait_for_download()
    if partial:
        print(f"\n⚠️ 流程结束，以下步骤有失败的帖子：{'、'.join(partial)}（python status.py 查看）")
        sys.exit(EXIT_PARTIAL)
    print("\n✅ 全部完成")


if __name__ == "__main__":
    main()
