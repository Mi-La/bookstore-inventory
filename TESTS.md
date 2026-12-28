# Inventory Tests

Run the tests from the directory containing `test_inventory.py`:

```bash
python3 -m pytest -v test_inventory.py
```

The tests use temporary databases and do not modify your inventory data.

Coverage:
- Supplier import and updates
- Preservation of counted quantities
- Duplicate EAN handling
- Scanning and manual quantity changes
- Undo and redo
- Inventory reset
- Product name and price updates
- Database copy and CSV backup

Removing a supplier with existing scan records is a known limitation and is expected to fail (`XFAIL`).
