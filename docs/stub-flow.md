# Экспериментальный stub-flow

`vectra-stub-flow` — отдельный Python-пакет с CLI для RTL, DFT и BE. В примере
CPU и SoC имеют по репозиторию на команду. Каждый маршрут выпускает пакеты от
одного RTL-релиза. Заглушки записывают вместо результатов EDA-инструментов
отчёты с точными входными ссылками и именами файлов.

## Маршрут одного компонента

Узлы показывают команды и их опубликованные результаты. BE получает netlist
и scan Tcl отдельно. Последняя стадия DFT использует routed netlist и данные
для симуляции ATPG из BE-пакета.

```mermaid
flowchart TD
    rtl["RTL · publish<br/>Пакет со ссылкой на Git-коммит"]
    dft_rtl["DFT · dft-rtl<br/>dft.sv"]
    synth["BE · synth<br/>netlist.v"]
    scan["DFT · scan-tcl<br/>scan.tcl"]
    route["BE · route<br/>GDS, Liberty, LEF<br/>routed.v и данные ATPG"]
    sim["DFT · dft-sim<br/>vectors.json"]

    rtl --> dft_rtl --> synth --> scan --> route --> sim
    synth --> route

    classDef rtlStage fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef dftStage fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef beStage fill:#dcfce7,stroke:#15803d,color:#052e16
    class rtl rtlStage
    class dft_rtl,scan,sim dftStage
    class synth,route beStage
```

## Из чего собран SoC

SoC объявляет CPU, `stdlib`, `irq-router`, техлибу и SRAM двух размерностей
в RTL-рецепте. У каждой SRAM свой главный пакет с RTL-моделью, LIB, LEF и GDS.
Выпуск памяти закрепляет точную ревизию техлибы. Тестбенч `soc_tb` импортирует
модели ячеек `stdcells` через модульный YAML.

```mermaid
flowchart LR
    stdlib["stdlib<br/>soft IP"]
    irq["irq-router<br/>soft IP"]
    cpu_rtl["CPU<br/>главный RTL-пакет"]
    cpu_be["CPU<br/>BE-результат"]
    tech["Техлиба<br/>RTL, LIB, LEF, GDS"]
    memory["SRAM 256×32 и 512×64<br/>два главных пакета"]
    soc_rtl["SoC<br/>главный RTL-пакет"]
    soc_be["SoC<br/>synth / route"]
    lint["RTL SoC<br/>lint --physical"]
    scripts["Общие Tcl-скрипты"]

    stdlib --> cpu_rtl
    stdlib --> soc_rtl
    irq --> soc_rtl
    cpu_rtl --> soc_rtl
    cpu_rtl -->|Стадии CPU| cpu_be
    tech -->|Точная ревизия| memory
    tech -->|Общая зависимость SoC| soc_rtl
    memory -->|RTL-модели| soc_rtl
    soc_rtl -->|Через upstream| soc_be
    soc_rtl --> lint
    scripts -->|Приватная зависимость| soc_be
    cpu_be -.->|LIB и LEF| lint
    memory -.->|LIB и LEF| lint
    cpu_be -.->|Физические файлы| soc_be
    memory -.->|Физические файлы| soc_be
```

Синтез и трассировка находят техлибу по точной ревизии RTL, полученной через
`upstream`. Обе стадии используют Liberty и LEF, а `route` также получает GDS.
Общие Tcl-скрипты объявлены в рецептах `synth` и `route` как собственный вход.

