from typing import Dict, Any, List, Optional
import math


def safe_float(value) -> Optional[float]:
    try:
        if value is None:
            return None
        if isinstance(value, str) and value.strip() in ["", "未获取", "None"]:
            return None
        num = float(value)
        if math.isnan(num):
            return None
        return num
    except Exception:
        return None


def classify_premium(premium: Optional[float]) -> Dict[str, Any]:
    """
    积存金相对参考价的偏离判断。
    premium = bank_gold - reference_price
    """
    if premium is None:
        return {
            "level": "unknown",
            "label": "暂无偏离数据",
            "description": "当前缺少积存金或参考价格，无法判断偏离。",
        }

    if premium >= 8:
        return {
            "level": "very_expensive",
            "label": "明显偏贵",
            "description": f"积存金高于参考价 {premium:.2f} 元/克，追高风险较大。",
        }

    if premium >= 5:
        return {
            "level": "expensive",
            "label": "偏贵",
            "description": f"积存金高于参考价 {premium:.2f} 元/克，短线不适合盲目追高。",
        }

    if premium >= 1:
        return {
            "level": "neutral",
            "label": "中性",
            "description": f"积存金相对参考价偏离 {premium:.2f} 元/克，处于相对中性区间。",
        }

    if premium >= -5:
        return {
            "level": "low_premium",
            "label": "低溢价观察",
            "description": f"积存金相对参考价偏离 {premium:.2f} 元/克，可加入观察区。",
        }

    return {
        "level": "deep_discount",
        "label": "明显低于参考价",
        "description": f"积存金低于参考价 {abs(premium):.2f} 元/克，需要确认数据源和价格滞后。",
    }


