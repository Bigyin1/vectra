# Примеры использования

## Описание RTL-модулей

Рецепт точными версиями задаёт доступные компоненты.

```python
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Counter(RtlRecipe):
    name = "acme.counter"
    version = "1.0"
    requires_packages = ("acme.stdlib/1.0",)
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="counter", targets=("SYNTH",))
```

Модуль выбирает файлы и импорты из этого набора компонентов.

```yaml
# rtl/module.yaml
modules:
  counter:
    exported: true
    rtl_src:
      - counter.sv
      - path: 'sim/**/*_model.sv'
        when: SIM and not FPGA
    deps:
      local: [counter_pkg]
      external:
        - name: acme.stdlib
          imports: [reset_sync]
  counter_pkg:
    pkg_src: [counter_pkg.sv]
```

`module.yaml`, `modules.yaml` и варианты с расширением `.yml` можно размещать
в разных каталогах. Имена модулей уникальны в пределах компонента. Пути и glob
отсчитываются от YAML-файла. В `when` доступны таргеты, скобки и `and`, `or`, `not`.

Импорт извне требует `exported: true`. Локальные зависимости наследуют таргеты
модуля. Внешние используют свои значения по умолчанию или заданные в импорте
`targets`. Для soft IP `targets: []` явно выбирает пустой набор. Один модуль
в одном графе должен получить одинаковый набор таргетов по всем путям.
У опубликованного макроблока top и таргеты фиксированы.

Для автодополнения положите схему рядом с YAML и добавьте комментарий
`# $schema: ./modules.schema.json`. [JSON Schema](../schemas/modules.schema.json)

## Физический линт

```python
from vectra.api.catalog import Catalog
from vectra.api.rtl import macro_artifacts, source_list

catalog = Catalog()
project = catalog.read_recipe("conanfile.py")
lint = source_list(catalog, project, "soc", exclude_macros=True)
abstracts = macro_artifacts(catalog, lint, "result")
```

В линтер передаются `lint.files`, `lint.incdirs`, `lint.defines` и LIB/LEF из
`abstracts`. Тип результата `result` определён конкретным flow. Vectra ищет
пакет с нужной версией и проверяет его связь с точной RTL-ревизией.

## Публикация результата стадии

Рецепт физической реализации объявляет свои upstream-пакеты. После запуска
инструментов стадия передаёт выбранные ею пути к артефактам.

```python
from pathlib import Path

route = catalog.read_recipe("backend/route/conanfile.py")
record = route.record
record.files = {
    "cpu.gds": Path("/nfs/releases/cpu/1.0/cpu.gds"),
    "cpu.lef": Path("out/cpu.lef"),
}
record.external_names = frozenset({"cpu.gds"})
result = route.publish(catalog, record=record)
```

`catalog.get(result.ref).files` предоставляет оба пути через одинаковый
интерфейс. Для фиксирования конкретных входов, выбранных flow в рамках
lockfile, передайте их точные ссылки в `recipe.publish(..., dependencies=...)`.
