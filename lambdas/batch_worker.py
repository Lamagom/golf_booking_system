"""batch_worker: 정기 티타임 오픈 / 전날 리마인드 / 자동 노쇼 / 만료 선점 반환.

트리거: EventBridge Scheduler(또는 EventBridge 규칙)의 상수 JSON 입력
  {"task": "open_tee_times", "days_ahead": 14}   매일 00:10 KST
  {"task": "remind_tomorrow"}                     매일 18:00 KST
  {"task": "auto_no_show"}                        30분마다
  {"task": "release_holds"}                       5분마다 (선택)
  {"task": "all"}                                 시연용 한 번에 실행
"""
from app import cloudtrace as trace
from app import services

from .common import SessionLocal, log_json


def handler(event, context):
    event = event or {}
    task = event.get("task") or event.get("detail", {}).get("task") or "all"
    kwargs = {}
    if task == "open_tee_times" and event.get("days_ahead"):
        kwargs["days_ahead"] = int(event["days_ahead"])
    with trace.collect(), SessionLocal() as db:
        result = services.run_batch(db, task, **kwargs)
    log_json(worker="batch_worker", task=task, result=result)
    return result
