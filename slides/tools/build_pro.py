# -*- coding: utf-8 -*-
"""Build slides_pro.pptx: presenter-style deck (one message per slide, notes = PRESENTATION_SCRIPT.md).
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



import re
SCRIPT = open(os.path.join(ROOT, 'PRESENTATION_SCRIPT.md'), encoding='utf-8').read()
NOTES = {int(m.group(1)): m.group(0).strip() for m in re.finditer(r'^## (\d+)\. .*?(?=^## |\Z)', SCRIPT, re.S | re.M)}
REC = lambda n: A('rec', n + '.png')
DARK2 = RGBColor(0x17, 0x4D, 0x3A)
LIGHT = RGBColor(0xD8, 0xE4, 0xDE)


def slide(n, title=None, bg=BG):
    return new(title, NOTES.get(n, ''), bg)


def big(s, x, y, w, num, label, color=GREEN, size=96):
    text(s, x, y, w, 120, num, size=size, bold=True, color=color)
    text(s, x, y + size * 1.7, w, 60, label, size=26, color=MUTED)


def kicker(s, t, color=AMBER):
    text(s, 100, 140, 1400, 40, t, size=24, bold=True, color=color)


# 1 cover (same art as the original deck)
s = slide(1, bg=GREEN)
for i in range(8):
    rect(s, 992, i * 120, 608, 60, DARK2)
    rect(s, 992, i * 120 + 60, 608, 60, RGBColor(0x1A, 0x57, 0x41))
rect(s, 1290, 420, 230, 230, RGBColor(0x2A, 0x8A, 0x63), shape=MSO_SHAPE.OVAL)
rect(s, 1370, 200, 6, 340, BG)
tri = rect(s, 1376, 200, 90, 60, AMBER, shape=MSO_SHAPE.ISOSCELES_TRIANGLE); tri.rotation = 90
text(s, 100, 200, 880, 40, '클라우드 컴퓨팅 · 기말 개인 프로젝트', size=24, color=AMBER, bold=True)
text(s, 100, 260, 900, 200, ['연암 CC', '골프장 운영시스템'], size=72, color=BG, bold=True, spacing=1.1)
text(s, 100, 480, 860, 50, '예약 하나로 보는 AWS 확장 · 비동기 · 서버리스 · 장애 대응', size=28, color=LIGHT)
text(s, 100, 760, 800, 40, '이름 · 학번  |  2026. 12. 18', size=24, color=RGBColor(0xB8, 0xC9, 0xC1))

# 2 hook
s = slide(2)
text(s, 100, 120, 620, 300, ['티가 열리는 순간,', '10명이', '같은 자리를 누릅니다'], size=52, bold=True, color=GREEN, spacing=1.2)
kicker(s, '클라우드 문제 · 서버를 늘리면 생기는 일')
text(s, 100, 470, 600, 260, ['Auto Scaling으로 서버가 여러 대가 되면', '각 서버가 따로 "비어 있다"고 판단 → 두 팀', '→ 상태를 관리형 서비스로 (DynamoDB 조건부 쓰기)'], size=24, color=MUTED, spacing=1.5)
figure(s, A('img', '02-tee-sheet.png'), 760, 110, 760, 680, '예약현황판: 4개 코스가 7분 간격으로 동시 출발', crop_top=True)

# 3 goal
s = slide(3)
kicker(s, '클라우드 설계 목표')
big(s, 100, 330, 640, '중복 0건', '서버가 몇 대로 늘어나도, 동시에 눌러도', size=110)
rect(s, 790, 330, 4, 260, RGBColor(0xDC, 0xD8, 0xCC))
big(s, 860, 330, 680, '중단 0분', '서버 1대 · 가용 영역 1곳이 꺼져도', size=110)
text(s, 100, 700, 1400, 50, '방법: 수평 확장 · 상태 분리 · 비동기 큐 · 이벤트 서버리스 · 자동 복구 · 경보', size=28, bold=True, color=GREEN2)

# 4 architecture
s = slide(4, '요청은 서버에서 시작해 서버리스로 넘어갑니다')
rect(s, 80, 150, 1440, 690, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-simple.png'), 90, 160, 1420, 670)

# 5 four paths
s = slide(5, '상세 아키텍처: 요청 하나가 지나가는 길')
rect(s, 80, 140, 1440, 720, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-detail.png'), 90, 150, 1420, 700)

s = slide(6, 'AWS가 대신 해 주는 네 가지')
paths = [('①', '읽기 확장', 'Redis 캐시가 DB 대신 응답', RGBColor(0x2F, 0x7F, 0xB5)), ('②', '동시성 · 비동기', 'DynamoDB 잠금, SQS → Lambda → SNS', RGBColor(0xC2, 0x41, 0x0C)),
         ('③', '이벤트 서버리스', 'S3 이벤트 → Lambda → Rekognition', RGBColor(0x7C, 0x3A, 0xED)), ('④', '자동화 · 관측', 'EventBridge 일정, DLQ → CloudWatch 경보', RGBColor(0x0F, 0x76, 0x6E))]
for i, (n, t, d, c) in enumerate(paths):
    x = 80 + i * 365
    r = rect(s, x, 200, 343, 520, WHITE, RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE); r.adjustments[0] = 0.05
    o = rect(s, x + 40, 250, 110, 110, c, shape=MSO_SHAPE.OVAL)
    text(s, x + 40, 250, 110, 110, n, size=54, bold=True, color=WHITE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    text(s, x + 40, 420, 280, 60, t, size=32, bold=True, color=c)
    text(s, x + 40, 500, 280, 120, d, size=26, color=MUTED, spacing=1.3)

# 7 QR
s = slide(7, bg=GREEN)
text(s, 100, 60, 1400, 40, '직접 해 보세요 · 실제 AWS', size=24, bold=True, color=AMBER)
text(s, 100, 110, 1400, 60, '휴대폰으로 예약하면, 클라우드 흐름 창에 실시간으로 보입니다', size=40, bold=True, color=BG)
rect(s, 100, 210, 440, 440, WHITE)
image(s, A('img', 'qr-booking.png'), 110, 220, 420, 420)
text(s, 100, 680, 560, 160, ['① 카메라로 QR → 날짜·시간 고르기', '② 이름 · 아무 010 번호 · 비밀번호 4자리', '③ 예약 신청 (문자는 실제로 안 갑니다)'], size=22, color=LIGHT, spacing=1.5)
text(s, 700, 240, 800, 400, ['여러분의 예약 1건 =', 'API 서버 → DynamoDB 잠금', '→ SQS → λ booking_worker', '→ RDS 확정 → SNS → λ notify_worker'], size=32, bold=True, color=LIGHT, spacing=1.5)
text(s, 700, 690, 800, 40, 'yeonam-golf-242269.us-east-1.elasticbeanstalk.com/booking.html', size=18, color=RGBColor(0xB8, 0xC9, 0xC1))

# 8 LIVE
s = slide(8, bg=GREEN)
text(s, 100, 120, 900, 60, 'LIVE · 실제 AWS', size=30, bold=True, color=AMBER)
text(s, 100, 180, 900, 200, ['앱을 누르면', '클라우드에서 무슨 일이?'], size=60, bold=True, color=BG, spacing=1.15)
vid, poster = A('video', 'demo.mp4'), A('video', 'poster.png')
if os.path.exists(vid):
    s.shapes.add_movie(vid, px(100), px(420), px(640), px(360), poster_frame_image=poster if os.path.exists(poster) else None, mime_type='video/mp4')
text(s, 100, 790, 640, 40, '백업 영상 · 실제 AWS 녹화 4분 24초', size=18, color=RGBColor(0xB8, 0xC9, 0xC1))
for i, t in enumerate(['① 캐시 MISS → HIT', '② 분산 잠금 + 큐', '③ S3 이벤트 → AI', '④ 재시도 → DLQ', '⑤ 스케줄 Lambda']):
    text(s, 860, 430 + i * 66, 640, 56, t, size=30, bold=True, color=LIGHT)
text(s, 860, 790, 680, 40, 'yeonam-golf-242269.us-east-1.elasticbeanstalk.com/present/#6', size=16, color=RGBColor(0xB8, 0xC9, 0xC1))

# 7 video
s = slide(9, bg=GREEN)
text(s, 100, 50, 1400, 40, '시연 영상 · 실제 AWS 녹화 (서버 2대 구성)', size=24, bold=True, color=AMBER, align=PP_ALIGN.CENTER)
if os.path.exists(vid):
    s.shapes.add_movie(vid, px(160), px(110), px(1280), px(720), poster_frame_image=poster if os.path.exists(poster) else None, mime_type='video/mp4')
text(s, 100, 845, 1400, 40, '① 0:00 조회 · ② 0:20 동시 예약 · ③ 0:42 스코어카드 · ④ 1:06 DLQ · ⑤ 1:42 배치 · ⑥ 1:54 서버 장애 · ⑦ 3:50 경보', size=18, color=LIGHT, align=PP_ALIGN.CENTER)

# 7 proof: booking
s = slide(10, '10명이 동시에 눌러도, 1건만')
figure(s, REC('rec-booking-table'), 80, 150, 900, 690, '실제 AWS: 두 AZ 서버가 나눠 받고 202 1건 · 409 9건', crop_top=True, aws=True)
big(s, 1060, 250, 460, '1 / 10', '성공', size=100)
big(s, 1060, 520, 460, '0건', '중복 예약', size=100)

# 8 proof: DLQ
s = slide(11, '실패해도, 요청은 사라지지 않습니다')
figure(s, REC('rec-dlq'), 80, 150, 1000, 600, '실제 AWS: 3번 실패 → DLQ 격리(빨간 줄)', aws=True)
big(s, 1140, 220, 400, '3회', '재시도 후 DLQ', size=90)
big(s, 1140, 470, 400, '0건', '유실', size=90)
text(s, 1140, 690, 400, 80, '→ CloudWatch 경보 → SNS', size=22, color=GREEN, bold=True)

# 9 proof: failover
s = slide(12, '서버가 꺼져도, 업무는 멈추지 않습니다')
figure(s, REC('rec-failover-alb'), 80, 160, 680, 620, '① EC2 1대 강제 종료 → 남은 서버가 응답', aws=True)
rect(s, 775, 420, 50, 50, AMBER, shape=MSO_SHAPE.RIGHT_ARROW)
figure(s, REC('rec-asg-alb'), 840, 160, 680, 620, '② Auto Scaling 새 서버(us-east-1b) 합류', aws=True)

# 10 services (light grid, names only)
s = slide(13, 'AWS 18개, 전부 오늘 흐름 안에 있습니다')
groups = [('진입 · 확장', ['Elastic Beanstalk', 'ALB', 'EC2', 'Auto Scaling', 'S3', 'CloudFront*']),
          ('데이터 · 보안', ['VPC', 'RDS MySQL', 'DynamoDB', 'Secrets Manager', 'Parameter Store', 'IAM']),
          ('비동기 · 이벤트 · 관측', ['SQS + DLQ', 'Lambda ×4', 'SNS', 'Rekognition', 'EventBridge', 'CloudWatch'])]
for i, (g, items) in enumerate(groups):
    x = 80 + i * 490
    text(s, x, 170, 460, 50, g, size=28, bold=True, color=GREEN2)
    for j, n in enumerate(items):
        y = 240 + j * 92
        r = rect(s, x, y, 460, 76, WHITE, RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE); r.adjustments[0] = 0.15
        text(s, x + 28, y, 420, 76, n, size=28, bold=True, anchor=MSO_ANCHOR.MIDDLE)
text(s, 80, 810, 1440, 40, '* CloudFront는 설계 포함, Learner Lab 권한 제한으로 미배포', size=18, color=MUTED)

# 12 criteria
s = slide(14, '평가 기준에 맞춰 보면')
rows = [('AWS 서비스 수', '25', '18종', '모두 오늘 흐름 안에서 실제로 동작'), ('적절성', '25', '역할별', '원장 RDS · 잠금 DynamoDB · 조회 Redis · 파일 S3'),
        ('완성도', '20', '58/58', '실제 AWS 자동 테스트 · 무중단 13/13 · 운영·POS·마감'), ('연계도', '20', '이벤트', '서버 → SQS → λ → SNS → λ · S3 → λ · EventBridge → λ'),
        ('시연', '10', 'LIVE', '실제 AWS 라이브 + 서버 장애·경보 녹화')]
for i, (k, pt, big_, d) in enumerate(rows):
    y = 160 + i * 128
    rect(s, 80, y, 1440, 112, WHITE, RGBColor(0xDC, 0xD8, 0xCC), MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.12
    rect(s, 80, y, 340, 112, GREEN, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.12
    text(s, 110, y, 240, 112, k, size=28, bold=True, color=WHITE, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 350, y, 60, 112, pt, size=22, bold=True, color=AMBER, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 460, y, 220, 112, big_, size=42, bold=True, color=GREEN, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 690, y, 810, 112, d, size=24, color=MUTED, anchor=MSO_ANCHOR.MIDDLE)
text(s, 80, 820, 1440, 40, '동시 예약 중복 0건 · 켜 둔 동안 시간당 약 $0.05', size=20, color=MUTED)

# 12 summary
s = slide(15, bg=GREEN)
text(s, 100, 160, 1400, 560, [[('읽기는 ', {}), ('캐시', {'color': AMBER}), ('로 확장', {})], [('쓰기는 ', {}), ('분산 잠금과 큐', {'color': AMBER}), ('로 정확하게', {})],
                             [('부가 작업은 ', {}), ('이벤트 서버리스', {'color': AMBER}), ('로', {})], [('장애는 ', {}), ('다중 AZ · DLQ · 경보', {'color': AMBER}), ('로', {})]],
     size=58, bold=True, color=BG, spacing=1.6)
text(s, 100, 770, 1400, 50, '감사합니다', size=30, bold=True, color=LIGHT)

# 13 Q&A
s = slide(16, '질문 받겠습니다')
rect(s, 80, 150, 1440, 700, WHITE, RGBColor(0xDC, 0xD8, 0xCC))
image(s, A('img', 'arch-detail.png'), 90, 160, 1420, 680)

# smooth fade transition on every slide
from lxml import etree
from pptx.oxml.ns import qn
for sl in prs.slides:
    tr = etree.SubElement(sl._element, qn('p:transition')); tr.set('spd', 'slow')
    etree.SubElement(tr, qn('p:fade'))
    clr = sl._element.find(qn('p:clrMapOvr'))
    if clr is not None:
        clr.addnext(tr)

out = os.path.join(ROOT, 'slides_pro.pptx')
prs.save(out)
print('saved', out, len(prs.slides), 'slides')
