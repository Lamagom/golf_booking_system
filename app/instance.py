"""이 응답을 처리한 서버 식별 (Elastic Beanstalk/ASG에서 요청이 AZ 2개로 나뉘는지 시연용).

AWS 모드에서만 EC2 메타데이터(IMDSv2)를 시작 시 1회 조회합니다. 로컬은 호스트 이름.
"""
import logging
import os
import socket
import urllib.request
from functools import lru_cache

from .config import settings

log = logging.getLogger("golf.instance")
IMDS = "http://169.254.169.254/latest"


def _imds(path: str, token: str) -> str:
    req = urllib.request.Request(f"{IMDS}/{path}", headers={"X-aws-ec2-metadata-token": token})
    with urllib.request.urlopen(req, timeout=0.5) as res:
        return res.read().decode()


@lru_cache(maxsize=1)
def served_by() -> dict:
    """{"instance_id", "az", "label"}. 메타데이터를 못 읽으면 호스트 이름으로 대체."""
    if os.environ.get("SERVED_BY"):   # 로컬에서 서버 여러 대를 띄워 검증할 때 이름 지정 (예: "web-a (az-a)")
        label = os.environ["SERVED_BY"]
        return {"instance_id": label.split(" ")[0], "az": "local", "label": label}
    if settings.APP_ENV == "aws":
        try:
            req = urllib.request.Request(f"{IMDS}/api/token", method="PUT",
                                         headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"})
            with urllib.request.urlopen(req, timeout=0.5) as res:
                token = res.read().decode()
            iid = _imds("meta-data/instance-id", token)
            az = _imds("meta-data/placement/availability-zone", token)
            return {"instance_id": iid, "az": az, "label": f"{iid} ({az})"}
        except Exception as exc:  # EC2가 아니거나 IMDS 차단
            log.warning("EC2 메타데이터 조회 실패: %s", exc)
    host = socket.gethostname()
    return {"instance_id": host, "az": "local", "label": f"{host} (local)"}
