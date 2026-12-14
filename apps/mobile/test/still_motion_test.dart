import 'package:avera/core/models.dart';
import 'package:avera/widgets/still_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('same still work and preview ID on the wall and the back of the card', () {
    final pair = ContrastPair.fromJson({
      'id': 31, 'front': {'url': '/front'}, 'back': {'url': '/back'},
      'live_cover_wide': '/wide?once=1', 'live_cover': '/poster',
    });
    final still = ActorStill.tryFromJson({
      'id': 31, 'url': '/back', 'ratio': '1.77', 'live_cover_wide': '/wide?once=1',
    })!;
    expect(pair.frontUrl, '/front');
    expect(pair.backUrl, still.url);
    expect(still.workKey, 'm:31');
    expect(still.ratio, 1.77);
    expect(pickStillLiveUrl(pair.liveCoverWide, pair.liveCover), '/wide?once=1');
    expect(pickStillLiveUrl('', '/poster'), '/poster');
    expect(ActorStill.tryFromJson({'id': 31, 'url': '  '}), isNull);
  });

  test('two distinct works at most and a static still in between', () {
    const ids = ['0', '1', '2', '3', '4', '5'];
    expect(spacedStillMotion([], []), isEmpty);
    expect(spacedStillMotion(['a', 'b', 'c'], ids), ['', 'b', '']);
    expect(spacedStillMotion(['a', 'b', 'c', 'd', 'e', 'f'], ids),
        ['', 'b', '', '', 'e', '']);
    expect(spacedStillMotion(['a', 'b', 'c', 'd', 'e'], ['0', '1', '2', '3', '1']),
        ['', 'b', '', 'd', '']);
    expect(spacedStillMotion(['a', '', 'c', '', ''], ids),
        ['a', '', 'c', '', '']);
    expect(spacedStillMotion(['a', 'b', '', 'b', 'b'], ids),
        ['', 'b', '', '', '']);
  });

  test('backgrounds and transient interruptions do not run previews', () {
    expect(isAppLifecycleForeground(AppLifecycleState.resumed), isTrue);
    for (final phase in [AppLifecycleState.inactive, AppLifecycleState.hidden,
        AppLifecycleState.paused, AppLifecycleState.detached]) {
      expect(isAppLifecycleForeground(phase), isFalse);
    }
  });
}
