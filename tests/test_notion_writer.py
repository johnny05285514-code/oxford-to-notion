from datetime import date, datetime, timezone
from dataclasses import replace

import pytest
import httpx
from notion_client.errors import APIErrorCode, APIResponseError, RequestTimeoutError

from exceptions import NotionSchemaError, NotionSyncError, NotionWriteError
from models import Definition, WordEntry
from notion_writer import NotionWriter, SchemaCacheFile, build_blocks, build_properties, rich_text


ENTRY = WordEntry(
    word="brutality",
    part_of_speech="noun",
    plural_form="brutalities",
    definitions=(
        Definition(1, ("[uncountable]",), "violent and cruel behaviour", ("police brutality",)),
        Definition(2, ("[uncountable]",), "being direct about something unpleasant", ("the brutality of his words",)),
    ),
    source_url="https://example.test/brutality",
)


class Endpoint:
    def __init__(self, **responses):
        self.responses = responses
        self.calls = []

    def __getattr__(self, name):
        def call(**kwargs):
            self.calls.append((name, kwargs))
            response = self.responses.get(name, {})
            if isinstance(response, Exception):
                raise response
            return response(**kwargs) if callable(response) else response
        return call


class FakeClient:
    def __init__(self, query_results):
        self.databases = Endpoint(retrieve={"data_sources": [{"id": "data-source-id"}]})
        self.data_sources = Endpoint(
            retrieve={"properties": REQUIRED_SCHEMA},
            query={"results": query_results},
        )
        self.pages = Endpoint(create={"id": "new-page", "url": "https://notion/new"}, update={"url": "https://notion/existing"})
        self.blocks = Endpoint()
        self.blocks.children = Endpoint(list={"results": [], "has_more": False}, append={})


REQUIRED_SCHEMA = {
    "Name": {"type": "title"},
    "Word": {"type": "rich_text"},
    "Part of Speech": {"type": "select"},
    "Countability": {"type": "rich_text"},
    "Plural Form": {"type": "rich_text"},
    "Definitions": {"type": "rich_text"},
    "Examples": {"type": "rich_text"},
    "Source URL": {"type": "url"},
    "Added Date": {"type": "date"},
}


def test_rich_text_splits_long_content():
    result = rich_text("x" * 4001)

    assert [len(item["text"]["content"]) for item in result] == [2000, 2000, 1]


@pytest.mark.parametrize("existing", [[], [{"id": "existing-page"}]])
def test_new_and_repeat_import_save_utc_time(existing):
    client = FakeClient(existing)
    client.blocks.children.responses["append"] = {"results": [{"id": "managed"}]}
    before = datetime.now(timezone.utc)
    NotionWriter(client, "database-id").upsert(ENTRY)
    after = datetime.now(timezone.utc)
    call = next(kwargs for name, kwargs in client.pages.calls
                if name in {"create", "update"})
    saved = datetime.fromisoformat(call["properties"]["Added Date"]["date"]["start"])
    assert saved.utcoffset().total_seconds() == 0
    assert before <= saved <= after


def test_build_properties_maps_entry_summary():
    props = build_properties(ENTRY, added_date=date(2026, 6, 21))

    assert props["Name"]["title"][0]["text"]["content"] == "brutality"
    assert props["Part of Speech"]["select"]["name"] == "noun"
    assert props["Plural Form"]["rich_text"][0]["text"]["content"] == "brutalities"
    assert props["Added Date"]["date"]["start"] == "2026-06-21"


def test_schema_cache_expires_and_connection_test_bypasses_it():
    client = FakeClient([])
    now = [0.0]
    writer = NotionWriter(client, "database-id", cache_clock=lambda: now[0])
    writer.list_recent()
    writer.list_recent()
    assert len(client.databases.calls) == 1
    now[0] = 301
    writer.list_recent()
    assert len(client.databases.calls) == 2
    writer.validate_connection()
    assert len(client.databases.calls) == 3


