"""Read-only Prometheus source. Only allowlisted metrics of catalogued services are requested."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from opspilot.catalog import Catalog
from opspilot.schemas.telemetry import METRICS

MAX_BYTES = 20 * 1024 * 1024
SUFFIXES = {"_bucket": "bucket", "_count": "count", "_sum": "sum"}


class SourceUnavailable(RuntimeError):
    """The source gave no usable answer. Callers must not read this as zero traffic."""


class PrometheusClient:
    def __init__(
        self, base_url: str, catalog: Catalog, timeout: float = 5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:  # fmt: skip
        url = urlsplit(base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.username:
            raise ValueError("PROMETHEUS_URL must be a plain http(s) address without credentials")
        self.catalog = catalog
        self.metrics = sorted({x for s in catalog.services for x in s.expected_metrics} | {"dependency_requests_total"})  # fmt: skip
        self._http = httpx.Client(
            base_url=base_url, timeout=timeout, transport=transport, follow_redirects=False
        )

    def close(self) -> None:
        self._http.close()

    def _names(self, metric: str) -> list[str]:
        if METRICS[metric].kind == "histogram":
            return [metric + s for s in SUFFIXES]
        return [metric]

    def samples(self, end: datetime, seconds: int) -> list[dict[str, Any]]:
        """Raw stored samples in (end - seconds, end], with their original timestamps."""
        services = "|".join(self.catalog.ids)
        out = []
        for metric in self.metrics:
            for name in self._names(metric):
                query = f'{name}{{service=~"{services}"}}[{seconds}s]'
                for series in self._query(query, end):
                    out += self._convert(metric, name, series)
        return out

    def _query(self, query: str, end: datetime) -> list[Any]:
        try:
            form = {"query": query, "time": f"{end.timestamp():.3f}"}
            with self._http.stream("POST", "/api/v1/query", data=form) as r:
                if r.status_code != 200:
                    raise SourceUnavailable(f"Prometheus answered {r.status_code}")
                body = b""
                for part in r.iter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        raise SourceUnavailable("Prometheus answer is too large")
            data = json.loads(body)
            if data["status"] != "success" or data["data"]["resultType"] != "matrix":
                raise SourceUnavailable("Prometheus rejected the query")
            result: list[Any] = data["data"]["result"]
            return result
        except httpx.HTTPError as exc:
            raise SourceUnavailable(type(exc).__name__) from None
        except (ValueError, KeyError, TypeError):
            raise SourceUnavailable("Prometheus answer was not understood") from None

    def _convert(self, metric: str, name: str, series: Any) -> list[dict[str, Any]]:
        labels = {k: str(v) for k, v in series["metric"].items() if k != "__name__"}
        service = labels.pop("service", "")
        if service not in self.catalog.ids:
            return []
        le = labels.pop("le", None)
        if le is not None and math.isinf(float(le)):
            return []  # identical to the _count series
        d = METRICS[metric]
        statistic = SUFFIXES[name.removeprefix(metric)] if d.kind == "histogram" else d.kind
        # job and instance stay part of the identity, but are not stored as labels
        identity = json.dumps([name, service, le, sorted(labels.items())])
        rows = []
        for t, v in series["values"]:
            value = float(v)
            if not math.isfinite(value):
                continue
            key = hashlib.sha256(f"{identity}|{float(t):.3f}".encode()).hexdigest()[:32]
            rows.append(
                {
                    "sample_id": f"p-{key}", "service": service, "time": float(t),
                    "metric": metric, "statistic": statistic, "unit": d.unit, "value": value,
                    "labels": labels, "bucket_le": None if le is None else float(le),
                }
            )  # fmt: skip
        return rows
