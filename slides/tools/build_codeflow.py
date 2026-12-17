# -*- coding: utf-8 -*-
"""Build slides_codeflow.pptx: code-walkthrough style deck (white slides, real code + arrows + proof captures).
Usage:  python tools/build_codeflow.py      (needs: pip install python-pptx pillow)
Proof images come from assets/rec (frames of the real-AWS demo video). Console captures dropped into
assets/aws/ (names in CONSOLE below) replace the dashed placeholders automatically.
"""
import os
import re

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A = lambda *p: os.path.join(ROOT, 'assets', *p)
FONT, MONO = 'Malgun Gothic', 'Consolas'
INK, MUTED, WHITE = RGBColor(0x1A, 0x1A, 0x1A), RGBColor(0x55, 0x5B, 0x66), RGBColor(255, 255, 255)
ARROW = RGBColor(0x6F, 0x86, 0xE0)
GREEN, AMBER, RED = RGBColor(0x12, 0x3F, 0x30), RGBColor(0xE8, 0xA3, 0x3A), RGBColor(0xC8, 0x3A, 0x3A)
CODE_BG, CODE_HL = RGBColor(0x1E, 0x1F, 0x2B), RGBColor(0x3B, 0x3F, 0x63)
COL = {'kw': RGBColor(0xC5, 0x86, 0xC0), 'str': RGBColor(0xCE, 0x91, 0x78), 'com': RGBColor(0x6A, 0x99, 0x55),
       'num': RGBColor(0xB5, 0xCE, 0xA8), 'fn': RGBColor(0xDC, 0xDC, 0xAA), 'const': RGBColor(0x4F, 0xC1, 0xFF),
       'dec': RGBColor(0xDC, 0xDC, 0xAA), 'txt': RGBColor(0xD4, 0xD4, 0xD4), 'attr': RGBColor(0x9C, 0xDC, 0xFE)}
PX = 12700 * 0.75  # 1600x900 px canvas


def px(v):
    return Emu(int(v * PX))


prs = Presentation()
prs.slide_width, prs.slide_height = px(1600), px(900)
BLANK = prs.slide_layouts[6]


def set_ea(run, face):
    rpr = run._r.get_or_add_rPr()
    for tag in ('a:ea',):
        el = rpr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rpr, qn(tag))
        el.set('typeface', face)


def rect(s, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE):
    r = s.shapes.add_shape(shape, px(x), px(y), px(w), px(h))
    if fill is None:
        r.fill.background()
    else:
        r.fill.solid(); r.fill.fore_color.rgb = fill
    if line is None:
        r.line.fill.background()
    else:
        r.line.color.rgb = line
    r.shadow.inherit = False
    return r


def text(s, x, y, w, h, runs, size=22, color=INK, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing=1.2):
    tb = s.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = tb.text_frame; tf.word_wrap = True; tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    paras = [runs] if isinstance(runs, str) else runs
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align; p.line_spacing = spacing
        for item in ([(para, {})] if isinstance(para, str) else para):
            t, o = (item, {}) if isinstance(item, str) else item
            r = p.add_run(); r.text = t
            f = r.font; f.name = FONT; f.size = Pt(o.get('size', size) * 0.75)
            f.bold = o.get('bold', bold); f.color.rgb = o.get('color', color)
    return tb


# ---------------------------------------------------------------- code blocks
KW = {'py': set('def return if else elif try except raise with as for in not and or None True False import from '
                'lambda class yield finally is while'.split()),
      'js': set('const let var await async function return if else try catch new throw for of await null true false'.split()),
      'yaml': set()}
TOKEN = re.compile(r'(?P<com>#.*|//.*)|(?P<str>[fr]?"(?:\\.|[^"\\])*"|[fr]?\'(?:\\.|[^\'\\])*\'|`[^`]*`)'
                   r'|(?P<dec>@\w[\w.]*)|(?P<num>\b\d[\d_]*\b)|(?P<word>[A-Za-z_][A-Za-z_0-9]*)|(?P<other>.)')


def tokens(line, lang):
    out, prev = [], ''
    for m in TOKEN.finditer(line):
        kind, val = m.lastgroup, m.group()
        if kind == 'com' and lang == 'py' and val.startswith('//'):
            kind = 'other'
        if kind == 'com' and lang == 'js' and val.startswith('#'):
            kind = 'other'
        if kind == 'word':
            rest = line[m.end():]
            if val in KW.get(lang, ()):
                kind = 'kw'
            elif rest.startswith('('):
                kind = 'fn'
            elif val.isupper() and len(val) > 1:
                kind = 'const'
            elif prev == '.':
                kind = 'attr'
            else:
                kind = 'txt'
        elif kind == 'other':
            kind = 'txt'
        if kind == 'com' and lang == 'yaml':
            pass
        out.append((val, kind))
        prev = val if kind == 'txt' and val.strip() else (prev if not val.strip() else val)
    return out


def vis_len(t):
    return sum(1.75 if ord(c) > 0x2E80 else 1 for c in t)


