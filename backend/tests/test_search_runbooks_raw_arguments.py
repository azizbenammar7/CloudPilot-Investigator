"""Issue #24: `search_runbooks` must see the raw wire value of each argument (in process).

`mcp` 2.3.0 runs `FuncMetadata.pre_parse_json` before a tool body: every string argument whose annotation is not `str`
is passed through `json.loads`, and the parsed value replaces it when it is null, an array or an object. All three
`search_runbooks` parameters are `Any`, so the *string* "null" reached `runbook_search` as `None` and ran an unfiltered
search. The contract is: a missing category or a JSON null means "no filter", a known category string filters, and every
other value (the string "null" included) is refused as `invalid_category`, without echo. The wire path is covered in
test_e2e_search_runbooks.py.
"""
import asyncio
import importlib.metadata
import json
import re
from pathlib import Path

import pytest
from mcp.server.mcpserver.utilities.func_metadata import FuncMetadata, func_metadata

from app import mcp_server, runbook_search, store
from app.knowledge.corpus import CATEGORIES
from app.knowledge.engine import KnowledgeEngine
from app.mcp_server import build_server, mcp

SENTINEL = "SENTINEL-sk_live_24_7e6d5c4b"
QUERY = "DNS resolution failures NXDOMAIN"
DETAIL = re.compile(r"search_runbooks query_chars=(\d+) query_ref=([0-9a-f]{16}|-) category=([a-z-]+) k=([1-5]|-) "
                    r"status=([a-z_]+) grounding=(accepted|rejected|not_attempted) citations=(\d) error=([a-z_]+|-) "
                    r"client=- session=- rpc=-")
LEGACY_TOOLS = ("get_incident", "get_service_metrics", "get_recent_logs", "get_deployment_history", "propose_rollback",
                "get_rollback_proposals", "execute_approved_rollback", "verify_service_health", "assess_remediation",
                "record_no_action")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    store.initialize()


@pytest.fixture
def retrievals(monkeypatch):
    """Every retrieval that actually reaches the engine, with the category filter it used."""
    seen = []
    original = KnowledgeEngine.retrieve

    def spy(self, query, *args, **kwargs):
        seen.append(kwargs["filters"].category)
        return original(self, query, *args, **kwargs)

    monkeypatch.setattr(KnowledgeEngine, "retrieve", spy)
    return seen


def call(server=mcp, **arguments):
    return asyncio.run(server.call_tool("search_runbooks", arguments))


def packet_of(result) -> dict:
    assert not result.is_error, result
    return json.loads(result.content[0].text)


def audit_rows():
    rows = [row for row in store.audit_log() if row["action"] == "tool_call" and row["detail"].startswith("search_runbooks")]
    return [DETAIL.fullmatch(row["detail"]).groups() for row in sorted(rows, key=lambda row: row["id"])]


# ---- The SDK behaviour this override exists for (re-review the override if any of these fails) ---------------------

def test_the_override_was_reviewed_against_the_installed_sdk_version():
    # The override replaces an SDK step that is not a public extension point. A new `mcp` release needs a fresh review
    # of FuncMetadata.validate_arguments / pre_parse_json before this list is extended.
    assert importlib.metadata.version("mcp") in mcp_server.RAW_ARGUMENT_SDK_VERSIONS == ("2.3.0",)


def test_the_requirements_pin_the_reviewed_sdk_version():
    # A floating `mcp>=2,<3` would let a fresh install pick an unreviewed release, which the guard then refuses at
    # import (MCP server, evaluate_safety.py, evaluate_agent.py). Upgrading is one reviewed change: pin and allowlist.
    requirements = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text().splitlines()
    pins = [line.split("#")[0].strip() for line in requirements if re.match(r"\s*mcp\s*[=<>!~]", line)]
    assert pins == [f"mcp=={version}" for version in mcp_server.RAW_ARGUMENT_SDK_VERSIONS]


