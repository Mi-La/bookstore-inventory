#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QStringListModel, QTimer, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QCompleter, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QSpinBox, QSplitter,
    QStackedWidget, QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

APP_DIR = Path.home() / ".local/share/BookstoreInventory"
DEFAULT_DB_FILE = APP_DIR / "inventura.sqlite3"
BACKUP_DIR = APP_DIR / "backups"
DB_BACKUP_DIR = BACKUP_DIR / "db"
RECENT_FILES_FILE = APP_DIR / "recent_files.json"
CONFIG_FILE = APP_DIR / "config.json"
MAX_RECENT_FILES = 10
MAX_DB_BACKUPS = 20


def load_config() -> dict:
    if not CONFIG_FILE.is_file():
        return {}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_backup_dir() -> Path:
    cfg = load_config()
    raw = cfg.get("backup_dir")
    if isinstance(raw, str) and raw.strip():
        return Path(raw).expanduser().resolve()
    return BACKUP_DIR


def set_backup_dir(path: Path | str) -> Path:
    resolved = Path(path).expanduser().resolve()
    cfg = load_config()
    cfg["backup_dir"] = str(resolved)
    save_config(cfg)
    return resolved


def get_last_open_db() -> Path | None:
    raw = load_config().get("last_open_db")
    if isinstance(raw, str) and raw.strip():
        return Path(raw).expanduser().resolve()
    return None


def set_last_open_db(path: Path | str | None) -> None:
    cfg = load_config()
    if path is None:
        cfg.pop("last_open_db", None)
    else:
        cfg["last_open_db"] = str(Path(path).expanduser().resolve())
    save_config(cfg)