def code(s, x, y, lines, size=17, w=None, lang='py', title=None):
    """lines: list of str; a line starting with '!' is highlighted. Returns (x, y, w, h)."""
    hl = [ln.startswith('!') for ln in lines]
    lines = [ln[1:] if ln.startswith('!') else ln for ln in lines]
    lh = size * 1.3
    cw = size * 0.6
    w = w or int(max(vis_len(ln) for ln in lines) * cw + 40)
    top = 14 + (26 if title else 0)
    h = int(len(lines) * lh + top + 14)
    bg = rect(s, x, y, w, h, CODE_BG, shape=MSO_SHAPE.ROUNDED_RECTANGLE); bg.adjustments[0] = 0.03
    if title:
        text(s, x + 18, y + 10, w - 36, 22, title, size=14, color=RGBColor(0x8A, 0x90, 0xA8))
    for i, on in enumerate(hl):
        if on:
            rect(s, x + 8, y + top + i * lh - 1, w - 16, lh + 1, CODE_HL)
    tb = s.shapes.add_textbox(px(x + 20), px(y + top), px(w - 30), px(len(lines) * lh + 4))
    tf = tb.text_frame; tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for i, ln in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = Pt(lh * 0.75)
        for val, kind in (tokens(ln, lang) or [(' ', 'txt')]):
            r = p.add_run(); r.text = val
            f = r.font; f.name = MONO; f.size = Pt(size * 0.75); f.color.rgb = COL[kind]
            f.italic = kind == 'com'
            set_ea(r, FONT)
    return x, y, w, h


def arrow(s, x, y, w, h, d='right'):
    shape = {'right': MSO_SHAPE.RIGHT_ARROW, 'left': MSO_SHAPE.LEFT_ARROW, 'down': MSO_SHAPE.DOWN_ARROW,
             'up': MSO_SHAPE.UP_ARROW}[d]
    rect(s, x, y, w, h, ARROW, shape=shape)


def cap(s, x, y, w, t, size=20, color=INK, bold=False):
    return text(s, x, y, w, 60, t, size=size, color=color, bold=bold, spacing=1.25)


def pic(s, path, x, y, w, h, caption=None, border=True, top=False):
    """Fit image into the box (keeps ratio, top-left aligned when top=True). Returns drawn (x, y, w, h)."""
    if not os.path.exists(path):
        return placeholder(s, x, y, w, h, os.path.basename(path), [])
    iw, ih = Image.open(path).size
    sc = min(w / iw, h / ih); dw, dh = iw * sc, ih * sc
    dx = x if top else x + (w - dw) / 2
    p = s.shapes.add_picture(path, px(dx), px(y), px(dw), px(dh))
    if border:
        p.line.color.rgb = RGBColor(0xC9, 0xCD, 0xD6); p.line.width = Pt(1)
    if caption:
        cap(s, dx, y + dh + 8, max(dw, 300), caption, size=18, color=MUTED)
    return dx, y, dw, dh


def placeholder(s, x, y, w, h, name, steps):
    r = rect(s, x, y, w, h, RGBColor(0xF7, 0xF8, 0xFA), RGBColor(0xA8, 0xAF, 0xBD), MSO_SHAPE.ROUNDED_RECTANGLE)
    r.adjustments[0] = 0.04; r.line.width = Pt(1.5); r.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    paras = [[('콘솔 캡처 자리  ', {'bold': True, 'color': INK}), (f'assets/aws/{name}', {'size': 15, 'color': MUTED})]]
    paras += [[(st, {})] for st in steps]
    text(s, x + 22, y + 18, w - 44, h - 36, paras, size=17, color=MUTED, spacing=1.35)
    return x, y, w, h


