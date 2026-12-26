# Course Auto Toolkit

这个仓库汇总了学习通与 U 校园的课程辅助工具，包括旧版 U 校园命令行/桌面工作台、U 校园 AI 版上游项目源码、学习通 userscript，以及可参数化的学习时长脚本。

这些工具可能与学校或平台规则冲突。只在你有权使用的课程中运行，并自行核对作答结果。页面结构、成绩接口和平台记账行为可能变化。自动作答不能保证高分或通过。学习通上游脚本的视频弹题逻辑会选中第一个可见选项，可能答错。

## 工具目录

| 目录 | 内容 | 来源和注意事项 |
| --- | --- | --- |
| `unipus_old/` | 旧版 U 校园 CLI 与 tkinter 工作台，支持课程扫描、进度查询、DeepSeek 预览/提交和学习时长模式 | 本项目代码。`solve` 默认只预览，只有 `--yes` 才提交 |
| `ucloud_ai/` | U 校园 AI 版 UnipusAI-Helper 的筛选源码副本与本机工作区改动 | 上游 YSJohnson/UnipusAI-Helper，AGPL-3.0。见目录内 `LICENSE` 和 `NOTICE.md` |
| `learningtong/` | 学习通自动学习 userscript 与精简注入脚本 | 上游 `zhaoruizhe81/cx-auto-study` 保留署名与 MIT License。精简注入脚本单独标识为自制 |
| `ucloud_tools/` | U 校园 AI 版通用启动/时长监控脚本 | 账号凭据从环境变量读取，课程和班级参数由运行者提供 |
| `examples/` | 成绩扫描与修复计划的只读/干跑示例 | 原账户专用脚本不在当前工作区，未对其原行为做复刻 |

## Windows 安装与启动

建议使用 64 位 Python 3.12。需要联网下载 Python 依赖、Chromium 和 Selenium 驱动，首次安装可能需要数 GB 磁盘空间。请先安装 Python，并启用 Python Launcher 或 PATH。

1. 下载完整仓库，双击 `安装.bat`。安装程序会检查 Python，创建仓库内的 `.venv`，安装旧版、AI 版及 AutoUnipus 依赖，下载独立 Chromium、准备 Selenium 驱动与 FFmpeg。
2. 安装程序仅在配置不存在时创建空白模板。按需编辑根目录 `config.json`、`ucloud_ai/config.json` 或 `vendor/AutoUnipus/account.json`，填写自己的账号和模型服务信息。不要分享这些文件。
3. 双击 `启动工具.bat`，选择工作台、AutoUnipus 或 UAI 帮助。学习通脚本位于 `learningtong/`，需通过浏览器用户脚本管理器安装，按目录说明启用。

安装失败时检查网络、磁盘空间和 Python 版本，再重新运行安装。安装不会覆盖已有配置。AI 版默认使用仓库内 Chromium，浏览器和驱动由安装程序下载。UAI 随附程序仅适用于 Windows x86-64。

命令行安装可运行 `py -3.12 install_all.py`。其他系统可使用 `python3 install_all.py` 安装 Python 部分，随附的 Windows UAI 程序不可在其他系统运行。安装完成后用虚拟环境里的 Python 执行下面的命令。

## 第三方许可证

根目录 MIT 许可证适用于本项目自有代码。上游组件各自遵守其许可证。AI 版见 `ucloud_ai/LICENSE` 和 `NOTICE.md`，AutoUnipus 见 `vendor/AutoUnipus/LICENSE` 和 `NOTICE.md`，学习通脚本见 `learningtong/` 内许可证与来源说明。随附 UAI-Core 采用非商业许可，商业使用须事先取得版权方书面授权。出处、版本校验值及许可见 `tools/UAI-NOTICE.md` 和 `tools/UAI-LICENSE`。
## 常用命令

```sh
python -m unipus_old --help
python -m unipus_old doctor
python -m unipus_old login
python -m unipus_old scan "<你有权访问的课程目录 URL>"
python -m unipus_old progress --refresh
python -m unipus_old solve --task <扫描结果中的任务 ID> --headless
python -m unipus_old solve --task <任务 ID> --yes
python -m unipus_old study --task <任务 ID> --minutes 30 --headless
python -m unipus_old workbench
```

`scan` 会将目录写入 `state/`。`solve` 不带 `--yes` 时会调用模型生成预览，但不会提交。旧版学习时长模式可通过 Ctrl+C 中断。GUI 工作台包含任务选择、预览/提交、学习时长与停止操作。

Windows 用户也可运行 `UnipusUnified.bat` 或 `启动工具.bat`。更多选项可通过各命令的 `--help` 查看。

### U 校园 AI 版学习时长

上游 AI 版有自己的学习时长模式。新建的通用包装器不保存或读取任何账号配置文件，需要先在当前终端设置环境变量，并使用仓库随附的 `uai` 可执行程序：

```powershell
$env:UAI_USER = "你的账号"
$env:UAI_PASS = "你的密码"
python ucloud_tools/uai_study.py --login-only
python ucloud_tools/uai_study.py --instance "<课程实例>" --class-id "<班级标识>" --hours 2
```

监控与自动停止可用 `ucloud_tools/study_watch.py`。它要求重复传入 `--stage "实例|班级|成绩页课程名称"`，并通过 `--grade-id` 指定 `uai grade` 使用的查询对象。默认仅监控和在目标达到后停止本脚本启动的进程。添加 `--restart-on-exit` 才会在进程提前退出后重启。可选的 `--target-score` 会在所有时长阶段达到后等待成绩报告达到目标分数，不会自动修改成绩或补交题目。运行前请先确认这些参数属于你自己的课程。

### 学习通

在浏览器安装 Tampermonkey 或 ScriptCat，再从 `learningtong/upstream/cx-auto-study.user.js` 导入脚本。它会调整视频播放速度、翻页和滚动。脚本自动答视频弹题的上游默认行为选择第一个可见选项，不具备高分保证。`learningtong/self-authored/auto.js` 是精简注入脚本，提供倍速和自动前进。

## 开发与测试

```sh
python -m pip install -e ".[test]"
python -m pytest
```

## 隐私与安全

不要提交 `config.json`、`state/`、`.tmp/`、`.venv/`、日志、浏览器 cookies、账号、密码、API Key、截图或导出的页面内容。建议先检查 `git status` 和暂存区，再提交更改。项目 `.gitignore` 会排除常见本地数据文件。

## License

根目录项目以 MIT License 发布，详见 [LICENSE](LICENSE)。`learningtong/` 和 `ucloud_ai/` 内的第三方代码分别受其目录许可证约束，不能按根目录 MIT License 重新授权。
