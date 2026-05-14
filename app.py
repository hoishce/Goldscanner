from datetime import datetime
import json
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml
from streamlit_autorefresh import st_autorefresh

from database import (
    get_db_path,
    fetch_latest_snapshot,
    fetch_recent_snapshots,
    fetch_recent_signals,
    parse_snapshot_raw,
    extract_gold_stock_top,
    classify_gold_stock_emotion,
)


CONFIG_PATH = Path("config.yaml")


def load_config():
    if not CONFIG_PATH.exists():
        return {}

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def fmt_num(value, digits=2, suffix=""):
    if value is None:
        return "未获取"

    try:
        return f"{float(value):.{digits}f}{suffix}"
    except Exception:
        return str(value)


def safe_float(value):
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def calc_status_text(latest):
    if not latest:
        return "暂无数据"

    premium = safe_float(latest.get("premium"))

    if premium is None:
        return "暂无偏离数据"

    if premium >= 5:
        return "积存金偏贵"

    if premium <= 1:
        return "低溢价观察区"

    return "中性区间"


def render_header(latest, latest_raw):
    st.subheader("实时概览")

    col1, col2, col3, col4 = st.columns(4)

    col1.metric(
        "积存金",
        fmt_num(latest.get("bank_gold"), 2, " 元/克")
    )

    col2.metric(
        "上海金 Au99.99",
        fmt_num(latest.get("sge_gold"), 2, " 元/克")
    )

    col3.metric(
        "参考价格",
        fmt_num(latest.get("reference_price"), 2, " 元/克")
    )

    col4.metric(
        "积存金偏离",
        fmt_num(latest.get("premium"), 2, " 元/克")
    )

    col5, col6, col7, col8 = st.columns(4)

    col5.metric(
        "XAU/USD",
        fmt_num(latest.get("xau_usd"), 2)
    )

    col6.metric(
        "USD/CNH",
        fmt_num(latest.get("usd_cnh"), 4)
    )

    col7.metric(
        "黄金股平均涨幅",
        fmt_num(latest.get("gold_stock_avg_change_pct"), 2, "%")
    )

    col8.metric(
        "当前状态",
        calc_status_text(latest)
    )

    st.caption(f"数据时间：{latest.get('created_at', '未知')}")
    st.caption(f"积存金来源：{latest.get('bank_gold_source') or latest_raw.get('bank_gold_source') or '未知'}")
    st.caption(f"参考来源：{latest.get('reference_name') or '未知'}")


def render_alert_panel(latest):
    st.subheader("当前判断")

    premium = safe_float(latest.get("premium"))

    if premium is None:
        st.info("当前暂无积存金偏离数据。")
        return

    if premium >= 5:
        st.error(
            f"当前积存金相对参考价偏贵，偏离 {premium:.2f} 元/克。"
            "短线不适合盲目追高，建议等待偏离收敛。"
        )
    elif premium <= 1:
        st.info(
            f"当前积存金处于低溢价观察区，偏离 {premium:.2f} 元/克。"
            "可以加入观察，但不等于立即买入。"
        )
    else:
        st.success(
            f"当前积存金偏离 {premium:.2f} 元/克，处于相对中性区间。"
        )


def render_gold_stock_panel(latest, latest_raw):
    st.subheader("黄金股情绪")

    avg_change = latest.get("gold_stock_avg_change_pct")
    emotion = classify_gold_stock_emotion(avg_change)

    col1, col2 = st.columns([1, 3])

    col1.metric(
        "情绪等级",
        emotion["level"]
    )

    col2.info(emotion["description"])

    top_stocks = extract_gold_stock_top(latest)

    if not top_stocks:
        st.caption("暂无黄金股样本明细。若你关闭了 enable_gold_stocks，这里会显示为空。")
        return

    df = pd.DataFrame(top_stocks)

    rename_map = {
        "代码": "代码",
        "名称": "名称",
        "最新价": "最新价",
        "涨跌幅": "涨跌幅",
    }

    existing_cols = [c for c in rename_map.keys() if c in df.columns]

    if existing_cols:
        df = df[existing_cols]

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
    )


def render_recent_signals(db_path):
    st.subheader("最近信号")

    rows = fetch_recent_signals(limit=30, db_path=db_path)

    if not rows:
        st.info("暂无信号记录。")
        return

    df = pd.DataFrame(rows)
    df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")

    show_cols = [
        "created_at",
        "title",
        "important",
        "sent",
        "body",
    ]

    show_cols = [c for c in show_cols if c in df.columns]

    st.dataframe(
        df[show_cols],
        use_container_width=True,
        hide_index=True,
    )


