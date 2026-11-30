import os
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import gui
from gui import OxfordToNotionWindow
from history_store import ImportHistoryItem
from import_service import ImportResult
from settings_store import StoredNotionSettings
from update_checker import UpdateInfo


class HoldingThreadPool:
    def __init__(self, *_args):
        self.jobs = []

    def setMaxThreadCount(self, _count):
        pass

    def start(self, worker):
        self.jobs.append(worker)


def make_window(
    monkeypatch,
    *,
    history=None,
    history_adder=None,
    history_link_target="notion",
    recent_sync_func=lambda: [],
    enable_recent_sync=False,
):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        gui,
        "read_notion_settings",
        lambda: StoredNotionSettings("token", "database"),
    )
    monkeypatch.setattr(gui, "read_app_language", lambda: "zh-CN")
    monkeypatch.setattr(gui, "save_app_language", lambda _language: None)
    monkeypatch.setattr(gui, "read_history_link_target", lambda: history_link_target)
    saved_targets = []
    monkeypatch.setattr(gui, "save_history_link_target", saved_targets.append)
    if enable_recent_sync:
        monkeypatch.setattr(gui, "QThreadPool", HoldingThreadPool)
    window = OxfordToNotionWindow(
        history_reader=lambda: list(history or []),
        history_adder=history_adder or (lambda *_args: list(history or [])),
        history_replacer=lambda records: records,
        recent_sync_func=recent_sync_func,
        enable_recent_sync=enable_recent_sync,
        start_update_check=False,
    )
    return app, window, saved_targets


def item(word, url=None, oxford_url=None):
    return ImportHistoryItem(
        word,
        url or f"https://www.notion.so/{word}",
        datetime(2026, 7, 12, tzinfo=timezone.utc).isoformat(),
        oxford_url,
    )


def test_reimport_uses_existing_import_flow_and_ignores_busy(monkeypatch):
    _app, window, _saved = make_window(monkeypatch, history=[item("emit")])
    monkeypatch.setattr(window, "thread_pool", HoldingThreadPool())
    window.reimport_history_item(item("emit"))
    assert window.word_entry.text() == "emit"
    assert len(window.thread_pool.jobs) == 1
    window.reimport_history_item(item("other"))
    assert window.word_entry.text() == "emit"
    assert len(window.thread_pool.jobs) == 1
    window.set_busy(False)
    window.close()


