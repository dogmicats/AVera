import 'package:avera/widgets/still_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  const clips = ['a','','b','a','c','d','e'];
  const works = ['1','','2','3','2','4','5'];
  test('one on a phone, at most two well separated on a tablet', () {
    final seen = <String>{};
    for (var beat = 0; beat < 16; beat++) {
      final phone = actorMotionBeat(clips, works, beat, wide: false);
      final tablet = actorMotionBeat(clips, works, beat, wide: true);
      expect(phone.where((s) => s.isNotEmpty), hasLength(1));
      seen.addAll(phone.where((s) => s.isNotEmpty));
      final indices = [for (var i = 0; i < tablet.length; i++) if (tablet[i].isNotEmpty) i];
      expect(indices.length, lessThanOrEqualTo(2));
      if (indices.length == 2) {
        expect(indices.last - indices.first, greaterThanOrEqualTo(2));
        expect(works[indices.last], isNot(works[indices.first]));
      }
    }
    expect(seen, {'a','b','d','e'});
    expect(actorMotionBeat(['one'], [], 2, wide: false), ['']);
    expect(actorMotionBeat(['one'], [], 3, wide: false), ['one']);
  });

  test('one download can feed new decoders, capped in memory until this wall closes', () async {
    var calls = 0;
    final cache = ActorPreviewCache(client: MockClient((request) async {
      calls++;
      if (request.url.path == '/large') return http.Response.bytes([1,2,3,4,5,6], 200);
      return http.Response.bytes([9, 5, 1], 200);
    }), maxBytes: 5);
    const a = 'https://example.invalid/one';
    final pair = await Future.wait([cache.replay(a), cache.replay(a)]);
    expect(calls, 1);
    expect(pair.first, orderedEquals(pair.last));
    expect(MemoryImage(pair.first), isNot(MemoryImage(pair.last)));
    final next = await cache.replay(a);
    expect(MemoryImage(pair.last), isNot(MemoryImage(next)));
    expect(calls, 1);
    await cache.replay('https://example.invalid/two');
    await cache.replay(a);
    expect(calls, 3);
    await expectLater(cache.replay('https://example.invalid/large'), throwsFormatException);
    cache.close();
    await expectLater(cache.replay(a), throwsStateError);
  });

  testWidgets('rotates, suspends behind a route and respects reduced motion', (tester) async {
    Widget wall({bool enabled = true, bool reduced = false}) => MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(size: const Size(390, 880), disableAnimations: reduced),
        child: ActorWallMotion(
          urls: clips, works: works, enabled: enabled,
          builder: (urls) => SizedBox.expand(child: Text(urls.join())),
        ),
      ),
    );
    await tester.pumpWidget(wall());
    expect(find.text('a'), findsOneWidget);
    await tester.pump(const Duration(milliseconds: 8900));
    expect(find.text('b'), findsOneWidget);
    await tester.pumpWidget(wall(enabled: false));
    expect(find.text(''), findsOneWidget);
    await tester.pumpWidget(wall(reduced: true));
    await tester.pump(const Duration(seconds: 9));
    expect(find.text(''), findsOneWidget);
    await tester.pumpWidget(wall());
    expect(find.text('a'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
}
