"""시연 영상 자동 녹화 (CloudShell에서 실행, 화면 없는 Chromium + Playwright 비디오).

  pip3 install playwright && PLAYWRIGHT_BROWSERS_PATH=/tmp/pw python3 -m playwright install chromium-headless-shell
  PLAYWRIGHT_BROWSERS_PATH=/tmp/pw python3 deploy/aws/record_demo.py [--url http://<EB 주소>] [--no-failover]

발표 슬라이드(/present/)의 LIVE ①~⑤ 버튼을 차례로 누르고, 이어서 클라우드 흐름 창에서
⑥ 서버 1대 강제 종료 → 남은 서버가 계속 처리 → Auto Scaling 새 서버, ⑦ DLQ 경보 → SNS → Lambda 를 찍습니다.
화면 아래에 자막을 넣어 녹화하고 ~/demo.webm 으로 저장합니다 (mp4 변환은 ffmpeg 있는 PC에서).
⑥은 golf-api-full(ALB, 서버 2대) 환경이 있을 때만 서버를 끕니다.
"""
import argparse
import asyncio
import json
import shutil
import threading
import time
from pathlib import Path

import boto3
from playwright.async_api import async_playwright

STATE = json.loads((Path.home() / ".golf-mini-state.json").read_text())
W, H = 1600, 900

CAP_JS = """([title, text]) => {
  let b = document.getElementById('__cap');
  if (!b) {
    b = document.createElement('div'); b.id = '__cap';
    b.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:2147483647;padding:14px 28px 16px;' +
      'background:rgba(10,20,15,.86);color:#fff;font:600 22px/1.45 "Noto Sans KR","Malgun Gothic",sans-serif;pointer-events:none';
    document.documentElement.appendChild(b);
  }
  b.innerHTML = (title ? '<div style="font-size:15px;color:#8fd3a8;margin-bottom:3px">' + title + '</div>' : '') + text;
}"""

WATCH_JS = """() => {
  if (window.__watch) return;
  const box = document.createElement('div'); box.id = '__watch';
  box.style.cssText = 'position:fixed;right:16px;top:70px;width:430px;z-index:2147483646;background:#0f2219;color:#e6f3ea;' +
    'border:1px solid #2e5a43;border-radius:10px;padding:10px 12px;font:13px/1.5 ui-monospace,Consolas,monospace;box-shadow:0 6px 20px rgba(0,0,0,.4)';
  box.innerHTML = '<div style="font:700 14px sans-serif;margin-bottom:6px">ALB 요청 분산 (0.7초마다 /api/health)</div><div id="__wsum"></div><div id="__wlog"></div>';
  document.documentElement.appendChild(box);
  const seen = {}; const lines = [];
  window.__watch = setInterval(async () => {
    const t = new Date().toTimeString().slice(0, 8); let line;
    try {
      const r = await fetch('/api/health', {cache: 'no-store'}); const d = await r.json();
      const s = d.served_by || {}; const id = (s.instance_id || s.host || '?'); const az = s.az || s.availability_zone || '';
      seen[id] = (seen[id] || 0) + 1; line = '<span style="color:#8fd3a8">' + t + '  200  ' + id + ' ' + az + '</span>';
      if (!r.ok) line = '<span style="color:#ff8a80">' + t + '  ' + r.status + '</span>';
    } catch (e) { line = '<span style="color:#ff8a80">' + t + '  연결 실패</span>'; }
    lines.unshift(line); lines.length = Math.min(lines.length, 12);
    document.getElementById('__wlog').innerHTML = lines.join('<br>');
    document.getElementById('__wsum').innerHTML = Object.entries(seen).map(([k, v]) => k + ' : ' + v + '회').join('<br>') + '<hr style="border-color:#2e5a43">';
    fetch('/api/tee-times?play_date=' + new Date(Date.now() + 86400000).toISOString().slice(0, 10), {cache: 'no-store'}).catch(() => {});
  }, 700);
}"""


def title_html(main, sub):
    return f"""<html><body style="margin:0;background:#0f2219;color:#fff;display:flex;align-items:center;justify-content:center;height:100vh;
      font-family:'Noto Sans KR','Malgun Gothic',sans-serif"><div style="text-align:center"><div style="font-size:56px;font-weight:800">{main}</div>
      <div style="font-size:26px;color:#8fd3a8;margin-top:18px">{sub}</div></div></body></html>"""