def test_history_menu_has_reimport_and_explanation(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    menu = window.build_history_menu(item("emit"))
    assert len(menu.actions()) == 4
    assert "重新导入" in menu.actions()[0].text()
    assert "?" in menu.actions()[1].text()
    window.close()


def test_history_menu_offers_both_destinations(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    opened = []
    monkeypatch.setattr(window, "open_external_url", opened.append)
    menu = window.build_history_menu(item("emit", "https://notion.so/emit", "https://www.oxfordlearnersdictionaries.com/definition/english/emit"))
    menu.actions()[2].trigger()
    menu.actions()[3].trigger()
    assert opened == ["https://www.oxfordlearnersdictionaries.com/definition/english/emit", "https://notion.so/emit"]
    window.close()


def test_failed_import_retries_original_word_with_stage(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    pool = HoldingThreadPool()
    monkeypatch.setattr(window, "thread_pool", pool)
    window.word_entry.setText("emit")
    window.start_import()
    window.show_import_progress("stage_save", {})
    window.finish_error("offline")
    assert "保存" in window.status_label.text()
    window.word_entry.setText("something else")
    window.retry_failed_import()
    assert pool.jobs[-1].word == "emit"
    window.set_busy(False)
    window.close()


def test_batch_continues_after_failure_and_retries_only_failed_row(monkeypatch):
    from batch_import import BatchImportDialog
    _app, window, _saved = make_window(monkeypatch)
    pool = HoldingThreadPool()
    monkeypatch.setattr(window, "thread_pool", pool)
    calls = []
    def importer(word):
        calls.append(word)
        if word == "bad" and calls.count("bad") == 1:
            raise ValueError("offline")
        return ImportResult(word, "https://notion.so/" + word, "https://example.test/" + word)
    window.import_func = importer
    dialog = BatchImportDialog(window)
    dialog.entry.setPlainText("good,bad\nlast")
    dialog.start_batch()
    assert len(pool.jobs) == 1
    pool.jobs[0].run()
    pool.jobs[1].run()
    pool.jobs[2].run()
    assert calls == ["good", "bad", "last"]
    assert not dialog.busy
    dialog.retry(1)
    pool.jobs[3].run()
    assert calls == ["good", "bad", "last", "bad"]
    assert not dialog.busy
    dialog.close()
    window.close()


def test_batch_real_worker_queue_finishes_and_unlocks_ui(monkeypatch):
    import time
    from batch_import import BatchImportDialog
    app, window, _saved = make_window(monkeypatch)
    calls = []
    def importer(word):
        calls.append(word)
        return ImportResult(word, "https://notion.so/" + word, "https://example.test/" + word)
    window.import_func = importer
    dialog = BatchImportDialog(window)
    dialog.entry.setPlainText("one\ntwo")
    dialog.start_batch()
    deadline = time.monotonic() + 5
    while dialog.busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert not dialog.busy
    assert calls == ["one", "two"]
    assert window.import_button.isEnabled()
    window.thread_pool.waitForDone()
    dialog.close()
    window.close()


def test_partial_success_has_cleanup_only_action(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    pool = HoldingThreadPool()
    monkeypatch.setattr(window, "thread_pool", pool)
    calls = []
    clean = ImportResult("emit", "https://notion.so/emit", "https://example.test/emit")
    partial = ImportResult("emit", clean.page_url, clean.oxford_url,
                           cleanup_retry=lambda: calls.append("cleanup") or clean)
    window.finish_success(partial)
    assert not window.cleanup_button.isHidden()
    assert "已保存" in window.status_label.text()
    window.retry_cleanup()
    assert window._import_busy
    pool.jobs[0].run()
    assert calls == ["cleanup"]
    assert window.cleanup_button.isHidden()
    window.close()


def test_close_waits_for_import_and_sync(monkeypatch):
    from PySide6.QtGui import QCloseEvent
    _app, window, _saved = make_window(monkeypatch)
    monkeypatch.setattr(gui.QTimer, "singleShot", lambda *_args: None)
    for attribute in ["_import_busy", "_recent_sync_running"]:
        setattr(window, attribute, True)
        event = QCloseEvent()
        window.closeEvent(event)
        assert not event.isAccepted()
        assert "等待" in window.status_label.text()
        setattr(window, attribute, False)
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    window.close()


def test_real_progress_text_is_localized(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    window.show_import_progress("stage_retry", {"attempt": 2, "total": 3})
    assert "2/3" in window.status_label.text()
    assert "重试" in window.status_label.text()
    window.close()


def test_empty_history_and_no_update_are_hidden(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)

    assert window.history_section.isHidden()
    assert window.update_banner.isHidden()

    window.close()


def test_history_buttons_show_five_items_and_open_notion(monkeypatch):
    history = [item(word) for word in ["wonderful", "brutality", "refusal", "one", "two"]]
    _app, window, _saved = make_window(monkeypatch, history=history)
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))

    assert not window.history_section.isHidden()
    assert [button.text() for button in window.history_buttons] == [
        "wonderful ↗",
        "brutality ↗",
        "refusal ↗",
        "one ↗",
        "two ↗",
    ]

    window.history_buttons[1].click()
    assert opened == ["https://www.notion.so/brutality"]
    window.close()


def test_second_history_row_has_bottom_clearance_at_minimum_window_size(monkeypatch):
    history = [item(word) for word in ["fraternize", "banana", "add", "apple"]]
    app, window, _saved = make_window(monkeypatch, history=history)

    window.resize(window.minimumSize())
    window.show()
    app.processEvents()

    last_button = window.history_buttons[-1]
    button_bottom = last_button.mapTo(
        window.history_section,
        last_button.rect().bottomLeft(),
    ).y()

    bottom_clearance = window.history_section.height() - button_bottom - 1

    assert bottom_clearance >= 8
    window.close()


def test_success_controls_fit_without_resizing_or_clipping_history(monkeypatch):
    history = [
        item(word)
        for word in ["predispose", "assassinate", "propagandist", "fraternize", "banana"]
    ]
    app, window, _saved = make_window(
        monkeypatch,
        history=history,
        history_adder=lambda *_args: history,
    )
    window.resize(window.minimumSize())
    window.show()
    app.processEvents()
    initial_height = window.height()

    window.finish_success(
        ImportResult(
            "predispose",
            "https://www.notion.so/predispose",
            "https://www.oxfordlearnersdictionaries.com/definition/english/predispose",
        )
    )
    app.processEvents()

    last_button = window.history_buttons[-1]
    button_bottom = last_button.mapTo(
        window.history_section,
        last_button.rect().bottomLeft(),
    ).y()
    bottom_clearance = window.history_section.height() - button_bottom - 1

    assert window.height() == initial_height
    assert window.height() >= window.sizeHint().height()
    assert bottom_clearance >= 8
    window.close()


def test_successful_import_persists_and_refreshes_history(monkeypatch):
    current = []

    def add(word, url, oxford_url):
        current[:] = [item(word, url, oxford_url)]
        return list(current)

    _app, window, _saved = make_window(
        monkeypatch,
        history=current,
        history_adder=add,
    )
    window.history_reader = lambda: list(current)

    window.finish_success(
        ImportResult(
            "brutality",
            "https://www.notion.so/brutality",
            "https://www.oxfordlearnersdictionaries.com/definition/english/brutality",
        )
    )

    assert not window.history_section.isHidden()
    assert [button.text() for button in window.history_buttons] == ["brutality ↗"]
    window.close()


def test_new_update_banner_is_clickable_and_retranslates(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    info = UpdateInfo(
        "1.5.0",
        "https://github.com/johnny05285514-code/oxford-to-notion/releases/tag/v1.5.0",
    )

    window.show_update(info)

    assert not window.update_banner.isHidden()
    assert window.update_label.text() == "发现新版本 v1.5.0"
    assert window.update_button.text() == "查看更新"
    window.update_button.click()
    assert opened == [info.release_url]

    window.set_language("en")
    assert window.update_label.text() == "A new version is available: v1.5.0"
    assert window.update_button.text() == "View update"
    assert window.history_title.text() == "Recently imported"
    window.close()


def test_showing_no_update_hides_existing_banner(monkeypatch):
    _app, window, _saved = make_window(monkeypatch)
    window.show_update(UpdateInfo("1.5.0", "https://github.com/example/release"))

    window.show_update(None)

    assert window.update_banner.isHidden()
    window.close()


def test_history_buttons_open_oxford_for_existing_items(monkeypatch):
    history = [item("mother's")]
    _app, window, _saved = make_window(
        monkeypatch,
        history=history,
        history_link_target="oxford",
    )
    opened = []
    monkeypatch.setattr(
        gui.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )

    window.history_buttons[0].click()

    assert opened == [
        "https://www.oxfordlearnersdictionaries.com/search/english/direct/?q=mother%27s"
    ]
    window.close()


def test_history_button_opens_saved_oxford_source_url_without_search_redirect(
    monkeypatch,
):
    oxford_url = (
        "https://www.oxfordlearnersdictionaries.com/"
        "definition/english/emit?q=emitted"
    )
    history = [
        SimpleNamespace(
            word="emit",
            page_url="https://www.notion.so/emit",
            imported_at=datetime(2026, 7, 12, tzinfo=timezone.utc).isoformat(),
            oxford_url=oxford_url,
        )
    ]
    _app, window, _saved = make_window(
        monkeypatch,
        history=history,
        history_link_target="oxford",
    )
    opened = []
    monkeypatch.setattr(
        gui.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )

    window.history_buttons[0].click()

    assert opened == [oxford_url]
    window.close()


def test_successful_import_passes_oxford_source_url_to_history(monkeypatch):
    added = []

    def add(*values):
        added.append(values)
        return []

    _app, window, _saved = make_window(monkeypatch, history_adder=add)
    result = SimpleNamespace(
        word="emit",
        page_url="https://www.notion.so/emit",
        oxford_url=(
            "https://www.oxfordlearnersdictionaries.com/"
            "definition/english/emit?q=emitted"
        ),
    )

    window.finish_success(result)

    assert added == [(result.word, result.page_url, result.oxford_url)]
    window.close()


def test_recent_search_matches_substrings_case_insensitively(monkeypatch):
    history = [item(word) for word in ["wonderful", "emitted", "emitter"]]
    _app, window, _saved = make_window(monkeypatch, history=history)

    window.show_recent_page()
    window.recent_search_entry.setText("MIT")

    assert [button.property("word") for button in window.recent_buttons] == [
        "emitted",
        "emitter",
    ]
    assert window.recent_empty_label.isHidden()
    window.close()


def test_recent_search_shows_no_match_and_clears_back_to_all_items(monkeypatch):
    history = [item(word) for word in ["brutality", "wonderful"]]
    _app, window, _saved = make_window(monkeypatch, history=history)
    window.set_language("en")

    window.show_recent_page()
    window.recent_search_entry.setText("zzz")

    assert window.recent_buttons == []
    assert window.recent_empty_label.text() == "No matching imported words."

    window.recent_search_entry.setText("   ")

    assert [button.property("word") for button in window.recent_buttons] == [
        "brutality",
        "wonderful",
    ]
    window.close()


def test_recent_search_keeps_import_summary_and_filtered_link_target(monkeypatch):
    history = [
        item("wonderful"),
        item("emitted", "https://www.notion.so/emitted"),
        item("emitter", "https://www.notion.so/emitter"),
        item("brutality"),
        item("refusal"),
        item("sixth"),
    ]
    _app, window, _saved = make_window(monkeypatch, history=history)
    opened = []
    monkeypatch.setattr(
        gui.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )

    window.show_recent_page()
    window.recent_search_entry.setText("emit")

    assert [button.property("word") for button in window.history_buttons] == [
        "wonderful",
        "emitted",
        "emitter",
        "brutality",
        "refusal",
    ]
    window.recent_buttons[0].click()
    assert opened == ["https://www.notion.so/emitted"]
    window.close()


def test_recent_search_hides_replaced_buttons_immediately(monkeypatch):
    history = [item(word) for word in ["wonderful", "emitted", "emitter"]]
    app, window, _saved = make_window(monkeypatch, history=history)
    window.show_recent_page()
    window.show()
    app.processEvents()
    original_buttons = list(window.recent_buttons)

    window.recent_search_entry.setText("mit")

    assert all(button.isHidden() for button in original_buttons)
    window.close()


def test_enabled_performance_diagnostics_shows_import_timing(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        gui,
        "read_notion_settings",
        lambda: StoredNotionSettings("token", "database"),
    )
    monkeypatch.setattr(gui, "read_app_language", lambda: "en")
    monkeypatch.setattr(gui, "read_performance_diagnostics", lambda: True)
    window = OxfordToNotionWindow(start_update_check=False)

    result = ImportResult(
        "brutality",
        "https://www.notion.so/brutality",
        "https://www.oxfordlearnersdictionaries.com/definition/english/brutality",
        timing=SimpleNamespace(
            oxford_seconds=0.4,
            notion_check_seconds=0.2,
            notion_write_seconds=0.6,
            total_seconds=1.2,
        ),
    )
    window.finish_success(result)

    assert "Oxford 0.4s" in window.status_label.text()
    assert "Total 1.2s" in window.status_label.text()
    window.close()
    assert app is not None


def test_saving_oxford_target_refreshes_all_history_buttons(monkeypatch):
    history = [item("brutality")]
    _app, window, saved = make_window(monkeypatch, history=history)
    opened = []
    monkeypatch.setattr(
        gui.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )
    window.show_settings_page()
    oxford_index = window.history_target_combo.findData("oxford")
    window.history_target_combo.setCurrentIndex(oxford_index)

    window.save_settings()
    window.history_buttons[0].click()

    assert saved == ["oxford"]
    assert opened == [
        "https://www.oxfordlearnersdictionaries.com/search/english/direct/?q=brutality"
    ]
    window.close()


def test_success_button_still_opens_notion_when_history_target_is_oxford(monkeypatch):
    _app, window, _saved = make_window(
        monkeypatch,
        history_link_target="oxford",
    )
    opened = []
    monkeypatch.setattr(
        gui.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )
    window.finish_success(
        ImportResult(
            "emit",
            "https://www.notion.so/emit",
            "https://www.oxfordlearnersdictionaries.com/definition/english/emit?q=emitted",
        )
    )

    window.open_button.click()

    assert opened == ["https://www.notion.so/emit"]
    window.close()


def test_english_success_history_and_footer_do_not_overlap(monkeypatch):
    history = [
        item(word)
        for word in [
            "predispose",
            "assassinate",
            "propagandist",
            "formidable",
            "attitudinal",
        ]
    ]
    app, window, _saved = make_window(
        monkeypatch,
        history=history,
        history_adder=lambda *_args: history,
    )
    window.set_language("en")
    window.resize(window.minimumSize())
    window.show()
    app.processEvents()

    window.finish_success(
        ImportResult(
            "predispose",
            "https://www.notion.so/predispose",
            "https://www.oxfordlearnersdictionaries.com/definition/english/predispose",
        )
    )
    app.processEvents()

    rendered_text_width = window.status_label.fontMetrics().horizontalAdvance(
        window.status_label.text()
    )
    last_button = window.history_buttons[-1]
    footer_bottom = window.footer_label.mapTo(
        window,
        window.footer_label.rect().bottomLeft(),
    ).y()
    content_bottom = window.centralWidget().mapTo(
        window,
        window.centralWidget().rect().bottomLeft(),
    ).y()

    assert rendered_text_width <= window.status_label.width()
    assert last_button.mapTo(window, last_button.rect().bottomLeft()).y() <= window.height()
    assert footer_bottom <= content_bottom
    window.close()


def test_language_change_does_not_resize_minimum_window(monkeypatch):
    app, window, _saved = make_window(monkeypatch)
    window.show_settings_page()
    window.show()
    app.processEvents()
    window.resize(window.minimumSize())
    app.processEvents()
    size_before = window.size()

    window.set_language("en")
    app.processEvents()

    assert window.size() == size_before
    window.close()


def test_recent_sync_success_replaces_visible_history(monkeypatch):
    cached = [item("cached")]
    synced = [item("windows-word"), item("mac-word")]
    _app, window, _saved = make_window(
        monkeypatch,
        history=cached,
        recent_sync_func=lambda: synced,
        enable_recent_sync=True,
    )
    worker = window.recent_sync_thread_pool.jobs[-1]

    worker.run()

    assert [entry.word for entry in window.current_history] == [
        "windows-word",
        "mac-word",
    ]
    assert window.recent_sync_notice.isHidden()
    window.close()


def test_recent_sync_failure_keeps_cache_and_shows_notice(monkeypatch):
    cached = [item("cached")]

    def fail():
        raise RuntimeError("offline")

    _app, window, _saved = make_window(
        monkeypatch,
        history=cached,
        recent_sync_func=fail,
        enable_recent_sync=True,
    )
    window.recent_sync_thread_pool.jobs[-1].run()

    assert [entry.word for entry in window.current_history] == ["cached"]
    assert "本机记录" in window.recent_sync_notice.text()
    window.close()


def test_recent_sync_honors_sixty_seconds_and_one_running_job(monkeypatch):
    _app, window, _saved = make_window(monkeypatch, enable_recent_sync=False)
    now = [0.0]
    window.recent_sync_clock = lambda: now[0]
    window.recent_sync_thread_pool = HoldingThreadPool()
    window.enable_recent_sync = True

    window.start_recent_sync()
    window.start_recent_sync()
    assert len(window.recent_sync_thread_pool.jobs) == 1

    window._recent_sync_running = False
    now[0] = 30.0
    window.start_recent_sync()
    assert len(window.recent_sync_thread_pool.jobs) == 1

    now[0] = 61.0
    window.start_recent_sync()
    assert len(window.recent_sync_thread_pool.jobs) == 2
    window.close()


def test_successful_import_is_immediate_and_forces_recent_sync(monkeypatch):
    local = [item("emitted")]
    _app, window, _saved = make_window(
        monkeypatch,
        history_adder=lambda *_args: local,
        enable_recent_sync=False,
    )
    window.recent_sync_thread_pool = HoldingThreadPool()
    window.enable_recent_sync = True

    window.finish_success(
        ImportResult(
            "emitted",
            "https://www.notion.so/emitted",
            "https://www.oxfordlearnersdictionaries.com/definition/english/emit",
        )
    )

    assert [entry.word for entry in window.current_history] == ["emitted"]
    assert len(window.recent_sync_thread_pool.jobs) == 1
    window.close()


def test_recent_sync_failure_notice_retranslates(monkeypatch):
    def fail():
        raise RuntimeError("offline")

    _app, window, _saved = make_window(
        monkeypatch,
        recent_sync_func=fail,
        enable_recent_sync=True,
    )
    window.recent_sync_thread_pool.jobs[-1].run()

    window.set_language("en")

    assert "cached history" in window.recent_sync_notice.text()
    window.close()


def test_stale_sync_cannot_overwrite_import_and_queues_one_refresh(monkeypatch):
    old, new = item("old"), item("new")
    snapshots = iter([[old], [new, old]])
    _app, window, _saved = make_window(
        monkeypatch, history=[old], history_adder=lambda *_: [new, old],
        recent_sync_func=lambda: next(snapshots), enable_recent_sync=True,
    )
    writes = []
    window.history_replacer = lambda records: writes.append(records) or records
    window.finish_success(ImportResult(new.word, new.page_url, "https://example.com/new"))
    window.start_recent_sync(force=True)
    window.recent_sync_thread_pool.jobs[0].run()
    assert window.current_history == [new, old]
    assert writes == []
    assert len(window.recent_sync_thread_pool.jobs) == 2
    window.recent_sync_thread_pool.jobs[1].run()
    assert writes == [[new, old]]
    window.close()


def test_post_import_sync_can_still_lag_and_must_keep_new_word(monkeypatch):
    old, new = item("old"), item("afterwards")
    snapshots = iter([[old], [old], [new, old], [old]])
    _app, window, _saved = make_window(
        monkeypatch, history=[old], history_adder=lambda *_: [new, old],
        recent_sync_func=lambda: next(snapshots), enable_recent_sync=True,
    )
    writes = []
    window.history_replacer = lambda records: writes.append(records) or records
    window.finish_success(ImportResult(new.word, new.page_url, new.oxford_url))
    window.recent_sync_thread_pool.jobs[0].run()
    window.recent_sync_thread_pool.jobs[1].run()
    assert window.current_history == [new, old]
    assert writes[-1] == [new, old]
    window.start_recent_sync(force=True)
    window.recent_sync_thread_pool.jobs[2].run()
    assert window.current_history == [new, old]
    window.start_recent_sync(force=True)
    window.recent_sync_thread_pool.jobs[3].run()
    assert window.current_history == [old]
    window.close()


def test_cache_failure_shows_remote_records_and_specific_notice(monkeypatch):
    fresh = [item("fresh")]
    _app, window, _saved = make_window(
        monkeypatch, recent_sync_func=lambda: fresh, enable_recent_sync=True,
    )
    def fail(_records):
        raise OSError("disk full")
    window.history_replacer = fail
    window.recent_sync_thread_pool.jobs[0].run()
    assert window.current_history == fresh
    assert not window.recent_sync_notice.isHidden()
    window.set_language("en")
    assert "could not be saved" in window.recent_sync_notice.text()
    window.show_recent_page()
    assert window.current_history == fresh
    window.close()


def test_failed_stale_sync_also_schedules_followup(monkeypatch):
    def fail():
        raise RuntimeError("offline")
    _app, window, _saved = make_window(
        monkeypatch, history=[item("local")], recent_sync_func=fail,
        enable_recent_sync=True,
    )
    window.start_recent_sync(force=True)
    window.recent_sync_thread_pool.jobs[0].run()
    assert len(window.recent_sync_thread_pool.jobs) == 2
    assert window._recent_sync_running
    window.recent_sync_thread_pool.jobs[1].run()
    assert not window._recent_sync_running
    assert not window.recent_sync_notice.isHidden()
    assert window.current_history == [item("local")]
    window.close()


def test_import_stays_successful_when_local_cache_cannot_be_saved(monkeypatch):
    def fail(*_args):
        raise PermissionError("read only")
    _app, window, _saved = make_window(
        monkeypatch, history=[item("old")], history_adder=fail,
    )
    window.finish_success(ImportResult("new", "https://notion.so/new", "https://example.com/new"))
    assert [record.word for record in window.current_history] == ["new", "old"]
    assert window.current_page_url == "https://notion.so/new"
    assert "未能保存" in window.recent_sync_notice.text()
    assert window.word_entry.isEnabled()
    window.close()
