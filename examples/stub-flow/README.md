# Пример Vectra flow

Пример показывает, как команды RTL, DFT и backend выпускают один компонент из
отдельных репозиториев. RTL-пакет фиксирует Git-коммит. Следующие стадии
получают входы из Conan по своим `conan.lock` и публикуют результат с
привязкой к тому же выпуску RTL. Заглушки на Python записывают в артефакты
точные ссылки на входы и имена файлов.

Полный маршрут сначала проходит для CPU, затем для SoC. Оба компонента
используют общую RTL-библиотеку `stdlib`. SoC также подключает `irq-router`
как soft IP и CPU как макроблок. Исходники `irq-router` входят в списки SoC
для симуляции, DFT и физического линта. Синтез SoC получает LIB и LEF CPU,
а физическая реализация дополнительно получает его GDS.

## Запустить сквозной тест

Из корня Vectra запустите тест с локальным Conan-сервером и временными
Git-репозиториями. [Готовые проекты](projects)

```sh
uv run --frozen pytest tests/test_stub_flow.py
```

## Запустить стадию вручную

Установите CLI в то же Python-окружение, из которого Conan загружает рецепты.

```sh
uv sync --frozen
uv pip install --no-deps -e examples/stub-flow
source .venv/bin/activate
```

Для публикации RTL нужен Git checkout с доступным upstream. После
публикации входов создайте `conan.lock` в директории очередного рецепта
и добавьте его в Git. Укажите в `CONAN_HOME` ту же директорию, которую
передаёте CLI через `--conan-home`.

```sh
conan lock create . --lockfile="" --lockfile-out=conan.lock --update
```

| CLI | Команда | Рецепт относительно проекта CPU или SoC | Выход |
|---|---|---|---|
| `vectra-stub-rtl` | `publish` | `rtl/conanfile.py` | RTL-пакет |
| `vectra-stub-dft` | `dft-rtl` | `dft/dft-rtl/conanfile.py` | `dft.sv` |
| `vectra-stub-be` | `synth` | `backend/synth/conanfile.py` | `netlist.v` |
| `vectra-stub-dft` | `scan-tcl` | `dft/scan-tcl/conanfile.py` | `scan.tcl` |
| `vectra-stub-be` | `route` | `backend/route/conanfile.py` | GDS, LIB, LEF, routed netlist и входы симуляции ATPG |
| `vectra-stub-dft` | `dft-sim` | `dft/dft-sim/conanfile.py` | `vectors.json` |

Сначала опубликуйте RTL-пакеты `stdlib` и `irq-router` через
`vectra-stub-rtl publish` в корне каждого проекта.
Перед синтезом SoC опубликуйте общий Tcl-пакет через
`catalog.read_recipe(path).publish(catalog)` с готовым lockfile. [Рецепт Tcl-пакета](projects/backend-scripts/conanfile.py)

После публикации входных пакетов проверьте рецепт физической реализации SoC
из корня Vectra.

```sh
vectra-stub-be --conan-home path/to/conan-home lint \
    examples/stub-flow/projects/soc/backend/route/conanfile.py
```

`lint` в DFT и backend проверяет входы рецепта своей стадии. В RTL
`lint --module soc --target TRACE --physical` подставляет LIB/LEF
макроблоков, а `simulate` по умолчанию проверяет все testbench с таргетом
`SIM`. Команды RTL по умолчанию читают `conanfile.py` из текущей директории.

Создание рецептов и получение артефактов из Python описаны в
[справочнике API](../../docs/interfaces.md).
