# -*- coding: utf-8 -*-
"""Build slides.pptx (backup of index.html) from the same assets.
Usage:  python tools/build_pptx.py      (needs: pip install python-pptx pillow)
Real-AWS frames come from assets/rec (cut from assets/video/demo.mp4). Console captures in assets/aws/ add an appendix slide when present.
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


URL = 'http://yeonam-golf-242269.us-east-1.elasticbeanstalk.com'
REC = lambda n: A('rec', n + '.png')

def keypoints(s, items):
    for i, (big, small) in enumerate(items):
        x = 80 + i * 306
        r = rect(s, x, 670, 290, 170, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE); r.adjustments[0] = 0.08
        text(s, x + 22, 688, 250, 70, big, size=46, bold=True, color=AMBER)
        text(s, x + 22, 768, 250, 60, small, size=19, color=WHITE, spacing=1.2)


# 1 cover
s = new(bg=GREEN, notes='''[0:00 ~ 0:15 · 15초]
안녕하세요. 클라우드 컴퓨팅 기말 프로젝트로 "연암 CC 골프장 운영시스템"을 만든 ○○○입니다.
한 줄로 말씀드리면, 골프장 직원이 실제로 쓰는 운영 화면과 고객 예약 웹을 AWS 18개 서비스로 연결해서
조회는 빠르게, 예약은 정확하게, 서버가 죽어도 끊기지 않게 만들었습니다.

[다음 →]''')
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
text(s, 100, 760, 800, 40, '공동영 · 22460002  |  2026. 12. 18', size=24, color=RGBColor(0xB8, 0xC9, 0xC1))

# 2 problem
s = new('골프장 운영의 어려움 3가지', '''[0:15 ~ 0:45 · 30초]
골프장 운영에서 어려운 점이 세 가지 있습니다.
첫째, 인기 시간대 티가 열리는 순간 수십 명이 같은 티를 동시에 누릅니다. 잘못하면 한 자리에 두 팀이 잡힙니다.
둘째, 정산이 팀 단위라 복잡합니다. 4명이 한 팀이고, 회원 구분마다 그린피가 다르고, 카트비는 나눠 내고, 그늘집 주문도 붙습니다.
셋째, 직원은 예약부터 도착, 락커, 캐디·카트 배정, 퇴장 정산, 일 마감까지 한 화면에서 처리해야 합니다.
[오른쪽 그림 가리키며] 그래서 이렇게 직원용 운영 화면을 메인으로 만들었고, 고객 예약 웹은 보조입니다.
목표는 두 가지입니다. 동시에 눌러도 중복 예약 0건, 서버 1대가 죽어도 업무는 계속.

[다음 →]''')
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
s = new('아키텍처 한눈에', '''[0:45 ~ 1:25 · 40초]
전체 구조입니다. 왼쪽에서 오른쪽으로 보시면 됩니다.
사용자 요청은 로드밸런서(ALB)를 거쳐 서로 다른 가용 영역 2곳의 EC2 서버로 나뉘어 들어갑니다. 서버는 Elastic Beanstalk이 관리합니다.
서버 뒤에는 데이터가 세 군데 있습니다. 예약·정산 원장은 RDS MySQL, 자주 보는 조회 결과는 Redis 캐시, 같은 티를 먼저 잡는 잠금은 DynamoDB입니다.
오른쪽은 서버리스입니다. SQS 큐, Lambda 4개, SNS 알림, S3, Rekognition 글자 인식, EventBridge 스케줄러가 이벤트가 올 때만 움직입니다.
(참고: 그림의 CloudFront는 설계에 포함했지만, Learner Lab 권한으로는 만들 수 없어서 오늘 시연은 Beanstalk 주소로 바로 접속합니다.)
"지금부터 요청 하나가 이 그림을 어떻게 지나가는지 실제 AWS에서 보여 드리겠습니다."

[다음 →]''')
rect(s, 80, 150, 1440, 640, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-simple.png'), 90, 160, 1420, 620)
text(s, 80, 805, 1440, 60, '사용자 → ALB → EC2 2대(AZ 2개) → RDS · Redis · DynamoDB, 오른쪽은 서버리스  ·  CloudFront는 설계(Lab 권한 제한)', size=20, color=MUTED)

# 4 pipelines
s = new('요청이 지나가는 4개의 길', '''[1:25 ~ 1:50 · 25초]
시연에서 보실 길은 네 개입니다.
① 조회는 Redis 캐시를 먼저 보고, 없을 때만 RDS를 읽습니다.
② 예약은 DynamoDB가 1명만 통과시키고, SQS 큐에 넣은 뒤 Lambda가 확정하고 SNS로 문자를 보냅니다.
③ 스코어카드 사진은 브라우저가 S3에 직접 올리고, Lambda와 Rekognition이 점수를 읽습니다.
④ 매일 하는 일은 EventBridge가 Lambda를 부르고, 이상이 생기면 CloudWatch 경보가 SNS로 알립니다.
잠시 뒤 보실 "클라우드 흐름 창"도 이 네 줄로 나뉘어 있습니다.

[다음 →]''')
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

# 5 LIVE
s = new('LIVE · 앱이 움직일 때 클라우드에서 일어나는 일', f'''[1:50 ~ 7:20 · 라이브 약 5분 30초]
"지금부터 실제 AWS에서 보여 드리겠습니다." → Alt + Tab 으로 미리 열어 둔 브라우저로 전환.

■ 발표 전 준비 (10분 전)
- 브라우저 주소: {URL}/present/  (주소창에 http:// 까지 직접 입력)
- 키보드 숫자 5 → "LIVE · 실제 AWS" 장 → [흐름 기록 비우기] 클릭. 시연 계정 로그인은 자동.
- 버튼을 누른 뒤 화살표 키가 안 먹으면 슬라이드 빈 곳을 한 번 클릭.

■ 브라우저에서 순서대로 (→ 키로 다음 장)
① [티타임 조회 2번] (40초)
  "첫 조회는 RDS까지 갔고, 두 번째는 Redis에서 바로 나왔습니다. DB를 읽지 않으니 더 빠릅니다."
② [10명 동시 예약] (90초, 핵심)
  "10건 중 DynamoDB가 1건만 통과시켰고 9건은 거절했습니다. 중복 0건입니다.
   API는 SQS에 넣고 바로 답했고, 그다음은 서버가 아니라 Lambda가 확정하고 SNS로 문자를 보냈습니다."
  → 오른쪽 흐름 창에서 '처리한 곳'이 EC2 → Lambda로 바뀌는 줄을 손으로 가리키기.
③ [샘플 스코어카드 업로드] (60초)
  "파일은 우리 서버를 거치지 않았습니다. 브라우저가 S3에 직접 올렸고, S3가 Lambda를 깨워 Rekognition이 18홀 점수를 읽었습니다."
④ [장애 주입 예약 1건] (20초) → 결과는 1분 뒤라 바로 ⑤로
  "확정이 일부러 실패하게 해 봤습니다. 메시지는 사라지지 않고 SQS가 20초 간격으로 다시 줍니다."
⑤ [배치 실행] (40초)
  "서버에 cron을 두지 않았습니다. EventBridge가 정해진 시간에 Lambda를 부르고, 리마인드 문자는 SNS로 나갑니다."
  → ← 키로 ④로 돌아가 빨간 DLQ 줄 확인: "세 번 실패하면 DLQ로 격리되고 CloudWatch 경보가 울립니다."
→ Alt + Tab 으로 PowerPoint 복귀, 다음 장(→).

■ 라이브가 안 될 때 (주소가 안 열림, 버튼 오류)
- 당황하지 말고 "실제 AWS에서 녹화해 둔 영상으로 보여 드리겠습니다" → 이 장의 영상 클릭(재생).
- 영상은 4분 24초(음성 포함). 장면 위치(대략): ① 0:00 · ② 0:20 · ③ 0:42 · ④ 1:06 · ⑤ 1:42 · ⑥ 서버 종료 1:54 · ⑦ 경보 3:50.
- 시간이 부족하면 2:00 쯤에서 멈추고 다음 장으로. ⑥ 서버 장애·⑦ 경보는 다음 장 녹화 화면으로 설명.''')
vid = A('video', 'demo.mp4')
poster = A('video', 'poster.png')
if os.path.exists(vid):
    s.shapes.add_movie(vid, px(80), px(150), px(1040), px(585), poster_frame_image=poster if os.path.exists(poster) else None, mime_type='video/mp4')
else:
    rect(s, 80, 150, 1040, 585, RGBColor(0x16, 0x26, 0x1F), shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.02
    text(s, 80, 150, 1040, 585, '시연 영상 자리 (assets/video/demo.mp4)', size=30, color=RGBColor(0xCF, 0xE0, 0xD8), align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
text(s, 80, 752, 1040, 80, [[('백업 영상', {'bold': True, 'color': INK}), ('  실제 AWS(us-east-1) 녹화 · 4분 24초 · 음성 포함', {})],
                           [('라이브가 안 되면 영상을 클릭해 재생', {})]], size=20, color=MUTED, spacing=1.4)
gb = rect(s, 1150, 150, 370, 150, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE); gb.adjustments[0] = 0.08
text(s, 1172, 162, 330, 130, [[('실제 AWS 앱으로 전환', {'bold': True, 'size': 22, 'color': AMBER})],
                             [('yeonam-golf-242269.us-east-1', {})], [('.elasticbeanstalk.com/present/', {})]], size=16, color=WHITE, spacing=1.35, anchor=MSO_ANCHOR.MIDDLE)
scenes = [('①', '조회 2번: Redis MISS → HIT', True), ('②', '10명 동시 예약: 1 성공 · 9 거절', True), ('③', '스코어카드 → S3 → Rekognition', True),
          ('④', '일부러 실패 → 재시도 3번 → DLQ', True), ('⑤', 'EventBridge 배치 실행', True), ('⑥', 'EC2 1대 종료 → 업무 계속', False), ('⑦', 'CloudWatch 경보 → SNS', False)]
for i, (n, t, live) in enumerate(scenes):
    y = 315 + i * 62
    rect(s, 1150, y, 370, 54, WHITE if live else RGBColor(0xEC, 0xE8, 0xDC), RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE)
    text(s, 1166, y, 350, 54, [[(n + ' ', {'bold': True, 'color': GREEN2}), (t, {}), ('' if live else '  (녹화)', {'size': 15, 'color': MUTED})]], size=18, anchor=MSO_ANCHOR.MIDDLE)

# 6 evidence: booking (real AWS recording)
s = new('동시 예약 10건 → 1건만 성공, 중복 0건', '''[7:20 ~ 7:40 · 20초, 라이브에서 본 것 다시 짚기]
방금 본 동시 예약 결과를 실제 AWS 녹화 화면으로 다시 정리하면 이렇습니다.
[왼쪽] 10명이 같은 티를 눌렀고, 두 가용 영역(us-east-1a, 1b)의 서버가 나눠 받았지만 DynamoDB가 1건만 통과시켰습니다. 중복 예약 0건.
[오른쪽 위] 그다음은 Lambda booking_worker가 LOCKED를 CONFIRMED로 바꾸고, SNS로 문자를 발행하고, notify_worker가 받아 기록했습니다.
[오른쪽 아래] 두 서버가 실제로 나눠 받은 기록입니다.
(질문 대비: 확정까지 보통 0.5초, Lambda가 오래 쉬었다 처음 깨어날 때는 몇 초 걸립니다. 그동안 API는 이미 202로 응답해서 사용자는 기다리지 않습니다.)

[다음 →]''')
figure(s, REC('rec-booking'), 80, 150, 900, 500, '실제 AWS 녹화: 왼쪽 앱 결과 · 오른쪽 클라우드 흐름 창', aws=True)
keypoints(s, [('1 / 10', '같은 티 10건 중 성공'), ('0건', '중복 예약'), ('202', 'API 즉시 응답 → Lambda 확정')])
figure(s, REC('rec-booking-flow'), 1010, 150, 510, 335, '증거 ① λ 확정 → SNS → λ 알림', aws=True)
figure(s, REC('rec-booking-table'), 1010, 505, 510, 335, '증거 ② 두 AZ 서버(1a·1b)가 나눠 받음', crop_top=True, aws=True)

# 7 DLQ / events / failover
s = new('실패는 격리하고, 파일과 일정은 이벤트로', '''[7:40 ~ 8:10 · 30초]
[왼쪽] 일부러 실패시킨 예약은 세 번 재시도 후 DLQ로 격리됐습니다(빨간 줄). 메시지는 유실되지 않고, 잡혀 있던 티는 5분 뒤 배치가 풀어 줍니다.
[오른쪽 위] 스코어카드 사진은 S3에 직접 올라갔고, Rekognition이 18홀 점수 총 81타를 읽었습니다.
[오른쪽 아래] 서버 장애 시험입니다. 전체 구성(ALB + 서버 2대)에서 EC2 1대를 강제로 종료했더니, ALB가 그 서버를 빼고 남은 1대가 처리했고,
Auto Scaling이 다른 가용 영역(us-east-1b)에 새 서버를 띄워 다시 2대로 나눠 받았습니다. 맨 아래 줄의 새 서버 ID가 그 증거입니다.

[다음 →]''')
figure(s, REC('rec-dlq'), 80, 150, 900, 500, '실제 AWS 녹화: 3번 실패 → SQS DLQ 격리(빨간 줄), EventBridge → λ batch_worker', aws=True)
keypoints(s, [('3회', '재시도 후 DLQ 격리'), ('0건', '유실된 메시지'), ('81타', 'Rekognition 18홀 인식')])
figure(s, REC('rec-ocr-result'), 1010, 150, 510, 335, 'S3 직접 업로드 → λ → Rekognition', crop_top=True, aws=True)
figure(s, REC('rec-asg-alb'), 1010, 505, 510, 335, 'EC2 종료 → 새 서버(1b) 자동 합류', aws=True)

# 8 services
s = new('AWS 서비스 18종, 각자 맡은 이유', '''[8:10 ~ 8:50 · 40초]
사용한 서비스 18개를 역할별로 묶었습니다. 다 읽지 말고 대표만 짚기.
화면·API: Elastic Beanstalk이 ALB, Auto Scaling, EC2를 한 번에 관리합니다. ALB는 죽은 서버를 빼고, Auto Scaling은 새로 띄웁니다.
데이터·보안: RDS는 조인과 트랜잭션이 필요한 예약·정산 원장, DynamoDB는 몇 분만 사는 선점 잠금입니다. 비밀번호는 Secrets Manager, 권한은 IAM LabRole.
비동기·AI·운영: SQS와 DLQ로 몰림을 흡수하고 실패를 격리, Lambda 4개는 이벤트가 올 때만 돌아서 쉬는 동안 비용이 0입니다. Rekognition은 학습 없이 바로 글자 인식, EventBridge는 서울 시간 기준 cron, CloudWatch는 로그·대시보드·경보.
(CloudFront는 설계에 넣었지만 Learner Lab 권한으로 생성이 막혀 실제 배포에는 빠져 있습니다. 실제 계정에서는 설정만 추가하면 됩니다.)

[다음 →]''')
groups = [('화면 · API', [('S3', '화면 파일·스코어카드, 전부 비공개'), ('CloudFront', 'HTTPS 단일 주소 (설계, Lab 권한 제한)'), ('Elastic Beanstalk', 'ALB·ASG·롤링 배포 한 번에'),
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
s = new('검증 결과와 비용', '''[8:50 ~ 9:10 · 20초]
숫자만 짚겠습니다. 실제 AWS에서 자동 테스트 58개가 모두 통과했고, 서버 2대 무중단 시험 13개도 통과했습니다.
동시 예약 10건에서 중복은 0건이었습니다.
비용은 켜 둔 동안 시간당 약 5센트입니다. NAT 게이트웨이와 ElastiCache 대신 EC2 한 대가 NAT와 Redis를 겸하게 해서 줄였고, 서버 2대 전체 구성은 약 12센트입니다.

[다음 →]''')
for i, (b, t) in enumerate([('58/58', '실제 AWS 자동 API 테스트'), ('13/13', '서버 2대 + ALB 무중단 시험'), ('0건', '동시 예약 10건 중 중복'), ('$0.05', '시간당 (전체 구성 $0.12)')]):
    x = 80 + i * 365
    rect(s, x, 170, 343, 220, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.08
    text(s, x + 28, 200, 300, 100, b, size=68, bold=True, color=AMBER)
    text(s, x + 28, 310, 300, 60, t, size=22, color=WHITE)
bullets(s, 80, 450, 1440, 300, ['실제 AWS(us-east-1)에서 확인: 동시 예약 확정, 3회 실패 → DLQ → 경보 → SNS, EC2 1대 종료 → 자동 교체',
                                '서버리스는 시연 규모에서 거의 0원, 쉬는 동안 리소스 삭제 → 준비부터 발표까지 Lab 크레딧 약 $5 이내',
                                'NAT 게이트웨이·ElastiCache 대신 EC2 한 대가 NAT + Redis 겸함 (설정만 바꾸면 교체)'], size=26)

# 10 summary
s = new('정리와 다음 단계', '''[9:10 ~ 9:40 · 30초]
정리하면 네 문장입니다. [왼쪽 초록 상자 읽기]
조회는 캐시로 빠르게, 예약은 잠금과 큐로 정확하게, 부가 작업은 이벤트로 느슨하게, 서버는 AZ 2개로 끊기지 않게.
한계는 Learner Lab 제약으로 RDS가 한 가용 영역이고 CloudFront를 못 만든 점, 비용 때문에 NAT와 Redis를 서버 한 대가 겸한 점입니다.
다음 단계로는 고객 로그인(Cognito), 실제 문자·카드 단말기 연동, 그리고 실제 계정에서 Multi-AZ와 관리형 서비스로 바꾸는 것인데, 코드 변경 없이 설정만 바꾸면 됩니다.
감사합니다. [다음 → 질문 화면]''')
rect(s, 80, 150, 700, 690, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.04
text(s, 124, 150, 640, 690, [[('조회는 ', {}), ('캐시', {'color': AMBER}), ('로 빠르게', {})], [('예약은 ', {}), ('잠금과 큐', {'color': AMBER}), ('로 정확하게', {})],
                            [('부가 작업은 ', {}), ('이벤트', {'color': AMBER}), ('로 느슨하게', {})], [('서버는 ', {}), ('AZ 2개', {'color': AMBER}), ('로 끊기지 않게', {})]],
     size=38, color=WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE, spacing=1.8)
text(s, 820, 160, 700, 40, '한계', size=26, bold=True, color=GREEN2)
bullets(s, 820, 210, 700, 220, ['Learner Lab 제약: RDS 단일 AZ, CloudFront 생성 불가', 'NAT·Redis를 EC2 한 대가 겸함 (비용 절충)', '실제 문자·카드 단말기 미연동'], size=24)
text(s, 820, 450, 700, 40, '다음 단계', size=26, bold=True, color=GREEN2)
bullets(s, 820, 500, 700, 300, ['Cognito 고객 로그인', '카드 단말기(VAN), 문자·알림톡 대행사를 notify_worker에 연결', 'RDS Multi-AZ · NAT 게이트웨이 · ElastiCache · CloudFront 전환 (코드 변경 없음)'], size=24)

# 11 Q&A
s = new('질문 받겠습니다', '''[9:40 ~ · 질문]
상세 아키텍처를 띄워 두고 질문을 받습니다. 예상 질문과 답은 다음 장(부록)에 있습니다.
질문에 맞는 화면이 필요하면: 실제 AWS 녹화 화면은 부록 C, 직원·고객 화면은 부록 B.''')
rect(s, 80, 150, 1440, 700, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-detail.png'), 90, 160, 1420, 680)

# appendix A
AP = RGBColor(0xEF, 0xED, 0xE5)
s = new('부록 · 예상 질문', '질문이 나오면 해당 상자를 가리키며 답하기. 모르는 질문은 "Learner Lab 환경에서 확인한 범위는 여기까지입니다"라고 솔직하게.', bg=AP)
qa = [('RDS와 DynamoDB를 왜 같이?', 'RDS는 조인·집계가 필요한 원장, DynamoDB는 몇 분만 사는 선점 정보. 경합은 DynamoDB가 먼저 거르고 RDS는 조건부 업데이트로 2차 검증'),
      ('왜 바로 저장 안 하고 SQS·Lambda로?', '몰림 흡수(API는 202 즉시 응답), 실패해도 유실 없음(3회 재시도 → DLQ), 처리량을 API와 따로 조절'),
      ('Lambda가 실패하면 티가 계속 잠기나?', 'DynamoDB 항목은 TTL, RDS LOCKED는 5분 뒤 배치가 반환. 워커는 같은 메시지가 두 번 와도 안전(멱등)'),
      ('서버 1대가 죽으면?', 'ALB가 헬스 체크로 빼고 Auto Scaling이 새로 띄움. 서버가 상태가 없어 어느 서버든 같은 결과'),
      ('RDS가 한 AZ인데?', 'Learner Lab이 Multi-AZ를 막음. DB 서브넷 그룹은 이미 AZ 2개라 실제 계정에선 설정 하나로 대기 DB 생성'),
      ('보안은?', 'RDS·Lambda 프라이빗, 앱 서버는 ALB에서만, 비밀번호는 Secrets Manager, S3 전부 비공개(서명 URL), 직원 권한 3단계')]
for i, (q, a) in enumerate(qa):
    x, y = 80 + (i % 2) * 735, 150 + (i // 2) * 225
    rect(s, x, y, 705, 205, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
    text(s, x + 22, y + 18, 660, 175, [[(q, {'bold': True, 'size': 23, 'color': INK})], [(a, {})]], size=20, color=MUTED, spacing=1.4)

# appendix B, C (+ D only when console captures exist)
pages = [('부록 B · 직원 운영시스템과 고객 예약 화면',
          [(A('img', '04-pos.png'), '태블릿 POS (락커 번호)', True), (A('img', '05-daily-close.png'), '일 정산 · 마감', True),
           (A('img', '06-customer-booking.png'), '고객 예약 (캐시 HIT, 확정 5단계)', True), (A('img', '07-system-notifications.png'), '시스템(AWS) 탭 · 알림 기록', True)], False),
         ('부록 C · 실제 AWS 녹화 화면 (2026-12-10, us-east-1)',
          [(REC('rec-cache'), '① 조회: Redis MISS → RDS, 다음은 HIT', False), (REC('rec-batch'), '⑤ EventBridge 배치 4종 완료 · DLQ 격리(빨강)', False),
           (REC('rec-failover'), '⑥ EC2 1대 강제 종료 → 남은 서버가 처리', False), (REC('rec-alarm'), '⑦ CloudWatch 경보 ALARM → SNS → λ notify_worker', False)], True)]
console = [(A('aws', 'live-tail.png'), 'CloudWatch Live Tail'), (A('aws', 's3-object.png'), 'S3 scorecards/ 새 객체'),
           (A('aws', 'dynamodb-lock.png'), 'DynamoDB 잠금 항목'), (A('aws', 'sqs-dlq.png'), 'SQS DLQ 메시지'),
           (A('aws', 'cloudwatch-alarm.png'), 'CloudWatch 경보 ALARM'), (A('aws', 'eb-health.png'), 'Elastic Beanstalk 상태')]
console = [c for c in console if os.path.exists(c[0])][:4]
if console:
    pages.append(('부록 D · 실제 AWS 콘솔 화면', [(p, c, False) for p, c in console], True))
for title, items, aws in pages:
    s = new(title, bg=AP)
    for i, (p, cap, top) in enumerate(items):
        figure(s, p, 80 + (i % 2) * 730, 150 + (i // 2) * 350, 710, 330, cap, crop_top=top, aws=aws)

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
