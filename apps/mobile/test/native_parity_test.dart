import 'package:avera/core/formatters.dart';
import 'package:avera/core/models.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  int seconds(Map<String, dynamic> value) =>
      MediaItem.fromJson(value).runtimeSec;

  test('one short film in AVera, earlier AVera and Amane responses', () {
    for (final item in [
      {'canonical_key': 'SAMPLE-501', 'runtime_sec': 120, 'runtime': 2},
      {'canonical_key': 'SAMPLE-501', 'runtime': 120},
      {'runtime': 2},
    ]) {
      expect(seconds(item), 120);
      expect(runtimeText(seconds(item)), '2 分钟');
    }
  });

  test('display is continuous over minute and hour boundaries', () {
    expect(runtimeText(0), '');
    expect(runtimeText(12), '1 分钟');
    expect(runtimeText(599), '10 分钟');
    expect(runtimeText(600), '10 分钟');
    expect(runtimeText(3599), '1 小时');
    expect(runtimeText(3661), '1 小时 1 分');
    expect(seconds({'runtime': -1}), 0);
    expect(seconds({'runtime_sec': double.nan}), 0);
    expect(seconds({'runtime': double.infinity}), 0);
    expect(seconds({'runtime': 'unknown'}), 0);
  });
}
