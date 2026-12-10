"""narration.json 의 대본을 Amazon Polly(한국어 신경망 음성 Seoyeon)로 mp3 로 만들어 S3 에 올립니다 (CloudShell 에서 실행).

  python3 deploy/aws/tts_polly.py      # -> ~/narration/*.mp3, ~/narration.zip, s3://golf-deploy-<계정>/preview/narration.zip
"""
import json
import zipfile
from pathlib import Path

import boto3

HERE = Path(__file__).resolve().parent
items = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
polly = boto3.client("polly", region_name="us-east-1")
out = Path.home() / "narration"
out.mkdir(exist_ok=True)
for it in items:
    ssml = f'<speak><prosody rate="105%">{it["text"]}</prosody></speak>'
    r = polly.synthesize_speech(Text=ssml, TextType="ssml", VoiceId="Seoyeon", Engine="neural", OutputFormat="mp3", SampleRate="24000")
    (out / f"{it['id']}.mp3").write_bytes(r["AudioStream"].read())
    print("ok", it["id"], it["text"][:30])
z = Path.home() / "narration.zip"
with zipfile.ZipFile(z, "w") as f:
    for p in sorted(out.glob("*.mp3")):
        f.write(p, p.name)
    f.write(HERE / "narration.json", "narration.json")
acct = boto3.client("sts").get_caller_identity()["Account"]
boto3.client("s3").upload_file(str(z), f"golf-deploy-{acct}", "preview/narration.zip")
print(f"업로드: s3://golf-deploy-{acct}/preview/narration.zip ({z.stat().st_size // 1024} KB)")
