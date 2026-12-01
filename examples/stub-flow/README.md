# Тестовый Vectra flow

`vectra-stub-flow` — отдельно устанавливаемый пакет с CLI для команд RTL, DFT
и backend. Заглушки на Python записывают в артефакты ссылки на входы и имена
файлов. Это позволяет проверять передачу данных между стадиями через Conan.

В `projects/` лежат написанные вручную рецепты Conan и RTL-исходники. CPU и SoC — макроблоки.
У каждого есть свои репозитории RTL, DFT и backend. Сначала проходит маршрут CPU,
затем SoC использует его LIB/LEF в синтезе и LIB/LEF/GDS в физической реализации.
Общая библиотека stdlib — soft IP. Её модули объявлены в `modules.yml`, а потребитель
выбирает нужный модуль при импорте.

У каждого RTL-репозитория `conanfile.py` лежит в корне. В этом примере
`projects/soc/rtl` — корень RTL-репозитория SoC. RTL-рецепты наследуют
`RtlRecipe` и задают версию выпуска. Downstream-стадии
наследуют `PackageRecipe`. Поле `upstream` связывает имена входных стадий с их
пакетами. Входы из `upstream` принадлежат одному выпуску RTL и задают
версию выходного пакета. `requires_packages` перечисляет собственные
зависимости стадии с их версиями. Например, синтез и физическая реализация
SoC используют один пакет общих Tcl-скриптов `demo.backend-scripts/1.0`.

```python
# projects/soc/backend/route/conanfile.py
from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.result"
    stage = StageName.ROUTE
    upstream = {
        StageName.SYNTH: StageName.SYNTH.ref("demo", "soc", version="1.0"),
        StageName.SCAN_TCL: StageName.SCAN_TCL.ref("demo", "soc", version="1.0"),
    }
    requires_packages = ("demo.backend-scripts/1.0",)
```

Conan загружает этот файл при разрешении графа. При публикации Vectra экспортирует
сам рецепт, метаданные выхода и выбранные ссылки на зависимости. Tcl и EDA-тулы
в этом примере заменены заглушками, которые запускает CLI стадии. Файлы
собственных зависимостей отражаются в `stage_dependencies` в отчёте стадии.
Для ручного запуска сначала опубликуйте `projects/backend-scripts/conanfile.py`.
После подготовки его `conan.lock` вызовите `catalog.read_recipe(path).publish(catalog)`.

| CLI | Команда | Путь относительно проекта CPU или SoC | Результат |
|---|---|---|---|
| `vectra-stub-rtl` | `publish` | `rtl/conanfile.py` | RTL-пакет со ссылкой на Git-коммит и метаданными |
| `vectra-stub-dft` | `dft-rtl` | `dft/dft-rtl/conanfile.py` | `dft.sv` |
| `vectra-stub-be` | `synth` | `backend/synth/conanfile.py` | `netlist.v` |
| `vectra-stub-dft` | `scan-tcl` | `dft/scan-tcl/conanfile.py` | `scan.tcl` |
| `vectra-stub-be` | `route` | `backend/route/conanfile.py` | Пакет `<namespace>.<component>.be.result` с GDS, LIB, LEF, `routed.v` и `atpg-sim-input.json` |
| `vectra-stub-dft` | `dft-sim` | `dft/dft-sim/conanfile.py` | `vectors.json` |

Команды объявлены в `rtl/cli.py`, `dft/cli.py` и `be/cli.py`.
`lint` в DFT и BE принимает рецепты стадий своей команды.
В RTL единственная стадия маршрута — `publish`
в `rtl/stage.py`. Она публикует RTL-пакет со ссылкой на коммит, который
используют следующие стадии.

`publish`, `lint` и `simulate` принимают `RtlContext`. Он связывает
`conanfile.py` рабочего проекта с каталогом Conan и предоставляет
метаданные выпуска, списки исходников и testbench, LIB/LEF макроблоков
и операцию публикации.

У каждого рецепта есть свой `conan.lock`. После публикации его входов
запустите в каталоге рецепта `conan lock create . --lockfile="" --lockfile-out=conan.lock --update`
и добавьте файл в Git. Backend берёт RTL-релиз из `upstream` и находит
LIB/LEF/GDS для макроблоков, используемых в этом RTL. Маршрут предполагает
один результат данного типа на точную RTL-ревизию. Поиск идёт в каталоге
пакетов, а выбранные ссылки сохраняются в отчёте стадии. В `conan.lock`
фиксируется граф зависимостей рецепта.
В сквозном тесте lockfile создаётся перед публикацией каждой стадии, поскольку
ревизии зависят от Git-репозиториев конкретного прогона.

### Проверки разработчика RTL

Линт и симуляция реализованы в `rtl/checks.py`. Это отдельные команды для
разработчика. Их результат — локальный отчёт. В RTL CLI `lint --module` выбирает модуль,
`--target` можно повторять, а `--physical` подставляет LIB/LEF зависимых
макроблоков. Без `--target` линт использует таргеты рецепта.

