import 'package:avera/core/api_client.dart';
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

  MediaDetail cuts({
    String status = 'matched',
    String selected = 'f3',
    bool finished = false,
    bool one = false,
    bool online = true,
  }) => MediaDetail.fromJson({
    'id': 1,
    'canonical_key': 'SAMPLE-501',
    'sources': [
      if (!one) {'id': 2, 'is_online': true},
      {'id': 3, 'is_online': online},
    ],
    'history': {
      'resume_file_key': selected,
      'resume_status': status,
      'position': finished ? 98.5 : 41.5,
      'duration': 100,
      'finished': finished,
      'resume_versions': [
        if (!one) {'file_key': 'f2', 'position': 18.25, 'duration': 72},
      ],
    },
  });

  bool online(MediaSource s) => s.isOnline;

  test('resume and manual selection use the position for the selected cut', () {
    final d = cuts();
    final last = d.planPlayback(defaultKey: 'f2', playable: online);
    expect(last.directSource?.fileKey, 'f3');
    expect(last.resumeSec, 41.5);
    final requested = d.planPlayback(requested: '2', playable: online);
    expect(requested.directSource?.fileKey, 'f2');
    expect(requested.resumeSec, 18.25);
    final own = d.planPlayback(defaultKey: 'f2', pickedHere: true, playable: online);
    expect(own.resumeSec, 18.25);
    expect(d.planPlayback(requested: 'f404', playable: online).directSource, isNull);
    final done = cuts(finished: true);
    expect(done.item.history.hasContinueProgress, isFalse);
    expect(done.planPlayback(playable: online).resumeSec, 98.5);
  });

  test('unavailable or ambiguous cuts require a deliberate choice', () {
    for (final d in [
      cuts(status: 'unmatched', selected: ''),
      cuts(status: 'unmatched', selected: '', one: true, finished: true),
      cuts(status: 'unassigned', selected: ''),
      cuts(online: false),
      cuts(selected: 'f99'),
    ]) {
      final plan = d.planPlayback(defaultKey: 'f2', playable: online);
      expect(plan.directSource, isNull);
      expect(plan.requireManualChoice, isTrue);
      expect(plan.notice, isNotEmpty);
    }
    final old = cuts(status: 'unassigned', selected: '', one: true);
    expect(old.planPlayback(playable: online).resumeSec, 41.5);
    final gone = cuts(status: 'unmatched', selected: '');
    expect(gone.positionFor(gone.sources.last), 0);
    expect(gone.positionFor(gone.sources.first), 18.25);
    final empty = gone.planPlayback(playable: (_) => false);
    expect(empty.requireManualChoice, isFalse);
    expect(empty.notice, isNotEmpty);
  });

  test('reconnecting cannot reuse an earlier user view identity', () {
    final api = AveraApiClient();
    final a = api.sessionKey;
    api.token = 'test-only';
    final b = api.sessionKey;
    expect(b, isNot(contains('test-only')));
    api.token = '';
    expect(api.sessionKey, isNot(a));
    expect(api.sessionKey, isNot(b));
  });
}
