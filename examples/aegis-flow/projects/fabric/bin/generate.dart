import 'dart:convert';
import 'dart:io';
import 'package:aegis_fabric/fabric.dart';

Future<void> main(List<String> args) async {
  final [output, variant, clock] = args;
  final geometry = Geometry.variants[variant]!;
  final separate = bool.parse(clock);
  final fabric = Fabric(geometry, separate);
  await fabric.build();
  Directory(output).createSync(recursive: true);
  // Exclude the wall clock in ROHD's header from the published binary.
  final sv = fabric
      .generateSynth()
      .split('\n')
      .where((line) => !line.contains('Generation time:'))
      .join('\n');
  File('$output/fabric.sv').writeAsStringSync(sv);
  File('$output/device.json').writeAsStringSync(
    jsonEncode({
      'variant': variant,
      'config_clk': separate,
      'width': geometry.side,
      'height': geometry.side,
      'tracks': geometry.tracks,
      'bram': geometry.memories,
      'clock_tiles': geometry.clocks,
      'top': fabric.definitionName,
      'tiles': ['LogicTile', 'BramTile', 'IoTile'],
    }),
  );
}
