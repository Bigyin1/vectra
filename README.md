# CoreRef

Экспериментальный маршрут RTL-to-GDS, собранный одним Nix-флейком. Nix
связывает стадии и переиспользует их результаты. Python-стадии вызывают
Verilator, Yosys и OpenROAD, а Typer CLI предоставляет команды маршрута.

В `examples/` лежат SoC, счётчик, регистр с иерархическим DFT, общая
RTL-библиотека и параметризуемая SRAM. SoC использует два размера SRAM.
Флейк экспортирует симуляции, netlist и отдельные физические представления.

```sh
nix run . -- targets
nix run . -- simulate
nix run . -- simulate-dft
nix build .#gds .#lef .#liberty
nix flake check
```

Физический маршрут проверяется на Linux. После `nix develop` CLI доступна
как `coreref-flow`. Связи стадий объявлены в `nix/flow/`, а их реализация
находится в `src/coreref/stages/`.

[Сценарии маршрута](docs/use-cases.md) · [Устройство стадий](docs/interfaces.md)
· [Разработка и интеграционные проверки](docs/development.md)
