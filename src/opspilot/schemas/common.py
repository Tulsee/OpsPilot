from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, StringConstraints

from opspilot.timeutil import ensure_utc


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(ensure_utc)]
OpaqueId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")]
ServiceName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
SourceKind = Literal["synthetic_lab", "live_prometheus", "synthetic_isp", "external_dataset"]

__all__ = ["OpaqueId", "ServiceName", "SourceKind", "StrictModel", "UtcDatetime", "datetime"]
