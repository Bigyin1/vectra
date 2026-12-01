# Разработка

## Окружение и проверки

Python 3.10+ и uv. Минимальная версия закреплена в `.python-version`, зависимости —
в `uv.lock`. Ruff, mypy и CI проверяют Python 3.10. Для выбора интерпретатора используйте `UV_PYTHON=3.15 make check`.
Edify 0.3 используется на Python 3.10, Edify 1.x — на более новых версиях.

| Команда | Назначение |
|---|---|
| `make install` | Установить окружение из lockfile |
| `make check` | Ruff, форматирование и строгий mypy |
| `make unit` | Обычные тесты без conan_remote/performance, включая локальный Conan |
| `make integration` | Обычные тесты через временный Conan server, без performance |
| `make performance` | Отдельные замеры SDK и проверки числа операций Conan |
| `make build` | Собрать wheel и sdist |

Тесты используют отдельные Conan home и собственные серверы со случайными портами
и учётными данными. Пользовательские cache, remotes и credentials не меняются.
Переиспользуемые хелперы поставляются в `vectra.testing` (extra `[testing]`);
SDK предполагает готовую конфигурацию Conan. Docker не требуется.
CI проверяет обе группы тестов с общим порогом покрытия 95%.

## Навигация по коду

| Модуль | Ответственность |
|---|---|
| `tools/cli.py` | Подключаемые группы Typer deps/workspace без отдельной точки входа; необязательная зависимость `[cli]` |
| `api/catalog.py`, `records.py`, `query.py` | Публикация/поиск, координаты и записи, фильтры |
| `api/recipes.py` | Базовые Conan-рецепты RTL и результатов стадий |
| `_internal/dependency_graph.py`, `workspace.py` | Разрешённые зависимости, рабочий LocalRecord и Git-копии |
| `_internal/package.py` | LocalPackage, StoredPackage и PackageGraph: операции и повторное использование рецептов/установок |
| `_internal/recipe.py` | Подготовка данных публикации и чтение рецептов из кэша |
| `_internal/graph.py`, `client.py` | Нативный граф и команды Conan API |
| `_internal/references.py` | Кодирование координат |

Conan закреплён на 2.34.x: доступ к его внутренним объектам держать в `_internal`.
`record.json` содержит payload, координаты без собственной RREV и описание файлов.
Рецепт Conan объявляет прямые требования, SCM-координаты сохраняются в `conandata.yml`.
Conan читает рабочий `conanfile.py` напрямую либо получает ссылки через `--requires`.
При публикации метаданные записываются в экспорт Conan, а исходные пути к файлам
передаются хуку `package()`. Для установки и публикации рабочих рецептов Conan
берёт `conan.lock` из проекта. Временный lockfile нужен для установки из графа,
у которого нет рабочего проекта. Служебные файлы `export-pkg` идут в отдельную
временную директорию.

## Правила изменений

- Сохранять короткий публичный API; доменную семантику RTL/BE/DFT оставлять flow.
- LocalRecord хранит данные публикации и пути к выходам короткой CLI-команды.
  Resolve фиксирует зависимости/revisions, не копирует и не замораживает локальные metadata/files.
  Payload сериализовать при публикации. Хук Conan копирует готовые файлы в пакет.
- Чтение метаданных отделять от получения файлов и SCM. Повторно использовать рецепты
  внутри операции и пакетное получение Graph; избегать отдельных install на каждый узел.
- Для изменений Conan-интеграции проверять настоящий сервер, файлы, Git-исходники,
  lockfile, разные revisions, повтор после сбоя и число команд.
- Перед завершением выполнить нужные проверки и отдельно перечитать изменения на ясность.

Ruff ограничивает сложность: 6, аргументы: 5 (позиционные: 4), локальные переменные: 10,
ветви: 8, операторы: 40, вложенность: 3. Конфигурация — в `pyproject.toml`;
не отключать лимиты ради усложнённой функции. Mypy работает в strict-режиме.

Смежный проект `../hwcatalog_conan_exp` использует SDK в flow RTL/BE/DFT.
При изменении публичного контракта обновлять его вызовы и примеры одновременно.

Workspace делегирует регистрацию и SCM checkout Conan. Каждый проект содержит свой
`conanfile.py`. При публикации Vectra передаёт Conan этот файл и данные пакета.
Состояние workspace хранит Conan.
Ref содержит только координаты; Catalog и Graph получают контекст операций явно.
Имя содержит два сегмента `namespace.component` или четыре с `team.type`.
Зависимости задаются через `Ref` с конкретными версиями. При публикации рецепт
сохраняет эти объявления. Выбранные RREV доступны в Graph и проектном lockfile.
Граф пакетов и порядок от листьев к корню даёт Conan. При обходе подграфа Vectra
фильтрует этот порядок по достижимым узлам. При генерации source list NetworkX ищет
циклы в графе RTL-модулей и обходит импорты в порядке объявлений. Прямые зависимости
доступны через Graph. Поисковый шаблон строит SearchQuery.
Graph/Ref не принимают workspace: Conan обнаруживает его из cwd.
Editable-узлы определяются по нативному статусу; source/файлы читаются из нативного
рецепта и layout. Локальные artifacts могут отсутствовать; проверка полноты скачанных
пакетов сохраняется. Record.is_editable показывает происхождение записи.

Рецепт требует соседний `conan.lock`. При явном обновлении lockfile Conan
сохраняет выбор точных версий и ревизий. Готовая CLI-группа для workspace находится в `tools/cli.py`.

## Производительность SDK

