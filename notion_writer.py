import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter, monotonic, time
from typing import Any
from urllib.parse import urlparse

import httpx
from notion_client.errors import APIErrorCode, APIResponseError, HTTPResponseError, RequestTimeoutError

from exceptions import NotionSchemaError, NotionSyncError, NotionWriteError
from history_store import ImportHistoryItem
from models import WordEntry


RICH_TEXT_LIMIT = 2000
BLOCK_BATCH_SIZE = 100
_MAX_REQUEST_BYTES = 500_000
_UNQUERIED = object()
MANAGED_BLOCK_TITLE = "Oxford content — managed by Oxford to Notion"
REQUIRED_SCHEMA = {
    "Name": "title",
    "Word": "rich_text",
    "Part of Speech": "select",
    "Countability": "rich_text",
    "Plural Form": "rich_text",
    "Definitions": "rich_text",
    "Examples": "rich_text",
    "Source URL": "url",
    "Added Date": "date",
}


@dataclass(frozen=True, slots=True)
class NotionTiming:
    check_seconds: float
    write_seconds: float


def rich_text(text: str) -> list[dict[str, Any]]:
    return [
        {"type": "text", "text": {"content": text[index : index + RICH_TEXT_LIMIT]}}
        for index in range(0, len(text), RICH_TEXT_LIMIT)
    ]


def _text_block(block_type: str, text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": block_type,
        block_type: {"rich_text": rich_text(text)},
    }


def build_properties(entry: WordEntry, added_date: date | None = None) -> dict[str, Any]:
    labels = list(
        dict.fromkeys(label for definition in entry.definitions for label in definition.countability)
    )
    definitions = "\n".join(f"{item.number}. {item.text}" for item in entry.definitions)
    examples = "\n".join(
        f"{item.number}. {example}"
        for item in entry.definitions
        for example in item.examples
    )
    properties: dict[str, Any] = {
        "Name": {"title": rich_text(entry.word)},
        "Word": {"rich_text": rich_text(entry.word)},
        "Part of Speech": {"select": {"name": entry.part_of_speech}},
        "Countability": {"rich_text": rich_text(", ".join(labels))},
        "Plural Form": {"rich_text": rich_text(entry.plural_form or "")},
        "Definitions": {"rich_text": rich_text(definitions)},
        "Examples": {"rich_text": rich_text(examples)},
        "Source URL": {"url": entry.source_url},
    }
    if added_date is not None:
        properties["Added Date"] = {"date": {"start": added_date.isoformat()}}
    return properties


def build_blocks(entry: WordEntry) -> list[dict[str, Any]]:
    blocks = [_text_block("heading_1", f"{entry.word} {entry.part_of_speech}")]
    if entry.plural_form:
        blocks.append(_text_block("paragraph", f"Plural: {entry.plural_form}"))
    for item in entry.definitions:
        suffix = " ".join(item.countability)
        title = f"{item.number}." + (f" {suffix}" if suffix else "")
        blocks.append(_text_block("heading_2", title))
        blocks.append(_text_block("paragraph", item.text))
        blocks.extend(_text_block("bulleted_list_item", example) for example in item.examples)
    blocks.append(_text_block("paragraph", f"Source: {entry.source_url}"))
    return blocks


def build_managed_container(children=None) -> dict[str, Any]:
    """Return the marker block that owns only app-generated Oxford content."""
    toggle = {"rich_text": rich_text(MANAGED_BLOCK_TITLE)}
    if children is not None:
        toggle["children"] = children[:BLOCK_BATCH_SIZE]
    return {
        "object": "block",
        "type": "toggle",
        "toggle": toggle,
    }


def _fits_request(payload):
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= _MAX_REQUEST_BYTES


