# Публичный API

## Координаты и каталог

`Ref` описывает пакет с конкретной версией. Поддерживаются две формы.

```text
namespace.component/version[#revision]
namespace.component.team.type/version[#revision]
```

В короткой форме `team` и `type` равны `None`. В длинной форме они задают
команду-владельца и тип результата.
Например, `soc.cpu/1.0` может обозначать RTL, а `soc.cpu.be.lib-lef/1.0` —
физические абстракции того же выпуска. Значения `team` и `type` определяет flow.
`#revision` закрепляет recipe revision Conan (RREV). Lockfile сохраняет выбранные
версии и RREV для последующих операций.

| Операция | Результат |
|---|---|
| `Catalog(home=None, *, remote=None, timeout=60)` | Клиент с настроенным профилем, кэшем и реестром |
| `catalog.info(ref)` | Метаданные пакета без установки файлов |
| `catalog.get(ref)` | Метаданные и файлы пакета |
| `catalog.get_with_sources(ref)` | Метаданные, файлы и SCM-исходники |
| `catalog.publish(record, *, dependencies=(), lockfile=None)` | Публикация одного `LocalRecord`. Возвращает `Record` с точным `Ref` |
| `catalog.search(query, *, all_revisions=False)` | Метаданные пакетов, соответствующих фильтру |
| `catalog.search_refs(query, *, all_revisions=False)` | Ссылки по тому же фильтру без загрузки рецептов |

`SearchQuery` фильтрует по точным значениям `namespace`, `component`, `team`, `type`,
`version` и `revision`. `None` пропускает поле. `SearchQuery.for_component(ref, ...)`
берёт `namespace` и `component` из `ref`. Остальные поля можно задать отдельно.
Запрос без совпадений возвращает пустой результат. Создание `Ref` и `SearchQuery`
не обращается к кэшу или реестру.

Каждая зависимость задаётся с конкретной версией, например `shared.stdlib/1.2`.
Если CPU требует `shared.stdlib/1.2`, а DMA требует `shared.stdlib/1.3`, Conan
сообщит о конфликте при разрешении SoC. Рецепт сохраняет объявленные зависимости.

## Записи пакетов

`LocalRecord(ref, payload=None, source=None, files={...})` — вход для публикации.
`source` задаёт корень Git, а `files` сопоставляет публикуемые имена локальным файлам.
Vectra сохраняет SCM-координаты в Conan и упаковывает объявленные файлы. JSON `payload`
может содержать дополнительные метаданные, например ссылки на NFS.

`Record` — результат `info`, `get`, `get_with_sources` и `publish`. Метаданные
доступны через `ref`, `payload`, `file_names` и `has_source`. Когда получены файлы,
`files` содержит их локальные пути. `source` содержит доступный checkout или `None`.
`is_editable` сообщает, что Conan подставил рабочую директорию. `to_dict()` добавляет
локальные пути, когда содержимое получено. Метаданные и пути доступны для чтения.

## RTL source list и артефакты макроблоков

```python
from vectra.api.rtl import macro_artifacts, source_list
from vectra.tools.manifest import ManifestFile

project = ManifestFile("manifest.yml")
for_sim = source_list(catalog, project, "soc_tb", targets=["SIM"])
for_lint = source_list(catalog, project, "soc", exclude_macros=True)
for macro in macro_artifacts(catalog, for_lint, "lib-lef"):
    print(macro.ref, macro.files, macro.payload)
```

Для опубликованного RTL используйте `RtlPackage(catalog.info(ref))` из `vectra.api.rtl`.
Через `metadata` доступны тип пакета, верхний модуль и таргеты. Метод
`rtl.sources(catalog, module, targets=..., exclude_macros=True)` разрешает список
для точной ревизии пакета. Эту же ревизию можно передать в `source_list` напрямую.

У `SourceList` есть
`pkg_src`, `rtl_src`, `model_src`, `incdirs`, `defines`, объединённый список `files`
и ссылки `macros` на точные выпуски зависимостей. При `exclude_macros=True` SDK
останавливает обход на границе каждого макроблока. Модули из общих библиотек
остаются в списке, если достижимы через другой импорт.

`macro_artifacts` подбирает артефакт по типу, версии компонента и зависимости
от того же RTL-пакета. При отсутствии подходящего пакета возвращается `NotFound`,
при нескольких подходящих пакетах — `Conflict`. Получить можно разные типы,
например `lib-lef` и `gds`. Файлы запрошенного пакета скачиваются отдельно, а ссылки
на внешнее хранилище доступны через `Record.payload`.

