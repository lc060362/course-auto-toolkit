# 维护说明

这是 UnipusOldAPI 的简要维护入口。项目安装方式、命令、测试和隐私约定见 [README.md](README.md)。

本仓库只保存通用源代码、测试和公开文档。任何本地配置、登录态、运行记录、缓存、截图、浏览器数据和个人课程信息都不得加入版本控制。发布前检查 `git status --short`、`git diff --cached --stat` 与暂存区文件清单。

运行测试：

```sh
python -m pytest
```
