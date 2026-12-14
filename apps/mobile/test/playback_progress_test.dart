import 'dart:async';

import 'package:avera/core/playback_progress.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  const ready = VideoOutputProbe(driver: 'gpu', voConfiguredRaw: 'yes', widthRaw: '720');
  const noPicture = VideoOutputProbe(driver: 'gpu', voConfiguredRaw: 'no', widthRaw: '720');

  PlaybackProgressStateMachine session([double sec = 29, bool android = true]) =>
      PlaybackProgressStateMachine(
        requireVideoOutputReady: android,
        startPositionSec: sec,
      )..onDuration(108, nowMs: 0);

  test('a running clock, dimensions or a VO alone cannot prove video', () {
    final s = session();
    s.onPlaying(true, nowMs: 0);
    s.onVideoOutputProbe(noPicture, nowMs: 0);
    s.onPosition(29.1, nowMs: 50);
    for (final bad in [null, '0', 'NaN', 'Infinity', '-1', '']) {
      final p = VideoOutputProbe(driver: 'gpu', voConfiguredRaw: 'yes', widthRaw: bad);
      s.onVideoOutputProbe(p, nowMs: 650);
      expect(s.buildSaveSnapshot(force: true), isNull);
    }
    expect(s.onPosition(33.25, nowMs: 4320).shouldStopPlayback, isTrue);
    expect(s.onCompleted().shouldTriggerCompletedSave, isFalse);
    expect(s.buildSaveSnapshot(force: true), isNull);
    expect(s.onVideoOutputProbe(ready).seekTargetSec, isNull);
  });

  test('buffering is not an output fault, normal start does not jump twice', () {
    final s = session();
    s.onPlaying(true, nowMs: 0);
    s.onBuffering(true, nowMs: 200);
    s.onVideoOutputProbe(noPicture, nowMs: 36000);
    s.onPosition(29, nowMs: 41000);
    s.onBuffering(false, nowMs: 42000);
    expect(s.onVideoOutputProbe(ready, nowMs: 43200).seekTargetSec, isNull);
    expect(s.isFailed, isFalse);
    expect(s.buildSaveSnapshot(force: false)?.positionSec, 29);
  });

  test('a failed codec attempt is provisional unless the player aborts', () {
    final s = session(0);
    expect(s.onStreamError('could not open codec').shouldStopPlayback, isFalse);
    expect(s.pendingDecoderWarning, isTrue);
    s.onPosition(1.0);
    expect(s.onVideoOutputProbe(ready).shouldStopPlayback, isFalse);
    expect(s.pendingDecoderWarning, isFalse);
    expect(s.canWriteHistory, isTrue);
    final failed = session(0);
    failed.onStreamError('could not open codec');
    const aborted = VideoOutputProbe(
      driver: 'null', voConfiguredRaw: 'yes', widthRaw: null, aborted: true,
    );
    expect(failed.onVideoOutputProbe(aborted).shouldStopPlayback, isTrue);
    expect(failed.canWriteHistory, isFalse);
    expect(session().onError('could not open codec').shouldStopPlayback, isTrue);
  });

  test('null driver with valid dimensions can end a silent movie in 245ms', () {
    final s = session(16.45);
    s.onPosition(16.45, nowMs: 130);
    s.onPosition(16, nowMs: 189);
    for (final driver in [null, '', 'null', 'no']) {
      final probe = VideoOutputProbe(driver: driver, voConfiguredRaw: 'yes', widthRaw: '768');
      s.onVideoOutputProbe(probe, nowMs: 191);
      expect(s.canWriteHistory, isFalse);
    }
    expect(s.onCompleted(nowMs: 245).shouldStopPlayback, isTrue);
    expect(s.buildSaveSnapshot(force: true), isNull);
  });

  test('surface replacement can reset an already observed chapter', () {
    // Captured sequence from the Android build. No artificial clock delay.
    final s = session(16.45);
    s.onPosition(16.45, nowMs: 216);
    s.onPosition(16, nowMs: 260);
    expect(s.onVideoOutputProbe(ready, nowMs: 264).seekTargetSec, isNull);
    expect(s.onPosition(0, nowMs: 717).seekTargetSec, 16.45);
    expect(s.onPosition(.083, nowMs: 806).seekTargetSec, isNull);
    expect(s.buildSaveSnapshot(force: true), isNull);
    s.onPosition(16.5);
    expect(s.buildSaveSnapshot(force: true)?.positionSec, 16.5);
    expect(s.onPosition(0).seekTargetSec, isNull);
    for (final action in ['scrub', 'lock', 'steady']) {
      final fresh = session();
      fresh.onPosition(29);
      fresh.onVideoOutputProbe(ready);
      if (action == 'scrub') fresh.onUserSeekIntent();
      if (action == 'lock') fresh.cancelCompensatorySeekByLifecycle();
      if (action == 'steady') fresh.onPosition(30.12);
      expect(fresh.onPosition(0).seekTargetSec, isNull, reason: action);
    }
  });

  test('reset to zero issues one seek, even for short scenes', () {
    for (final target in [0.6, 1.25, 29.0]) {
      final s = session(target);
      expect(s.initialMediaStart.inMilliseconds, (target * 1000).round());
      s.onPlaying(true);
      s.onPosition(.08);
      expect(s.onVideoOutputProbe(ready).seekTargetSec, target);
      expect(s.onPosition(.12).seekTargetSec, isNull);
      expect(s.buildSaveSnapshot(force: true), isNull);
      s.onPosition(target + .05);
      expect(s.buildSaveSnapshot(force: true)?.positionSec, target + .05);
      expect(s.onPosition(0).seekTargetSec, isNull);
    }
  });

  test('user input wins, including after a lifecycle pause', () {
    final s = session();
    s.onPosition(.15);
    s.cancelCompensatorySeekByLifecycle();
    expect(s.onVideoOutputProbe(ready).seekTargetSec, isNull);
    expect(s.buildSaveSnapshot(force: true), isNull);
    s.onUserSeekIntent(targetSec: 4);
    expect(s.onPosition(4.32).seekTargetSec, isNull);
    expect(s.buildSaveSnapshot(force: true)?.positionSec, 4.32);
    s.close();
    expect(s.onPosition(29).seekTargetSec, isNull);
    expect(s.buildSaveSnapshot(force: true), isNull);
  });

  test('EOF without a frame never marks watched, valid replay clears EOF', () {
    final failed = session(0);
    expect(failed.onCompleted().shouldStopPlayback, isTrue);
    expect(failed.buildSaveSnapshot(force: true), isNull);
    final s = session(0);
    s.onVideoOutputProbe(ready);
    s.onPosition(98);
    expect(s.onCompleted().shouldTriggerCompletedSave, isTrue);
    expect(s.buildSaveSnapshot(force: true)?.finished, isTrue);
    s.onUserSeekIntent(targetSec: 3);
    expect(s.buildSaveSnapshot(force: true)?.finished, isFalse);
  });

  test('non-Android startup stays direct and errors never show paths', () {
    final s = session(29, false);
    expect(s.onPosition(1.12).seekTargetSec, isNull);
    expect(s.canWriteHistory, isTrue);
    expect(s.onError('subtitle unavailable').shouldStopPlayback, isFalse);
    final failure = s.onError('404 /temp/film.mkv');
    expect(failure.shouldStopPlayback, isTrue);
    expect(failure.failureMessage, isNot(contains('film.mkv')));
  });

  test('detail refresh waits for the final write even after route pop', () async {
    for (final fail in [false, true]) {
      final sync = PlaybackExitSync();
      final write = Completer<bool>();
      sync.attachFinalSave(
        saveFuture: write.future,
        anyProgressSavedBeforeExit: true,
        didMutateServerBeforeExit: true,
      );
      final result = sync.waitForSettlement();
      expect(sync.isSettled, isFalse);
      if (fail) {
        write.completeError(StateError('offline'));
      } else {
        write.complete(true);
      }
      final outcome = await result;
      expect(outcome.shouldRefreshDetail, isTrue);
      expect(outcome.reason, fail ? PlaybackExitReason.finalSaveFailed
          : PlaybackExitReason.finalSaveCompleted);
    }
  });
}
