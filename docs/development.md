# Разработка CoreRef

Используйте Nix 2.33 или новее с включёнными `flakes` и `nix-command`.
Команда `nix develop` добавляет Typer CLI, pytest, Ruff и mypy.
`flake.lock` закрепляет всё Nix-окружение в корне репозитория.

```sh
nix flake check -L
nix flake check --all-systems --no-build
```

Первая команда собирает проверки Python, графа стадий, RTL и DFT. На Linux
она также собирает GDS и проверяет физические представления. Вторая
оценивает выходы для всех объявленных систем. Примеры лежат в `examples/`
и доступны непосредственно как цели сборки из корневого флейка.

## Проверка с независимым потребителем

```sh
nix develop --command bash tests/integration/cache.sh
```

Скрипт публикует текущий коммит во временный локальный Git-репозиторий,
создаёт отдельные checkout для издателя и потребителя, а также файловый
бинарный кэш Nix. Издатель собирает netlist в обычном store и публикует
результат в подписанный кэш. Потребитель начинает с пустым store и получает
тот же результат с `--max-jobs 0` и без удалённых сборщиков. Локальная
инфраструктура удаляется после теста.

Тот же сценарий можно прогнать с настоящим GitLab. Этот запуск поднимает
один GitLab через Docker Compose, создаёт закрытый проект, издателя и
потребителя с доступом на чтение. GitLab удаляется после проверки.

~~~sh
nix develop --command bash tests/integration/gitlab.sh
~~~

Для проверки с одним внешним GitLab укажите два URL одного выделенного
тестового репозитория. Настройте права записи для издателя и чтения для
потребителя через обычный Git credential helper или SSH. Скрипт создаёт
в репозитории отдельную ветку `coreref-cache-test.*` с тестируемым коммитом.

```sh
export COREREF_TEST_GITLAB_WRITE_URL=git@gitlab-publisher:tests/coreref.git
export COREREF_TEST_GITLAB_READ_URL=git@gitlab-consumer:tests/coreref.git
nix develop --command bash tests/integration/cache.sh
```

GitLab отвечает за публикацию исходников. Обе команды Nix работают на
хосте, а получение артефакта проверяется через отдельный Nix store.

## Лицензируемые EDA

В конфигурации стадии `siteTools` задаёт профиль площадки, имя модуля,
исполняемый файл и точную версию. Профиль `cadence-2026-11-r1` требует
Linux worker с `sandbox = relaxed` и feature
`coreref-eda-cadence-2026-11-r1`. Файл
`/etc/coreref/eda/cadence-2026-11-r1/setup.sh` инициализирует Environment
Modules и доступ к серверу лицензий. Стадия загружает модуль и сверяет
версию инструмента перед исполнением Python.
