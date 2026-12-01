# Тестовый CoreRef flow

`coreref-stub-flow` — отдельно устанавливаемый пакет с CLI для распределённого
макроблока. Заглушки на Python записывают в артефакты ссылки на входы и хеши
файлов. Это позволяет проверять передачу данных между стадиями через Conan.

В `projects/` лежат готовые манифесты и RTL-исходники. CPU и SoC объявлены как
макроблоки, а общая RTL-библиотека — как soft IP. CPU разделён на `rtl`, `dft` и
`backend`. SoC публикует RTL и импортирует CPU и общую библиотеку. Для каждой
публикуемой стадии YAML содержит имя `stage`. В downstream-манифестах `upstream`
связывает имена входных стадий с их пакетами, а необязательное `dependencies`
добавляет собственные зависимости. Версию выходного пакета задаёт RTL.

| Команда | Пример манифеста | Результат |
|---|---|---|
| `rtl` | `cpu/rtl/dependencies.yaml` | SCM и метаданные RTL |
| `dft-rtl` | `cpu/dft/dft-rtl.yaml` | `dft.sv` |
| `synth` | `cpu/backend/synth.yaml` | `netlist.v` |
| `scan-tcl` | `cpu/dft/scan-tcl.yaml` | `scan.tcl` |
| `route` | `cpu/backend/route.yaml` | `cpu.gds`, LIB, LEF и `routed.v` в одном пакете |
| `dft-sim` | `cpu/dft/dft-sim.yaml` | `vectors.json` |

Команда `lint` принимает манифест одной из этих стадий и проверяет её входы.
Для RTL-манифеста `lint --physical` использует LIB/LEF макроблоков вместо их RTL.
Линт выводит JSON. Публикацию выполняют команды стадий.

Из корня CoreRef пакет можно установить в окружение проекта.

```sh
uv sync --frozen
uv pip install --no-deps -e examples/stub-flow
.venv/bin/coreref-stub-flow --help
```

Сквозной тест поднимает локальный Conan-сервер, создаёт Git upstream из готовых
проектов и запускает команды с отдельным Conan home для каждой стадии. Отдельный
SoC-потребитель с чистым кэшем получает `cpu.gds` из опубликованного результата `route`.

```sh
uv run --frozen pytest tests/test_stub_flow.py
```

Для ручного запуска передайте `--conan-home` с настроенным remote. Для публикации
RTL каталог его манифеста должен быть Git checkout с доступным upstream.
Когда входы уже опубликованы, например, можно запустить `route` или проверить его
входы с тем же манифестом.

```sh
.venv/bin/coreref-stub-flow --conan-home path/to/conan-home route \
    examples/stub-flow/projects/cpu/backend/route.yaml
.venv/bin/coreref-stub-flow --conan-home path/to/conan-home lint \
    examples/stub-flow/projects/cpu/backend/route.yaml
```