Описания модулей, таргетов и внешних импортов см. в [README](../README.md#списки-rtl-исходников).

## Манифест в рецепте Conan

`RtlRecipe` и `PackageRecipe` из `vectra.api.recipes` — базовые классы для проектов
со своим `conanfile.py`. Поля класса задают метаданные и входы пакета.

| Поле | Назначение |
|---|---|
| `name`, `version` | Координаты Conan. Downstream-рецепт может унаследовать версию от первого входа в `upstream` |
| `stage`, `upstream` | Имя стадии и ссылки на пакеты её предыдущих стадий |
| `requires_packages` | Остальные прямые зависимости с конкретными версиями |
| `artifacts`, `payload` | Публикуемые имена и пути к файлам, дополнительные JSON-метаданные |
| `rtl` | Типизированная конфигурация RTL в `RtlRecipe`. Исходники берутся из Git |

`catalog.read_recipe(path)` загружает рецепт через Conan. Его можно передать в
`source_list` или опубликовать через `recipe.publish(catalog)`. Flow также может
передать подготовленную запись и точные зависимости, выбранные при запуске стадии.
Файл `conan.lock` рядом с рецептом используется при разрешении и публикации.
При работе в workspace Conan использует рецепт рабочей копии. Опубликованный
`conanfile.py` наследуется от Vectra, поэтому Vectra должна быть установлена в
Python-окружении Conan на машинах издателя и потребителей.

## Манифест проекта в YAML

```yaml
ref: soc.top.rtl.default/1.0
dependencies:
  - soc.cpu/1.0
  - shared.stdlib/1.2
files:
  report.json: out/report.json
payload:
  owner: rtl
```

Обязателен `ref` с конкретной версией. Пути в `files` считаются от каталога YAML.
Из этой же директории Vectra по умолчанию берёт Git-исходники. Для артефакта без SCM
flow может установить `project.record.source = None`. Секция `rtl` задаёт метаданные
soft IP или hard macro и входит в `payload.rtl` публикуемого пакета.

| Операция `ManifestFile` | Результат |
|---|---|
| `ManifestFile(path="manifest.yml")` | Прочитать YAML и подготовить одну рабочую запись |
| `create(ref, path="manifest.yml")` | Создать манифест, сохранив существующие файлы |
| `record`, `dependencies` | Рабочий `LocalRecord` и прямые ссылки `Ref` |
| `path`, `lockfile` | Путь YAML и одноимённого `.lock` |
| `add(ref)`, `remove(ref)`, `save()` | Изменить объявления и явно сохранить YAML |
| `create_lockfile(catalog)` | Зафиксировать актуальное разрешение Conan |
| `publish(catalog)` | Опубликовать рабочую запись с объявленными входами и имеющимся lockfile |
| `add_to_workspace(workspace)` | Подготовить YAML-рецепт для рабочей копии |

`add` заменяет объявление с тем же именем пакета, включая его версию и revision.
Для `remove` должны совпасть имя и версия, а при указанном `#revision` также ревизия.
Чтение и редактирование YAML доступны без `Catalog`. `save()` записывает канонический
YAML, исходное оформление и комментарии при этом теряются.

## Workspace

`Workspace(catalog, path="conanws.yml")` управляет рабочими копиями Conan.
Conan обнаруживает workspace по текущей директории команды.

| Операция | Результат |
|---|---|
| `init()` | Инициализировать workspace |
| `add(directory, *, record=None, dependencies=())` | Подключить готовый проект или создать для него рецепт |
| `open(ref, *, directory=None)` | Получить Git-копию опубликованного пакета и подключить её |
| `remove(directory)` | Убрать регистрацию рабочей копии |
| `members` | Получить отображение `Ref` в локальные пути |

У рабочего пакета `Record.source` указывает на рабочую директорию. Его артефакты
доступны по локальным путям и могут появиться после запуска команды сборки.

## Команды для CLI flow

Установите `vectra[cli]` и подключите готовые группы Typer.

```python
import typer
from vectra.tools.cli import create_deps_app, create_workspace_app

app = typer.Typer()
app.add_typer(create_deps_app(), name="deps")
app.add_typer(create_workspace_app(), name="workspace")
```

Группа `deps` предоставляет `init`, `add`, `remove`, `list`, `lock` и `install`.
В `--file` / `-f` указывают нужный манифест. `install` получает дерево зависимостей
с существующим lockfile и выводит JSON. Для получения файлов без Git есть
`--no-sources`. `lock` явно обновляет зафиксированный выбор.

Группа `workspace` предоставляет `init`, `add`, `open`, `remove`, `list`.
`--project-dir` задаёт корень workspace, а `open --directory` — путь для Git-копии.
У обеих групп можно передать `catalog_factory`, возвращающую настроенный `Catalog`.

Ошибки SDK представлены `CatalogError`, `NotFound`, `Conflict` и `InvalidPackage`.
Публикации необходим настроенный remote Conan.
