# zxsg

从足下时光（zuxiashiguang.com）帖子提取百度网盘链接 → 转存到网盘 → 解压 → 按帖子标题重命名视频。

## 目录结构

```
zxsg/
├── 01_cleanup_and_extract.py      # 清理已解压的压缩包 + 从调试浏览器标签页提取帖子链接
├── 02_extract_content.py          # 打开帖子，提取标题/百度链接/提取码/解压密码（自动使用免费额度解锁）
├── 03_save_to_panbaidu.py         # 转存到百度网盘目标文件夹（以转存接口返回为准）
├── 04_open_and_decrypt_files.py   # 用各帖子自己的密码解压
├── 05_rename_mp4_files.py         # 视频重命名为帖子标题，生成报告
├── check_zxsg_login.py            # 检查/登录足下时光
├── check_baidu_login.py           # 检查/登录百度网盘（扫码）
├── run_pipeline.py                # 按顺序运行整条流程
├── status.py                      # 查看每个帖子卡在哪一步、失败原因
├── common/                        # 各脚本共用：配置、浏览器、数据存储
├── tests/                         # python -m pytest（需 requirements-dev.txt）
├── config.example.json            # 配置模板（复制为 config.json 后修改）
└── runtime/                       # 运行时文件（不纳入 git）
    ├── input/links.txt            # 01 最近一次抓到的链接（仅作记录；也可手动加链接，02 会自动登记）
    ├── state/threads.json         # 所有帖子的数据与各步骤状态（核心数据）
    ├── reports/                   # extracted_contents.txt、rename_report_<时间>.txt
    └── profiles/                  # chrome_profile（自动化浏览器登录状态）、browser_data_debug
```

## 首次使用

```powershell
pip install -r requirements.txt
pip install -r requirements-dev.txt     # 可选：运行测试用（pytest、pyflakes）
copy config.example.json config.json   # 按需修改路径、7z 位置、备用密码
python check_zxsg_login.py
python check_baidu_login.py
```

`config.json` 格式错误时各脚本会直接报错退出（不会悄悄改用默认配置）；带 BOM 的 UTF-8 也能读取。

## 日常运行

1. 用调试端口 9333 启动 Edge，打开要下载的帖子（端口可在 `config.json` 的 `browser.debug_port` 修改；
   01 只认这个端口，只登记带帖子 ID 的页面，版块列表等页面会被忽略）：
   ```powershell
   start msedge.exe --remote-debugging-port=9333 --user-data-dir="D:\projects\zxsg\runtime\profiles\browser_data_debug"
   ```
2. 运行流程（第 3 步后会列出需要在百度网盘客户端下载的文件并暂停，下载完按回车继续；没有要下载的就不暂停）：
   ```powershell
   python run_pipeline.py              # 1~5 步
   python run_pipeline.py --from 4     # 从第 4 步开始
   python run_pipeline.py --to 3       # 只运行到第 3 步（转存完就停）
   python run_pipeline.py --only 5     # 只运行第 5 步
   python run_pipeline.py --login      # 先检查足下时光和百度网盘的登录状态
   ```
   也可以直接单独运行任意一步。

## 常用参数

```powershell
python 03_save_to_panbaidu.py --redo last              # 重新转存最近一次运行转存的那一批
python 03_save_to_panbaidu.py --redo all               # 重新转存全部
python 03_save_to_panbaidu.py --redo 2026-10-09T18:00  # 重新转存这个时间之后转存的
python 03_save_to_panbaidu.py --redo 123318,141112     # 重新转存指定帖子 ID
python 03_save_to_panbaidu.py --dry-run                # 只列出会处理哪些（可与 --redo 一起用）

python 04_open_and_decrypt_files.py --dry-run          # 只列出压缩包和将要执行的操作
python 04_open_and_decrypt_files.py --force            # 已成功解压过的也重新解压
python 04_open_and_decrypt_files.py --all              # 找不到对应帖子的压缩包也解压

python 05_rename_mp4_files.py --dry-run                # 只预览重命名，不改文件

python status.py                                       # 查看进度、失败原因、忘了下载的文件
python status.py --all                                 # 同时列出已完成、已跳过的帖子
python status.py --skip 140635,141112                  # 放弃这些帖子（各步骤都忽略，不再提醒下载）
python status.py --unskip 140635                       # 取消跳过
```

01/03/04/05、status.py、run_pipeline.py 支持 `--help`；参数写错会报错，不会按默认方式真的执行。02 和 check_* 脚本不解析参数，带任何参数都会直接真的运行。

显示浏览器窗口（PowerShell）：

```powershell
$env:HEADLESS="false"; python 03_save_to_panbaidu.py
Remove-Item Env:HEADLESS                               # 恢复默认
```

## 运行规则

- 每一步都只处理没完成的帖子、自动重试失败的帖子，可以放心重复运行；用 `status.py --skip` 跳过的帖子各步骤都不处理。
- 退出码：`0` 全部完成；`2` 运行完但有部分帖子失败；`1` 严重错误（未登录、浏览器无法启动、登录被中断、7z 或下载目录不存在等）。
  `run_pipeline.py` 遇到 `2` 会提示后继续下一步（最后以 `2` 退出），遇到 `1` 立即停止。

## 测试

```powershell
pip install -r requirements-dev.txt
python -m pytest -q
python -m pyflakes .
```
