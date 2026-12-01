# Публичный API

## Основная идея

Каталог хранит представления аппаратных компонентов, например RTL, DFT и BE LIB/LEF,
а также самостоятельные пакеты, например библиотеки. Поля `Ref` задают адрес
пакета и позволяют найти другие представления того же компонента.

```text
namespace.component.view.type/version[#revision]
namespace.component/version[#revision]
```

| Поле | Смысл | Пример |
|---|---|---|
| `namespace` | Пространство имён, обычно проект | `soc` |
| `component` | Имя компонента или самостоятельного пакета | `cpu`, `stdlib` |
| `view` | Представление компонента | `rtl`, `dft`, `be` |
| `type` | Вариант внутри представления | `default`, `output`, `scan`, `lib-lef` |
| `version` | Версия пакета | `1.0` |
| `revision` | Необязательная точная recipe revision Conan | Вычисляется по содержимому |

Например, `soc.cpu.rtl.default/1.0` и `soc.cpu.be.lib-lef/4.0` относятся к одному
компоненту и имеют независимые версии. По namespace/component находят
кандидатов нужного view/type. Соответствие конкретному RTL подтверждают зависимости
с точной revision или метаданные приложения. Само совпадение полей не гарантирует совместимость.
Значения view/type и смысл зависимостей определяет flow; специальных типов рёбер в SDK нет.

## Основные возможности

- **Формат проекта.** Готовый `ManifestFile` читает рекомендуемый manifest.yml; приложение
  может выбрать свой формат и создать `LocalRecord` и набор зависимостей. Файл может содержать часть зависимостей; остальные
  приложение добавляет по результатам поиска или других правил. Рецепты Conan SDK создаёт сам.
- **Публикация и поиск.** Один пакет объединяет JSON payload, упакованные файлы и
  необязательные Git-исходники через SCM. Поиск работает по полям Ref; внешние пути,
  например NFS, приложение может хранить в payload.
- **Работа с деревом в Python.** Graph разрешает локальный неопубликованный проект
  или опубликованный пакет, предоставляет связи и порядок обхода. Метаданные можно
  читать отдельно от получения файлов и исходников; получить можно всё дерево или выбранные узлы.
- **Фиксация выбора.** Проектный lockfile сохраняет версии/revisions для последующих
  разрешений. Уже созданный Graph использует свой снимок выбора при получении пакетов.
- **Совместная разработка зависимостей.** Workspace получает SCM-зависимости
  в рабочие Git-копии или подключает существующие проекты с manifest.yml без Git и публикации.
  Conan автоматически подставляет рабочие копии в Graph из текущей директории;
  регистрации хранит Conan в conanws.yml. Локальные artifacts могут быть ещё не созданы.

## Связи классов

```mermaid
classDiagram
    Catalog ..> Record : info / get
    Graph --> Catalog : операции Conan
    Graph o-- LocalRecord : локальный корень
    Graph o-- Record : опубликованные узлы
    LocalRecord --> Ref : координаты
    Record --> Ref : координаты
    InstalledRecord --|> Record
```

Стрелка зависимости в данных графа направлена от потребителя к требуемому пакету.

## Ref и поиск

`Ref(reference)` — самостоятельные координаты без каталога и операций Conan.
Один Ref можно передать любому Catalog; создание и сравнение Ref не выполняют I/O.
В короткой форме `shared.stdlib/2.0` или `foundry.techlib-n5/3.2` свойства `view`
и `type` равны `None`, а `to_dict()` не добавляет эти ключи. Полная форма всегда
содержит оба поля. Имя состоит из двух или четырёх сегментов, разделённых точками.
Подчёркивания и дефисы входят в сегменты. Версия отделена знаком `/`, revision — `#`.
Старый формат с `subcomponent` требует нового адреса для такого пакета.

