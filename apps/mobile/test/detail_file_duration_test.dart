import 'package:avera/core/formatters.dart';
import 'package:avera/core/models.dart';
import 'package:flutter_test/flutter_test.dart';

MediaSource clip(int n, FileFact fact, {bool online = true}) => MediaSource(
  id: n, fileKey: 'clip-$n', fileName: '', filePath: '', libraryKey: 'home',
  fileFact: fact, isOnline: online,
);

void main() {
  final short = clip(1, const FileFact(sourceId: 1, seconds: 29, measured: true));
  final offline = clip(2, const FileFact(seconds: 7221), online: false);
  test('prefer measured duration, match only the selected cut', () {
    expect(formatDetailDuration(sources: [short], metadataSeconds: 7300), '文件时长 00:29');
    expect(formatDetailDuration(sources: [short, offline], selectedFileKey: 'clip-2'), '离线记录 02:00:21');
    expect(formatDetailDuration(sources: [offline, short]), '按版本看时长');
    expect(formatDetailDuration(sources: [short], reportedSourceCount: 2), '按版本看时长');
  });
  test('reference length and mismatched source are not file durations', () {
    final link = clip(1, const FileFact(seconds: 125, evidence: 'reference', format: 'STRM'));
    expect(formatDetailDuration(sources: [link]), '原片时长未知');
    final mismatch = clip(2, const FileFact(sourceId: 4, seconds: 29));
    expect(formatDetailDuration(sources: [mismatch], metadataSeconds: 600), '资料标注 10:00');
    expect(formatDetailDuration(sources: [], metadataSeconds: 888), '资料标注 14:48');
  });
  test('only a verified complete set can show the combined length', () {
    const part = FileFact(seconds: 300, groupParts: 2, groupSeconds: 600);
    final pair = [clip(1, part), clip(2, part)];
    expect(formatDetailDuration(sources: pair), '分段合计 10:00');
    expect(formatDetailDuration(sources: [...pair, short]), '按版本看时长');
  });
}
