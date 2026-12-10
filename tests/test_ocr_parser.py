"""Rekognition 응답 파서 단위 테스트: python tests/test_ocr_parser.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.adapters.ocr import parse_detections  # noqa: E402
from scorecard_fixture import EXPECTED_TOTAL, fake_detections  # noqa: E402


def test_full_card():
    r = parse_detections(fake_detections())
    assert r["status"] == "PARSED", r
    assert len(r["holes"]) == 18
    assert r["total_score"] == EXPECTED_TOTAL == r["total_on_card"]
    assert r["par_total"] == 72 and r["over_par"] == 9
    assert [h["score"] for h in r["holes"][:3]] == [5, 4, 3]
    assert r["confidence"] > 0.9


def test_front_nine_only():
    dets = [d for d in fake_detections() if not any(t in d["DetectedText"] for t in ("10", "IN", "42"))
            or d["Type"] == "LINE"]
    dets = [d for d in dets if d["DetectedText"] not in ("TOTAL", "81")]
    r = parse_detections([d for d in dets if d["Type"] == "WORD" and float(d["Geometry"]["BoundingBox"]["Top"]) < 0.5])
    assert r["status"] == "PARSED_PARTIAL" and len(r["holes"]) == 9 and r["total_score"] == 39, r


def test_garbage():
    r = parse_detections([{"DetectedText": "HELLO", "Type": "WORD", "Confidence": 99,
                           "Geometry": {"BoundingBox": {"Top": 0.1, "Left": 0.1, "Width": 0.1, "Height": 0.05}}}])
    assert r["status"] == "FAILED" and r["total_score"] is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("[ OK ]", name)