def classify_reference_quality(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """
    判断参考价是否可靠。
    如果国际折算价和上海金偏差过大，则提醒以国内上海金为主。
    """
    theory_gold = safe_float(snapshot.get("theory_gold"))
    sge_gold = safe_float(snapshot.get("sge_gold"))
    reference_name = snapshot.get("reference_name", "")

    if not theory_gold or not sge_gold:
        return {
            "level": "partial",
            "label": "部分数据缺失",
            "description": "国际折算价或上海金缺失，参考价可信度一般。",
        }

    gap_pct = abs(theory_gold - sge_gold) / sge_gold * 100

    if gap_pct >= 5:
        return {
            "level": "warning",
            "label": "参考价偏差较大",
            "description": (
                f"国际折算价与上海金偏差 {gap_pct:.2f}%，"
                f"当前参考来源为：{reference_name}。建议优先核对数据源。"
            ),
        }

    if gap_pct >= 3:
        return {
            "level": "caution",
            "label": "参考价存在偏差",
            "description": (
                f"国际折算价与上海金偏差 {gap_pct:.2f}%，"
                f"建议以国内上海金和银行积存金实际价格为主。"
            ),
        }

    return {
        "level": "normal",
        "label": "参考价正常",
        "description": f"国际折算价与上海金偏差 {gap_pct:.2f}%，参考关系较正常。",
    }


def classify_gold_stock_emotion(avg_change_pct: Optional[float]) -> Dict[str, Any]:
    """
    黄金股情绪判断。
    """
    avg_change_pct = safe_float(avg_change_pct)

    if avg_change_pct is None:
        return {
            "level": "unknown",
            "label": "黄金股情绪未获取",
            "description": "黄金股数据未启用或接口暂不可用，情绪因子不参与判断。",
        }

    if avg_change_pct >= 3:
        return {
            "level": "very_hot",
            "label": "黄金股明显过热",
            "description": f"黄金股样本平均涨幅 {avg_change_pct:.2f}%，短线情绪明显偏热。",
        }

    if avg_change_pct >= 2:
        return {
            "level": "hot",
            "label": "黄金股偏热",
            "description": f"黄金股样本平均涨幅 {avg_change_pct:.2f}%，市场情绪偏热。",
        }

    if avg_change_pct >= 0.5:
        return {
            "level": "warm",
            "label": "黄金股温和偏强",
            "description": f"黄金股样本平均涨幅 {avg_change_pct:.2f}%，情绪温和偏强。",
        }

    if avg_change_pct <= -2:
        return {
            "level": "cold",
            "label": "黄金股偏冷",
            "description": f"黄金股样本平均涨幅 {avg_change_pct:.2f}%，短线资金情绪偏冷。",
        }

    return {
        "level": "neutral",
        "label": "黄金股中性",
        "description": f"黄金股样本平均涨幅 {avg_change_pct:.2f}%，暂无明显情绪信号。",
    }


def infer_short_trend(recent_snapshots: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    根据最近数据库快照判断短周期趋势。
    不依赖复杂模型，只看参考价和积存金最近变化。
    """
    if not recent_snapshots or len(recent_snapshots) < 3:
        return {
            "level": "unknown",
            "label": "趋势样本不足",
            "description": "历史快照数量不足，暂不判断短周期趋势。",
        }

    first = recent_snapshots[0]
    last = recent_snapshots[-1]

    first_ref = safe_float(first.get("reference_price"))
    last_ref = safe_float(last.get("reference_price"))

    first_bank = safe_float(first.get("bank_gold"))
    last_bank = safe_float(last.get("bank_gold"))

    if first_ref is None or last_ref is None:
        return {
            "level": "unknown",
            "label": "趋势数据缺失",
            "description": "参考价历史数据不足，暂不判断短周期趋势。",
        }

    ref_change = last_ref - first_ref
    bank_change = None

    if first_bank is not None and last_bank is not None:
        bank_change = last_bank - first_bank

    if ref_change >= 3:
        label = "参考价短线走强"
        level = "up"
        desc = f"最近周期参考价上涨 {ref_change:.2f} 元/克。"
    elif ref_change <= -3:
        label = "参考价短线走弱"
        level = "down"
        desc = f"最近周期参考价下跌 {abs(ref_change):.2f} 元/克。"
    else:
        label = "参考价震荡"
        level = "flat"
        desc = f"最近周期参考价变化 {ref_change:.2f} 元/克，短线偏震荡。"

    if bank_change is not None:
        desc += f" 积存金同期变化 {bank_change:.2f} 元/克。"

    return {
        "level": level,
        "label": label,
        "description": desc,
        "ref_change": ref_change,
        "bank_change": bank_change,
    }


def build_strategy_advice(
    snapshot: Dict[str, Any],
    recent_snapshots: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    GoldEdge 核心建议引擎。
    不给绝对买卖指令，只输出观察/等待/谨慎/不追高等建议。
    """
    bank_gold = safe_float(snapshot.get("bank_gold"))
    reference_price = safe_float(snapshot.get("reference_price"))

    premium = None
    if bank_gold is not None and reference_price is not None:
        premium = bank_gold - reference_price

    premium_info = classify_premium(premium)
    reference_info = classify_reference_quality(snapshot)
    stock_info = classify_gold_stock_emotion(snapshot.get("gold_stock_avg_change_pct"))
    trend_info = infer_short_trend(recent_snapshots)

    reasons = []
    risks = []

    if premium_info["description"]:
        reasons.append(premium_info["description"])

    if reference_info["description"]:
        reasons.append(reference_info["description"])

    if trend_info["description"]:
        reasons.append(trend_info["description"])

    if stock_info["description"]:
        reasons.append(stock_info["description"])

    premium_level = premium_info["level"]
    trend_level = trend_info["level"]
    reference_level = reference_info["level"]
    stock_level = stock_info["level"]

    action_level = "observe"
    action_label = "继续观察"
    action_detail = "当前信号不足，不建议做激进动作。"
    confidence = "中"

    # 数据质量优先
    if reference_level in ["warning"]:
        action_level = "data_check"
        action_label = "优先核对数据"
        action_detail = "参考价偏差较大，建议先确认 XAU/USD、USD/CNH、上海金和银行价格是否异常。"
        confidence = "低"
        risks.append("当前参考价之间偏差较大，可能存在数据源异常或口径差异。")

    elif premium_level in ["very_expensive", "expensive"]:
        action_level = "avoid_chase"
        action_label = "不追高"
        action_detail = "当前积存金相对参考价偏贵，适合等待偏离收敛。"
        confidence = "中高"
        risks.append("若强行买入，短线可能承受溢价回落风险。")

    elif premium_level == "neutral":
        action_level = "neutral_wait"
        action_label = "中性等待"
        action_detail = "当前偏离不极端，适合继续观察，不必急于操作。"
        confidence = "中"

    elif premium_level == "low_premium":
        if trend_level == "down":
            action_level = "wait"
            action_label = "低溢价但先等待"
            action_detail = "虽然积存金溢价较低，但参考价短线走弱，低溢价可能来自价格下行压力。"
            confidence = "中"
            risks.append("参考价短线下行时，低溢价不一定等于低风险机会。")
        elif stock_level in ["very_hot", "hot"]:
            action_level = "cautious_observe"
            action_label = "低溢价谨慎观察"
            action_detail = "积存金低溢价，但黄金股情绪偏热，说明市场短线可能已有追涨情绪。"
            confidence = "中"
            risks.append("黄金股情绪偏热时，相关资产可能存在短线回落或分化。")
        else:
            action_level = "watch_zone"
            action_label = "低溢价观察区"
            action_detail = "积存金相对参考价偏低，可加入观察区，但仍需等待价格确认。"
            confidence = "中高"

    elif premium_level == "deep_discount":
        action_level = "verify_discount"
        action_label = "明显低价但需核对"
        action_detail = "积存金明显低于参考价，先确认银行价格、参考价和汇率数据是否真实同步。"
        confidence = "中"
        risks.append("明显折价可能是数据源延迟、口径差异或参考价异常造成。")

    # 通用风险
    if snapshot.get("bank_gold_source") and "手动" in str(snapshot.get("bank_gold_source")):
        risks.append("积存金价格来自手动或兜底来源，需定期更新。")

    if snapshot.get("usd_cnh") and snapshot.get("theory_gold"):
        risks.append("国际折算价依赖 USD/CNH 汇率，手动汇率或延迟汇率会影响判断。")

    risks.append("本工具仅提供监控和复盘建议，不构成买卖指令。")

    return {
        "action_level": action_level,
        "action_label": action_label,
        "action_detail": action_detail,
        "confidence": confidence,
        "premium": premium,
        "premium_info": premium_info,
        "reference_info": reference_info,
        "stock_info": stock_info,
        "trend_info": trend_info,
        "reasons": reasons,
        "risks": risks,
    }


def format_advice_text(advice: Dict[str, Any]) -> str:
    """
    生成适合 Bark / Telegram / 日报展示的文本。
    """
    lines = []

    lines.append(f"建议等级：{advice.get('action_label', '未知')}")
    lines.append(f"操作倾向：{advice.get('action_detail', '暂无')}")
    lines.append(f"置信度：{advice.get('confidence', '未知')}")

    lines.append("")
    lines.append("核心原因：")
    for idx, reason in enumerate(advice.get("reasons", []), start=1):
        lines.append(f"{idx}. {reason}")

    lines.append("")
    lines.append("风险提示：")
    for idx, risk in enumerate(advice.get("risks", []), start=1):
        lines.append(f"{idx}. {risk}")

    return "\n".join(lines)