`make performance` запускает только `tests/performance/` и пишет отчёт
`.benchmarks/results.json`. В обычный `pytest`, `make unit` и `make integration`
эта группа не входит. CI запускает её отдельным job на PR/push и сохраняет отчёт
в artifact `api-performance`. Coverage и параллельные процессы для замеров не включаются.

Измеряются разрешение цепочки, широкого дерева и графа с общими зависимостями
(8/32 опубликованных узла, плюс локальный корень), разрешение с lockfile,
получение всех и выбранных файлов/исходников, поиск ссылок и метаданных
в отдельных реестрах на 10/100 пакетов, первые и повторные обходы снимка.
Файлы небольшие: это замер накладных расходов API, а не пропускной способности сети.

Состояния кэша в отчёте:

- `cold`: новый Conan home для каждого повтора. При замере получения Graph уже
  разрешён: рецепты доступны, бинарные пакеты и исходники ещё не получены.
- `disk`: предварительно заполненный Conan cache, но новый Graph для каждого повтора.
- `object` / `same-graph`: повтор на том же объекте с уже полученными данными.
- `new-graph`: первое обращение к структуре уже разрешённого снимка.

Подготовка сервера, публикация fixtures, настройка клиентов и прогрев выполняются
вне измеряемого участка. Операции Conan измеряются три раза, по одному вызову;
повторные быстрые операции со снимком используют калибровку pytest-benchmark.
Отчёт содержит все отсчёты, характеристики машины/Python, версии Conan/Vectra
и параметры сценариев. Сравнивать результаты следует на одинаковом окружении;
локальный Conan server не моделирует задержки удалённой сети, Nexus или Artifactory.

Время пока информационное, без порогов в секундах. Отдельные, не измеряемые тесты
проверяют число install/graph info, отсутствие повторного чтения рецептов внутри
операции, повторных скачиваний бинарников и клонирования лишних исходников,
отсутствие I/O при чтении снимка и сохранение revisions из lockfile.
Ошибки этих проверок приводят к падению job.

Для сравнения на одной машине можно сохранить базовый запуск, затем повторить после изменений:

```sh
uv run --frozen pytest tests/performance -m performance --benchmark-save=before
uv run --frozen pytest tests/performance -m performance --benchmark-compare
```

Не использовать `--benchmark-only`, если нужны и проверки числа операций:
они намеренно не используют fixture `benchmark`. Для быстрой проверки корректности
всей группы без повторных измерений подходит `--benchmark-disable`.

## Хелперы для тестирования зависимых flow

Установите `vectra[testing]`. Контекст `environment(root)` запускает локальный
Conan server и возвращает `Sandbox`. У окружения есть рабочее дерево проектов
и один общий Conan-клиент `sandbox.catalog`. `sandbox.new_catalog()` создаёт
клиент с отдельным кэшем на том же сервере. После выхода из контекста сервер
останавливается, а файлы и лог остаются в заданной директории.

### Готовые каталоги проектов

Передайте исходное дерево и перечислите директории, для которых нужны отдельные
Git-репозитории с bare origin. Хелпер копирует исходники и рецепты. Тест сам
выбирает, какие рецепты и в каком порядке публиковать.

```python
from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from vectra.testing import Sandbox, environment


@pytest.fixture
def sandbox(tmp_path):
    fixtures = Path(__file__).parent / "test_projects"
    with environment(tmp_path, projects=fixtures, repositories=("cpu", "stdlib")) as env:
        yield env


def test_cpu(sandbox: Sandbox):
    catalog = sandbox.catalog
    for component in ("stdlib", "cpu"):
        path = sandbox.projects / component / "conanfile.py"
        published = locked_recipe(catalog, path, commit=True).publish(catalog)
    assert sandbox.new_catalog().get_with_sources(published.ref).source is not None
```

Локальный helper `locked_recipe` запускает `conan lock create` для каталога
рецепта и при `commit=True` добавляет lockfile в Git-коммит фикстуры.

Можно также передать дерево позже через `sandbox.load_projects()`.
Для editable-сценариев создайте `sandbox.workspace(directory=sandbox.projects)`
и добавьте нужную рабочую копию через `workspace.add(checkout)`.
Запускайте команды из этой директории или её потомка, чтобы Conan нашёл
`conanws.yml`.

### Пакеты, заданные в тесте

```python
from vectra.testing import environment


def test_chain(tmp_path):
    with environment(tmp_path) as sandbox:
        util = sandbox.publish(sandbox.package(sandbox.ref("util"), files={"util.txt": "data"}))
        cpu = sandbox.publish(
            sandbox.package(sandbox.ref("cpu"), sources={"cpu.sv": "module cpu; endmodule\n"}),
            dependencies=(util.ref,),
        )
        assert sandbox.new_catalog().get_with_sources(cpu.ref).source is not None
```

`sandbox.package()` принимает готовый checkout через `source` или создаёт
его из `sources`. Через `files` можно задать файлы бинарного пакета.
`FixtureFile(content, mode=0o755)` задаёт исполняемый файл. `git_commit(checkout, push=True)`
публикует изменения в локальный bare origin.

При необходимости сервер можно поднять отдельно через `local_server(root)`.
`server.configure(home)` готовит Conan home с авторизацией и разрешает локальные
Git URL. `configured_home(home)` готовит отдельный кэш без публичных remotes.
`server.stop()` и `server.restart()` помогают проверить отказ и восстановление
сервера с той же базой пакетов. Ошибки запуска можно исследовать в
`server.log_path`.
