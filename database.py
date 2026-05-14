import json
import sqlite3
from datetime import datetime, date, time
from pathlib import Path
from typing import Dict, Any, Optional, List


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = str(BASE_DIR / "data" / "goldedge.db")


def get_db_path(cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or {}
    configured = (cfg.get("database") or {}).get("path")

    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = BASE_DIR / path
        return str(path)

    return DEFAULT_DB_PATH


def _connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,

            bank_gold REAL,
            bank_gold_source TEXT,

            sge_gold REAL,
            usd_cnh REAL,
            xau_usd REAL,
            theory_gold REAL,

            reference_price REAL,
            reference_name TEXT,
            premium REAL,

            gold_stock_avg_change_pct REAL,
            data_divergence_pct REAL,

            raw_json TEXT
        )
        """
    )

    cur.execute("PRAGMA table_info(snapshots)")
    snapshot_columns = {row[1] for row in cur.fetchall()}
    if "data_divergence_pct" not in snapshot_columns:
        cur.execute("ALTER TABLE snapshots ADD COLUMN data_divergence_pct REAL")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,

            title TEXT,
            body TEXT,
            important INTEGER,
            sent INTEGER,

            raw_json TEXT
        )
        """
    )

    conn.commit()
    conn.close()


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _calc_premium(snapshot: Dict[str, Any]) -> Optional[float]:
    bank_gold = _as_float(snapshot.get("bank_gold"))
    reference_price = _as_float(snapshot.get("reference_price"))

    if bank_gold is None or reference_price is None:
        return None

    return bank_gold - reference_price


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def save_snapshot(snapshot: Dict[str, Any], db_path: str = DEFAULT_DB_PATH) -> int:
    init_db(db_path)

    premium = snapshot.get("premium")
    if premium is None:
        premium = _calc_premium(snapshot)

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        INSERT INTO snapshots (
            created_at,
            bank_gold,
            bank_gold_source,
            sge_gold,
            usd_cnh,
            xau_usd,
            theory_gold,
            reference_price,
            reference_name,
            premium,
            gold_stock_avg_change_pct,
            data_divergence_pct,
            raw_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            _now_text(),
            _as_float(snapshot.get("bank_gold")),
            snapshot.get("bank_gold_source"),
            _as_float(snapshot.get("sge_gold")),
            _as_float(snapshot.get("usd_cnh")),
            _as_float(snapshot.get("xau_usd")),
            _as_float(snapshot.get("theory_gold")),
            _as_float(snapshot.get("reference_price")),
            snapshot.get("reference_name"),
            _as_float(premium),
            _as_float(snapshot.get("gold_stock_avg_change_pct")),
            _as_float(snapshot.get("data_divergence_pct")),
            json.dumps(snapshot, ensure_ascii=False),
        ),
    )

    row_id = int(cur.lastrowid)
    conn.commit()
    conn.close()

    return row_id


def save_signal(
    signal: Dict[str, Any],
    sent: bool,
    db_path: str = DEFAULT_DB_PATH,
) -> int:
    init_db(db_path)

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        INSERT INTO signals (
            created_at,
            title,
            body,
            important,
            sent,
            raw_json
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            _now_text(),
            signal.get("title"),
            signal.get("body"),
            1 if signal.get("important") else 0,
            1 if sent else 0,
            json.dumps(signal, ensure_ascii=False),
        ),
    )

    row_id = int(cur.lastrowid)
    conn.commit()
    conn.close()

    return row_id


def fetch_recent_snapshots(
    limit: int = 200,
    db_path: str = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    init_db(db_path)

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT *
        FROM snapshots
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    )

    rows = [dict(row) for row in cur.fetchall()]
    conn.close()

    return rows


def fetch_recent_snapshots_for_advice(
    limit: int = 12,
    db_path: str = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    rows = fetch_recent_snapshots(limit=limit, db_path=db_path)
    rows.reverse()
    return rows


def _today_bounds() -> tuple[str, str]:
    today = date.today()
    start = datetime.combine(today, time.min).strftime("%Y-%m-%d %H:%M:%S")
    end = datetime.combine(today, time.max).strftime("%Y-%m-%d %H:%M:%S")
    return start, end


def fetch_today_snapshots(db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    init_db(db_path)
    start, end = _today_bounds()

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT *
        FROM snapshots
        WHERE created_at BETWEEN ? AND ?
        ORDER BY id ASC
        """,
        (start, end),
    )

    rows = [dict(row) for row in cur.fetchall()]
    conn.close()

    return rows


def fetch_today_signals(db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    init_db(db_path)
    start, end = _today_bounds()

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT *
        FROM signals
        WHERE created_at BETWEEN ? AND ?
        ORDER BY id ASC
        """,
        (start, end),
    )

    rows = [dict(row) for row in cur.fetchall()]
    conn.close()

    return rows


def fetch_latest_snapshot(db_path: str = DEFAULT_DB_PATH) -> Optional[Dict[str, Any]]:
    init_db(db_path)

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT *
        FROM snapshots
        ORDER BY id DESC
        LIMIT 1
        """
    )

    row = cur.fetchone()
    conn.close()

    if row is None:
        return None

    return dict(row)


def fetch_recent_signals(
    limit: int = 50,
    db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    init_db(db_path)

    conn = _connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT *
        FROM signals
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    )

    rows = [dict(row) for row in cur.fetchall()]
    conn.close()

    return rows


def parse_snapshot_raw(snapshot_row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    从 snapshots.raw_json 中解析完整 snapshot。
    这里面会包含 gold_stock_top、bank_gold_source 等扩展字段。
    """
    if not snapshot_row:
        return {}

    raw = snapshot_row.get("raw_json")

    if not raw:
        return {}

    try:
        return json.loads(raw)
    except Exception:
        return {}


def extract_gold_stock_top(snapshot_row: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    从 raw_json 里提取黄金股样本。
    """
    raw = parse_snapshot_raw(snapshot_row)

    top = raw.get("gold_stock_top", [])

    if isinstance(top, list):
        return top

    return []


def classify_gold_stock_emotion(avg_change_pct) -> Dict[str, str]:
    """
    根据黄金股平均涨幅判断情绪。
    当前逻辑和你现有的 gold_stock_avg_change_pct 兼容。
    """
    if avg_change_pct is None:
        return {
            "level": "未获取",
            "description": "黄金股数据暂未获取，可能是未启用或接口不可用。",
        }

    try:
        value = float(avg_change_pct)
    except Exception:
        return {
            "level": "异常",
            "description": "黄金股涨跌幅数据格式异常。",
        }

    if value >= 3:
        return {
            "level": "明显过热",
            "description": "黄金股平均涨幅较高，短线情绪明显偏热，注意次日分化或回落。",
        }

    if value >= 2:
        return {
            "level": "偏热",
            "description": "黄金股整体强于正常波动，市场情绪偏热。",
        }

    if value >= 0.5:
        return {
            "level": "温和偏强",
            "description": "黄金股整体小幅走强，情绪温和。",
        }

    if value <= -2:
        return {
            "level": "偏冷",
            "description": "黄金股整体走弱，短线资金情绪偏冷。",
        }

    return {
        "level": "中性",
        "description": "黄金股整体波动不大，暂无明显情绪信号。",
    }