def new(title=None, notes=None):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid(); s.background.fill.fore_color.rgb = WHITE
    if title:
        text(s, 70, 38, 1460, 64, title, size=40, bold=True)
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def tag(s, x, y, t, color=GREEN):
    w = vis_len(t) * 9.5 + 28
    r = rect(s, x, y, w, 30, color, shape=MSO_SHAPE.ROUNDED_RECTANGLE); r.adjustments[0] = 0.5
    text(s, x, y, w, 30, t, size=15, color=WHITE, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


REC = lambda n: A('rec', n + '.png')

# ================================================================= 1 title
s = new(notes='''[0:00 · 20초]
안녕하세요. "AWS 기반 골프장 예약·운영 시스템, 연암 CC"를 만든 ○○○입니다.
직원이 쓰는 운영 화면과 고객 예약 웹을 만들고, 요청 하나가 AWS 서비스들을 어떻게 지나가는지 실제 코드와 실제 AWS 화면으로 보여 드리겠습니다.''')
text(s, 110, 300, 820, 220, ['AWS 기반 골프장', '예약·운영 시스템'], size=64, spacing=1.15)
text(s, 112, 520, 820, 40, '연암 CC  ·  클라우드 컴퓨팅 기말 프로젝트', size=26, color=MUTED)
text(s, 112, 760, 820, 40, '공동영 · 22460002  |  2026. 12. 18', size=22, color=MUTED)
pic(s, A('img', '02-tee-sheet.png'), 900, 300, 640, 500)

# ================================================================= 2 problem
s = new('왜 만들었나: 티 오픈 순간의 몰림', '''[0:20 · 30초]
골프장은 인기 시간대 티가 열리는 순간 많은 사람이 같은 자리를 동시에 누릅니다.
서버가 여러 대면 각 서버가 "비어 있다"고 판단해 한 자리에 두 팀이 잡힐 수 있습니다.
그리고 직원은 예약, 도착, 락커, 캐디·카트, 정산, 일 마감을 한 화면에서 처리해야 합니다.
그래서 목표를 두 가지로 잡았습니다. 동시에 눌러도 중복 예약 0건, 서버 1대가 죽어도 업무 계속.''')
pic(s, A('img', '06-customer-booking.png'), 70, 140, 760, 560, top=True)
cap(s, 70, 720, 760, '고객 예약 화면: 같은 티타임을 여러 명이 동시에 누름', size=18, color=MUTED)
text(s, 890, 170, 640, 520, [[('1', {'bold': True, 'color': ARROW, 'size': 34}), ('  같은 티를 동시에 누르면 → 중복 예약 위험', {'bold': True})],
                            [('서버가 2대면 두 서버 모두 "비어 있음"으로 볼 수 있음', {'color': MUTED, 'size': 20})], [''],
                            [('2', {'bold': True, 'color': ARROW, 'size': 34}), ('  4인 1팀 정산, 그린피·카트비·그늘집', {'bold': True})],
                            [('직원은 예약 → 도착 → 락커 → 정산 → 마감을 한 화면에서', {'color': MUTED, 'size': 20})], [''],
                            [('목표', {'bold': True, 'color': GREEN, 'size': 26})],
                            [('동시 예약 중복 0건, 서버 1대가 죽어도 업무 계속', {'bold': True, 'size': 24, 'color': GREEN})]],
     size=24, spacing=1.3)

# ================================================================= 3 architecture
s = new('아키텍처', '''[0:50 · 30초]
사용자 요청은 ALB를 거쳐 가용 영역 2곳의 EC2로 나뉩니다. Elastic Beanstalk이 ALB, Auto Scaling, EC2를 관리합니다.
데이터는 RDS MySQL(원장), Redis(캐시), DynamoDB(선점 잠금)에 나눠 두었고,
오른쪽 서버리스(SQS, Lambda 4개, SNS, S3, Rekognition, EventBridge)는 이벤트가 올 때만 움직입니다.
이제 요청 하나를 코드로 따라가 보겠습니다.''')
pic(s, A('img', 'arch-simple.png'), 70, 120, 1460, 700, border=False)
cap(s, 70, 840, 1460, 'AWS 18종 · us-east-1 · CloudFront는 설계에 포함(Learner Lab 권한 제한으로 실제 배포는 Beanstalk 주소)', size=18, color=MUTED)

# ================================================================= 4 served_by (whoami)
s = new('이 요청은 어느 서버가 받았나', '''[1:20 · 40초]
서버가 2대라 "지금 어느 서버가 받았는지"를 먼저 알 수 있게 했습니다.
served_by()는 EC2 메타데이터에서 자기 인스턴스 ID와 가용 영역을 읽습니다. 모든 응답과 클라우드 흐름 기록에 이 값이 붙습니다.
/api/health는 ALB 헬스 체크 경로입니다. DB까지 확인하고, DB가 안 되면 503을 돌려서 ALB가 그 서버를 빼게 합니다.
[오른쪽] 0.7초마다 /api/health를 불렀더니 응답한 서버가 us-east-1a와 1b로 번갈아 나옵니다. ALB가 라운드 로빈으로 나눠 보내는 증거입니다.''')
b = code(s, 70, 130, [
    '@lru_cache(maxsize=1)',
    'def served_by() -> dict:',
    '    if settings.APP_ENV == "aws":',
    '        # EC2 메타데이터(IMDSv2): 내 인스턴스 ID와 AZ',
    '!        iid = _imds("meta-data/instance-id", token)',
    '!        az = _imds("meta-data/placement/availability-zone", token)',
    '        return {"instance_id": iid, "az": az}',
    '    return {"instance_id": socket.gethostname()}',
], title='app/instance.py')
cap(s, 70, b[1] + b[3] + 10, 700, '서버가 자기 인스턴스 ID·AZ를 알아냄')
b2 = code(s, 70, 470, [
    '@app.get("/api/health")      # ALB 헬스 체크 경로',
    'def health():',
    '    body = {"status": "ok", ..., "served_by": served_by()}',
    '!    return body if db_ok else JSONResponse(status_code=503, ...)',
], title='app/main.py')
cap(s, 70, b2[1] + b2[3] + 10, 760, 'DB가 안 되면 503 → ALB가 이 서버로 안 보냄')
arrow(s, 860, 400, 70, 60)
d = pic(s, REC('rec-asg-alb'), 960, 140, 560, 560, top=False)
cap(s, d[0], d[1] + d[3] + 10, 560, [[('실제 AWS: ', {'bold': True}), ('응답한 서버가 us-east-1a · 1b로 번갈아 바뀜 (라운드 로빈)', {})]], size=19)

# ================================================================= 5 cache
s = new('① 조회: Redis에 있으면 DB를 읽지 않는다', '''[2:00 · 40초]
고객이 날짜를 고르면 브라우저가 /api/tee-times를 부릅니다.
서버는 먼저 Redis를 봅니다. 있으면(HIT) DB를 읽지 않고 바로 응답하고, 없으면(MISS) RDS에서 읽은 뒤 30초 동안 Redis에 저장합니다.
응답 헤더 X-Cache로 HIT인지 MISS인지 화면에 표시합니다.
[오른쪽 아래] 실제 AWS에서 두 번 조회한 결과입니다. 첫 번째는 MISS로 RDS까지 갔고, 두 번째는 HIT입니다. 처리한 서버도 1b, 1a로 달랐습니다.
(선택: 여기서 브라우저 LIVE ①을 직접 보여 줘도 됩니다.)''', )
b = code(s, 70, 130, ['const meta = await apiWithMeta(`/api/tee-times?${q}`);',
                      '$("cache-info").innerHTML = `캐시 ${meta.cache}`;   // HIT / MISS'],
         lang='js', title='frontend/booking.html', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
cap(s, 370, b[1] + b[3] + 14, 500, '브라우저 → ALB → EC2', size=18, color=MUTED)
b = code(s, 70, 290, [
    'def list_tee_times(db, play_date, course_id, part_no):',
    '!    cached = cache.get(key)                  # ① Redis 먼저',
    '    if cached is not None:',
    '        return json.loads(cached), True       # HIT: DB 안 읽음',
    '!    rows = db.scalars(select(TeeTime)...)     # ② MISS: RDS 조회',
    '!    cache.set(key, json.dumps(rows), settings.TEE_TIME_CACHE_TTL)',
    '    return rows, False                        # 30초 동안 HIT',
], title='app/services.py', size=17)
arrow(s, 900, 470, 70, 60)
d = pic(s, REC('rec-cache-result'), 1000, 160, 540, 360)
cap(s, d[0], d[1] + d[3] + 10, 540, [[('실제 AWS: ', {'bold': True}), ('1번째 MISS → RDS 67ms, 2번째 Redis HIT 51ms', {})]], size=19)
text(s, 1000, 640, 540, 160, [[('조회가 예약보다 훨씬 많으므로', {'color': MUTED})], [('캐시가 RDS 부하를 막아 줌', {'bold': True, 'color': GREEN, 'size': 24})]], size=20)

# ================================================================= 6 booking 1/2 lock
s = new('② 예약: DynamoDB 조건부 쓰기로 1명만 통과', '''[2:40 · 50초]
예약 버튼을 누르면 POST /api/reservations가 호출됩니다.
서버는 먼저 DynamoDB에 "이 티타임의 잠금" 항목을 씁니다. 이때 조건이 붙어 있습니다. "아직 항목이 없거나 만료된 경우에만 써라."
DynamoDB가 이 조건을 원자적으로 검사하기 때문에, 서버가 2대든 10명이 동시에 누르든 딱 1건만 성공합니다. 나머지는 ConditionalCheckFailed가 나서 409를 돌려줍니다.
잠금에는 만료 시간(TTL)을 넣어서, 서버가 중간에 죽어도 잠금이 영원히 남지 않습니다.''')
b = code(s, 70, 130, ['r = await api("/api/reservations", { method: "POST", body });'], lang='js', title='frontend/booking.html', size=16)
arrow(s, 260, 215, 50, 46, 'down')
b = code(s, 70, 275, [
    '!@app.post("/api/reservations", status_code=202)',
    'def request_reservation(body, db):',
    '    ...',
    '!    token = lock.acquire(hold_key(tt.id), settings.HOLD_MINUTES * 60)',
    '    if token is None:                     # 이미 누가 선점',
    '!        raise BookingError(409, "다른 고객이 먼저 선점한 티타임입니다.")',
], title='app/main.py → app/services.py', size=17)
arrow(s, 260, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 585, [
    'self.ddb.put_item(',
    '    TableName=self.table_name,',
    '    Item={"lock_key": {"S": key}, "lock_token": {"S": token},',
    '          "expires_at": {"N": str(now + ttl_seconds)}},',
    '!    ConditionExpression="attribute_not_exists(lock_key) OR expires_at < :now",',
    ')',
], title='app/adapters/lock.py  (DynamoDB)', size=17)
cap(s, 1000, 150, 540, [[('왜 DynamoDB?', {'bold': True, 'size': 24, 'color': GREEN})]])
text(s, 1000, 200, 540, 380, [[('조건부 쓰기', {'bold': True}), ('는 DynamoDB가 원자적으로 검사', {})],
                             [('→ 서버가 몇 대든 1건만 성공', {'color': MUTED})], [''],
                             [('expires_at', {'bold': True}), (' (TTL)', {})],
                             [('→ 서버가 죽어도 잠금이 몇 분 뒤 자동으로 풀림', {'color': MUTED})], [''],
                             [('RDS는 원장, DynamoDB는 몇 분만 사는 선점 정보', {'bold': True})]], size=21, spacing=1.35)

# ================================================================= 7 booking 2/2 RDS + SQS
s = new('② 예약: RDS 2차 확인 → SQS에 넣고 202로 바로 응답', '''[3:30 · 40초]
잠금을 얻은 1건은 RDS에서 한 번 더 확인합니다. "상태가 AVAILABLE이고 버전이 같을 때만 LOCKED로 바꿔라"라는 조건부 UPDATE라서 DB에서도 중복이 막힙니다.
그다음 확정 작업은 직접 하지 않고 SQS 큐에 메시지를 넣고, API는 202 Accepted로 바로 응답합니다. 몰려도 API가 막히지 않습니다.
[오른쪽] 실제 AWS에서 10명이 동시에 누른 결과입니다. 두 가용 영역의 서버가 나눠 받았지만 1건만 202, 나머지 9건은 409로 거절됐습니다. 중복 0건.''')
b = code(s, 70, 130, [
    '# DB 2차 방어: 상태와 버전이 그대로일 때만 바꿈',
    'result = db.execute(update(TeeTime)',
    '!    .where(TeeTime.status == "AVAILABLE", TeeTime.version == tt.version)',
    '    .values(status="LOCKED", version=TeeTime.version + 1))',
    'if result.rowcount != 1:',
    '    raise BookingError(409, "동시에 다른 예약이 먼저 처리되었습니다.")',
], title='app/services.py  (RDS MySQL)', size=16)
arrow(s, 260, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 400, [
    '!message_id = get_queue().publish("booking.requested", {',
    '    "reservation_id": new_id, "requested_at": ...})',
    '# → API는 여기서 202 Accepted로 바로 응답',
], title='app/services.py', size=16)
arrow(s, 260, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 590, [
    '!res = self.sqs.send_message(',
    '    QueueUrl=self.queue_url,',
    '    MessageBody=json.dumps(message),',
    '    MessageAttributes={"topic": {"StringValue": topic, ...}})',
], title='app/adapters/message_queue.py  (SQS)', size=16)
arrow(s, 880, 400, 70, 60)
d = pic(s, REC('rec-booking-table'), 980, 130, 560, 600)
cap(s, d[0], d[1] + d[3] + 10, 560, [[('실제 AWS: ', {'bold': True}), ('10명 동시 → 202 1건 · 409 9건, 서버 1a·1b가 나눠 받음', {})]], size=19)

# ================================================================= 8 Lambda confirm + SNS
s = new('③ 확정: SQS → Lambda → RDS → SNS → Lambda', '''[4:10 · 50초]
SQS에 메시지가 들어오면 Lambda booking_worker가 자동으로 깨어납니다. 서버가 하던 일이 여기서 서버리스로 넘어갑니다.
워커는 예약을 LOCKED에서 CONFIRMED로 바꾸고, DynamoDB 잠금을 풀고, SNS에 "예약 확정" 문자를 발행합니다.
SNS를 구독한 또 다른 Lambda, notify_worker가 받아서 "전달됨"으로 기록합니다. 실제 문자 대행사 API를 붙일 자리가 여기입니다.
실패한 메시지만 batchItemFailures로 돌려보내서 그 메시지만 다시 처리됩니다.
[오른쪽] 실제 AWS 기록: 처리한 곳이 Lambda golf-booking-worker, golf-notify-worker로 바뀐 것이 보입니다.''')
b = code(s, 70, 130, [
    'def handler(event, context):            # 트리거: SQS golf-booking-queue',
    '    for record in event["Records"]:',
    '        try:',
    '!            services.consume_message(SessionLocal, msg["topic"], msg["payload"])',
    '        except Exception:',
    '!            failures.append({"itemIdentifier": message_id})   # 이 건만 재시도',
    '    return {"batchItemFailures": failures}',
], title='lambdas/booking_worker.py  (Lambda)', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 405, [
    'def process_booking_requested(db, payload):',
    '!    data = _transition(db, rid, "CONFIRMED", ...)    # RDS LOCKED → CONFIRMED',
    '!    notify(db, "reservation.confirmed", data)          # SNS 발행',
], title='app/services.py', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 575, [
    '!res = self.sns.publish(TopicArn=self.topic_arn, Subject=subject,',
    '                       Message=f"[문자] {to}\\n{message}", MessageAttributes=attrs)',
    '# → SNS 구독자 Lambda notify_worker: mark_notification_delivered()',
], title='app/adapters/notifier.py  (SNS) → lambdas/notify_worker.py', size=16)
arrow(s, 935, 400, 60, 56)
d = pic(s, REC('rec-booking-flow'), 1010, 150, 530, 300)
cap(s, d[0], d[1] + d[3] + 10, 530, [[('실제 AWS: ', {'bold': True}), ('RDS CONFIRMED → 잠금 해제 → SNS → notify_worker', {})]], size=18)
text(s, 1010, 470, 530, 300, [[('API는 이미 202로 응답했으므로', {'color': MUTED})], [('확정이 늦어도 사용자는 기다리지 않음', {'bold': True})], [''],
                             [('Lambda는 메시지가 올 때만 실행', {'color': MUTED})], [('→ 쉬는 동안 비용 0', {'bold': True})]], size=21, spacing=1.35)

# ================================================================= 9 failure -> DLQ -> alarm
s = new('④ 실패하면: 3번 재시도 → DLQ → CloudWatch 경보 → SNS', '''[5:00 · 50초]
Lambda가 실패해도 메시지는 사라지지 않습니다. SQS가 20초 뒤 다시 주고, 3번 실패하면 DLQ라는 별도 대기열로 옮깁니다. 이것이 RedrivePolicy 설정입니다.
시연을 위해 예약자 이름에 DLQ-TEST를 넣으면 워커가 일부러 실패하게 해 두었습니다.
DLQ에 메시지가 1개라도 생기면 CloudWatch 경보가 ALARM이 되고, SNS golf-alerts를 거쳐 notify_worker가 운영 알람으로 기록합니다.
[오른쪽] 실제 AWS 기록: 3번째 실패 후 DLQ로 격리, 이어서 CloudWatch 경보 ALARM과 notify_worker 기록.''')
b = code(s, 70, 130, [
    'sqs.create_queue(QueueName="golf-booking-queue", Attributes={',
    '    "VisibilityTimeout": "20",                 # 20초 뒤 다시 전달',
    '!    "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn,',
    '!                                 "maxReceiveCount": "3"})})   # 3번 실패 → DLQ',
], title='deploy/aws/mini_deploy.py  (SQS + DLQ)', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 340, [
    'if "DLQ-TEST" in r.customer_name.upper():     # 시연용 장애 주입',
    '!    raise RuntimeError(f"[장애 주입] 예약 #{rid} 처리 실패")',
], title='app/services.py', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 500, [
    '!cw.put_metric_alarm(AlarmName="golf-dlq-not-empty",',
    '    Namespace="AWS/SQS", MetricName="ApproximateNumberOfMessagesVisible",',
    '    Dimensions=[{"Name": "QueueName", "Value": "golf-booking-dlq"}],',
    '    Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",',
    '!    AlarmActions=[alert_topic_arn])        # → SNS golf-alerts → notify_worker',
], title='deploy/aws/mini_deploy.py  (CloudWatch)', size=16)
arrow(s, 900, 400, 60, 56)
d = pic(s, REC('rec-dlq-rows'), 980, 150, 560, 200)
cap(s, d[0], d[1] + d[3] + 10, 560, [[('실제 AWS: ', {'bold': True}), ('3번째 실패 → SQS DLQ로 격리', {})]], size=18)
d = pic(s, REC('rec-alarm-rows'), 980, 330, 560, 200)
cap(s, d[0], d[1] + d[3] + 10, 560, [[('실제 AWS: ', {'bold': True}), ('CloudWatch 경보 ALARM → SNS → notify_worker', {})]], size=18)
text(s, 980, 470, 560, 300, [[('실패한 예약 요청도 유실 0건', {'bold': True})],
                            [('잡혀 있던 티는 5분 뒤 배치가 자동 반환', {'color': MUTED})], [''],
                            [('운영자는 경보로 바로 알 수 있음', {'bold': True})]], size=21, spacing=1.35)

# ================================================================= 10 scorecard S3 + Rekognition
s = new('⑤ 스코어카드: 브라우저 → S3 직접 → Lambda → Rekognition', '''[5:50 · 50초]
라운드가 끝나고 스코어카드 사진을 올리는 기능입니다. 파일은 우리 서버를 거치지 않습니다.
서버는 S3 Presigned POST, 즉 "이 파일 하나만 몇 분 안에 올려도 된다"는 허가증만 만들어 줍니다. 크기와 형식 조건도 여기서 겁니다.
브라우저가 그 허가증으로 S3에 직접 올리면, S3 이벤트 알림이 Lambda score_ocr_worker를 깨우고, Rekognition DetectText가 글자를 읽어 18홀 점수를 계산해 RDS에 저장합니다.
[오른쪽] 실제 AWS 결과: 18홀 총 81타, 엔진 amazon-rekognition, 6.9초.''')
b = code(s, 70, 130, [
    'post = self.s3.generate_presigned_post(Bucket=self.bucket, Key=key,',
    '!    Conditions=[{"Content-Type": content_type},',
    '!                ["content-length-range", 1, max_bytes]], ExpiresIn=expires)',
], title='app/adapters/storage.py  (S3 업로드 허가증)', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 295, [
    'fd.append("file", file);',
    '!const up = await fetch(res.upload.url, { method: "POST", body: fd });  // S3로 직접',
], lang='js', title='frontend/booking.html', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 440, [
    's3.put_bucket_notification_configuration(... "Events": ["s3:ObjectCreated:*"],',
    '    "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "scorecards/"}]}})',
], title='deploy/aws/mini_deploy.py  (S3 이벤트 → Lambda)', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 590, [
    '!res = self.client.detect_text(Image={"Bytes": data},',
    '                              Filters={"WordFilter": {"MinConfidence": 60}})',
    'result = parse_detections(res["TextDetections"])   # 18홀 점수로 정리',
], title='lambdas/score_ocr_worker.py → app/adapters/ocr.py  (Rekognition)', size=16)
arrow(s, 960, 430, 50, 56)
d = pic(s, REC('rec-ocr-result'), 1030, 150, 510, 460)
cap(s, d[0], d[1] + d[3] + 10, 510, [[('실제 AWS: ', {'bold': True}), ('18홀 총 81타 · amazon-rekognition · 6.9초', {})]], size=18)
text(s, 1030, 650, 510, 160, [[('업로드 트래픽이 서버를 지나지 않음', {'bold': True})], [('학습 없이 바로 쓰는 AI 글자 인식', {'color': MUTED})]], size=20, spacing=1.35)

# ================================================================= 11 EventBridge batch
s = new('⑥ 매일 하는 일은 EventBridge가 Lambda를 부른다', '''[6:40 · 35초]
티 오픈, 전날 리마인드 문자, 노쇼 처리처럼 매일 하는 일은 서버에 cron을 두지 않았습니다.
EventBridge Scheduler에 서울 시간 기준 일정 3개를 만들었고, 정해진 시각에 Lambda batch_worker를 부릅니다. 서버가 몇 대든 한 번만 실행됩니다.
[오른쪽] 같은 함수를 바로 불러 본 결과입니다. 배치 4종이 378ms에 끝났고, 리마인드 문자 1건이 SNS로 나갔습니다.''')
b = code(s, 70, 140, [
    'for name, expr, task in (',
    '!    ("golf-open-tee-times",  "cron(10 0 * * ? *)", {"task": "open_tee_times"}),',
    '!    ("golf-remind-tomorrow", "cron(0 18 * * ? *)", {"task": "remind_tomorrow"}),',
    '!    ("golf-auto-no-show",    "rate(30 minutes)",   {"task": "auto_no_show"})):',
    '    sch.create_schedule(Name=name, ScheduleExpression=expr,',
    '        ScheduleExpressionTimezone="Asia/Seoul", Target={"Arn": batch_arn, ...})',
], title='deploy/aws/mini_deploy.py  (EventBridge Scheduler)', size=16)
arrow(s, 300, b[1] + b[3] + 8, 50, 46, 'down')
b = code(s, 70, 430, [
    'def handler(event, context):          # 트리거: EventBridge Scheduler',
    '    task = event.get("task") or "all"',
    '!    result = services.run_batch(db, task)',
    '    log_json(worker="batch_worker", task=task, result=result)',
], title='lambdas/batch_worker.py  (Lambda)', size=16)
arrow(s, 950, 400, 60, 56)
d = pic(s, REC('rec-batch-result'), 1030, 150, 510, 400)
cap(s, d[0], d[1] + d[3] + 10, 510, [[('실제 AWS: ', {'bold': True}), ('배치 4종 378ms · 리마인드 문자 1건(SNS)', {})]], size=18)

# ================================================================= 12 HA
s = new('⑦ 서버 1대가 죽어도: ALB 헬스 체크 + Auto Scaling', '''[7:15 · 45초]
Elastic Beanstalk 설정 파일에서 ALB 헬스 체크 경로를 /api/health로 지정했습니다. 15초마다 확인하고 3번 실패하면 그 서버를 뺍니다.
배포도 1대씩 롤링으로 해서 배포 중에도 서비스가 끊기지 않습니다.
[가운데] 실제로 EC2 1대를 강제로 종료했습니다. 몇 초 동안 연결 실패가 보이다가 ALB가 남은 서버로만 보냅니다.
[오른쪽] 그사이 Auto Scaling이 다른 가용 영역(us-east-1b)에 새 서버를 띄웠고, 다시 2대가 나눠 받습니다.
서버가 상태를 갖지 않고(잠금은 DynamoDB, 캐시는 Redis, 데이터는 RDS) 있기 때문에 어느 서버가 받아도 결과가 같습니다.''')
b = code(s, 70, 140, [
    'aws:elasticbeanstalk:environment:process:default:',
    '!  HealthCheckPath: /api/health',
    '  HealthCheckInterval: "15"',
    '!  UnhealthyThresholdCount: "3"',
    'aws:elasticbeanstalk:command:',
    '  DeploymentPolicy: Rolling',
    '  BatchSize: "1"',
], lang='yaml', title='.ebextensions/01-golf.config  (Elastic Beanstalk)', size=17)
cap(s, 70, b[1] + b[3] + 10, 500, '헬스 체크 실패한 서버는 ALB에서 제외', size=19)
d = pic(s, REC('rec-failover-alb'), 640, 150, 420, 420)
cap(s, d[0], d[1] + d[3] + 10, 420, [[('① EC2 1대 강제 종료', {'bold': True})], [('연결 실패 몇 초 → 남은 1a 서버만 응답', {'color': MUTED})]], size=18)
arrow(s, 1068, 300, 50, 50)
d = pic(s, REC('rec-asg-alb'), 1125, 150, 420, 420)
cap(s, d[0], d[1] + d[3] + 10, 420, [[('② Auto Scaling 새 서버', {'bold': True})], [('i-0504… (us-east-1b) 합류 → 다시 2대 분산', {'color': MUTED})]], size=18)
text(s, 70, 720, 1460, 80, [[('서버는 상태를 갖지 않음  ', {'bold': True, 'color': GREEN}), ('잠금 = DynamoDB · 캐시 = Redis · 데이터 = RDS → 어느 서버가 받아도 같은 결과', {})]], size=22)

# ================================================================= 13 security
s = new('보안: 비밀번호는 해시, DB 접속 정보는 Secrets Manager', '''[8:00 · 35초]
고객 예약 비밀번호와 직원 PIN은 그대로 저장하지 않고 PBKDF2-SHA256으로 10만 번 해시해서 저장합니다. 비교도 시간 차이로 새지 않게 compare_digest를 씁니다.
5번 틀리면 10분 동안 잠깁니다.
DB 비밀번호는 코드나 설정 파일에 없고, 서버와 Lambda가 시작할 때 Secrets Manager에서 읽어 옵니다. 권한은 Learner Lab의 LabRole로 받아서 액세스 키도 코드에 없습니다.
RDS와 Lambda는 프라이빗 서브넷에 있어서 인터넷에서 직접 접근할 수 없습니다.''')
b = code(s, 70, 140, [
    'def hash_pin(pin, salt=None):',
    '    salt = salt or secrets.token_hex(8)',
    '!    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000)',
    '    return f"{salt}${digest.hex()}"',
    '',
    'def verify_pin(pin, stored):',
    '!    return hmac.compare_digest(hash_pin(pin, salt), stored)',
], title='app/passwords.py', size=17)
cap(s, 70, b[1] + b[3] + 10, 760, 'PBKDF2-SHA256 10만 회 + 솔트, 5번 틀리면 10분 잠금', size=19)
b = code(s, 70, 520, [
    'client = boto3.client("secretsmanager", region_name=region)',
    '!value = client.get_secret_value(SecretId=secret_id)',
    'return json.loads(value["SecretString"])      # host, username, password',
], title='app/config.py  (Secrets Manager)', size=17)
cap(s, 70, b[1] + b[3] + 10, 760, 'DB 비밀번호는 코드·설정 파일에 없음, 권한은 IAM LabRole', size=19)
text(s, 1000, 160, 540, 600, [[('네트워크', {'bold': True, 'color': GREEN, 'size': 24})],
                             [('RDS · Lambda는 프라이빗 서브넷', {})], [('앱 서버만 RDS 3306 접근 (보안 그룹)', {'color': MUTED})], [''],
                             [('파일', {'bold': True, 'color': GREEN, 'size': 24})],
                             [('S3 버킷 전부 비공개', {})], [('업로드는 허가증, 보기는 서명 URL', {'color': MUTED})], [''],
                             [('직원 권한', {'bold': True, 'color': GREEN, 'size': 24})],
                             [('프런트 · 매니저 · 관리자 3단계', {})]], size=21, spacing=1.35)

# ================================================================= 14 console evidence
CONSOLE = [('dynamodb-lock.png', 'DynamoDB 잠금 항목', ['DynamoDB → 테이블 → golf-teetime-locks', '→ 항목 탐색 (예약 직후, lock_key · expires_at 보이게)']),
           ('sqs-dlq.png', 'SQS 대기열 + DLQ', ['SQS → 대기열 목록', '(golf-booking-queue · golf-booking-dlq, DLQ 메시지 1)']),
           ('sns-subscriptions.png', 'SNS 구독 → Lambda', ['SNS → 주제 → golf-notifications', '→ 구독 탭 (프로토콜 lambda, 확인됨)']),
           ('cloudwatch-alarm.png', 'CloudWatch 경보', ['CloudWatch → 경보 → golf-dlq-not-empty', '(상태 경보 중, 작업 SNS golf-alerts)'])]
# 콘솔 캡처가 하나도 없으면 이 장은 만들지 않음 (빈칸 방지)
if any(os.path.exists(A('aws', c[0])) for c in CONSOLE):
    s = new('AWS 콘솔에서 확인', '''[8:35 · 25초]
    지금까지 본 리소스가 실제 AWS 콘솔에 있는 모습입니다. DynamoDB 잠금 항목, SQS 대기열과 DLQ, SNS 구독, CloudWatch 경보.
    (콘솔 캡처가 아직 없으면 이 장은 숨기거나 삭제하세요. 캡처 방법: Learner Lab 켜고 AWS 콘솔 → 아래 위치 → Win+Shift+S로 캡처 → assets/aws/에 같은 이름으로 저장 → python tools/build_codeflow.py 다시 실행. 계정 ID 12자리와 ARN은 가리기.)''')
    for i, (fn, label, steps) in enumerate(CONSOLE):
        x, y = 70 + (i % 2) * 740, 130 + (i // 2) * 350
        path = A('aws', fn)
        if os.path.exists(path):
            pic(s, path, x, y, 720, 290)
            cap(s, x, y + 300, 720, label, size=18, color=MUTED)
        else:
            placeholder(s, x, y, 720, 320, fn, [label] + steps)

# ================================================================= 15 summary
s = new('정리', '''[9:00 · 40초]
정리하면, 요청 하나가 이렇게 흘렀습니다. [표를 왼쪽에서 오른쪽으로]
조회는 Redis 캐시로 빠르게, 예약은 DynamoDB 조건부 쓰기와 RDS 조건부 UPDATE로 정확하게, 확정과 알림은 SQS·Lambda·SNS로 비동기로,
파일과 일정은 S3 이벤트와 EventBridge로, 서버는 ALB와 Auto Scaling으로 끊기지 않게 만들었습니다.
실제 AWS에서 자동 테스트 58개 통과, 동시 예약 중복 0건, 켜 둔 동안 비용은 시간당 약 5센트였습니다.
한계는 Learner Lab 권한 때문에 RDS가 한 가용 영역이고 CloudFront를 만들지 못한 점입니다. 감사합니다.''')
rows = [('조회', 'EC2 → Redis (MISS면 RDS)', '캐시로 빠르게'),
        ('예약', 'DynamoDB 조건부 쓰기 → RDS 조건부 UPDATE → SQS', '잠금과 큐로 정확하게'),
        ('확정 · 알림', 'Lambda booking_worker → RDS → SNS → Lambda notify_worker', '비동기, 유휴 비용 0'),
        ('실패', 'SQS 3회 재시도 → DLQ → CloudWatch 경보 → SNS', '유실 0, 바로 알림'),
        ('파일 · 일정', 'S3 → Lambda → Rekognition  /  EventBridge → Lambda', '이벤트로 느슨하게'),
        ('서버', 'ALB 헬스 체크 + Auto Scaling, AZ 2개', '1대가 죽어도 계속')]
for i, (a, b_, c_) in enumerate(rows):
    y = 130 + i * 82
    rect(s, 70, y, 1460, 72, RGBColor(0xF3, 0xF5, 0xF9) if i % 2 == 0 else WHITE)
    text(s, 95, y, 200, 72, a, size=23, bold=True, color=GREEN, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 300, y, 900, 72, b_, size=21, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 1220, y, 300, 72, c_, size=21, color=ARROW, bold=True, anchor=MSO_ANCHOR.MIDDLE)
stats = [('58/58', '실제 AWS 자동 테스트'), ('0건', '동시 예약 10건 중 중복'), ('$0.05', '켜 둔 동안 시간당'), ('18종', 'AWS 서비스')]
for i, (big, small) in enumerate(stats):
    x = 70 + i * 372
    text(s, x, 650, 350, 70, big, size=50, bold=True, color=GREEN)
    text(s, x, 725, 350, 40, small, size=20, color=MUTED)
text(s, 70, 800, 1460, 50, '한계: Learner Lab 권한으로 RDS 단일 AZ · CloudFront 미생성 · NAT와 Redis를 EC2 한 대가 겸함(비용 절충)', size=18, color=MUTED)

# fade transitions
for sl in prs.slides:
    tr = etree.SubElement(sl._element, qn('p:transition')); tr.set('spd', 'med')
    etree.SubElement(tr, qn('p:fade'))
    clr = sl._element.find(qn('p:clrMapOvr'))
    if clr is not None:
        clr.addnext(tr)

out = os.path.join(ROOT, 'slides_codeflow.pptx')
prs.save(out)
print('saved', out, len(prs.slides), 'slides')
