# 学习通自动化脚本

## 上游脚本

`upstream/cx-auto-study.user.js` 来自 [zhaoruizhe81/cx-auto-study](https://github.com/zhaoruizhe81/cx-auto-study)。原作者署名为 YG，版本头信息和更新来源保留在脚本中。适用 MIT License，见本目录的 `LICENSE`。

该脚本用于视频倍速、自动切换任务点和 PPT/PDF 滚动。上游实现的视频弹题处理会选择第一个可见选项并提交，答案可能错误，不能保证成绩或通过。本仓库将自动答弹题默认设为关闭。使用前检查课程平台规则。

安装方法是在浏览器安装 Tampermonkey 或 ScriptCat，打开脚本管理器的新建脚本页面，将脚本文件内容导入并保存，然后在学习通页面启用。脚本设置保存在浏览器本地存储。

来源和本地修改见 [NOTICE.md](NOTICE.md)。

## 自制精简脚本

`self-authored/auto.js` 是独立编写的精简注入脚本，主要设置视频倍速并尝试自动前进。它不读取账号或密码，也不包含模型答案功能。使用开发者工具手动注入时仅在当前页面生效。它与上游脚本分开维护。
