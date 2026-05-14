from advice_engine import build_strategy_advice, format_advice_text
from database import (
    get_db_path,
    init_db,
    save_snapshot,
    save_signal,
    fetch_recent_snapshots_for_advice,
)
import re
from io import StringIO
import os
import ssl
# 强制清理代理，避免 AKShare / requests 被错误代理影响
for key in [
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy"
]:
    os.environ.pop(key, None)

# 国内数据接口建议直连
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import akshare as ak
import pandas as pd
import requests
import yaml
from requests.adapters import HTTPAdapter


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
CACHE_PATH = BASE_DIR / "sent_cache.json"

OZ_TO_GRAM = 31.1034768
MARKET_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/",
}


def _market_get(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 10,
) -> requests.Response:
    """行情接口请求：绕开 Windows 系统代理，避免本地代理断开影响东方财富。"""
    with requests.Session() as session:
        session.trust_env = False
        response = session.get(
            url,
            params=params,
            headers=headers or MARKET_HEADERS,
            timeout=timeout,
        )
        response.raise_for_status()
        return response


def _legacy_tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
        context.options |= ssl.OP_LEGACY_SERVER_CONNECT
    return context


class _LegacyTLSAdapter(HTTPAdapter):
    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        pool_kwargs["ssl_context"] = _legacy_tls_context()
        return super().init_poolmanager(
            connections,
            maxsize,
            block=block,
            **pool_kwargs,
        )


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(result):
        return None
    return result


def _first_numeric(df: pd.DataFrame, columns: List[str]) -> Optional[float]:
    for column in columns:
        if column not in df.columns:
            continue
        values = pd.to_numeric(df[column], errors="coerce").dropna()
        if not values.empty:
            return float(values.iloc[-1])
    return None


def _row_numeric(row: pd.Series, columns: List[str]) -> Optional[float]:
    for column in columns:
        if column not in row.index:
            continue
        value = _as_float(row[column])
        if value is not None:
            return value
    return None


def _filter_contains(df: pd.DataFrame, column: str, pattern: str) -> pd.DataFrame:
    if column not in df.columns:
        return df.iloc[0:0]
    return df[df[column].astype(str).str.contains(pattern, case=False, na=False, regex=True)]


def _format_value(value: Any, unit: str = "", decimals: int = 2) -> str:
    number = _as_float(value)
    if number is None:
        return "未获取"
    return f"{number:.{decimals}f}{unit}"


def _format_signed_value(value: Any, unit: str = "", decimals: int = 2) -> str:
    number = _as_float(value)
    if number is None:
        return "未获取"
    return f"{number:+.{decimals}f}{unit}"


def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError("找不到 config.yaml，请先创建配置文件。")

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    if not isinstance(data, dict):
        raise ValueError("config.yaml 格式不正确，顶层内容应为字典。")

    return data


def send_bark(bark_key: str, title: str, body: str, important: bool = False) -> None:
    if not bark_key:
        return

    cfg = load_config()
    ncfg = cfg.get("notification", {})

    bark_key = bark_key.strip()

    sound_normal = ncfg.get("bark_sound_normal", "bell")
    sound_important = ncfg.get("bark_sound_important", "alarm")
    icon = ncfg.get("bark_icon", "")
    jump_url = ncfg.get("bark_url", "")

    payload = {
        "device_key": bark_key,
        "title": title,
        "body": body,
        "group": "GoldEdge",
        "sound": sound_important if important else sound_normal,
        "level": "timeSensitive" if important else "active",
        "isArchive": "1",
    }

    if icon:
        payload["icon"] = icon

    if jump_url:
        payload["url"] = jump_url

    r = requests.post(
        "https://api.day.app/push",
        json=payload,
        timeout=10,
    )
    r.raise_for_status()

def send_telegram(token: str, chat_id: str, title: str, body: str) -> None:
    if not token or not chat_id:
        return

    cfg = load_config()
    ncfg = cfg.get("notification", {})
    proxy_url = ncfg.get("telegram_proxy", "")

    proxies = None
    if proxy_url:
        proxies = {
            "http": proxy_url,
            "https": proxy_url,
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    text = f"<b>{title}</b>\n\n{body}"

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
    }

    r = requests.post(url, json=payload, timeout=20, proxies=proxies)
    r.raise_for_status()

def notify(cfg: Dict[str, Any], title: str, body: str, important: bool = False) -> bool:
    ncfg = cfg.get("notification", {})

    success = False
    errors = []

    bark_key = ncfg.get("bark_key", "")
    telegram_token = ncfg.get("telegram_token", "")
    telegram_chat_id = ncfg.get("telegram_chat_id", "")

    if bark_key:
        try:
            send_bark(
                bark_key=bark_key,
                title=title,
                body=body,
                important=important,
            )
            print("Bark 推送成功")
            success = True
        except Exception as e:
            errors.append(f"Bark 推送失败: {e}")

    if telegram_token and telegram_chat_id:
        try:
            send_telegram(
                token=telegram_token,
                chat_id=telegram_chat_id,
                title=title,
                body=body,
            )
            print("Telegram 推送成功")
            success = True
        except Exception as e:
            errors.append(f"Telegram 推送失败: {e}")

    if errors:
        print("\n".join(errors))

    return success


def load_cache() -> Dict[str, float]:
    if not CACHE_PATH.exists():
        return {}

    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}

    if not isinstance(data, dict):
        return {}

    return {str(key): float(value) for key, value in data.items()}


def save_cache(cache: Dict[str, float]) -> None:
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def signal_key(title: str, body: str) -> str:
    raw = title
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def is_in_cooldown(title: str, body: str, cooldown_minutes: int) -> bool:
    cache = load_cache()
    key = signal_key(title, body)
    now = time.time()
    last_sent = cache.get(key, 0)

    return now - last_sent < cooldown_minutes * 60


def mark_sent(title: str, body: str) -> None:
    cache = load_cache()
    key = signal_key(title, body)
    cache[key] = time.time()
    save_cache(cache)


def get_sge_gold_price(symbol: str = "Au99.99") -> Optional[float]:
    """获取上海黄金交易所实时行情，单位：元/克。"""
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Origin": "https://www.sge.com.cn",
        "Referer": "https://www.sge.com.cn/",
        "User-Agent": MARKET_HEADERS["User-Agent"],
        "X-Requested-With": "XMLHttpRequest",
    }

    for attempt in range(3):
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.get(
                    "https://www.sge.com.cn/graph/quotations",
                    data={"instid": symbol},
                    headers=headers,
                    timeout=10,
                )
                response.raise_for_status()

            data = response.json()
            prices = pd.to_numeric(pd.Series(data.get("data", [])), errors="coerce")
            prices = prices.dropna()
            if not prices.empty:
                return float(prices.iloc[-1])
        except Exception as exc:
            if attempt == 2:
                print(f"上金所直连获取失败: {exc}")
            else:
                time.sleep(0.8)

    try:
        df = ak.spot_quotations_sge(symbol=symbol)
        if df is None or df.empty:
            return None
        return _first_numeric(df, ["现价", "最新价", "价格"])
    except Exception as exc:
        print(f"AKShare 上海金兜底失败: {exc}")
        return None

def http_get_no_proxy(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 10,
    legacy_tls: bool = False,
) -> requests.Response:
    """
    单独请求网页时不使用系统代理，避免你之前遇到的 ProxyError。
    """
    session = requests.Session()
    session.trust_env = False
    if legacy_tls:
        session.mount("https://", _LegacyTLSAdapter())

    if headers is None:
        headers = {
            "User-Agent": "Mozilla/5.0",
        }

    try:
        r = session.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        return r
    finally:
        session.close()


