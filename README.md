# Vectra

Экспериментальный Python SDK для каталога аппаратных компонентов на Conan.
Пакет хранит метаданные, зависимости и файлы; RTL-исходники получает из Git через SCM Conan.

Требуются Python 3.10+ и настроенный Conan 2.35: профили, remote и доступ к Git.
Используется стандартный Conan cache. Для установки из этого репозитория:

```sh
uv sync --frozen
```

```python
from vectra.api.catalog import Catalog
from vectra.api.records import Ref

catalog = Catalog()
rtl = Ref("soc.cpu.rtl.default/1.0")
package = catalog.get_with_sources(rtl)
```

Каждая стадия объявляет свой манифест в `conanfile.py`. RTL наследует
`RtlRecipe`, остальные стадии используют `PackageRecipe`. Полный пример есть
в [сквозном flow](examples/stub-flow/README.md). Группу команд `workspace`
можно подключить к CLI своего flow через дополнение `vectra[cli]`.

- [Публичный API и связи классов](docs/interfaces.md).
- [Примеры: RTL, поиск LIB/LEF и несколько результатов проекта](docs/use-cases.md).
- [Разработка и проверки](docs/development.md).

## Списки RTL-исходников

Рецепт объявляет точные версии зависимостей и конфигурацию RTL.

```python
# conanfile.py
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Counter(RtlRecipe):
    name = "acme.counter"
    version = "1.0"
    requires_packages = ("acme.stdlib/1.0",)
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="counter", targets=("SYNTH",))
```

Пакет сохраняет конфигурацию как `payload.rtl`. У `hard-macro` top и набор таргетов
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
      - path: 'sim/**/*_model.sv'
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

`path` принимает относительный путь или glob. `**` включает вложенные каталоги.
В `when` доступны имена таргетов, скобки и операторы `and`, `or`, `not`.
Импорт извне требует `exported: true`. Без `targets` используются таргеты
из конфигурации зависимости. Для soft IP `targets: []` явно выбирает пустой набор.
Локальные зависимости используют таргеты родительского модуля. Один модуль
в пределах списка исходников должен получить один и тот же набор таргетов по всем путям.

[JSON Schema](schemas/modules.schema.json) даёт автодополнение и проверку полей
в IntelliJ IDEA и в VS Code с расширением YAML. В примерах путь к схеме уже
указан комментарием `# $schema:`. В отдельном репозитории можно положить схему
рядом с YAML-файлом и добавить в начало `# $schema: ./modules.schema.json`.
После изменения формата обновите схему командой `make modules-schema`.

Схема подсказывает каноническое поле `model_src`. Vectra также читает прежнее
написание `modesl_src`. Проверки графа, файлов и выражений `when` выполняются
при построении списка исходников.

```python
from vectra.api.rtl import macro_artifacts, source_list

project = catalog.read_recipe("conanfile.py")
local = source_list(catalog, project)
published = source_list(catalog, Ref("acme.counter/1.0"))

physical = source_list(catalog, project, exclude_macros=True)
backend_results = macro_artifacts(catalog, physical, "result")
```

Для локального проекта можно выбрать модуль и таргеты, например
`source_list(catalog, project, "counter_tb", targets=["SIM"])`. Для выбора одного
или всех модулей с `testbench: true` используйте `testbench_sources`.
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