def test_recent_fills_valid_records_from_next_page():
    client = FakeClient([])
    client.data_sources.responses["query"] = lambda **kwargs: (
        {"results": [recent_page(word="")], "has_more": True, "next_cursor": "next"}
        if "start_cursor" not in kwargs else
        {"results": [recent_page(word="valid")], "has_more": False}
    )
    assert [x.word for x in NotionWriter(client, "database-id").list_recent(1)] == ["valid"]


def test_recent_repeated_cursor_is_bounded():
    client = FakeClient([])
    client.data_sources.responses["query"] = {
        "results": [], "has_more": True, "next_cursor": "same"
    }
    assert NotionWriter(client, "database-id").list_recent() == []
    assert sum(name == "query" for name, _ in client.data_sources.calls) == 2


def test_build_blocks_preserves_oxford_style_hierarchy():
    blocks = build_blocks(ENTRY)

    assert blocks[0]["type"] == "heading_1"
    assert blocks[0]["heading_1"]["rich_text"][0]["text"]["content"] == "brutality noun"
    assert any(block["type"] == "heading_2" for block in blocks)
    assert any(block["type"] == "bulleted_list_item" for block in blocks)


def test_schema_validation_reports_wrong_and_missing_fields():
    schema = dict(REQUIRED_SCHEMA)
    schema.pop("Plural Form")
    schema["Word"] = {"type": "url"}
    client = FakeClient([])
    client.data_sources = Endpoint(retrieve={"properties": schema}, query={"results": []})

    with pytest.raises(NotionSchemaError) as error:
        NotionWriter(client, "database-id").upsert(ENTRY)

    assert "Plural Form" in str(error.value)
    assert "Word" in str(error.value)


def test_upsert_creates_new_page():
    client = FakeClient([])
    _configure_managed_append(client)

    url = NotionWriter(client, "database-id", today=lambda: date(2026, 6, 21)).upsert(ENTRY)

    assert url == "https://notion/new"
    name, kwargs = client.pages.calls[-1]
    assert name == "create"
    assert kwargs["parent"] == {"type": "data_source_id", "data_source_id": "data-source-id"}
    assert kwargs["children"][0]["toggle"]["children"] == build_blocks(ENTRY)
    assert client.blocks.children.calls == []


def test_upsert_updates_existing_page_without_deleting_unmanaged_children():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children = Endpoint(
        list={"results": [{"id": "old-block"}], "has_more": False},
        append={},
    )
    client.blocks.delete = lambda **kwargs: client.blocks.calls.append(("delete", kwargs)) or {}
    _configure_managed_append(client)

    url = NotionWriter(
        client,
        "database-id",
        today=lambda: date(2026, 9, 1),
    ).upsert(ENTRY)

    assert url == "https://notion/existing"
    assert ("delete", {"block_id": "old-block"}) not in client.blocks.calls
    appends = [kwargs for name, kwargs in client.blocks.children.calls if name == "append"]
    assert len(appends) == 1
    assert appends[0]["children"][0]["toggle"]["children"] == build_blocks(ENTRY)
    update = next(kwargs for name, kwargs in client.pages.calls if name == "update")
    assert update["properties"]["Added Date"]["date"]["start"] == "2026-09-01"


def recent_page(
    word="emitted",
    added="2026-09-01",
    source_url="https://oxford.test/emit",
):
    return {
        "id": f"page-{word}",
        "url": f"https://notion.so/{word}",
        "properties": {
            "Word": {"type": "rich_text", "rich_text": [{"plain_text": word}]},
            "Source URL": {"type": "url", "url": source_url},
            "Added Date": {"type": "date", "date": {"start": added}},
        },
    }


def test_list_recent_queries_one_sorted_page_and_normalizes_records():
    client = FakeClient([recent_page()])
    writer = NotionWriter(client, "database-id")

    items = writer.list_recent()

    assert [item.word for item in items] == ["emitted"]
    assert items[0].page_url == "https://notion.so/emitted"
    assert items[0].oxford_url == "https://oxford.test/emit"
    name, kwargs = client.data_sources.calls[-1]
    assert name == "query"
    assert kwargs["page_size"] == 100
    assert kwargs["filter_properties"] == ["Word", "Source URL", "Added Date"]
    assert kwargs["sorts"] == [
        {"property": "Added Date", "direction": "descending"}
    ]


