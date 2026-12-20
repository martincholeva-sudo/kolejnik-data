# Kolejník – jízdní řády PID

Každé čtyři hodiny GitHub Actions kontrolují [oficiální GTFS PID](https://data.pid.cz/PID_GTFS.zip).
Úloha běží na standardním prostředí ubuntu-latest. GitHub může spuštění opozdit.
Pěší propojení používá SciPy a [data OpenStreetMap](https://www.openstreetmap.org/copyright).

## Zveřejnění

Web a aplikace používají stejný [jízdní řád](https://kolejnik.cz/spojeni/data-v2/manifest.json).
Aktualizátor připraví celou revizi a zkontroluje její platnost, denní soubory a pěší propojení.
Zapisuje pouze do `spojeni/data-v2` ve větvi `main` cílového projektu. Změny aplikace zůstanou zachované.
Když během přípravy přibude jiná změna, načte novou verzi a pokus zopakuje. Při chybě vstupu zůstává poslední ověřená revize.
Po kontrole souborů na webu a v hlavní větvi uloží doklad do `status/data-v2.json`.

Přístup k cílovému projektu používá samostatný klíč v tajné proměnné `KOLEJNIK_PUBLISH_KEY`.
Úloha s klíčem běží pouze z hlavní větve. Klíč nepatří do souborů, protokolů ani mezipaměti.
Ruční spuštění je dostupné v [GitHub Actions](../../actions/workflows/pid-data.yml).

## Místní kontrola

Použij Python 3.13 a nastav `PYTHONPATH` na `scripts:tests`. Ve Windows odděl adresáře středníkem.

```sh
python -m unittest discover -s tests -p 'test_*.py'
```
