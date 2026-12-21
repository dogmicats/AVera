import 'package:flutter/foundation.dart';
import 'package:media_kit/media_kit.dart';

import 'api_client.dart';

/// A row in the current version's authorized inventory. Local keys are not URLs.
class PlaybackCaption {
  PlaybackCaption._(this.id, this.label, this._name);

  final String id;
  final String label;
  final String? _name;

  static PlaybackCaption? _read(Map row, int source) {
    if (row['analysis_only'] == true) return null;
    final owner = row['source_id'];
    if (owner != null && owner != source) return null;
    final id = row['id'];
    if (id is! String || id.isEmpty) return null;
    final name = row['name'] ?? row['filename'];
    final label = row['label'] ?? name;
    String? local;
    if (id.startsWith('local:')) {
      if (owner != source ||
          name is! String ||
          name.isEmpty ||
          id != 'local:$source:$name' ||
          name.contains(RegExp(r'[/\\]'))) {
        return null;
      }
      local = name;
    } else if (!_validId(id)) {
      return null;
    }
    return PlaybackCaption._(
      id,
      label is String && label.isNotEmpty ? label : '外挂字幕',
      local,
    );
  }

  static bool _validId(String value) =>
      RegExp(r'^[a-zA-Z0-9_-]+$').hasMatch(value);
}

/// Keeps a server selection tied to the viewer and the exact source being played.
class PlaybackSubtitles extends ChangeNotifier {
  late AveraApiClient _api;
  late Player _player;
  late void Function(String) _message;
  bool Function() _active = () => false;
  int _epoch = 0;
  String _session = '';
  int? _item;
  int? _source;
  String? _attached;
  bool _busy = false;
  String _selected = '';
  bool _disabled = false;
  String _problem = '';
  List<PlaybackCaption> _items = const [];

  List<PlaybackCaption> get items => _items;
  String get problem => _problem;
  bool get busy => _busy;
  String get selectedId => _selected;
  bool get disabled => _disabled;

  bool _current(int epoch) =>
      epoch == _epoch && _active() && _api.sessionKey == _session;
  bool get _canSave => _item != null && _source != null && _api.hasAuth;
  bool owns(SubtitleTrack t) => t.title == _trackTitle;
  static const _trackTitle = 'AVera · 外挂字幕';

  Future<void> bind({
    required AveraApiClient api,
    required Player player,
    required String canonicalKey,
    required int? itemId,
    required int? sourceId,
    required bool Function() active,
    required void Function(String) message,
  }) async {
    final epoch = ++_epoch;
    _api = api;
    _session = api.sessionKey;
    _player = player;
    _active = active;
    _message = message;
    _item = canonicalKey.trim().isNotEmpty && (itemId ?? 0) > 0 ? itemId : null;
    _source = (sourceId ?? 0) > 0 ? sourceId : null;
    _items = const [];
    _disabled = false;
    _attached = null;
    _selected = _problem = '';
    _busy = false;
    if (!_current(epoch)) return;
    if (!_canSave) {
      notifyListeners();
      return;
    }
    _busy = true;
    notifyListeners();
    try {
      final data = await api.getJson(
        '/api/user/subtitles',
        query: {'item_id': '$_item', 'source_id': '$_source'},
      );
      if (!_current(epoch)) return;
      final rows = data['items'];
      if (rows is! List) throw const FormatException();
      final tracks = <String, PlaybackCaption>{};
      PlaybackCaption? saved;
      final choice = data['choice'];
      var disabled = choice is Map && choice['subtitle_id'] == '';
      for (final row in rows.whereType<Map>()) {
        final track = PlaybackCaption._read(row, _source!);
        if (track == null) continue;
        tracks[track.id] = track;
        if (row['selected'] == true) saved = track;
        if (row['playback_disabled'] == true) disabled = true;
      }
      _items = List.unmodifiable(tracks.values);
      // With no saved choice, leave the original embedded track policy alone.
      if (!disabled && saved == null) return;
      if (player.platform is NativePlayer &&
          player.state.duration == Duration.zero) {
        await player.stream.duration
            .firstWhere((v) => v > Duration.zero)
            .timeout(const Duration(seconds: 12));
      }
      if (_current(epoch)) {
        await _apply(epoch, disabled ? null : saved, save: false);
      }
    } on Exception {
      if (_current(epoch)) _report('字幕暂时无法读取，请重新打开影片');
    } finally {
      _finish(epoch);
    }
  }