| Класс | Основные операции |
|---|---|
| `Catalog(home=None, *, remote=None, timeout=60)` | Настройки клиента; обычно достаточно `Catalog()` |
| `catalog.search(query, *, all_revisions=False)` | Метаданные `tuple[Record, ...]` |
| `catalog.search_refs(query, *, all_revisions=False)` | `tuple[Ref, ...]` без загрузки рецептов и payload |
| `catalog.publish(record, *, dependencies=(), lockfile=None)` | Один `LocalRecord` → `InstalledRecord`; также принимает готовый локальный `Graph` |
| `Ref.from_fields(namespace, component, view=None, type=None, version=None, *, revision=None)` | Создание из отдельных координат. `version` обязателен, для короткой формы передайте его по имени |
| `catalog.info(ref)` | Метаданные `Record` |
| `catalog.get(ref)` / `catalog.get_with_sources(ref)` | Файлы пакета / файлы и Git-исходники как `InstalledRecord` |
| `Graph(catalog, ref, *, lockfile=None)` | Полный граф пакета из реестра или editable из workspace |

`SearchQuery` задаёт точные фильтры `namespace`, `component`, `view`, `type`,
`version` и `revision`. `None` пропускает фильтр. Поиск по namespace или component
может вернуть пакеты обеих форм. Фильтр по `view` или `type` выбирает представления.
`SearchQuery.for_component(ref, *, view=None, type=None, version=None, revision=None)`
сохраняет namespace и component, а версию и revision выбирает независимо.
`matches_ref` и `matches` проверяют уже полученные ссылки и записи.
Фильтры зависимостей задаются в Graph.

`query` обязателен; поиск без ограничений — `catalog.search(SearchQuery())`.

## Версии зависимостей

Каждая зависимость задаётся через `Ref` с конкретной версией, например `shared.stdlib/1.2`.
Если CPU требует `shared.stdlib/1.2`, а DMA требует `shared.stdlib/1.3`, Conan сообщит
о конфликте при сборке общего графа SoC. Рецепт сохраняет объявленные версии.
`#revision` можно указать, чтобы закрепить конкретный рецепт в самом объявлении.
Выбранные Conan ревизии доступны в `graph.requirements` и в lockfile проекта.

## Ревизии

У одной версии пакета может быть несколько recipe revisions Conan (RREV).
`Ref.revision` задаёт RREV; ревизии бинарных пакетов (PREV) в Ref не представлены.

| Ссылка | Значение |
|---|---|
| `soc.cpu.rtl.default/1.0` | Версия без закрепления revision; обычный способ задать зависимость |
| `soc.cpu.rtl.default/1.0#<RREV>` | Конкретная revision этой версии; вместо `<RREV>` подставляется её хеш |

При самостоятельном info/get незакреплённый Ref выбирает последнюю revision средствами
Conan. Полученные из каталога Record и опубликованные узлы Graph содержат точные Ref.
Revision участвует в равенстве и хеше; `without_revision()` снимает её закрепление.
Search/search_refs по умолчанию возвращают последние revisions; `all_revisions=True`
включает историю, а `SearchQuery(revision=...)` выбирает конкретную revision.

Локальный корень LocalRecord задаётся без revision. Повторный publish одной версии
разрешён: Conan вычисляет RREV по содержимому, одинаковое содержимое даёт тот же RREV.
Publish возвращает Ref опубликованной revision внутри InstalledRecord.

Graph фиксирует выбранные revisions при разрешении и продолжает получать их после
появления новых revisions на сервере. Ref без revision в методах Graph обозначает
узел этого снимка; несовпадающая явная revision отклоняется. Проектный lockfile переносит
сохранённый выбор между запусками; конфликт явного RREV с lockfile вызывает ошибку.

## Записи

| Класс | Поля и назначение |
|---|---|
| `LocalRecord(ref, payload=None, source=None, files=...)` | Рабочие данные команды: изменяемые payload, source и словарь files |
| `Record(ref, payload=None, *, file_names=(), has_source=False)` | Метаданные: Ref, JSON payload, имена файлов и наличие исходников |
| `InstalledRecord(record, *, files=None, source=None, is_editable=False)` | Метаданные и готовые пути к файлам/исходникам; обычно возвращается SDK |

