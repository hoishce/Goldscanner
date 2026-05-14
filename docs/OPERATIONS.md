# 运行与维护说明

## 配置

复制配置模板：

```powershell
Copy-Item config.example.yaml config.yaml
```

常用配置项：

- `notification.bark_key`：Bark 推送 key。
- `notification.telegram_token`：Telegram Bot Token。
- `notification.telegram_chat_id`：Telegram 接收 chat id。
- `data.bank_gold_source`：积存金来源，支持 `manual`、`icbc`、`ccb`。
- `data.usd_cnh_manual`：手动 USD/CNH，设置为 `0` 时自动获取。
- `thresholds.volatile_bank_gold_move_yuan`：积存金上涨或下跌达到该幅度时触发震荡提醒，默认 `6` 元/克。
- `runtime.cooldown_minutes`：普通提醒冷却时间，默认 `60` 分钟。

## 手动运行

```powershell
python main.py
```

输出内容：

1. GoldEdge 操作卡片
2. GoldEdge 详细建议
3. 数据快照

## 定时运行

```powershell
python scheduler.py
```

定时任务会按 `scheduler.interval_minutes` 检查行情。普通信号按冷却时间推送；积存金价格相对上次记录上涨或下跌达到 `volatile_bank_gold_move_yuan` 时，会触发震荡提醒。

## 每日报告

每日黄金日报由 `report_generator.py` 生成，内容包括：

1. 当日数据汇总
2. 当日偏离区间
3. 黄金股情绪
4. 明日观察点
5. 风险提示

## 数据文件

默认数据库路径：

```text
data/goldedge.db
```

该文件包含本地运行历史，不建议提交到 GitHub。

## Telegram chat id

设置环境变量：

```powershell
$env:TELEGRAM_BOT_TOKEN="your_bot_token"
python get_telegram_chat_id.py
```

也可以先在本地 `config.yaml` 中填入 `notification.telegram_token` 后运行脚本。