`simulate --module` выбирает один модуль с `testbench: true`, а без
`--module` запускает отдельную проверку для каждого такого модуля проекта.
По умолчанию используется таргет `SIM`. Обе команды в этом примере
вызывают заглушки и выводят в JSON имя проверки в `check`, исходники,
include-пути и defines, которые получили бы инструменты. Команды RTL `publish`, `lint` и
`simulate` по умолчанию читают `conanfile.py` из текущей директории.
Из активированного окружения их можно вызвать прямо в корне RTL-репозитория.

```sh
cd examples/stub-flow/projects/soc/rtl
vectra-stub-rtl lint --module soc --target SIM --target TRACE
vectra-stub-rtl lint --module soc --target TRACE --physical
vectra-stub-rtl simulate --module soc_tb
vectra-stub-rtl simulate
```

### Доступ к пакетам из Python

У каждой команды свои типы пакетов. RTL использует `RtlPackage` из
`vectra.api.rtl`. Результаты DFT описаны в `vectra_stub_flow.dft.packages`,
а результаты backend — в `vectra_stub_flow.be.packages`.
Например, `BackendResultPackage` предоставляет пути к
GDS, Liberty, LEF и routed netlist. Стадия `dft-sim` берёт из того же пакета
`routed.v` и `atpg-sim-input.json`. Второй файл обозначает данные передачи
из backend для симуляции ATPG-векторов. В примере это JSON-заглушка.

```python
from vectra.api.records import Ref
from vectra.api.rtl import RtlPackage
from vectra_stub_flow.be.packages import BackendResultPackage

rtl = RtlPackage(catalog.info(Ref("demo.soc/1.0")))
backend = BackendResultPackage(catalog.get(Ref("demo.soc.be.result/1.0")))
print(rtl.metadata, backend.gds, backend.liberty, backend.lef)
```

Каждая стадия DFT и backend объявлена отдельным классом в `stages.py`.
Класс задаёт типы пакетов `parents` и `result`. Экземпляр хранит точную ссылку
на RTL-выпуск и разрешённые зависимости. Например, у `RouteStage` есть
`netlist` и `scan_tcl` с типом `Path`, а `DftInsertionStage.rtl_sources`
предоставляет `SourceList` с упорядоченными исходниками.

Стадии backend объявляют свои `macro_inputs` напрямую. Синтез указывает LIB и LEF
макроблока, а физическая реализация добавляет GDS. `MacroInput` хранит эти пути
и точную ссылку на пакет. `run(directory)` читает входы через свойства стадии и
возвращает пути с ключами `DftOutput` или `BackendOutput`. Класс выходного пакета задаёт
`external_outputs` — роли артефактов, которые хранятся по абсолютному пути,
например на NFS. Пути во всех случаях выбирает стадия. Типизированная обёртка
находит файл по роли и возвращает `Path` через одно и то же свойство.

Общая обвязка записывает точные ссылки на входы и имена их файлов в JSON для
`lint`, метаданных пакета и файлов-заглушек. Поле `tool_inputs` в заглушках
показывает имена файлов, переданных инструменту.

Имена стадий, команд и типов
артефактов внутри flow заданы через `StageName`, `Team` и `ArtifactType`.
В рецептах поля `stage` и ключи `upstream` используют `StageName`. В JSON
и именах команд сохраняются строковые значения, например `synth`. Метод
`StageName.ref()` выводит имя пакета стадии по компоненту и версии.

Установите `vectra-stub-flow` в Python-окружение Conan у издателя и потребителей.
Conan импортирует `StageName` и при загрузке опубликованного рецепта.

```sh
uv sync --frozen
uv pip install --no-deps -e examples/stub-flow
.venv/bin/vectra-stub-rtl --help
.venv/bin/vectra-stub-dft --help
.venv/bin/vectra-stub-be --help
```

Сквозной тест поднимает локальный Conan-сервер, создаёт Git upstream из готовых
проектов и запускает команды с отдельным Conan home для каждой стадии. Он проверяет
публикацию GDS для обоих компонентов и использование CPU в backend SoC.

```sh
uv run --frozen pytest tests/test_stub_flow.py
```

Для ручного запуска передайте `--conan-home` с настроенным remote. Для публикации
RTL каталог рецепта должен быть Git checkout с доступным upstream.
Когда входы уже опубликованы, например, можно запустить `route` или проверить его
входы с тем же рецептом.

```sh
.venv/bin/vectra-stub-be --conan-home path/to/conan-home route \
    examples/stub-flow/projects/soc/backend/route/conanfile.py
.venv/bin/vectra-stub-be --conan-home path/to/conan-home lint \
    examples/stub-flow/projects/soc/backend/route/conanfile.py
```
