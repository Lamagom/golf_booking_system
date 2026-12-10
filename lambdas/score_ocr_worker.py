"""score_ocr_worker: S3 업로드 → Rekognition DetectText → RDS 점수 기록 → SNS 알림.

트리거: S3 버킷 이벤트 알림 (모든 객체 생성 이벤트, 접두사 scorecards/)
수동 테스트 이벤트: {"Records":[{"s3":{"bucket":{"name":"<버킷>"},"object":{"key":"scorecards/sample.png","size":1}}}]}
"""
from urllib.parse import unquote_plus

from app import cloudtrace as trace
from app import services

from .common import SessionLocal, log, log_json


def handler(event, context):
    results = []
    for record in event.get("Records", []):
        s3 = record.get("s3", {})
        key = unquote_plus(s3.get("object", {}).get("key", ""))
        size = s3.get("object", {}).get("size")
        if not key.startswith("scorecards/"):
            log.info("대상 아님: %s", key)
            continue
        with trace.collect(), SessionLocal() as db:
            trace.emit("score", "storage", f"객체 생성 {key.rsplit('/', 1)[-1]} → S3 이벤트 알림으로 Lambda 호출")
            result = services.process_scorecard_object(db, key, size)
        parsed = result.get("parsed") or {}
        log_json(worker="score_ocr_worker", key=key, scorecard_id=result["id"], status=result["ocr_status"],
                 total_score=result.get("total_score"), confidence=parsed.get("confidence"),
                 words=parsed.get("word_count"))
        results.append({"key": key, "id": result["id"], "status": result["ocr_status"],
                        "total_score": result.get("total_score")})
    return {"processed": len(results), "results": results}
