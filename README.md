# Inventura

Jednoduchá offline desktopová aplikace pro inventuru podle EAN.

## Požadavky
- Python 3.10+
- PySide6
- pandas
- openpyxl
- odfpy (jen pro import ODS)

## Spuštění na Ubuntu / Xubuntu

```bash
cd inventura_app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Použití
1. V menu Dodavatelé přidejte každého dodavatele a jeho CSV/XLSX/ODS soubor.
2. Vyberte list a sloupce EAN a evidované množství. EAN se načítá jako text, aby se neztratily úvodní nuly.
3. V hlavním okně klikněte do pole EAN a skenujte. Čtečka musí po kódu poslat Enter.
4. Aplikace předvybere dodavatele s největším dosud nenapočítaným rozdílem (evidence minus inventura). Dodavatele lze kdykoliv změnit.
5. Pokud počet naskenovaných kusů u dodavatele dosáhne nebo překročí evidenci, aplikace zobrazí potvrzení. Po potvrzení lze pokračovat i nad evidovaný počet.
6. Ctrl+Z vrátí poslední sken.
7. Export vytvoří XLSX se souhrnným listem a samostatným listem pro každého dodavatele. V dodavatelských listech jsou původní evidence, napočítané množství a rozdíl.

## Zálohování
Databáze je průběžně ukládána do:
`~/.local/share/inventura/inventura.db`

CSV záloha celé inventury se automaticky vytvoří po každých 20 přijatých skenech a při ukončení aplikace:
`~/.local/share/inventura/backups/`

Zálohy obsahují EAN, dodavatele, evidované množství, napočítané množství a rozdíl.

## Poznámky
- Opakující se EAN ve vstupním souboru se sečtou.
- Skenování stejného EAN u různých dodavatelů tvoří samostatné záznamy.
- Při úpravě/obnovení vstupního souboru se zachovají již napočítané kusy.
- Aplikace pracuje lokálně, bez připojení k internetu.
