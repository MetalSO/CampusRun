# CampusRun · 翻转任务跑自动化脚本

CampusRun 是一组面向「翻转任务跑」的 Python 自动化脚本。它可以从已有的校园跑抓包中提取请求，按时间顺序离线查看一次跑步的记录。脚本也包含联网执行模式，可以将已有轨迹提交为一条新的跑步记录。直接运行脚本时默认进入离线预览。

## 项目文件

| 文件 | 用途 |
| --- | --- |
| `extract_requests.py` | 读取 XML 抓包，整理请求、相对时间和历史响应，输出 JSON 文件。 |
| `replay_run.py` | 读取请求文件，展示摘要或逐条预览，管理重放流程和运行日志。 |
| `replay_config.example.json` | 展示配置结构，包括连接超时和 HTTP 设置。 |
| `requirements.txt` | 声明 Python 依赖及版本。 |

## 离线预览

在项目根目录打开 PowerShell，创建虚拟环境并安装依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

预览需要本机已有的请求 JSON 文件。默认位置是 `data/replay_requests.json`，也可以用 `--requests` 指定其他文件。原始抓包、提取后的请求和运行日志均属于本地数据，首次克隆后需自行准备样本。

```powershell
# 查看请求数量和清理摘要
.\.venv\Scripts\python.exe replay_run.py --summary

# 在逐条预览时一并查看抓包中保存的历史响应
.\.venv\Scripts\python.exe replay_run.py --history
```

预览中显示的历史响应来自样本文件。原始样本和完整日志可能含有个人资料、位置或登录凭据，应保存在本地。

## 支持与打赏

如果这个项目对你有帮助，欢迎自愿打赏，支持后续维护。

<!-- 打赏入口：在这里添加赞助链接或收款码图片。 -->
