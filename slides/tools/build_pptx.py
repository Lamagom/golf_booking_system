# -*- coding: utf-8 -*-
"""Build slides.pptx (backup of index.html) from the same assets.
Usage:  python tools/build_pptx.py      (needs: pip install python-pptx pillow)
Missing images in assets/aws or assets/video become dashed placeholders.
"""
import os
from pptx import Presentation
from pptx.util import Emu, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A = lambda *p: os.path.join(ROOT, 'assets', *p)
FONT = 'Malgun Gothic'
INK, MUTED, BG = RGBColor(0x16, 0x25, 0x1F), RGBColor(0x5B, 0x6B, 0x64), RGBColor(0xF5, 0xF3, 0xEC)
GREEN, GREEN2, AMBER, WHITE = RGBColor(0x12, 0x3F, 0x30), RGBColor(0x1F, 0x6B, 0x4F), RGBColor(0xE8, 0xA3, 0x3A), RGBColor(255, 255, 255)
PX = 12700 * 0.75  # 1600x900 px canvas -> 16:9 slide (12in x 6.75in)


def px(v):
    return Emu(int(v * PX))


prs = Presentation()
prs.slide_width, prs.slide_height = px(1600), px(900)
BLANK = prs.slide_layouts[6]


def rect(s, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE):
    r = s.shapes.add_shape(shape, px(x), px(y), px(w), px(h))
    r.fill.solid(); r.fill.fore_color.rgb = fill
    if line is None:
        r.line.fill.background()
    else:
        r.line.color.rgb = line
    r.shadow.inherit = False
    return r


def text(s, x, y, w, h, runs, size=22, color=INK, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing=1.15):
    """runs: str, or list of paragraphs; a paragraph is str or list of (text, opts)."""
    tb = s.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = tb.text_frame; tf.word_wrap = True; tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    paras = [runs] if isinstance(runs, str) else runs
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align; p.line_spacing = spacing
        for t, o in ([(para, {})] if isinstance(para, str) else para):
            r = p.add_run(); r.text = t
            f = r.font; f.name = FONT; f.size = Pt(o.get('size', size) * 0.75)
            f.bold = o.get('bold', bold); f.color.rgb = o.get('color', color)
    return tb


