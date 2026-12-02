# Vectra

Vectra связывает RTL, DFT и BE одного аппаратного компонента, даже когда команды
работают в разных Git-репозиториях. Версию компонента задаёт RTL-пакет.
Следующие стадии наследуют эту версию и публикуют свои результаты с точными
ссылками на входы. Например, `demo.cpu/1.0` задаёт выпуск RTL, а
`demo.cpu.be.result/1.0` содержит GDS, Liberty и LEF для этого выпуска.

Conan разрешает зависимости, фиксирует ревизии в lockfile и доставляет пакеты.
Python flow запускает инструменты, выбирает представления зависимых компонентов
и передаёт готовые результаты на публикацию в CI. RTL-пакет указывает на Git-коммит.
Файлы стадий могут храниться внутри Conan-пакета или на NFS.

## Начало работы

Нужны Python 3.10+, uv и профиль Conan 2.35. Для публикации настройте Conan remote.
Установите зависимости в корне Vectra.

```sh
uv sync --frozen
```

## Списки RTL-исходников

`conanfile.py` объявляет версии внешних компонентов, а `modules.yaml` — какие
модули и файлы нужны выбранному top и таргетам. Следующий код запускается из
RTL-проекта с готовым `conan.lock`.

```python
from vectra.api.catalog import Catalog
from vectra.api.rtl import source_list

catalog = Catalog()
project = catalog.read_recipe()
sources = source_list(catalog, project, "soc_tb", targets=["SIM"])
```

Передайте `sources.files`, `sources.incdirs` и `sources.defines` инструменту.
Для физического линта `exclude_macros=True` исключает RTL макроблоков, а
`macro_artifacts()` подбирает их физические представления по точной RTL-ревизии.

- [Формат модулей, таргеты и публикация результата](docs/use-cases.md)
- [Публичный API](docs/interfaces.md)
- [Сквозной пример CPU и SoC с CLI для RTL, DFT и BE](examples/stub-flow/README.md)
- [Разработка и проверки](docs/development.md)
