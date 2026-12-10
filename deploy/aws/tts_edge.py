"""narration.json 대본을 Microsoft Edge 온라인 음성(ko-KR-SunHiNeural)으로 mp3 로 만들어 S3 에 올립니다 (CloudShell 에서 실행).
Learner Lab 은 Polly 권한이 없어 대신 사용합니다. 대본 문장이 Microsoft 음성 서비스로 전송됩니다.

  pip3 install -q edge-tts && python3 deploy/aws/tts_edge.py
"""
import asyncio
import json
import zipfile
from pathlib import Path

import boto3
import edge_tts

HERE = Path(__file__).resolve().parent
items = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
out = Path.home() / "narration"
out.mkdir(exist_ok=True)


async def main():
    for it in items:
        await edge_tts.Communicate(it["text"], "ko-KR-SunHiNeural", rate="+5%").save(str(out / f"{it['id']}.mp3"))
        print("ok", it["id"])

asyncio.run(main())
z = Path.home() / "narration.zip"
with zipfile.ZipFile(z, "w") as f:
    for p in sorted(out.glob("*.mp3")):
        f.write(p, p.name)
    f.write(HERE / "narration.json", "narration.json")
acct = boto3.client("sts").get_caller_identity()["Account"]
boto3.client("s3").upload_file(str(z), f"golf-deploy-{acct}", "preview/narration.zip")
print(f"업로드: s3://golf-deploy-{acct}/preview/narration.zip ({z.stat().st_size // 1024} KB)")