def test_the_stock_sdk_still_turns_json_looking_strings_into_values():
    stock = func_metadata(mcp_server.search_runbooks, skip_names=["ctx"])
    assert type(stock) is FuncMetadata
    parsed = stock.pre_parse_json({"query": "null", "category": "null", "k": "[3]"})
    assert parsed == {"query": None, "category": None, "k": [3]}
    assert stock.pre_parse_json({"category": "[]"}) == {"category": []}
    assert stock.pre_parse_json({"category": "{}"}) == {"category": {}}
    assert stock.pre_parse_json({"category": "true", "k": "3"}) == {"category": "true", "k": "3"}  # bool/int are kept


def test_only_search_runbooks_skips_pre_parsing():
    tools = mcp._tool_manager._tools
    assert type(tools["search_runbooks"].fn_metadata) is mcp_server.RawArgumentsMetadata
    assert all(type(tools[name].fn_metadata) is FuncMetadata for name in LEGACY_TOOLS)
    assert set(tools) == {*LEGACY_TOOLS, "search_runbooks"}
    raw = tools["search_runbooks"].fn_metadata
    data = {"query": "null", "category": "null", "k": "[3]"}
    assert raw.pre_parse_json(data) == data and raw.pre_parse_json(data) is not data


def test_the_override_keeps_every_other_metadata_field():
    stock = func_metadata(mcp_server.search_runbooks, skip_names=["ctx"])
    raw = mcp._tool_manager._tools["search_runbooks"].fn_metadata
    for name in FuncMetadata.model_fields:
        if name == "arg_model":
            assert raw.arg_model.model_json_schema() == stock.arg_model.model_json_schema()
        else:
            assert getattr(raw, name) == getattr(stock, name), name


def test_the_override_fails_closed_on_unexpected_sdk_metadata():
    class Drifted(FuncMetadata):
        pass

    stock = func_metadata(mcp_server.search_runbooks, skip_names=["ctx"])
    drifted = Drifted(**{name: getattr(stock, name) for name in FuncMetadata.model_fields})
    for metadata in (drifted, object()):
        with pytest.raises(RuntimeError, match="issue #24"):
            mcp_server.raw_argument_metadata(metadata)


def test_the_override_fails_closed_on_an_unreviewed_sdk_version(monkeypatch):
    monkeypatch.setattr(mcp_server, "RAW_ARGUMENT_SDK_VERSIONS", ("0.0.0",))
    with pytest.raises(RuntimeError, match="issue #24"):
        build_server()


def test_the_advertised_tool_list_is_unchanged():
    listed = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert len(listed) == 11 and "decide_proposal" not in listed
    assert listed["search_runbooks"].input_schema == {**mcp_server.SEARCH_INPUT_SCHEMA, "additionalProperties": False}


# ---- The category contract ----------------------------------------------------------------------------------------

def test_a_missing_category_searches_without_a_filter(retrievals):
    packet = packet_of(call(query=QUERY))
    assert packet == runbook_search.search(QUERY).packet and packet["status"] == "reference_found"
    assert retrievals == [None, None]
    assert audit_rows()[0][2:4] == ("-", "3") and audit_rows()[0][7] == "-"


def test_a_json_null_category_searches_without_a_filter(retrievals):
    packet = packet_of(call(query=QUERY, category=None))
    assert packet == runbook_search.search(QUERY, None).packet and packet["status"] == "reference_found"
    assert retrievals == [None, None]
    assert audit_rows()[0][2] == "-" and audit_rows()[0][7] == "-"


@pytest.mark.parametrize("category", sorted(CATEGORIES))
def test_a_known_category_filters(category, retrievals):
    packet = packet_of(call(query=QUERY, category=category))
    assert packet == runbook_search.search(QUERY, category).packet
    assert retrievals == [category, category]
    [row] = audit_rows()
    assert row[2] == category and row[7] == "-"


