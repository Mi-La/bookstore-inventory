"""Regresní testy databázové vrstvy inventury. Spouštět z adresáře s main.py."""

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

import main


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def isolated_paths(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    monkeypatch.setattr(main, "APP_DIR", app_dir)
    monkeypatch.setattr(main, "DEFAULT_DB_FILE", app_dir / "inventura.sqlite3")
    monkeypatch.setattr(main, "BACKUP_DIR", app_dir / "backups")
    monkeypatch.setattr(main, "DB_BACKUP_DIR", app_dir / "backups" / "db")
    monkeypatch.setattr(main, "RECENT_FILES_FILE", app_dir / "recent_files.json")
    monkeypatch.setattr(main, "CONFIG_FILE", app_dir / "config.json")
    return app_dir


@pytest.fixture
def store(isolated_paths, tmp_path):
    s = main.Store(tmp_path / "inventory.sqlite3")
    yield s
    s.close()


def add_supplier(store, name="Dodavatel A", rows=None):
    if rows is None:
        rows = [{"EAN": "8591234567890", "Množství": "10", "Název": "Testovací zboží", "Cena": "12,50"}]
    frame = pd.DataFrame(rows)
    store.add_or_update_supplier(
        None, name, "source.xlsx", "", "EAN", "Množství", frame,
        "Název" if "Název" in frame.columns else "",
        "Cena" if "Cena" in frame.columns else "",
    )
    return store.suppliers()[-1]["id"]


def counted(store, sid, ean):
    row = store.stock_row(sid, ean)
    return 0 if row is None else int(row["counted"])


def test_import_aggregates_duplicate_eans_and_parses_values(store):
    sid = add_supplier(store, rows=[
        {"EAN": "8591234567890", "Množství": "2", "Název": "Položka", "Cena": "12,50"},
        {"EAN": "8591234567890.0", "Množství": "3,0", "Název": "", "Cena": ""},
        {"EAN": "8591234567890", "Množství": "1.0", "Název": "", "Cena": ""},
        {"EAN": "", "Množství": "99", "Název": "", "Cena": ""},
    ])
    row = store.stock_row(sid, "8591234567890")
    assert row["expected"] == 6
    assert row["title"] == "Položka"
    assert row["price"] == pytest.approx(12.5)


def test_qty_value_rejects_fractional_and_accepts_whole_float_strings():
    assert main.qty_value(None) == 0
    assert main.qty_value("") == 0
    assert main.qty_value("12.0") == 12
    assert main.qty_value("12,000") == 12
    for bad in ("3,5", "3.5", 3.5):
        with pytest.raises(ValueError):
            main.qty_value(bad)


def test_import_rejects_invalid_columns_and_empty_data(store):
    with pytest.raises(ValueError):
        store.add_or_update_supplier(None, "A", "x", "", "EAN", "EAN", pd.DataFrame({"EAN": ["1"]}))
    with pytest.raises(ValueError):
        store.add_or_update_supplier(None, "A", "x", "", "EAN", "Qty", pd.DataFrame({"EAN": [""]}))


def test_supplier_refresh_preserves_count_and_metadata_for_existing_ean(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 4)
    store.add_or_update_supplier(
        sid, "Dodavatel A", "new.xlsx", "", "EAN", "Množství",
        pd.DataFrame([{"EAN": "8591234567890", "Množství": "15", "Název": "Nový název", "Cena": "20"}]),
        "Název", "Cena",
    )
    row = store.stock_row(sid, "8591234567890")
    assert row["counted"] == 4
    assert row["expected"] == 15
    assert row["title"] == "Nový název"
    assert row["price"] == pytest.approx(20)


def test_supplier_refresh_keeps_counted_ean_missing_from_new_source(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 3)
    store.add_or_update_supplier(
        sid, "Dodavatel A", "new.xlsx", "", "EAN", "Množství",
        pd.DataFrame([{"EAN": "111", "Množství": "7"}]),
    )
    old = store.stock_row(sid, "8591234567890")
    assert old is not None
    assert old["expected"] == 0
    assert old["counted"] == 3
    assert store.stock_row(sid, "111")["expected"] == 7


def test_increment_and_statistics(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 2)
    store.increment(sid, "8591234567890", 3)
    assert counted(store, sid, "8591234567890") == 5
    assert tuple(store.scan_stats()) == (5, 10, 1, 1, 1, 2)


def test_increment_rejects_zero_and_negative_quantity(store):
    sid = add_supplier(store)
    for qty in (0, -1):
        with pytest.raises(ValueError):
            store.increment(sid, "8591234567890", qty)


def test_undo_redo_restores_count_and_history(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 4)
    store.increment(sid, "8591234567890", 2)
    store.undo()
    assert counted(store, sid, "8591234567890") == 4
    assert store.can_redo()
    store.redo()
    assert counted(store, sid, "8591234567890") == 6
    assert not store.can_redo()
    assert store.scan_stats()[5] == 2


def test_manual_count_change_is_recorded_and_undoable(store):
    sid = add_supplier(store)
    assert store.set_counted(sid, "8591234567890", 7) == 7
    assert counted(store, sid, "8591234567890") == 7
    assert store.scan_stats()[5] == 1
    store.undo()
    assert counted(store, sid, "8591234567890") == 0
    store.redo()
    assert counted(store, sid, "8591234567890") == 7


def test_manual_count_rejects_negative_and_noop_is_not_recorded(store):
    sid = add_supplier(store)
    with pytest.raises(ValueError):
        store.set_counted(sid, "8591234567890", -1)
    assert store.set_counted(sid, "8591234567890", 0) == 0
    assert store.scan_stats()[5] == 0


def test_new_action_clears_redo_history(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 2)
    store.undo()
    assert store.can_redo()
    store.increment(sid, "8591234567890", 1)
    assert not store.can_redo()
    assert counted(store, sid, "8591234567890") == 1


def test_item_metadata_can_be_updated_for_one_or_all_suppliers(store):
    sid1 = add_supplier(store, "Dodavatel A")
    sid2 = add_supplier(store, "Dodavatel B")
    store.set_item_meta(sid1, "8591234567890", title="Společný název", price=33)
    assert store.stock_row(sid2, "8591234567890")["title"] == "Společný název"
    store.set_item_meta(
        sid1, "8591234567890", title="Jen A", price=10,
        update_all_suppliers_for_ean=False,
    )
    assert store.stock_row(sid1, "8591234567890")["title"] == "Jen A"
    assert store.stock_row(sid2, "8591234567890")["title"] == "Společný název"


def test_reset_inventory_keeps_suppliers_and_expected_stock(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 3)
    store.reset_inventory()
    row = store.stock_row(sid, "8591234567890")
    assert row["counted"] == 0
    assert row["expected"] == 10
    assert store.scan_stats()[5] == 0
    assert len(store.suppliers()) == 1


def test_save_as_copy_preserves_inventory_and_title(store, tmp_path):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 5)
    target = tmp_path / "copy.sqlite3"
    store.save_as_copy(target, "Kopie inventury")
    assert store.db_path == target
    assert store.title() == "Kopie inventury"
    assert counted(store, sid, "8591234567890") == 5


