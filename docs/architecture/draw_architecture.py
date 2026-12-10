"""연암 CC 예약·운영 시스템 AWS 아키텍처 다이어그램 (AWS 공식 아이콘, 좌표 직접 배치).

아이콘은 diagrams 패키지에 들어 있는 AWS 공식 아이콘 PNG를 그대로 씁니다.
    pip install diagrams playwright && python -m playwright install chromium
    python docs/architecture/draw_architecture.py
결과: docs/architecture/golf-aws-architecture.svg / .png (상세판 1920x1230)
      docs/architecture/golf-aws-architecture-simple.svg / .png (간략판 1600x900, 발표 첫 장용)
"""
import base64
import html
import os
from pathlib import Path

import diagrams

ICONS = Path(diagrams.__file__).resolve().parent.parent / "resources" / "aws"
OUT = Path(__file__).resolve().parent / "golf-aws-architecture"
W, H = 1920, 1230
FONT = "'NanumGothic','Noto Sans KR','Malgun Gothic',sans-serif"
S = 64  # 아이콘 크기

parts: list[str] = []


def esc(t):
    return html.escape(t, quote=True)


def icon(cx, cy, path, label, sub="", size=S, faded=False):
    data = base64.b64encode((ICONS / path).read_bytes()).decode()
    op = ' opacity="0.35"' if faded else ""
    parts.append(f'<image href="data:image/png;base64,{data}" x="{cx - size / 2}" y="{cy - size / 2}" '
                 f'width="{size}" height="{size}"{op}/>')
    y = cy + size / 2 + 17
    parts.append(f'<text x="{cx}" y="{y}" class="lb"{op}>{esc(label)}</text>')
    for i, line in enumerate(sub.split("\n") if sub else []):
        parts.append(f'<text x="{cx}" y="{y + 16 * (i + 1)}" class="sub"{op}>{esc(line)}</text>')


def group(x, y, w, h, title, color, fill, dash=False, icon_path=None, title_color=None):
    d = ' stroke-dasharray="8 5"' if dash else ""
    parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{color}" '
                 f'stroke-width="2"{d}/>')
    tx = x + 10
    if icon_path:
        data = base64.b64encode((ICONS / icon_path).read_bytes()).decode()
        parts.append(f'<image href="data:image/png;base64,{data}" x="{x}" y="{y}" width="26" height="26"/>')
        tx = x + 32
    parts.append(f'<text x="{tx}" y="{y + 18}" class="gt" fill="{title_color or color}">{esc(title)}</text>')


COLORS = {"web": "#232F3E", "async": "#E7157B", "data": "#147EBA", "ocr": "#7AA116", "ops": "#7D8998",
          "batch": "#ED7100"}


def arrow(points, kind, badge=None, label=None, at=None, dashed=False, label_dx=0, label_dy=-8):
    c = COLORS[kind]
    pts = " ".join(f"{x},{y}" for x, y in points)
    d = ' stroke-dasharray="6 4"' if dashed else ""
    parts.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="2.4" '
                 f'stroke-linejoin="round" marker-end="url(#m-{kind})"{d}/>')
    if at is None:  # 첫 구간 중앙
        (x1, y1), (x2, y2) = points[0], points[1]
        at = ((x1 + x2) / 2, (y1 + y2) / 2)
    bx, by = at
    if badge:
        parts.append(f'<circle cx="{bx}" cy="{by}" r="12" fill="{c}"/>'
                     f'<text x="{bx}" y="{by + 5}" class="badge">{esc(badge)}</text>')
    if label:
        tx = bx + (16 if badge else 0) + label_dx
        anchor = "start" if badge or label_dx else "middle"
        ty = by + 5 + (label_dy + 8 if not badge else 0)
        tw = sum(13.2 if ord(ch) > 127 else 7.6 for ch in label)
        rx = tx - 3 if anchor == "start" else tx - tw / 2 - 3
        parts.append(f'<rect x="{rx}" y="{ty - 14}" width="{tw + 6}" height="19" rx="3" fill="#FFFFFF" '
                     f'fill-opacity="0.92"/>')
        parts.append(f'<text x="{tx}" y="{ty}" class="el" text-anchor="{anchor}" fill="{c}">{esc(label)}</text>')


