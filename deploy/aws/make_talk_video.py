#!/usr/bin/env python3
"""Build the full narrated presentation video (slides + Korean TTS + recorded demo).

Run in AWS CloudShell (Edge TTS needs internet access to Microsoft's TTS service):

    pip3 install -q --user edge-tts imageio-ffmpeg
    python3 make_talk_video.py                 # -> ~/talk/talk.mp4, uploaded to S3, prints a link

Inputs (downloaded from GitHub at --ref, or read from --local DIR):
    slides/assets/talk/talk.json   list of {"id","img","text","hold"?} or {"id","video"}
    slides/assets/talk/sNN.png     1600x900 slide frames
    slides/assets/video/demo.mp4   recorded live demo (has its own narration)

Options:
    --fake-tts   silent audio sized from text length (offline pipeline test)
    --no-upload  skip the S3 upload
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = "Lamagom/golf_booking_system"
VOICE = "ko-KR-SunHiNeural"
RATE = "+5%"
W, H, FPS = 1600, 900, 25
LEAD, TAIL = 0.4, 0.7
VENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", str(FPS), "-video_track_timescale", "12800"]
AENC = ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        p = shutil.which("ffmpeg")
        if not p:
            sys.exit("ffmpeg not found: pip3 install --user imageio-ffmpeg")
        return p


FF = ffmpeg_exe()


def run(args):
    r = subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y"] + args,
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("ffmpeg failed: " + " ".join(args[-3:]) + "\n" + r.stderr[-2000:])


def duration(path):
    r = subprocess.run([FF, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if not m:
        sys.exit("cannot read duration: %s" % path)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def fetch(rel, dest, ref, local):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    if local:
        shutil.copy(Path(local) / rel, dest)
    else:
        url = "https://raw.githubusercontent.com/%s/%s/%s" % (REPO, ref, rel)
        for i in range(4):
            try:
                urllib.request.urlretrieve(url, dest)
                break
            except Exception as e:
                if i == 3:
                    sys.exit("download failed %s: %s" % (url, e))
    return dest


async def tts_all(items, adir, rate):
    import edge_tts
    for it in items:
        out = adir / ("%s.mp3" % it["id"])
        if out.exists() and out.stat().st_size > 1000:
            continue
        for i in range(4):
            try:
                await edge_tts.Communicate(it["text"], VOICE, rate=rate).save(str(out))
                break
            except Exception as e:
                print("  tts retry %s (%s)" % (it["id"], e))
                await asyncio.sleep(2 + i * 2)
        else:
            sys.exit("TTS failed for %s" % it["id"])
        print("  voice %s  %.1fs" % (it["id"], duration(out)))


def fake_tts(items, adir):
    for it in items:
        out = adir / ("%s.m4a" % it["id"])
        secs = max(2.0, len(it["text"]) / 7.0)
        run(["-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "%.2f" % secs, "-c:a", "aac", str(out)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--local", help="repo root to read inputs from instead of GitHub")
    ap.add_argument("--out", default=str(Path.home() / "talk"))
    ap.add_argument("--fake-tts", action="store_true")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--rate", default=RATE, help="voice speed, e.g. +5%%, +12%%")
    a = ap.parse_args()

    work = Path(a.out)
    src, adir, sdir = work / "src", work / ("audio" + a.rate.replace("%", "")), work / "seg"
    for d in (src, adir, sdir):
        d.mkdir(parents=True, exist_ok=True)

    print("1/4 inputs (%s)" % (a.local or "github@" + a.ref))
    talk = json.loads(fetch("slides/assets/talk/talk.json", src / "talk.json", a.ref, a.local).read_text("utf-8"))
    for it in talk:
        if "img" in it:
            fetch("slides/assets/talk/" + it["img"], src / it["img"], a.ref, a.local)
        else:
            fetch("slides/assets/video/" + it["video"], src / it["video"], a.ref, a.local)

    speech = [it for it in talk if "img" in it]
    print("2/4 voice (%d parts)%s" % (len(speech), " [fake]" if a.fake_tts else ""))
    if a.fake_tts:
        fake_tts(speech, adir)
    else:
        asyncio.run(tts_all(speech, adir, a.rate))

    print("3/4 segments")
    segs = []
    for n, it in enumerate(talk):
        seg = sdir / ("%02d_%s.mp4" % (n, it["id"]))
        if "img" in it:
            au = adir / ("%s.%s" % (it["id"], "m4a" if a.fake_tts else "mp3"))
            total = LEAD + duration(au) + TAIL + float(it.get("hold", 0))
            run(["-loop", "1", "-framerate", str(FPS), "-i", str(src / it["img"]), "-i", str(au),
                 "-filter_complex",
                 "[0:v]scale=%d:%d,setsar=1,format=yuv420p[v];"
                 "[1:a]aresample=48000,aformat=channel_layouts=stereo,adelay=%d:all=1,apad[a]" % (W, H, int(LEAD * 1000)),
                 "-map", "[v]", "-map", "[a]", "-t", "%.3f" % total] + VENC + AENC + [str(seg)])
        else:
            run(["-i", str(src / it["video"]),
                 "-vf", "scale=%d:%d,setsar=1,fps=%d,format=yuv420p" % (W, H, FPS),
                 "-af", "aresample=48000,aformat=channel_layouts=stereo"] + VENC + AENC + [str(seg)])
        segs.append(seg)
        print("  %-5s %6.1fs" % (it["id"], duration(seg)))

    print("4/4 join")
    lst = work / "list.txt"
    lst.write_text("".join("file '%s'\n" % s.resolve() for s in segs))
    final = work / "talk.mp4"
    run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(final)])
    secs = duration(final)
    print("done: %s  %d:%02d  %.1f MB" % (final, secs // 60, secs % 60, final.stat().st_size / 1e6))
    if secs > 600:
        print("NOTE: longer than 10:00. Faster voice: python3 make_talk_video.py --rate +15%")

    if a.no_upload or a.fake_tts:
        return
    import boto3
    acct = boto3.client("sts").get_caller_identity()["Account"]
    bucket = "golf-deploy-%s" % acct
    s3 = boto3.client("s3")
    s3.upload_file(str(final), bucket, "preview/talk.mp4", ExtraArgs={"ContentType": "video/mp4"})
    url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": "preview/talk.mp4"},
                                    ExpiresIn=6 * 3600)
    print("uploaded: s3://%s/preview/talk.mp4" % bucket)
    print("LINK (6h):")
    print(url)


if __name__ == "__main__":
    main()
