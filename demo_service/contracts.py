from pydantic import Field

from nexus.models import StrictModel


class RestoreRequest(StrictModel):
    fault_id: str = Field(min_length=1, max_length=64)
    boot_id: str = Field(min_length=1, max_length=64)