`files` сопоставляет имя файла внутри пакета с локальным `Path`; по умолчанию карта пуста.
При публикации `LocalRecord.source` — рабочий Git-репозиторий: Conan фиксирует SCM-координаты.
При локальной регистрации source может быть обычной директорией.
`InstalledRecord.source` — полученный checkout или локальные исходники, либо `None`.
`sources_ready` показывает, получены ли исходники или пакет их не объявляет.
`Record` и `InstalledRecord` доступны только для чтения, включая payload и карту файлов.
Пути Conan cache используются для чтения; рабочие изменения выполняют в отдельной копии.

Payload принимает JSON или объект с `to_json() -> str` (`JSONSerializable`).
Его схему, списки RTL-файлов, NFS-пути и их проверку определяет приложение.
`LocalRecord.to_json()` подготавливает метаданные пакета;
`Record.to_dict()` предоставляет данные для вывода в CLI и пользовательской сериализации.
Метаданные скачанных пакетов читает внутренняя реализация SDK.

## Graph и Workspace

`Graph(catalog, record, *, dependencies=(), lockfile=None)` сразу
разрешает локальный `LocalRecord` или опубликованный `Ref` через явно переданный каталог.
Публиковать локальный корень не требуется. Прямые зависимости опубликованного пакета
доступны через `Graph(catalog, ref).dependencies()`.
Связи снимка можно читать через `graph.networkx.edges`.
Стандартный manifest.yml читает ManifestFile; собственные форматы и дополнительные зависимости
по-прежнему может определять приложение.

| API Graph | Результат |
|---|---|
| `record`, `records`, `requirements` | Корень, все метаданные и прямые Ref корня |
| `info(ref)` | Метаданные выбранного узла без I/O |
| `dependencies(ref=None, *, transitive=False, filters=None)` | Прямые или все зависимости без корня; транзитивные — зависимости первыми |
| `ordered_refs(root, *, stop_at=())`, `ordered_records(...)` | Обход с корнем; у stop_at не обходятся зависимости, сами узлы включены |
| `get(refs=None, *, filters=None)`, `get_with_sources(refs=None, *, filters=None)` | Пакетное получение файлов / файлов и SCM; `tuple[InstalledRecord, ...]` |
| `create_lockfile(path=None)`, `lockfile` | Сохранение выбора Conan и путь проектного lockfile |
| `networkx` | Кэшируемая топология только для чтения; `.copy()` для изменений |

Без refs получение охватывает все опубликованные узлы, зависимости первыми;
локальный корень исключён. Явный `()` означает пустую выборку.
`filters=SearchQuery(view="rtl")` выбирает узлы снимка без предварительного списка Ref
и без дополнительного поиска на сервере.
Полученные записи повторно используются в пределах Graph. Для всего дерева удобнее
один вызов Graph, чем отдельный get для каждого Ref.

Graph фиксирует зависимости и выбранные revisions, а локальный корень остаётся рабочим
LocalRecord: `graph.record is record`, переданный в конструктор. Через `record`, `records`,
`info` и `ordered_records` доступен тот же объект. Payload, source и files можно дополнить
после запуска инструмента и затем вызвать `catalog.publish(graph)` без повторного разрешения.
Payload сериализуется при публикации, а не при разрешении графа.
Координаты корня и состав зависимостей меняют через новый Graph; старый результат
разрешения автоматически не пересчитывается. Метаданные опубликованных узлов остаются
только для чтения.
Lockfile принадлежит проекту и используется при разрешении. SDK сохраняет его средствами
Conan, не разбирая JSON. Если переданного пути ещё нет, Graph разрешает зависимости
без lockfile и запоминает этот путь для последующего `create_lockfile()` без аргумента.
Существующий некорректный файл вызывает ошибку; он не игнорируется.
Разрешение само по себе не записывает lockfile:
`create_lockfile(path)` явно создаёт или перезаписывает файл снимком текущего Graph,
без повторного разрешения зависимостей. Получение файлов использует уже разрешённый выбор.
`catalog.publish(graph)` упаковывает последние данные локальной записи с выбором
версий из этого Graph. В рецепт попадают исходные объявления прямых зависимостей.
Если flow нашёл дополнительные пакеты, их можно добавить к объявлениям из манифеста.