def detailed():
    """상세판: 서브넷·흐름 번호·범례까지 (보고서·질의응답용)."""
    # ------------------------------------------------------------------ 영역
    parts.append(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
    parts.append(f'<text x="40" y="46" class="title">연암 CC 골프장 예약·운영 시스템 — AWS 아키텍처</text>')
    parts.append(f'<text x="{W - 40}" y="46" class="note" text-anchor="end">'
                 'AWS Academy Learner Lab · us-east-1 · 서비스 18종</text>')

    group(170, 70, 1720, 1040, "AWS Cloud · 리전 us-east-1", "#232F3E", "#FFFFFF"
    )
    group(390, 100, 950, 960, "VPC 10.0.0.0/16", "#8C4FFF", "#FCFAFF")
    group(600, 150, 720, 300, "가용 영역 A · us-east-1a", "#147EBA", "#FFFFFF", dash=True)
    group(600, 480, 720, 300, "가용 영역 B · us-east-1b", "#147EBA", "#FFFFFF", dash=True)
    group(620, 185, 400, 250, "퍼블릭 서브넷 A", "#7AA116", "#F2F8E8")
    group(1040, 185, 265, 250, "프라이빗 서브넷 A", "#147EBA", "#E9F3FA")
    group(620, 515, 400, 250, "퍼블릭 서브넷 B", "#7AA116", "#F2F8E8")
    group(1040, 515, 265, 250, "프라이빗 서브넷 B", "#147EBA", "#E9F3FA")
    group(620, 830, 700, 200, "Lambda 워커 · VPC 연결 (프라이빗 서브넷 A/B)", "#ED7100", "#FFF8F0")
    group(1380, 100, 260, 1010 - 100 + 0, "서버리스 · 비동기 · AI", "#E7157B", "#FFF5FA")
    group(1660, 100, 210, 1010, "배포 · 보안 · 운영", "#7D8998", "#F7F8FA")

    # Auto Scaling 그룹 (두 AZ에 걸침) = Elastic Beanstalk 환경
    parts.append('<rect x="650" y="225" width="150" height="520" rx="6" fill="none" stroke="#ED7100" '
                 'stroke-width="2.4" stroke-dasharray="9 5"/>')
    icon(725, 465, "compute/ec2-auto-scaling.png", "", size=40)
    parts.append('<text x="725" y="712" class="sub" style="fill:#ED7100;font-weight:700">Auto Scaling 2~4대</text>')
    parts.append('<text x="725" y="728" class="sub" style="fill:#ED7100">(Elastic Beanstalk 환경)</text>')

    # ------------------------------------------------------------------ 노드
    icon(85, 330, "general/users.png", "사용자", "고객 예약 웹\n직원 운영시스템·POS")
    icon(280, 330, "network/cloudfront.png", "CloudFront", "HTTPS · 단일 주소")
    icon(280, 560, "storage/simple-storage-service-s3.png", "S3 정적 웹", "화면 파일 (OAC)")
    icon(280, 930, "integration/eventbridge.png", "EventBridge", "Scheduler (매일)")
    icon(390, 330, "network/internet-gateway.png", "", size=48)
    parts.append('<text x="390" y="378" class="sub">Internet Gateway</text>')
    icon(510, 465, "network/elb-application-load-balancer.png", "ALB", "헬스 체크\n/api/health")

    icon(725, 300, "compute/ec2.png", "API 서버 #1", "FastAPI (EC2)")
    icon(725, 630, "compute/ec2.png", "API 서버 #2", "FastAPI (EC2)")
    icon(910, 300, "compute/ec2.png", "golf-ops EC2", "NAT 인스턴스 + Redis")
    icon(1240, 300, "database/rds-mysql-instance.png", "RDS MySQL", "예약·전표·정산")
    icon(1110, 590, "network/endpoint.png", "게이트웨이", "엔드포인트\n(S3·DynamoDB)", size=52)
    parts.append('<text x="1110" y="720" class="sub" style="fill:#5A6B7F">DB 서브넷 그룹 (2AZ)</text>')
    parts.append('<text x="1110" y="736" class="sub" style="fill:#5A6B7F">Multi-AZ는 Lab 미지원</text>')

    icon(700, 935, "compute/lambda.png", "batch_worker", "티 오픈·노쇼")
    icon(880, 935, "compute/lambda.png", "score_ocr_worker", "스코어카드 인식")
    icon(1060, 935, "compute/lambda.png", "notify_worker", "문자·알람 기록")
    icon(1240, 935, "compute/lambda.png", "booking_worker", "예약 확정")

    icon(1510, 175, "database/dynamodb.png", "DynamoDB", "티타임 선점 잠금\n조건부 쓰기 + TTL")
    icon(1510, 465, "integration/simple-queue-service-sqs.png", "SQS 예약 큐", "+ DLQ (3회 실패)")
    icon(1510, 640, "storage/simple-storage-service-s3.png", "S3 스코어카드", "Presigned 업로드")
    icon(1510, 790, "ml/rekognition.png", "Rekognition", "DetectText")
    icon(1510, 960, "integration/simple-notification-service-sns.png", "SNS", "문자·알람 발행")

    icon(1765, 175, "compute/elastic-beanstalk.png", "Elastic Beanstalk", "ALB·ASG·EC2 생성\n롤링 배포")
    icon(1765, 365, "security/secrets-manager.png", "Secrets Manager", "DB 접속 정보")
    icon(1765, 535, "management/systems-manager-parameter-store.png", "Parameter Store", "로그인 서명 키 공유")
    icon(1765, 705, "security/identity-and-access-management-iam-role.png", "IAM", "LabRole\nLabInstanceProfile")
    icon(1765, 960, "management/cloudwatch.png", "CloudWatch", "대시보드·알람·로그")

    # ------------------------------------------------------------------ 흐름
    arrow([(122, 330), (244, 330)], "web", "1", at=(183, 300))
    arrow([(280, 405), (280, 524)], "web", label="화면", at=(305, 465))
    arrow([(316, 330), (362, 330)], "web")
    arrow([(414, 330), (470, 330), (500, 430)], "web", "2", "/api/*", at=(442, 300))
    arrow([(545, 450), (690, 310)], "web")
    arrow([(545, 480), (690, 620)], "web", label="AZ 분산", at=(560, 650))

    # 예약: 선점 → 큐 → 워커 → 확정 → 메일
    arrow([(760, 225), (760, 128), (1510, 128), (1510, 141)], "async", "3", "선점 (조건부 쓰기)", at=(1000, 128))
    arrow([(800, 465), (1474, 465)], "async", "4", "확정 요청", at=(1120, 465))
    arrow([(1478, 492), (1360, 525), (1360, 905), (1276, 925)], "async", "5", "트리거", at=(1360, 600))
    arrow([(1240, 900), (1240, 372)], "data", "6", "CONFIRMED", at=(1240, 408))
    arrow([(1276, 950), (1474, 960)], "async", "7", "확정 문자", at=(1370, 955))
    arrow([(1474, 984), (1420, 1018), (1085, 1018), (1072, 1004)], "async", "8", "전달 기록 (메일 없음)", at=(1230, 1018))

    # 데이터 접근
    arrow([(800, 255), (1160, 255), (1205, 280)], "data", label="MySQL 3306", at=(990, 248))
    arrow([(800, 320), (876, 320)], "data", label="캐시", at=(840, 312))
    arrow([(910, 865), (910, 375)], "ops", label="NAT (외부 API)", at=(915, 805), dashed=True, label_dx=6)

    # 스코어카드 OCR
    arrow([(85, 425), (85, 1075), (1600, 1075), (1600, 640), (1546, 640)], "ocr", "A", "사진 업로드 (Presigned URL)",
          at=(560, 1075))
    arrow([(1476, 655), (905, 903)], "ocr", "B", "ObjectCreated", at=(1290, 735))
    arrow([(900, 903), (1474, 795)], "ocr", "C", "텍스트 인식", at=(1150, 855))

    # 배치
    arrow([(316, 930), (664, 930)], "batch", "D", "매일 스케줄", at=(470, 930))

    # 운영
    arrow([(1730, 960), (1546, 960)], "ops", label="알람", at=(1640, 950), dashed=True)

    # ------------------------------------------------------------------ 범례
    legend = [
        ("web", "1·2", "웹: CloudFront 한 주소에서 화면은 S3, /api/*는 ALB → 두 AZ의 API 서버로 분산"),
        ("async", "3~8", "예약: DynamoDB 선점 → RDS LOCKED → SQS → Lambda 확정 → SNS → 알림 Lambda (메일 없음, 실패 3회는 DLQ)"),
        ("ocr", "A~C", "스코어카드: 브라우저가 S3에 직접 업로드 → Lambda → Rekognition → RDS 저장"),
        ("batch", "D", "배치: EventBridge가 매일 티 오픈·리마인드·노쇼 처리 Lambda 실행"),
        ("data", "", "API 서버 2대는 같은 RDS·Redis·DynamoDB를 쓰므로 어느 서버가 받아도 결과 동일"),
        ("ops", "", "장애 조치: 서버 1대 종료 → ALB가 남은 AZ로 → Auto Scaling이 새 서버로 2대 복구"),
    ]
    for i, (kind, badge, text) in enumerate(legend):
        x = 60 + (i % 2) * 920
        y = 1140 + (i // 2) * 30
        parts.append(f'<rect x="{x}" y="{y - 12}" width="26" height="6" fill="{COLORS[kind]}"/>')
        parts.append(f'<text x="{x + 36}" y="{y - 3}" class="lg"><tspan font-weight="700" fill="{COLORS[kind]}">'
                     f'{esc(badge)}</tspan> {esc(text)}</text>')

markers = "".join(
    f'<marker id="m-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
    f'<path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>' for k, c in COLORS.items())
style = f"""<style>
text {{ font-family: {FONT}; }}
.title {{ font-size: 28px; font-weight: 700; fill: #232F3E; }}
.note {{ font-size: 15px; fill: #5A6B7F; }}
.gt {{ font-size: 15px; font-weight: 700; }}
.lb {{ font-size: 14px; font-weight: 700; fill: #232F3E; text-anchor: middle; }}
.sub {{ font-size: 12.5px; fill: #445566; text-anchor: middle; }}
.el {{ font-size: 13px; font-weight: 700; }}
.badge {{ font-size: 13px; font-weight: 700; fill: #FFFFFF; text-anchor: middle; }}
.lg {{ font-size: 15px; fill: #232F3E; }}
</style>"""


def render(out, w, h):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
           f'<defs>{markers}</defs>{style}{"".join(parts)}</svg>')
    out.with_suffix(".svg").write_text(svg, encoding="utf-8")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("saved:", out.with_suffix(".svg"), "(PNG는 playwright 설치 후 생성)")
        return
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1.5)
        page.set_content(f"<html><body style='margin:0'>{svg}</body></html>")
        page.screenshot(path=str(out.with_suffix(".png")), clip={"x": 0, "y": 0, "width": w, "height": h})
        browser.close()
    print("saved:", out.with_suffix(".svg"), out.with_suffix(".png"))


