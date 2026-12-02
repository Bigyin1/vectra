# Vectra stub-flow

Этот Python-пакет демонстрирует маршрут RTL → DFT → BE для CPU и SoC с локальным
Conan Server и заглушками EDA-инструментов. Схемы зависимостей, команды и порядок
публикации описаны отдельно. [Экспериментальный stub-flow](../../docs/stub-flow.md)

Сквозной запуск из корня Vectra

```sh
uv run --frozen pytest tests/test_stub_flow.py
```