def extract_number(value) -> Optional[float]:
    """
    从 '1022.41 元/克'、'1,022.41' 这类文本中提取数字。
    """
    if value is None or pd.isna(value):
        return None

    text = str(value).replace(",", "").strip()
    match = re.search(r"\d+(?:\.\d+)?", text)

    if not match:
        return None

    return float(match.group(0))


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    处理 pandas read_html 读出来的多级表头。
    """
    df = df.copy()

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [
            "_".join([str(x) for x in col if str(x) != "nan"]).strip()
            for col in df.columns
        ]
    else:
        df.columns = [str(c).strip() for c in df.columns]

    return df


def get_icbc_gold_accrual_price(price_type: str = "active") -> Optional[float]:
    """
    获取工商银行积存金价格。

    price_type:
    active  = 实时主动积存价格
    regular = 定期积存价
    redeem  = 赎回价
    """
    url = "https://mybank.icbc.com.cn/icbc/newperbank/perbank3/gold/goldaccrual_query_out.jsp"

    try:
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://mybank.icbc.com.cn/",
        }

        r = http_get_no_proxy(url, headers=headers, timeout=10, legacy_tls=True)
        r.encoding = r.apparent_encoding or "gbk"

        tables = pd.read_html(StringIO(r.text))

        if not tables:
            return None

        if price_type == "regular":
            col_keywords = ["定期积存价"]
        elif price_type == "redeem":
            col_keywords = ["赎回价"]
        else:
            col_keywords = ["实时主动积存价格", "主动积存"]

        for table in tables:
            df = normalize_columns(table)

            # 找包含“积存金”的行
            row_mask = df.astype(str).apply(
                lambda row: row.str.contains("积存金", na=False).any(),
                axis=1
            )

            if not row_mask.any():
                continue

            row = df[row_mask].iloc[0]

            # 优先按列名找价格
            for col in df.columns:
                if any(keyword in str(col) for keyword in col_keywords):
                    price = extract_number(row[col])
                    if price:
                        return price

            # 如果列名不稳定，就从这一行里找合理的金价数字
            candidates = []
            for value in row.values:
                price = extract_number(value)
                if price and 100 < price < 3000:
                    candidates.append(price)

            if candidates:
                return candidates[0]

        return None

    except Exception as e:
        print(f"工行积存金价格获取失败: {e}")
        return None


def get_ccb_gold_accrual_price() -> Optional[float]:
    """
    尝试获取建设银行黄金积存价格。
    建行页面有时数据是动态加载的，所以这个函数作为备用源。
    """
    urls = [
        "https://www.ccb.com/chn/home/gjs_sp/scxq/index.shtml",
        "https://www.ccb.com/chn/fqlm/gold3v/scxq/jxgjsxq/index.shtml",
    ]

    for url in urls:
        try:
            headers = {
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://www.ccb.com/",
            }

            r = http_get_no_proxy(url, headers=headers, timeout=10)
            r.encoding = r.apparent_encoding or "utf-8"

            tables = pd.read_html(StringIO(r.text))

            for table in tables:
                df = normalize_columns(table)

                row_mask = df.astype(str).apply(
                    lambda row: row.str.contains("积存金|黄金积存", na=False).any(),
                    axis=1
                )

                if not row_mask.any():
                    continue

                row = df[row_mask].iloc[0]

                # 优先找明确价格列
                for col in df.columns:
                    if any(k in str(col) for k in ["当日积存价", "赎回价", "买入价", "最新价"]):
                        price = extract_number(row[col])
                        if price and 100 < price < 3000:
                            return price

                # 兜底：找这一行里的合理金价数字
                candidates = []
                for value in row.values:
                    price = extract_number(value)
                    if price and 100 < price < 3000:
                        candidates.append(price)

                if candidates:
                    return candidates[0]

        except Exception as e:
            print(f"建行积存金价格获取失败: {e}")

    return None


def get_bank_gold_price(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """
    自动获取银行积存金价格。
    获取失败时返回手动价格。
    """
    data_cfg = cfg.get("data", {})

    source = str(data_cfg.get("bank_gold_source", "manual")).lower()
    price_type = str(data_cfg.get("bank_gold_price_type", "active")).lower()
    manual_price = float(data_cfg.get("bank_gold_price_manual", 0) or 0)

    price = None
    source_name = "手动填写"

    if source == "icbc":
        price = get_icbc_gold_accrual_price(price_type=price_type)
        source_name = f"工商银行积存金自动获取({price_type})"

    elif source == "ccb":
        price = get_ccb_gold_accrual_price()
        source_name = "建设银行黄金积存自动获取"

    elif source == "manual":
        price = manual_price
        source_name = "手动填写"

    if price is None or price <= 0:
        if manual_price > 0:
            return {
                "price": manual_price,
                "source": "自动获取失败，使用手动兜底价格",
            }

        return {
            "price": 0,
            "source": "未获取到积存金价格",
        }

    return {
        "price": price,
        "source": source_name,
    }

def get_usd_cnh() -> Optional[float]:
    """
    获取 USD/CNH。
    优先直接请求东方财富单品种接口；
    失败后使用 AKShare 和新浪外汇接口兜底。
    """
    # 方案 1：东方财富单品种接口，避免 AKShare 全量分页请求不稳定
    try:
        data = _market_get(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            params={
                "fltt": "2",
                "secids": "133.USDCNH",
                "fields": "f12,f13,f14,f2,f3",
            },
        ).json()
        diff = ((data.get("data") or {}).get("diff") or [])
        if diff:
            price = _as_float(diff[0].get("f2"))
            if price and price > 0:
                return price
    except Exception as e:
        print(f"东方财富 USD/CNH 获取失败: {e}")

    # 方案 2：AKShare 东方财富外汇接口
    try:
        df = ak.forex_spot_em()
        if df is not None and not df.empty:
            df["代码"] = df["代码"].astype(str).str.upper()

            row = df[df["代码"] == "USDCNH"]

            if row.empty and "名称" in df.columns:
                row = df[df["名称"].astype(str).str.contains("美元兑离岸人民币|离岸人民币", na=False)]

            if not row.empty:
                price = pd.to_numeric(row.iloc[0]["最新价"], errors="coerce")
                if not pd.isna(price):
                    return float(price)

    except Exception as e:
        print(f"AKShare USD/CNH 获取失败: {e}")

    # 方案 3：新浪外汇接口兜底
    try:
        url = "https://hq.sinajs.cn/list=fx_susdcnh"
        headers = {
            "Referer": "https://finance.sina.com.cn",
            "User-Agent": "Mozilla/5.0",
        }

        r = _market_get(
            url,
            headers=headers,
            timeout=10,
        )

        text = r.text
        if '"' not in text:
            return None

        content = text.split('"')[1]
        parts = content.split(",")

        # 新浪返回里第 2 个字段通常是当前价
        price = float(parts[1])

        if price > 0:
            return price

    except Exception as e:
        print(f"新浪 USD/CNH 兜底获取失败: {e}")

    return None


def get_xau_usd() -> Optional[float]:
    """获取 XAU/USD，优先使用新浪外盘商品接口，失败后使用东方财富国际期货接口。"""
    try:
        r = _market_get(
            "https://hq.sinajs.cn/",
            params={"list": "hf_XAU"},
            headers={
                "Referer": "https://finance.sina.com.cn/",
                "User-Agent": "Mozilla/5.0",
            },
        )
        text = r.text
        if '"' in text:
            content = text.split('"')[1]
            price = _as_float(content.split(",")[0])
            if price and price > 0:
                return price
    except Exception as exc:
        print(f"新浪 XAU/USD 获取失败: {exc}")

    try:
        data = _market_get(
            "https://futsseapi.eastmoney.com/list/COMEX,NYMEX,COBOT,SGX,NYBOT,LME,MDEX,TOCOM,IPE",
            params={
                "orderBy": "dm",
                "sort": "desc",
                "pageSize": "1000",
                "pageIndex": "0",
                "token": "58b2fa8f54638b60b87d69b31969089c",
                "field": "dm,sc,name,p,zsjd,zde,zdf,f152,o,h,l,zjsj,vol,wp,np,ccl",
                "blockName": "callback",
            },
        ).json()
        rows = data.get("list") or []
        for code in ("MGC00Y", "GC00Y"):
            for row in rows:
                if str(row.get("dm")) == code:
                    price = _as_float(row.get("p"))
                    if price and price > 0:
                        return price
    except Exception as exc:
        print(f"东方财富 XAU/USD 兜底获取失败: {exc}")
        return None


def _eastmoney_a_stock_secid(code: str) -> str:
    normalized = str(code).strip().zfill(6)
    market = "1" if normalized.startswith(("5", "6", "9")) else "0"
    return f"{market}.{normalized}"


def get_gold_stock_emotion(codes: List[str]) -> Dict[str, Any]:
    """获取黄金股样本平均涨跌幅，涨跌幅单位为百分比。"""
    target_codes = [str(code).strip().zfill(6) for code in codes if str(code).strip()]
    if not target_codes:
        return {"avg_change_pct": None, "top": []}

    try:
        data = _market_get(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            params={
                "fltt": "2",
                "secids": ",".join(
                    _eastmoney_a_stock_secid(code) for code in target_codes
                ),
                "fields": "f12,f14,f2,f3",
            },
        ).json()
        diff = ((data.get("data") or {}).get("diff") or [])
        if not diff:
            return {"avg_change_pct": None, "top": []}

        rows = pd.DataFrame(diff).rename(
            columns={
                "f12": "代码",
                "f14": "名称",
                "f2": "最新价",
                "f3": "涨跌幅",
            }
        )
        rows["代码"] = rows["代码"].astype(str).str.zfill(6)
        rows["最新价"] = pd.to_numeric(rows["最新价"], errors="coerce")
        rows["涨跌幅"] = pd.to_numeric(rows["涨跌幅"], errors="coerce")
        rows = rows.dropna(subset=["涨跌幅"])
        if rows.empty:
            return {"avg_change_pct": None, "top": []}

        avg_change = float(rows["涨跌幅"].mean())
        top = (
            rows[["代码", "名称", "最新价", "涨跌幅"]]
            .sort_values("涨跌幅", ascending=False)
            .head(5)
            .to_dict("records")
        )

        return {"avg_change_pct": avg_change, "top": top}
    except Exception as exc:
        print(f"获取黄金股行情失败: {exc}")
        return {"avg_change_pct": None, "top": []}


def calc_theoretical_cny_gold(xau_usd: float, usd_cnh: float) -> float:
    """国际金价换算成人民币金价，单位：元/克。"""
    return xau_usd * usd_cnh / OZ_TO_GRAM


def validate_market_data(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    thresholds = cfg.get("thresholds", {})
    warn_pct = float(thresholds.get("data_divergence_warn_pct", 3.0))
    block_pct = float(thresholds.get("data_divergence_block_pct", 5.0))

    xau_usd = _as_float(snapshot.get("xau_usd"))
    usd_cnh = _as_float(snapshot.get("usd_cnh"))
    sge_gold = _as_float(snapshot.get("sge_gold"))
    theory_gold = _as_float(snapshot.get("theory_gold"))
    usd_cnh_source = snapshot.get("usd_cnh_source", "未知")

    data_status = "可用"
    confidence = "高"
    reference_price = None
    reference_name = "无可用参考价"
    main_reference = "无"
    theory_usage = "不可用"
    usd_cnh_status = "自动获取"
    divergence_pct = None
    reasons = []

    if "手动" in str(usd_cnh_source):
        confidence = "中"
        usd_cnh_status = "手动输入，置信度降低"
        reasons.append("USD/CNH 使用手动输入，汇率置信度降低。")

    if xau_usd is None:
        theory_usage = "XAU/USD 缺失，国际折算不可用"
        reasons.append("XAU/USD 缺失，国际折算价不可用。")
    elif usd_cnh is None:
        theory_usage = "USD/CNH 缺失，国际折算不可用"
        reasons.append("USD/CNH 缺失，国际折算价不可用。")
    elif theory_gold is None:
        theory_usage = "国际折算不可用"
        reasons.append("国际折算价未能生成。")

    if theory_gold is not None and sge_gold is not None:
        divergence_pct = abs(theory_gold - sge_gold) / sge_gold * 100

        if divergence_pct > block_pct:
            data_status = "冲突"
            confidence = "低"
            reference_price = sge_gold
            reference_name = (
                f"上海金 Au99.99（国际折算价与上海金偏差 {divergence_pct:.2f}%，"
                "国际折算价仅展示，不参与建议）"
            )
            main_reference = "上海金"
            theory_usage = "仅展示，不参与建议"
            reasons.append(
                f"国际折算价与上海金偏差 {divergence_pct:.2f}%，超过 {block_pct:.1f}% 高风险阈值。"
            )
        elif divergence_pct >= warn_pct:
            data_status = "降权"
            if confidence != "低":
                confidence = "中"
            reference_price = sge_gold * 0.7 + theory_gold * 0.3
            reference_name = (
                f"上海金 70% + 国际折算价 30%（偏差 {divergence_pct:.2f}%，"
                "国际折算价降权参与建议）"
            )
            main_reference = "上海金为主，加权国际折算价"
            theory_usage = "降权参与建议"
            reasons.append(
                f"国际折算价与上海金偏差 {divergence_pct:.2f}%，超过 {warn_pct:.1f}% 警戒阈值。"
            )
        else:
            data_status = "一致"
            reference_price = (sge_gold + theory_gold) / 2
            reference_name = (
                f"国际折算价 50% + 上海金 50%（偏差 {divergence_pct:.2f}%，数据一致）"
            )
            main_reference = "国际折算价 + 上海金加权"
            theory_usage = "参与建议"
            reasons.append(
                f"国际折算价与上海金偏差 {divergence_pct:.2f}%，处于可接受范围。"
            )
    elif sge_gold is not None:
        data_status = "国际缺失"
        confidence = "中" if confidence == "高" else confidence
        reference_price = sge_gold
        reference_name = "上海金 Au99.99（国际折算价不可用）"
        main_reference = "上海金"
        theory_usage = theory_usage if theory_usage != "不可用" else "国际折算不可用"
        reasons.append("上海金可用，国际折算价不可用，以上海金作为主参考。")
    elif theory_gold is not None:
        data_status = "上海金缺失"
        confidence = "中" if confidence == "高" else confidence
        reference_price = theory_gold
        reference_name = "国际金价折算人民币金价（上海金缺失）"
        main_reference = "国际折算价"
        theory_usage = "参与建议"
        reasons.append("上海金缺失，暂以国际折算价作为参考。")
    else:
        data_status = "缺失"
        confidence = "低"
        reasons.append("上海金和国际折算价均不可用。")

    return {
        "data_status": data_status,
        "data_confidence": confidence,
        "data_divergence_pct": divergence_pct,
        "reference_price": reference_price,
        "reference_name": reference_name,
        "main_reference": main_reference,
        "theory_usage": theory_usage,
        "usd_cnh_status": usd_cnh_status,
        "data_reasons": reasons,
    }


def build_snapshot(cfg: Dict[str, Any]) -> Dict[str, Any]:
    data_cfg = cfg.get("data", {})

    bank_gold_info = get_bank_gold_price(cfg)
    bank_gold = float(bank_gold_info["price"] or 0)
    bank_gold_source = bank_gold_info["source"]
    manual_xau = _as_float(data_cfg.get("xau_usd_manual")) or 0
    manual_usd_cnh = _as_float(data_cfg.get("usd_cnh_manual")) or 0

    sge_gold = get_sge_gold_price()
    if manual_usd_cnh > 0:
        usd_cnh = manual_usd_cnh
        usd_cnh_source = "手动输入"
    else:
        usd_cnh = get_usd_cnh()
        usd_cnh_source = "自动获取"

    if manual_xau > 0:
        xau_usd = manual_xau
        xau_usd_source = "手动输入"
    else:
        xau_usd = get_xau_usd()
        xau_usd_source = "自动获取"

    theory_gold = None

    if xau_usd and usd_cnh:
        theory_gold = calc_theoretical_cny_gold(xau_usd, usd_cnh)

    '''stock_emotion = get_gold_stock_emotion(cfg.get("gold_stocks", []))'''
    features = cfg.get("features", {})

    if features.get("enable_gold_stocks", True):
        stock_emotion = get_gold_stock_emotion(cfg.get("gold_stocks", []))
    else:
        stock_emotion = {
            "avg_change_pct": None,
            "top": [],
    }

    snapshot = {
        "bank_gold": bank_gold,
        "bank_gold_source": bank_gold_source,
        "sge_gold": sge_gold,
        "usd_cnh": usd_cnh,
        "usd_cnh_source": usd_cnh_source,
        "xau_usd": xau_usd,
        "xau_usd_source": xau_usd_source,
        "theory_gold": theory_gold,
        "gold_stock_avg_change_pct": stock_emotion["avg_change_pct"],
        "gold_stock_top": stock_emotion["top"],
    }

    snapshot["market_validation"] = validate_market_data(snapshot, cfg)
    snapshot.update({
        "reference_price": snapshot["market_validation"]["reference_price"],
        "reference_name": snapshot["market_validation"]["reference_name"],
        "data_status": snapshot["market_validation"]["data_status"],
        "data_confidence": snapshot["market_validation"]["data_confidence"],
        "data_divergence_pct": snapshot["market_validation"]["data_divergence_pct"],
        "main_reference": snapshot["market_validation"]["main_reference"],
        "theory_usage": snapshot["market_validation"]["theory_usage"],
        "usd_cnh_status": snapshot["market_validation"]["usd_cnh_status"],
    })

    return snapshot


def _gold_stock_top_text(items: List[Dict[str, Any]]) -> str:
    lines = []
    for item in items:
        change = _format_value(item.get("涨跌幅"), "%")
        lines.append(f"{item.get('名称', '未知')}({item.get('代码', '-')})：{change}")
    return "\n".join(lines) if lines else "暂无样本数据"


def _format_push_advice_text(snapshot: Dict[str, Any]) -> str:
    advice = snapshot.get("advice", {})
    reasons = advice.get("reasons") or []

    lines = [
        f"建议等级：{advice.get('action_label', '未知')}",
        f"操作倾向：{advice.get('action_detail', '暂无')}",
        f"置信度：{advice.get('confidence', '未知')}",
        "",
        "核心原因：",
    ]
    if reasons:
        lines.extend(f"{idx}. {reason}" for idx, reason in enumerate(reasons, start=1))
    else:
        lines.append("暂无明确原因。")
    return "\n".join(lines)


def calculate_price_levels(
    snapshot: Dict[str, Any],
    recent_snapshots: Optional[List[Dict[str, Any]]],
    price_key: str = "bank_gold",
) -> Dict[str, Any]:
    values = []

    for row in recent_snapshots or []:
        value = _as_float(row.get(price_key))
        if value is not None:
            values.append(value)

    current_value = _as_float(snapshot.get(price_key))
    if current_value is not None:
        values.append(current_value)

    if not values:
        return {
            "price_key": price_key,
            "observation_lower": None,
            "observation_upper": None,
            "observation_average": None,
            "sample_count": 0,
        }

    return {
        "price_key": price_key,
        "observation_lower": min(values),
        "observation_upper": max(values),
        "observation_average": sum(values) / len(values),
        "sample_count": len(values),
    }


def _format_price_levels(levels: Optional[Dict[str, Any]]) -> str:
    if not levels or not levels.get("sample_count"):
        return "价格区间：暂无足够历史数据"

    sample_count = int(levels.get("sample_count") or 0)
    return (
        f"近期观察下沿：{_format_value(levels.get('observation_lower'), ' 元/克')}\n"
        f"近期观察上沿：{_format_value(levels.get('observation_upper'), ' 元/克')}\n"
        f"近期均价：{_format_value(levels.get('observation_average'), ' 元/克')}\n"
        f"说明：该区间基于最近 {sample_count} 次积存金记录计算，只作为短线观察区间，不代表真正技术支撑/压力。"
    )


def enrich_snapshot_with_history(
    snapshot: Dict[str, Any],
    recent_snapshots: Optional[List[Dict[str, Any]]],
    cfg: Dict[str, Any],
) -> None:
    previous = (recent_snapshots or [])[-1] if recent_snapshots else None
    current_reference = _as_float(snapshot.get("reference_price"))
    current_bank = _as_float(snapshot.get("bank_gold"))

    if previous:
        previous_reference = _as_float(previous.get("reference_price"))
        previous_bank = _as_float(previous.get("bank_gold"))

        if current_reference is not None and previous_reference is not None:
            snapshot["reference_change"] = current_reference - previous_reference

        if current_bank is not None and previous_bank is not None:
            snapshot["bank_gold_change"] = current_bank - previous_bank

    thresholds = cfg.get("thresholds", {})
    low_line = float(thresholds.get("premium_low", 1))
    high_line = float(thresholds.get("premium_high", 7))

    premiums = []
    for row in recent_snapshots or []:
        premium = _as_float(row.get("premium"))
        if premium is not None:
            premiums.append(premium)

    current_premium = None
    if current_bank is not None and current_reference is not None:
        current_premium = current_bank - current_reference
        snapshot["premium"] = current_premium
        premiums.append(current_premium)

    low_count = 0
    for premium in reversed(premiums):
        if premium <= low_line:
            low_count += 1
        else:
            break

    expensive_count = 0
    for premium in reversed(premiums):
        if premium >= high_line:
            expensive_count += 1
        else:
            break

    snapshot["continuous_low_premium_count"] = low_count
    snapshot["continuous_expensive_count"] = expensive_count


def _premium_judgement(premium: Optional[float], cfg: Dict[str, Any]) -> str:
    thresholds = cfg.get("thresholds", {})
    premium_high = float(thresholds.get("premium_high", 7))
    premium_low = float(thresholds.get("premium_low", 1))
    premium_risk = float(thresholds.get("bank_premium_chase_risk", 5.0))

    if premium is None:
        return "信息不足，暂无法判断积存金偏离。"
    if premium >= premium_high:
        return "偏贵，已达到提醒阈值，不适合追高。"
    if premium >= premium_risk:
        return "中性偏贵，接近追高风险区。"
    if premium <= premium_low:
        return "低溢价观察区，但仍需连续确认。"
    return "中性偏贵，未达追高风险阈值。"


def build_next_actions(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    thresholds = cfg.get("thresholds", {})
    premium_high = float(thresholds.get("premium_high", 7))
    premium_risk = float(thresholds.get("bank_premium_chase_risk", 5.0))
    bank_gold = _as_float(snapshot.get("bank_gold"))
    reference_price = _as_float(snapshot.get("reference_price"))
    premium = _as_float(snapshot.get("premium"))
    price_levels = snapshot.get("price_levels") or {}
    actions = []

    if "手动" in str(snapshot.get("usd_cnh_status", "")):
        actions.append(
            f"先确认 USD/CNH 是否真实接近 {_format_value(snapshot.get('usd_cnh'), decimals=4)}"
        )

    if snapshot.get("data_status") in {"冲突", "降权", "国际缺失", "上海金缺失"}:
        actions.append("确认 XAU/USD 数据源是否为伦敦金现货，而不是其他黄金合约")

    if premium is not None:
        actions.append(
            f"当前积存金比主参考价高 {premium:.2f} 元/克，偏贵阈值为 {premium_high:.2f} 元/克"
        )

    lower = _as_float(price_levels.get("observation_lower"))
    upper = _as_float(price_levels.get("observation_upper"))
    average = _as_float(price_levels.get("observation_average"))

    if lower is not None:
        actions.append(f"如果积存金回落到 {lower:.2f} 元/克附近，可重新观察低溢价")

    if upper is not None:
        actions.append(f"如果积存金上破 {upper:.2f} 元/克，短线不追")
    elif bank_gold is not None and reference_price is not None:
        actions.append(
            f"如果积存金高于 {reference_price + premium_risk:.2f} 元/克，取消低吸观察"
        )

    if average is not None:
        actions.append(f"短线可把近期均价 {average:.2f} 元/克作为观察锚点")

    if snapshot.get("continuous_low_premium_count", 0) >= 3:
        actions.append("已连续低溢价 3 次以上，可加入重点观察，但仍等待价格稳定")

    if snapshot.get("continuous_expensive_count", 0) >= 3:
        actions.append("已连续偏贵 3 次以上，继续降低追高冲动")

    if not actions:
        actions.append("继续等待更清晰的偏离和数据一致性信号")

    return actions[:6]


def build_operation_card(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    premium = _as_float(snapshot.get("premium"))
    reference_price = _as_float(snapshot.get("reference_price"))
    status = f"{snapshot.get('data_status', '未知')}，{snapshot.get('data_confidence', '未知')}置信度"
    thresholds = cfg.get("thresholds", {})
    premium_risk = float(thresholds.get("bank_premium_chase_risk", 5.0))
    price_levels = snapshot.get("price_levels") or {}
    lower = _as_float(price_levels.get("observation_lower"))
    upper = _as_float(price_levels.get("observation_upper"))

    card_actions = []
    if premium is not None and premium > 0:
        card_actions.append("不追")
    elif premium is not None and premium <= 0:
        card_actions.append("先观察是否能连续维持低溢价")

    if lower is not None:
        card_actions.append(f"等回落到 {lower:.2f} 元/克附近再观察")

    if upper is not None:
        card_actions.append(f"若高于 {upper:.2f} 元/克，取消低吸观察")
    elif reference_price is not None:
        card_actions.append(f"若高于 {reference_price + premium_risk:.2f} 元/克，取消低吸观察")

    if snapshot.get("data_status") in {"冲突", "降权", "国际缺失", "上海金缺失"}:
        card_actions.append("先核对 XAU/USD 与 USD/CNH")

    if not card_actions:
        card_actions = build_next_actions(snapshot, cfg)[:4]

    lines = [
        "【GoldEdge 操作卡片】",
        "",
        f"状态：{status}",
        f"主参考：{snapshot.get('main_reference', '未知')} {_format_value(reference_price, ' 元/克')}",
        f"积存金：{_format_value(snapshot.get('bank_gold'), ' 元/克')}",
        f"偏离：{_format_signed_value(premium, ' 元/克')}",
        "",
        f"判断：{_premium_judgement(premium, cfg)}",
        "下一步：",
    ]
    lines.extend(f"- {action}" for action in card_actions[:4])
    return "\n".join(lines)


def build_data_snapshot_text(snapshot: Dict[str, Any]) -> str:
    return (
        f"XAU/USD：{_format_value(snapshot.get('xau_usd'))}\n"
        f"USD/CNH：{_format_value(snapshot.get('usd_cnh'), decimals=4)}\n"
        f"USD/CNH来源：{snapshot.get('usd_cnh_status', '未知')}\n"
        f"国际折算金价：{_format_value(snapshot.get('theory_gold'), ' 元/克')}\n"
        f"上海金 Au99.99：{_format_value(snapshot.get('sge_gold'), ' 元/克')}\n"
        f"手动积存金：{_format_value(snapshot.get('bank_gold'), ' 元/克')}\n"
        f"数据状态：{snapshot.get('data_status', '未知')}\n"
        f"主参考价：{_format_value(snapshot.get('reference_price'), ' 元/克')}\n"
        f"参考来源：{snapshot.get('reference_name') or '未知'}\n"
        f"{_format_price_levels(snapshot.get('price_levels'))}\n"
        f"黄金股平均涨跌幅：{_format_value(snapshot.get('gold_stock_avg_change_pct'), '%')}"
    )


def _movement_reason(
    label: str,
    current: Any,
    previous: Any,
    threshold: float,
    unit: str,
) -> Optional[str]:
    current_value = _as_float(current)
    previous_value = _as_float(previous)

    if current_value is None or previous_value is None:
        return None

    delta = current_value - previous_value
    if abs(delta) < threshold:
        return None

    return f"{label}较上次变化 {delta:+.2f}{unit}。"


def _numeric_change(current: Any, previous: Any) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    current_value = _as_float(current)
    previous_value = _as_float(previous)

    if current_value is None or previous_value is None:
        return current_value, previous_value, None, None

    delta = current_value - previous_value
    pct = None if previous_value == 0 else delta / previous_value * 100
    return current_value, previous_value, delta, pct


def _pct_movement_reason(
    label: str,
    current: Any,
    previous: Any,
    threshold_pct: float,
) -> Optional[str]:
    current_value = _as_float(current)
    previous_value = _as_float(previous)

    if current_value is None or previous_value in (None, 0):
        return None

    pct = (current_value - previous_value) / previous_value * 100
    if abs(pct) < threshold_pct:
        return None

    return f"{label}较上次变化 {pct:+.2f}%。"


def detect_severe_volatility(
    snapshot: Dict[str, Any],
    recent_snapshots: Optional[List[Dict[str, Any]]],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    if not recent_snapshots:
        return {"severe": False, "reasons": []}

    previous = recent_snapshots[-1]
    thresholds = cfg.get("thresholds", {})

    gold_move_yuan = float(thresholds.get("volatile_gold_move_yuan", 3))
    bank_gold_move_yuan = float(
        thresholds.get("volatile_bank_gold_move_yuan", 6)
    )
    xau_move_pct = float(thresholds.get("volatile_xau_usd_move_pct", 0.5))
    stock_move_pct = float(thresholds.get("volatile_gold_stock_move_pct", 2))

    bank_current, bank_previous, bank_delta, bank_pct = _numeric_change(
        snapshot.get("bank_gold"),
        previous.get("bank_gold"),
    )
    bank_reason = None
    if bank_delta is not None and abs(bank_delta) >= bank_gold_move_yuan:
        bank_reason = f"积存金较上次变化 {bank_delta:+.2f} 元/克。"

    checks = [
        ("参考价格", "reference_price", gold_move_yuan, " 元/克"),
        ("上海金 Au99.99", "sge_gold", gold_move_yuan, " 元/克"),
        ("国际折算金价", "theory_gold", gold_move_yuan, " 元/克"),
    ]

    reasons = []
    other_reasons = []
    if bank_reason:
        reasons.append(bank_reason)

    for label, key, threshold, unit in checks:
        reason = _movement_reason(
            label,
            snapshot.get(key),
            previous.get(key),
            threshold,
            unit,
        )
        if reason:
            other_reasons.append(reason)

    xau_reason = _pct_movement_reason(
        "XAU/USD",
        snapshot.get("xau_usd"),
        previous.get("xau_usd"),
        xau_move_pct,
    )
    if xau_reason:
        other_reasons.append(xau_reason)

    stock_reason = _movement_reason(
        "黄金股平均涨跌幅",
        snapshot.get("gold_stock_avg_change_pct"),
        previous.get("gold_stock_avg_change_pct"),
        stock_move_pct,
        " 个百分点",
    )
    if stock_reason:
        other_reasons.append(stock_reason)

    return {
        "severe": bool(bank_reason),
        "bank_gold_severe": bool(bank_reason),
        "bank_gold_reason": bank_reason,
        "bank_gold_current": bank_current,
        "bank_gold_previous": bank_previous,
        "bank_gold_delta": bank_delta,
        "bank_gold_pct": bank_pct,
        "other_reasons": other_reasons,
        "reasons": reasons,
    }


def _format_volatility_text(volatility: Dict[str, Any]) -> str:
    reasons = volatility.get("reasons") or []
    if not reasons:
        return "短时价格波动超过预警阈值。"
    return "\n".join(f"{idx}. {reason}" for idx, reason in enumerate(reasons, start=1))


def _format_alert_price_lines(
    snapshot: Dict[str, Any],
    reference_price: Optional[float],
    reference_name: Any,
    premium: Optional[float] = None,
) -> str:
    lines = [
        f"国际折算金价：{_format_value(snapshot.get('theory_gold'), ' 元/克')}",
        f"上海金 Au99.99：{_format_value(snapshot.get('sge_gold'), ' 元/克')}",
        f"当前积存金：{_format_value(snapshot.get('bank_gold'), ' 元/克')}",
    ]

    levels_text = _format_price_levels(snapshot.get("price_levels"))
    if levels_text:
        lines.append(levels_text)

    if reference_price is not None:
        lines.append(f"参考价格：{reference_price:.2f} 元/克")

    lines.append(f"参考来源：{reference_name}")

    if premium is not None:
        sign = "+" if premium >= 0 else ""
        lines.append(f"偏离：{sign}{premium:.2f} 元/克")

    return "\n".join(lines)


def _format_bank_gold_volatility_body(
    snapshot: Dict[str, Any],
    reference_price: Optional[float],
    reference_name: Any,
    volatility: Dict[str, Any],
) -> str:
    bank_delta = volatility.get("bank_gold_delta")
    bank_pct = volatility.get("bank_gold_pct")

    lines = [
        f"当前积存金：{_format_value(volatility.get('bank_gold_current'), ' 元/克')}",
        f"上次积存金：{_format_value(volatility.get('bank_gold_previous'), ' 元/克')}",
    ]

    if bank_delta is not None:
        lines.append(f"积存金变化：{bank_delta:+.2f} 元/克")

    if bank_pct is not None:
        lines.append(f"变化幅度：{bank_pct:+.2f}%")

    levels_text = _format_price_levels(snapshot.get("price_levels"))
    if levels_text:
        lines.extend(["", "【价格区间】", levels_text])

    lines.extend([
        "",
        "【关联行情】",
        f"国际折算金价：{_format_value(snapshot.get('theory_gold'), ' 元/克')}",
        f"上海金 Au99.99：{_format_value(snapshot.get('sge_gold'), ' 元/克')}",
    ])

    if reference_price is not None:
        lines.append(f"参考价格：{reference_price:.2f} 元/克")

    lines.append(f"参考来源：{reference_name}")

    if reference_price is not None and snapshot.get("bank_gold") is not None:
        premium = _as_float(snapshot.get("bank_gold")) - reference_price
        sign = "+" if premium >= 0 else ""
        lines.append(f"偏离：{sign}{premium:.2f} 元/克")

    other_reasons = volatility.get("other_reasons") or []
    if other_reasons:
        lines.extend(["", "【其他震荡】"])
        lines.extend(f"{idx}. {reason}" for idx, reason in enumerate(other_reasons, start=1))

    return "\n".join(lines)


def _strip_signal_title(title: Any) -> str:
    return str(title or "").strip("【】")


def _signal_brief(signal: Dict[str, Any]) -> str:
    body = str(signal.get("body") or "")
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("基础判断") or line.startswith("判断"):
            return line

    for line in body.splitlines():
        line = line.strip()
        if line:
            return line

    return "见上方行情。"


def _format_related_signal_text(signals: List[Dict[str, Any]]) -> str:
    return "\n".join(
        f"{idx}. {_strip_signal_title(signal.get('title'))}:{_signal_brief(signal)}"
        for idx, signal in enumerate(signals, start=1)
    )


def build_signals(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    thresholds = cfg.get("thresholds", {})

    premium_high = float(thresholds.get("premium_high", 5))
    premium_low = float(thresholds.get("premium_low", 1))
    stock_hot_pct = float(thresholds.get("gold_stock_hot_pct", 2.0))

    signals = []
    advice_text = _format_push_advice_text(snapshot) if snapshot.get("advice") else ""
    advice = snapshot.get("advice", {})
    action_level = advice.get("action_level", "")
    important_levels = [
        "avoid_chase",
        "data_check",
        "verify_discount",
        "very_expensive",
    ]
    advice_important = action_level in important_levels

    bank_gold = snapshot["bank_gold"]
    reference_price = snapshot["reference_price"]
    reference_name = snapshot["reference_name"]
    volatility = snapshot.get("volatility") or {}
    is_volatile = bool(volatility.get("severe"))
    is_bank_volatile = bool(volatility.get("bank_gold_severe"))

    if bank_gold > 0 and reference_price is not None:
        premium = bank_gold - reference_price

        if premium >= premium_high:
            signals.append({
                "title": "【黄金溢价提醒】",
                "body": (
                    f"{_format_alert_price_lines(snapshot, reference_price, reference_name, premium)}\n\n"
                    "基础判断：当前积存金偏贵，不建议追高。"
                ),
                "important": True,
            })
        elif premium <= premium_low:
            signals.append(
                {
                    "title": "黄金低溢价提醒",
                    "body": (
                        f"{_format_alert_price_lines(snapshot, reference_price, reference_name, premium)}\n\n"
                        "判断：积存金溢价较低，可加入观察区，但不等于立即买入。"
                    ),
                    "important": False,
                }
            )

    avg_change = snapshot["gold_stock_avg_change_pct"]
    if avg_change is not None and avg_change >= stock_hot_pct:
        top_text = _gold_stock_top_text(snapshot["gold_stock_top"])
        signals.append(
            {
                "title": "黄金股情绪过热",
                "body": (
                    f"黄金股样本平均涨幅：{avg_change:.2f}%\n\n"
                    f"样本涨幅靠前：\n{top_text}\n\n"
                    "判断：黄金股短线情绪偏热，若国际金价/上海金没有继续配合，次日可能出现分化。"
                ),
                "important": True,
            }
        )

    if is_volatile:
        volatility_text = _format_volatility_text(volatility)
        if is_bank_volatile:
            related_signals = signals
            body = _format_bank_gold_volatility_body(
                snapshot,
                reference_price,
                reference_name,
                volatility,
            )

            if related_signals:
                body = (
                    f"{body}\n\n"
                    f"【关联提醒】\n{_format_related_signal_text(related_signals)}"
                )

            signals = [{
                "title": "【积存金剧烈震荡提醒】",
                "body": body,
                "important": True,
                "force_send": True,
            }]
        elif signals:
            signals[0]["body"] = f"{signals[0]['body']}\n\n【剧烈震荡】\n{volatility_text}"
            signals[0]["important"] = True
            signals[0]["force_send"] = True
        else:
            signals.append({
                "title": "GoldEdge 剧烈震荡提醒",
                "body": (
                    f"{_format_alert_price_lines(snapshot, reference_price, reference_name)}\n\n"
                    f"【剧烈震荡】\n{volatility_text}"
                ),
                "important": True,
                "force_send": True,
            })

    if advice_text:
        if signals:
            signals[0]["body"] = f"{signals[0]['body']}\n\n【策略建议】\n{advice_text}"
            signals[0]["important"] = bool(signals[0].get("important")) or advice_important
        else:
            signals.append({
                "title": "GoldEdge 策略建议",
                "body": advice_text,
                "important": advice_important,
            })

    signals.append(
        {
            "title": "GoldEdge 数据快照",
            "body": build_data_snapshot_text(snapshot),
            "important": False,
        }
    )
    return signals


def print_advice_summary(snapshot: Dict[str, Any]) -> None:
    advice_text = snapshot.get("advice_text")
    if not advice_text:
        return

    print("========== GoldEdge 综合建议 ==========")
    print(advice_text)
    print("=======================================")


def build_detailed_advice(snapshot: dict, cfg: dict) -> str:
    """
    GoldEdge 详细建议引擎。
    只输出监控和复盘建议，不输出强制买卖指令。
    """

    thresholds = cfg.get("thresholds", {})

    data_warn = float(thresholds.get("data_divergence_warn_pct", 3.0))
    data_block = float(thresholds.get("data_divergence_block_pct", 5.0))

    discount_observe = float(thresholds.get("bank_discount_observe", -1.0))
    discount_strong = float(thresholds.get("bank_discount_strong", -3.0))
    premium_risk = float(thresholds.get("bank_premium_chase_risk", 5.0))
    premium_extreme = float(thresholds.get("bank_premium_extreme", 10.0))

    stock_hot = float(thresholds.get("stock_hot_pct", 2.0))
    stock_very_hot = float(thresholds.get("stock_very_hot_pct", 4.0))
    stock_cold = float(thresholds.get("stock_cold_pct", -2.0))

    bank_gold = snapshot.get("bank_gold")
    sge_gold = snapshot.get("sge_gold")
    xau_usd = snapshot.get("xau_usd")
    usd_cnh = snapshot.get("usd_cnh")
    theory_gold = snapshot.get("theory_gold")
    reference_price = snapshot.get("reference_price")
    reference_name = snapshot.get("reference_name", "未知参考价")
    stock_avg = snapshot.get("gold_stock_avg_change_pct")
    price_levels = snapshot.get("price_levels") or {}
    market_validation = snapshot.get("market_validation") or {}

    # 兼容你现有的最近周期变化字段，如果没有就显示未知
    ref_change = snapshot.get("reference_change")
    bank_change = snapshot.get("bank_gold_change")

    lines = []
    lines.append("========== GoldEdge 详细建议 ==========")

    # =====================
    # 一、数据状态
    # =====================
    lines.append("")
    lines.append("一、数据状态")

    data_reliable = snapshot.get("data_confidence") != "低"
    divergence_pct = snapshot.get("data_divergence_pct")

    lines.append(f"数据状态：{snapshot.get('data_status', '未知')}")
    lines.append(f"主参考价：{snapshot.get('main_reference', '未知')}")
    lines.append(f"国际折算价：{snapshot.get('theory_usage', '未知')}")
    lines.append(f"USD/CNH：{snapshot.get('usd_cnh_status', '未知')}")

    for reason in market_validation.get("data_reasons", []):
        lines.append(f"- {reason}")

    if theory_gold and sge_gold:
        divergence_pct = abs(theory_gold - sge_gold) / sge_gold * 100

        lines.append(
            f"国际折算金价：{theory_gold:.2f} 元/克"
        )
        lines.append(
            f"上海金 Au99.99：{sge_gold:.2f} 元/克"
        )
        lines.append(
            f"两者偏差：{divergence_pct:.2f}%"
        )

        if divergence_pct >= data_block:
            data_reliable = False
            lines.append(
                f"判断：偏差超过 {data_block:.1f}% 高风险阈值，当前数据源存在明显冲突。"
            )
            lines.append(
                "处理：暂不使用国际折算价作为主参考，优先使用上海金 Au99.99。"
            )
        elif divergence_pct >= data_warn:
            data_reliable = False
            lines.append(
                f"判断：偏差超过 {data_warn:.1f}% 警戒阈值，数据可信度下降。"
            )
            lines.append(
                "处理：建议同时观察国际金价、汇率和上海金，不宜只看单一价格。"
            )
        else:
            lines.append(
                "判断：国际折算价与上海金偏差处于可接受范围，数据一致性较好。"
            )
    else:
        data_reliable = False
        lines.append("判断：国际折算价或上海金数据不完整。")
        lines.append("处理：本轮建议优先降低置信度。")

    # =====================
    # 二、价格状态
    # =====================
    lines.append("")
    lines.append("二、价格状态")

    premium = None

    if bank_gold and reference_price:
        premium = bank_gold - reference_price

        lines.append(f"当前积存金：{bank_gold:.2f} 元/克")
        lines.append(f"当前参考价：{reference_price:.2f} 元/克")
        lines.append(f"参考来源：{reference_name}")
        lines.append(f"积存金相对参考价偏离：{premium:+.2f} 元/克")

        if price_levels.get("sample_count"):
            lines.append(
                f"近期观察下沿：{price_levels.get('observation_lower'):.2f} 元/克"
            )
            lines.append(
                f"近期观察上沿：{price_levels.get('observation_upper'):.2f} 元/克"
            )
            lines.append(
                f"近期均价：{price_levels.get('observation_average'):.2f} 元/克"
            )
            lines.append(
                "说明：该区间基于最近 N 次积存金记录计算，只作为短线观察区间，不代表真正技术支撑/压力。"
            )

        if premium <= discount_strong:
            lines.append("判断：积存金相对参考价出现明显低溢价/折价。")
        elif premium <= discount_observe:
            lines.append("判断：积存金相对参考价处于低溢价观察区。")
        elif premium >= premium_extreme:
            lines.append("判断：积存金相对参考价显著偏贵，追高风险较高。")
        elif premium >= premium_risk:
            lines.append("判断：积存金相对参考价偏贵，不适合盲目追高。")
        else:
            lines.append("判断：积存金与参考价偏离不大，暂未出现明显错价。")
    else:
        lines.append("当前未填写积存金价格或缺少参考价，无法判断积存金偏离。")

    # =====================
    # 三、短线变化
    # =====================
    lines.append("")
    lines.append("三、短线变化")

    if ref_change is not None:
        lines.append(f"最近周期参考价变化：{ref_change:+.2f} 元/克")
    else:
        lines.append("最近周期参考价变化：暂无历史数据")

    if bank_change is not None:
        lines.append(f"最近周期积存金变化：{bank_change:+.2f} 元/克")
    else:
        lines.append("最近周期积存金变化：暂无历史数据")

    if ref_change is not None and bank_change is not None:
        if ref_change < -5 and abs(bank_change) < abs(ref_change) * 0.3:
            lines.append(
                "判断：参考价下跌较快，但积存金跟跌较慢，说明银行端价格可能存在滞后，不宜急于判断便宜。"
            )
        elif ref_change > 5 and bank_change < ref_change * 0.3:
            lines.append(
                "判断：参考价上涨较快，但积存金跟涨较慢，可能存在短暂低溢价窗口。"
            )
        elif ref_change < -5 and bank_change < -1:
            lines.append(
                "判断：参考价和积存金同步下跌，当前更适合观察是否止跌，而不是只看低溢价。"
            )
        else:
            lines.append(
                "判断：参考价和积存金变化没有明显异常。"
            )

    # =====================
    # 四、黄金股情绪
    # =====================
    lines.append("")
    lines.append("四、黄金股情绪")

    if stock_avg is None:
        lines.append("黄金股样本平均涨跌幅：未获取")
        lines.append("判断：本轮暂不使用黄金股情绪作为辅助因子。")
    else:
        lines.append(f"黄金股样本平均涨跌幅：{stock_avg:+.2f}%")

        if stock_avg >= stock_very_hot:
            lines.append("判断：黄金股情绪明显过热，短线追高风险较大。")
        elif stock_avg >= stock_hot:
            lines.append("判断：黄金股情绪偏热，说明资金对黄金方向已有明显反应。")
        elif stock_avg <= stock_cold:
            lines.append("判断：黄金股情绪偏冷，说明市场暂未明显追捧黄金方向。")
        else:
            lines.append("判断：黄金股情绪中性，暂无明显情绪信号。")

    # =====================
    # 五、操作倾向
    # =====================
    lines.append("")
    lines.append("五、操作倾向")

    action_level = "观察为主"
    confidence = "中"

    if not data_reliable:
        action_level = "优先核对数据"
        confidence = "低"
        lines.append("建议等级：优先核对数据")
        lines.append("操作倾向：当前数据源冲突较大，不建议直接根据信号行动。")
    else:
        if premium is not None:
            if premium <= discount_strong:
                action_level = "低溢价重点观察"
                confidence = "中高"
                lines.append("建议等级：低溢价重点观察")
                lines.append("操作倾向：可以加入重点观察区，但仍应等待价格稳定或二次确认。")
            elif premium <= discount_observe:
                action_level = "低溢价观察"
                confidence = "中"
                lines.append("建议等级：低溢价观察")
                lines.append("操作倾向：可以记录为观察机会，不建议因单次信号直接重仓。")
            elif premium >= premium_extreme:
                action_level = "高溢价风险"
                confidence = "中高"
                lines.append("建议等级：高溢价风险")
                lines.append("操作倾向：当前更适合等待回落，不适合追高。")
            elif premium >= premium_risk:
                action_level = "偏贵谨慎"
                confidence = "中"
                lines.append("建议等级：偏贵谨慎")
                lines.append("操作倾向：暂不追高，等待溢价回落。")
            else:
                action_level = "中性观察"
                confidence = "中"
                lines.append("建议等级：中性观察")
                lines.append("操作倾向：当前没有明显错价，继续等待更清晰信号。")
        else:
            action_level = "信息不足"
            confidence = "低"
            lines.append("建议等级：信息不足")
            lines.append("操作倾向：缺少积存金价格或参考价，无法形成有效建议。")

    lines.append(f"置信度：{confidence}")

    # =====================
    # 六、下一步动作建议
    # =====================
    lines.append("")
    lines.append("六、下一步动作建议")

    for idx, action in enumerate(build_next_actions(snapshot, cfg), start=1):
        lines.append(f"{idx}. {action}")

    # =====================
    # 七、风险提示
    # =====================
    lines.append("")
    lines.append("七、风险提示")
    lines.append("1. 本工具只做监控、提醒和复盘，不构成买卖指令。")
    lines.append("2. 积存金价格可能存在银行端点差、延迟和交易时段差异。")
    lines.append("3. 国际折算价依赖 XAU/USD 与 USD/CNH，任何一个数据异常都会放大误差。")
    lines.append("4. 当数据源冲突时，优先降低置信度，而不是强行给出方向判断。")

    lines.append("=======================================")

    return "\n".join(lines)


def main(run_mode: str = "manual"):
    cfg = load_config()

    db_path = get_db_path(cfg)
    init_db(db_path)

    snapshot = build_snapshot(cfg)

    recent_snapshots = fetch_recent_snapshots_for_advice(
        limit=12,
        db_path=db_path,
    )

    snapshot["price_levels"] = calculate_price_levels(
        snapshot=snapshot,
        recent_snapshots=recent_snapshots,
        price_key="bank_gold",
    )
    enrich_snapshot_with_history(snapshot, recent_snapshots, cfg)

    advice = build_strategy_advice(
        snapshot=snapshot,
        recent_snapshots=recent_snapshots,
    )

    snapshot["advice"] = advice
    snapshot["advice_text"] = format_advice_text(advice)
    snapshot["volatility"] = detect_severe_volatility(
        snapshot=snapshot,
        recent_snapshots=recent_snapshots,
        cfg=cfg,
    )

    signals = build_signals(snapshot, cfg)
    snapshot["next_actions"] = build_next_actions(snapshot, cfg)
    operation_card = build_operation_card(snapshot, cfg)
    detailed_advice = build_detailed_advice(snapshot, cfg)

    # 保存每次数据快照
    save_snapshot(snapshot, db_path=db_path)

    if run_mode == "manual":
        print(operation_card)
        print()
        print(detailed_advice)
        print()
        print("[数据快照]")
        print(build_data_snapshot_text(snapshot))
        return

    cooldown = int(cfg.get("runtime", {}).get("cooldown_minutes", 60))
    volatile_cooldown = int(cfg.get("runtime", {}).get("volatile_cooldown_minutes", 10))

    push_signals = [
        {
            "title": "GoldEdge 操作卡片",
            "body": operation_card,
            "important": True,
        }
    ]
    push_signals.extend(
        signal for signal in signals
        if signal.get("important") and signal.get("title") != "GoldEdge 数据快照"
    )

    for signal in push_signals:
        title = signal["title"]
        body = signal["body"]
        important = signal.get("important", False)
        force_send = bool(signal.get("force_send"))

        active_cooldown = volatile_cooldown if force_send else cooldown
        if is_in_cooldown(title, body, active_cooldown):
            print(f"冷却中，跳过：{title}")
            save_signal(signal, sent=False, db_path=db_path)
            continue

        success = notify(cfg, title, body, important=important)

        if success:
            mark_sent(title, body)
            save_signal(signal, sent=True, db_path=db_path)
            print(f"已推送：{title}")
        else:
            save_signal(signal, sent=False, db_path=db_path)
            print(f"推送失败，未写入冷却缓存：{title}")


if __name__ == "__main__":
    main(run_mode="manual")
