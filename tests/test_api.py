from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import UUID, uuid4

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import SecretStr, ValidationError

import mcp_vet_assortment
from mcp_vet_assortment.client import PATH, ApiClient
from mcp_vet_assortment.config import PREFIX, Settings
from mcp_vet_assortment.errors import DeliveryError
from mcp_vet_assortment.schemas import Request, Response

TEST_KEY = "atn_mock_test_only"
TOOL = "check_veterinary_assortment"
PACKAGE_PATH = str(Path(mcp_vet_assortment.__file__).resolve().parents[1])


@pytest.fixture
def samples():
    row = {"registry": "vet", "registration_number": "TEST-001", "name": "Тестовый препарат"}
    request = {
        "schema_version": "vet-delivery-request/v1",
        "source_version": "20261009",
        "assortment": [row],
    }
    snapshot = {
        "kind": "vet",
        "url": "https://example.invalid/vet.csv",
        "http_status": 200,
        "retrieved_at": "2026-10-09T00:00:00Z",
        "bytes": 123,
        "sha256": "a" * 64,
        "snapshot_date": "2026-10-09",
        "schema_version": "1",
        "complete": True,
        "etag": "test",
        "last_modified": "2026-10-09",
    }
    comparison = {"result": "not_requested", "source": "", "supplied": None}
    candidate = {
        "source_fields": {
            "date": "",
            "form": "",
            "name": row["name"],
            "registration_number": row["registration_number"],
            "series": "",
            "term": "",
        },
        "source_locator": {
            "file_sha256": snapshot["sha256"],
            "logical_csv_record_header_is_1": 2,
            "physical_line_end": 2,
            "physical_line_start": 2,
            "retrieved_at": snapshot["retrieved_at"],
            "row_hash_encoding": "canonical sorted UTF8 JSON fields",
            "row_sha256": "b" * 64,
            "snapshot_date": snapshot["snapshot_date"],
            "url": snapshot["url"],
        },
        "comparisons": {
            "form": comparison,
            "name": {"result": "equal_literal", "source": row["name"], "supplied": row["name"]},
            "series": comparison,
        },
        "current_status": None,
        "term_interpretation": "unknown_empty_not_indefinite",
        "validity_or_legal_admission": None,
    }
    metrics = {
        "empty_identifier_rows": 1,
        "nonunique_numbers": 1,
        "rows_under_nonunique_numbers": 2,
    }
    reply = {
        "schema_version": "vet-delivery-result/v1",
        "status": "ok",
        "combined_version": "test",
        "enrichment": None,
        "results": [
            {
                "identity_review_required": False,
                "input": {**row, "row_id": "1"},
                "manual_review_required": True,
                "match_count": 1,
                "matches": [candidate],
                "status": "exact_number_found",
            }
        ],
        "rights": {"basis": "Sample", "not_legal_guarantee": True, "source": "Sample"},
        "snapshot_date": snapshot["snapshot_date"],
        "source_counts": {"vet": 10, "feed": 10},
        "source_metrics": {"vet": metrics, "feed": metrics},
        "source_version": "20261009",
        "sources": [
            snapshot,
            {**snapshot, "kind": "feed", "url": "https://example.invalid/feed.csv"},
        ],
        "limitations": ["Тестовое ограничение."],
        "authorization_verified": True,
        "billing_verified": True,
    }
    yield request, reply


@pytest.mark.parametrize("field", ["authorization_verified", "billing_verified"])
def test_verification_flag_rejects_json_integer(samples, field):
    _, reply = samples
    with pytest.raises(ValidationError) as error:
        Response.model_validate_json(json.dumps({**reply, field: 1}))
    assert [issue["loc"] for issue in error.value.errors()] == [(field,)]


@pytest.mark.parametrize("schema_mode", ["validation", "serialization"])
def test_verification_flags_keep_json_boolean_contract(samples, schema_mode):
    _, reply = samples
    result = Response.model_validate_json(json.dumps(reply))
    assert result.authorization_verified is True
    assert result.billing_verified is True
    properties = Response.model_json_schema(mode=schema_mode)["properties"]
    for field in ("authorization_verified", "billing_verified"):
        assert properties[field]["type"] == "boolean"
        assert properties[field]["const"] is True


