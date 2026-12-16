import 'package:flutter/foundation.dart';

enum TonightToggleResult { added, removed, full, invalid }

class TonightQueue extends ChangeNotifier {
  static const int maxItems = 24;
  final List<int> _ids = <int>[];
  final Map<int, int> _stamps = <int, int>{};
  String _sessionKey = '';
  int _revision = 0;

  String get sessionKey => _sessionKey;
  int get revision => _revision;
  List<int> get ids => List<int>.unmodifiable(_ids);
  int get count => _ids.length;
  bool get isEmpty => _ids.isEmpty;
  bool get isNotEmpty => _ids.isNotEmpty;
  bool get isFull => _ids.length >= maxItems;
  bool contains(int itemId) => itemId > 0 && _stamps.containsKey(itemId);

  void sync(String sessionKey) {
    final next = sessionKey.trim();
    if (next == _sessionKey) return;
    _sessionKey = next;
    clear();
  }

  bool add(int itemId) {
    if (_sessionKey.isEmpty || itemId <= 0) return false;
    if (_stamps.containsKey(itemId)) return true;
    if (_ids.length >= maxItems) return false;
    _ids.add(itemId);
    _stamps[itemId] = ++_revision;
    notifyListeners();
    return true;
  }

  TonightToggleResult toggle(int itemId) {
    if (_sessionKey.isEmpty || itemId <= 0) return TonightToggleResult.invalid;
    if (remove(itemId)) return TonightToggleResult.removed;
    if (_ids.length >= maxItems) return TonightToggleResult.full;
    add(itemId);
    return TonightToggleResult.added;
  }

  bool remove(int itemId) {
    if (itemId <= 0 || !_stamps.containsKey(itemId)) return false;
    _ids.remove(itemId);
    _stamps.remove(itemId);
    _revision++;
    notifyListeners();
    return true;
  }

  bool undoAdd(int itemId, int addedRevision) {
    if (_sessionKey.isEmpty || itemId <= 0 || addedRevision <= 0) return false;
    if (_stamps[itemId] != addedRevision) return false;
    return remove(itemId);
  }

  int removeMissing(Iterable<int> requestedIds, Set<int> keptIds, {int? maxRevision}) {
    var removed = 0;
    for (final id in requestedIds) {
      final stamp = id > 0 && !keptIds.contains(id) ? _stamps[id] : null;
      if (stamp == null || (maxRevision != null && stamp > maxRevision)) continue;
      _ids.remove(id);
      _stamps.remove(id);
      removed++;
    }
    if (removed > 0) {
      _revision++;
      notifyListeners();
    }
    return removed;
  }

  void clear() {
    if (_ids.isEmpty) return;
    _ids.clear();
    _stamps.clear();
    _revision++;
    notifyListeners();
  }
}
