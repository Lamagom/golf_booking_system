"""지표 어댑터: 로그 / CloudWatch PutMetricData(EC2) / Embedded Metric Format(Lambda, 권한 불필요)."""
import json
import logging
import queue
import threading
import time
from collections import defaultdict
from typing import Any

from .base import MetricsAdapter

log = logging.getLogger("golf.metrics")


class LocalMetricsAdapter(MetricsAdapter):
    def __init__(self):
        self._data: dict[str, float] = defaultdict(float)
        self._lock = threading.Lock()

    def put(self, name: str, value: float = 1.0, unit: str = "Count", **dimensions: str) -> None:
        with self._lock:
            self._data[name] += value
        log.debug("metric %s=%s %s", name, value, dimensions)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return dict(self._data)


class CloudWatchMetricsAdapter(LocalMetricsAdapter):
    """요청 지연을 막기 위해 백그라운드 스레드에서 묶어서 전송."""

    def __init__(self, namespace: str, region: str):
        super().__init__()
        import boto3

        self.namespace = namespace
        self.cw = boto3.client("cloudwatch", region_name=region)
        self._q: "queue.Queue[dict[str, Any]]" = queue.Queue()
        threading.Thread(target=self._run, name="cw-metrics", daemon=True).start()

    def put(self, name: str, value: float = 1.0, unit: str = "Count", **dimensions: str) -> None:
        super().put(name, value, unit, **dimensions)
        self._q.put({"MetricName": name, "Value": value, "Unit": unit,
                     "Dimensions": [{"Name": "Service", "Value": "api"}] +
                                   [{"Name": k, "Value": str(v)} for k, v in dimensions.items()]})

    def _run(self) -> None:
        while True:
            batch = [self._q.get()]
            time.sleep(2)
            while not self._q.empty() and len(batch) < 20:
                batch.append(self._q.get())
            try:
                self.cw.put_metric_data(Namespace=self.namespace, MetricData=batch)
            except Exception as exc:
                log.warning("put_metric_data 실패: %s", exc)


class EMFMetricsAdapter(LocalMetricsAdapter):
    """Lambda: 표준 출력에 EMF JSON을 쓰면 CloudWatch Logs가 지표로 변환 (PutMetricData 권한 불필요)."""

    def __init__(self, namespace: str, service: str = "lambda"):
        super().__init__()
        self.namespace = namespace
        self.service = service

    def put(self, name: str, value: float = 1.0, unit: str = "Count", **dimensions: str) -> None:
        super().put(name, value, unit, **dimensions)
        dims = {"Service": self.service, **{k: str(v) for k, v in dimensions.items()}}
        print(json.dumps({
            "_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
                "Namespace": self.namespace, "Dimensions": [list(dims.keys())],
                "Metrics": [{"Name": name, "Unit": unit}]}]},
            name: value, **dims,
        }))
