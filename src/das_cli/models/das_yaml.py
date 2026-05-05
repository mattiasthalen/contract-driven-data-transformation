"""DasConfig model — represents the contents of `das.yaml`."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ChangeDetection = Literal["row_hash", "none"]
WriteDisposition = Literal["append", "merge", "replace"]
SchemaContractMode = Literal["evolve", "freeze", "discard_value", "discard_row"]


class TargetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination: str  # any dlt destination name
    credentials: dict[str, Any] = Field(default_factory=dict)


class LandingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bucket_url: str
    credentials: dict[str, Any] = Field(default_factory=dict)


class ContractsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str = "./contracts"


class DatasetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix: str | None = None


class SchemaContractConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tables: SchemaContractMode = "freeze"
    columns: SchemaContractMode = "freeze"
    data_type: SchemaContractMode = "freeze"


class DefaultsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    write_disposition: WriteDisposition = "append"
    change_detection: ChangeDetection = "row_hash"
    schema_contract: SchemaContractConfig = Field(default_factory=SchemaContractConfig)


class DasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: TargetConfig
    landing: LandingConfig
    contracts: ContractsConfig = Field(default_factory=ContractsConfig)
    dataset: DatasetConfig = Field(default_factory=DatasetConfig)
    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