@pytest.mark.parametrize("new_version", [False, True], ids=["original", "explicit-new"])
async def test_real_client_over_stdio(samples, new_version):
    request, expected = samples
    if new_version:
        request = {**request, "source_version": "20261103"}
        expected["source_version"] = "20261103"
        expected["snapshot_date"] = "2026-11-03"
        for source in expected["sources"]:
            source["snapshot_date"] = "2026-11-03"
    requests = []
    recorded_billing = set()
    billing_headers = []
    raw_bodies = []

    class MockAPI(BaseHTTPRequestHandler):
        def do_POST(self):
            operation = self.headers["Idempotency-Key"]
            raw_body = self.rfile.read(int(self.headers["Content-Length"]))
            body = json.loads(raw_body)
            raw_bodies.append(raw_body)
            billing_headers.append(self.headers.get_all("X-Atomno-Billing-Source", []))
            requests.append((self.path, self.headers["X-API-Key"], operation, body))
            if self.headers["X-API-Key"] == TEST_KEY:
                recorded_billing.add(operation)
                response, status = expected, 200
            else:
                response = {
                    "schema_version": "delivery-error/v1",
                    "status": "error",
                    "code": "product_not_included",
                }
                status = 403
            output = json.dumps(response).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(output)))
            self.end_headers()
            self.wfile.write(output)

        def log_message(self, *_args):
            pass

    async def exercise(endpoint, api_key, *, positive):
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_vet_assortment.server"],
            env={
                f"{PREFIX}_API_KEY": api_key,
                f"{PREFIX}_BASE_URL": endpoint,
                "PYTHONPATH": PACKAGE_PATH,
                "PYTHONUTF8": "1",
            },
        )
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                identity = await session.initialize()
                assert identity.serverInfo.name == "mcp-vet-assortment"
                assert identity.serverInfo.version == mcp_vet_assortment.__version__
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools) == {TOOL, "describe_contract"}
                assert tools[TOOL].outputSchema is not None
                assert tools[TOOL].inputSchema["properties"]["request"]["description"]
                query_schema = tools[TOOL].inputSchema
                assert query_schema["properties"]["billing_source"]["description"]
                assert "billing_source" not in query_schema["required"]
                contract_schema = tools["describe_contract"].outputSchema
                assert contract_schema is not None
                assert contract_schema["additionalProperties"] is False
                contract = await session.call_tool("describe_contract")
                assert not contract.isError and contract.structuredContent["path"] == PATH
                assert set(contract_schema["required"]) == set(contract.structuredContent)
                assert contract.structuredContent["source_version"] == "20261009"
                assert "list_sector_source_versions" in " ".join(
                    contract.structuredContent["limitations"]
                )
                if positive:
                    bad = await session.call_tool(TOOL, {"request": {}})
                    assert bad.isError and not requests
                    invalid = await session.call_tool(
                        TOOL, {"request": request, "billing_source": "subscription"}
                    )
                    assert invalid.isError and not requests
                    operation = str(uuid4())
                    args = {
                        "request": request,
                        "idempotency_key": operation,
                        "billing_source": "package",
                    }
                    first = await session.call_tool(TOOL, args)
                    replay = await session.call_tool(TOOL, args)
                    fresh = await session.call_tool(TOOL, {"request": request})
                    assert not first.isError and first.structuredContent == expected
                    assert not replay.isError and replay.structuredContent == expected
                    assert not fresh.isError and fresh.structuredContent == expected
                    assert requests[:2] == [(PATH, TEST_KEY, operation, request)] * 2
                    assert billing_headers == [["package"], ["package"], []]
                    assert raw_bodies[0] == raw_bodies[1] == raw_bodies[2]
                    assert requests[2][:2] == (PATH, TEST_KEY)
                    assert requests[2][2] != operation and UUID(requests[2][2]).version == 4
                    assert recorded_billing == {operation, requests[2][2]}
                else:
                    before = len(requests)
                    denied = await session.call_tool(
                        TOOL, {"request": request, "billing_source": "package"}
                    )
                    assert denied.isError and len(requests) == before + 1
                    assert billing_headers[-1] == ["package"]
                    message = denied.content[0].text
                    assert "HTTP 403 product_not_included" in message
                    assert api_key not in message

    with ThreadingHTTPServer(("127.0.0.1", 0), MockAPI) as gateway:
        worker = Thread(target=gateway.serve_forever, daemon=True)
        worker.start()
        try:
            await exercise(f"http://127.0.0.1:{gateway.server_port}", TEST_KEY, positive=True)
            await exercise(
                f"http://127.0.0.1:{gateway.server_port}", "atn_mock_wrong_scope", positive=False
            )
        finally:
            gateway.shutdown()
            worker.join(timeout=5)


