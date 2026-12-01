# Примеры использования

## Симуляция и физический линт одного RTL-проекта

Манифест задаёт версии зависимостей. Модульные YAML-файлы задают, какие модули этих
пакетов нужны для выбранного top и таргетов. Локальный манифест использует свой
lockfile, если он уже создан.

```python
from coreref.api.catalog import Catalog
from coreref.api.rtl import macro_artifacts, source_list
from coreref.tools.manifest import ManifestFile

catalog = Catalog()
project = ManifestFile("dependencies.yaml")

sim = source_list(catalog, project, "soc_tb", targets=["SIM"])
# Передать sim.files, sim.incdirs и sim.defines в симулятор.

lint = source_list(catalog, project, "soc", exclude_macros=True)
abstracts = macro_artifacts(catalog, lint, "lib-lef")
lef_files = [
    path for artifact in abstracts for path in artifact.files.values() if path.suffix == ".lef"
]
# Передать lint.files, lint.incdirs, lint.defines и LEF/Liberty в линтер.
```

Source list для симуляции включает поведенческий RTL зависимых макроблоков. Для
физического линта каждая такая ветвь останавливается на макроблоке. Общая
библиотека остаётся, если к ней ведёт ещё один импорт из выбранного модуля.

Чтобы взять опубликованный RTL как корень, передайте его `Ref` вместо `project`.
Чтобы пересчитать и сохранить выбор ревизий для локального проекта, вызовите
`project.create_lockfile(catalog)`. Для регистрации рабочей копии зависимости
используйте [Workspace](interfaces.md#workspace). Следующий вызов `source_list`
увидит её через текущее окружение Conan.

## Публикация результата стадии

CI публикует RTL и результирующий пакет макроблока под одной версией. Пример
публикации LIB/LEF использует точный `Ref` RTL, от которого построен результат.
Если физическая стадия использует netlist, её пакет может ссылаться на него,
а пакет netlist — на RTL. Поиск проходит по этой цепочке зависимостей.

```python
from pathlib import Path

from coreref.api.records import LocalRecord, Ref
from coreref.tools.manifest import ManifestFile

rtl_project = ManifestFile("path/to/rtl/dependencies.yaml")
rtl = rtl_project.publish(catalog)
lib_lef = LocalRecord(
    Ref("soc.cpu.be.lib-lef/1.0"),
    files={"cpu.lib": Path("out/cpu.lib"), "cpu.lef": Path("out/cpu.lef")},
)
result = catalog.publish(lib_lef, dependencies=(rtl.ref,))
```

Если артефакты лежат на NFS, flow может сохранить ссылки в `payload` и прочитать
их через `result.payload`. Упакованные файлы доступны через `result.files`.

## Несколько результатов в одном проекте

Каждый результат имеет свой `Ref` и свои объявленные входы. Например, отчёт может
ссылаться на точный выпуск модели, а модель — на пакет с входными данными.

```python
model = catalog.publish(
    LocalRecord(Ref("demo.block.analysis.model/1.0"), files={"model.bin": Path("out/model.bin")}),
    dependencies=(Ref("demo.block.data.input/1.0"),),
)
report = catalog.publish(
    LocalRecord(
        Ref("demo.block.analysis.report/1.0"), files={"summary.json": Path("out/summary.json")}
    ),
    dependencies=(model.ref,),
)
```

Проект может хранить отдельные манифесты для модели и отчёта. У каждого YAML свой
одноимённый lockfile. Для публикации из YAML можно вызвать `manifest.publish(catalog)`.
