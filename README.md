# Mockingbird / GoldEdge Scanner

黄金积存金、上海金、国际金价折算价与黄金股情绪监控工具。

项目会定期获取行情数据，统一校验数据可信度，生成操作卡片、详细建议、数据快照和每日复盘日报。所有建议只用于监控和复盘，不构成买卖指令。

## 功能

- 获取银行积存金价格、上海金 Au99.99、XAU/USD、USD/CNH。
- 计算国际折算人民币金价。
- 校验国际折算价与上海金偏差，自动选择主参考价。
- 生成 GoldEdge 操作卡片、详细建议和数据快照。
- 记录 SQLite 快照，用于连续低溢价、连续偏贵和观察区间判断。
- 支持 Bark 与 Telegram 推送。
- 支持 Streamlit 看板与 APScheduler 定时运行。

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item config.example.yaml config.yaml
```

编辑 `config.yaml`，填入通知配置和数据源参数。

手动运行：

```powershell
python main.py
```

定时运行：

```powershell
python scheduler.py
```

启动看板：

```powershell
streamlit run app.py
```

## 运行模式

`python main.py` 会在控制台输出：

1. GoldEdge 操作卡片
2. GoldEdge 详细建议
3. 数据快照

`python scheduler.py` 会按 `config.yaml` 中的调度配置运行，只推送：

1. 重要信号
2. 操作卡片

每日固定时间会生成并推送黄金日报。

## 数据与隐私

仓库不会提交以下本地文件：

- `config.yaml`
- `sent_cache.json`
- `data/`
- `.venv/`

请只提交 `config.example.yaml`。不要把 Bark key、Telegram token、chat id 或本地数据库上传到公开仓库。

## 主要文件

- `main.py`：核心采集、数据校验、建议生成和推送逻辑。
- `advice_engine.py`：策略建议引擎。
- `database.py`：SQLite 初始化、快照和信号读写。
- `scheduler.py`：定时任务入口。
- `report_generator.py`：每日黄金日报。
- `app.py`：Streamlit 数据看板。
- `config.example.yaml`：脱敏配置模板。

## 免责声明

本工具只做行情监控、提醒和复盘，不构成任何投资建议或买卖指令。行情数据可能存在延迟、接口异常、银行端点差和交易时段差异，使用前请自行核对数据源。