def render_history_charts(db_path):
    st.subheader("历史走势")

    rows = fetch_recent_snapshots(limit=1000, db_path=db_path)

    if not rows:
        st.info("暂无历史数据。请先启动 scheduler.py。")
        return

    df = pd.DataFrame(rows)

    if "created_at" not in df.columns:
        st.warning("历史数据缺少 created_at 字段。")
        return

    df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")
    df = df.dropna(subset=["created_at"])
    df = df.sort_values("created_at")

    numeric_cols = [
        "bank_gold",
        "sge_gold",
        "reference_price",
        "premium",
        "xau_usd",
        "usd_cnh",
        "gold_stock_avg_change_pct",
    ]

    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    with st.expander("历史数据表", expanded=False):
        show_cols = [
            "created_at",
            "bank_gold",
            "sge_gold",
            "reference_price",
            "premium",
            "xau_usd",
            "usd_cnh",
            "gold_stock_avg_change_pct",
            "reference_name",
        ]

        show_cols = [c for c in show_cols if c in df.columns]

        st.dataframe(
            df[show_cols].tail(200),
            use_container_width=True,
            hide_index=True,
        )

    chart_df = df.set_index("created_at")

    price_cols = [
        c for c in ["bank_gold", "sge_gold", "reference_price"]
        if c in chart_df.columns
    ]

    if price_cols:
        st.markdown("#### 积存金 / 上海金 / 参考价")
        st.line_chart(chart_df[price_cols])

    if "premium" in chart_df.columns:
        st.markdown("#### 积存金偏离")
        st.line_chart(chart_df[["premium"]])

    if "gold_stock_avg_change_pct" in chart_df.columns:
        stock_series = chart_df[["gold_stock_avg_change_pct"]].dropna()
        if not stock_series.empty:
            st.markdown("#### 黄金股平均涨跌幅")
            st.line_chart(stock_series)


def render_data_quality(latest):
    st.subheader("数据源状态")

    checks = []

    checks.append({
        "数据项": "积存金",
        "状态": "正常" if latest.get("bank_gold") is not None else "缺失",
        "数值": fmt_num(latest.get("bank_gold"), 2, " 元/克"),
    })

    checks.append({
        "数据项": "上海金 Au99.99",
        "状态": "正常" if latest.get("sge_gold") is not None else "缺失",
        "数值": fmt_num(latest.get("sge_gold"), 2, " 元/克"),
    })

    checks.append({
        "数据项": "XAU/USD",
        "状态": "正常" if latest.get("xau_usd") is not None else "缺失",
        "数值": fmt_num(latest.get("xau_usd"), 2),
    })

    checks.append({
        "数据项": "USD/CNH",
        "状态": "正常" if latest.get("usd_cnh") is not None else "缺失",
        "数值": fmt_num(latest.get("usd_cnh"), 4),
    })

    checks.append({
        "数据项": "黄金股情绪",
        "状态": "正常" if latest.get("gold_stock_avg_change_pct") is not None else "未启用/缺失",
        "数值": fmt_num(latest.get("gold_stock_avg_change_pct"), 2, "%"),
    })

    st.dataframe(
        pd.DataFrame(checks),
        use_container_width=True,
        hide_index=True,
    )


def main():
    st.set_page_config(
        page_title="GoldEdge Scanner",
        layout="wide",
    )

    st.title("GoldEdge Scanner｜黄金错价与情绪监控器")

    # 页面只读数据库，自动刷新不会重复抓取行情
    st_autorefresh(interval=60 * 1000, key="goldedge_db_autorefresh")

    if st.button("立即刷新页面"):
        st.rerun()

    st.caption(f"页面刷新时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    cfg = load_config()
    db_path = get_db_path(cfg)

    latest = fetch_latest_snapshot(db_path=db_path)

    if not latest:
        st.warning("数据库暂无数据。请先运行 python scheduler.py 或 python main.py。")
        return

    latest_raw = parse_snapshot_raw(latest)

    render_header(latest, latest_raw)

    st.divider()

    render_alert_panel(latest)

    st.divider()

    render_gold_stock_panel(latest, latest_raw)

    st.divider()

    render_history_charts(db_path)

    st.divider()

    render_recent_signals(db_path)

    st.divider()

    render_data_quality(latest)


if __name__ == "__main__":
    main()