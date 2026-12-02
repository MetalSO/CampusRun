# CampusRun · 翻转任务跑自动化脚本

`data/replay_requests.json` 保存了一次翻转任务跑的 186 条请求记录，包括请求顺序、参数和相对开始时间。直接运行 `replay_run.py` 会在终端显示这些记录。仓库附带的文件可用于本地查看。

## 安装依赖

在项目根目录打开 PowerShell，创建虚拟环境，并用该环境的 Python 调用 pip 安装依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 配置本地 Token

首次配置时，将示例复制到与 `replay_run.py` 同一目录下的 `replay_config.json`。已有该文件时，直接编辑即可。

```powershell
if (-not (Test-Path .\replay_config.json)) {
    Copy-Item .\replay_config.example.json .\replay_config.json
}
```

在 Bash 中，首次复制可用 `cp -n replay_config.example.json replay_config.json`。

打开 **`replay_config.json`**，找到顶层字段 `"token": ""`，把自己的 Token 填进双引号，例如 `"token": "在这里替换为你的 Token"`。保留原行末尾的逗号和其他配置项。脚本在需要凭据时默认读取这个文件。`replay_config.json` 已由 Git 忽略，仓库中的 `replay_config.example.json` 保持空值。

## 查看请求记录

以下命令只读取本地文件，可跳过 Token 配置。

```powershell
# 查看请求数量、轨迹条数和记录时长
.\.venv\Scripts\python.exe replay_run.py --summary

# 按顺序查看每条请求的字段和时间偏移
.\.venv\Scripts\python.exe replay_run.py

# 查看另一个同格式文件的摘要
.\.venv\Scripts\python.exe replay_run.py --requests "D:\Samples\replay_requests.json" --summary
```

默认文件路径相对于脚本目录。`--requests` 可接受绝对路径，或相对于当前工作目录的路径。

## 支持与打赏

如果这个项目对你有帮助，欢迎自愿打赏，支持后续维护。

<!-- 打赏入口：在这里添加赞助链接或收款码图片。 -->
