# CampusRun · 翻转任务跑自动化脚本

`data/replay_requests.json` 保存了一次翻转任务跑的 186 条请求记录，包括请求顺序、参数和相对开始时间。直接运行 `replay_run.py` 会在终端显示这些记录。仓库附带的文件可用于本地查看。

## 使用方法

在项目根目录打开 PowerShell。查看请求只需要 Python，无需安装额外依赖或填写 Token。

```powershell
# 查看请求数量、轨迹条数和记录时长
python replay_run.py --summary

# 按顺序查看每条请求的字段和时间偏移
python replay_run.py

# 查看另一个同格式文件的摘要
python replay_run.py --requests "D:\Samples\replay_requests.json" --summary
```

默认文件路径相对于脚本目录。`--requests` 可接受绝对路径，或相对于当前工作目录的路径。

## 支持与打赏

如果这个项目对你有帮助，欢迎自愿打赏，支持后续维护。

<!-- 打赏入口：在这里添加赞助链接或收款码图片。 -->