def test_list_recent_skips_malformed_individual_pages():
    malformed = recent_page(word="")
    malformed["url"] = "javascript:alert(1)"
    client = FakeClient([malformed, recent_page(word="valid")])

    assert [
        item.word for item in NotionWriter(client, "database-id").list_recent()
    ] == ["valid"]


def test_list_recent_wraps_notion_transport_failures():
    client = FakeClient([])
    client.data_sources = Endpoint(
        retrieve={"properties": REQUIRED_SCHEMA},
        query=RequestTimeoutError(),
    )

    with pytest.raises(NotionSyncError, match="Notion recent history request failed"):
        NotionWriter(client, "database-id").list_recent()


def _paragraph(block_id, text):
    return {
        "id": block_id,
        "type": "paragraph",
        "paragraph": {"rich_text": [{"plain_text": text}]},
    }


def _managed_toggle(block_id):
    return {
        "id": block_id,
        "type": "toggle",
        "toggle": {
            "rich_text": [
                {"plain_text": "Oxford content — managed by Oxford to Notion"}
            ]
        },
    }


def _configure_managed_append(client, *, child_error=None):
    def append(**kwargs):
        if kwargs["block_id"] in {"existing-page", "new-page"}:
            return {"results": [{"id": "new-managed"}]}
        if child_error is not None:
            raise child_error
        return {"results": []}

    client.blocks.children.responses["append"] = append


def test_repeat_import_preserves_every_unmanaged_legacy_block():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children = Endpoint(
        list={
            "results": [
                _paragraph("legacy-oxford", "brutality noun"),
                _paragraph("personal-note", "My own study note"),
            ],
            "has_more": False,
        },
        append={},
    )
    client.blocks.delete = lambda **kwargs: client.blocks.calls.append(("delete", kwargs)) or {}
    _configure_managed_append(client)

    NotionWriter(client, "database-id").upsert(ENTRY)

    deleted_ids = {
        kwargs["block_id"] for name, kwargs in client.blocks.calls if name == "delete"
    }
    assert "legacy-oxford" not in deleted_ids
    assert "personal-note" not in deleted_ids


def test_repeat_import_replaces_only_the_old_managed_container():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children = Endpoint(
        list={
            "results": [
                _managed_toggle("old-managed"),
                _paragraph("personal-note", "Keep this note"),
            ],
            "has_more": False,
        },
        append={},
    )
    client.blocks.delete = lambda **kwargs: client.blocks.calls.append(("delete", kwargs)) or {}
    _configure_managed_append(client)

    NotionWriter(client, "database-id").upsert(ENTRY)

    deleted_ids = {
        kwargs["block_id"] for name, kwargs in client.blocks.calls if name == "delete"
    }
    assert deleted_ids == {"old-managed"}


def test_saved_content_survives_cleanup_failure_and_retry_only_deletes():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children.responses["list"] = {"results": [_managed_toggle("old-managed")]}
    _configure_managed_append(client)
    client.blocks.responses["delete"] = RequestTimeoutError()
    writer = NotionWriter(client, "database-id")
    assert writer.upsert(ENTRY) == "https://notion/existing"
    assert writer.pending_cleanup == ["old-managed"]
    writes = len(client.pages.calls), len(client.blocks.children.calls)
    client.blocks.responses["delete"] = {}
    writer.retry_cleanup()
    assert writer.pending_cleanup == []
    assert (len(client.pages.calls), len(client.blocks.children.calls)) == writes


def test_unchanged_body_updates_properties_without_replacing_blocks():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children.responses["list"] = lambda **kw: {
        "results": build_blocks(ENTRY) if kw["block_id"] == "old-managed" else [_managed_toggle("old-managed")]
    }
    writer = NotionWriter(client, "database-id")
    assert writer.upsert(ENTRY) == "https://notion/existing"
    assert not any(name == "append" for name, _ in client.blocks.children.calls)
    assert not any(name == "delete" for name, _ in client.blocks.calls)
    assert any(name == "update" for name, _ in client.pages.calls)


