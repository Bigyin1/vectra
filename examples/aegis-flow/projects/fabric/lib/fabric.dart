import 'package:rohd/rohd.dart';
import 'tiles.dart';

class Geometry {
  final int side, tracks, memories, clocks;
  const Geometry(this.side, this.tracks, this.memories, this.clocks);

  static const variants = {
    'small': Geometry(4, 1, 2, 1),
    'large': Geometry(8, 4, 8, 2),
  };
}

class Fabric extends Module {
  Fabric(Geometry shape, bool separateConfigClock)
    : super(definitionName: 'Fabric', reserveDefinitionName: true) {
    final clocks = addInput(
      'clk',
      Logic(width: shape.clocks),
      width: shape.clocks,
    );
    final configClock = separateConfigClock
        ? addInput('config_clk', Logic())
        : clocks[0];
    final configData = addInput('config_data', Logic(width: 16), width: 16);
    final truth = flop(configClock, configData);
    final address = addInput('address', Logic(width: 2), width: 2);
    final write = addInput('we', Logic());
    final inputs = addInput(
      'pins',
      Logic(width: shape.side),
      width: shape.side,
    );
    var row = inputs.elements;
    for (var y = 0; y < shape.side; y++) {
      final clk = clocks[y % shape.clocks];
      row = [
        for (var x = 0; x < shape.side; x++)
          LogicTile(
            clk,
            [
              row[x],
              row[(x + 1) % shape.side],
              row[(x + shape.tracks) % shape.side],
              address[0],
            ].swizzle(),
            truth,
          ).q,
      ];
    }
    final pads = <Logic>[];
    for (var i = 0; i < shape.memories; i++) {
      final clk = clocks[i % shape.clocks];
      final memory = BramTile(clk, address, row[i], write);
      pads.add(IoTile(clk, memory.q).pad);
    }
    addOutput('pads', width: pads.length) <= pads.rswizzle();
  }
}