def test_csv_backup_contains_counted_values(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 2)
    path = store.backup_csv()
    content = path.read_text(encoding="utf-8-sig")
    assert "8591234567890" in content
    assert "Dodavatel A" in content
    assert ";2;" in content


def test_load_xlsx_uses_selected_header_row_and_preserves_text_ean(tmp_path):
    path = tmp_path / "supplier.xlsx"
    source = pd.DataFrame([
        ["Export dodavatele", None, None],
        ["Vygenerováno", "dnes", None],
        ["EAN", "Množství", "Název"],
        ["0001234567890", "4", "Položka"],
    ])
    source.to_excel(path, index=False, header=False)

    frame = main.load_frame(path, header_row=3)

    assert list(frame.columns) == ["EAN", "Množství", "Název"]
    assert frame.iloc[0]["EAN"] == "0001234567890"
    assert frame.iloc[0]["Množství"] == "4"
    assert frame.iloc[0]["Název"] == "Položka"


def test_load_xlsx_preview_contains_rows_before_selected_header(tmp_path):
    path = tmp_path / "supplier.xlsx"
    pd.DataFrame([
        ["Úvodní informace", None],
        ["EAN", "Množství"],
        ["00042", "7"],
    ]).to_excel(path, index=False, header=False)

    preview = main.load_preview(path, nrows=200)

    assert preview.iloc[0, 0] == "Úvodní informace"
    assert preview.iloc[1].tolist() == ["EAN", "Množství"]
    frame = main.load_frame(path, header_row=2)
    assert frame.iloc[0]["EAN"] == "00042"
    assert frame.iloc[0]["Množství"] == "7"