```python
requirements = (*manifest.dependencies, found_be.ref)
final_graph = Graph(catalog, manifest.record, dependencies=requirements)
# При необходимости явно обновить проектный lockfile расширенным набором.
final_graph.create_lockfile(project_lockfile)
catalog.publish(final_graph)
```

Исходные версии сохранятся, а `found_be.ref` закрепит конкретную ревизию BE-пакета.
Чтобы закрепить все ранее выбранные прямые входы, передайте
`(*graph.requirements, found_be.ref)`. Для публикации без отдельного Graph также
доступен `catalog.publish(record, dependencies=requirements)`.

`Workspace(catalog, path="conanws.yml")` — небольшая обёртка над Conan init/add/remove.
Conan создаёт conanws.yml/conanws.py и управляет составом workspace. SDK не ведёт свой
реестр. Из текущей директории проекта Conan автоматически выбирает рабочие пакеты:
передавать workspace в Graph или Ref не нужно.

| Операция | Назначение |
|---|---|
| `init()` | Создать нативный workspace |
| `add(directory, *, record=None, dependencies=())` | Подключить готовый рецепт либо подготовить его из данных flow |
| `open(ref, *, directory=None)` | Получить Git-копию через SCM Conan и подключить её; по умолчанию рядом с проектом |
| `remove(directory)` | Убрать регистрацию, сохранив директорию и изменения |
| `members` | Прочитать Ref и пути из Conan |

Workspace не читает манифесты проекта. `add(directory)` регистрирует имеющийся рецепт;
`add(directory, record=local_record, dependencies=refs)` создаёт отсутствующий
**conanfile.py** из готовых данных flow. Для скачанной через `open` копии используются
метаданные опубликованного пакета. Существующий рецепт сохраняется. Дополнительные
record.json/conandata.yml и собственные маркеры в рабочей директории не создаются.
Сгенерированные файлы остаются untracked; SDK не меняет Git index или ignore.

`InstalledRecord.is_editable` показывает выбор Conan. У editable source указывает
в рабочую директорию, а files — на локальные пути (по умолчанию artifacts/); эти файлы
могут появиться позднее после локальной сборки. Сравнивать package/source пути для
определения editable не требуется. Revision editable-ссылок определяется Conan;
это не гарантированная revision опубликованной версии рабочей копии.

```python
from coreref.api.graph import Graph
from coreref.api.workspace import Workspace

workspace = Workspace(catalog)  # запускаем из корня проекта
workspace.add("../cpu", record=cpu_record, dependencies=cpu_dependencies)
# cpu_record и cpu_dependencies сформированы парсером конкретного flow.
# workspace.open(rtl_ref)       # либо Git-копия опубликованной зависимости
graph = Graph(catalog, rtl_ref)  # Conan уже видит зарегистрированную директорию
ready = graph.get_with_sources()
local = [record for record in ready if record.is_editable]
```

Изменение состава workspace требует нового Graph. Его метаданные — снимок,
но файлы рабочей копии остаются изменяемыми. `Catalog.cache_directory` возвращает
реальное хранилище пакетов, включая настройку core.cache:storage_path.
Ошибки: `CatalogError` — общий сбой, `NotFound` — отсутствие пакета,
`Conflict` — конфликт зависимостей, `InvalidPackage` — неверное описание/содержимое.
Ошибки Conan переводятся в сообщения SDK; исходное исключение доступно через `__cause__`.
Профили, remote и доступ к Git настраиваются заранее. Publish требует сервер.

## Готовые команды для CLI flow

