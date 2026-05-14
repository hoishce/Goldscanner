from apscheduler.schedulers.blocking import BlockingScheduler

from main import main, load_config, notify
from database import get_db_path, init_db
from report_generator import generate_daily_report


def monitor_job():   
    print("\n========== 执行 GoldEdge 监控任务 ==========")
    main(run_mode="scheduler")


def daily_report_job():
    print("\n========== 生成 GoldEdge 每日黄金日报 ==========")

    cfg = load_config()
    db_path = get_db_path(cfg)
    init_db(db_path)

    report = generate_daily_report(db_path)

    print(report)

    notify(
        cfg=cfg,
        title="GoldEdge 每日黄金日报",
        body=report,
        important=False,
    )


def run_scheduler():
    cfg = load_config()

    interval_minutes = int(cfg.get("scheduler", {}).get("interval_minutes", 5))
    report_hour = int(cfg.get("scheduler", {}).get("daily_report_hour", 21))
    report_minute = int(cfg.get("scheduler", {}).get("daily_report_minute", 30))

    scheduler = BlockingScheduler()

    scheduler.add_job(
        monitor_job,
        "interval",
        minutes=interval_minutes,
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        daily_report_job,
        "cron",
        hour=report_hour,
        minute=report_minute,
        max_instances=1,
        coalesce=True,
    )

    print(f"GoldEdge Scanner 已启动：每 {interval_minutes} 分钟检查一次。")
    print(f"每日黄金日报时间：{report_hour:02d}:{report_minute:02d}")

    # 启动时先跑一次
    monitor_job()

    scheduler.start()


if __name__ == "__main__":
    run_scheduler()
