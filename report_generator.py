import json
from datetime import datetime
from typing import Dict, Any, List, Optional

from database import fetch_today_snapshots, fetch_today_signals


def fmt(value, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "未获取"

    try:
        return f"{float(value):.{digits}f}{suffix}"
    except Exception:
        return str(value)


def calc_min_max(rows: List[Dict[str, Any]], key: str):
    values = []

    for row in rows:
        value = row.get(key)
        if value is None:
            continue

        try:
            values.append(float(value))
        except Exception:
            continue

    if not values:
        return None, None

    return min(values), max(values)


def calc_avg(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    values = []

    for row in rows:
        value = row.get(key)
        if value is None:
            continue

        try:
            values.append(float(value))
        except Exception:
            continue

    if not values:
        return None

    return sum(values) / len(values)


def parse_raw(row: Dict[str, Any]) -> Dict[str, Any]:
    raw = row.get("raw_json")
    if not raw:
        return {}

    try:
        data = json.loads(raw)
    except Exception:
        return {}

    return data if isinstance(data, dict) else {}


def fmt_range(low, high, digits: int = 2, suffix: str = "") -> str:
    if low is None or high is None:
        return "未获取"
    return f"{fmt(low, digits)} - {fmt(high, digits)}{suffix}"


def generate_daily_report(db_path: str) -> str:
    snapshots = fetch_today_snapshots(db_path=db_path)
    signals = fetch_today_signals(db_path=db_path)

    today = datetime.now().strftime("%Y-%m-%d")

    if not snapshots:
        return (
            f"【GoldEdge 黄金日报】\n\n"
            f"日期：{today}\n\n"
            f"今日暂无有效数据快照。"
        )

    last = snapshots[-1]
    last_raw = parse_raw(last)

    bank_min, bank_max = calc_min_max(snapshots, "bank_gold")
    bank_avg = calc_avg(snapshots, "bank_gold")
    sge_min, sge_max = calc_min_max(snapshots, "sge_gold")
    ref_min, ref_max = calc_min_max(snapshots, "reference_price")
    premium_min, premium_max = calc_min_max(snapshots, "premium")
    divergence_min, divergence_max = calc_min_max(snapshots, "data_divergence_pct")
    stock_min, stock_max = calc_min_max(snapshots, "gold_stock_avg_change_pct")
    stock_avg = calc_avg(snapshots, "gold_stock_avg_change_pct")

    sent_signals = [s for s in signals if s.get("sent") == 1]
    important_signals = [s for s in sent_signals if s.get("important") == 1]

    latest_premium = last.get("premium")
    data_status = last_raw.get("data_status") or "未知"
    confidence = last_raw.get("data_confidence") or "未知"
    main_reference = last_raw.get("main_reference") or "未知"
    price_levels = last_raw.get("price_levels") or {}
    next_actions = last_raw.get("next_actions") or []

    if not next_actions:
        next_actions = [
            "观察积存金是否靠近近期观察下沿。",
            "继续核对上海金、XAU/USD 与 USD/CNH 是否一致。",
            "若偏离突然扩大，优先确认数据源是否异常。",
            "不把单次提醒当作买卖指令，只作为观察和复盘依据。",
        ]

    if latest_premium is None:
        premium_judgement = "当前暂无积存金偏离数据。"
    elif latest_premium >= 5:
        premium_judgement = "当前积存金相对参考价偏贵，短线不适合盲目追高。"
    elif latest_premium <= 1:
        premium_judgement = "当前积存金溢价较低，可加入观察区，但仍需连续确认。"
    else:
        premium_judgement = "当前积存金偏离处于中性偏贵区间，等待更清晰信号。"

    observation_text = "暂无足够历史数据"
    if (
        price_levels.get("sample_count")
        and price_levels.get("observation_lower") is not None
        and price_levels.get("observation_upper") is not None
        and price_levels.get("observation_average") is not None
    ):
        observation_text = (
            f"近期观察下沿：{fmt(price_levels.get('observation_lower'), 2, ' 元/克')}\n"
            f"近期观察上沿：{fmt(price_levels.get('observation_upper'), 2, ' 元/克')}\n"
            f"近期均价：{fmt(price_levels.get('observation_average'), 2, ' 元/克')}"
        )
    elif bank_min is not None and bank_max is not None and bank_avg is not None:
        observation_text = (
            f"近期观察下沿：{fmt(bank_min, 2, ' 元/克')}\n"
            f"近期观察上沿：{fmt(bank_max, 2, ' 元/克')}\n"
            f"近期均价：{fmt(bank_avg, 2, ' 元/克')}"
        )

    report = f"""【GoldEdge 黄金日报】

日期：{today}

一、当日数据汇总
快照数量：{len(snapshots)}
积存金价格：{fmt(last.get("bank_gold"), 2, " 元/克")}
积存金来源：{last.get("bank_gold_source") or "未知"}
上海金 Au99.99：{fmt(last.get("sge_gold"), 2, " 元/克")}
XAU/USD：{fmt(last.get("xau_usd"), 2)}
USD/CNH：{fmt(last.get("usd_cnh"), 4)}
参考价格：{fmt(last.get("reference_price"), 2, " 元/克")}
参考来源：{last.get("reference_name") or "未知"}
当前偏离：{fmt(latest_premium, 2, " 元/克")}
数据状态：{data_status}，{confidence}置信度
主参考：{main_reference}

二、当日偏离区间
积存金区间：{fmt_range(bank_min, bank_max, 2, " 元/克")}
上海金区间：{fmt_range(sge_min, sge_max, 2, " 元/克")}
参考价区间：{fmt_range(ref_min, ref_max, 2, " 元/克")}
偏离区间：{fmt_range(premium_min, premium_max, 2, " 元/克")}
数据偏差区间：{fmt_range(divergence_min, divergence_max, 2, "%")}

短线观察区间：
{observation_text}

三、黄金股情绪
当日平均涨跌幅：{fmt(stock_avg, 2, "%")}
情绪区间：{fmt_range(stock_min, stock_max, 2, "%")}
最新情绪：{fmt(last.get("gold_stock_avg_change_pct"), 2, "%")}
重要信号数量：{len(important_signals)}

四、明日观察点
当前判断：{premium_judgement}
1. {next_actions[0] if len(next_actions) > 0 else "继续观察积存金偏离。"}
2. {next_actions[1] if len(next_actions) > 1 else "核对主要数据源是否一致。"}
3. {next_actions[2] if len(next_actions) > 2 else "关注上海金与国际折算价偏差是否收敛。"}
4. {next_actions[3] if len(next_actions) > 3 else "观察黄金股情绪是否过热。"}

五、风险提示
1. 本日报只做监控、提醒和复盘，不构成买卖指令。
2. 积存金价格可能存在银行端点差、延迟和交易时段差异。
3. 国际折算价依赖 XAU/USD 与 USD/CNH，数据异常会放大误差。
4. 当数据源冲突时，优先降低置信度，而不是强行给方向。
"""

    return report.strip()
