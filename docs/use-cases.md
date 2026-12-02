# Построение flow с Vectra

Для своего flow определите, что передают друг другу команды. Например, RTL
публикует ссылку на исходники, синтез выпускает netlist, а физическая реализация
использует его вместе с технологическими данными. У каждой публикуемой стадии
свой `conanfile.py`. Код запуска инструментов живёт в вашем
Python-пакете и доступен через его CLI.

## Описать RTL-компонент

В рецепте Conan задайте версию компонента и доступные внешние пакеты. Для макроблока
укажите top и таргеты, с которыми будет выпущено его физическое представление.

```python
# conanfile.py в корне RTL-репозитория
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Recipe(RtlRecipe):
    name = "acme.counter"
    version = "1.0"
    stage = "rtl"
    requires_packages = ("acme.stdlib/1.0",)
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="counter", targets=("SYNTH",))
```

Модульный YAML выбирает исходники и объявляет связи между модулями. Нужные
компоненты из `requires_packages` импортируются по имени.

```yaml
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

В проекте может быть несколько `modules.yml`, `module.yaml` и их вариантов
с другим расширением. Имена модулей уникальны в пределах проекта.
Относительные пути и glob отсчитываются от каждого YAML-файла и остаются
в пределах компонента. Абсолютные пути и glob читаются на машине запуска. В `when`
доступны имена таргетов, скобки и операторы `and`, `or`, `not`.
Для импорта извне модуль должен иметь `exported: true`. Локальные модули
наследуют таргеты. Внешние используют значения пакета или `targets` из импорта. Для soft IP `targets: []` явно выбирает пустой набор.
У одного модуля в графе должен получиться один набор таргетов.
Для автодополнения положите схему рядом с YAML и добавьте комментарий
`# $schema: ./modules.schema.json`. [JSON Schema](../schemas/modules.schema.json)

## Собрать входы инструмента

Из корня RTL-репозитория прочитайте рецепт и выберите модуль и таргеты.
Полученные `files`, `incdirs` и `defines` передайте линтеру или симулятору.

```python
from vectra.api.catalog import Catalog
from vectra.api.rtl import macro_artifacts, source_list

catalog = Catalog()
project = catalog.read_recipe()
simulation = source_list(catalog, project, "counter", targets=["SIM"])
physical = source_list(catalog, project, "counter", exclude_macros=True)
layouts = macro_artifacts(catalog, physical, "result")
```

Физический линт запускается из RTL CLI. При построении его списка обход
останавливается на макроблоках. Общий RTL остаётся, если до него ведёт
другая ветвь. Из `layouts` RTL-команда получает LIB и LEF.
Имя типа `result` выбирает ваш flow. Vectra проверяет связь пакета артефактов
с точной RTL-ревизией. Для запуска одного или всех testbench используйте
`testbench_sources()` и пометьте соответствующие модули как `testbench: true`.

## Подключить техлибу и готовую память

У техлибы и каждой конфигурации SRAM свой главный пакет. Для публикации
используйте `RtlRecipe` с `track_sources = False` и `RtlMetadata` с видом
`ComponentKind.TECHLIB` или `ComponentKind.COMPILED_MEMORY`. Добавьте в пакет
`rtl/modules.yml` с экспортируемыми моделями и положите туда же RTL-файлы
или укажите абсолютные пути к ним на NFS.

```yaml
modules:
  stdcells:
    exported: true
    rtl_src: ['/nfs/tech/1.0/stdcells.sv']
```

Проект-потребитель объявляет техлибу и память в `requires_packages` своего
RTL-рецепта. В `modules.yml` он импортирует `stdcells` или top SRAM через
`deps.external`. Публикация главного пакета закрепляет ревизии этих зависимостей
по его `conan.lock`.

Если стадии синтеза и трассировки используют ту же техлибу, её берут из выпуска
RTL. Получите точный `rtl_ref` из `primary_ref` опубликованного upstream-пакета.
В рецепте стадии укажите её предыдущие стадии в `upstream` и собственные
входы, например Tcl-скрипты, в `requires_packages`.

```python
from vectra.api.records import ComponentKind
from vectra.api.rtl import RtlPackage

rtl = RtlPackage(catalog.info(rtl_ref))
techlibs = rtl.dependencies(catalog, kind=ComponentKind.TECHLIB, lockfile=recipe.lockfile)
liberty = tuple(library.files["techlib.lib"] for library in techlibs)
```

`techlib.lib` — имя файла в пакете техлибы. Физические представления можно
хранить рядом с моделью на NFS. Чтобы путь был доступен в `Record.files`,
добавьте абсолютный путь в `LocalRecord.files` и имя файла в `external_names`.
Для нового выпуска выделите свой NFS-каталог, чтобы ранее опубликованный путь
продолжал указывать на те же файлы.

В stub-flow готовые классы рецептов задают стандартные пути к файлам техлибы
и SRAM. [Рецепты техлибы и SRAM](stub-flow.md#рецепты-техлибы-и-sram)

## Выпустить пакет стадии

Рецепт синтеза объявляет RTL в `upstream` и служебные входы в
`requires_packages`. Версия результата наследуется от первого upstream-пакета.

```python
# conanfile.py в каталоге стадии synth
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref


class Recipe(PackageRecipe):
    name = "acme.counter.be.netlist"
    stage = "synth"
    upstream = {"rtl": Ref("acme.counter/1.0")}
    requires_packages = ("acme.synth-scripts/1.0",)
```

После публикации входов создайте и закоммитьте `conan.lock` из каталога рецепта.
То же правило применяется к RTL. Для его выпуска CI вызывает
`catalog.read_recipe().publish(catalog)` из RTL-репозитория с доступным
Git upstream. Vectra должна быть установлена в
Python-окружении Conan вместе с пакетами, которые импортируют рецепты.

```sh
conan lock create . --lockfile="" --lockfile-out=conan.lock --update
```

Команда вашего CLI может вызывать такую функцию. `run_tool` запускает выбранный
инструмент и возвращает путь к netlist. Стадия сама выбирает этот путь.

```python
from collections.abc import Callable
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.records import Record, Ref
from vectra.api.rtl import RtlPackage, SourceList


def publish_synthesis(
    catalog: Catalog,
    recipe_file: Path,
    run_tool: Callable[[SourceList, Path], Path],
) -> Record:
    recipe = catalog.read_recipe(recipe_file)
    inputs = recipe.dependency_packages(catalog)
    upstream = recipe.upstream["rtl"]
    rtl_ref = upstream if isinstance(upstream, Ref) else Ref(upstream)
    sources = RtlPackage(inputs[rtl_ref]).sources(catalog, lockfile=recipe.lockfile)
    script = inputs[Ref("acme.synth-scripts/1.0")].files["synth.tcl"]

    result = recipe.record
    result.files = {"netlist.v": run_tool(sources, script)}
    return recipe.publish(catalog, record=result)
```

Стадия-потребитель объявляет `acme.counter.be.netlist/1.0` в своём `upstream` и
получает `netlist.v` через `Record.files`. Если известна точная ссылка на
главный пакет, flow может получить опубликованный netlist через
`catalog.get_result(primary_ref, "netlist")`. Для файла на NFS передайте абсолютный
путь и добавьте его имя в `LocalRecord.external_names`. Чтение через
`Record.files` работает одинаково для обоих вариантов хранения.

Реализацию с отдельными CLI команд RTL, DFT и BE можно посмотреть в репозитории.
[Экспериментальный stub-flow](stub-flow.md)
