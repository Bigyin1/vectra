# Публичный API

## Вызовы flow

Рецепты объявляются в `conanfile.py`. `RtlRecipe` задаёт версию RTL и при
необходимости `RtlMetadata` с типом компонента, top и таргетами.
`PackageRecipe` описывает результат стадии. В `upstream` перечислены входные
стадии. Если версия результата опущена, она наследуется от первого входа.
`requires_packages` задаёт зависимости с точными версиями.

| Вызов | Назначение |
|---|---|
| `Catalog().read_recipe(path)` | Прочитать рецепт рабочего проекта |
| `source_list(catalog, project, top, targets=...)` | Получить исходники из рабочего рецепта или опубликованного `Ref` |
| `testbench_sources(catalog, project, module=None, targets=...)` | Получить отдельный список для выбранного или каждого локального testbench |
| `macro_artifacts(catalog, sources, artifact_type)` | Скачать результаты макроблоков нужного типа, связанные с точным RTL |
| `recipe.dependency_packages(catalog)` | Получить файлы прямых входов стадии, выбранных по lockfile |
| `recipe.publish(catalog, record=..., dependencies=...)` | Опубликовать результат из CI. По умолчанию используются данные рецепта |

`SourceList.files` содержит упорядоченные пути, начиная с HDL-пакетов.
В `incdirs` и `defines` доступны параметры компиляции. `exclude_macros=True`
останавливает обход на макроблоках. Общий RTL остаётся, если он достижим по
другой ветви. При нескольких результатах с одной и той же RTL-ревизией
`macro_artifacts()` сообщает о конфликте. Для опубликованного RTL `RtlPackage.metadata` даёт конфигурацию,
а `RtlPackage.sources(..., lockfile=...)` позволяет выбрать lockfile потребителя.

При разрешении рабочего рецепта и публикации рядом с `conanfile.py` должен быть
`conan.lock`. Создайте его в каталоге рецепта и добавьте в Git.

```sh
conan lock create . --lockfile="" --lockfile-out=conan.lock --update
```

Опубликованный рецепт загружает Conan. Vectra и Python-пакеты, которые
импортирует рецепт, должны быть установлены в его окружении у издателя и
потребителя.

## Координаты и получение пакетов

`Ref` принимает `namespace.component/version[#revision]` или
`namespace.component.team.type/version[#revision]`. `team` и `type` задаёт flow.
`#revision` закрепляет recipe revision (RREV). Lockfile фиксирует выбранные
версии и RREV.

| Вызов | Результат |
|---|---|
| `catalog.info(ref)` | Метаданные |
| `catalog.get(ref)` | Метаданные и файлы |
| `catalog.get_with_sources(ref)` | То же вместе с Git-исходниками |
| `catalog.search_refs(query)` | Точные ссылки без загрузки рецептов |
| `catalog.search(query)` | Метаданные пакетов по тому же фильтру |

`SearchQuery` фильтрует по полям `Ref`. Передайте `all_revisions=True` в поиск,
чтобы включить историю. У `Record` есть `ref`, `payload` и `file_names`.
После загрузки `files` содержит пути к файлам пакета и на NFS, а `source` —
путь к checkout, если он получен.

Flow передаёт пути к своим результатам в `LocalRecord.files`. Для имён в
`external_names` Conan сохраняет абсолютный путь. Такая ревизия фиксирует путь
к внешнему файлу. Для остальных файлов ревизия учитывает их содержимое.
`Catalog.publish()` принимает рецепт и `LocalRecord` напрямую.

## Workspace

`Workspace` управляет рабочими копиями Conan. `add(directory)` подключает
локальный проект, `open(ref)` получает его Git-исходники и подключает их,
`remove(directory)` убирает регистрацию, а `members` перечисляет копии.
Команды сборки запускаются из workspace или его подкаталога. Для своего Typer
CLI установите `vectra[cli]` и подключите `vectra.tools.cli.create_workspace_app()`.

См. [примеры настройки модулей и публикации](use-cases.md).
