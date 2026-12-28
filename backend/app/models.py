import re

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictFloat, StrictBool, StrictStr, field_validator, model_validator

Value = StrictBool | StrictInt | StrictFloat | StrictStr
TEST_OWNER_ID = "00000000-0000-4000-8000-000000000001"


def same_value(left, right):
    if type(left) in {int, float} and type(right) in {int, float}:
        return left == right
    return type(left) is type(right) and left == right


class Channel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    label: str = Field(min_length=1, max_length=80)
    direction: Literal["input", "output"]
    type: Literal["boolean", "integer", "number", "string", "enum"]
    unit: str | None = Field(default=None, max_length=24)
    minimum: float | int | None = None
    maximum: float | int | None = None
    options: list[str] = Field(default_factory=list, max_length=32)
    max_length: int = Field(default=256, ge=1, le=1024)

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Minimum exceeds maximum")
        if self.type == "enum" and (not self.options or len(self.options) != len(set(self.options))):
            raise ValueError("Enum options must be nonempty and unique")
        if any(len(option) > 256 for option in self.options):
            raise ValueError("Enum option is too long")
        return self

    def accepts(self, value):
        if self.type == "boolean":
            return type(value) is bool
        if self.type in {"integer", "number"}:
            if type(value) not in ({int} if self.type == "integer" else {int, float}):
                return False
            return (self.minimum is None or value >= self.minimum) and (self.maximum is None or value <= self.maximum)
        if type(value) is not str or len(value) > self.max_length:
            return False
        return self.type != "enum" or value in self.options


class Capabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    board: str = Field(min_length=1, max_length=80)
    firmware: str = Field(min_length=1, max_length=80)
    channels: dict[str, Channel] = Field(default_factory=dict, max_length=64)
    specifications: dict[str, Value] = Field(default_factory=dict, max_length=32)

    @field_validator("channels", "specifications")
    @classmethod
    def keys(cls, value):
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) for key in value):
            raise ValueError("Invalid capability key")
        return value


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    ts: int = Field(gt=0)
    capabilities: Capabilities


class Member(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    role: Literal["viewer", "controller"]


class Acknowledgment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    command_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    target: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    state: Value
    result: Literal["applied", "expired", "rejected", "failed"]


class Telemetry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    device_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    ts: int = Field(gt=0)
    data: dict[str, Value] = Field(default_factory=dict, max_length=64)
    ack: Acknowledgment | None = None

    @field_validator("data")
    @classmethod
    def valid_channels(cls, value):
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) for key in value):
            raise ValueError("Invalid channel name")
        return value


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    target: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    state: Value
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{36}$")


class NewDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    board: str = Field(default="esp", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_. -]+$")
    device_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @field_validator("name")
    @classmethod
    def trimmed(cls, value):
        if not value.strip():
            raise ValueError("Give your device a name")
        return value.strip()


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(pattern=r"^esp(?:32)?_[a-f0-9]{20}$")
    token: str = Field(min_length=40, max_length=128)