async def cap(page, title, text):
    await page.evaluate(CAP_JS, [title, text])


async def run_act(page, act, max_wait=120):
    btn = page.locator(f".slide.active [data-act='{act}']")
    await btn.click()
    await page.wait_for_timeout(1500)
    t0 = time.time()
    while time.time() - t0 < max_wait:
        if not await btn.evaluate("b => b.classList.contains('running')"):
            break
        await page.wait_for_timeout(500)
    await page.wait_for_timeout(3500)


def kill_one(log):
    eb = boto3.client("elasticbeanstalk", region_name="us-east-1")
    ec2 = boto3.client("ec2", region_name="us-east-1")
    ids = [i["Id"] for i in eb.describe_environment_resources(EnvironmentName="golf-api-full")["EnvironmentResources"]["Instances"]]
    if len(ids) < 2:
        log("서버가 2대가 아니라 장애 장면 건너뜀")
        return None
    ec2.terminate_instances(InstanceIds=[ids[0]])
    log(f"EC2 {ids[0]} 종료 요청")
    return ids[0]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=f"http://{STATE['cname_prefix']}.us-east-1.elasticbeanstalk.com")
    ap.add_argument("--no-failover", action="store_true")
    a = ap.parse_args()
    url = a.url.rstrip("/")
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)
    out = Path("/tmp/rec"); shutil.rmtree(out, ignore_errors=True)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": W, "height": H}, record_video_dir=str(out), record_video_size={"width": W, "height": H},
                                  locale="ko-KR", timezone_id="Asia/Seoul")
        page = await ctx.new_page()

        await page.set_content(title_html("연암 CC 골프장 운영시스템", "AWS 연계 실시간 시연 · 실제 AWS(us-east-1)에서 녹화"))
        await page.wait_for_timeout(4000)

        log("① 조회 캐시")
        await page.goto(url + "/present/#6"); await page.wait_for_timeout(6000)
        await page.request.delete(url + "/api/admin/cloud-events", headers={"Authorization": "Bearer " + await page.evaluate("sessionStorage.getItem('staff_token')")})
        await cap(page, "LIVE ① 조회 캐시 · ALB → EC2 2대 → ElastiCache 역할의 Redis → RDS",
                  "같은 날짜를 두 번 조회합니다. 첫 번째는 Redis에 없어 RDS까지 가고(MISS), 두 번째는 Redis에서 바로 응답합니다(HIT).")
        await page.wait_for_timeout(2500); await run_act(page, "cache")
        await cap(page, "LIVE ① 결과", "오른쪽 흐름 창: MISS → RDS 조회 → 캐시 저장, 다음 요청은 HIT. 요청을 받은 서버(EC2)가 두 가용 영역으로 나뉩니다.")
        await page.wait_for_timeout(4000)

        log("② 동시 예약")
        await page.keyboard.press("ArrowRight"); await page.wait_for_timeout(2500)
        await cap(page, "LIVE ② 동시 예약 10건 · DynamoDB → RDS → SQS → Lambda → SNS → Lambda",
                  "10명이 같은 티타임을 동시에 예약합니다. DynamoDB 조건부 쓰기가 1건만 통과시키고 9건은 거절합니다.")
        await page.wait_for_timeout(2000); await run_act(page, "race")
        await cap(page, "LIVE ② 결과", "API는 SQS에 넣고 바로 응답 → Lambda booking_worker가 확정 → SNS → Lambda notify_worker가 문자 전달 기록. 1초 안쪽에 끝납니다.")
        await page.wait_for_timeout(6000)

        log("③ 스코어카드 OCR")
        await page.keyboard.press("ArrowRight"); await page.wait_for_timeout(2500)
        await cap(page, "LIVE ③ 스코어카드 · S3 → Lambda → Rekognition → RDS",
                  "서버는 업로드 허가(Presigned POST)만 주고, 브라우저가 S3에 직접 올립니다. S3 이벤트가 Lambda를 깨워 Rekognition이 점수를 읽습니다.")
        await page.wait_for_timeout(2000); await run_act(page, "ocr", 90)
        await cap(page, "LIVE ③ 결과", "S3 객체 생성 → λ score_ocr_worker → Rekognition 글자 인식 → 18홀 점수 저장 → SNS 알림.")
        await page.wait_for_timeout(6000)

        log("④ DLQ")
        await page.keyboard.press("ArrowRight"); await page.wait_for_timeout(2500)
        await cap(page, "LIVE ④ 실패 격리 · SQS 재시도 → DLQ",
                  "일부러 실패하는 예약을 넣습니다. SQS가 20초 간격으로 다시 보내고, 3번 실패하면 DLQ로 격리합니다. 결과는 마지막 장면에서 봅니다.")
        await page.wait_for_timeout(2000); await run_act(page, "dlq", 25)
        await page.wait_for_timeout(3000)

        log("⑤ 배치")
        await page.keyboard.press("ArrowRight"); await page.wait_for_timeout(2500)
        await cap(page, "LIVE ⑤ 스케줄 배치 · EventBridge Scheduler → Lambda",
                  "티 오픈·전날 안내 문자·자동 노쇼 처리를 EventBridge가 정해진 시각에 Lambda로 실행합니다. 지금은 같은 Lambda를 바로 불러 봅니다.")
        await page.wait_for_timeout(2000); await run_act(page, "batch", 60)
        await page.wait_for_timeout(5000)

        await page.goto(url + "/cloud.html"); await page.wait_for_timeout(3000)
        await page.evaluate(WATCH_JS)
        if not a.no_failover:
            log("⑥ 서버 장애")
            await cap(page, "⑥ 서버 1대 장애 → 자동 복구 · ALB + Auto Scaling (2개 가용 영역)",
                      "오른쪽 위 상자: 0.7초마다 보낸 요청을 어느 서버가 받았는지. 지금은 두 서버가 나눠 받습니다.")
            await page.wait_for_timeout(9000)
            killed = await asyncio.to_thread(kill_one, log)
            await cap(page, "⑥ 서버 1대 강제 종료", f"EC2 {killed or ''} 를 지금 강제로 종료했습니다. ALB 상태 검사가 이를 알아채면 남은 서버로만 보냅니다.")
            await page.wait_for_timeout(25000)
            await cap(page, "⑥ 결과", "남은 서버 한 대가 모든 요청을 처리하고, 흐름 창의 조회도 계속 성공합니다. 그사이 Auto Scaling이 새 서버를 띄웁니다(3~5분).")
            await page.wait_for_timeout(20000)

        log("⑦ DLQ 경보")
        await cap(page, "⑦ 관제 · DLQ → CloudWatch 경보 → SNS → Lambda",
                  "④에서 넣은 실패 메시지가 DLQ에 들어가면 CloudWatch 경보가 울리고, SNS를 거쳐 운영 알람으로 기록됩니다.")
        tok = await page.evaluate("sessionStorage.getItem('staff_token')")
        t0 = time.time(); found = False
        while time.time() - t0 < 240:
            r = await page.request.get(url + "/api/admin/cloud-events?limit=300", headers={"Authorization": "Bearer " + tok})
            try:
                evs = (await r.json()).get("events", [])
            except Exception:
                evs = []
            if any("ALARM" in (e.get("action") or "") for e in evs):
                found = True
                break
            await page.wait_for_timeout(3000)
        log(f"경보 {'수신' if found else '시간 안에 없음'}")
        await page.wait_for_timeout(6000)
        await cap(page, "⑦ 결과", "DLQ 격리 → CloudWatch 경보(ALARM) → SNS golf-alerts → λ notify_worker 가 운영 알람으로 기록했습니다." if found
                  else "DLQ에 격리된 메시지는 CloudWatch 경보로 이어집니다(평가 주기 1~2분).")
        await page.wait_for_timeout(7000)

        await page.set_content(title_html("감사합니다", "EC2 · ALB · Auto Scaling · RDS · Redis · DynamoDB · SQS · Lambda · SNS · S3 · Rekognition · EventBridge · CloudWatch"))
        await page.wait_for_timeout(4000)
        await ctx.close(); await b.close()
    vids = sorted(out.glob("*.webm"))
    dst = Path.home() / "demo.webm"
    shutil.copy(vids[-1], dst)
    log(f"저장: {dst} ({dst.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    asyncio.run(main())
