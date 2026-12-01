# Примеры использования

## Симуляция и физический линт одного RTL-проекта

Манифест задаёт версии зависимостей. Модульные YAML-файлы задают, какие модули этих
пакетов нужны для выбранного top и таргетов. Локальный рецепт использует соседний `conan.lock`, если он уже создан.

```python
from vectra.api.catalog import Catalog
from vectra.api.rtl import macro_artifacts, source_list

catalog = Catalog()
project = catalog.read_recipe("conanfile.py")

sim = source_list(catalog, project, "soc_tb", targets=["SIM"])
# Передать sim.files, sim.incdirs и sim.defines в симулятор.

lint = source_list(catalog, project, "soc", exclude_macros=True)
abstracts = macro_artifacts(catalog, lint, "result")
lef_files = [
    path for artifact in abstracts for path in artifact.files.values() if path.suffix == ".lef"
]
# Передать lint.files, lint.incdirs, lint.defines и LEF/Liberty в линтер.
```

Source list для симуляции включает поведенческий RTL зависимых макроблоков. Для
физического линта каждая такая ветвь останавливается на макроблоке. Общая
библиотека остаётся, если к ней ведёт ещё один импорт из выбранного модуля.

Чтобы взять опубликованный RTL как корень, передайте его `Ref` вместо `project`.
Чтобы пересчитать и сохранить выбор ревизий для локального проекта, запустите
`conan lock create . --lockfile-out=conan.lock` в директории рецепта. Для регистрации рабочей копии зависимости
используйте [Workspace](interfaces.md#workspace). Следующий вызов `source_list`
увидит её через текущее окружение Conan.

## Публикация результата стадии

CI публикует RTL и результат физической реализации макроблока под одной версией.
Пример использует точный `Ref` RTL, от которого построен результат.
Если физическая стадия использует netlist, её пакет может ссылаться на него,
а пакет netlist — на RTL. Поиск проходит по этой цепочке зависимостей.

```python
from pathlib import Path

from vectra.api.records import LocalRecord, Ref

rtl_project = catalog.read_recipe("rtl/conanfile.py")
rtl = rtl_project.publish(catalog)
backend_result = LocalRecord(
    Ref("soc.cpu.be.result/1.0"),
    files={
        "cpu.gds": Path("out/cpu.gds"),
        "cpu.lib": Path("out/cpu.lib"),
        "cpu.lef": Path("out/cpu.lef"),
        "routed.v": Path("out/routed.v"),
    },
)
route = catalog.read_recipe("backend/route/conanfile.py")
result = route.publish(catalog, record=backend_result, dependencies=(rtl.ref,))
```

Для GDS на NFS передайте его абсолютный путь в `files["cpu.gds"]` при
создании `LocalRecord` и отметьте `external_names=frozenset({"cpu.gds"})`.
Потребитель в обоих случаях получает путь через `result.files["cpu.gds"]`.

## Несколько результатов в одном проекте

Каждый результат имеет свой `Ref` и свои объявленные входы. Например, отчёт может
ссылаться на точный выпуск модели, а модель — на пакет с входными данными.

```python
model_recipe = catalog.read_recipe("analysis/model/conanfile.py")
model = model_recipe.publish(catalog)

report_recipe = catalog.read_recipe("analysis/report/conanfile.py")
report = report_recipe.publish(catalog, dependencies=(model.ref,))
```

Директории модели и отчёта содержат свои `conanfile.py` и `conan.lock`.
