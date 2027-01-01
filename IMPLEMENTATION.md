# Воспроизведение Coop 17 из чистого клона

## Подготовка

Windows x64, PowerShell 7, Python 3.12 x64 с pip. Проверено на 3.12.16 и Zig 0.14.1. Установить Steam MudRunner 9640861. Нужны MudRunner.exe с SHA-256 D030802772C9148A2E986ABD99DE94EDA47B8BA92B94EE44CEE8503CFEFBD926, steam_api64.dll, Media.zip, MeshCache.zip и архивы _dlc_*.zip из той же установки. Из корня репозитория в PowerShell выполнить

~~~powershell
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r requirements.txt
$env:MUDRUNNER_DIR = 'C:\Program Files (x86)\Steam\steamapps\common\MudRunner'
./ci.ps1
~~~

Сценарий копирует входы во временный каталог, вызывает MudRunnerAddon/Build.py с путём к zig.exe и --check, удаляет временные файлы. Выход dist/MudRunner-Coop-17-Portable.zip. Сравнивать содержимое, время упаковки влияет на SHA-256 архива.

## Порядок реализации

1. BuildOriginal.py загружает генераторы. FullModels.py сопоставляет классы и детали с мешами, BuildEngineAudio.py собирает профили двигателей, NativeGearRanges.py читает RangeBindings.json. compile_runtime компилирует эталонный модуль из SteamFleet.c. Его хеш определяет имя модуля для промежуточного образа.
2. Build.py строит образ в памяти. Сначала FullModels.build и BuildHeadlights.enable_projectors, затем BuildSteamCoop.build в режиме addon. Разместить указатели через process_slots от RVA .fmdata. Передать fleet_consent_ptr в BuildConsent.build_image. Закончить BuildFleetPatch.build с fuel=True, пересчитать checksum и вызвать verify.
3. SteamTruckEffects.py кодирует двигатель в бит 0, фары в бит 1 через (flags >> 1) & 2, стоянку в бит 2. При приёме связать проектор с корнем модели и обновлять звук по профилю и нагрузке. Проверки в test_steam_effects.py используют эмуляцию x64.
4. SteamFleet.c использует Steam Matchmaking Get/SetLobbyMemberData, версию 0x464D000E и Base64. Отдельный сокет не нужен. Проверять отправителя, состав комнаты, версию, канал и ревизию. В FleetTick сопоставить свободную машину с локальной копией, запросить управление через FleetSelectRemote, дождаться выдачи, при смене машины вернуть позу, топливо, повреждения и состав сцепки. Не сохранять временную копию как личную технику. CoopParking.h и CoopRebind.h обслуживают стоянку и повторное связывание.
5. SteamParkedWinch.py связывает выбор точки с физической целью. Автоответы для троса и брёвен раздельны. FuelMenu.h и FuelLogic.h расширяют «Функции». Ограничивать объём остатком источника и свободным местом получателя. Build.py сверяет вызовы на 0x7B6A84, 0x6CEC2C, 0x6CECE7 и 0x6E58C9. CoopControls.h обрабатывает клавиатуру и XInput для R, 1, 1+, A, N.
6. Генератор записывает различия кода и новые секции в Layout.h без исходной таблицы исключений. Loader.c и Panel.h собираются в dinput8.dll. Check.exe сверяет загрузку с оригиналом. Распаковать ZIP рядом с игрой, предварительно сохранить одноимённые файлы. F5 открывает настройки. Проверить отключение всех функций после перезапуска с чистым партнёром. Для удаления закрыть игру, убрать файлы архива и вернуть прежние.

## Сборка без установленной игры

После установки зависимостей запустите в PowerShell 7 команду ./ci.ps1 -Portable. В репозитории есть generated/Layout.h с таблицами изменений и generated/CoopKeys.generated.h с описаниями управления и типами прицепов. Генератор записывает их при полной проверке. Portable.py сверяет manifest.json, запускает CheckGearData, CheckFleetData и CheckHandoff, компилирует DLL из C, проверяет архитектуру, импорты, экспорт DirectInput8Create и содержимое ZIP. Тесты с оригинальным EXE выполняются только при полной сборке.

После изменения генераторов или конфигурации пересоберите таблицы полной командой ./ci.ps1 и добавьте обновлённый generated в тот же коммит. Не добавляйте файлы игры. Контрольная сумма в dist/SHA256SUMS относится к конкретному выпуску. Идентификаторы сборки DLL могут отличаться.

## GitHub Actions

Workflow .github/workflows/build.yml запускает сборку на Windows при изменениях кода в main, при теге v* или вручную. После успешной сборки отдельное задание на Ubuntu проверяет SHA-256 и публикует ZIP вместе с SHA256SUMS. Номер из VERSION задаёт тег, например v17. При уже существующем релизе повторная сборка main его не заменяет. Для нового выпуска обновите номер, ссылки, текст RELEASE.md и документацию. Проверки CI не запускают Steam.
