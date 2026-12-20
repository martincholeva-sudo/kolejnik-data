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

## Statistika tramvají

Samostatná úloha načítá z veřejného rozhraní Kolejníku hodinové souhrny.
Uchovává posuvné okno 28 dnů v `status/provoz.json`. Každé dvě hodiny spojí novější podklady s archivem.
Sleduje počty měření, součet kladných zpoždění, počet zpoždění od 90 sekund,
klasifikované intervaly a nejvýše 12 výrazně opožděných směrových úseků za hodinu.
Starší veřejné souhrny mohou zůstat v historii revizí. Bez poloh, evidenčních čísel, pořadí a uživatelských dat.
Neúplné hodiny se nedopočítávají. Pro tutéž hodinu vítězí větší počet minutových vzorků, při shodě poslední měření.
Výpadek zdroje ani chybná data nepřepíšou předchozí souhrn.

Zdroj [PID a Golemio, ROPID](https://pid.cz/o-systemu/opendata/), zpracováno pro Kolejník, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