Дополнение `coreref[cli]` предоставляет группу Typer для workspace: `init`, `add`, `open`, `remove`, `list`. Её можно подключить к CLI любого flow без собственного разбора Ref и обработки
ошибок workspace. Каталог создаётся только при выполнении команды; справка не обращается
к Conan.

```python
import typer
from coreref.tools.cli import create_workspace_app

app = typer.Typer()
app.add_typer(create_workspace_app(), name="workspace")
```

```sh
flow workspace open soc.cpu.rtl.default/1.0 --project-dir ./project
flow workspace add ../existing-cpu --project-dir ./project
flow workspace list --project-dir ./project
flow workspace remove ../existing-cpu --project-dir ./project
```

Готовая команда `add DIRECTORY` из tools читает `DIRECTORY/manifest.yml`, если рецепта ещё нет:
достаточно валидного YAML с `ref`. Класс Workspace от этого формата не зависит.
`dependencies`, `files` и `payload` необязательны; пути считаются от директории YAML.
Для Python-надстройки это `ManifestFile(path).add_to_workspace(workspace)`.
Рецепт читает выбранный YAML при следующих вызовах Conan, поэтому его изменения
подхватываются без повторной регистрации. Файл может называться произвольно. Например:

```yaml
ref: soc.cpu.rtl.default/1.0
dependencies:
  - soc.util.rtl.default/1.0
```

`open --directory` задаёт точную директорию Git-копии. По умолчанию
она располагается рядом с проектом. Допускается точный Ref с `#revision`.
`list` выводит координаты и пути Conan, `remove` сохраняет рабочую копию.
Инициализация workspace происходит автоматически при `add`/`open`.
Пустой `list` ничего не создаёт.

По умолчанию используются стандартные настройки Conan, включая `CONAN_HOME`.
Для настроек из приложения передайте фабрику: например,
`create_workspace_app(catalog_factory=lambda: catalog)`, где `catalog` создан самим flow.
Разные подключения не разделяют состояние CLI.

Для собственного формата flow формирует Graph и его lockfile сам. Для стандартного
manifest.yml ниже описана отдельная готовая группа команд.

## Стандартный manifest.yml

`ManifestFile(path="manifest.yml")` — необязательный адаптер файла к LocalRecord и Graph.
Чтение, редактирование, сохранение YAML и подготовка записей не требуют Catalog
и не инициализируют Conan. Каталог передают явно только для разрешения графа и lockfile.
Формат общий для разных представлений; конкретные flow могут полностью заменить его.

```yaml
ref: soc.top.rtl.default/1.0
dependencies:
  - soc.cpu.rtl.default/1.0
  - soc.gpio.rtl.default/2.0#exact-revision
  - shared.stdlib/1.2
  - foundry.techlib-n5/3.2
```

Обязателен только `ref` с конкретной версией без собственной revision.
`dependencies` принимает `Ref` с конкретными версиями. `files` и `payload` необязательны.
Пути в `files` считаются от директории YAML и сопоставляют имя внутри пакета
локальному файлу. Поля `source` в YAML нет. `manifest.record.source` по умолчанию указывает на директорию манифеста — корень проекта
и Git-репозитория. Для обычного RTL-проекта задавать его вручную не требуется.
Манифест из Git доступен вместе с исходниками через `get_with_sources()`. Чтобы YAML
был доступен через обычный `get()`, flow явно добавляет его в файлы пакета, например
`manifest.record.files[manifest.path.name] = manifest.path`. Conan разрешает зависимости
опубликованного пакета по его рецепту. При публикации пакета без SCM flow явно устанавливает
`manifest.record.source = None`.
Манифест читается один раз и содержит одну рабочую запись. Изменения в `record.payload`
и `record.files` видны последующему `resolve(catalog)` и публикации. Файлы задаются как
локальные Path; `save()` сохраняет их относительные пути в YAML. Исходники в YAML не записываются.
Сохранение всегда явное: изменения записи и `add/remove` не меняют файл до `save()`.
Прямых полей payload/files поверх record нет — рабочее состояние хранится в одном месте.
Для обычного SCM-репозитория отдельный JSON payload обычно не нужен:
описание исходников хранится в самом репозитории. В других пакетах payload может содержать
дополнительные метаданные по правилам flow, например внешние пути к LIB/LEF.
Принимаются файлы `.yaml` и `.yml`. Pydantic проверяет типы полей и запрещает неизвестные
поля; повторные объявления одного имени пакета отклоняются. YAML читает стандартный
SafeLoader: при повторении ключа сохраняется последнее значение. Зависимости разрешает Conan.

