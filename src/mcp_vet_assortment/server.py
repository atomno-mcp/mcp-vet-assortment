"""FastMCP entry point for the accounted API."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .client import MAX_BODY_BYTES, PATH, ApiClient
from .config import PREFIX, Settings
from .errors import DeliveryError
from .schemas import (
    MAX_ROW_ID_LENGTH,
    MAX_ROWS,
    MAX_TEXT_LENGTH,
    SOURCE_VERSION,
    ContractDescription,
    OperationKey,
    RegistryNames,
    Request,
    Response,
)

PACKAGE = "atomno-mcp-vet-assortment"
DESCRIPTION = "Сверка регистрационных номеров ветеринарных препаратов и кормовых добавок по реестрам Россельхознадзора."
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


@asynccontextmanager
async def _lifespan(_server: FastMCP) -> AsyncIterator[dict[str, ApiClient]]:
    client = ApiClient(Settings.from_env())
    try:
        yield {"api": client}
    finally:
        await client.aclose()


mcp = FastMCP(
    "mcp-vet-assortment",
    version=__version__,
    instructions=(
        f"{DESCRIPTION} Выпуск по умолчанию, коды реестров и поля запроса есть в describe_contract. "
        "check_veterinary_assortment сверяет позиции по точным регистрационным номерам. "
        "Доступность выбранного выпуска определяет API."
    ),
    lifespan=_lifespan,
    mask_error_details=True,
)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
    ),
    output_schema=Response.model_json_schema(),
)
async def check_veterinary_assortment(
    request: Annotated[
        Request, Field(description="До 100 позиций с реестром и регистрационным номером.")
    ],
    ctx: Context,
    idempotency_key: Annotated[
        OperationKey | None,
        Field(description="UUIDv4 исходной операции для повтора. По умолчанию создаётся новый."),
    ] = None,
    billing_source: Annotated[
        Literal["package"] | None,
        Field(description="Укажите package, если пользователь явно выбрал предоплаченный пакет."),
    ] = None,
) -> dict[str, Any]:
    """Сверить до 100 позиций ветеринарных препаратов и кормовых добавок по номерам.

    Укажите реестр vet для препаратов или feed для добавок. Ответ по каждой позиции
    содержит точные совпадения, неоднозначность, отсутствие совпадений или номера.
    Название, серия и форма служат для буквальной сверки найденных записей.
    Передайте ID одного выпуска в формате YYYYMMDD. Если поле опущено,
    используется прежнее значение из describe_contract. Доступность проверяет API.
    Текущий статус и допуск продажи проверяют отдельно.

    Требуется API-ключ. Новая успешная операция расходует квоту API. Для получения
    сохранённого результата без нового списания повторите тот же запрос с прежним
    idempotency_key, API-ключом и API-хостом.
    """
    client = ctx.lifespan_context["api"]
    try:
        result = await client.query(request, idempotency_key, billing_source=billing_source)
    except DeliveryError as exc:
        raise ToolError(str(exc)) from None
    return result.model_dump(mode="json", exclude_unset=True)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
)
def describe_contract() -> ContractDescription:
    """Посмотреть выпуск по умолчанию, коды реестров и поля перед сверкой ассортимента.

    Справка работает локально, без параметров, ключа и расхода квоты. Используйте её,
    чтобы подготовить позиции для check_veterinary_assortment.
    """
    return ContractDescription(
        source="Россельхознадзор, реестры ветеринарных лекарственных препаратов и кормовых добавок",
        source_version=SOURCE_VERSION,
        registries=RegistryNames(vet="Ветеринарные препараты", feed="Кормовые добавки"),
        required_row_fields=["registry", "registration_number"],
        optional_row_fields=["row_id", "name", "series", "form"],
        max_rows=MAX_ROWS,
        max_text_length=MAX_TEXT_LENGTH,
        max_row_id_length=MAX_ROW_ID_LENGTH,
        matching="Точный регистрационный номер в выбранном реестре, все кандидаты сохраняются.",
        limitations=[
            "source_version в этой справке — значение клиента по умолчанию.",
            "Список принятых API выпусков проверяйте через list_sector_source_versions "
            "в общем удалённом MCP, если инструмент доступен по вашему ключу.",
            "Наличие записи или указанный в CSV срок не подтверждают текущий статус и допуск продажи.",
            "Межверсионное сравнение и данные Galen отсутствуют в этой поставке.",
        ],
        path=PATH,
        max_body_bytes=MAX_BODY_BYTES,
        requires_api_key_for_query=True,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PACKAGE, description=DESCRIPTION)
    parser.add_argument("--version", "-V", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--transport", "-t", choices=("stdio", "http", "sse", "streamable-http"), default="stdio"
    )
    parser.add_argument("--host", choices=LOOPBACK_HOSTS, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--log-level", "-l", type=str.upper, choices=LOG_LEVELS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    level = args.log_level or os.environ.get(f"{PREFIX}_LOG_LEVEL", "INFO").strip().upper()
    if level not in LOG_LEVELS:
        parser.error(f"{PREFIX}_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be from 1 to 65535")
    try:
        Settings.from_env()
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=level)
    if args.transport == "stdio":
        mcp.run(transport="stdio", show_banner=False)
    else:
        mcp.run(
            transport=args.transport,
            host=args.host,
            port=args.port,
            show_banner=False,
            host_origin_protection=True,
            allowed_hosts=[],
            allowed_origins=[],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
