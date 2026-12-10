"""시연용 스코어카드 데이터와, 같은 내용의 Rekognition DetectText 응답(좌표 포함)을 만드는 테스트 도구.
실제 Rekognition 없이 파서와 Lambda 흐름을 검증할 때 사용합니다."""

TITLE = ["YEONAM", "CC", "SCORECARD"]
ROWS = [
    ["HOLE", "1", "2", "3", "4", "5", "6", "7", "8", "9", "OUT"],
    ["PAR", "4", "4", "3", "5", "4", "4", "3", "4", "5", "36"],
    ["SCORE", "5", "4", "3", "6", "4", "5", "3", "4", "5", "39"],
    ["HOLE", "10", "11", "12", "13", "14", "15", "16", "17", "18", "IN"],
    ["PAR", "4", "3", "4", "5", "4", "4", "3", "5", "4", "36"],
    ["SCORE", "4", "4", "5", "6", "5", "4", "3", "5", "6", "42"],
    ["TOTAL", "81"],
]
EXPECTED_TOTAL = 81


def fake_detections(jitter: float = 0.002) -> list[dict]:
    """ROWS를 이미지 좌표(0~1)에 배치한 DetectText 형식 응답."""
    detections, idx = [], 0
    layout = [(TITLE, 0.06)] + [(row, 0.18 + i * 0.11) for i, row in enumerate(ROWS)]
    for line_no, (tokens, top) in enumerate(layout):
        detections.append({"DetectedText": " ".join(tokens), "Type": "LINE", "Id": line_no, "Confidence": 99.0,
                           "Geometry": {"BoundingBox": {"Width": 0.9, "Height": 0.05, "Left": 0.05, "Top": top}}})
        for col, tok in enumerate(tokens):
            idx += 1
            detections.append({
                "DetectedText": tok, "Type": "WORD", "Id": 100 + idx, "ParentId": line_no,
                "Confidence": 97.5,
                "Geometry": {"BoundingBox": {"Width": 0.06, "Height": 0.05,
                                             "Left": 0.04 + col * 0.085,
                                             "Top": top + (jitter if col % 2 else -jitter)}}})
    return detections


def make_image(path: str) -> None:
    """Pillow로 시연용 스코어카드 이미지 생성 (python tests/scorecard_fixture.py)."""
    from PIL import Image, ImageDraw, ImageFont

    w, h = 1480, 900
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 40)
        title_font = ImageFont.truetype("DejaVuSans-Bold.ttf", 52)
    except OSError:
        font = title_font = ImageFont.load_default()
    d.text((60, 40), " ".join(TITLE), fill="#1f6f43", font=title_font)
    top, row_h, col_w = 150, 95, 112
    for r, row in enumerate(ROWS):
        y = top + r * row_h
        if row[0] == "HOLE":
            d.rectangle([40, y - 10, w - 40, y + row_h - 25], fill="#e7f3ec")
        for c, tok in enumerate(row):
            x = 60 if c == 0 else 290 + (c - 1) * col_w
            d.text((x, y + 10), tok, fill="black", font=font)
        d.line([40, y + row_h - 20, w - 40, y + row_h - 20], fill="#c8d3cc", width=2)
    img.save(path)


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "docs/sample_scorecard.png"
    make_image(out)
    print("생성:", out)