def test_deleting_supplier_with_scan_removes_scan_history(store):
    sid = add_supplier(store)
    store.increment(sid, "8591234567890", 1)
    store.delete_supplier(sid)
    assert store.db.execute("SELECT COUNT(*) FROM scans WHERE supplier_id=?", (sid,)).fetchone()[0] == 0


def test_scan_stats_tracks_expected_and_counted_across_suppliers(store):
    sid1 = add_supplier(store, "Dodavatel A", [
        {"EAN": "111", "Množství": "10"},
        {"EAN": "222", "Množství": "5"},
    ])
    sid2 = add_supplier(store, "Dodavatel B", [
        {"EAN": "222", "Množství": "3"},
        {"EAN": "333", "Množství": "4"},
    ])
    store.increment(sid1, "111", 4)
    store.increment(sid2, "222", 2)
    assert tuple(store.scan_stats()) == (6, 22, 2, 2, 3, 2)


def test_supplier_remaining_stats_ignores_overcounted_and_zero_expected(store):
    sid = add_supplier(store, "Dodavatel A", [
        {"EAN": "111", "Množství": "10"},
        {"EAN": "222", "Množství": "5"},
        {"EAN": "333", "Množství": "2"},
    ])
    store.increment(sid, "111", 4)
    store.increment(sid, "222", 7)
    store.increment(sid, "999", 3)
    assert store.supplier_remaining_stats(sid) == (2, 8)
    store.increment(sid, "333", 1)
    assert store.supplier_remaining_stats(sid) == (2, 7)


def test_distinct_titles_deduplicates_and_skips_empty(store):
    add_supplier(store, "Dodavatel A", [
        {"EAN": "111", "Množství": "1", "Název": "  Malý princ  "},
        {"EAN": "222", "Množství": "2", "Název": "Malý princ"},
        {"EAN": "333", "Množství": "1", "Název": "   "},
        {"EAN": "444", "Množství": "1", "Název": ""},
        {"EAN": "555", "Množství": "1", "Název": "Babička"},
    ])
    assert store.distinct_titles() == ["Babička", "Malý princ"]
    assert store.distinct_titles(limit=None) == ["Babička", "Malý princ"]
    assert ("Babička", "555") in store.distinct_title_entries()


def test_search_by_title_substring_and_exact_priority(store):
    add_supplier(store, "Dodavatel A", [
        {"EAN": "111", "Množství": "3", "Název": "Harry Potter a Kámen mudrců"},
        {"EAN": "222", "Množství": "2", "Název": "Potter"},
        {"EAN": "333", "Množství": "1", "Název": "Babička"},
    ])
    rows = store.search_by_title("potter")
    assert [r["ean"] for r in rows] == ["222", "111"]


def test_search_by_title_multiple_eans_and_suppliers(store):
    add_supplier(store, "Dodavatel A", [
        {"EAN": "111", "Množství": "2", "Název": "Duna"},
        {"EAN": "222", "Množství": "5", "Název": "Duna"},
    ])
    add_supplier(store, "Dodavatel B", [
        {"EAN": "111", "Množství": "4", "Název": "Duna"},
    ])
    rows = store.search_by_title("Duna")
    pairs = {(r["supplier"], r["ean"]) for r in rows}
    assert pairs == {
        ("Dodavatel A", "111"),
        ("Dodavatel A", "222"),
        ("Dodavatel B", "111"),
    }


def test_fold_text_strips_diacritics_and_normalizes_spaces():
    assert main._fold_text("  Léčitelé   Pojizeří  ") == "lecitele pojizeri"
    assert main._fold_text("Malý Princ") == "maly princ"
    assert main._fold_text(None) == ""


def test_pace_ignores_long_idle_gap(store, qapp):
    sid = add_supplier(store)
    store.db.executemany(
        "INSERT INTO scans(supplier_id,ean,delta,scanned_at) VALUES(?,?,?,?)",
        [
            (sid, "8591234567890", 1, "2026-12-31T09:50:00"),
            (sid, "8591234567890", 1, "2026-12-31T10:00:00"),
            (sid, "8591234567890", 1, "2026-12-31T10:00:10"),
        ],
    )
    store.db.commit()

    win = main.MainWindow.__new__(main.MainWindow)
    win.store = store
    text, tooltip = win._compute_pace_text(idle_gap_sec=60.0)
    assert "12.0" in text
    assert "Aktivní tempo" in tooltip


