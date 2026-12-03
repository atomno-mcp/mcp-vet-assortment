"""Typed request and accounted-response fields of the delivery API."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ROWS = 100
OperationKey = Annotated[
    str,
    Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$",
        description="Canonical UUIDv4. Reuse only to replay exactly the same API operation.",
    ),
]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class ApiError(ContractModel):
    schema_version: Literal["delivery-error/v1"]
    status: Literal["error"]
    code: Annotated[str, Field(pattern=r"^[a-z_]{1,100}$")]


SOURCE_VERSION = "20261009"
MAX_TEXT_LENGTH = 2048
MAX_ROW_ID_LENGTH = 128

RowText = Annotated[str, Field(max_length=MAX_TEXT_LENGTH)]
RowId = Annotated[str, Field(max_length=MAX_ROW_ID_LENGTH)]


class AssortmentRow(ContractModel):
    registry: Literal["vet", "feed"] = Field(
        description="vet для ветеринарных препаратов, feed для кормовых добавок."
    )
    registration_number: RowText = Field(
        description="Точный регистрационный номер. Пустая строка даёт исход missing_identifier."
    )
    row_id: RowId | None = Field(
        default=None,
        description="Уникальный ID позиции. Если поле опущено, используется номер позиции от 1.",
    )
    name: RowText | None = Field(
        default=None, description="Ваше название для буквального сравнения с найденной записью."
    )
    series: RowText | None = Field(
        default=None, description="Ваша серия для буквального сравнения с найденной записью."
    )
    form: RowText | None = Field(
        default=None, description="Ваша форма для буквального сравнения с найденной записью."
    )

    @field_validator("registration_number", "row_id", "name", "series", "form", mode="before")
    @classmethod
    def _check_text(cls, value: str) -> str:
        if value is None:
            raise ValueError("пропустите необязательное поле или передайте строку")
        if isinstance(value, str) and any(ord(character) < 32 for character in value):
            raise ValueError("строка содержит управляющий символ")
        return value

    @field_validator("row_id")
    @classmethod
    def _check_row_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("указанный row_id должен быть непустым")
        return value


def _check_snapshot_date(value: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("Укажите существующую календарную дату выпуска в формате YYYYMMDD.") from None
    return value


SnapshotVersion = Annotated[str, Field(pattern=r"^[0-9]{8}$"), AfterValidator(_check_snapshot_date)]


class Request(ContractModel):
    schema_version: Literal["vet-delivery-request/v1"] = "vet-delivery-request/v1"
    source_version: SnapshotVersion = Field(
        default=SOURCE_VERSION, description="ID одного выпуска реестров в формате YYYYMMDD."
    )
    assortment: Annotated[
        list[AssortmentRow],
        Field(
            min_length=1,
            max_length=MAX_ROWS,
            description="От 1 до 100 позиций, для каждой укажите её реестр.",
        ),
    ]

    @model_validator(mode="after")
    def _distinct_row_ids(self) -> Request:
        identifiers = [
            row.row_id if row.row_id is not None else str(index)
            for index, row in enumerate(self.assortment, 1)
        ]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("row_id должны быть уникальными с учётом номеров строк по умолчанию")
        return self


class RegistryNames(ContractModel):
    vet: str
    feed: str


class ContractDescription(ContractModel):
    source: str
    source_version: str
    registries: RegistryNames
    required_row_fields: list[str]
    optional_row_fields: list[str]
    max_rows: int
    max_text_length: int
    max_row_id_length: int
    matching: str
    limitations: list[str]
    path: str
    max_body_bytes: int
    requires_api_key_for_query: bool


class EchoedRow(ContractModel):
    form: str | None = None
    name: str | None = None
    registration_number: str
    registry: str
    row_id: str
    series: str | None = None


class LiteralComparison(ContractModel):
    result: str
    source: str
    supplied: str | None


class Comparisons(ContractModel):
    form: LiteralComparison
    name: LiteralComparison
    series: LiteralComparison


class SourceFields(ContractModel):
    date: str
    form: str
    name: str
    registration_number: str
    series: str
    term: str


class SourceLocator(ContractModel):
    file_sha256: str
    logical_csv_record_header_is_1: int
    physical_line_end: int
    physical_line_start: int
    retrieved_at: str
    row_hash_encoding: str
    row_sha256: str
    snapshot_date: str
    url: str


class Candidate(ContractModel):
    comparisons: Comparisons
    current_status: None
    source_fields: SourceFields
    source_locator: SourceLocator
    term_interpretation: str
    validity_or_legal_admission: None


class AssortmentResult(ContractModel):
    identity_review_required: bool
    input: EchoedRow
    manual_review_required: bool
    match_count: int
    matches: list[Candidate]
    status: str


class Rights(ContractModel):
    basis: str
    not_legal_guarantee: bool
    source: str


class SourceCounts(ContractModel):
    feed: int
    vet: int


class RegistryMetrics(ContractModel):
    empty_identifier_rows: int
    nonunique_numbers: int
    rows_under_nonunique_numbers: int


class SourceMetrics(ContractModel):
    feed: RegistryMetrics
    vet: RegistryMetrics


class Source(ContractModel):
    bytes: int
    complete: bool
    etag: str
    http_status: int
    kind: str
    last_modified: str
    retrieved_at: str
    schema_version: str
    sha256: str
    snapshot_date: str
    url: str


class Response(ContractModel):
    authorization_verified: Literal[True]
    billing_verified: Literal[True]
    combined_version: str
    enrichment: None
    limitations: list[str]
    results: list[AssortmentResult]
    rights: Rights
    schema_version: Literal["vet-delivery-result/v1"]
    snapshot_date: str
    source_counts: SourceCounts
    source_metrics: SourceMetrics
    source_version: str
    sources: list[Source]
    status: str

    @field_validator("authorization_verified", "billing_verified", mode="before")
    @classmethod
    def require_true(cls, value: object) -> object:
        if value is not True:
            raise ValueError("API не подтвердил авторизацию или учёт операции.")
        return value
