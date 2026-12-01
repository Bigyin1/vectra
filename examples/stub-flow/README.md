# Тестовый Vectra flow

`vectra-stub-flow` — отдельно устанавливаемый пакет с CLI для команд RTL, DFT
и backend. Заглушки на Python записывают в артефакты ссылки на входы и хеши
файлов. Это позволяет проверять передачу данных между стадиями через Conan.

В `projects/` лежат готовые манифесты и RTL-исходники. CPU и SoC — макроблоки.
У каждого есть свои репозитории RTL, DFT и backend. Сначала проходит маршрут CPU,
затем SoC использует его LIB/LEF в синтезе и LIB/LEF/GDS в физической реализации.
Общая библиотека stdlib — soft IP. Её модули объявлены в `modules.yml`, а потребитель
выбирает нужный модуль при импорте.

Каждая стадия объявляет имя `stage` в своём `manifest.yml`. В downstream-манифестах
`upstream` связывает имена входных стадий с их пакетами, а необязательное
`dependencies` добавляет собственные зависимости. Версию выходного пакета задаёт RTL.

| CLI | Команда | Путь относительно проекта CPU или SoC | Результат |
|---|---|---|---|
| `vectra-stub-rtl` | `publish` | `rtl/manifest.yml` | SCM и метаданные RTL |
| `vectra-stub-dft` | `dft-rtl` | `dft/dft-rtl/manifest.yml` | `dft.sv` |
| `vectra-stub-be` | `synth` | `backend/synth/manifest.yml` | `netlist.v` |
| `vectra-stub-dft` | `scan-tcl` | `dft/scan-tcl/manifest.yml` | `scan.tcl` |
| `vectra-stub-be` | `route` | `backend/route/manifest.yml` | GDS, LIB, LEF и `routed.v` в одном пакете |
| `vectra-stub-dft` | `dft-sim` | `dft/dft-sim/manifest.yml` | `vectors.json` |

У каждой команды свои `cli.py` и `stages.py` в одноимённом Python-подпакете.
Общий код разрешает входы через Conan и публикует результаты. `lint` принимает
манифест стадии своей команды. Для RTL-манифеста
`lint --physical` использует LIB/LEF макроблоков вместо их RTL. Для stdlib можно
выбрать конкретный модуль через `lint --module util`. Линт выводит JSON.
Публикацию выполняют команды стадий.

В Python результаты можно открыть через типизированные обёртки из
`vectra_stub_flow.packages`. Например, `LayoutPackage` предоставляет пути к
GDS, Liberty, LEF и routed netlist.

```python
from vectra.api.records import Ref
from vectra.api.rtl import RtlPackage
from vectra_stub_flow.packages import LayoutPackage

rtl = RtlPackage(catalog.info(Ref("demo.soc/1.0")))
layout = LayoutPackage(catalog.get(Ref("demo.soc.be.lib-lef/1.0")))
print(rtl.metadata, layout.gds, layout.liberty, layout.lef)
```

Стадии объявляют входные и выходные типы пакетов. Имена стадий, команд и типов
артефактов внутри flow заданы через `StageName`, `Team` и `ArtifactType`.
В YAML и Conan эти значения записываются строками.

Из корня Vectra пакет можно установить в окружение проекта.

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
RTL каталог его манифеста должен быть Git checkout с доступным upstream.
Когда входы уже опубликованы, например, можно запустить `route` или проверить его
входы с тем же манифестом.

```sh
.venv/bin/vectra-stub-be --conan-home path/to/conan-home route \
    examples/stub-flow/projects/soc/backend/route/manifest.yml
.venv/bin/vectra-stub-be --conan-home path/to/conan-home lint \
    examples/stub-flow/projects/soc/backend/route/manifest.yml
```