def simple():
    """간략판: 참고 예시처럼 큰 덩어리만 (발표 첫 장용). 서비스는 18종 모두 표시."""
    sw, sh = 1600, 900
    parts.append(f'<rect width="{sw}" height="{sh}" fill="#FFFFFF"/>')
    parts.append('<text x="40" y="46" class="title">연암 CC 골프장 예약·운영 시스템 — AWS 아키텍처</text>')

    group(170, 70, 1415, 790, "AWS Cloud · us-east-1", "#232F3E", "#FFFFFF")
    group(400, 100, 700, 740, "VPC", "#8C4FFF", "#FCFAFF")
    group(540, 140, 540, 320, "가용 영역 A", "#147EBA", "#FFFFFF", dash=True)
    group(540, 490, 540, 320, "가용 영역 B", "#147EBA", "#FFFFFF", dash=True)
    group(560, 175, 290, 265, "퍼블릭 서브넷", "#7AA116", "#F2F8E8")
    group(870, 175, 190, 265, "프라이빗 서브넷", "#147EBA", "#E9F3FA")
    group(560, 525, 290, 265, "퍼블릭 서브넷", "#7AA116", "#F2F8E8")
    group(870, 525, 190, 265, "프라이빗 서브넷", "#147EBA", "#E9F3FA")
    group(1130, 100, 440, 430, "서버리스 · 비동기 · AI", "#E7157B", "#FFF5FA")
    group(1130, 550, 440, 290, "배포 · 보안 · 운영", "#7D8998", "#F7F8FA")

    parts.append('<rect x="590" y="225" width="100" height="510" rx="6" fill="none" stroke="#ED7100" '
                 'stroke-width="2.4" stroke-dasharray="9 5"/>')
    icon(640, 475, "compute/ec2-auto-scaling.png", "", size=34)
    parts.append('<text x="640" y="725" class="lb" style="fill:#ED7100">Auto Scaling</text>')

    icon(85, 330, "general/users.png", "사용자")
    icon(280, 330, "network/cloudfront.png", "CloudFront")
    icon(280, 560, "storage/simple-storage-service-s3.png", "S3 (웹)")
    icon(400, 330, "network/internet-gateway.png", "", size=44)
    icon(470, 485, "network/elb-application-load-balancer.png", "ALB", size=60)
    icon(640, 300, "compute/ec2.png", "EC2")
    icon(775, 300, "compute/ec2.png", "EC2", "NAT · Redis")
    icon(640, 650, "compute/ec2.png", "EC2")
    icon(965, 300, "database/rds-mysql-instance.png", "RDS")
    icon(965, 650, "compute/lambda.png", "Lambda ×4")

    for (cx, cy, path, label) in [
        (1205, 200, "database/dynamodb.png", "DynamoDB"),
        (1350, 200, "integration/simple-queue-service-sqs.png", "SQS"),
        (1495, 200, "integration/simple-notification-service-sns.png", "SNS"),
        (1205, 390, "storage/simple-storage-service-s3.png", "S3 (스코어카드)"),
        (1350, 390, "ml/rekognition.png", "Rekognition"),
        (1495, 390, "integration/eventbridge.png", "EventBridge"),
    ]:
        icon(cx, cy, path, label)
    for (cx, cy, path, label) in [
        (1205, 630, "compute/elastic-beanstalk.png", "Elastic Beanstalk"),
        (1350, 630, "security/secrets-manager.png", "Secrets Manager"),
        (1495, 630, "management/systems-manager-parameter-store.png", "Parameter Store"),
        (1278, 765, "security/identity-and-access-management-iam-role.png", "IAM"),
        (1422, 765, "management/cloudwatch.png", "CloudWatch"),
    ]:
        icon(cx, cy, path, label, size=52)

    arrow([(122, 330), (244, 330)], "web")
    arrow([(280, 385), (280, 524)], "web")
    arrow([(316, 330), (376, 330)], "web")
    arrow([(424, 330), (462, 448)], "web")
    arrow([(502, 468), (604, 318)], "web")
    arrow([(502, 502), (604, 632)], "web")
    arrow([(690, 240), (935, 240), (948, 266)], "data", label="SQL", at=(860, 240))
    arrow([(690, 475), (1126, 475)], "async", label="선점 · 확정 요청 · 업로드", at=(850, 475))
    arrow([(1150, 512), (1000, 615)], "async", label="이벤트", at=(1085, 560))
    arrow([(965, 612), (965, 362)], "data", label="확정 저장", at=(918, 605))


if __name__ == "__main__":
    detailed()
    render(OUT, W, H)
    parts.clear()
    simple()
    render(OUT.with_name("golf-aws-architecture-simple"), 1600, 900)