  Future<void> turnOff() => _choose(null);
  Future<void> select(PlaybackCaption row) => _choose(row);
  Future<void> internal(SubtitleTrack track) => _choose(null, embedded: track);

  Future<void> _choose(PlaybackCaption? row, {SubtitleTrack? embedded}) async {
    final epoch = _epoch;
    if (_busy || !_current(epoch) || (row != null && !_items.contains(row))) {
      return;
    }
    if (embedded != null && (owns(embedded) || embedded.uri || embedded.data)) {
      return;
    }
    _busy = true;
    _problem = '';
    notifyListeners();
    try {
      await _apply(epoch, row, save: _canSave, embedded: embedded);
    } on Exception {
      if (_current(epoch)) _report('字幕切换失败，请重新选择');
    } finally {
      _finish(epoch);
    }
  }

  Future<void> _apply(
    int epoch,
    PlaybackCaption? row, {
    required bool save,
    SubtitleTrack? embedded,
  }) async {
    String id = row?.id ?? '';
    try {
      final name = row?._name;
      if (name != null) {
        final data = await _api.getJson(
          '/api/user/subtitles/local',
          query: {'item_id': '$_item', 'source_id': '$_source', 'name': name},
        );
        if (!_current(epoch)) return;
        final sid = data['id'];
        if (sid is! String || !PlaybackCaption._validId(sid)) {
          throw const FormatException();
        }
        id = sid;
      }
    } on Exception {
      if (_current(epoch)) _report('这份字幕已不可用，请重新选择');
      return;
    }
    if (save && (embedded == null || _selected.isNotEmpty || _disabled)) {
      try {
        final receipt = await _api.putJson(
          '/api/user/subtitles/choice',
          body: {
            'item_id': _item,
            'subtitle_id': id,
            'disabled': row == null && embedded == null,
          },
        );
        if (!_current(epoch)) return;
        if (receipt['ok'] != true) throw const FormatException();
      } on Exception {
        if (_current(epoch)) _report('字幕选择未保存，请重试');
        return;
      }
    }
    if (!_current(epoch)) return;
    final player = _player;
    final native = player.platform;
    final previous = _attached;
    if (previous != null && native is NativePlayer) {
      final current = await native.getProperty('current-tracks/sub/title');
      if (!_current(epoch)) return;
      if (current == _trackTitle &&
          await native.getProperty('sid') == previous &&
          _current(epoch)) {
        await native.command(['sub-remove', previous]);
      }
      if (!_current(epoch)) return;
    }
    _attached = null;
    _selected = '';
    _disabled = false;
    if (row == null) {
      await player.setSubtitleTrack(embedded ?? SubtitleTrack.no());
      if (_current(epoch)) _disabled = embedded == null;
      return;
    }

    // Keep the existing authenticated media session. Never use a row-provided URL.
    final url = _api.resolveUrl('/api/v1/subtitle/$id');
    await player.setSubtitleTrack(SubtitleTrack.uri(url, title: _trackTitle));
    if (!_current(epoch)) return;
    if (native is NativePlayer) {
      final sid = await native.getProperty('sid');
      if (!_current(epoch)) return;
      if ((int.tryParse(sid) ?? 0) < 1) {
        await player.setSubtitleTrack(SubtitleTrack.no());
        if (_current(epoch)) _report('字幕读取失败，请重新选择');
        return;
      }
      _attached = sid;
    }
    _selected = row.id;
  }

  void _report(String message) {
    _problem = message;
    _message(message);
  }

  void _finish(int epoch) {
    if (!_current(epoch)) return;
    _busy = false;
    notifyListeners();
  }

  @override
  void dispose() {
    ++_epoch;
    _active = () => false;
    super.dispose();
  }
}
