# BookstoreInventory

A simple offline desktop inventory application for bookstores, counting stock by EAN across multiple suppliers.

## Requirements
- Python 3.10+
- PySide6
- pandas
- openpyxl
- odfpy (optional, only for ODS import)

## Running on Linux (Ubuntu / Xubuntu)

```bash
cd inventura_app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main_7.py
```

## Usage
1. Open **Aplikace -> Dodavatele...** and add each supplier along with its CSV, XLSX, XLSM, or ODS file.
2. Select the sheet and columns for EAN and expected quantity (plus optional title and price columns). EAN values are kept as text so leading zeros are preserved.
3. Focus the **EAN** field in the main window and scan. Your scanner must send `Enter` after the code.
4. When multiple suppliers match an EAN, a selection dialog lets you choose which one to increment; otherwise the matching supplier is selected (and you can switch manually or adjust quantity with the spin box).
5. If adding pieces would exceed the expected quantity for that supplier, the app asks for confirmation before continuing.
6. Use `Ctrl+Z` to undo the last change and `Ctrl+Y` to redo.
7. Toggle **editable** below the table to edit item title, price, or counted quantity directly (setting quantity to `0` removes the row).
8. Use **Aplikace -> Exportovat XLSX...** to export either:
   - a single XLSX workbook with a `Souhrn` sheet and one sheet per supplier (preserving user-chosen supplier names as closely as Excel allows, with collision suffixes), or
   - separate XLSX files in a chosen folder (summary plus one file per supplier).

## Inventory Management & Missing Databases
- Manage multiple inventories via **Nova inventura...**, **Prejmenovat inventuru...**, **Ulozit inventuru jako...**, **Otevrit jinou inventuru...**, **Recent files**, and **Smazat aktualni inventuru...**.
- On startup, the app opens the most recently used SQLite database. If that file is missing (for example, deleted while closed), it removes the stale entry from `recent_files.json`, warns you, and opens a fresh default database instead of silently switching to another inventory.

## Backups
The active SQLite database is stored under:
`~/.local/share/inventura/inventura.sqlite3`

Rotating SQLite backups and semicolon-delimited CSV backups are created automatically every 20 counted units, on app exit, and on demand via **Vytvorit CSV zalohu**:
- `~/.local/share/inventura/backups/db/`
- `~/.local/share/inventura/backups/`

## Notes
- Duplicate EANs within a supplier input file are summed.
- Scanning the same EAN for different suppliers keeps separate stock rows.
- Re-saving/refreshing a supplier updates expected quantities, titles, and prices (latest change wins for imported metadata) while preserving already counted quantities.
- Everything runs locally with no internet connection required.