def test_failed_replacement_keeps_old_managed_content():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children = Endpoint(
        list={"results": [_managed_toggle("old-managed")], "has_more": False},
        append={},
    )
    client.blocks.delete = lambda **kwargs: client.blocks.calls.append(("delete", kwargs)) or {}
    _configure_managed_append(client, child_error=RequestTimeoutError())

    with pytest.raises(NotionWriteError):
        NotionWriter(client, "database-id").upsert(large_entry())

    deleted_ids = [
        kwargs["block_id"] for name, kwargs in client.blocks.calls if name == "delete"
    ]
    assert "old-managed" not in deleted_ids


def test_failed_property_update_removes_new_managed_content():
    client = FakeClient([{"id": "existing-page", "url": "https://notion/existing"}])
    client.blocks.children = Endpoint(
        list={"results": [_managed_toggle("old-managed")], "has_more": False},
        append={},
    )
    client.blocks.delete = lambda **kwargs: client.blocks.calls.append(("delete", kwargs)) or {}
    client.pages = Endpoint(update=RequestTimeoutError())
    _configure_managed_append(client)

    with pytest.raises(NotionWriteError):
        NotionWriter(client, "database-id").upsert(ENTRY)

    deleted_ids = [
        kwargs["block_id"] for name, kwargs in client.blocks.calls if name == "delete"
    ]
    assert deleted_ids == ["new-managed"]


def test_upsert_records_notion_check_and_write_durations():
    client = FakeClient([])
    _configure_managed_append(client)
    ticks = iter((0.0, 3.5, 5.0))

    writer = NotionWriter(client, "database-id", clock=lambda: next(ticks))
    writer.upsert(ENTRY)

    assert writer.last_timing.check_seconds == 3.5
    assert writer.last_timing.write_seconds == 1.5


def test_upsert_wraps_httpx_transport_errors():
    request = httpx.Request("GET", "https://api.notion.com/v1/databases/test")
    client = FakeClient([])
    client.databases = Endpoint(
        retrieve=httpx.ConnectError("offline endpoint detail", request=request)
    )

    with pytest.raises(NotionWriteError, match="Notion API request failed") as error:
        NotionWriter(client, "database-id").upsert(ENTRY)

    assert "endpoint detail" not in str(error.value)
def large_entry(count=261):
    return replace(ENTRY, definitions=(replace(ENTRY.definitions[0], examples=("example",) * (count - 5)),))


@pytest.mark.parametrize("count", [182, 261])
def test_large_new_page_batched_in_order(count):
    entry = large_entry(count)
    client = FakeClient([])
    client.blocks.children.responses["list"] = {"results": [_managed_toggle("managed")]}
    NotionWriter(client, "database-id").upsert(entry)
    first = client.pages.calls[0][1]["children"][0]["toggle"]["children"]
    rest = [kwargs["children"] for name, kwargs in client.blocks.children.calls if name == "append"]
    assert len(first) == 100 and all(len(batch) <= 100 for batch in rest)
    assert first + [block for batch in rest for block in batch] == build_blocks(entry)
    assert len(build_blocks(entry)) == count


def test_failed_new_page_overflow_archives_page():
    client = FakeClient([])
    client.blocks.children.responses["list"] = {"results": [_managed_toggle("managed")]}
    client.blocks.children.responses["append"] = RequestTimeoutError()
    with pytest.raises(NotionWriteError):
        NotionWriter(client, "database-id").upsert(large_entry())
    assert client.pages.calls[-1] == ("update", {"page_id": "new-page", "archived": True})


def test_persistent_schema_leaves_only_query_and_create(tmp_path):
    store = SchemaCacheFile(tmp_path / "schema.json")
    NotionWriter(FakeClient([]), "database-id", schema_store=store).validate_connection()
    client = FakeClient([])
    NotionWriter(client, "database-id", schema_store=store).upsert(ENTRY)
    assert not client.databases.calls
    assert [name for name, _ in client.data_sources.calls] == ["query"]
    assert [name for name, _ in client.pages.calls] == ["create"]
    assert not client.blocks.children.calls


