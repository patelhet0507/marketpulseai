"""Shared schema helpers."""

from __future__ import annotations

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")

DataMode = Literal["live", "demo", "mixed"]


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int
    data_mode: DataMode = "live"


class Message(BaseModel):
    detail: str


class HealthStatus(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    database: str
    timestamp: str
    demo_mode: bool


class DataModeInfo(BaseModel):
    data_mode: DataMode
    synthetic_count: int = 0
    warning: str | None = None
