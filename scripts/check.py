#!/usr/bin/env python3
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


def run(command: list[str], timeout: int = 90) -> bytes:
    print("$ " + " ".join(command), flush=True)
    result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(result.stdout.decode(errors="replace") + result.stderr.decode(errors="replace"))
    return result.stdout


def request(url: str, path: str, method: str = "GET", status: int = 200, count: int | None = None) -> None:
    command = urllib.request.Request(url + path, method=method)
    try:
        response = urllib.request.urlopen(command, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        body = response.read().decode()
        print(f"{method} {path}: HTTP {response.status}, {body}", flush=True)
        if response.status != status:
            raise RuntimeError(f"Ожидался HTTP {status}")
        if count is not None and json.loads(body).get("count") != count:
            raise RuntimeError(f"Ожидался счётчик {count}")


def ready(url: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url + "/readyz", timeout=3) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(1)
    raise TimeoutError("Приложение не стало готово за 60 секунд")


def interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt(f"Получен сигнал {signum}")


def main() -> int:
    logging.basicConfig(format="%(message)s")
    log = logging.getLogger("check")
    os.chdir(Path(__file__).resolve().parent.parent)
    project = sys.argv[1] if len(sys.argv) == 2 else "counter-check-" + uuid.uuid4().hex
    if not re.fullmatch(r"counter-check-[a-z0-9-]+", project):
        print("Недопустимое имя тестового проекта", file=sys.stderr)
        return 1
    runner = project + "-runner" if len(sys.argv) == 2 else ""
    archive = project + "-archive"
    network = project + "_default"
    folder = Path("/backups") if runner else Path("backups")
    folder.mkdir(exist_ok=True)
    backup = folder / (project + ".tar")
    os.environ["HOSTPORT"] = "0"
    os.environ["GREETING"] = "Docker check"
    compose = ["docker", "compose", "--env-file", ".env.example", "-p", project, "-f", "compose.yaml"]
    signal.signal(signal.SIGTERM, interrupt)
    stage = "пустой тестовый проект"
    code = 0
    attached = False
    owned = False
    print(f"Проект: {project}", flush=True)
    try:
        for kind in ("container", "volume", "network"):
            flags = "-aq" if kind == "container" else "-q"
            found = run(["docker", kind, "ls", flags, "--filter", "label=com.docker.compose.project=" + project])
            if found.strip():
                raise RuntimeError("Имя проекта уже занято, существующие ресурсы оставлены")
        owned = True
        stage = "сборка и запуск"
        run(compose + ["build"], timeout=300)
        run(compose + ["up", "-d", "--wait", "--wait-timeout", "60"], timeout=180)
        if runner:
            run(["docker", "network", "connect", network, runner])
            attached = True
            url = "http://app:8000"
        else:
            port = run(compose + ["port", "app", "8000"]).decode().strip()
            url = "http://" + port
        ready(url)

        stage = "ограничения приложения"
        app = run(compose + ["ps", "-q", "app"]).decode().strip()
        state = json.loads(run(["docker", "inspect", app]))[0]
        uid = run(compose + ["exec", "-T", "app", "id", "-u"]).decode().strip()
        limits = state["HostConfig"]
        if uid == "0" or not limits["ReadonlyRootfs"]:
            raise RuntimeError("Нужны обычный пользователь и корневая ФС только для чтения")
        if not 0 < limits["Memory"] <= 256 * 1024 * 1024 or not 0 < limits["NanoCpus"] <= 1000000000:
            raise RuntimeError("Неверные ограничения памяти или CPU")
        print(f"UID={uid}, read-only={limits['ReadonlyRootfs']}, RAM={limits['Memory']}, NanoCPUs={limits['NanoCpus']}")

        stage = "счётчик от 0 до 3"
        request(url, "/", count=0)
        total = 3
        for count in range(1, total + 1):
            request(url, "/increment", "POST", count=count)
        request(url, "/", count=total)

        stage = "пересоздание приложения"
        redis = run(compose + ["ps", "-q", "redis"]).decode().strip()
        run(compose + ["up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "60", "app"])
        current = run(compose + ["ps", "-q", "app"]).decode().strip()
        if current == app or run(compose + ["ps", "-q", "redis"]).decode().strip() != redis:
            raise RuntimeError("Должен пересоздаться только контейнер приложения")
        if not runner:
            url = "http://" + run(compose + ["port", "app", "8000"]).decode().strip()
        ready(url)
        request(url, "/", count=total)
        started = json.loads(run(["docker", "inspect", current]))[0]["State"]["StartedAt"]

        stage = "отключение Redis"
        run(compose + ["stop", "--timeout", "10", "redis"])
        request(url, "/healthz")
        request(url, "/readyz", status=503)
        request(url, "/increment", "POST", status=503)
        request(url, "/", status=503)

        stage = "возвращение Redis"
        run(compose + ["start", "--wait", "--wait-timeout", "60", "redis"])
        ready(url)
        if run(compose + ["ps", "-q", "app"]).decode().strip() != current:
            raise RuntimeError("Контейнер приложения изменился")
        if json.loads(run(["docker", "inspect", current]))[0]["State"]["StartedAt"] != started:
            raise RuntimeError("Приложение перезапустилось")
        request(url, "/", count=total)
        request(url, "/increment", "POST", count=total + 1)

        stage = "резервная копия"
        # Остановленные сервисы не меняют файлы во время копирования.
        run(compose + ["stop", "--timeout", "15", "app"])
        run(compose + ["stop", "--timeout", "15", "redis"])
        state = json.loads(run(["docker", "inspect", redis]))[0]
        if state["State"]["Running"] or state["State"]["ExitCode"] != 0:
            raise RuntimeError("Redis не завершился штатно")
        volume = next(mount["Name"] for mount in state["Mounts"] if mount["Destination"] == "/data")
        command = ["docker", "run", "--rm", "--name", archive, "--network", "none", "--mount"]
        command += [f"type=volume,source={volume},target=/data,readonly"]
        command += ["redis:7.4-alpine", "tar", "cpf", "-", "-C", "/data", "."]
        backup.write_bytes(run(command))
        print(f"Копия: {backup}, {backup.stat().st_size} байт", flush=True)
    except (Exception, KeyboardInterrupt):
        log.exception("Ошибка на этапе «%s»", stage)
        code = 1
    finally:
        if owned:
            try:
                if run(["docker", "ps", "-aq", "--filter", "name=^/" + archive + "$"]).strip():
                    run(["docker", "rm", "-f", archive])
                if attached:
                    run(["docker", "network", "disconnect", network, runner])
                run(compose + ["down", "-v", "--rmi", "local", "--timeout", "10"])
                for kind in ("container", "volume", "network"):
                    flags = "-aq" if kind == "container" else "-q"
                    if run(
                        ["docker", kind, "ls", flags, "--filter", "label=com.docker.compose.project=" + project]
                    ).strip():
                        raise RuntimeError(f"Остались ресурсы: {kind}")
            except Exception:
                log.exception("Ошибка очистки")
                code = 1
    if code == 0:
        print("Все проверки пройдены. Тестовые контейнеры и volumes удалены.", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