def image(s, path, x, y, w, h, label=None, crop_top=False):
    if not os.path.exists(path):
        r = rect(s, x, y, w, h, RGBColor(0xF6, 0xF3, 0xE8), RGBColor(0xB9, 0xB2, 0x9E))
        r.line.width = Pt(2); r.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
        text(s, x + 20, y, w - 40, h, [[(label or '이미지 자리', {'bold': True, 'color': RGBColor(0x7A, 0x74, 0x62)})],
                                       [(rel, {'size': 16, 'color': RGBColor(0x7A, 0x74, 0x62)})]],
             size=21, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        return
    iw, ih = Image.open(path).size
    if crop_top:  # fill box, keep top-left
        pic = s.shapes.add_picture(path, px(x), px(y), px(w), px(h))
        box, img = w / h, iw / ih
        if img > box:
            pic.crop_right = 1 - box / img
        else:
            pic.crop_bottom = 1 - img / box
        return
    sc = min(w / iw, h / ih); dw, dh = iw * sc, ih * sc
    s.shapes.add_picture(path, px(x + (w - dw) / 2), px(y), px(dw), px(dh))


def figure(s, path, x, y, w, h, cap, label=None, crop_top=False, aws=False):
    rect(s, x, y, w, h, WHITE, RGBColor(0xF0, 0xC9, 0x8A) if aws else RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.03
    image(s, path, x + 10, y + 10, w - 20, h - 54, label, crop_top)
    text(s, x + 14, y + h - 38, w - 28, 30, cap, size=18, color=MUTED)


def new(title=None, notes=None, bg=BG):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid(); s.background.fill.fore_color.rgb = bg
    if title:
        rect(s, 80, 40, 56, 6, AMBER, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
        text(s, 80, 58, 1440, 70, title, size=48, color=GREEN, bold=True)
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def bullets(s, x, y, w, h, items, size=24):
    text(s, x, y, w, h, [[('●  ', {'color': AMBER, 'size': size - 8}), (t, {})] for t in items], size=size, spacing=1.5)


# 1 cover
s = new(bg=GREEN, notes='한 줄 소개: 직원이 실제로 쓰는 골프장 운영시스템과 고객 예약 웹을 AWS 18개 서비스로 빠르고 정확하고 끊기지 않게 만들었습니다. (15초)')
for i in range(8):
    rect(s, 992, i * 120, 608, 60, RGBColor(0x17, 0x4D, 0x3A))
    rect(s, 992, i * 120 + 60, 608, 60, RGBColor(0x1A, 0x57, 0x41))
rect(s, 1290, 420, 230, 230, RGBColor(0x2A, 0x8A, 0x63), shape=MSO_SHAPE.OVAL)
rect(s, 1370, 200, 6, 340, BG)
tri = rect(s, 1376, 200, 90, 60, AMBER, shape=MSO_SHAPE.ISOSCELES_TRIANGLE); tri.rotation = 90
text(s, 100, 150, 880, 40, '클라우드 컴퓨팅 · 기말 개인 프로젝트', size=24, color=AMBER, bold=True)
text(s, 100, 200, 900, 100, '연암 CC 골프장 운영시스템', size=60, color=BG, bold=True)
text(s, 100, 310, 880, 50, [[('직원 운영 화면 + 고객 예약 웹을 ', {}), ('AWS 18개 서비스', {'bold': True}), ('로 연결했습니다', {})]], size=30, color=BG)
rect(s, 100, 420, 6, 84, AMBER)
text(s, 128, 420, 840, 90, ['조회는 캐시로 빠르게 · 예약은 잠금과 큐로 정확하게', '부가 작업은 이벤트로 느슨하게 · 서버는 AZ 2개로 끊기지 않게'], size=23, color=RGBColor(0xD8, 0xE4, 0xDE), spacing=1.5)
text(s, 100, 760, 800, 40, '이름 · 학번  |  2026. 12. 18', size=24, color=RGBColor(0xB8, 0xC9, 0xC1))

# 2 problem
s = new('골프장 운영의 어려움 3가지', '티 오픈 순간 몰림, 팀 단위 정산, 직원 업무 화면. 직원용 운영시스템이 메인이고 고객 예약 웹은 보조입니다. (30초)')
pains = [('티 오픈 순간 몰림', '인기 시간대가 열리면 수십 명이 같은 티를 누름 → 중복 예약 위험'),
         ('팀 단위 복잡한 정산', '4인 1팀, 회원 구분별 그린피, 카트비 1/N, 그늘집 주문, 대표·분할 결제'),
         ('직원 업무 흐름', '예약 → 도착·락커 → 캐디·카트 → 주문 → 퇴장 정산 → 일 마감을 한 화면에서')]
for i, (t, d) in enumerate(pains):
    y = 160 + i * 140
    c = rect(s, 80, y, 52, 52, GREEN, shape=MSO_SHAPE.OVAL)
    text(s, 80, y, 52, 52, str(i + 1), size=26, color=WHITE, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 154, y, 450, 44, t, size=30, bold=True)
    text(s, 154, y + 48, 450, 70, d, size=21, color=MUTED, spacing=1.35)
g = rect(s, 80, 590, 540, 90, RGBColor(0xFF, 0xF4, 0xDD), AMBER, MSO_SHAPE.ROUNDED_RECTANGLE); g.line.width = Pt(1.5)
text(s, 100, 590, 510, 90, [[('목표: 동시 예약에도 ', {}), ('중복 0건', {'bold': True}), (', 서버 1대가 죽어도 ', {}), ('업무 계속', {'bold': True})]], size=24, anchor=MSO_ANCHOR.MIDDLE)
figure(s, A('img', '02-tee-sheet.png'), 660, 150, 860, 330, '예약현황판: 4개 코스 동시 출발, 7분 간격', crop_top=True)
figure(s, A('img', '03-team-detail.png'), 660, 500, 860, 330, '팀 상세: 락커·캐디·카트 배정, 개인별 정산', crop_top=True)

# 3 architecture
s = new('아키텍처 한눈에', '왼쪽에서 오른쪽으로 한 번 훑기. "지금부터 요청 하나가 이 그림을 어떻게 지나가는지 실제로 보여 드리겠습니다." (45초)')
rect(s, 80, 150, 1440, 640, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-simple.png'), 90, 160, 1420, 620)
text(s, 80, 805, 1440, 60, '사용자 → CloudFront → ALB → EC2 2대(AZ 2개) → RDS · Redis · DynamoDB, 오른쪽 서버리스(SQS · Lambda · SNS · S3 · Rekognition · EventBridge)', size=20, color=MUTED)

# 4 pipelines
s = new('요청이 지나가는 4개의 길', '시연에서 볼 네 줄입니다. 클라우드 흐름 창도 이 네 줄로 나뉘어 있습니다. (20초)')
pipes = [('① 조회 캐시', RGBColor(0x2F, 0x7F, 0xB5), 'EC2 → Redis (MISS면 RDS)', '조회가 예약보다 훨씬 많음 → 캐시 HIT로 DB를 안 읽음'),
         ('② 예약 정확성 + 비동기 확정', RGBColor(0xC2, 0x41, 0x0C), 'DynamoDB → RDS → SQS → λ 확정 → SNS → λ 알림', '조건부 쓰기로 1명만 선점, 큐로 몰림 흡수, 3번 실패 시 DLQ 격리'),
         ('③ 스코어카드 OCR', RGBColor(0x7C, 0x3A, 0xED), 'S3 직접 업로드 → λ OCR → Rekognition → RDS', '파일은 서버를 거치지 않음, 사진 한 장으로 18홀 점수 기록'),
         ('④ 배치 · 관제', RGBColor(0x0F, 0x76, 0x6E), 'EventBridge → λ 배치  /  CloudWatch 경보 → SNS', '티 오픈·리마인드·노쇼 자동화, DLQ·5xx·지연 감지')]
for i, (t, c, f, d) in enumerate(pipes):
    x, y = 80 + (i % 2) * 732, 160 + (i // 2) * 310
    rect(s, x, y, 708, 286, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
    rect(s, x, y, 708, 8, c)
    text(s, x + 26, y + 30, 660, 44, t, size=30, bold=True, color=c)
    text(s, x + 26, y + 96, 660, 70, f, size=22, bold=True, color=c)
    text(s, x + 26, y + 180, 660, 80, d, size=21, color=MUTED, spacing=1.4)
text(s, 80, 800, 1440, 40, '바탕: Elastic Beanstalk = ALB + Auto Scaling 2~4대(AZ 2개) + 롤링 배포. 서버는 상태를 갖지 않음', size=21, color=MUTED)

# 5 demo video
s = new('시연: 앱이 움직일 때 클라우드에서 일어나는 일', '영상 재생 후 바로 터미널로 전환해 load_test.py 라이브 실행. 왼쪽 앱/터미널, 오른쪽 클라우드 흐름 창.')
vid = A('video', 'demo.mp4')
if os.path.exists(vid):
    poster = A('video', 'poster.png')
    s.shapes.add_movie(vid, px(80), px(150), px(1040), px(690), poster_frame_image=poster if os.path.exists(poster) else None, mime_type='video/mp4')
else:
    rect(s, 80, 150, 1040, 690, RGBColor(0x16, 0x26, 0x1F), shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.02
    text(s, 80, 150, 1040, 690, [[('시연 영상 자리 (약 1분)', {'bold': True, 'size': 34})], [('assets/video/demo.mp4 를 넣고 tools/build_pptx.py 다시 실행', {'size': 20})]],
         color=RGBColor(0xCF, 0xE0, 0xD8), align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, spacing=1.6)
scenes = ['① 조회 두 번: Redis MISS → HIT', '② 10명 동시 예약: 1건 성공 · 9건 거절', '③ 스코어카드 → S3 → Rekognition 81타', '④ 일부러 실패 → 3회 재시도 → DLQ',
          '⑤ EventBridge 배치', '⑥ EC2 1대 종료 → 업무 계속', '⑦ CloudWatch 경보 → SNS']
for i, t in enumerate(scenes):
    y = 150 + i * 80
    rect(s, 1150, y, 370, 68, WHITE, RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE)
    text(s, 1166, y, 340, 68, t, size=19, anchor=MSO_ANCHOR.MIDDLE)
rect(s, 1150, 710, 370, 130, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
text(s, 1170, 710, 330, 130, ['이어서 라이브:', 'python load_test.py'], size=22, color=WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE)

# 6 evidence
s = new('동시 예약 10건 → 1건만 성공, 1초 안에 확정', 'API는 큐에 넣고 202로 바로 응답, 그다음은 Lambda가 처리. 오른쪽이 실제 AWS 콘솔 화면입니다.')
figure(s, A('img', '09-cloud-flow-booking.png'), 80, 150, 700, 690, '클라우드 흐름 창: DynamoDB 1 성공 · 9 거절 → SQS → λ → SNS → λ', crop_top=True)
figure(s, A('aws', 'live-tail.png'), 820, 150, 700, 335, '증거 ① Lambda 실제 로그', '실제 AWS 캡처: CloudWatch Live Tail (outcome: ok)', aws=True)
figure(s, A('aws', 'eb-health.png'), 820, 505, 700, 335, '증거 ② 두 AZ의 서버가 나눠 받음', '실제 AWS 캡처: Elastic Beanstalk 인스턴스 2대', aws=True)

# 7 DLQ / events
s = new('실패는 격리하고, 파일과 일정은 이벤트로', 'Lambda가 실패해도 메시지는 유실되지 않음. 티는 5분 뒤 배치가 반환. 서버 1대를 꺼도 ALB가 빼고 Auto Scaling이 새로 띄움.')
figure(s, A('img', '10-cloud-flow-dlq-batch.png'), 80, 150, 700, 690, '3번 실패 → DLQ로 격리(빨강), EventBridge → λ batch_worker', crop_top=True)
figure(s, A('aws', 's3-object.png'), 820, 150, 700, 335, '스코어카드가 S3에 직접 올라감', '실제 AWS 캡처: S3 scorecards/ 새 객체', aws=True)
figure(s, A('aws', 'asg-activity.png'), 820, 505, 700, 335, 'EC2 1대 종료 → 자동 교체', '실제 AWS 캡처: Auto Scaling 활동 (새 인스턴스 시작)', aws=True)

# 8 services
s = new('AWS 서비스 18종, 각자 맡은 이유', '시연에서 본 순서대로 "왜 이 서비스인가" 한 줄씩. RDS는 원장, DynamoDB는 몇 분만 사는 선점 정보로 역할을 나눴습니다. (25초)')
groups = [('화면 · API', [('S3', '화면 파일·스코어카드, 전부 비공개'), ('CloudFront', 'HTTPS 단일 주소, /api/*는 ALB로'), ('Elastic Beanstalk', 'ALB·ASG·롤링 배포 한 번에'),
                       ('EC2', '상시 요청·DB 커넥션 풀'), ('ALB', '헬스 체크로 죽은 서버 제외'), ('Auto Scaling', '2~4대, 죽은 서버 교체')]),
          ('데이터 · 보안', [('VPC', 'AZ 2개, 프라이빗 서브넷 격리'), ('RDS MySQL', '예약·정산 원장 (조인·트랜잭션)'), ('DynamoDB', '조건부 쓰기 선점, TTL 만료'),
                         ('Secrets Manager', 'DB 접속 정보'), ('Parameter Store', '서버 공용 로그인 서명 키'), ('IAM', 'LabRole로 권한, 키 없음')]),
          ('비동기 · AI · 운영', [('SQS + DLQ', '몰림 흡수, 3회 실패 격리'), ('Lambda ×4', '확정·OCR·배치·알림, 유휴 비용 0'), ('SNS', '문자·운영 알람 발행'),
                              ('Rekognition', '학습 없이 OCR'), ('EventBridge', '서울 시간 cron'), ('CloudWatch', '로그·대시보드·경보')])]
for i, (g, items) in enumerate(groups):
    x = 80 + i * 490
    rect(s, x, 150, 464, 690, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
    text(s, x + 24, 168, 420, 40, g, size=26, bold=True, color=GREEN2)
    for j, (n, d) in enumerate(items):
        text(s, x + 24, 230 + j * 100, 420, 90, [[(n, {'bold': True, 'size': 22, 'color': INK})], [(d, {})]], size=19, color=MUTED, spacing=1.3)

# 9 verification
s = new('검증 결과와 비용', '테스트 숫자와 비용만 짚고 넘어가기. (15초)')
for i, (b, t) in enumerate([('58/58', '자동 API 테스트 통과'), ('13/13', '서버 2대 + ALB 무중단 시험'), ('0건', '동시 예약 10건 중 중복'), ('≈ $0.10', '켜 둔 동안 시간당 비용')]):
    x = 80 + i * 365
    rect(s, x, 170, 343, 220, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.08
    text(s, x + 28, 200, 300, 100, b, size=68, bold=True, color=AMBER)
    text(s, x + 28, 310, 300, 60, t, size=22, color=WHITE)
bullets(s, 80, 450, 1440, 300, ['모의 AWS 통합 시험: SQS → Lambda 확정, 3회 실패 → DLQ, SNS → 알림, 클라우드 흐름 기록 12종 확인',
                                '서버리스는 시연 규모에서 거의 0원, 쉬는 동안 서버 0대·RDS 중지 → 준비부터 발표까지 약 $5 이내',
                                'NAT 게이트웨이·ElastiCache 대신 EC2 한 대가 NAT + Redis 겸함 (설정만 바꾸면 교체)'], size=26)

# 10 summary
s = new('정리와 다음 단계', '핵심 문장으로 마무리. (20초)')
rect(s, 80, 150, 700, 690, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.04
text(s, 124, 150, 640, 690, [[('조회는 ', {}), ('캐시', {'color': AMBER}), ('로 빠르게', {})], [('예약은 ', {}), ('잠금과 큐', {'color': AMBER}), ('로 정확하게', {})],
                            [('부가 작업은 ', {}), ('이벤트', {'color': AMBER}), ('로 느슨하게', {})], [('서버는 ', {}), ('AZ 2개', {'color': AMBER}), ('로 끊기지 않게', {})]],
     size=38, color=WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE, spacing=1.8)
text(s, 820, 160, 700, 40, '한계', size=26, bold=True, color=GREEN2)
bullets(s, 820, 210, 700, 200, ['Learner Lab 제약으로 RDS 단일 AZ', 'NAT·Redis를 EC2 한 대가 겸함 (비용 절충)', '실제 문자·카드 단말기 미연동'], size=24)
text(s, 820, 450, 700, 40, '다음 단계', size=26, bold=True, color=GREEN2)
bullets(s, 820, 500, 700, 300, ['Cognito 고객 로그인', '카드 단말기(VAN), 문자·알림톡 대행사를 notify_worker에 연결', 'RDS Multi-AZ · NAT 게이트웨이 · ElastiCache 전환 (코드 변경 없음)'], size=24)

# 11 Q&A
s = new('질문 받겠습니다', '상세 아키텍처를 띄워 두고 Q&A. 예상 질문은 다음 부록 슬라이드.')
rect(s, 80, 150, 1440, 700, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-detail.png'), 90, 160, 1420, 680)

# appendix A
AP = RGBColor(0xEF, 0xED, 0xE5)
s = new('부록 · 예상 질문', bg=AP)
qa = [('RDS와 DynamoDB를 왜 같이?', 'RDS는 조인·집계가 필요한 원장, DynamoDB는 몇 분만 사는 선점 정보. 경합은 DynamoDB가 먼저 거르고 RDS는 조건부 업데이트로 2차 검증'),
      ('왜 바로 저장 안 하고 SQS·Lambda로?', '몰림 흡수(API는 202 즉시 응답), 실패해도 유실 없음(3회 재시도 → DLQ), 처리량을 API와 따로 조절'),
      ('Lambda가 실패하면 티가 계속 잠기나?', 'DynamoDB 항목은 TTL, RDS LOCKED는 5분 뒤 배치가 반환. 워커는 같은 메시지가 두 번 와도 안전(멱등)'),
      ('서버 1대가 죽으면?', 'ALB가 헬스 체크로 빼고 Auto Scaling이 새로 띄움. 서버가 상태가 없어 어느 서버든 같은 결과'),
      ('RDS가 한 AZ인데?', 'Learner Lab이 Multi-AZ를 막음. DB 서브넷 그룹은 이미 AZ 2개라 실제 계정에선 설정 하나로 대기 DB 생성'),
      ('보안은?', 'RDS·Lambda 프라이빗, 앱 서버는 ALB에서만, 비밀번호는 Secrets Manager, S3 전부 비공개(OAC·서명 URL), 직원 권한 3단계')]
for i, (q, a) in enumerate(qa):
    x, y = 80 + (i % 2) * 735, 150 + (i // 2) * 225
    rect(s, x, y, 705, 205, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
    text(s, x + 22, y + 18, 660, 175, [[(q, {'bold': True, 'size': 23, 'color': INK})], [(a, {})]], size=20, color=MUTED, spacing=1.4)

# appendix B, C
for title, items in [('부록 · 직원 운영시스템과 고객 예약 화면',
                      [(A('img', '04-pos.png'), '태블릿 POS (락커 번호)', None), (A('img', '05-daily-close.png'), '일 정산 · 마감', None),
                       (A('img', '06-customer-booking.png'), '고객 예약 (캐시 HIT, 확정 5단계)', None), (A('img', '07-system-notifications.png'), '시스템(AWS) 탭 · 알림 기록', None)]),
                     ('부록 · 실제 AWS 콘솔 증거',
                      [(A('aws', 'dynamodb-lock.png'), 'DynamoDB 선점 잠금', '실제 AWS 캡처: DynamoDB 잠금 항목'), (A('aws', 'sqs-dlq.png'), 'SQS DLQ', '실제 AWS 캡처: SQS DLQ 메시지 1'),
                       (A('aws', 'cloudwatch-dashboard.png'), 'CloudWatch 대시보드', '실제 AWS 캡처: CloudWatch 대시보드'), (A('aws', 'cloudwatch-alarm.png'), 'CloudWatch 경보 → SNS', '실제 AWS 캡처: CloudWatch 경보 ALARM')])]:
    s = new(title, bg=AP)
    for i, (p, cap, lab) in enumerate(items):
        figure(s, p, 80 + (i % 2) * 730, 150 + (i // 2) * 350, 710, 330, cap, lab, crop_top=lab is None, aws=lab is not None)

# smooth fade transition on every slide
from lxml import etree
from pptx.oxml.ns import qn
for sl in prs.slides:
    tr = etree.SubElement(sl._element, qn('p:transition')); tr.set('spd', 'slow')
    etree.SubElement(tr, qn('p:fade'))
    clr = sl._element.find(qn('p:clrMapOvr'))
    if clr is not None:
        clr.addnext(tr)

out = os.path.join(ROOT, 'slides.pptx')
prs.save(out)
print('saved', out, len(prs.slides), 'slides')