def test_existing_result_skips_query():
    client = FakeClient([])
    NotionWriter(client, "database-id").upsert(ENTRY, existing=[])
    assert [name for name, _ in client.data_sources.calls] == ["retrieve"]


def missing_source():
    response = httpx.Response(404, request=httpx.Request("POST", "https://api.notion.test/query"))
    return APIResponseError(response, "missing source", APIErrorCode.ObjectNotFound)


@pytest.mark.parametrize("operation", ["upsert", "list_recent", "find_existing"])
def test_stale_data_source_retries_once(tmp_path, operation):
    client = FakeClient([])
    store = SchemaCacheFile(tmp_path / "schema.json")
    store.save("database-id", "old-source", REQUIRED_SCHEMA)
    def query(**kwargs):
        if kwargs["data_source_id"] == "old-source":
            raise missing_source()
        return {"results": []}
    client.data_sources.responses["query"] = query
    writer = NotionWriter(client, "database-id", schema_store=store)
    args = {"upsert": (ENTRY,), "list_recent": (), "find_existing": (ENTRY.word,)}
    getattr(writer, operation)(*args[operation])
    assert len(client.databases.calls) == 1
    assert [kw["data_source_id"] for name, kw in client.data_sources.calls if name == "query"] == [
        "old-source", "data-source-id",
    ]
    assert store.load("database-id")[0] == "data-source-id"


def test_missing_cached_field_fetches_fresh_schema(tmp_path):
    client = FakeClient([])
    store = SchemaCacheFile(tmp_path / "schema.json")
    store.save("database-id", "data-source-id", {})
    NotionWriter(client, "database-id", schema_store=store).upsert(ENTRY)
    assert len(client.databases.calls) == 1
    assert store.load("database-id")[1] == REQUIRED_SCHEMA


def test_fresh_schema_request_failure_is_not_retried(tmp_path):
    client = FakeClient([])
    client.data_sources.responses["query"] = missing_source()
    writer = NotionWriter(client, "database-id", schema_store=SchemaCacheFile(tmp_path / "schema.json"))
    with pytest.raises(NotionWriteError):
        writer.upsert(ENTRY)
    assert len(client.databases.calls) == 1
    assert [name for name, _ in client.data_sources.calls] == ["retrieve", "query"]


def test_schema_file_rejects_other_ids_expiry_and_corrupt_json(tmp_path):
    now = [100.0]
    path = tmp_path / "cache.json"
    store = SchemaCacheFile(path, clock=lambda: now[0])
    store.save("db", "source", REQUIRED_SCHEMA)
    assert store.load("db") == ("source", REQUIRED_SCHEMA)
    assert store.load("other") is None
    now[0] += 7 * 86400
    assert store.load("db") is None
    path.write_text("{broken", encoding="utf-8")
    assert store.load("db") is None
    store.clear()
    assert not path.exists()


def test_large_payload_reduces_nested_batch_without_losing_content(monkeypatch):
    import notion_writer
    monkeypatch.setattr(notion_writer, "_MAX_REQUEST_BYTES", 1000)
    blocks = build_blocks(large_entry(182))
    payload, remaining = notion_writer._nested_payload(blocks)
    first = payload["children"][0]["toggle"]["children"]
    assert 0 < len(first) < 100
    assert notion_writer._fits_request(payload)
    assert first + remaining == blocks


def test_failed_archive_does_not_replay_page_creation(tmp_path):
    client = FakeClient([])
    store = SchemaCacheFile(tmp_path / "schema.json")
    store.save("database-id", "data-source-id", REQUIRED_SCHEMA)
    client.blocks.children.responses["list"] = {"results": [_managed_toggle("managed")]}
    client.blocks.children.responses["append"] = missing_source()
    client.pages.responses["update"] = RequestTimeoutError()
    with pytest.raises(NotionWriteError):
        NotionWriter(client, "database-id", schema_store=store).upsert(large_entry())
    assert [name for name, _ in client.pages.calls] == ["create", "update"]
