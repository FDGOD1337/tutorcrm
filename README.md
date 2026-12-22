# TutorCRM

**[Скачать TutorCRM.exe для Windows x64](https://github.com/FDGOD1337/tutorcrm/releases/latest/download/TutorCRM.exe)** · [Релиз и SHA-256](https://github.com/FDGOD1337/tutorcrm/releases/latest)

Запустите файл двойным кликом. Устанавливать Python не нужно. При первом запуске откроется деморежим. В окне TutorCRM можно выбрать рабочую базу. Данные хранятся в %LOCALAPPDATA%\TutorCRM отдельно от EXE. Чтобы остановить сервер, закройте окно запуска.

<details>
<summary>Сборка из исходников и проверка версии</summary>

В виртуальном окружении Windows с Python 3.12 выполните команды из корня проекта.

```powershell
python -m pip install "pyinstaller>=6.16,<7" -r requirements-dev.txt
python -m unittest -v
python windows_version.py
python -m PyInstaller --clean --noconfirm --onefile --windowed --noupx --icon assets/app.ico --add-data "assets/app.ico:assets" --version-file build/version.txt --name TutorCRM --collect-submodules uvicorn --add-data "tutorcrm/static:tutorcrm/static" desktop.py
Start-Process -Wait -PassThru .\dist\TutorCRM.exe -ArgumentList '--self-test'
```

Собранный файл находится в папке dist. Успешная самопроверка возвращает код 0. При изменении VERSION в main [GitHub Actions](.github/workflows/windows.yml) собирает и проверяет EXE перед публикацией. Для сверки с SHA256SUMS.txt выполните в папке загрузки `Get-FileHash .\TutorCRM.exe -Algorithm SHA256`.

Начиная с версии 1.1.0 можно проверить, что загруженный EXE собран в этом репозитории. Выполните в папке загрузки команду [GitHub CLI](https://cli.github.com/).

```powershell
gh attestation verify .\TutorCRM.exe --repo FDGOD1337/tutorcrm --signer-workflow FDGOD1337/tutorcrm/.github/workflows/windows.yml
```

Имя автора и номер версии видны в свойствах файла. У сборки нет сертификата Windows Authenticode.

</details>

[![Tests](https://github.com/FDGOD1337/tutorcrm/actions/workflows/tests.yml/badge.svg)](https://github.com/FDGOD1337/tutorcrm/actions/workflows/tests.yml)

Локальное веб-приложение для одного репетитора. Показывает расписание на неделю, предупреждает о пересечениях занятий и считает остаток по каждому проведённому уроку.

**Python 3.11+ · FastAPI · SQLite · JavaScript** · [Правила учёта](tutorcrm/storage.py) · [HTTP API](tutorcrm/api.py) · [Тесты](tests/test_api.py)

![Расписание репетитора с оплатами за день](docs/schedule.png)

[Мобильный вид](docs/phone.png) · [Скачать ZIP](https://github.com/FDGOD1337/tutorcrm/archive/refs/heads/main.zip) · [Запуск из исходников на Windows](#запуск-из-исходников-на-windows)

## Пример работы

За занятие по информатике назначено 1 500 ₽. Уже внесено 500 ₽. Репетитор видит 1 000 ₽ в разделе «К оплате». При следующем платеже на 600 ₽ остаток уменьшится до 400 ₽. После полной оплаты занятие исчезнет из списка долгов и останется в расписании.

| Действие | Что произойдёт |
| --- | --- |
| Назначить урок на 12:30 при занятом интервале 12:00–13:30 | Программа покажет конфликт. Форма сохранит введённые значения |
| Начать следующий урок в 13:30 | Занятие добавится |
| Отменить запланированный урок | Время освободится. Долг не появится |
| Открыть две вкладки и провести платежи сверх остатка | После первой записи сервер пересчитает допустимую сумму и отклонит переплату |

## Запуск из исходников на Windows

Скачайте [архив с исходниками](https://github.com/FDGOD1337/tutorcrm/archive/refs/heads/main.zip), распакуйте и откройте PowerShell в папке с requirements.txt.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m tutorcrm --demo
```

## Linux и macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m tutorcrm --demo
```

Откройте [127.0.0.1:8000](http://127.0.0.1:8000). В демоверсии уже есть четыре вымышленных ученика и восемь занятий. Даты задаются при первом запуске. Остановите сервер сочетанием Ctrl+C.

При запуске из исходников без флага `--demo` откроется рабочая база `tutor.sqlite3`. Примеры хранятся в `demo.sqlite3`. Обе базы создаются в текущем каталоге, поэтому запускайте приложение из одной и той же папки. Для резервной копии остановите приложение и скопируйте нужный файл базы.

## Как устроено приложение

- Веб-интерфейс обслуживается тем же локальным сервером, что и API. Отдельный сборщик JavaScript не требуется.
- Время начала хранится в минутах от полуночи. Два интервала пересекаются, если начало каждого строго меньше конца другого. Смежные занятия допустимы.
- SQLite открывает транзакцию `BEGIN IMMEDIATE` до проверки свободного времени и остатка долга. Два одновременных запроса не смогут принять решение на основании одной прежней суммы.
- Цена в целых рублях фиксируется в занятии. Каждый платёж хранится отдельной записью. Сводка дня учитывает платежи по дате урока, даже если деньги поступили позже.

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | /api/state | Ученики и расписание с суммами |
| POST | /api/students | Добавить ученика |
| POST | /api/lessons | Запланировать урок |
| PATCH | /api/lessons/{id} | Завершить или отменить урок |
| POST | /api/lessons/{id}/payments | Записать полную или частичную оплату |

[Схема OpenAPI](http://127.0.0.1:8000/openapi.json) доступна после запуска.

## Проверка

В активированном виртуальном окружении выполните команды.

```bash
python -m pip install -r requirements-dev.txt
python -m unittest -v
```

Для проверки интерфейса в Chromium отдельно выполните следующие команды.

```bash
python -m pip install playwright
python -m playwright install chromium
python -m tests.browser_smoke
```

Проверка запускает временный сервер и создаёт снимки интерфейса в screenshots. Тесты работают с временными базами.

## Ограничения

Проект для портфолио на вымышленных данных. Рассчитан на личный компьютер и одного пользователя. Входа по паролю нет. Не открывайте сервер в интернет. Платежи записываются вручную, банковских операций нет. Статусы завершённых и отменённых уроков окончательные, отмена платежей через интерфейс пока не поддерживается. Для переноса запланированного занятия отмените его и создайте новое.
