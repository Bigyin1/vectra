# API для автора flow

## Подготовка входов

| Вызов | Для чего нужен |
|---|---|
| `Catalog(home=None, remote=None)` | Подключить настроенный Conan home и remote |
| `catalog.read_recipe(path)` | Загрузить `conanfile.py`. По умолчанию используется текущий каталог |
| `source_list(catalog, recipe_or_ref, top, targets=...)` | Собрать упорядоченные исходники, include-пути и defines |
| `testbench_sources(catalog, recipe, module=None, targets=...)` | Получить отдельный список исходников для одного или всех локальных testbench |
| `macro_artifacts(catalog, sources, artifact_type)` | Загрузить результаты макроблоков из списка с `exclude_macros=True` |
| `recipe.dependency_packages(catalog)` | Получить пакеты прямых входов стадии, выбранных по lockfile |

`RtlPackage(record)` даёт доступ к `metadata` опубликованного RTL. В DFT или BE
можно вызвать `rtl.sources(catalog, lockfile=recipe.lockfile)`, чтобы разрешить
исходники по lockfile потребителя. Списки возвращаются как `SourceList`.
`files` объединяет `pkg_src`, `rtl_src` и `model_src`, начиная с HDL-пакетов.

## Рецепты и публикация

- `RtlRecipe` публикует ссылку на Git-исходники. В `RtlMetadata` задаются вид
  пакета, top и таргеты. Для выпуска hard macro top и таргеты фиксированы.
- `PackageRecipe` связывает результат с входными стадиями через `upstream`.
  `requires_packages` описывает зависимости проекта или собственные входы стадии.
- `recipe.publish(catalog, record=..., dependencies=...)` публикует результат.
  Можно передать пути и метаданные в `LocalRecord` и точные ссылки на фактически
  использованные входы в `dependencies`. По умолчанию используются данные рецепта.

Держите `conan.lock` рядом с каждым публикуемым рецептом. Он фиксирует выбор
версий и recipe revisions. [Руководство для автора flow](use-cases.md)

## Каталог и ссылки

`Ref` принимает `namespace.component/version[#revision]` или
`namespace.component.team.type/version[#revision]`. Команда и тип результата
определяются flow. Суффикс `#revision` указывает Conan recipe revision.

| Вызов | Результат |
|---|---|
| `catalog.info(ref)` | Метаданные |
| `catalog.get(ref)` | Метаданные и файлы |
| `catalog.get_with_sources(ref)` | Метаданные, файлы и Git checkout |
| `catalog.search_refs(query)` | Точные ссылки без загрузки рецептов |
| `catalog.search(query)` | Метаданные найденных пакетов |

`SearchQuery` фильтрует по полям `Ref`. Параметр `all_revisions=True` включает
историю. В загруженном `Record.files` доступны пути к файлам пакета и на NFS.
Для внешнего файла ревизия фиксирует путь, а для упакованного учитывает содержимое.

## Локальная разработка

`Workspace` управляет рабочими копиями. `add(directory)` подключает рабочий
рецепт, а `open(ref)` сначала получает Git checkout опубликованного пакета.
`remove(directory)` снимает регистрацию, `members` перечисляет копии.
Запускайте команды flow из workspace или его подкаталога. Для своего Typer CLI
установите `vectra[cli]` и подключите `vectra.tools.cli.create_workspace_app()`.