def load_recent_files() -> list[str]:
    if not RECENT_FILES_FILE.is_file():
        return []
    try:
        data = json.loads(RECENT_FILES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    result: list[str] = []
    for item in data:
        if isinstance(item, str) and item.strip():
            resolved = str(Path(item).expanduser().resolve())
            if resolved not in result:
                result.append(resolved)
    return result[:MAX_RECENT_FILES]


def save_recent_file(path: Path | str) -> list[str]:
    resolved = str(Path(path).expanduser().resolve())
    items = [resolved] + [p for p in load_recent_files() if p != resolved]
    items = items[:MAX_RECENT_FILES]
    APP_DIR.mkdir(parents=True, exist_ok=True)
    RECENT_FILES_FILE.write_text(
        json.dumps(items, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return items


def remove_recent_file(path: Path | str) -> list[str]:
    resolved = str(Path(path).expanduser().resolve())
    items = [p for p in load_recent_files() if p != resolved]
    APP_DIR.mkdir(parents=True, exist_ok=True)
    RECENT_FILES_FILE.write_text(
        json.dumps(items, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return items

def stamp():
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def slugify_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned or f"inventura_{stamp()}"


import unicodedata


def _fold_text(value: str | None) -> str:
    s = " ".join(str(value or "").strip().lower().split())
    if not s:
        return ""
    norm = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def ean_text(value):
    if value is None:
        return ""
    s = str(value).strip()
    if s.endswith(".0"):
        s = s[:-2]
    # EAN se vždy drží jako text; číselné vědecké zápisy se záměrně nepřevádějí.
    return s


def qty_value(value) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"Neplatný počet: {value}")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise ValueError(f"Počet nesmí být desetinné číslo: {value}")
    s = str(value).strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not s:
        return 0
    if "." in s:
        whole, frac = s.split(".", 1)
        if not frac or set(frac) != {"0"}:
            raise ValueError(f"Počet nesmí být desetinné číslo: {value}")
        s = whole
    return int(s)


def fmt_qty(value) -> str:
    return str(qty_value(value))


def price_value(value):
    if value is None or str(value).strip() == "":
        return None
    s = str(value).strip().replace(" ", "").replace(" ", "").replace("Kč", "").replace("CZK", "").replace(",", ".").strip()
    if not s:
        return None
    return float(s)


def fmt_price(value):
    if value is None:
        return ""
    v = float(value)
    return f"{v:.2f}".rstrip("0").rstrip(".") if not v.is_integer() else str(int(v))


def load_frame(path, sheet="", header_row: int = 1):
    header_idx = max(0, int(header_row or 1) - 1)
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        error = None
        for enc in ("utf-8-sig", "cp1250", "latin1"):
            try:
                return pd.read_csv(path, sep=None, engine="python", dtype=str,
                                   keep_default_na=False, encoding=enc,
                                   skiprows=header_idx)
            except Exception as exc:
                error = exc
        raise error
    if ext in (".xlsx", ".xlsm", ".ods"):
        return WORKBOOK_CACHE.get_frame(path, sheet=sheet, header_row=header_row)
    raise ValueError("Podporované formáty: CSV, XLSX, XLSM a ODS.")


def load_preview(path, sheet="", nrows: int = 15):
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        error = None
        for enc in ("utf-8-sig", "cp1250", "latin1"):
            try:
                return pd.read_csv(path, sep=None, engine="python", dtype=str,
                                   keep_default_na=False, encoding=enc,
                                   header=None, nrows=nrows)
            except Exception as exc:
                error = exc
        raise error
    if ext in (".xlsx", ".xlsm", ".ods"):
        full_df = WORKBOOK_CACHE.get_frame(path, sheet=sheet, header_row=1)
        if full_df.empty:
            return pd.DataFrame()
        header_df = pd.DataFrame([list(full_df.columns)])
        body_df = full_df.iloc[:max(0, nrows - 1)].copy()
        body_df.columns = range(len(body_df.columns))
        return pd.concat([header_df, body_df], ignore_index=True)
    raise ValueError("Podporované formáty: CSV, XLSX, XLSM a ODS.")


class _WorkbookCache:
    def __init__(self):
        self._key: tuple[str, float, int] | None = None
        self._excel_file: pd.ExcelFile | None = None
        self._frames: dict[tuple[str, int], pd.DataFrame] = {}

    def _file_key(self, path: Path | str) -> tuple[str, float, int]:
        p = Path(path).expanduser().resolve()
        st = p.stat()
        return (str(p), st.st_mtime, st.st_size)

    def get_excel_file(self, path: Path | str) -> pd.ExcelFile:
        key = self._file_key(path)
        if self._key != key or self._excel_file is None:
            if self._excel_file is not None:
                try:
                    self._excel_file.close()
                except Exception:
                    pass
            ext = Path(path).suffix.lower()
            engine = "odf" if ext == ".ods" else "openpyxl"
            self._excel_file = pd.ExcelFile(path, engine=engine)
            self._frames.clear()
            self._key = key
        return self._excel_file

    def sheet_names(self, path: Path | str) -> list[str]:
        return list(self.get_excel_file(path).sheet_names)

    def get_frame(self, path: Path | str, sheet="", header_row: int = 1) -> pd.DataFrame:
        header_idx = max(0, int(header_row or 1) - 1)
        sheet_key = sheet or 0
        cache_key = (str(sheet_key), header_idx)
        key = self._file_key(path)
        if self._key == key and cache_key in self._frames:
            return self._frames[cache_key]
        excel = self.get_excel_file(path)
        df = pd.read_excel(
            excel,
            sheet_name=sheet_key,
            dtype=str,
            keep_default_na=False,
            header=header_idx,
        )
        self._frames[cache_key] = df
        return df


WORKBOOK_CACHE = _WorkbookCache()


def get_sheets(path):
    if Path(path).suffix.lower() in (".xlsx", ".xlsm", ".ods"):
        return WORKBOOK_CACHE.sheet_names(path)
    return [""]


class Store:
    def __init__(self, db_path: Path | str = DEFAULT_DB_FILE):
        APP_DIR.mkdir(parents=True, exist_ok=True)
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        DB_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self._redo_stack: list[tuple[int, str, int]] = []
        self._init_schema()

    def _init_schema(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS suppliers(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
            path TEXT NOT NULL, sheet TEXT NOT NULL DEFAULT '',
            ean_col TEXT NOT NULL, qty_col TEXT NOT NULL,
            title_col TEXT NOT NULL DEFAULT '',
            price_col TEXT NOT NULL DEFAULT '',
            header_row INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS stock(
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
            ean TEXT NOT NULL, expected INTEGER NOT NULL DEFAULT 0,
            counted INTEGER NOT NULL DEFAULT 0,
            title TEXT NOT NULL DEFAULT '',
            price REAL,
            PRIMARY KEY(supplier_id, ean));
        CREATE TABLE IF NOT EXISTS scans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            ean TEXT NOT NULL,
            delta INTEGER NOT NULL DEFAULT 1,
            scanned_at TEXT NOT NULL);
        """)
        cols = [r["name"] for r in self.db.execute("PRAGMA table_info(scans)").fetchall()]
        if "delta" not in cols:
            self.db.execute("ALTER TABLE scans ADD COLUMN delta INTEGER NOT NULL DEFAULT 1")
        sup_cols = [r["name"] for r in self.db.execute("PRAGMA table_info(suppliers)").fetchall()]
        if "title_col" not in sup_cols:
            self.db.execute("ALTER TABLE suppliers ADD COLUMN title_col TEXT NOT NULL DEFAULT ''")
        if "price_col" not in sup_cols:
            self.db.execute("ALTER TABLE suppliers ADD COLUMN price_col TEXT NOT NULL DEFAULT ''")
        if "header_row" not in sup_cols:
            self.db.execute("ALTER TABLE suppliers ADD COLUMN header_row INTEGER NOT NULL DEFAULT 1")
        stk_cols = [r["name"] for r in self.db.execute("PRAGMA table_info(stock)").fetchall()]
        if "title" not in stk_cols:
            self.db.execute("ALTER TABLE stock ADD COLUMN title TEXT NOT NULL DEFAULT ''")
        if "price" not in stk_cols:
            self.db.execute("ALTER TABLE stock ADD COLUMN price REAL")
        default_title = self.db_path.stem
        self.db.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('title', ?)",
            (default_title,),
        )
        self.db.commit()

    def title(self) -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key='title'").fetchone()
        return row["value"] if row else self.db_path.stem

    def set_title(self, title: str) -> str:
        cleaned = title.strip() or self.db_path.stem
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES('title', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (cleaned,),
        )
        self.db.commit()
        return cleaned

    def switch_db(self, db_path: Path | str, title: str | None = None):
        target = Path(db_path).expanduser().resolve()
        try:
            self.db.close()
        except Exception:
            pass
        self._redo_stack.clear()
        target.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(target)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        # Ověření, že jde o platný SQLite soubor
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        self.db = conn
        self.db_path = target
        self._init_schema()
        if title is not None:
            self.set_title(title)

    def save_as_copy(self, target_path: Path | str, title: str | None = None):
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.db.commit()
        dst = sqlite3.connect(target)
        try:
            self.db.backup(dst)
            dst.row_factory = sqlite3.Row
            if title is not None:
                dst.execute(
                    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                dst.execute(
                    "INSERT INTO meta(key, value) VALUES('title', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (title.strip() or target.stem,),
                )
                dst.commit()
        finally:
            dst.close()
        self.switch_db(target)

    def clear_redo(self):
        self._redo_stack.clear()

    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def reset_inventory(self, delete_suppliers: bool = False):
        self._redo_stack.clear()
        self.db.execute("DELETE FROM scans")
        if delete_suppliers:
            self.db.execute("DELETE FROM stock")
            self.db.execute("DELETE FROM suppliers")
        else:
            self.db.execute("UPDATE stock SET counted = 0")
            self.db.execute("DELETE FROM stock WHERE expected = 0 AND counted = 0")
        self.db.commit()

    def suppliers(self):
        return self.db.execute("SELECT * FROM suppliers ORDER BY name COLLATE NOCASE").fetchall()

    def add_or_update_supplier(self, sid, name, path, sheet, ean_col, qty_col, frame, title_col="", price_col="", header_row: int = 1):
        name = name.strip()
        if not name:
            raise ValueError("Název dodavatele nesmí být prázdný.")
        if ean_col == qty_col:
            raise ValueError("Sloupce EAN a množství musí být různé.")
        if ean_col not in frame.columns or qty_col not in frame.columns:
            raise ValueError("Vybrané sloupce v souboru neexistují.")
        title_col = (title_col or "").strip()
        price_col = (price_col or "").strip()
        totals = defaultdict(int)
        titles: dict[str, str] = {}
        prices: dict[str, float] = {}
        ean_vals = frame[ean_col].tolist()
        qty_vals = frame[qty_col].tolist()
        has_title = bool(title_col and title_col in frame.columns)
        has_price = bool(price_col and price_col in frame.columns)
        title_vals = frame[title_col].tolist() if has_title else [None] * len(ean_vals)
        price_vals = frame[price_col].tolist() if has_price else [None] * len(ean_vals)
        for raw_ean, raw_qty, raw_title, raw_price in zip(ean_vals, qty_vals, title_vals, price_vals):
            ean = ean_text(raw_ean)
            if not ean:
                continue
            try:
                totals[ean] += qty_value(raw_qty)
            except (ValueError, TypeError):
                continue
            if has_title and not titles.get(ean):
                t_val = str(raw_title or "").strip()
                if t_val:
                    titles[ean] = t_val
            if has_price and ean not in prices:
                try:
                    p_val = price_value(raw_price)
                    if p_val is not None:
                        prices[ean] = p_val
                except (ValueError, TypeError):
                    pass
        if not totals:
            raise ValueError("Ve vybraných sloupcích nebyly nalezeny žádné použitelné položky.")

        cur = self.db.cursor()
        if sid is None:
            cur.execute(
                "INSERT INTO suppliers(name,path,sheet,ean_col,qty_col,title_col,price_col,header_row) VALUES(?,?,?,?,?,?,?,?)",
                (name, path, sheet, ean_col, qty_col, title_col, price_col, max(1, int(header_row or 1))),
            )
            sid = cur.lastrowid
        else:
            cur.execute(
                "UPDATE suppliers SET name=?,path=?,sheet=?,ean_col=?,qty_col=?,title_col=?,price_col=?,header_row=? WHERE id=?",
                (name, path, sheet, ean_col, qty_col, title_col, price_col, max(1, int(header_row or 1)), sid),
            )
        old_rows = {
            r["ean"]: (int(r["counted"]), str(r["title"] or ""), r["price"])
            for r in cur.execute("SELECT ean,counted,title,price FROM stock WHERE supplier_id=?", (sid,))
        }
        cur.execute("DELETE FROM stock WHERE supplier_id=?", (sid,))
        insert_rows = []
        for ean, expected in totals.items():
            old_counted, old_title, old_price = old_rows.get(ean, (0, "", None))
            new_title = titles.get(ean) or old_title
            new_price = prices[ean] if ean in prices else old_price
            insert_rows.append((sid, ean, expected, old_counted, new_title, new_price))
        for ean, (old_counted, old_title, old_price) in old_rows.items():
            if ean not in totals and old_counted:
                insert_rows.append((sid, ean, 0, old_counted, old_title, old_price))
        cur.executemany(
            "INSERT INTO stock(supplier_id,ean,expected,counted,title,price) VALUES(?,?,?,?,?,?)",
            insert_rows,
        )
        self.db.commit()

    def delete_supplier(self, sid):
        sid = int(sid)
        cur = self.db.cursor()
        cur.execute("DELETE FROM scans WHERE supplier_id=?", (sid,))
        cur.execute("DELETE FROM suppliers WHERE id=?", (sid,))
        self._redo_stack = [item for item in self._redo_stack if item[0] != sid]
        self.db.commit()

    def choices(self, ean):
        return self.db.execute("""
        SELECT s.id supplier_id,s.name,COALESCE(t.expected,0) expected,
               COALESCE(t.counted,0) counted,
               COALESCE(t.expected,0)-COALESCE(t.counted,0) remaining,
               CASE WHEN t.ean IS NULL THEN 0 ELSE 1 END found
        FROM suppliers s LEFT JOIN stock t ON t.supplier_id=s.id AND t.ean=?
        ORDER BY found DESC, remaining DESC, s.name COLLATE NOCASE
        """, (ean,)).fetchall()

    def increment(self, sid, ean, qty: int = 1):
        qty = int(qty)
        if qty <= 0:
            raise ValueError("Počet kusů musí být alespoň 1.")
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.db.cursor()
        cur.execute("""INSERT INTO stock(supplier_id,ean,expected,counted)
            VALUES(?,?,0,?)
            ON CONFLICT(supplier_id,ean) DO UPDATE SET counted=counted+excluded.counted""", (sid, ean, qty))
        cur.execute(
            "INSERT INTO scans(supplier_id,ean,delta,scanned_at) VALUES(?,?,?,?)",
            (sid, ean, qty, now),
        )
        scan_id = cur.lastrowid
        self._redo_stack.clear()
        self.db.commit()
        return scan_id, now

    def set_counted(self, sid: int, ean: str, new_counted: int):
        new_counted = int(new_counted)
        if new_counted < 0:
            raise ValueError("Počet nesmí být záporný.")
        cur = self.db.cursor()
        row = cur.execute(
            "SELECT counted FROM stock WHERE supplier_id=? AND ean=?", (sid, ean)
        ).fetchone()
        old_counted = int(row["counted"]) if row else 0
        delta = new_counted - old_counted
        if delta == 0:
            return 0
        if row is None:
            cur.execute(
                "INSERT INTO stock(supplier_id,ean,expected,counted) VALUES(?,?,0,?)",
                (sid, ean, new_counted),
            )
        else:
            cur.execute(
                "UPDATE stock SET counted=? WHERE supplier_id=? AND ean=?",
                (new_counted, sid, ean),
            )
        now = datetime.now().isoformat(timespec="seconds")
        cur.execute(
            "INSERT INTO scans(supplier_id,ean,delta,scanned_at) VALUES(?,?,?,?)",
            (sid, ean, delta, now),
        )
        self._redo_stack.clear()
        self.db.commit()
        return delta

    def undo(self):
        row = self.db.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        delta = int(row["delta"]) if "delta" in row.keys() and row["delta"] is not None else 1
        cur = self.db.cursor()
        exists = cur.execute(
            "SELECT counted FROM stock WHERE supplier_id=? AND ean=?",
            (row["supplier_id"], row["ean"]),
        ).fetchone()
        if exists is None:
            cur.execute(
                "INSERT INTO stock(supplier_id,ean,expected,counted) VALUES(?,?,0,?)",
                (row["supplier_id"], row["ean"], max(0, -delta)),
            )
        else:
            cur.execute(
                "UPDATE stock SET counted=MAX(0, counted-?) WHERE supplier_id=? AND ean=?",
                (delta, row["supplier_id"], row["ean"]),
            )
        cur.execute("DELETE FROM scans WHERE id=?", (row["id"],))
        self._redo_stack.append((int(row["supplier_id"]), str(row["ean"]), delta))
        self.db.commit()
        return row

    def redo(self):
        if not self._redo_stack:
            return None
        sid, ean, delta = self._redo_stack.pop()
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.db.cursor()
        exists = cur.execute(
            "SELECT counted FROM stock WHERE supplier_id=? AND ean=?",
            (sid, ean),
        ).fetchone()
        if exists is None:
            cur.execute(
                "INSERT INTO stock(supplier_id,ean,expected,counted) VALUES(?,?,0,?)",
                (sid, ean, max(0, delta)),
            )
        else:
            cur.execute(
                "UPDATE stock SET counted=MAX(0, counted+?) WHERE supplier_id=? AND ean=?",
                (delta, sid, ean),
            )
        cur.execute(
            "INSERT INTO scans(supplier_id,ean,delta,scanned_at) VALUES(?,?,?,?)",
            (sid, ean, delta, now),
        )
        self.db.commit()
        return {"supplier_id": sid, "ean": ean, "delta": delta}

    def set_item_meta(self, sid: int, ean: str, title: str | None = None, price: float | None = ..., update_all_suppliers_for_ean: bool = True):
        cur = self.db.cursor()
        if title is not None:
            cleaned_title = title.strip()
            if update_all_suppliers_for_ean:
                cur.execute("UPDATE stock SET title=? WHERE ean=?", (cleaned_title, ean))
            else:
                cur.execute("UPDATE stock SET title=? WHERE supplier_id=? AND ean=?", (cleaned_title, sid, ean))
        if price is not ...:
            if update_all_suppliers_for_ean:
                cur.execute("UPDATE stock SET price=? WHERE ean=?", (price, ean))
            else:
                cur.execute("UPDATE stock SET price=? WHERE supplier_id=? AND ean=?", (price, sid, ean))
        self.db.commit()

    def summary(self):
        return self.db.execute("""
        SELECT t.ean, t.title, t.price, t.counted quantity, s.name supplier
        FROM stock t JOIN suppliers s ON s.id=t.supplier_id
        WHERE t.counted>0 ORDER BY t.ean,s.name
        """).fetchall()

    def supplier_rows(self, sid):
        return self.db.execute("""
        SELECT ean,title,price,expected,counted,counted-expected difference
        FROM stock WHERE supplier_id=? ORDER BY ean
        """, (sid,)).fetchall()

    def grouped_stock(self):
        return self.db.execute("""
        SELECT t.ean, t.supplier_id, s.name supplier, t.expected, t.counted, t.title, t.price
        FROM stock t JOIN suppliers s ON s.id=t.supplier_id
        WHERE t.counted > 0
        ORDER BY t.ean COLLATE NOCASE, s.name COLLATE NOCASE
        """).fetchall()

    def stock_row(self, sid, ean):
        return self.db.execute("""
        SELECT t.ean, t.supplier_id, s.name supplier, t.expected, t.counted, t.title, t.price
        FROM stock t JOIN suppliers s ON s.id=t.supplier_id
        WHERE t.supplier_id=? AND t.ean=?
        """, (sid, ean)).fetchone()

    def recent_scans(self, limit: int = 100):
        return self.db.execute("""
        SELECT sc.id, sc.supplier_id, sc.ean, sc.delta, sc.scanned_at, s.name supplier,
               COALESCE(st.title, '') title
        FROM scans sc
        LEFT JOIN suppliers s ON s.id = sc.supplier_id
        LEFT JOIN stock st ON st.supplier_id = sc.supplier_id AND st.ean = sc.ean
        ORDER BY sc.id DESC
        LIMIT ?
        """, (int(limit),)).fetchall()

    def scan_stats(self):
        row = self.db.execute("""
        SELECT COALESCE(SUM(CASE WHEN counted > 0 THEN counted ELSE 0 END), 0) total_pieces,
               COALESCE(SUM(CASE WHEN expected > 0 THEN expected ELSE 0 END), 0) expected_pieces,
               COUNT(CASE WHEN counted > 0 THEN 1 END) grouped_rows,
               COUNT(DISTINCT CASE WHEN counted > 0 THEN ean END) unique_eans,
               COUNT(DISTINCT CASE WHEN expected > 0 THEN ean END) expected_eans,
               (SELECT COUNT(*) FROM scans) undo_count
        FROM stock
        """).fetchone()
        return (
            row["total_pieces"],
            row["expected_pieces"],
            row["grouped_rows"],
            row["unique_eans"],
            row["expected_eans"],
            row["undo_count"],
        )

    def supplier_remaining_stats(self, supplier_id: int) -> tuple[int, int]:
        row = self.db.execute("""
        SELECT COUNT(CASE WHEN expected > counted THEN 1 END) remaining_products,
               COALESCE(SUM(CASE WHEN expected > counted THEN expected - counted ELSE 0 END), 0) remaining_pieces
        FROM stock
        WHERE supplier_id = ?
        """, (int(supplier_id),)).fetchone()
        return int(row["remaining_products"]), int(row["remaining_pieces"])

    def distinct_titles(self, limit: int | None = None) -> list[str]:
        if limit is None:
            rows = self.db.execute("""
            SELECT DISTINCT TRIM(title) AS title
            FROM stock
            WHERE TRIM(COALESCE(title, '')) != ''
            ORDER BY title COLLATE NOCASE
            """).fetchall()
        else:
            rows = self.db.execute("""
            SELECT DISTINCT TRIM(title) AS title
            FROM stock
            WHERE TRIM(COALESCE(title, '')) != ''
            ORDER BY title COLLATE NOCASE
            LIMIT ?
            """, (int(limit),)).fetchall()
        return [str(r["title"]) for r in rows]

    def distinct_title_entries(self, limit: int | None = None) -> list[tuple[str, str]]:
        sql = """
        SELECT DISTINCT TRIM(title) AS title, ean
        FROM stock
        WHERE TRIM(COALESCE(title, '')) != ''
        ORDER BY title COLLATE NOCASE, ean
        """
        if limit is None:
            rows = self.db.execute(sql).fetchall()
        else:
            rows = self.db.execute(sql + " LIMIT ?", (int(limit),)).fetchall()
        return [(str(r["title"]), str(r["ean"])) for r in rows]

    def search_by_title(self, query: str) -> list[sqlite3.Row]:
        cleaned = " ".join(str(query or "").strip().split())
        if not cleaned:
            return []
        pattern = f"%{cleaned.lower()}%"
        return self.db.execute("""
        SELECT t.ean,
               t.supplier_id,
               s.name AS supplier,
               COALESCE(t.title, '') AS title,
               t.price,
               COALESCE(t.expected, 0) AS expected,
               COALESCE(t.counted, 0) AS counted,
               COALESCE(t.expected, 0) - COALESCE(t.counted, 0) AS remaining
        FROM stock t
        JOIN suppliers s ON s.id = t.supplier_id
        WHERE TRIM(COALESCE(t.title, '')) != ''
          AND LOWER(t.title) LIKE ?
        ORDER BY
            CASE WHEN LOWER(TRIM(t.title)) = ? THEN 0 ELSE 1 END,
            t.title COLLATE NOCASE,
            remaining DESC,
            s.name COLLATE NOCASE,
            t.ean
        """, (pattern, cleaned.lower())).fetchall()

    def backup_db(self, keep: int = MAX_DB_BACKUPS, backup_dir: Path | str | None = None) -> Path:
        base_dir = Path(backup_dir).expanduser().resolve() if backup_dir is not None else get_backup_dir()
        db_dir = base_dir / "db"
        db_dir.mkdir(parents=True, exist_ok=True)
        prefix = slugify_filename(self.title())
        path = db_dir / f"{prefix}_{stamp()}.sqlite3"
        self.db.commit()
        dst = sqlite3.connect(path)
        try:
            self.db.backup(dst)
        except Exception:
            dst.close()
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        dst.close()
        # Rotace: ponechat jen posledních `keep` DB záloh pro tuto inventuru
        existing = sorted(
            db_dir.glob(f"{prefix}_*.sqlite3"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_file in existing[keep:]:
            try:
                old_file.unlink()
            except OSError:
                pass
        return path

    def backup_csv(self, backup_dir: Path | str | None = None) -> Path:
        base_dir = Path(backup_dir).expanduser().resolve() if backup_dir is not None else get_backup_dir()
        base_dir.mkdir(parents=True, exist_ok=True)
        prefix = slugify_filename(self.title())
        path = base_dir / f"{prefix}_{stamp()}.csv"
        rows = self.db.execute("""
        SELECT s.name supplier,t.ean,t.title,t.price,t.expected evidence,t.counted napocitano,
               t.counted-t.expected rozdil
        FROM stock t JOIN suppliers s ON s.id=t.supplier_id
        ORDER BY s.name,t.ean
        """).fetchall()
        tmp_path = base_dir / f".{path.name}.tmp"
        try:
            with tmp_path.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(["Dodavatel", "EAN", "Nazev", "Cena", "Evidovano", "Napocitano", "Rozdil"])
                for r in rows:
                    writer.writerow([r["supplier"], r["ean"], r["title"] or "", fmt_price(r["price"]),
                                     fmt_qty(r["evidence"]), r["napocitano"], fmt_qty(r["rozdil"])])
            tmp_path.replace(path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return path

    def close(self):
        self.db.close()


class GroupedStockModel(QAbstractTableModel):
    HEADERS = ("EAN", "Název", "Cena", "Dodavatel", "Počet", "Evidováno")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editable = False
        # Každá položka je (supplier_id, ean, title, price, supplier, counted, expected)
        self._rows: list[tuple[int, str, str, float | None, str, int, int]] = []
        self._search_blobs: list[str] = []

    def set_editable(self, enabled: bool):
        self.editable = bool(enabled)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 6

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        _, ean, title, price, supplier, counted, expected = self._rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.UserRole + 10:
            return self._search_blobs[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            if col == 0:
                return ean.lower()
            if col == 1:
                return title.lower()
            if col == 2:
                return float("-inf") if price is None else float(price)
            if col == 3:
                return supplier.lower()
            if col == 4:
                return int(counted)
            if col == 5:
                return int(expected)
            return None
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return None
        if col == 0:
            return ean
        if col == 1:
            return title
        if col == 2:
            return fmt_price(price)
        if col == 3:
            return supplier
        if col == 4:
            return counted if role == Qt.ItemDataRole.EditRole else str(counted)
        if col == 5:
            return fmt_qty(expected)
        return None

    def flags(self, index):
        base = super().flags(index)
        if not index.isValid():
            return base
        if self.editable and index.column() in (1, 2, 4):
            return base | Qt.ItemFlag.ItemIsEditable
        return base

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid() or role != Qt.ItemDataRole.EditRole or not self.editable:
            return False
        col = index.column()
        if col not in (1, 2, 4):
            return False
        parent_win = self.parent()
        if parent_win is None or not hasattr(parent_win, "apply_table_edit"):
            return False
        sid, ean, _, _, _, _, _ = self._rows[index.row()]
        return parent_win.apply_table_edit(sid, ean, col, value)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    @staticmethod
    def _make_search_blob(ean: str, title: str, price: float | None, supplier: str, counted: int, expected: int) -> str:
        p_txt = "" if price is None else fmt_price(price)
        return _fold_text(f"{ean} {title} {p_txt} {supplier} {counted} {expected}")

    def reload(self, db_rows):
        self.beginResetModel()
        self._rows = [
            (
                int(r["supplier_id"]),
                str(r["ean"]),
                str(r["title"] or ""),
                None if r["price"] is None else float(r["price"]),
                str(r["supplier"]),
                int(r["counted"]),
                qty_value(r["expected"]),
            )
            for r in db_rows
        ]
        self._search_blobs = [
            self._make_search_blob(row[1], row[2], row[3], row[4], row[5], row[6])
            for row in self._rows
        ]
        self.endResetModel()

    def find_row(self, supplier_id: int, ean: str) -> int:
        for i, row in enumerate(self._rows):
            if row[0] == supplier_id and row[1] == ean:
                return i
        return -1

    def upsert_or_remove(self, supplier_id: int, ean: str, db_row):
        idx = self.find_row(supplier_id, ean)
        if db_row is None or int(db_row["counted"]) <= 0:
            if idx >= 0:
                self.beginRemoveRows(QModelIndex(), idx, idx)
                self._rows.pop(idx)
                self.endRemoveRows()
            return -1

        entry = (
            int(db_row["supplier_id"]),
            str(db_row["ean"]),
            str(db_row["title"] or ""),
            None if db_row["price"] is None else float(db_row["price"]),
            str(db_row["supplier"]),
            int(db_row["counted"]),
            qty_value(db_row["expected"]),
        )
        blob = self._make_search_blob(entry[1], entry[2], entry[3], entry[4], entry[5], entry[6])
        if idx >= 0:
            self._rows[idx] = entry
            self._search_blobs[idx] = blob
            left = self.index(idx, 0)
            right = self.index(idx, self.columnCount() - 1)
            self.dataChanged.emit(left, right, [Qt.ItemDataRole.DisplayRole])
            return idx

        # Vložíme na správné místo podle (ean.lower(), supplier.lower())
        key = (entry[1].lower(), entry[4].lower())
        pos = 0
        while pos < len(self._rows):
            existing_key = (self._rows[pos][1].lower(), self._rows[pos][4].lower())
            if existing_key > key:
                break
            pos += 1
        self.beginInsertRows(QModelIndex(), pos, pos)
        self._rows.insert(pos, entry)
        self._search_blobs.insert(pos, blob)
        self.endInsertRows()
        return pos



class CountSpinBoxDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        editor = QSpinBox(parent)
        editor.setRange(0, 99999)
        editor.setFrame(False)
        return editor

    def setEditorData(self, editor, index):
        val = index.model().data(index, Qt.ItemDataRole.EditRole)
        try:
            editor.setValue(int(val))
        except (TypeError, ValueError):
            editor.setValue(0)
        editor.selectAll()

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index, editor.value(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

class SupplierChoiceDialog(QDialog):
    def __init__(self, ean: str, matches, parent=None):
        super().__init__(parent)
        self.matches = list(matches)
        self.selected_supplier_id = None
        self.setWindowTitle(f"Vyber dodavatele pro EAN {ean}")
        self.resize(520, 260)

        label = QLabel(f"EAN <b>{ean}</b> byl nalezen u více dodavatelů. Vyber, ke kterému ho přičíst:")
        label.setWordWrap(True)

        self.table = QTableWidget(len(self.matches), 4)
        self.table.setHorizontalHeaderLabels(["Dodavatel", "Napočítáno", "Evidováno", "Zbývá"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)

        for i, row in enumerate(self.matches):
            self.table.setItem(i, 0, QTableWidgetItem(str(row["name"])))
            self.table.setItem(i, 1, QTableWidgetItem(str(row["counted"])))
            self.table.setItem(i, 2, QTableWidgetItem(fmt_qty(row["expected"])))
            self.table.setItem(i, 3, QTableWidgetItem(fmt_qty(row["remaining"])))

        if self.matches:
            self.table.selectRow(0)
        self.table.doubleClicked.connect(self.accept)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(label)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)
        self.table.setFocus()

    def accept(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.matches):
            self.selected_supplier_id = self.matches[row]["supplier_id"]
        super().accept()


class TitleChoiceDialog(QDialog):
    def __init__(self, query: str, matches, parent=None):
        super().__init__(parent)
        self.matches = list(matches)
        self.selected_match = None
        self.setWindowTitle(f"Výběr knihy — {query}")
        self.resize(760, 320)

        label = QLabel(f"Nalezeno více shod pro <b>{query}</b>. Vyber položku:")
        label.setWordWrap(True)

        self.table = QTableWidget(len(self.matches), 6)
        self.table.setHorizontalHeaderLabels(
            ["Název", "EAN", "Dodavatel", "Napočítáno", "Evidováno", "Zbývá"]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3, 4, 5):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)

        for i, row in enumerate(self.matches):
            self.table.setItem(i, 0, QTableWidgetItem(str(row["title"] or "")))
            self.table.setItem(i, 1, QTableWidgetItem(str(row["ean"])))
            self.table.setItem(i, 2, QTableWidgetItem(str(row["supplier"])))
            self.table.setItem(i, 3, QTableWidgetItem(str(row["counted"])))
            self.table.setItem(i, 4, QTableWidgetItem(fmt_qty(row["expected"])))
            self.table.setItem(i, 5, QTableWidgetItem(fmt_qty(row["remaining"])))

        if self.matches:
            self.table.selectRow(0)
        self.table.doubleClicked.connect(self.accept)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(label)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)
        self.table.setFocus()

    def accept(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.matches):
            self.selected_match = self.matches[row]
        super().accept()


class SupplierEditor(QDialog):
    def __init__(self, store, supplier=None, parent=None):
        super().__init__(parent)
        self.store, self.supplier, self.frame = store, supplier, None
        self._preview_df = None
        self._auto_name = ""
        self._name_manually_edited = bool(supplier)
        self.setWindowTitle("Dodavatel")
        self.resize(760, 520)
        self.name = QLineEdit(supplier["name"] if supplier else "")
        self.name.textEdited.connect(self._on_name_edited)
        self.path = QLineEdit(supplier["path"] if supplier else "")
        self.sheet = QComboBox()
        self.header_row = QSpinBox()
        self.header_row.setRange(1, 200)
        initial_header = int(supplier["header_row"]) if supplier and "header_row" in supplier.keys() and supplier["header_row"] else 1
        self.header_row.setValue(max(1, min(200, initial_header)))
        self.ean = QComboBox()
        self.qty = QComboBox()
        self.title_col = QComboBox()
        self.price_col = QComboBox()

        browse = QPushButton("Vybrat…")
        browse.clicked.connect(self.browse)
        pathrow = QHBoxLayout()
        pathrow.addWidget(self.path)
        pathrow.addWidget(browse)

        form = QFormLayout()
        form.addRow("Název:", self.name)
        form.addRow("Soubor:", pathrow)
        form.addRow("List:", self.sheet)
        form.addRow("Řádek hlavičky:", self.header_row)
        form.addRow("Sloupec EAN:", self.ean)
        form.addRow("Sloupec evidovaného počtu:", self.qty)
        form.addRow("Sloupec název (volitelné):", self.title_col)
        form.addRow("Sloupec cena (volitelné):", self.price_col)

        self.preview_table = QTableWidget(0, 0)
        self.preview_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.preview_table.setSelectionMode(QTableWidget.SingleSelection)
        self.preview_table.cellClicked.connect(self.on_preview_row_clicked)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("Náhled prvních 200 řádků (kliknutím vybereš hlavičku):"))
        layout.addWidget(self.preview_table, 1)
        layout.addWidget(buttons)

        self.path.editingFinished.connect(self.refresh_file)
        self.sheet.currentTextChanged.connect(self.on_sheet_changed)
        self.header_row.valueChanged.connect(self.on_header_row_changed)

        if supplier:
            self.refresh_file(
                supplier["sheet"], supplier["ean_col"], supplier["qty_col"],
                supplier["title_col"] if "title_col" in supplier.keys() else "",
                supplier["price_col"] if "price_col" in supplier.keys() else "",
                initial_header,
            )

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Vybrat vstupní soubor", "",
            "Skladové soubory (*.csv *.xlsx *.xlsm *.ods);;Všechny soubory (*)")
        if path:
            self.path.setText(path)
            self.refresh_file()

    def _on_name_edited(self, text: str):
        self._name_manually_edited = bool(text.strip()) and text.strip() != self._auto_name

    def _apply_default_name_from_sheet(self, sheet_name: str):
        if self.supplier or self._name_manually_edited:
            return
        candidate = (sheet_name or "").strip()
        if candidate:
            self._auto_name = candidate
            self.name.blockSignals(True)
            self.name.setText(candidate)
            self.name.blockSignals(False)

    def on_sheet_changed(self, text):
        self._apply_default_name_from_sheet(text)
        self.refresh_preview()
        self.refresh_columns()

    def on_header_row_changed(self, val):
        self._select_and_scroll_preview_row(val - 1)
        self.refresh_columns()

    def on_preview_row_clicked(self, row, _col):
        self.header_row.setValue(row + 1)

    def _select_and_scroll_preview_row(self, target_idx: int):
        rows = self.preview_table.rowCount()
        if rows <= 0:
            return
        idx = max(0, min(target_idx, rows - 1))
        self.preview_table.blockSignals(True)
        self.preview_table.selectRow(idx)
        item = self.preview_table.item(idx, 0)
        if item is not None:
            self.preview_table.scrollToItem(item, QTableWidget.PositionAtCenter)
        self.preview_table.blockSignals(False)

    def refresh_preview(self):
        path = self.path.text().strip()
        if not path or not Path(path).is_file():
            self._preview_df = None
            self.preview_table.setRowCount(0)
            self.preview_table.setColumnCount(0)
            return
        try:
            df = load_preview(path, self.sheet.currentText(), nrows=200)
            self._preview_df = df
            rows, cols = df.shape
            self.preview_table.blockSignals(True)
            self.preview_table.setRowCount(rows)
            self.preview_table.setColumnCount(cols)
            self.preview_table.setVerticalHeaderLabels([str(i + 1) for i in range(rows)])
            for r in range(rows):
                for c in range(cols):
                    self.preview_table.setItem(r, c, QTableWidgetItem(str(df.iat[r, c] or "")))
            self.preview_table.resizeColumnsToContents()
            self.preview_table.blockSignals(False)
            self._select_and_scroll_preview_row(self.header_row.value() - 1)
        except Exception:
            self._preview_df = None
            self.preview_table.setRowCount(0)
            self.preview_table.setColumnCount(0)

    def _columns_from_preview(self, header_row: int) -> list[str] | None:
        if self._preview_df is None:
            return None
        idx = max(0, int(header_row or 1) - 1)
        if idx >= len(self._preview_df):
            return None
        raw = [str(v).strip() for v in self._preview_df.iloc[idx].tolist()]
        seen: dict[str, int] = {}
        cols: list[str] = []
        for i, name in enumerate(raw):
            base = name if name else f"Unnamed: {i}"
            count = seen.get(base, 0)
            seen[base] = count + 1
            cols.append(base if count == 0 else f"{base}.{count}")
        return cols

    def refresh_columns(self, preferred_ean=None, preferred_qty=None, preferred_title=None, preferred_price=None):
        path = self.path.text().strip()
        if not path or not Path(path).is_file():
            return
        try:
            cols = self._columns_from_preview(self.header_row.value())
            if cols is None:
                frame = load_frame(path, self.sheet.currentText(), header_row=self.header_row.value())
                cols = [str(c) for c in frame.columns]
            self.ean.clear()
            self.qty.clear()
            self.title_col.clear()
            self.price_col.clear()
            self.ean.addItems(cols)
            self.qty.addItems(cols)
            self.title_col.addItem("")
            self.title_col.addItems(cols)
            self.price_col.addItem("")
            self.price_col.addItems(cols)
            if preferred_ean in cols:
                self.ean.setCurrentText(preferred_ean)
            else:
                guess = next((c for c in cols if any(k in c.lower() for k in ("ean", "barcode", "čárov", "kód"))), None)
                if guess:
                    self.ean.setCurrentText(guess)
            if preferred_qty in cols:
                self.qty.setCurrentText(preferred_qty)
            else:
                guess = next((c for c in cols if any(k in c.lower() for k in ("počet", "množ", "qty", "stock", "kus"))), None)
                if guess:
                    self.qty.setCurrentText(guess)
            if preferred_title in cols:
                self.title_col.setCurrentText(preferred_title)
            else:
                guess = next((c for c in cols if any(k in c.lower() for k in ("název", "nazev", "title", "kniha", "book", "popis"))), None)
                if guess:
                    self.title_col.setCurrentText(guess)
            if preferred_price in cols:
                self.price_col.setCurrentText(preferred_price)
            else:
                guess = next((c for c in cols if any(k in c.lower() for k in ("cena", "price", "moc", "kč", "czk"))), None)
                if guess:
                    self.price_col.setCurrentText(guess)
        except Exception as exc:
            QMessageBox.warning(self, "Načtení souboru", str(exc))

    def refresh_file(self, preferred_sheet=None, preferred_ean=None, preferred_qty=None, preferred_title=None, preferred_price=None, preferred_header_row=None):
        path = self.path.text().strip()
        if not path or not Path(path).is_file():
            return
        try:
            sheets = get_sheets(path)
            self.sheet.blockSignals(True)
            self.sheet.clear()
            self.sheet.addItems(sheets)
            if preferred_sheet in sheets:
                self.sheet.setCurrentText(preferred_sheet)
            self.sheet.blockSignals(False)
            self._apply_default_name_from_sheet(self.sheet.currentText())
            if preferred_header_row is not None:
                self.header_row.blockSignals(True)
                self.header_row.setValue(max(1, int(preferred_header_row)))
                self.header_row.blockSignals(False)
            self.refresh_preview()
            self.refresh_columns(preferred_ean, preferred_qty, preferred_title, preferred_price)
        except Exception as exc:
            QMessageBox.warning(self, "Načtení souboru", str(exc))

    def save(self):
        try:
            path = self.path.text().strip()
            h_row = self.header_row.value()
            self.frame = load_frame(path, self.sheet.currentText(), header_row=h_row)
            self.store.add_or_update_supplier(
                self.supplier["id"] if self.supplier else None,
                self.name.text(), path, self.sheet.currentText(),
                self.ean.currentText(), self.qty.currentText(), self.frame,
                title_col=self.title_col.currentText(),
                price_col=self.price_col.currentText(),
                header_row=h_row)
        except Exception as exc:
            QMessageBox.warning(self, "Dodavatel", str(exc))
            return
        self.accept()


class SupplierManager(QDialog):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Dodavatelé")
        self.resize(760, 360)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Dodavatel", "Soubor", "List"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        buttons = QHBoxLayout()
        for label, fn in (("Přidat", self.add), ("Upravit", self.edit), ("Odebrat", self.remove)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        close = QPushButton("Zavřít")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self):
        self.items = self.store.suppliers()
        self.table.setRowCount(len(self.items))
        for i, s in enumerate(self.items):
            for j, value in enumerate((s["name"], s["path"], s["sheet"])):
                self.table.setItem(i, j, QTableWidgetItem(str(value)))

    def selected(self):
        row = self.table.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def add(self):
        if SupplierEditor(self.store, parent=self).exec():
            self.refresh()

    def edit(self):
        item = self.selected()
        if item and SupplierEditor(self.store, item, self).exec():
            self.refresh()

    def remove(self):
        item = self.selected()
        if not item:
            return
        answer = QMessageBox.question(self, "Odebrat dodavatele",
            f"Opravdu odebrat dodavatele „{item['name']}“ včetně jeho inventury?")
        if answer == QMessageBox.Yes:
            try:
                self.store.delete_supplier(item["id"])
            except Exception as exc:
                QMessageBox.warning(self, "Odebrat dodavatele", str(exc))
                return
            self.refresh()


class FastStockProxyModel(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._tokens: list[str] = []

    def set_filter_query(self, text: str):
        folded = _fold_text(text)
        tokens = folded.split() if folded else []
        if tokens == self._tokens:
            return
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self._tokens = tokens
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self._tokens = tokens
            self.invalidateRowsFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        if not self._tokens:
            return True
        model = self.sourceModel()
        if model is None:
            return True
        idx = model.index(source_row, 0, source_parent)
        blob = model.data(idx, Qt.ItemDataRole.UserRole + 10) or ""
        return all(tok in blob for tok in self._tokens)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store: Store | None = None
        self.current_ean = ""
        self.last_supplier_by_ean = {}
        self.changes_since_backup = 0
        self.resize(1200, 700)

        self.search_mode_combo = QComboBox()
        self.search_mode_combo.addItem("EAN", "ean")
        self.search_mode_combo.addItem("Název", "title")
        self.search_mode_combo.setMinimumHeight(42)
        self.search_mode_combo.currentIndexChanged.connect(self.on_search_mode_changed)

        self.scan = QLineEdit()
        self.scan.setPlaceholderText("Naskenuj EAN a čtečka odešle Enter…")
        self.scan.setMinimumHeight(42)
        self.scan.textChanged.connect(self.on_scan_text_changed)
        self.scan.returnPressed.connect(self.on_scan)

        self._all_titles: list[tuple[str, str]] = []
        self._completer_model = QStringListModel(self)
        self.title_completer = QCompleter(self._completer_model, self)
        self.title_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.title_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.title_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.title_completer.activated[str].connect(self._on_completer_activated)
        self.title_completer.popup().installEventFilter(self)
        self.scan.installEventFilter(self)

        self.supplier_combo = QComboBox()
        self.supplier_combo.currentIndexChanged.connect(self.update_selected_info)
        self.supplier_info = QLabel(" ")

        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 99999)
        self.qty_spin.setValue(1)
        self.qty_spin.setMinimumHeight(38)
        self.qty_spin.setMinimumWidth(110)
        self.qty_spin.setEnabled(False)
        self.qty_spin.valueChanged.connect(self._sync_add_button_text)
        self.qty_spin.lineEdit().returnPressed.connect(self.add_current)

        self.add_button = QPushButton("Přidat 1 ks")
        self.add_button.setMinimumHeight(38)
        self.add_button.setAutoDefault(False)
        self.add_button.setDefault(False)
        self.add_button.clicked.connect(self.add_current)
        self.add_button.setEnabled(False)

        self.auto_insert_checkbox = QCheckBox("Auto insert (1 ks)")
        self.auto_insert_checkbox.setChecked(False)
        self.auto_insert_checkbox.toggled.connect(self.on_auto_insert_toggled)

        add_row = QHBoxLayout()
        add_row.addWidget(self.qty_spin)
        add_row.addWidget(self.add_button, 1)
        add_row.addWidget(self.auto_insert_checkbox)

        top = QHBoxLayout()
        top.addWidget(self.search_mode_combo)
        top.addWidget(self.scan, 1)

        selection = QFormLayout()
        selection.addRow("Dodavatel:", self.supplier_combo)
        selection.addRow("Evidence / napočítáno / zbývá:", self.supplier_info)
        selection.addRow("Počet kusů:", add_row)

        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filtr (EAN, dodavatel, počet)…")
        self.filter_input.setClearButtonEnabled(True)
        self.stats_label = QLabel(" ")

        history_bar = QHBoxLayout()
        history_bar.addWidget(QLabel("Přehled napočítaných:"))
        history_bar.addWidget(self.filter_input, 1)
        history_bar.addWidget(self.stats_label)

        self.stock_model = GroupedStockModel(self)
        self.stock_proxy = FastStockProxyModel(self)
        self.stock_proxy.setSourceModel(self.stock_model)
        self.stock_proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.stock_proxy.setDynamicSortFilter(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(130)
        self._filter_timer.timeout.connect(self._apply_filter_now)
        self.filter_input.textChanged.connect(self.on_filter_changed)

        self.history = QTableView()
        self.history.setModel(self.stock_proxy)
        self.history.setSortingEnabled(True)
        self.history.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.history.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.history.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.history.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.history.setItemDelegateForColumn(4, CountSpinBoxDelegate(self.history))
        self.history.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.history.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(top)
        layout.addSpacing(10)
        layout.addLayout(selection)
        layout.addSpacing(18)
        self.editable_checkbox = QCheckBox("editable")
        self.editable_checkbox.setChecked(False)
        self.editable_checkbox.toggled.connect(self.on_editable_toggled)

        bottom_bar = QHBoxLayout()
        bottom_bar.addWidget(self.editable_checkbox)
        bottom_bar.addStretch(1)

        self.log_list = QListWidget()
        self.log_list.setMinimumWidth(260)
        self.log_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.log_list.itemClicked.connect(self.on_log_item_clicked)

        log_panel = QWidget()
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(QLabel("Log posledních akcí:"))
        log_layout.addWidget(self.log_list, 1)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        content_splitter.addWidget(self.history)
        content_splitter.addWidget(log_panel)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 1)

        layout.addLayout(history_bar)
        layout.addWidget(content_splitter, 1)
        layout.addLayout(bottom_bar)

        self.welcome_widget = self._build_welcome_widget()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.welcome_widget)
        self.stack.addWidget(central)
        self.setCentralWidget(self.stack)

        menu = self.menuBar().addMenu("Soubor")
        new_inv_action = menu.addAction("Nová inventura…")
        new_inv_action.triggered.connect(self.new_inventory)
        self.rename_inv_action = menu.addAction("Přejmenovat inventuru…")
        self.rename_inv_action.triggered.connect(self.rename_inventory)
        self.save_inv_action = menu.addAction("Uložit inventuru jako…")
        self.save_inv_action.triggered.connect(self.save_inventory_as)
        open_inv_action = menu.addAction("Otevřít inventuru…")
        open_inv_action.triggered.connect(self.open_inventory)
        self.recent_menu = menu.addMenu("Recent files")
        self._rebuild_recent_menu()
        self.delete_all_action = menu.addAction("Smazat aktuální inventuru…")
        self.delete_all_action.triggered.connect(self.delete_all_inventory)
        menu.addSeparator()
        self.suppliers_action = menu.addAction("Dodavatelé…")
        self.suppliers_action.triggered.connect(self.manage_suppliers)
        self.export_menu = menu.addMenu("Exportovat XLSX")
        export_single_action = self.export_menu.addAction("Jeden soubor (více listů)…")
        export_single_action.triggered.connect(self.export_xlsx_single)
        export_folder_action = self.export_menu.addAction("Samostatné soubory do složky…")
        export_folder_action.triggered.connect(self.export_xlsx_folder)
        self.backup_action = menu.addAction("Vytvořit zálohu nyní")
        self.backup_action.triggered.connect(self.make_backup)
        backup_dir_action = menu.addAction("Složka pro zálohy…")
        backup_dir_action.triggered.connect(self.choose_backup_dir)
        menu.addSeparator()
        self.undo_action = menu.addAction("Zpět (Undo)")
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.triggered.connect(self.undo)
        self.redo_action = menu.addAction("Znovu (Redo)")
        self.redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        self.redo_action.triggered.connect(self.redo)
        menu.addSeparator()
        quit_action = menu.addAction("Ukončit")
        quit_action.triggered.connect(self.close)

        self.pace_label = QLabel("Tempo: —")
        self.pace_label.setContentsMargins(8, 0, 4, 0)
        self.statusBar().addPermanentWidget(self.pace_label)

        last_db = get_last_open_db()
        if last_db is not None and last_db.is_file():
            self._activate_db_path(last_db, "Inventura načtena")
        else:
            if last_db is not None:
                set_last_open_db(None)
            self._sync_db_state()

    def _build_welcome_widget(self) -> QWidget:
        wrapper = QWidget()
        outer = QVBoxLayout(wrapper)
        outer.addStretch(1)

        panel = QWidget()
        panel.setMaximumWidth(460)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setSpacing(8)

        heading = QLabel("Inventura")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet("font-size: 22px; font-weight: 600; margin-bottom: 8px;")
        panel_layout.addWidget(heading)

        self.welcome_buttons_layout = QVBoxLayout()
        self.welcome_buttons_layout.setSpacing(8)
        panel_layout.addLayout(self.welcome_buttons_layout)

        row_h = QHBoxLayout()
        row_h.addStretch(1)
        row_h.addWidget(panel)
        row_h.addStretch(1)
        outer.addLayout(row_h)
        outer.addStretch(1)

        self._rebuild_welcome_buttons()
        return wrapper

    def _rebuild_welcome_buttons(self):
        if not hasattr(self, "welcome_buttons_layout"):
            return
        while self.welcome_buttons_layout.count():
            item = self.welcome_buttons_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        btn_style = (
            "QPushButton { text-align: left; padding: 12px 16px; font-size: 14px; "
            "border: 1px solid #555; border-radius: 6px; }"
            "QPushButton:hover { background-color: rgba(128, 128, 128, 0.15); }"
        )

        new_btn = QPushButton("+  Nová inventura")
        new_btn.setStyleSheet(btn_style)
        new_btn.clicked.connect(self.new_inventory)
        self.welcome_buttons_layout.addWidget(new_btn)

        recent = [p for p in load_recent_files() if Path(p).is_file()][:5]
        for raw in recent:
            p = Path(raw)
            btn = QPushButton(f"{p.name}  —  {p.parent}")
            btn.setToolTip(str(p))
            btn.setStyleSheet(btn_style)
            btn.clicked.connect(lambda _checked=False, path=raw: self.open_recent_file(path))
            self.welcome_buttons_layout.addWidget(btn)

    def _enter_empty_state(self, message: str | None = None):
        if self.store is not None:
            try:
                self.store.close()
            except Exception:
                pass
            self.store = None
        set_last_open_db(None)
        self.current_ean = ""
        self.last_supplier_by_ean.clear()
        self.changes_since_backup = 0
        self.stock_model.reload([])
        self._all_titles = []
        self._completer_model.setStringList([])
        self.log_list.clear()
        self.supplier_combo.blockSignals(True)
        self.supplier_combo.clear()
        self.supplier_combo.blockSignals(False)
        self.supplier_info.setText(" ")
        self.add_button.setEnabled(False)
        self.qty_spin.setEnabled(False)
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        self._rebuild_recent_menu()
        self._rebuild_welcome_buttons()
        self._sync_db_state(message)

    def _sync_db_state(self, message: str | None = None):
        has_db = self.store is not None
        self.rename_inv_action.setEnabled(has_db)
        self.save_inv_action.setEnabled(has_db)
        self.delete_all_action.setEnabled(has_db)
        self.suppliers_action.setEnabled(has_db)
        self.export_menu.setEnabled(has_db)
        self.backup_action.setEnabled(has_db)
        self.undo_action.setEnabled(False)
        self.redo_action.setEnabled(False)
        if hasattr(self, "stack"):
            self.stack.setCurrentIndex(1 if has_db else 0)
        self._update_window_title_and_status(message)
        if has_db:
            self.refresh_history()
            self._focus_scan_input()

    def _update_window_title_and_status(self, message: str | None = None):
        if self.store is None:
            self.setWindowTitle("Inventura")
            msg = message or "Vyber nebo založ inventuru."
            self.statusBar().showMessage(msg)
            return
        title = self.store.title()
        self.setWindowTitle(f"Inventura: {title}")
        status = f"{title} ({self.store.db_path})"
        if message:
            self.statusBar().showMessage(f"{message} — {status}", 5000)
        else:
            self.statusBar().showMessage(status)

    def _focus_qty_spin(self):
        self.qty_spin.setFocus(Qt.FocusReason.TabFocusReason)
        if self.qty_spin.lineEdit() is not None:
            self.qty_spin.lineEdit().selectAll()

    def _focus_scan_input(self):
        self.scan.setFocus(Qt.FocusReason.TabFocusReason)

    def _compute_pace_text(self, idle_gap_sec: float = 60.0) -> tuple[str, str]:
        rows = self.store.db.execute(
            "SELECT delta, scanned_at FROM scans ORDER BY id DESC LIMIT 120"
        ).fetchall()
        if len(rows) < 2:
            return "Tempo: —", "Čisté tempo (bez pauz > 60 s) / celkové tempo"
        parsed = []
        for r in rows:
            try:
                dt = datetime.fromisoformat(str(r["scanned_at"]))
                delta = max(0, int(r["delta"] or 0))
                parsed.append((dt, delta))
            except Exception:
                continue
        if len(parsed) < 2:
            return "Tempo: —", "Čisté tempo (bez pauz > 60 s) / celkové tempo"

        # 1) Čisté (aktivní) tempo: pauzy delší než idle_gap_sec se do času nepočítají
        active_pieces = parsed[0][1]
        active_sec = 0.0
        for i in range(len(parsed) - 1):
            gap = (parsed[i][0] - parsed[i + 1][0]).total_seconds()
            if gap <= idle_gap_sec:
                active_sec += max(0.0, gap)
                active_pieces += parsed[i + 1][1]
            else:
                break

        if active_sec <= 1.0:
            active_str = "turbo"
        else:
            active_str = f"{(active_pieces / active_sec) * 60.0:.1f}"

        # 2) Celkové tempo z okna posledních 10 minut
        newest_dt = parsed[0][0]
        win10 = [(dt, d) for dt, d in parsed if (newest_dt - dt).total_seconds() <= 600]
        if len(win10) >= 2:
            span10 = (win10[0][0] - win10[-1][0]).total_seconds()
            if span10 > 1.0:
                total_rate = (sum(d for _, d in win10) / span10) * 60.0
                overall_str = f"{total_rate:.1f}"
            else:
                overall_str = "turbo"
        else:
            overall_str = "—"

        text = f"Tempo: {active_str} / {overall_str} ks/min"
        tooltip = (
            f"Aktivní tempo (bez pauz > {int(idle_gap_sec)} s): {active_str} ks/min\n"
            f"Celkové tempo (posledních 10 min): {overall_str} ks/min"
        )
        return text, tooltip

    def _update_stats_and_undo(self, refresh_log: bool = True):
        (
            total_pieces,
            expected_pieces,
            grouped_rows,
            unique_eans,
            expected_eans,
            undo_count,
        ) = self.store.scan_stats()
        self._cached_grouped_rows = grouped_rows
        self._cached_unique_eans = unique_eans
        self._cached_expected_eans = expected_eans
        self._cached_total_pieces = total_pieces
        self._cached_expected_pieces = expected_pieces
        self._update_filter_stats_label()
        if hasattr(self, "pace_label"):
            pace_text, pace_tip = self._compute_pace_text(idle_gap_sec=60.0)
            self.pace_label.setText(pace_text)
            self.pace_label.setToolTip(pace_tip)
        self.undo_action.setEnabled(undo_count > 0)
        self.redo_action.setEnabled(self.store.can_redo())
        if refresh_log:
            self._refresh_log()

    def _update_filter_stats_label(self):
        grouped_rows = getattr(self, "_cached_grouped_rows", self.stock_model.rowCount())
        unique_eans = getattr(self, "_cached_unique_eans", 0)
        expected_eans = getattr(self, "_cached_expected_eans", 0)
        total_pieces = getattr(self, "_cached_total_pieces", 0)
        expected_pieces = getattr(self, "_cached_expected_pieces", 0)
        visible = self.stock_proxy.rowCount()
        if self.filter_input.text().strip():
            self.stats_label.setText(
                f"Zobrazeno: {visible} / Řádků: {grouped_rows} | Produktů: {unique_eans} / {expected_eans} | Kusů: {total_pieces} / {expected_pieces}"
            )
        else:
            self.stats_label.setText(
                f"Řádků: {grouped_rows} | Produktů: {unique_eans} / {expected_eans} | Kusů: {total_pieces} / {expected_pieces}"
            )

    def _play_not_found_sound(self):
        if sys.platform.startswith("win"):
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                return
            except Exception:
                pass
        else:
            sound_candidates = [
                "/usr/share/sounds/freedesktop/stereo/dialog-error.oga",
                "/usr/share/sounds/freedesktop/stereo/bell.oga",
                "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga",
            ]
            sound_file = next((p for p in sound_candidates if Path(p).is_file()), None)
            if sound_file:
                for player in ("pw-play", "paplay", "ogg123"):
                    if shutil.which(player):
                        try:
                            subprocess.Popen(
                                [player, sound_file],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                            )
                            return
                        except OSError:
                            pass
        QApplication.beep()

    def _refresh_log(self, limit: int = 100):
        if not hasattr(self, "log_list"):
            return
        self.log_list.clear()
        for row in self.store.recent_scans(limit=limit):
            ts = str(row["scanned_at"] or "")
            time_part = ts.split("T", 1)[1] if "T" in ts else ts
            delta = int(row["delta"]) if row["delta"] is not None else 1
            supplier = str(row["supplier"] or "?")
            ean = str(row["ean"])
            title = " ".join(str(row["title"] or "").split())
            if len(title) > 36:
                title = title[:35].rstrip() + "…"
            suffix = f" — {title}" if title else ""
            item = QListWidgetItem(f"[{time_part}] {ean} ({delta:+d} ks) — {supplier}{suffix}")
            sid = row["supplier_id"]
            if sid is not None:
                item.setData(Qt.ItemDataRole.UserRole, (int(sid), ean))
            self.log_list.addItem(item)

    def on_log_item_clicked(self, item):
        if item is None:
            return
        payload = item.data(Qt.ItemDataRole.UserRole)
        if not payload:
            return
        supplier_id, ean = payload
        self._scroll_to_item(int(supplier_id), str(ean))

    def _scroll_to_item(self, supplier_id: int, ean: str):
        src_row = self.stock_model.find_row(supplier_id, ean)
        if src_row < 0:
            return
        src_index = self.stock_model.index(src_row, 0)
        proxy_index = self.stock_proxy.mapFromSource(src_index)
        if proxy_index.isValid():
            self.history.selectRow(proxy_index.row())
            self.history.scrollTo(proxy_index, QTableView.ScrollHint.PositionAtCenter)

    def on_filter_changed(self, text):
        self._pending_filter_text = text
        self._filter_timer.start()

    def _apply_filter_now(self):
        text = getattr(self, "_pending_filter_text", self.filter_input.text())
        self.stock_proxy.set_filter_query(text)
        self._update_filter_stats_label()

    def on_editable_toggled(self, checked: bool):
        self.stock_model.set_editable(checked)
        if checked:
            self.history.setEditTriggers(
                QTableView.EditTrigger.DoubleClicked | QTableView.EditTrigger.EditKeyPressed
            )
            self.statusBar().showMessage("Úprava tabulky zapnuta (Název, Cena, Počet; 0 řádek odebere).", 3500)
        else:
            self.history.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
            self.statusBar().showMessage("Úprava tabulky vypnuta.", 2500)

    def apply_table_edit(self, supplier_id: int, ean: str, col: int, raw_value) -> bool:
        try:
            if col == 1:
                new_title = str(raw_value or "").strip()
                self.store.set_item_meta(supplier_id, ean, title=new_title, update_all_suppliers_for_ean=False)
                db_row = self.store.stock_row(supplier_id, ean)
                self.stock_model.upsert_or_remove(supplier_id, ean, db_row)
                self.statusBar().showMessage(f"Upraven název u {ean}.", 3500)
                return True
            if col == 2:
                text = str(raw_value or "").strip()
                if text == "":
                    new_price = None
                else:
                    new_price = price_value(text)
                    if new_price is None or new_price < 0:
                        raise ValueError("Cena musí být nezáporné číslo nebo prázdné.")
                self.store.set_item_meta(supplier_id, ean, price=new_price, update_all_suppliers_for_ean=False)
                db_row = self.store.stock_row(supplier_id, ean)
                self.stock_model.upsert_or_remove(supplier_id, ean, db_row)
                self.statusBar().showMessage(f"Upravena cena u {ean}.", 3500)
                return True
            if col == 4:
                text = str(raw_value).strip().replace(" ", "").replace(" ", "")
                if not re.fullmatch(r"\d+", text):
                    raise ValueError("Počet musí být celé nezáporné číslo.")
                new_counted = int(text)
                delta = self.store.set_counted(supplier_id, ean, new_counted)
                if delta == 0:
                    return False
                self.changes_since_backup += abs(delta)
                db_row = self.store.stock_row(supplier_id, ean)
                self.stock_model.upsert_or_remove(supplier_id, ean, db_row)
                self._update_stats_and_undo()
                if new_counted == 0:
                    self.last_supplier_by_ean.pop(ean, None)
                    active_scan_ean = ean_text(self.scan.text())
                    if self.current_ean == ean or active_scan_ean == ean or active_scan_ean == "":
                        self.current_ean = ""
                        self.scan.clear()
                        self.supplier_combo.blockSignals(True)
                        self.supplier_combo.clear()
                        self.supplier_combo.blockSignals(False)
                        self.supplier_info.setText(" ")
                        self.add_button.setEnabled(False)
                        self.qty_spin.setEnabled(False)
                        self.qty_spin.setValue(1)
                        self._sync_add_button_text(1)
                        self._focus_scan_input()
                    self.statusBar().showMessage(f"Odstraněn řádek {ean} (počet 0 ks).", 3500)
                else:
                    if self.current_ean == ean:
                        self._refresh_supplier_combo(ean, preferred_sid=supplier_id)
                    self.statusBar().showMessage(f"Upraven počet u {ean} na {new_counted} ks.", 3500)
                if self.changes_since_backup >= 20:
                    self.make_backup(silent=True)
                else:
                    self.statusBar().showMessage(f"Upraven počet u {ean} na {new_counted} ks.", 3500)
                return True
        except Exception as exc:
            QMessageBox.warning(self, "Úprava tabulky", str(exc))
            return False
        return False
    def rename_inventory(self):
        new_title, ok = QInputDialog.getText(
            self, "Přejmenovat inventuru", "Název inventury:",
            text=self.store.title()
        )
        if not ok:
            return
        cleaned = new_title.strip()
        if not cleaned:
            QMessageBox.warning(self, "Název inventury", "Název inventury nesmí být prázdný.")
            return
        self.store.set_title(cleaned)
        self._update_window_title_and_status("Inventura přejmenována")
        self._focus_scan_input()

    def _pick_initial_db_path(self) -> tuple[Path, Path | None]:
        recent = load_recent_files()
        if not recent:
            return DEFAULT_DB_FILE, None
        first = Path(recent[0])
        if first.is_file():
            return first, None
        return DEFAULT_DB_FILE, first

    def _rebuild_recent_menu(self):
        self.recent_menu.clear()
        all_recent = load_recent_files()
        existing = [p for p in all_recent if Path(p).is_file()]
        if len(existing) != len(all_recent):
            APP_DIR.mkdir(parents=True, exist_ok=True)
            RECENT_FILES_FILE.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        current = str(self.store.db_path.resolve()) if getattr(self, "store", None) is not None else ""
        if not existing:
            empty_action = self.recent_menu.addAction("(Prázdné)")
            empty_action.setEnabled(False)
            return
        for raw in existing:
            path = Path(raw)
            label = path.name
            if raw == current:
                label = f"{label}  (aktuální)"
            action = self.recent_menu.addAction(label)
            action.setToolTip(str(path))
            action.triggered.connect(lambda _checked=False, p=raw: self.open_recent_file(p))
        self.recent_menu.addSeparator()
        clear_action = self.recent_menu.addAction("Vymazat seznam")
        clear_action.triggered.connect(self._clear_recent_files)

    def _clear_recent_files(self):
        if RECENT_FILES_FILE.exists():
            RECENT_FILES_FILE.unlink()
        save_recent_file(self.store.db_path)
        self._rebuild_recent_menu()

    def _activate_db_path(self, path: Path | str, status_message: str):
        target = Path(path).expanduser().resolve()
        try:
            if self.store is None:
                self.store = Store(target)
            else:
                self.store.switch_db(target)
        except Exception as exc:
            remove_recent_file(target)
            QMessageBox.warning(self, "Chyba otevření databáze", f"Nepodařilo se otevřít inventuru:\n{target}\n\n{exc}")
            self._enter_empty_state("Otevření databáze selhalo.")
            return
        save_recent_file(target)
        set_last_open_db(target)
        self.current_ean = ""
        self.last_supplier_by_ean.clear()
        self.supplier_combo.clear()
        self.supplier_info.setText(" ")
        self.add_button.setEnabled(False)
        self.qty_spin.setEnabled(False)
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        self.changes_since_backup = 0
        self._rebuild_recent_menu()
        self._rebuild_welcome_buttons()
        self._sync_db_state(status_message)

    def open_recent_file(self, raw_path: str):
        target = Path(raw_path).expanduser().resolve()
        if not target.is_file():
            QMessageBox.warning(self, "Soubor nenalezen", f"Soubor neexistuje:\n{target}")
            self._rebuild_recent_menu()
            return
        if self.store is not None and target == self.store.db_path.resolve():
            self._focus_scan_input()
            return
        if self.store is not None:
            self.make_backup(silent=True)
        self._activate_db_path(target, "Inventura otevřena")

    def save_inventory_as(self):
        default_name = f"{slugify_filename(self.store.title())}.sqlite3"
        path, _ = QFileDialog.getSaveFileName(
            self, "Uložit inventuru jako", str(APP_DIR / default_name),
            "SQLite inventura (*.sqlite3 *.db);;Všechny soubory (*)")
        if not path:
            return
        if not path.lower().endswith((".sqlite3", ".db")):
            path += ".sqlite3"
        if self.store is None:
            return
        target = Path(path).expanduser().resolve()
        title, ok = QInputDialog.getText(
            self, "Název inventury", "Název inventury:",
            text=self.store.title() or target.stem
        )
        if not ok:
            return
        cleaned_title = title.strip() or target.stem
        if target == self.store.db_path.resolve():
            self.store.set_title(cleaned_title)
            save_recent_file(self.store.db_path)
            self._rebuild_recent_menu()
            self._rebuild_welcome_buttons()
            self._update_window_title_and_status("Inventura uložena")
            self._focus_scan_input()
            return
        try:
            self.store.save_as_copy(target, title=cleaned_title)
        except Exception as exc:
            QMessageBox.critical(self, "Chyba ukládání", str(exc))
            return
        save_recent_file(self.store.db_path)
        set_last_open_db(self.store.db_path)
        self._rebuild_recent_menu()
        self._update_window_title_and_status("Inventura uložena")
        self._focus_scan_input()

    def new_inventory(self):
        default_title = f"Inventura {datetime.now().strftime('%Y-%m-%d')}"
        title, ok = QInputDialog.getText(
            self, "Nová inventura", "Název nové inventury:",
            text=default_title,
        )
        if not ok:
            return
        cleaned_title = title.strip() or f"Inventura {stamp()}"
        default_file = f"{slugify_filename(cleaned_title)}.sqlite3"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Vybrat umístění pro novou inventuru",
            str(APP_DIR / default_file),
            "SQLite inventura (*.sqlite3 *.db);;Všechny soubory (*)",
        )
        if not path:
            return
        if not path.lower().endswith((".sqlite3", ".db")):
            path += ".sqlite3"
        target = Path(path).expanduser().resolve()

        if self.store is not None:
            self.make_backup(silent=True)
        try:
            if self.store is not None and target == self.store.db_path.resolve():
                self.store.reset_inventory(delete_suppliers=False)
                self.store.set_title(cleaned_title)
            else:
                if target.exists():
                    target.unlink()
                if self.store is None:
                    self.store = Store(target)
                    self.store.set_title(cleaned_title)
                else:
                    self.store.switch_db(target, title=cleaned_title)
        except Exception as exc:
            QMessageBox.critical(self, "Chyba zakládání", str(exc))
            self._enter_empty_state("Založení inventury selhalo.")
            return
        save_recent_file(self.store.db_path)
        set_last_open_db(self.store.db_path)
        self.current_ean = ""
        self.last_supplier_by_ean.clear()
        self.supplier_combo.clear()
        self.supplier_info.setText(" ")
        self.add_button.setEnabled(False)
        self.qty_spin.setEnabled(False)
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        self.changes_since_backup = 0
        self._rebuild_recent_menu()
        self._rebuild_welcome_buttons()
        self._sync_db_state("Nová inventura připravena")

    def delete_all_inventory(self):
        answer = QMessageBox.warning(
            self, "Smazat aktuální inventuru",
            "Opravdu smazat VŠE včetně dodavatelů, evidovaných seznamů a napočítaných kusů?\n\n"
            "Před smazáním se automaticky vytvoří CSV záloha.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        confirm = QMessageBox.question(
            self, "Potvrzení smazání",
            "Tato akce nevratně vyprázdní aktuální databázi inventury. Pokračovat?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        self.make_backup(silent=True)
        self.store.reset_inventory(delete_suppliers=True)
        self.current_ean = ""
        self.last_supplier_by_ean.clear()
        self.supplier_combo.clear()
        self.supplier_info.setText(" ")
        self.add_button.setEnabled(False)
        self.qty_spin.setEnabled(False)
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        self.changes_since_backup = 0
        self.refresh_history()
        self._update_window_title_and_status("Aktuální inventura smazána")
        self._focus_scan_input()

    def open_inventory(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Otevřít soubor inventury", str(APP_DIR),
            "SQLite inventura (*.sqlite3 *.db);;Všechny soubory (*)")
        if not path:
            return
        if self.store is not None:
            self.make_backup(silent=True)
        self._activate_db_path(path, "Inventura otevřena")

    def manage_suppliers(self):
        SupplierManager(self.store, self).exec()
        self.refresh_history()
        if self.current_ean:
            self.show_ean(self.current_ean, ask_if_multiple=False)

    def is_title_search_mode(self) -> bool:
        return self.search_mode_combo.currentData() == "title"

    def _refresh_title_completer(self):
        self._all_titles = self.store.distinct_title_entries(limit=None) if hasattr(self, "store") else []
        self._update_title_completer_matches(self.scan.text() if hasattr(self, "scan") else "")

    def _format_completer_item(self, title: str, ean: str) -> str:
        return f"{title} — {ean}" if ean else title

    def _strip_ean_from_completer_text(self, text: str) -> str:
        raw = str(text or "").strip()
        if " — " in raw:
            left, right = raw.rsplit(" — ", 1)
            if re.fullmatch(r"[0-9A-Za-z-]+", right.strip()):
                return left.strip()
        return raw

    def _update_title_completer_matches(self, query: str):
        if not hasattr(self, "_completer_model"):
            return
        entries = self._all_titles
        if not entries:
            self._completer_model.setStringList([])
            return
        folded_q = _fold_text(query)
        if not folded_q:
            self._completer_model.setStringList([self._format_completer_item(t, e) for t, e in entries[:200]])
            return
        tokens = folded_q.split()
        exact_prefix = []
        contains_all = []
        for t, e in entries:
            ft = _fold_text(f"{t} {e}")
            label = self._format_completer_item(t, e)
            if _fold_text(t).startswith(folded_q) or e.lower().startswith(folded_q):
                exact_prefix.append(label)
            elif all(tok in ft for tok in tokens):
                contains_all.append(label)
        matched = exact_prefix + contains_all
        if matched:
            self._completer_model.setStringList(matched[:300])
        else:
            # Fallback: když už nic přesně nesedí, načti zbytek katalogu, ať má uživatel z čeho vybrat
            self._completer_model.setStringList([self._format_completer_item(t, e) for t, e in entries[:300]])

    def on_search_mode_changed(self, _index: int):
        is_title = self.is_title_search_mode()
        self.scan.clear()
        self.current_ean = ""
        self.supplier_combo.blockSignals(True)
        self.supplier_combo.clear()
        self.supplier_combo.blockSignals(False)
        self.supplier_info.setText(" ")
        self.add_button.setEnabled(False)
        self.qty_spin.setEnabled(False)
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        if is_title:
            self._refresh_title_completer()
            self.scan.setCompleter(None)
            self.title_completer.setWidget(self.scan)
            self.scan.setPlaceholderText("Napiš část názvu knihy a stiskni Enter…")
        else:
            self.scan.setCompleter(None)
            if hasattr(self, "title_completer"):
                self.title_completer.popup().hide()
            self.scan.setPlaceholderText("Naskenuj EAN a čtečka odešle Enter…")
        self._focus_scan_input()

    def eventFilter(self, obj, event):
        if self.is_title_search_mode() and event.type() == event.Type.KeyPress:
            popup = self.title_completer.popup()
            if obj is self.scan and popup.isVisible():
                key = event.key()
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    popup.setFocus()
                    QApplication.sendEvent(popup, event)
                    return True
                if key == Qt.Key.Key_Escape:
                    popup.hide()
                    return True
            if obj is popup:
                key = event.key()
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    idx = popup.currentIndex()
                    raw = str(idx.data(Qt.ItemDataRole.DisplayRole) or "") if idx.isValid() else ""
                    popup.hide()
                    self.scan.setFocus()
                    if raw:
                        self.scan.setText(raw)
                    self.on_scan()
                    return True
                if key == Qt.Key.Key_Escape:
                    popup.hide()
                    self.scan.setFocus()
                    return True
        return super().eventFilter(obj, event)

    def _on_completer_activated(self, value):
        if isinstance(value, QModelIndex):
            text = str(value.data(Qt.ItemDataRole.DisplayRole) or "")
        else:
            text = str(value or "")
        if not text:
            return
        self.scan.setText(text)
        self.scan.setFocus()

    def on_scan_text_changed(self, text: str):
        if self.is_title_search_mode():
            self._update_title_completer_matches(text)
            cleaned = text.strip()
            if cleaned:
                self.title_completer.complete()
            if not cleaned:
                if hasattr(self, "title_completer"):
                    self.title_completer.popup().hide()
                self.current_ean = ""
                self.supplier_combo.blockSignals(True)
                self.supplier_combo.clear()
                self.supplier_combo.blockSignals(False)
                self.supplier_info.setText(" ")
                self.add_button.setEnabled(False)
                self.qty_spin.setEnabled(False)
                self.qty_spin.setValue(1)
                self._sync_add_button_text(1)
            return
        ean = ean_text(text)
        if not ean or ean != self.current_ean:
            self.current_ean = ""
            self.supplier_combo.blockSignals(True)
            self.supplier_combo.clear()
            self.supplier_combo.blockSignals(False)
            self.supplier_info.setText(" ")
            self.add_button.setEnabled(False)
            self.qty_spin.setEnabled(False)
            self.qty_spin.setValue(1)
            self._sync_add_button_text(1)

    def _handle_title_search(self, query: str):
        clean_query = self._strip_ean_from_completer_text(query)
        explicit_ean = ""
        if " — " in query:
            _, right = query.rsplit(" — ", 1)
            if re.fullmatch(r"[0-9A-Za-z-]+", right.strip()):
                explicit_ean = right.strip()

        if explicit_ean:
            matches = self.store.db.execute("""
            SELECT t.ean,
                   t.supplier_id,
                   s.name AS supplier,
                   COALESCE(t.title, '') AS title,
                   t.price,
                   COALESCE(t.expected, 0) AS expected,
                   COALESCE(t.counted, 0) AS counted,
                   COALESCE(t.expected, 0) - COALESCE(t.counted, 0) AS remaining
            FROM stock t
            JOIN suppliers s ON s.id = t.supplier_id
            WHERE t.ean = ?
            ORDER BY remaining DESC, s.name COLLATE NOCASE
            """, (explicit_ean,)).fetchall()
        else:
            matches = self.store.search_by_title(clean_query)
            if not matches:
                folded_q = _fold_text(clean_query)
                tokens = folded_q.split()
                if tokens:
                    all_rows = self.store.db.execute("""
                    SELECT t.ean,
                           t.supplier_id,
                           s.name AS supplier,
                           COALESCE(t.title, '') AS title,
                           t.price,
                           COALESCE(t.expected, 0) AS expected,
                           COALESCE(t.counted, 0) AS counted,
                           COALESCE(t.expected, 0) - COALESCE(t.counted, 0) AS remaining
                    FROM stock t
                    JOIN suppliers s ON s.id = t.supplier_id
                    WHERE TRIM(COALESCE(t.title, '')) != ''
                    """).fetchall()
                    matches = [
                        r for r in all_rows
                        if all(tok in _fold_text(f"{r['title']} {r['ean']}") for tok in tokens)
                    ]
        if not matches:
            self._play_not_found_sound()
            self.statusBar().showMessage(f"Podle názvu „{clean_query}“ nebyla nalezena žádná kniha.", 4000)
            self._focus_scan_input()
            return

        dlg = TitleChoiceDialog(clean_query, matches, self)
        if not dlg.exec() or dlg.selected_match is None:
            self._focus_scan_input()
            return
        chosen = dlg.selected_match

        ean = str(chosen["ean"])
        sid = int(chosen["supplier_id"])
        self.last_supplier_by_ean[ean] = sid
        self.scan.clear()
        self.current_ean = ean
        self._refresh_supplier_combo(ean, preferred_sid=sid)
        self._scroll_to_item(sid, ean)
        if self.auto_insert_checkbox.isChecked():
            self._insert_ean_for_supplier(ean, sid, 1, skip_over_warning=True)
        else:
            self._focus_qty_spin()

    def on_scan(self):
        if self.is_title_search_mode():
            query = self.scan.text().strip()
            if not query:
                self._focus_scan_input()
                return
            if not self.store.suppliers():
                QMessageBox.warning(self, "Chybí dodavatelé",
                                    "Nejprve přidej alespoň jednoho dodavatele v menu Soubor → Dodavatelé.")
                self._focus_scan_input()
                return
            self._handle_title_search(query)
            return
        ean = ean_text(self.scan.text())
        if not ean:
            self._focus_scan_input()
            return
        if not self.store.suppliers():
            QMessageBox.warning(self, "Chybí dodavatelé",
                                "Nejprve přidej alespoň jednoho dodavatele v menu Soubor → Dodavatelé.")
            self._focus_scan_input()
            return
        if getattr(self, "last_deleted_ean", "") == ean:
            self.scan.clear()
            self.current_ean = ""
            self.supplier_combo.clear()
            self.supplier_info.setText(" ")
            self.add_button.setEnabled(False)
            self.qty_spin.setEnabled(False)
            self.statusBar().showMessage(f"EAN {ean} byl smazán — horní pole vyčištěno.", 3500)
            self._focus_scan_input()
            return
        self.show_ean(ean, ask_if_multiple=True)

    def _refresh_supplier_combo(self, ean, preferred_sid=None, choices=None):
        if choices is None:
            choices = self.store.choices(ean)
        self.supplier_combo.blockSignals(True)
        self.supplier_combo.clear()
        for row in choices:
            label = (f"{row['name']}  —  {fmt_qty(row['counted'])}/{fmt_qty(row['expected'])}"
                     f"  (zbývá {fmt_qty(row['remaining'])})")
            self.supplier_combo.addItem(label, row["supplier_id"])
        target_sid = preferred_sid if preferred_sid is not None else self.last_supplier_by_ean.get(ean)
        if target_sid is not None:
            idx = self.supplier_combo.findData(target_sid)
            if idx >= 0:
                self.supplier_combo.setCurrentIndex(idx)
            else:
                self.supplier_combo.setCurrentIndex(-1)
        else:
            # EAN nikde nenalezen (ani dříve nepřiřazen) -> ponechat prázdné pro ruční výběr
            self.supplier_combo.setCurrentIndex(-1)
        self.supplier_combo.blockSignals(False)
        self.update_selected_info()
        return choices

    def on_auto_insert_toggled(self, checked: bool):
        if checked:
            self.qty_spin.setValue(1)
            self.qty_spin.setEnabled(False)
            self._sync_add_button_text(1)
        else:
            self.qty_spin.setEnabled(self.selected_choice() is not None)
        self._focus_scan_input()

    def _insert_ean_for_supplier(self, ean: str, sid: int, qty: int, skip_over_warning: bool = False) -> bool:
        row = None
        for r in self.store.choices(ean):
            if r["supplier_id"] == sid:
                row = r
                break
        if row is None:
            return False
        if not skip_over_warning and row["counted"] + qty > row["expected"]:
            answer = QMessageBox.question(
                self, "Překročení evidence",
                f"Dodavatel {row['name']} má evidováno {fmt_qty(row['expected'])} ks, "
                f"napočítáno je {row['counted']} ks.\n\n"
                f"Přidat {qty} ks i nad evidovaný počet?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                self._focus_scan_input()
                return False
        self.store.increment(sid, ean, qty=qty)
        self.last_supplier_by_ean[ean] = sid
        self.changes_since_backup += qty
        self._refresh_supplier_combo(ean, preferred_sid=sid)
        db_row = self.store.stock_row(sid, ean)
        self.stock_model.upsert_or_remove(sid, ean, db_row)
        self._scroll_to_item(sid, ean)
        self._update_stats_and_undo()
        if self.changes_since_backup >= 20:
            self.make_backup(silent=True)
        self.scan.clear()
        self.current_ean = ""
        self.qty_spin.setValue(1)
        self._sync_add_button_text(1)
        rem_products, rem_pieces = self.store.supplier_remaining_stats(sid)
        self.statusBar().showMessage(
            f"Přidáno: {ean} (+{qty} ks) — {row['name']} | Zbývá u dodavatele: {rem_products} produktů ({rem_pieces} ks)",
            7000,
        )
        self._focus_scan_input()
        return True

    def show_ean(self, ean, ask_if_multiple: bool = True):
        self.current_ean = ean
        choices = self.store.choices(ean)
        matches = [r for r in choices if r["found"]]
        auto_insert = self.auto_insert_checkbox.isChecked()

        chosen_sid = None
        if len(matches) == 0 and ask_if_multiple:
            self._play_not_found_sound()
            self.statusBar().showMessage(f"EAN {ean} nebyl nalezen u žádného dodavatele.", 4000)
        elif len(matches) == 1:
            chosen_sid = matches[0]["supplier_id"]
            if auto_insert and ask_if_multiple:
                self._insert_ean_for_supplier(ean, chosen_sid, 1, skip_over_warning=True)
                return
        elif len(matches) > 1 and ask_if_multiple:
            self._play_not_found_sound()
            dlg = SupplierChoiceDialog(ean, matches, self)
            if dlg.exec() and dlg.selected_supplier_id is not None:
                chosen_sid = dlg.selected_supplier_id
                if auto_insert:
                    self._insert_ean_for_supplier(ean, chosen_sid, 1, skip_over_warning=True)
                    return
            else:
                self._refresh_supplier_combo(ean, preferred_sid=matches[0]["supplier_id"], choices=choices)
                self._focus_scan_input()
                return
        elif len(matches) > 1:
            chosen_sid = self.last_supplier_by_ean.get(ean, matches[0]["supplier_id"])

        self._refresh_supplier_combo(ean, preferred_sid=chosen_sid, choices=choices)
        if chosen_sid is not None:
            self._scroll_to_item(chosen_sid, ean)
        if auto_insert:
            self._focus_scan_input()
        else:
            self._focus_qty_spin()

    def selected_choice(self):
        sid = self.supplier_combo.currentData()
        if sid is None or not self.current_ean:
            return None
        for row in self.store.choices(self.current_ean):
            if row["supplier_id"] == sid:
                return row
        return None

    def _sync_add_button_text(self, value: int | None = None):
        qty = self.qty_spin.value() if value is None else int(value)
        self.add_button.setText("Přidat 1 ks" if qty == 1 else f"Přidat {qty} ks")

    def update_selected_info(self):
        row = self.selected_choice()
        if row is None:
            self.supplier_info.setText(" ")
            self.add_button.setEnabled(False)
            self.qty_spin.setEnabled(False)
            return
        self.supplier_info.setText(
            f"{fmt_qty(row['expected'])} / {row['counted']} / {fmt_qty(row['remaining'])}")
        self.add_button.setEnabled(True)
        self.qty_spin.setEnabled(not self.auto_insert_checkbox.isChecked())

    def add_current(self):
        ean = ean_text(self.scan.text()) or self.current_ean
        if not ean:
            self._focus_scan_input()
            return
        if ean != self.current_ean:
            self.current_ean = ean
            self._refresh_supplier_combo(ean)
        row = self.selected_choice()
        if row is None:
            return
        qty = 1 if self.auto_insert_checkbox.isChecked() else self.qty_spin.value()
        self._insert_ean_for_supplier(
            ean,
            row["supplier_id"],
            qty=qty,
            skip_over_warning=self.auto_insert_checkbox.isChecked(),
        )

    def undo(self):
        row = self.store.undo()
        if row is None:
            self.statusBar().showMessage("Není co vrátit.", 2500)
            self._update_stats_and_undo()
            return
        sid, ean = row["supplier_id"], row["ean"]
        self.current_ean = ean
        self.last_supplier_by_ean[ean] = sid
        self.show_ean(ean, ask_if_multiple=False)
        db_row = self.store.stock_row(sid, ean)
        self.stock_model.upsert_or_remove(sid, ean, db_row)
        self._scroll_to_item(sid, ean)
        self._update_stats_and_undo()
        delta = int(row["delta"]) if "delta" in row.keys() and row["delta"] is not None else 1
        self.statusBar().showMessage(f"Vrácena poslední akce: {ean} ({delta:+d} ks)", 3500)
        self._focus_scan_input()

    def redo(self):
        row = self.store.redo()
        if row is None:
            self.statusBar().showMessage("Není co opakovat.", 2500)
            self._update_stats_and_undo()
            return
        sid, ean, delta = row["supplier_id"], row["ean"], int(row["delta"])
        self.current_ean = ean
        self.last_supplier_by_ean[ean] = sid
        self.show_ean(ean, ask_if_multiple=False)
        db_row = self.store.stock_row(sid, ean)
        self.stock_model.upsert_or_remove(sid, ean, db_row)
        self._scroll_to_item(sid, ean)
        self._update_stats_and_undo()
        self.statusBar().showMessage(f"Zopakována akce: {ean} ({delta:+d} ks)", 3500)
        self._focus_scan_input()

    def refresh_history(self):
        self.stock_model.reload(self.store.grouped_stock())
        self._refresh_title_completer()
        self._update_stats_and_undo()

    def choose_backup_dir(self):
        current_dir = get_backup_dir()
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Vybrat složku pro zálohy (např. synchronizovaný Google Disk)",
            str(current_dir),
        )
        if not chosen:
            return
        target = Path(chosen).expanduser().resolve()
        try:
            target.mkdir(parents=True, exist_ok=True)
            test_file = target / ".inventura_write_test"
            test_file.write_text("", encoding="utf-8")
            test_file.unlink(missing_ok=True)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Nelze použít složku",
                f"Do vybrané složky nelze zapisovat:\n{target}\n\n{exc}",
            )
            return
        set_backup_dir(target)
        self.statusBar().showMessage(f"Složka záloh nastavena: {target}", 5000)
        self._focus_scan_input()

    def make_backup(self, silent=False):
        backup_dir = get_backup_dir()
        errors: list[str] = []
        db_path = None
        csv_path = None
        try:
            db_path = self.store.backup_db(backup_dir=backup_dir)
        except Exception as exc:
            errors.append(f"SQLite záloha selhala: {exc}")
        try:
            csv_path = self.store.backup_csv(backup_dir=backup_dir)
        except Exception as exc:
            errors.append(f"CSV záloha selhala: {exc}")

        if not errors:
            self.changes_since_backup = 0
            if not silent:
                QMessageBox.information(
                    self, "Záloha vytvořena",
                    f"SQLite záloha:\n{db_path}\n\nCSV záloha:\n{csv_path}",
                )
            return

        err_text = "\n".join(errors)
        if silent:
            self.statusBar().showMessage(f"Chyba zálohy ({backup_dir}): {' | '.join(errors)}", 10000)
        else:
            QMessageBox.critical(
                self,
                "Chyba zálohy",
                f"Složka: {backup_dir}\n\n{err_text}",
            )

    def _build_summary_frame(self):
        return pd.DataFrame(
            [(r["ean"], r["title"] or "", r["price"], r["quantity"], r["supplier"]) for r in self.store.summary()],
            columns=["EAN", "Název", "Cena", "Počet", "Dodavatel"],
        )

    def _build_supplier_frame(self, supplier_id):
        rows = self.store.supplier_rows(supplier_id)
        return pd.DataFrame(
            [
                (
                    r["ean"],
                    r["title"] or "",
                    r["price"],
                    qty_value(r["expected"]),
                    int(r["counted"]),
                    qty_value(r["difference"]),
                )
                for r in rows
            ],
            columns=["EAN", "Název", "Cena", "Evidováno", "Napočítáno", "Rozdíl"],
        )

    def export_xlsx_single(self):
        suppliers = self.store.suppliers()
        if not suppliers:
            QMessageBox.information(self, "Export", "Nejsou nastaveni žádní dodavatelé.")
            return
        prefix = slugify_filename(self.store.title())
        ts = stamp()
        path, _ = QFileDialog.getSaveFileName(
            self, "Uložit inventuru", f"{prefix}_{ts}.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            summary = self._build_summary_frame()
            used_sheets = {"souhrn"}
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                self._write_xlsx_sheet(writer, "Souhrn", summary)
                for supplier in suppliers:
                    frame = self._build_supplier_frame(supplier["id"])
                    sheet_name = self.safe_sheet(supplier["name"], used_sheets)
                    self._write_xlsx_sheet(writer, sheet_name, frame)
            self.statusBar().showMessage(f"Exportováno: {path}", 5000)
        except Exception as exc:
            QMessageBox.critical(self, "Chyba exportu", str(exc))

    def export_xlsx_folder(self):
        suppliers = self.store.suppliers()
        if not suppliers:
            QMessageBox.information(self, "Export", "Nejsou nastaveni žádní dodavatelé.")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Vybrat složku pro export", str(APP_DIR))
        if not out_dir:
            return
        target_dir = Path(out_dir)
        prefix = slugify_filename(self.store.title())
        ts = stamp()
        try:
            summary = self._build_summary_frame()
            created_files = []
            summary_path = target_dir / f"{prefix}_Souhrn_{ts}.xlsx"
            with pd.ExcelWriter(summary_path, engine="openpyxl") as writer:
                self._write_xlsx_sheet(writer, "Souhrn", summary)
            created_files.append(summary_path)

            used_names: dict[str, int] = {}
            for supplier in suppliers:
                frame = self._build_supplier_frame(supplier["id"])
                base_name = self.safe_filename(supplier["name"])
                key = base_name.lower()
                count = used_names.get(key, 0) + 1
                used_names[key] = count
                file_name = base_name if count == 1 else f"{base_name}_{count}"
                sup_path = target_dir / f"{file_name}_{ts}.xlsx"
                with pd.ExcelWriter(sup_path, engine="openpyxl") as writer:
                    self._write_xlsx_sheet(writer, self.safe_sheet(supplier["name"]), frame)
                created_files.append(sup_path)

            self.statusBar().showMessage(
                f"Exportováno {len(created_files)} souborů do: {target_dir}", 5000
            )
        except Exception as exc:
            QMessageBox.critical(self, "Chyba exportu", str(exc))

    @staticmethod
    def safe_sheet(name, used_names=None):
        cleaned = re.sub(r"[\[\]:*?/\\]", "_", str(name or "")).strip("'") or "Dodavatel"
        base = cleaned[:31]
        if used_names is None:
            return base
        candidate = base
        counter = 2
        while candidate.lower() in used_names:
            suffix = f"_{counter}"
            candidate = f"{base[:31 - len(suffix)]}{suffix}"
            counter += 1
        used_names.add(candidate.lower())
        return candidate

    @staticmethod
    def safe_filename(name):
        cleaned = re.sub(r'[\\/:*?"<>|]+', "_", str(name or "")).strip(" .")
        return cleaned or "Dodavatel"

    def _write_xlsx_sheet(self, writer, sheet_name, frame):
        frame.to_excel(writer, sheet_name=sheet_name, index=False)
        ws = writer.book[sheet_name]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for column_cells in ws.columns:
            width = min(max(max(len(str(c.value or "")) for c in column_cells) + 2, 12), 42)
            ws.column_dimensions[column_cells[0].column_letter].width = width

    def closeEvent(self, event):
        if self.store is not None:
            try:
                self.make_backup(silent=True)
            finally:
                self.store.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("BookstoreInventory")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
