"""OCR 어댑터: 더미 파서 / Amazon Rekognition DetectText.

Rekognition 결과(단어 단위 좌표)를 행으로 묶은 뒤 행 머리글로 의미를 판별합니다.
  HOLE 1 2 … 9 OUT      → 홀 번호 행 (무시)
  PAR 4 4 3 … 36        → 파 행
  SCORE 5 4 3 … 39      → 스코어 행 (9개 + 소계 또는 18개)
  OUT/IN/전반/후반 …     → 스코어 행
  TOTAL 81 / 합계 81     → 총타수
DetectText는 이미지당 최대 100단어를 인식하므로 시연용 카드(docs/sample_scorecard.png)는 약 70단어로 구성했습니다.
"""
import hashlib
import re
import struct
from statistics import mean
from typing import Any, Optional

from .base import OCRAdapter

DEFAULT_PARS = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 3, 4, 5, 4, 4, 3, 5, 4]  # 파 72
SCORE_LABELS = ("SCORE", "스코어", "타수", "OUT", "IN", "전반", "후반", "FRONT", "BACK", "GROSS")
TOTAL_LABELS = ("TOTAL", "TOT", "합계", "총타수", "총타", "SUM")
PAR_LABELS = ("PAR", "파")
HOLE_LABELS = ("HOLE", "홀", "NO")


def image_info(data: bytes) -> dict[str, Any]:
    info: dict[str, Any] = {"format": "unknown", "width": None, "height": None}
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        info["format"] = "png"
        info["width"], info["height"] = struct.unpack(">II", data[16:24])
    elif data[:3] == b"\xff\xd8\xff":
        info["format"] = "jpeg"
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                info["height"], info["width"] = struct.unpack(">HH", data[i + 5:i + 9])
                break
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seg_len
    return info


def _to_int(token: str) -> Optional[int]:
    token = token.strip().strip(".,:;|()[]").replace("O", "0").replace("o", "0")
    return int(token) if re.fullmatch(r"\d{1,3}", token) else None


def _group_rows(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    items = []
    for w in words:
        bb = w["Geometry"]["BoundingBox"]
        items.append({"text": w["DetectedText"], "y": bb["Top"] + bb["Height"] / 2, "x": bb["Left"],
                      "h": bb["Height"], "conf": w.get("Confidence", 0.0)})
    items.sort(key=lambda i: i["y"])
    rows: list[list[dict[str, Any]]] = []
    for it in items:
        if rows:
            row_y = mean(r["y"] for r in rows[-1])
            if abs(it["y"] - row_y) <= max(0.6 * it["h"], 0.012):
                rows[-1].append(it)
                continue
        rows.append([it])
    return [sorted(r, key=lambda i: i["x"]) for r in rows]


def parse_detections(detections: list[dict[str, Any]]) -> dict[str, Any]:
    """Rekognition TextDetections → 스코어 결과."""
    words = [d for d in detections if d.get("Type") == "WORD"]
    lines = [d["DetectedText"] for d in detections if d.get("Type") == "LINE"]
    holes: list[int] = []
    pars: list[int] = []
    total: Optional[int] = None
    used_conf: list[float] = []

    for row in _group_rows(words):
        texts = []
        for i in row:  # 'SCORE5'처럼 붙어서 인식된 경우 분리
            texts.extend(t for t in re.split(r"(?<=[A-Za-z가-힣:])(?=\d)", i["text"]) if t)
        label = next((t.upper().strip(":") for t in texts if _to_int(t) is None), "")
        nums = [n for n in (_to_int(t) for t in texts) if n is not None]
        if not nums:
            continue
        if any(label.startswith(h) for h in HOLE_LABELS) or nums[:9] in (list(range(1, 10)), list(range(10, 19))):
            continue
        if any(label.startswith(p) for p in PAR_LABELS):
            pars.extend(n for n in nums if 3 <= n <= 6)  # 소계(36 등)는 제외
            continue
        if any(label.startswith(t) for t in TOTAL_LABELS):
            total = nums[-1]
            used_conf += [i["conf"] for i in row]
            continue
        is_score = any(label.startswith(s) for s in SCORE_LABELS) or (not label and 9 <= len(nums) <= 19)
        if not is_score or len(holes) >= 18:
            continue
        values = [n for n in nums if 1 <= n <= 15]
        if len(values) >= 18:
            holes.extend(values[:18])
        elif len(values) >= 9:
            holes.extend(values[:9])  # 10번째 값은 OUT/IN 소계
        used_conf += [i["conf"] for i in row]

    holes = holes[:18]
    par_list = pars[:len(holes)] if len(pars) >= len(holes) and holes else DEFAULT_PARS[:len(holes)]
    hole_rows = [{"hole": i + 1, "par": par_list[i] if i < len(par_list) else None, "score": s}
                 for i, s in enumerate(holes)]
    hole_sum = sum(holes) if holes else None

    if len(holes) == 18:
        status = "PARSED"
    elif holes or total:
        status = "PARSED_PARTIAL"
    else:
        status = "FAILED"
    total_score = hole_sum if len(holes) in (9, 18) else total
    par_total = sum(par_list) if holes else None
    notes = []
    if total is not None and hole_sum is not None and total != hole_sum and len(holes) == 18:
        notes.append(f"카드의 합계({total})와 홀 합계({hole_sum})가 다릅니다. 홀 합계를 사용합니다.")
    return {
        "status": status,
        "holes": hole_rows,
        "par_total": par_total,
        "total_score": total_score,
        "total_on_card": total,
        "over_par": (total_score - par_total) if total_score is not None and par_total else None,
        "confidence": round(mean(used_conf) / 100, 3) if used_conf else 0.0,
        "lines": lines[:30],
        "note": " ".join(notes),
    }


class DummyOCRAdapter(OCRAdapter):
    """로컬 더미: 파일 해시로 결정적 스코어 생성 (같은 파일 → 같은 결과)."""
    engine_name = "dummy-local"

    def parse_scorecard(self, data: bytes, filename: str) -> dict[str, Any]:
        digest = hashlib.sha256(data).digest()
        holes = []
        for idx, par in enumerate(DEFAULT_PARS):
            delta = (digest[idx] % 5) - 1
            holes.append({"hole": idx + 1, "par": par, "score": max(1, par + delta)})
        total = sum(h["score"] for h in holes)
        return {"engine": self.engine_name, "status": "PARSED_DUMMY", "image": image_info(data), "holes": holes,
                "par_total": 72, "total_score": total, "total_on_card": None, "over_par": total - 72,
                "confidence": 0.0, "lines": [],
                "note": "로컬 더미 결과입니다. AWS에서는 Amazon Rekognition DetectText 결과를 사용합니다."}


class RekognitionOCRAdapter(OCRAdapter):
    engine_name = "amazon-rekognition"

    def __init__(self, region: str):
        import boto3

        self.client = boto3.client("rekognition", region_name=region)

    def parse_scorecard(self, data: bytes, filename: str) -> dict[str, Any]:
        res = self.client.detect_text(Image={"Bytes": data},
                                      Filters={"WordFilter": {"MinConfidence": 60}})
        result = parse_detections(res.get("TextDetections", []))
        result["engine"] = self.engine_name
        result["image"] = image_info(data)
        result["word_count"] = sum(1 for d in res.get("TextDetections", []) if d.get("Type") == "WORD")
        return result
