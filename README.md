# RAM Analyzer

Okienkowa aplikacja do monitorowania pamięci RAM i procesów systemowych. Program odświeża dane automatycznie co 5 sekund, zapisuje historię lokalnie i pozwala wyeksportować listę procesów do CSV.

![Zrzut ekranu RAM Analyzer](docs/screenshot.png)

## Funkcje

- Bieżące użycie RAM, pamięci dostępnej i wolnej oraz SWAP/pagefile.
- Szczegóły pamięci systemowej, w tym commit charge w systemie Windows.
- Lista procesów z użyciem RAM i CPU, liczbą wątków, statusem i użytkownikiem.
- Sortowanie, wyszukiwanie i grupowanie procesów.
- Wykres historii użycia pamięci oraz zapis pomiarów w lokalnej bazie SQLite.
- Eksport listy procesów do pliku CSV.
- Regulowany interwał odświeżania (od 1 do 300 sekund).

## Wymagania

- Windows 10 lub nowszy.
- Python 3.10 lub nowszy.
- Tkinter (zwykle dołączony do instalatora Pythona dla Windows).

## Uruchomienie

Otwórz terminal w katalogu projektu i wykonaj:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py ram_analyzer.py
```

Jeśli PowerShell blokuje aktywację środowiska, możesz pominąć aktywację i uruchomić instalację oraz aplikację bezpośrednio:

```powershell
py -m pip install -r requirements.txt
py ram_analyzer.py
```

## Dane lokalne i prywatność

Przy pierwszym uruchomieniu aplikacja tworzy `ram_history.db` oraz katalog `logs/` obok skryptu. Baza i logi mogą zawierać nazwy procesów, identyfikatory PID, nazwy użytkowników systemu oraz historię użycia pamięci. Zostają na komputerze i nie są wysyłane przez aplikację. Nie dodawaj ich do publicznego repozytorium. Plik `.gitignore` wyklucza je z Gita.

Eksport CSV może zawierać podobne informacje. Przed udostępnieniem pliku sprawdź jego zawartość.

## Struktura

```text
ram_analyzer.py   główny program
requirements.txt  zależności Pythona
logs/             lokalne logi (tworzone podczas pracy)
ram_history.db    lokalna historia (tworzona podczas pracy)
```

## Publikacja na GitHubie

Utwórz puste repozytorium na GitHubie, a następnie w katalogu projektu wykonaj polecenia (wstaw adres swojego repozytorium):

```powershell
git init -b main
git add README.md .gitignore requirements.txt ram_analyzer.py
git commit -m "Initial commit"
git remote add origin https://github.com/TWOJ_LOGIN/TWOJE_REPO.git
git push -u origin main
```

Jeśli Git poprosi o nazwę i e-mail autora, skonfiguruj je poleceniami `git config --global user.name "Twoje imię"` i `git config --global user.email "twoj@email"`.

## Licencja

Projekt nie ma jeszcze wybranej licencji. Przed publikacją wybierz licencję, jeśli chcesz określić warunki używania, modyfikowania i dalszego rozpowszechniania kodu.
