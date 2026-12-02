# Разработка

При публикации Vectra сохраняет результат стадии и его точные входы в Conan.
Conan разрешает пакеты по `conan.lock`, а Vectra использует этот граф для
сборки списков RTL-исходников. Вызовы EDA-инструментов остаются в CLI конкретного
flow. Детали интеграции с Conan 2.35.x находятся в `src/vectra/_internal`.

## Проверки

Для разработки нужны Python 3.10+ и uv. `make install` устанавливает окружение
из `uv.lock`.

| Команда | Что делает |
|---|---|
| `make check` | Запускает Ruff и mypy |
| `make unit` | Запускает тесты без Conan server |
| `make integration` | Проверяет публикацию и получение пакетов через локальный Conan server |
| `make performance` | Измеряет накладные расходы SDK и проверяет число операций Conan |
| `make build` | Собирает wheel и sdist |
| `make modules-schema` | Обновляет JSON Schema для файлов модулей |

Тесты используют отдельные Conan home и временные серверы на локальных портах.
CI проверяет обе группы тестов с общим порогом покрытия 95%.
Замеры выполняются отдельным job и сохраняются в `.benchmarks/results.json`.

## Интеграционный тест своего flow

Установите `vectra[testing]`. Контекст `environment(tmp_path)` запускает локальный
сервер и останавливает его после теста. `sandbox.new_catalog()` создаёт клиента
с отдельным кэшем, чтобы проверить получение опубликованного результата.

```python
from pathlib import Path

from vectra.api.records import Ref
from vectra.testing import environment


def test_published_artifact(tmp_path: Path) -> None:
    with environment(tmp_path) as sandbox:
        ref = Ref("test.cpu.be.result/1.0")
        package = sandbox.package(ref, files={"cpu.gds": b"layout"})
        published = sandbox.publish(package)

        downloaded = sandbox.new_catalog().get(published.ref)
        assert downloaded.files["cpu.gds"].read_bytes() == b"layout"
```

Для теста с рабочими рецептами передайте дерево проектов в `projects`, а в
`repositories` перечислите относительные пути к Git-репозиториям. Готовый маршрут
с несколькими репозиториями проверяется в [tests/test_stub_flow.py](../tests/test_stub_flow.py).