REFUSED_CATEGORIES = [
    "null", "NULL", "Null", " null", "null ", '"null"', "", " ", "nonexistent", "dns ", "DNS", '"dns"', "[]", "{}",
    '["dns"]', '{"category": "dns"}', "true", "false", "0", "1", "3", "1e3", "NaN", "[null]", "null\x00",
    f"dns{SENTINEL}", json.dumps({"x": SENTINEL}), json.dumps([SENTINEL]),
    [], ["dns"], [None], {}, {"category": "dns"}, True, False, 0, 1, 3, 2.5, -1,
]


@pytest.mark.parametrize("category", REFUSED_CATEGORIES, ids=repr)
def test_every_other_category_is_refused_without_a_search(category, retrievals):
    result = call(query=QUERY, category=category)
    packet = packet_of(result)
    assert packet == runbook_search.search(QUERY, category).packet  # the tool sees exactly the wire value
    assert packet["status"] == "invalid_request" and packet["items"] == [] and packet["citations"] == []
    assert retrievals == []  # refused before the engine: never an accidental unfiltered search
    [row] = audit_rows()
    assert (row[2], row[5], row[6], row[7]) == ("invalid", "not_attempted", "0", "invalid_category")
    dump = result.model_dump_json() + json.dumps(store.audit_log())
    assert SENTINEL not in dump


def test_the_string_null_is_no_longer_an_omitted_filter(retrievals):
    omitted, null_string = packet_of(call(query=QUERY)), packet_of(call(query=QUERY, category="null"))
    assert omitted["status"] == "reference_found" and null_string["status"] == "invalid_request"
    assert retrievals == [None]
    assert [row[2] for row in audit_rows()] == ["-", "invalid"]


# ---- query and k now see the wire value too ------------------------------------------------------------------------

@pytest.mark.parametrize("query", ["null", "[]", "{}", '["dns"]', '{"q": "dns"}'])
def test_a_json_looking_query_is_judged_as_text_and_audited_with_its_true_length(query):
    # The SDK used to hand these over as None / [] / {} (query_chars=0). Now the tool judges the string itself: the
    # engine refuses a query without search terms ("[]", "{}") exactly as it would any other punctuation-only text.
    packet = packet_of(call(query=query))
    assert packet == runbook_search.search(query).packet
    [row] = audit_rows()
    assert int(row[0]) == len(query) and row[1] != "-"


def test_the_string_null_is_searched_as_a_word():
    packet = packet_of(call(query="null"))
    assert packet["status"] != "invalid_request"
    assert audit_rows()[0][7] != "invalid_query"


@pytest.mark.parametrize("k", ["null", "[]", "{}", "3", "[3]", None, [3], {"k": 3}, True, 0, 6, 2.5])
def test_an_invalid_k_is_still_refused(k, retrievals):
    packet = packet_of(call(query=QUERY, k=k))
    assert packet["status"] == "invalid_request" and retrievals == []
    [row] = audit_rows()
    assert (row[3], row[7]) == ("-", "invalid_k")


def test_unexpected_arguments_are_still_rejected_before_any_side_effect(retrievals):
    for extra in ({"categories": "dns"}, {"filter": "null"}, {"category ": "null"}):
        with pytest.raises(Exception, match="Unexpected arguments"):
            call(query=QUERY, **extra)
    assert retrievals == [] and audit_rows() == []


# ---- Concurrency ----------------------------------------------------------------------------------------------------

def test_concurrent_mixed_calls_each_get_their_own_outcome_and_audit_row():
    cases = [None, "null", "dns", "[]", "tls", True, "null", "database", "", "dns"] * 3

    async def run():
        return await asyncio.gather(*(mcp.call_tool("search_runbooks", {"query": QUERY, "category": category})
                                      for category in cases))

    packets = [packet_of(result) for result in asyncio.run(run())]
    expected = [runbook_search.search(QUERY, category).packet for category in cases]
    assert packets == expected
    rows = audit_rows()
    assert len(rows) == len(cases)
    assert sorted(row[2] for row in rows) == sorted(
        "-" if category is None else category if category in CATEGORIES else "invalid" for category in cases)
    assert sum(row[7] == "invalid_category" for row in rows) == sum(
        category is not None and category not in CATEGORIES for category in cases)
