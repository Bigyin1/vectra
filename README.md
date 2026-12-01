# CoreRef

Экспериментальный Python SDK для каталога аппаратных компонентов на Conan.
Пакет хранит метаданные, зависимости и файлы; RTL-исходники получает из Git через SCM Conan.

Требуются Python 3.10+ и настроенный Conan 2.34: профили, remote и доступ к Git.
Используется стандартный Conan cache. Для установки из этого репозитория:

```sh
uv sync --frozen
```

```python
from coreref.api.catalog import Catalog
from coreref.api.records import Ref

catalog = Catalog()
rtl = Ref("soc.cpu.rtl.default/1.0")
package = catalog.get_with_sources(rtl)
```

Готовый формат проекта — необязательный `manifest.yml`. С дополнением `coreref[cli]`
доступны группы Typer `deps` и `workspace` для включения в CLI своего flow. Собственные форматы также поддерживаются.

- [Публичный API и связи классов](docs/interfaces.md).
- [Примеры: RTL, поиск LIB/LEF и несколько результатов проекта](docs/use-cases.md).
- [Разработка и проверки](docs/development.md).

## Списки RTL-исходников

Манифест проекта объявляет пакеты и их точные версии. Для проекта с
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
from coreref.api.rtl import macro_artifacts, source_list
from coreref.tools.manifest import ManifestFile

project = ManifestFile("dependencies.yaml")
local = source_list(catalog, project)
published = source_list(catalog, Ref("acme.counter/1.0"))

physical = source_list(catalog, project, exclude_macros=True)
abstracts = macro_artifacts(catalog, physical, "lib-lef")
```

Для `soft-ip` можно вызвать `source_list(catalog, project, "counter_tb", targets=["SIM"])`.
Результат содержит абсолютные пути в порядке зависимостей, отдельно для
`pkg_src`, `rtl_src`, `model_src` и `incdirs`, а также `defines`. Свойство `files`
объединяет файлы для компиляции и ставит HDL-пакеты первыми.

`exclude_macros=True` исключает исходники и внутренние зависимости макроблока.
Общие библиотеки остаются, если другой модуль тоже их импортирует. `macro_artifacts`
использует макроблоки выбранного списка и проверяет связь артефакта с тем же RTL.
У полученного `Record` файлы доступны через `files`, а внешние ссылки через `payload`.

## Сквозной тестовый flow

[Отдельный Python-пакет с CLI стадий](examples/stub-flow/README.md) проводит CPU
через RTL, DFT и backend до GDS с заглушками EDA-инструментов и локальным Conan.