def test_fast_proxy_diacritics_and_multi_token_filter(store, qapp):
    sid = add_supplier(store, rows=[
        {"EAN": "9788000000011", "Množství": "5", "Název": "Příliš žluťoučký kůň", "Cena": "299"},
        {"EAN": "9788000000028", "Množství": "3", "Název": "Alenka v říši divů", "Cena": "199.5"},
    ])
    store.increment(sid, "9788000000011", 1)
    store.increment(sid, "9788000000028", 1)

    model = main.GroupedStockModel()
    model.reload(store.grouped_stock())
    proxy = main.FastStockProxyModel()
    proxy.setSourceModel(model)

    proxy.set_filter_query("zlutoucky kun")
    assert proxy.rowCount() == 1
    src_row = proxy.mapToSource(proxy.index(0, 0)).row()
    assert model.data(model.index(src_row, 0)) == "9788000000011"


def _make_window(qapp, isolated_paths, monkeypatch):
    monkeypatch.setattr(main.MainWindow, "closeEvent", lambda self, event: event.accept())
    return main.MainWindow()


def test_clear_recent_files_without_store_does_not_crash(qapp, isolated_paths, monkeypatch):
    db_file = isolated_paths / "sample.sqlite3"
    s = main.Store(db_file)
    s.close()
    main.save_recent_file(db_file)

    win = _make_window(qapp, isolated_paths, monkeypatch)
    assert win.store is None

    win._clear_recent_files()
    assert main.load_recent_files() == []
    texts = [a.text() for a in win.recent_menu.actions() if a.text()]
    assert "(Prázdné)" in texts
    clear_action = next(a for a in win.recent_menu.actions() if a.text() == "Vymazat seznam")
    assert not clear_action.isEnabled()


def test_clear_recent_files_with_store_keeps_current_db(qapp, isolated_paths, monkeypatch):
    db1 = isolated_paths / "one.sqlite3"
    db2 = isolated_paths / "two.sqlite3"
    for p in (db1, db2):
        s = main.Store(p)
        s.close()
    main.save_recent_file(db1)
    main.save_recent_file(db2)
    main.set_last_open_db(db2)

    win = _make_window(qapp, isolated_paths, monkeypatch)
    assert win.store is not None
    assert win.store.db_path.resolve() == db2.resolve()

    win._clear_recent_files()
    assert main.load_recent_files() == [str(db2.resolve())]
    win.store.close()


def test_startup_ignores_recent_when_last_open_db_missing(qapp, isolated_paths, monkeypatch):
    db_file = isolated_paths / "existing.sqlite3"
    s = main.Store(db_file)
    s.close()
    main.save_recent_file(db_file)
    main.set_last_open_db(None)

    win = _make_window(qapp, isolated_paths, monkeypatch)
    assert win.store is None
    assert win.stack.currentIndex() == 0


def test_startup_clears_dead_last_open_db_and_enters_empty_state(qapp, isolated_paths, monkeypatch):
    dead = isolated_paths / "missing.sqlite3"
    main.save_recent_file(dead)
    main.set_last_open_db(dead)
    monkeypatch.setattr(main.QMessageBox, "warning", lambda *args, **kwargs: main.QMessageBox.Ok)

    win = _make_window(qapp, isolated_paths, monkeypatch)
    assert win.store is None
    assert win.stack.currentIndex() == 0
    assert main.get_last_open_db() is None
    assert str(dead.resolve()) not in main.load_recent_files()


def test_enter_empty_state_clears_last_open_db_and_disables_db_actions(qapp, isolated_paths, monkeypatch):
    db_file = isolated_paths / "active.sqlite3"
    s = main.Store(db_file)
    s.close()
    main.set_last_open_db(db_file)

    win = _make_window(qapp, isolated_paths, monkeypatch)
    assert win.store is not None

    win._enter_empty_state("Zavřeno")
    assert win.store is None
    assert main.get_last_open_db() is None
    for act in (
        win.rename_inv_action,
        win.save_inv_action,
        win.delete_all_action,
        win.suppliers_action,
        win.export_menu,
        win.backup_action,
        win.undo_action,
        win.redo_action,
    ):
        assert not act.isEnabled()


def test_switch_db_rejects_corrupt_file(store, tmp_path):
    bad = tmp_path / "corrupt.sqlite3"
    bad.write_text("not a sqlite database", encoding="utf-8")
    with pytest.raises(main.sqlite3.DatabaseError):
        store.switch_db(bad)
