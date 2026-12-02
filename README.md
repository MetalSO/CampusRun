# CampusRun · 翻转任务跑自动化脚本

CampusRun 是一组面向「翻转任务跑」的 Python 自动化脚本。它可以从已有的校园跑抓包中提取请求，按时间顺序离线查看一次跑步的记录。脚本也包含联网执行模式，可以将已有轨迹提交为一条新的跑步记录。直接运行脚本时默认进入离线预览。

## 项目文件

| 文件 | 用途 |
| --- | --- |
| `extract_requests.py` | 读取 XML 抓包，整理请求、相对时间和历史响应，输出 JSON 文件。 |
| `replay_run.py` | 读取请求文件，展示摘要或逐条预览，管理重放流程和运行日志。 |
| `replay_config.example.json` | 展示配置结构，包括连接超时和 HTTP 设置。 |
| `requirements.txt` | 声明 Python 依赖及版本。 |
| `data/replay_requests.json` | 本机样本。包含摘要、请求列表及历史响应，离线预览从这里读取数据。 |

## 离线使用说明

在项目根目录打开 PowerShell。离线预览使用 Python 标准库，无需安装网络依赖，也无需填写账号或 Token。

1. 准备脚本可读取的请求文件。当前仓库未附带本机样本。使用默认路径时，在仓库根目录创建 `data` 文件夹，将自己的样本保存为 `data/replay_requests.json`。如果文件在其他位置，使用下面的 `--requests` 参数指定路径。
2. 先查看摘要，核对请求数量以及提取阶段移除了哪些记录。

   ```powershell
   python replay_run.py --summary
   ```

3. 查看每条请求的顺序、相对时间和内容。

   ```powershell
   python replay_run.py
   ```

4. 要同时查看样本中保存的历史响应，添加 `--history`。下面的命令也展示了怎样指定其他位置的样本，请把路径替换为自己的文件路径。

   ```powershell
   python replay_run.py --requests "D:\Samples\replay_requests.json" --history
   ```

以上命令均在本机读取文件。输出首行会显示「离线预览」，历史响应来自 JSON 中的记录。若提示「固定请求文件不存在」，请检查文件路径。预览可能显示身份和位置数据，分享输出前请先脱敏。

## 支持与打赏

如果这个项目对你有帮助，欢迎自愿打赏，支持后续维护。

<!-- 打赏入口：在这里添加赞助链接或收款码图片。 -->
