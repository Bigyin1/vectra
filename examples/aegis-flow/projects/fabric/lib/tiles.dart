import 'package:rohd/rohd.dart';

class LogicTile extends Module {
  Logic get q => output('q');

  LogicTile(Logic clk, Logic pins, Logic table) : super(name: 'logic_tile') {
    clk = addInput('clk', clk);
    pins = addInput('pins', pins, width: 4);
    table = addInput('truth', table, width: 16);
    addOutput('q') <= flop(clk, table[pins]);
  }
}

// Four words of one bit, with a registered write and combinational read.
class BramTile extends Module {
  Logic get q => output('q');

  BramTile(Logic clk, Logic address, Logic data, Logic write)
    : super(name: 'bram_tile') {
    clk = addInput('clk', clk);
    address = addInput('address', address, width: 2);
    data = addInput('data', data);
    write = addInput('we', write);
    final words = [
      for (var i = 0; i < 4; i++) flop(clk, data, en: write & address.eq(i)),
    ];
    addOutput('q') <= words.rswizzle()[address];
  }
}

class IoTile extends Module {
  Logic get pad => output('pad');

  IoTile(Logic clk, Logic data) : super(name: 'io_tile') {
    clk = addInput('clk', clk);
    data = addInput('data', data);
    addOutput('pad') <= flop(clk, data);
  }
}
