# Счётчик в Docker

Код в папке `app` взят из задания без изменений. Счётчик хранится в Redis.

`Dockerfile` описывает, как собрать образ с приложением и его зависимостями. Из этого образа запускается контейнер. `compose.yaml` нужен, чтобы одной командой запустить приложение и Redis.

Нужны Docker, Docker Compose и curl. Команды ниже запускаются из папки проекта. На Windows можно использовать Git Bash. В PowerShell вместо `curl` нужно писать `curl.exe`.

## Запуск

Если файла `.env` ещё нет, скопировать `.env.example`:

```sh
cp .env.example .env
```

В `.env` можно поменять `GREETING` (приветствие) и `HOSTPORT` (порт, по умолчанию 8080).

Так можно менять настройки, не переписывая код приложения.

```sh
docker compose -p counter-homework up -d --build --wait --wait-timeout 60
curl --max-time 5 http://127.0.0.1:8080/
curl --max-time 5 -X POST http://127.0.0.1:8080/increment
docker compose -p counter-homework logs
```

GET показывает счётчик, POST увеличивает его на один. Если поменять порт, его нужно поменять и в этих адресах. После изменения `.env` снова выполнить команду запуска.

В Compose два сервиса: `app` и `redis`. Приложение подключается к `redis://redis:6379/0`. Порт Redis наружу не открыт. Данные лежат в volume в `/data`, включена запись AOF. У обоих сервисов есть healthcheck.

Volume хранит данные отдельно от контейнера, поэтому удаление контейнера не сбрасывает счётчик. AOF записывает изменения Redis на диск. Healthcheck периодически проверяет, готов ли сервис к работе.

У приложения UID 10001, файловая система только для чтения, лимиты 256 MiB памяти и 1 CPU.

Это значит, что приложение работает без прав администратора и не может менять файлы внутри своего контейнера. Сам счётчик записывает Redis в отдельном контейнере.

Остановить и удалить контейнеры:

```sh
docker compose -p counter-homework down
```

Счётчик при этом сохраняется. Не добавлять `-v`, если данные ещё нужны: этот флаг удаляет volumes.

## Предыдущие этапы

Эти варианты запускать по очереди, чтобы порт 8080 был свободен.

Один контейнер:

```sh
docker build -t counter-homework:local .
docker run -d --name counter-demo -p 127.0.0.1:8080:8000 -e GREETING="Hello from Docker!" counter-homework:local
```

После запуска проверить счётчик теми же запросами GET и POST. Посмотреть логи и удалить контейнер:

```sh
docker logs counter-demo
docker stop counter-demo
docker rm counter-demo
```

Compose с SQLite для этапа на 6 баллов:

```sh
docker compose -p counter-sqlite -f compose.sqlite.yaml up -d --build --wait --wait-timeout 60
```

Приветствие и порт берутся из `.env`. Запросы те же. Файл счётчика `/data/counter.db` хранится в volume. Для удаления контейнера и повторного запуска без потери данных:

```sh
docker compose -p counter-sqlite -f compose.sqlite.yaml down
docker compose -p counter-sqlite -f compose.sqlite.yaml up -d --wait --wait-timeout 60
```

## Автоматическая проверка

```sh
./scripts/check.sh
```

Скрипт запускает Python в контейнере. Если на компьютере уже есть Python 3.10 или новее, можно запустить `python scripts/check.py`.

Проверка создаёт отдельный проект с пустым хранилищем. Проверяет счётчик, пересоздание приложения и остановку Redis. Затем останавливает оба сервиса, сохраняет копию данных в `backups` и удаляет свой проект вместе с volumes. Другие проекты не трогает.

У запросов и ожиданий есть тайм-ауты. При ошибке скрипт пишет этап и завершается с ненулевым кодом.

Команды и результаты проверок: [REPORT.md](REPORT.md).