Пунктир показывает выбор физического представления через `macro_artifacts()`.
Для CPU результат ищется от точной ревизии его главного пакета. Для SRAM
`result` возвращает сам пакет памяти. Физический линт запускается из RTL CLI.
В сквозном тесте файлы этих пакетов хранятся в Conan. Тот же flow может получить
внешние пути через `Record.files`. [Подключение NFS](use-cases.md#подключить-техлибу-и-готовую-память)

## Рецепты техлибы и SRAM

Пакет `vectra_stub_flow.component_recipes` предоставляет
`TechnologyLibraryRecipe` для техлибы и `CompiledMemoryRecipe` для готовой SRAM.
В `rtl_models` перечислите файлы моделей относительно `rtl/`. Оба рецепта
включают в пакет `rtl/modules.yml`, а для SRAM `top` фиксирует имя модуля.

```python
from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "demo.sram-256x32.mem.result"
    version = "1.0"
    top = "sram_256x32"
    rtl_models = ("sram_256x32.sv",)
    requires_packages = ("demo.techlib.tech.library/1.0",)
```

Физические файлы по умолчанию лежат рядом с `conanfile.py` и называются
`<component>.lib`, `<component>.lef` и `<component>.gds`. Для других путей
добавьте в класс `views = PhysicalViews(...)` из того же модуля и задайте
поля `liberty`, `lef` и `gds` относительно каталога рецепта. Имена файлов
в пакете сохраняются, чтобы потребители могли читать их по тем же ключам.
[Рецепт техлибы](../examples/stub-flow/projects/techlib/conanfile.py) · [Рецепт SRAM](../examples/stub-flow/projects/sram-256x32/conanfile.py)

## Получить техлибу и SRAM в стадии

Обёртки stub-flow дают доступ к моделям и физическим представлениям по их
назначению. Здесь `rtl` — `RtlPackage` из точного выпуска, выбранного через
`upstream` стадии.

```python
from vectra_stub_flow.packages import CompiledMemoryPackage, TechnologyLibrary

libraries = TechnologyLibrary.for_rtl(catalog, rtl, lockfile=recipe.lockfile)
memories = CompiledMemoryPackage.for_rtl(catalog, rtl, lockfile=recipe.lockfile)

for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = library.sources(catalog, "stdcells")
```

У пакетов памяти доступны те же свойства. `memory.sources(catalog)` возвращает
список исходников для top из его рецепта.

## Запустить

Из корня Vectra запустите сквозной тест. Он создаёт отдельные Git-репозитории
из каталогов проектов, запускает локальный Conan Server и проверяет публикацию,
получение пакетов, линт и симуляционные списки.

```sh
uv sync --frozen
uv run --frozen pytest tests/test_stub_flow.py
```

Для ручного запуска установите CLI в окружение Conan.

```sh
uv pip install --no-deps -e examples/stub-flow
source .venv/bin/activate
```

Укажите Conan home с настроенным remote. Используйте `conan.lock` рядом с
каждым рецептом. Сначала опубликуйте техлибу. Lockfile каждой SRAM должен
фиксировать ревизию опубликованной техлибы. Команды запускаются из корня Vectra.

```sh
projects=examples/stub-flow/projects
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/techlib/conanfile.py"
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/sram-256x32/conanfile.py"
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/sram-512x64/conanfile.py"
```

CLI вызывает `PackageRecipe.publish()`. Он упаковывает готовые `rtl/modules.yml`,
RTL-модели, Liberty, LEF и GDS, перечисленные рецептом.

Для `stdlib`, `irq-router` и RTL-пакетов CPU и SoC нужен Git checkout с доступным
upstream. Опубликуйте `stdlib` и `irq-router` той же командой, выполните маршрут
CPU, затем маршрут SoC. Перед стадиями SoC также опубликуйте общий Tcl-пакет через
`catalog.read_recipe(path).publish(catalog)`. У CPU и SoC рецепты лежат в `rtl/`,
`dft/<стадия>/` и `backend/<стадия>/`.

| CLI | Команды |
|---|---|
| `vectra-stub-rtl` | `publish`, `lint`, `simulate` |
| `vectra-stub-dft` | `dft-rtl`, `scan-tcl`, `dft-sim`, `lint` |
| `vectra-stub-be` | `synth`, `route`, `lint` |
| `vectra-stub-workspace` | `open`, `add`, `list`, `remove`, `init` |

С настроенным Conan home команда
`vectra-stub-workspace open demo.soc.be.netlist/1.0` получает checkout backend
и регистрирует каталог `synth/`. Публикация стадий DFT и BE сохраняет в SCM
точный Git-коммит и путь к рецепту. Выпуск должен исходить из сохранённого
и доступного в Git коммита.

После публикации BE-пакета CPU запустите физический линт SoC из корня Vectra.
Эта команда читает рецепт SoC из RTL-репозитория.

```sh
vectra-stub-rtl --conan-home path/to/conan-home lint \
    examples/stub-flow/projects/soc/rtl/conanfile.py --physical --module soc
```

Команды `lint` в DFT и BE проверяют входы рецепта своей стадии.

Реализации инструментов и типы результатов принадлежат конкретному flow.
В этом примере DFT и BE используют собственные классы стадий и обёртки пакетов.
Каждая стадия возвращает роли и пути к выходным файлам, а общий runtime
публикует их с точными ссылками на разрешённые входы.
[Код flow](../examples/stub-flow/src/vectra_stub_flow) · [Рецепты проектов](../examples/stub-flow/projects)