def _nested_payload(blocks, **page_fields):
    first = blocks[:BLOCK_BATCH_SIZE]
    while True:
        payload = {**page_fields, "children": [build_managed_container(first)]}
        if not first or _fits_request(payload):
            return payload, blocks[len(first):]
        first = first[:len(first) // 2]


class SchemaCacheFile:
    def __init__(self, path: Path, clock=None):
        self.path = Path(path)
        self.clock = clock or time

    def load(self, database_id):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["database_id"] != database_id or not 0 <= self.clock() - data["saved_at"] < 7 * 86400:
                return None
            source_id = data["data_source_id"]
            types = data["property_types"]
            if not isinstance(source_id, str) or not source_id or not all(isinstance(value, str) for value in types.values()):
                return None
            return source_id, {name: {"type": value} for name, value in types.items()}
        except Exception:
            return None

    def save(self, database_id, data_source_id, schema):
        temporary = None
        try:
            data = dict(database_id=database_id, data_source_id=data_source_id,
                        property_types={name: prop["type"] for name, prop in schema.items()},
                        saved_at=self.clock())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8") as stream:
                temporary = Path(stream.name)
                json.dump(data, stream)
            os.replace(temporary, self.path)
        except Exception:
            pass
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except Exception:
                    pass

    def clear(self):
        try:
            self.path.unlink(missing_ok=True)
        except Exception:
            pass


class NotionWriter:
    def __init__(
        self,
        client: Any,
        database_id: str,
        today: Callable[[], date] = lambda: datetime.now(timezone.utc),
        clock: Callable[[], float] = perf_counter,
        cache_clock: Callable[[], float] = monotonic,
        schema_store: SchemaCacheFile | None = None,
    ) -> None:
        self.client = client
        self.database_id = database_id
        self.today = today
        self.clock = clock
        self.last_timing: NotionTiming | None = None
        self.cache_clock = cache_clock
        self._schema_cache = None
        self._schema_cached_at = 0.0
        self.schema_store = schema_store
        self._used_cached_schema = False
        self.pending_cleanup = []
        self.progress = lambda _stage, **_values: None

    def validate_connection(self) -> str:
        """Validate database access and schema without writing any data."""
        self._clear_schema()
        data_source_id, schema = self._resolve_data_source(allow_cache=False)
        self._validate_schema(schema)
        return data_source_id

    @staticmethod
    def _plain_text_property(properties: dict[str, Any], name: str) -> str:
        prop = properties.get(name, {})
        parts = prop.get(prop.get("type", ""), [])
        return "".join(
            part.get("plain_text") or part.get("text", {}).get("content", "")
            for part in parts
        ).strip()

    @staticmethod
    def _safe_web_url(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return normalized

    @classmethod
    def _recent_item(cls, page: dict[str, Any]) -> ImportHistoryItem | None:
        properties = page.get("properties", {})
        word = cls._plain_text_property(properties, "Word")
        page_url = cls._safe_web_url(page.get("url"))
        source_url = cls._safe_web_url(properties.get("Source URL", {}).get("url"))
        added = properties.get("Added Date", {}).get("date") or {}
        added_at = added.get("start", "")
        if not word or not page_url or not isinstance(added_at, str):
            return None
        try:
            datetime.fromisoformat(added_at)
        except ValueError:
            return None
        return ImportHistoryItem(word.strip().lower(), page_url, added_at, source_url)

    def list_recent(self, limit: int = 100) -> list[ImportHistoryItem]:
        bounded_limit = max(1, min(limit, 100))
        def read(allow_cache):
            data_source_id, schema = self._resolve_data_source(allow_cache)
            self._validate_schema(schema)
            items = []
            cursor = None
            seen_cursors = set()
            for _ in range(10):
                kwargs = dict(
                    data_source_id=data_source_id,
                    sorts=[{"property": "Added Date", "direction": "descending"}],
                    page_size=bounded_limit,
                    filter_properties=["Word", "Source URL", "Added Date"],
                )
                if cursor:
                    kwargs["start_cursor"] = cursor
                response = self.client.data_sources.query(**kwargs)
                items.extend(
                    item for page in response.get("results", [])
                    if (item := self._recent_item(page)) is not None
                )
                if len(items) >= bounded_limit or not response.get("has_more"):
                    break
                cursor = response.get("next_cursor")
                if not cursor or cursor in seen_cursors:
                    break
                seen_cursors.add(cursor)
            return items[:bounded_limit]
        try:
            return self._with_schema_refresh(read)
        except NotionSchemaError:
            self._schema_cache = None
            raise
        except (
            APIResponseError,
            HTTPResponseError,
            RequestTimeoutError,
            httpx.RequestError,
            OSError,
        ) as exc:
            self._schema_cache = None
            raise NotionSyncError("Notion recent history request failed.") from exc

    def _query_existing(self, data_source_id, word):
        return self.client.data_sources.query(
            data_source_id=data_source_id,
            filter={"property": "Word", "rich_text": {"equals": word}},
            page_size=1,
        ).get("results", [])

    def find_existing(self, word):
        def find(allow_cache):
            data_source_id, schema = self._resolve_data_source(allow_cache)
            self._validate_schema(schema)
            return self._query_existing(data_source_id, word)

        return self._with_schema_refresh(find)

    def upsert(self, entry: WordEntry, existing=_UNQUERIED) -> str:
        self.last_timing = None
        self.pending_cleanup = []
        self.progress("stage_notion")
        started_at = self.clock()
        def write(allow_cache):
            data_source_id, schema = self._resolve_data_source(allow_cache)
            self._validate_schema(schema)
            matches = self._query_existing(data_source_id, entry.word) if existing is _UNQUERIED or not allow_cache else existing
            checked_at = self.clock()
            blocks = build_blocks(entry)
            self.progress("stage_save")
            if matches:
                page = matches[0]
                old_managed_ids = self._managed_child_ids(page["id"])
                unchanged = len(old_managed_ids) == 1 and self._same_content(
                    self._list_children(old_managed_ids[0]), blocks
                )
                new_managed_id = old_managed_ids[0] if unchanged else self._append_managed_container(page["id"], blocks)
                try:
                    updated = self.client.pages.update(
                        page_id=page["id"],
                        properties=build_properties(entry, self.today()),
                    )
                except Exception:
                    try:
                        if not unchanged:
                            self.client.blocks.delete(block_id=new_managed_id)
                    except Exception:
                        # An incomplete rollback makes replaying the write unsafe.
                        self._used_cached_schema = False
                    raise
                self.pending_cleanup = [block_id for block_id in old_managed_ids if block_id != new_managed_id]
                self.retry_cleanup()
                page_url = updated.get("url") or page.get("url") or page["id"]

            else:
                payload, remaining = _nested_payload(
                    blocks,
                    parent={"type": "data_source_id", "data_source_id": data_source_id},
                    properties=build_properties(entry, self.today()),
                )
                page = self.client.pages.create(**payload)
                try:
                    if remaining:
                        managed_ids = self._managed_child_ids(page["id"])
                        if len(managed_ids) != 1:
                            raise NotionWriteError("Notion did not return a unique managed content block.")
                        self._append_batches(managed_ids[0], remaining)
                except Exception:
                    try:
                        self.client.pages.update(page_id=page["id"], archived=True)
                    except Exception:
                        self._used_cached_schema = False
                    raise
                page_url = page.get("url") or page["id"]

            finished_at = self.clock()
            self.last_timing = NotionTiming(
                check_seconds=checked_at - started_at,
                write_seconds=finished_at - checked_at,
            )
            return page_url
        try:
            return self._with_schema_refresh(write)
        except NotionSchemaError:
            self._schema_cache = None
            raise
        except (
            APIResponseError,
            HTTPResponseError,
            RequestTimeoutError,
            httpx.RequestError,
            OSError,
        ) as exc:
            self._schema_cache = None
            raise NotionWriteError("Notion API request failed. Check the token, database sharing, and permissions.") from exc

    def _clear_schema(self):
        self._schema_cache = None
        if self.schema_store is not None:
            self.schema_store.clear()

    def _with_schema_refresh(self, operation):
        try:
            return operation(True)
        except (NotionSchemaError, APIResponseError) as exc:
            if not self._used_cached_schema:
                raise
            if isinstance(exc, APIResponseError) and exc.code not in {
                APIErrorCode.ObjectNotFound, APIErrorCode.ValidationError,
            }:
                raise
            self._clear_schema()
            return operation(False)

    def _resolve_data_source(self, allow_cache=True) -> tuple[str, dict[str, Any]]:
        self._used_cached_schema = False
        if allow_cache:
            if self._schema_cache is not None and self.cache_clock() - self._schema_cached_at < 300:
                self._used_cached_schema = True
                return self._schema_cache
            if self.schema_store is not None:
                cached = self.schema_store.load(self.database_id)
                if cached is not None:
                    self._used_cached_schema = True
                    self._schema_cache = cached
                    self._schema_cached_at = self.cache_clock()
                    return cached
        database = self.client.databases.retrieve(database_id=self.database_id)
        sources = database.get("data_sources", [])
        if not sources:
            raise NotionSchemaError("The Notion database has no accessible data source.")
        data_source_id = sources[0]["id"]
        data_source = self.client.data_sources.retrieve(data_source_id=data_source_id)
        schema = data_source.get("properties", {})
        self._validate_schema(schema)
        self._schema_cache = data_source_id, schema
        self._schema_cached_at = self.cache_clock()
        if self.schema_store is not None:
            self.schema_store.save(self.database_id, data_source_id, schema)
        return self._schema_cache

    @staticmethod
    def _validate_schema(schema: dict[str, Any]) -> None:
        problems = []
        for name, expected_type in REQUIRED_SCHEMA.items():
            actual = schema.get(name, {}).get("type")
            if actual != expected_type:
                problems.append(f"{name} (expected {expected_type}, got {actual or 'missing'})")
        if problems:
            raise NotionSchemaError("Notion database schema mismatch: " + "; ".join(problems))

    def retry_cleanup(self):
        remaining = []
        for block_id in self.pending_cleanup:
            try:
                self.client.blocks.delete(block_id=block_id)
            except (APIResponseError, HTTPResponseError, RequestTimeoutError, httpx.RequestError, OSError):
                remaining.append(block_id)
        self.pending_cleanup = remaining

    @classmethod
    def _same_content(cls, current, desired):
        return len(current) == len(desired) and all(
            old.get("type") == new.get("type")
            and not old.get("has_children")
            and cls._block_text(old) == cls._block_text(new)
            for old, new in zip(current, desired)
        )

    def _list_children(self, block_id: str) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        cursor = None
        while True:
            kwargs = {"block_id": block_id, "page_size": 100}
            if cursor:
                kwargs["start_cursor"] = cursor
            response = self.client.blocks.children.list(**kwargs)
            blocks.extend(response.get("results", []))
            if not response.get("has_more"):
                break
            cursor = response.get("next_cursor")
        return blocks

    @staticmethod
    def _block_text(block: dict[str, Any]) -> str:
        payload = block.get(block.get("type", ""), {})
        parts = []
        for item in payload.get("rich_text", []):
            parts.append(
                item.get("plain_text")
                or item.get("text", {}).get("content", "")
            )
        return "".join(parts).strip()

    def _managed_child_ids(self, page_id: str) -> list[str]:
        return [
            block["id"]
            for block in self._list_children(page_id)
            if block.get("type") == "toggle"
            and self._block_text(block) == MANAGED_BLOCK_TITLE
        ]

    def _append_managed_container(
        self, page_id: str, blocks: list[dict[str, Any]]
    ) -> str:
        payload, remaining = _nested_payload(blocks)
        response = self.client.blocks.children.append(
            block_id=page_id,
            **payload,
        )
        results = response.get("results", [])
        if not results or not results[0].get("id"):
            raise NotionWriteError("Notion did not return the new managed content block.")
        managed_id = results[0]["id"]
        try:
            self._append_batches(managed_id, remaining)
        except Exception:
            try:
                self.client.blocks.delete(block_id=managed_id)
            except Exception:
                self._used_cached_schema = False
            raise
        return managed_id

    def _append_batches(self, page_id: str, blocks: list[dict[str, Any]]) -> None:
        index = 0
        while index < len(blocks):
            batch = blocks[index:index + BLOCK_BATCH_SIZE]
            while len(batch) > 1 and not _fits_request({"children": batch}):
                batch = batch[:len(batch) // 2]
            self.client.blocks.children.append(
                block_id=page_id,
                children=batch,
            )
            index += len(batch)