@pytest.mark.parametrize(
    ("status", "backend_body", "expected_error"),
    [
        (401, {}, "HTTP 401 unauthorized"),
        (
            403,
            {
                "schema_version": "delivery-error/v1",
                "status": "error",
                "code": "product_not_included",
            },
            "HTTP 403 product_not_included",
        ),
        (409, {}, "HTTP 409 operation_conflict"),
        (429, {}, "HTTP 429 quota_or_rate_limit"),
        (503, {}, "HTTP 503 unexpected_response"),
        (302, {}, "HTTP 302 unexpected_response"),
        (200, {"billing_verified": False}, "HTTP 200 invalid_response"),
    ],
)
async def test_gateway_errors_are_explicit_and_never_retried(
    samples, status, backend_body, expected_error
):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            status, json=backend_body, headers={"Location": "https://elsewhere.invalid"}
        )

    client = ApiClient(
        Settings("https://cabinet.atomno-api.ru", SecretStr(TEST_KEY), 5),
        transport=httpx.MockTransport(respond),
    )
    try:
        with pytest.raises(DeliveryError, match=expected_error) as error:
            await client.query(Request.model_validate(samples[0]))
        assert len(calls) == 1 and calls[0].method == "POST"
        assert TEST_KEY not in str(error.value)
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    ("exception_type", "message"),
    [(httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "unavailable")],
)
async def test_transport_failure_keeps_operation_id(samples, exception_type, message):
    operation = str(uuid4())
    calls = []

    def fail(request):
        calls.append(request)
        raise exception_type(TEST_KEY, request=request)

    client = ApiClient(
        Settings("https://cabinet.atomno-api.ru", SecretStr(TEST_KEY), 5),
        transport=httpx.MockTransport(fail),
    )
    try:
        with pytest.raises(DeliveryError, match=message) as error:
            await client.query(Request.model_validate(samples[0]), operation)
        assert operation in str(error.value) and TEST_KEY not in str(error.value)
        assert len(calls) == 1
    finally:
        await client.aclose()


async def test_missing_key_never_calls_api(samples):
    def fail(_request):
        raise AssertionError("No HTTP request expected")

    client = ApiClient(
        Settings("https://cabinet.atomno-api.ru", None, 5), transport=httpx.MockTransport(fail)
    )
    try:
        with pytest.raises(DeliveryError, match="missing_api_key"):
            await client.query(Request.model_validate(samples[0]))
    finally:
        await client.aclose()


async def test_body_size_limit_before_transport():
    def fail(_request):
        raise AssertionError("No HTTP request expected")

    request = Request.model_validate(
        {
            "assortment": [
                {"registry": "vet", "registration_number": ("Я" * 2048)} for _ in range(20)
            ]
        }
    )
    client = ApiClient(
        Settings("https://cabinet.atomno-api.ru", SecretStr(TEST_KEY), 5),
        transport=httpx.MockTransport(fail),
    )
    try:
        with pytest.raises(DeliveryError, match="request_too_large"):
            await client.query(request)
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "patch",
    [
        {"assortment": [{"registry": "vet", "registration_number": "line\nbreak"}]},
        {"assortment": [{"registry": "vet", "registration_number": "x", "name": None}]},
        {"assortment": [{"registry": "vet", "registration_number": "x", "row_id": " "}]},
        {
            "assortment": [
                {"registry": "vet", "registration_number": "x", "row_id": "2"},
                {"registry": "feed", "registration_number": "x"},
            ]
        },
        {"assortment": [{"registry": "unknown", "registration_number": "x"}]},
        {"source_version": "2026-11-03"},
        {"source_version": 20261103},
        {"source_version": "20261131"},
    ],
)
def test_product_specific_input_validation(samples, patch):
    doc = {**samples[0], **patch}
    with pytest.raises(ValidationError):
        Request.model_validate(doc)


def test_snapshot_id_allows_explicit_date_and_keeps_default(samples):
    baseline = samples[0]
    without_id = {key: value for key, value in baseline.items() if key != "source_version"}
    assert Request.model_validate(without_id).source_version == "20261009"
    explicit = {**baseline, "source_version": "20261103"}
    assert Request.model_validate(explicit).model_dump(exclude_none=True) == explicit
