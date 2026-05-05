"""SourceConfig model — represents the contents of `_source.yml`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceType = Literal["odata", "openapi", "rest", "sql", "filesystem"]
AuthType = Literal["none", "bearer", "basic", "api_key"]
SpecKind = Literal["odata", "openapi", "none"]


class SpecConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: SpecKind
    metadata_url: str | None = None
    swagger_url: str | None = None


class AuthConfig(BaseModel):
    model_config = ConfigDict(extra="allow")  # auth shape varies; allow extras
    type: AuthType = "none"


class OwnershipConfig(BaseModel):
    model_config = ConfigDict(extra="allow")
    team: str | None = None


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: SourceType
    endpoint: str
    spec: SpecConfig = Field(default_factory=lambda: SpecConfig(kind="none"))
    auth: AuthConfig = Field(default_factory=AuthConfig)
    ownership: OwnershipConfig = Field(default_factory=OwnershipConfig)
    # Future: schedule, transport overrides, etc.