| API ManifestFile | Результат |
|---|---|
| `create(ref, path="manifest.yml")` | Создать файл, отказавшись от перезаписи существующего |
| `record`, `dependencies` | Одна изменяемая LocalRecord и текущие прямые зависимости (`Ref`) |
| `add_to_workspace(workspace)` | Подготовить YAML-рецепт и зарегистрировать директорию |
| `resolve(catalog, *, update=False)` | Разрешить зависимости с текущей рабочей записью и существующим lockfile |
| `create_lockfile(catalog)` | Заново разрешить текущие объявления без старого lockfile и сохранить выбор |
| `add(ref)`, `remove(ref)`, `save()` | Изменить прямые зависимости и явно сохранить YAML |
| `path`, `lockfile` | Пути YAML и одноимённого `.lock`, например model.yaml → model.lock |

`add` заменяет объявление того же имени пакета, включая его версию/revision.
`remove` сравнивает логические координаты `Ref`.
Если указан `#revision`, он тоже должен совпасть.
Редактирование через `save` записывает канонический YAML: комментарии и оформление не сохраняются.
Чтение, resolve и install исходный YAML не меняют. Save напрямую перезаписывает YAML
стандартными средствами Python. Init не перезаписывает существующий файл;
ссылки lockfile на сам манифест отклоняются.

Для подключения команд установите `coreref[cli]` и включите нужные группы
в CLI своего flow. Ниже `flow` — имя приложения, подключившего группу `deps`:

```sh
flow deps init soc.top.rtl.default/1.0
flow deps add soc.cpu.rtl.default/1.0
flow deps add shared.stdlib/1.2
flow deps list
flow deps lock
flow deps install
```

`install` получает файлы и Git-исходники всего дерева одной пакетной установкой,
показывает точные Ref и локальные пути в JSON. `--no-sources` оставляет получение файлов.
Локальный корень не устанавливается: он уже доступен в проекте.
`install` учитывает существующий lockfile, не создаёт и не обновляет его.
После изменения объявлений или для выбора новых revisions вызывают `lock` отдельно.
Любая команда `deps` принимает `--file`/`-f`; несколько YAML в одном проекте имеют
отдельные lockfile. Для удаления объявления используется `deps remove REF`.

Группы подключаются независимо; CoreRef не устанавливает отдельную точку входа CLI:

```python
import typer
from coreref.tools.cli import create_deps_app

app = typer.Typer()
app.add_typer(create_deps_app(), name="deps")
```

Фабрика `catalog_factory` вызывается только для `lock` и `install`;
`init/add/remove/list` работают с YAML без каталога.
Готовые команды используют только зависимости из YAML. Если flow добавляет найденные
пакеты программно, он формирует итоговый Graph и его lockfile своим кодом.
`ManifestFile.record` и `dependencies` для этого можно использовать независимо от `resolve`.

Ошибка клонирования или регистрации возвращается как ошибка SDK с исходной причиной.
SDK не удаляет рабочие директории при сбое: неполную копию можно проверить и убрать вручную.

Неверные поля `SearchQuery` отклоняются при создании с `InvalidPackage`.
Корректный запрос без совпадений возвращает пустой результат. Неизвестные Ref,
несовпадающие revisions и некорректные `stop_at` в методах Graph также дают
`InvalidPackage`, включая `ordered_refs()` и `ordered_records()`.
