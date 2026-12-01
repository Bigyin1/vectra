# CoreRef

Экспериментальный Python SDK для каталога аппаратных компонентов на Conan.
Пакет хранит метаданные, зависимости и файлы; RTL-исходники получает из Git через SCM Conan.
SDK генерирует рецепты сам: приложение работает с `Ref`, `LocalRecord` и `Graph`.

Требуются Python 3.10+ и настроенный Conan 2.34: профили, remote и доступ к Git.
Используется стандартный Conan cache. Для установки из этого репозитория:

```sh
uv sync --frozen
```

```python
from coreref.api.catalog import Catalog
from coreref.api.graph import Graph
from coreref.api.records import Ref

catalog = Catalog()
rtl = Ref("soc.cpu.rtl.default/1.0")
packages = Graph(catalog, rtl).get_with_sources()
```

Готовый формат проекта — необязательный `manifest.yml`. С дополнением `coreref[cli]`
доступны группы Typer `deps` и `workspace` для включения в CLI своего flow. Собственные форматы также поддерживаются.

- [Публичный API и связи классов](docs/interfaces.md).
- [Примеры: RTL, поиск LIB/LEF и несколько результатов проекта](docs/use-cases.md).
- [Разработка и проверки](docs/development.md).

## Списки RTL-исходников

Манифест проекта по-прежнему объявляет пакеты и ограничения версий. Для проекта с
RTL можно указать его конфигурацию в секции `rtl`.

```yaml
# dependencies.yaml
ref: acme.counter/1.0
rtl:
  kind: hard-macro
  top: counter
  targets: [SYNTH]
dependencies: [acme.stdlib/1.0]
```

Пакет сохраняет секцию как `payload.rtl`. У `hard-macro` top и набор таргетов
фиксированы для этого выпуска. Для `soft-ip` поле `top` необязательно, а `targets`
задаёт значения по умолчанию, которые можно переопределить.

Файлы `module.yaml`, `module.yml`, `modules.yaml` и `modules.yml` можно размещать
в разных директориях. Имена модулей уникальны в пределах компонента, а пути
отсчитываются от каждого файла с объявлением.

```yaml
# rtl/module.yaml
modules:
  counter:
    exported: true
    rtl_src:
      - counter.sv
      - path: 'fpga/*.sv'
        when: FPGA and not SIM
      - regex: 'sim/.*_model\.sv'
        when: SIM
    incdirs: [../include]
    deps:
      local: [counter_pkg]
      external:
        - name: acme.stdlib
          imports: [reset_sync]
          targets: [SYNTH]
  counter_pkg:
    pkg_src: [counter_pkg.sv]
```

`path` принимает путь или glob. `regex` сопоставляется со всем относительным
путём. В `when` доступны имена таргетов, скобки и операторы `and`, `or`, `not`.
Импорт извне требует `exported: true`. Внешние таргеты задаются явно или берутся
из конфигурации зависимости. Локальные зависимости используют таргеты родительского модуля.

```python
from coreref.api.rtl import source_list
from coreref.tools.manifest import ManifestFile

project = ManifestFile("dependencies.yaml")
local = source_list(project.resolve(catalog))
published = source_list(Graph(catalog, Ref("acme.counter/1.0")))
```

Для `soft-ip` можно вызвать `source_list(graph, "counter_tb", targets=["SIM"])`.
Результат содержит абсолютные пути в порядке зависимостей, отдельно для
`pkg_src`, `rtl_src`, `model_src` и `incdirs`, а также `defines`. Свойство `files`
объединяет файлы для компиляции и ставит HDL-пакеты первыми.
