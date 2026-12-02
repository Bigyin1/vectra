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

Сначала проходит маршрут CPU. SoC объявляет CPU, `stdlib` и `irq-router` в
RTL-рецепте. Оба soft IP дают RTL-файлы. CPU даёт исходники при симуляции.
Для физического линта команда RTL подбирает LIB/LEF CPU по точной ревизии
его RTL-пакета. Синтез SoC использует тот же способ получить LIB/LEF, а
`route` также получает GDS.

```mermaid
flowchart LR
    stdlib["stdlib<br/>soft IP"]
    irq["irq-router<br/>soft IP"]
    cpu_rtl["CPU<br/>RTL-пакет"]
    cpu_be["CPU<br/>BE-пакет"]
    soc_rtl["SoC<br/>RTL-рецепт"]
    soc_be["SoC<br/>synth / route"]
    lint["RTL SoC · lint --physical<br/>Физический линт"]
    scripts["Общие Tcl-скрипты"]

    stdlib --> cpu_rtl
    stdlib --> soc_rtl
    irq --> soc_rtl
    cpu_rtl --> soc_rtl
    cpu_rtl -->|Стадии CPU| cpu_be
    soc_rtl -->|Стадии SoC| soc_be
    soc_rtl --> lint
    scripts --> soc_be
    cpu_be -.->|LIB, LEF| lint
    cpu_be -.->|LIB, LEF и GDS для route| soc_be
```

Пунктир показывает выбор физического представления через `macro_artifacts()`.
Общие Tcl-скрипты — прямое требование рецептов `synth` и `route` SoC.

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

Укажите настроенный Conan home и remote. Для публикации RTL нужен Git checkout
с доступным upstream. Сначала опубликуйте `stdlib` и `irq-router` командой
`vectra-stub-rtl publish` в корне каждого проекта. Для SoC также опубликуйте
общий Tcl-пакет через `catalog.read_recipe(path).publish(catalog)`.
Перед каждой стадией подготовьте `conan.lock` рядом с её рецептом.
У CPU и SoC рецепты лежат в `rtl/`, `dft/<стадия>/` и `backend/<стадия>/`.

| CLI | Команды |
|---|---|
| `vectra-stub-rtl` | `publish`, `lint`, `simulate` |
| `vectra-stub-dft` | `dft-rtl`, `scan-tcl`, `dft-sim`, `lint` |
| `vectra-stub-be` | `synth`, `route`, `lint` |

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
