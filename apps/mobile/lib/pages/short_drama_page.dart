import 'dart:async';

import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';
import 'my_dramas.dart';
import 'site_rules.dart';

part 'drama_catalog.dart';
part 'drama_library.dart';

class _ShortDramaFeed {
  const _ShortDramaFeed({
    required this.id,
    required this.name,
    required this.mode,
    required this.count,
    required this.updatedAt,
    required this.warning,
  });

  final int id;
  final String name;
  final String mode;
  final int count;
  final String updatedAt;
  final String warning;
}

class _ShortDramaEpisode {
  const _ShortDramaEpisode({
    required this.id,
    required this.label,
    required this.title,
    required this.sources,
    required this.kind,
    required this.sizeText,
    required this.saved,
  });

  final int id;
  final String label;
  final String title;
  final List<String> sources;
  final String kind;
  final String sizeText;
  final bool saved;
}

class _ShortDramaItem {
  const _ShortDramaItem({
    required this.key,
    required this.title,
    required this.following,
    required this.rank,
    required this.ranked,
    required this.rankSource,
    required this.episodeCount,
    required this.sources,
    required this.episodes,
    this.posterUrl = '',
    this.library,
  });

  final String key;
  final String title;
  final bool following;
  final int rank;
  final bool ranked;
  final String rankSource;
  final int episodeCount;
  final List<String> sources;
  final List<_ShortDramaEpisode> episodes;
  final String posterUrl;
  final _DramaLibrary? library;

  int get savedCount =>
      episodes.where((ep) => ep.kind != 'page' && ep.saved).length;

  bool get hasKeepableEpisodes => episodes.any((ep) => ep.kind != 'page');
}

class _ShortDramaState {
  const _ShortDramaState({
    required this.canFetch,
    required this.catalogAvailable,
    required this.feedTools,
    this.preview,
    this.undo,
    required this.feeds,
    required this.items,
    required this.message,
  });

  final bool canFetch;
  final bool catalogAvailable, feedTools;
  final _Record? preview, undo;
  final List<_ShortDramaFeed> feeds;
  final List<_ShortDramaItem> items;
  final String message;
}

final RegExp _kUrlRe = RegExp(r'https?://\S+', caseSensitive: false);
final RegExp _kMagRe = RegExp(r'magnet:\S+', caseSensitive: false);
final RegExp _kEd2kRe = RegExp(r'ed2k:\S+', caseSensitive: false);
final RegExp _kCredRe = RegExp(
  r'[a-z0-9._%+-]+:[^@\s]+@',
  caseSensitive: false,
);
final RegExp _kCtrlRe = RegExp(r'[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]');
final RegExp _kSafeZhRe = RegExp(r'^[\u4e00-\u9fff][^<>\r\n]{1,110}$');

String _sanitizeNotice(dynamic raw) {
  if (raw is! String) return '';
  return raw
      .replaceAll(_kCtrlRe, '')
      .replaceAll(_kUrlRe, '外部来源')
      .replaceAll(_kMagRe, '磁力线索')
      .replaceAll(_kEd2kRe, '电驴线索')
      .replaceAll(_kCredRe, '')
      .trim();
}

String _normalizeMode(dynamic raw) {
  if (raw == 'feed' || raw == 'paste' || raw == 'index') return raw as String;
  return 'paste';
}

String _modeLabel(String mode) {
  if (mode == 'feed') return '公开源';
  if (mode == 'index') return '索引源';
  return '粘贴列表';
}

String _normalizeKind(dynamic raw) {
  if (raw == 'magnet' || raw == 'ed2k' || raw == 'page') return raw as String;
  return 'page';
}

String _kindLabel(String kind) {
  if (kind == 'magnet') return '磁力';
  if (kind == 'ed2k') return '电驴';
  return '记录';
}

int _toSafeInt(dynamic raw) {
  if (raw is int) return raw;
  if (raw is num && raw.isFinite) return raw.toInt();
  if (raw is String) return int.tryParse(raw) ?? 0;
  return 0;
}

List<String> _normalizeStringList(dynamic raw) {
  if (raw is! List) return const [];
  final out = <String>[];
  for (final entry in raw) {
    final cleaned = _sanitizeNotice(entry);
    if (cleaned.isNotEmpty) out.add(cleaned);
  }
  return out;
}

String _formatUpdatedAt(String raw) {
  final trimmed = raw.trim();
  if (trimmed.isEmpty) return '';
  final parsed = DateTime.tryParse(trimmed)?.toLocal();
  if (parsed == null) {
    final clean = _sanitizeNotice(trimmed);
    return clean.length > 20 ? clean.substring(0, 20) : clean;
  }
  final mm = parsed.month.toString().padLeft(2, '0');
  final dd = parsed.day.toString().padLeft(2, '0');
  final hh = parsed.hour.toString().padLeft(2, '0');
  final min = parsed.minute.toString().padLeft(2, '0');
  return '$mm-$dd $hh:$min';
}

_ShortDramaState _parseState(AveraApiClient api, Map<String, dynamic> obj) {
  final feeds = <_ShortDramaFeed>[];
  final rawFeeds = obj['feeds'];
  if (rawFeeds is List) {
    for (final entry in rawFeeds) {
      if (entry is! Map) continue;
      final f = Map<String, dynamic>.from(entry);
      final name = _sanitizeSingleLine(f['name']);
      final id = _toSafeInt(f['id']);
      final count = _toSafeInt(f['count']);
      feeds.add(
        _ShortDramaFeed(
          id: id < 0 ? 0 : id,
          name: name.isNotEmpty ? name : '未命名来源',
          mode: _normalizeMode(f['mode']),
          count: count < 0 ? 0 : count,
          updatedAt: f['updated_at'] is String ? f['updated_at'] as String : '',
          warning: _sanitizeNotice(f['warning']),
        ),
      );
    }
  }

  final items = <_ShortDramaItem>[];
  final rawItems = obj['items'];
  if (rawItems is List) {
    for (var i = 0; i < rawItems.length; i++) {
      final entry = rawItems[i];
      if (entry is! Map) continue;
      final it = Map<String, dynamic>.from(entry);
      final rawKey = it['key'];
      final key =
          (rawKey is String && rawKey.trim().isNotEmpty)
              ? rawKey.trim()
              : 'drama-$i';
      final title = _sanitizeSingleLine(it['title']);
      final rank = _toSafeInt(it['rank']);
      final epCount = _toSafeInt(it['episode_count']);

      final episodes = <_ShortDramaEpisode>[];
      final rawEps = it['episodes'];
      if (rawEps is List) {
        for (final epEntry in rawEps) {
          if (epEntry is! Map) continue;
          final ep = Map<String, dynamic>.from(epEntry);
          final epId = _toSafeInt(ep['id']);
          final label = _sanitizeSingleLine(ep['label']);
          episodes.add(
            _ShortDramaEpisode(
              id: epId < 0 ? 0 : epId,
              label: label.isNotEmpty ? label : '分集',
              title: _sanitizeSingleLine(ep['title']),
              sources: _normalizeStringList(ep['sources']),
              kind: _normalizeKind(ep['kind']),
              sizeText: _sanitizeSingleLine(ep['size_text']),
              saved: ep['saved'] == true,
            ),
          );
        }
      }

      items.add(
        _ShortDramaItem(
          key: key,
          title: title.isNotEmpty ? title : '未命名剧目',
          following: it['following'] == true,
          rank: rank < 0 ? 0 : rank,
          ranked: it['ranked'] == true,
          rankSource: _sanitizeSingleLine(it['rank_source']),
          episodeCount: epCount < 0 ? 0 : epCount,
          sources: _normalizeStringList(it['sources']),
          episodes: episodes,
          posterUrl: _safeDramaPosterUrl(api, it['poster_url']),
          library: _parseDramaLibrary(it['library']),
        ),
      );
    }
  }

  return _ShortDramaState(
    canFetch: obj['can_fetch'] == true,
    catalogAvailable: obj['catalog_available'] == true,
    feedTools: obj['feed_tools'] == true,
    preview:
        obj['feed_preview'] is _Record ? obj['feed_preview'] as _Record : null,
    undo: obj['feed_undo'] is _Record ? obj['feed_undo'] as _Record : null,
    feeds: feeds,
    items: items,
    message: _sanitizeNotice(obj['message']),
  );
}

String _toSafeError(Object err, String fallback, {bool forSniff = false}) {
  if (err is ApiException) {
    final code = err.statusCode;
    if (code == 401) return '登录状态已失效，请重新登录后再试。';
    if (code == 403) {
      return forSniff
          ? '当前账号无拉取外部来源权限，你可以直接在来源管理中粘贴剧目列表。'
          : '当前账号暂无查看或操作热门短剧的权限，请切换有权限账号或联系管理员。';
    }
    if (code == 404) {
      return '当前服务端暂未开启热门短剧功能，请确认服务端已升级并启用后再试。';
    }
    if (code == 409) {
      final cleaned = _sanitizeNotice(err.message);
      if (_kSafeZhRe.hasMatch(cleaned)) return cleaned;
      return fallback;
    }
    if (code == 408 || code == 504) {
      return '连接超时，已保留现有列表，请稍后重试。';
    }
    if (code == 413) return '提交内容过长，请精简后再试。';
    if (code == 400 || code == 422) return '输入内容格式不正确，请检查后再试。';
    if (code == 429) return '操作过于频繁，请稍等片刻再试。';
    if (code >= 500) return '服务暂时繁忙，已保留现有列表，请稍后重试。';
  }
  return fallback;
}

class ShortDramaPage extends StatefulWidget {
  const ShortDramaPage({
    super.key,
    this.browse = false,
    this.following = false,
  });

  final bool browse;
  final bool following;

  @override
  State<ShortDramaPage> createState() => _ShortDramaPageState();
}

class _ShortDramaPageState extends State<ShortDramaPage> {
  final TextEditingController _sourceNameCtrl = TextEditingController();
  final TextEditingController _sourceContentCtrl = TextEditingController();

  _ShortDramaState? _state;
  bool _loading = false;
  String _busyType = '';
  String _busyTarget = '';
  String _errorText = '';
  bool _errorCanRetrySniff = false;
  String _feedbackText = '';

  bool _onlyFollowing = false;
  final Set<String> _expandedKeys = <String>{};

  bool _sourcesOpen = false;
  int? _confirmRemoveId, _repairId;
  String _receipt = '';
  final _feedAddress = TextEditingController();

  String _loadedScopeKey = '';
  int _epoch = 0;
  int _latestSeq = 0;
  int _appliedSeq = 0;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  bool get _isBusy => _busyType.isNotEmpty;
  bool get _canFetchNow => _state?.canFetch == true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _fetchState();
        });
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _epoch++;
      _latestSeq = 0;
      _appliedSeq = 0;
      _state = null;
      _loading = false;
      _busyType = '';
      _busyTarget = '';
      _errorText = '';
      _errorCanRetrySniff = false;
      _feedbackText = '';
      _onlyFollowing = false;
      _expandedKeys.clear();
      _sourcesOpen = false;
      _editFeed(null);
      _sourceNameCtrl.clear();
      _sourceContentCtrl.clear();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _fetchState();
        });
      }
    }
  }

  @override
  void dispose() {
    _epoch++;
    _sourceNameCtrl.dispose();
    _sourceContentCtrl.dispose();
    _feedAddress.dispose();
    super.dispose();
  }

  Future<void> _fetchState() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final reqScope = _scopeKey(app);
    final reqEpoch = _epoch;
    final seq = ++_latestSeq;

    setState(() {
      _loading = true;
      _errorText = '';
      _errorCanRetrySniff = false;
    });

    try {
      final raw = await app.api.getJson('/api/v1/short-dramas');
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqEpoch != _epoch ||
          seq != _latestSeq ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      _appliedSeq = seq;
      final next = _parseState(curApp.api, raw);
      setState(() {
        _state = next;
        _feedbackText = next.message;
        _errorText = '';
        _loading = false;
      });
    } catch (err) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqEpoch != _epoch ||
          seq != _latestSeq ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      final fallback =
          _state != null ? '刷新失败，已保留现有列表，请稍后重试。' : '暂时无法加载热门短剧，请检查网络后重试。';
      setState(() {
        _errorText = _toSafeError(err, fallback);
        _loading = false;
      });
    }
  }

  Future<void> _runPost(
    String path,
    Map<String, dynamic> body,
    String bType,
    String bTarget,
    String fallbackErr, {
    void Function(_ShortDramaState next)? onSuccess,
  }) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final reqScope = _scopeKey(app);
    final reqEpoch = _epoch;
    final seq = ++_latestSeq;

    setState(() {
      _loading = false;
      _busyType = bType;
      _busyTarget = bTarget;
      _errorText = '';
      _errorCanRetrySniff = false;
    });

    try {
      final raw = await app.api.postJson(
        path,
        body: body,
        timeout:
            bType == 'sniff'
                ? const Duration(seconds: 45)
                : const Duration(seconds: 25),
      );
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqEpoch != _epoch ||
          seq < _appliedSeq ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      _appliedSeq = seq;
      final next = _parseState(curApp.api, raw);
      setState(() {
        _state = next;
        _feedbackText = next.message;
        _errorText = '';
        _errorCanRetrySniff = false;
        if (seq == _latestSeq) {
          _busyType = '';
          _busyTarget = '';
        }
        onSuccess?.call(next);
      });
    } catch (err) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqEpoch != _epoch ||
          seq < _appliedSeq ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      setState(() {
        _errorText = _toSafeError(err, fallbackErr, forSniff: bType == 'sniff');
        _errorCanRetrySniff = bType == 'sniff';
        if (seq == _latestSeq) {
          _busyType = '';
          _busyTarget = '';
        }
      });
    }
  }

  void _handleSniff() {
    if (!_canFetchNow || _isBusy || _loading) return;
    _runPost(
      '/api/v1/short-dramas/sniff',
      const <String, dynamic>{},
      'sniff',
      '',
      '嗅探更新失败，已保留现有结果，请稍后重试。',
    );
  }

  void _handleImport() {
    final content = _sourceContentCtrl.text.trim();
    if (content.isEmpty || _isBusy) return;
    final name = _sourceNameCtrl.text.trim();
    _runPost(
      '/api/v1/short-dramas/import',
      <String, dynamic>{'name': name, 'content': content},
      'import',
      '',
      '添加来源失败，请检查内容后重试。',
      onSuccess: (next) {
        _sourceNameCtrl.clear();
        _sourceContentCtrl.clear();
        _confirmRemoveId = null;
        if (next.items.isNotEmpty) {
          _sourcesOpen = false;
        }
      },
    );
  }

  void _handleFollow(_ShortDramaItem item) {
    if (_isBusy) return;
    _runPost(
      '/api/v1/short-dramas/follow',
      <String, dynamic>{'key': item.key, 'enabled': !item.following},
      'follow',
      item.key,
      '更新追更状态失败，请稍后重试。',
    );
  }

  void _handleKeep(_ShortDramaEpisode ep) {
    if (ep.kind == 'page' || ep.saved || _isBusy) return;
    _runPost(
      '/api/v1/short-dramas/keep',
      <String, dynamic>{'id': ep.id},
      'keep',
      '${ep.id}',
      '留存到订阅池失败，请稍后重试。',
    );
  }

  void _editFeed(int? id) {
    _repairId = id;
    _feedAddress.clear();
    _receipt = '';
    _confirmRemoveId = null;
  }

  void _repairFeed(int id, String action) {
    if (_isBusy || _loading || !_canFetchNow || _state?.feedTools != true) {
      return;
    }
    final request = <String, dynamic>{'id': id, 'action': action};
    if (action == 'preview') {
      final address = _feedAddress.text.trim();
      if (address.isEmpty) return;
      request['address'] = address;
    } else if (action == 'replace') {
      if (_receipt.isEmpty ||
          _state?.preview?['id'] != id ||
          _receipt != _state?.preview?['receipt']) {
        return;
      }
      request['receipt'] = _receipt;
    } else if (action == 'undo') {
      if (_state?.undo?['id'] != id) return;
      request['receipt'] = _state?.undo?['receipt'];
    }
    _runPost(
      '/api/v1/short-dramas/feed',
      request,
      'feed',
      '$id',
      '未收到确认，请刷新后核对这份来源。',
      onSuccess: (next) {
        if (action == 'preview') {
          _receipt =
              next.preview?['receipt'] is String
                  ? next.preview!['receipt'] as String
                  : '';
        } else {
          _editFeed(null);
        }
      },
    );
  }

  Widget _feedTools(int id) {
    final trial = _state?.preview;
    final ready =
        trial != null &&
        _receipt.isNotEmpty &&
        trial['id'] == id &&
        trial['receipt'] == _receipt;
    final editing = _repairId == id;
    final busy = _isBusy || _loading;
    Widget button(String name, VoidCallback fn) => TextButton(
      onPressed: busy ? null : fn,
      child: Text(name, style: const TextStyle(fontSize: 12)),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (editing) ...[
          TextField(
            controller: _feedAddress,
            decoration: const InputDecoration(
              hintText: '新榜单的 HTTPS 地址',
              counterText: '',
            ),
            onChanged: (_) => setState(() => _receipt = ''),
            enabled: !busy,
            maxLength: 1800,
            autocorrect: false,
            enableSuggestions: false,
            keyboardType: TextInputType.url,
          ),
          if (ready)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '${_sanitizeNotice(trial['host'])} · 读到 ${_toSafeInt(trial['count'])} 条，'
                '原来的 ${_toSafeInt(trial['previous'])} 部中有 ${_toSafeInt(trial['overlap'])} 部同名。\n'
                '${_normalizeStringList(trial['titles']).take(3).join('、')}\n替换仅影响这份榜单，追更和留存保留。',
                style: TextStyle(
                  fontSize: 13,
                  height: 1.5,
                  color:
                      _toSafeInt(trial['overlap']) > 0
                          ? AveraTokens.textPrimary
                          : AveraTokens.gold,
                ),
              ),
            ),
        ],
        Wrap(
          spacing: 4,
          children: [
            if (editing) ...[
              if (ready)
                button('确认替换', () => _repairFeed(id, 'replace'))
              else
                button('试读榜单', () => _repairFeed(id, 'preview')),
              button('取消换址', () => setState(() => _editFeed(null))),
            ] else ...[
              button('重试此来源', () => _repairFeed(id, 'retry')),
              button('更换地址', () => setState(() => _editFeed(id))),
              if (_state?.undo?['id'] == id)
                button('撤回换址', () => _repairFeed(id, 'undo')),
            ],
          ],
        ),
        if (!editing && _state?.undo?['id'] == id)
          const Text(
            '10 分钟内可撤回，请先不要刷新。',
            style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
          ),
      ],
    );
  }

  void _handleRemoveFeed(int feedId) {
    if (_isBusy) return;
    _runPost(
      '/api/v1/short-dramas/remove',
      <String, dynamic>{'id': feedId},
      'remove',
      '$feedId',
      '移除来源失败，请稍后重试。',
      onSuccess: (_) {
        _confirmRemoveId = null;
      },
    );
  }

  void _toggleExpand(String key) {
    setState(() {
      if (!_expandedKeys.remove(key)) {
        _expandedKeys.add(key);
      }
    });
  }

  String _summarySubtitle() {
    final st = _state;
    if (st == null) {
      return _loading ? '正在读取已保存列表…' : '多来源短剧发现与追更';
    }
    final feedPart = st.feeds.isNotEmpty ? '${st.feeds.length} 个来源' : '尚未添加来源';
    final itemPart = st.items.isNotEmpty ? ' · ${st.items.length} 部剧目' : '';
    final fCount = st.items.where((it) => it.following).length;
    final followPart = fCount > 0 ? ' · $fCount 部追更' : '';
    return '$feedPart$itemPart$followPart';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final theme = AveraThemeScope.of(context);
    final pal = theme.palette;
    final ctaGradient = theme.ctaGradient();
    final dangerColor = Theme.of(context).colorScheme.error;
    final st = _state;
    final feeds = st?.feeds ?? const <_ShortDramaFeed>[];
    final items = st?.items ?? const <_ShortDramaItem>[];
    final warningFeeds = feeds.where((f) => f.warning.isNotEmpty).toList();
    final followingCount = items.where((it) => it.following).length;
    final visibleItems =
        _onlyFollowing ? items.where((it) => it.following).toList() : items;
    final standaloneEmpty = st != null && feeds.isEmpty && items.isEmpty;

    final library = SingleChildScrollView(
      physics: const AlwaysScrollableScrollPhysics(
        parent: BouncingScrollPhysics(),
      ),
      padding: const EdgeInsets.fromLTRB(
        AveraTokens.pagePad,
        4,
        AveraTokens.pagePad,
        AveraTokens.bottomSafe,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (st != null) ...[
            _buildActionBar(
              ctaGradient,
              pal,
              st,
              standaloneEmpty,
              followingCount,
            ),
            const SizedBox(height: 12),
          ],
          if (_feedbackText.isNotEmpty) ...[
            _buildFeedbackBanner(pal),
            const SizedBox(height: 12),
          ],
          if (warningFeeds.isNotEmpty) ...[
            _buildWarningBanner(pal, warningFeeds),
            const SizedBox(height: 12),
          ],
          if (_errorText.isNotEmpty && st != null) ...[
            _buildErrorBanner(pal, dangerColor),
            const SizedBox(height: 12),
          ],
          if (standaloneEmpty || _sourcesOpen) ...[
            _buildSourceManager(
              ctaGradient,
              pal,
              dangerColor,
              feeds,
              standaloneEmpty,
            ),
            const SizedBox(height: 12),
          ],
          if (_loading && st == null) _buildLoadingCard(pal),
          if (!_loading && st == null && _errorText.isNotEmpty)
            _buildInitialErrorCard(pal),
          if (st != null && feeds.isNotEmpty && items.isEmpty)
            _buildNoItemsCard(ctaGradient, pal),
          if (st != null && items.isNotEmpty) ...[
            if (visibleItems.isEmpty)
              _buildNoFollowingCard(pal)
            else
              for (var i = 0; i < visibleItems.length; i++) ...[
                _buildDramaCard(ctaGradient, pal, visibleItems[i]),
                if (i + 1 < visibleItems.length) const SizedBox(height: 12),
              ],
          ],
        ],
      ),
    );

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Column(
        children: [
          NavHeader(
            title: '热门短剧',
            subtitle:
                st?.catalogAvailable == true
                    ? '成人 AI 短剧 · 站外查新与个人追更'
                    : _summarySubtitle(),
          ),
          if (app.isLoggedIn)
            Padding(
              padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 2, AveraTokens.pagePad, 8),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        visualDensity: VisualDensity.compact,
                        backgroundColor: pal.soft,
                        foregroundColor: pal.ink,
                        side: BorderSide(color: pal.ink.withValues(alpha: 0.38), width: 0.75),
                      ),
                      onPressed: () => Navigator.of(context).push(
                        MaterialPageRoute<void>(builder: (_) => const MyDramasPage()),
                      ),
                      icon: const Icon(Icons.video_library_outlined, size: 16),
                      label: const Text('我的短剧'),
                    ),
                    const Text(
                      '本地与挂载剧集 · 无需配置外站',
                      style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                    ),
                  ],
                ),
              ),
            ),
          Expanded(
            child:
                !app.isLoggedIn
                    ? const AveraEmptyState(
                      icon: Icons.lock_outline_rounded,
                      title: '请先登录账号',
                      subtitle: '热门短剧仅对当前登录账号展示。登录或切回有效账号后将自动读取。',
                    )
                    : st != null && st.catalogAvailable
                    ? _DramaCatalog(
                      key: ValueKey('catalog-$_epoch-$_loadedScopeKey'),
                      admin: st.canFetch,
                      browse: widget.browse && _epoch == 0,
                      following: widget.following,
                      own: library,
                    )
                    : library,
          ),
        ],
      ),
    );
  }

  Widget _buildActionBar(
    Gradient ctaGradient,
    AveraPalette pal,
    _ShortDramaState st,
    bool standaloneEmpty,
    int followingCount,
  ) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (st.canFetch)
                Opacity(
                  opacity: (_isBusy || _loading) ? 0.45 : 1.0,
                  child: GestureDetector(
                    onTap: _handleSniff,
                    child: Container(
                      constraints: const BoxConstraints(minHeight: 34),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        gradient: ctaGradient,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.refresh_rounded,
                            size: 14,
                            color: pal.onAccent,
                          ),
                          const SizedBox(width: 5),
                          Text(
                            _busyType == 'sniff' ? '嗅探中…' : '手动嗅探',
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.w600,
                              color: pal.onAccent,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              if (!standaloneEmpty)
                GestureDetector(
                  onTap: () => setState(() => _sourcesOpen = !_sourcesOpen),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 34),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 7,
                    ),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      border: Border.all(
                        color:
                            _sourcesOpen
                                ? pal.ink.withValues(alpha: 0.45)
                                : AveraTokens.stroke,
                        width: 0.75,
                      ),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.tune_rounded, size: 14, color: pal.ink),
                        const SizedBox(width: 5),
                        Text(
                          _sourcesOpen ? '收起来源 ▴' : '管理来源 ▾',
                          style: const TextStyle(
                            fontSize: 12.5,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        if (st.feeds.isNotEmpty) ...[
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 6,
                              vertical: 1,
                            ),
                            decoration: BoxDecoration(
                              color: pal.accent.withValues(alpha: 0.18),
                              borderRadius: BorderRadius.circular(
                                AveraTokens.rPill,
                              ),
                            ),
                            child: Text(
                              '${st.feeds.length}',
                              style: TextStyle(fontSize: 10.5, color: pal.ink),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
              if (st.items.isNotEmpty)
                GestureDetector(
                  onTap: () => setState(() => _onlyFollowing = !_onlyFollowing),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 34),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 7,
                    ),
                    decoration: BoxDecoration(
                      color:
                          _onlyFollowing
                              ? pal.accent.withValues(alpha: 0.20)
                              : pal.cardHi,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      border: Border.all(
                        color:
                            _onlyFollowing
                                ? pal.ink.withValues(alpha: 0.46)
                                : AveraTokens.stroke,
                        width: 0.75,
                      ),
                    ),
                    child: Text(
                      '只看追更 ($followingCount)',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight:
                            _onlyFollowing
                                ? FontWeight.w600
                                : FontWeight.normal,
                        color: _onlyFollowing ? pal.ink : AveraTokens.textDim,
                      ),
                    ),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            !st.canFetch ? '可以直接粘贴剧目列表。更新站外榜单需要管理员权限。' : '追更的短剧排在前面。只保留你点选的资源。',
            style: const TextStyle(
              fontSize: 11.5,
              color: AveraTokens.textFaint,
              height: 1.45,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildFeedbackBanner(AveraPalette pal) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: pal.accent.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: pal.ink.withValues(alpha: 0.42), width: 0.75),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              _feedbackText,
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.textPrimary,
                height: 1.4,
              ),
            ),
          ),
          const SizedBox(width: 8),
          GestureDetector(
            onTap: () => setState(() => _feedbackText = ''),
            child: const Text(
              '关闭',
              style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildWarningBanner(
    AveraPalette pal,
    List<_ShortDramaFeed> warningFeeds,
  ) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AveraTokens.gold.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: AveraTokens.gold.withValues(alpha: 0.36),
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '部分来源更新异常，已保留现有结果（${warningFeeds.length} 个）',
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.gold,
                  ),
                ),
              ),
              if (_canFetchNow) ...[
                const SizedBox(width: 8),
                GestureDetector(
                  onTap: _handleSniff,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 9,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      border: Border.all(color: AveraTokens.stroke, width: 0.5),
                    ),
                    child: const Text(
                      '重试嗅探',
                      style: TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                ),
              ],
            ],
          ),
          const SizedBox(height: 6),
          for (final wf in warningFeeds.take(3))
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '${wf.name}：${wf.warning}',
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textDim,
                  height: 1.4,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildErrorBanner(AveraPalette pal, Color dangerColor) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: dangerColor.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: dangerColor.withValues(alpha: 0.42),
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            _errorText,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textPrimary,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              GestureDetector(
                onTap: () {
                  if (_errorCanRetrySniff && _canFetchNow) {
                    _handleSniff();
                  } else {
                    _fetchState();
                  }
                },
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: pal.cardHi,
                    borderRadius: BorderRadius.circular(AveraTokens.rPill),
                    border: Border.all(color: AveraTokens.stroke, width: 0.6),
                  ),
                  child: Text(
                    _errorCanRetrySniff && _canFetchNow ? '重试嗅探' : '重新加载',
                    style: const TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w500,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
              ),
              GestureDetector(
                onTap:
                    () => setState(() {
                      _errorText = '';
                      _errorCanRetrySniff = false;
                    }),
                child: const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 8, vertical: 5),
                  child: Text(
                    '关闭',
                    style: TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildSourceManager(
    Gradient ctaGradient,
    AveraPalette pal,
    Color dangerColor,
    List<_ShortDramaFeed> feeds,
    bool standaloneEmpty,
  ) {
    final importing = _busyType == 'import';
    final canSubmit = !_isBusy && _sourceContentCtrl.text.trim().isNotEmpty;

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      standaloneEmpty ? '添加来源，开始发现热门短剧' : '管理来源',
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      _canFetchNow
                          ? '每行粘贴一组剧名和链接，或一个公开 RSS / JSON 地址。请勿填写登录信息。'
                          : '每行粘贴一组剧名和链接，也可以粘贴 RSS 或 JSON 内容。',
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textDim,
                        height: 1.45,
                      ),
                    ),
                  ],
                ),
              ),
              if (!standaloneEmpty) ...[
                const SizedBox(width: 8),
                GestureDetector(
                  onTap: () => setState(() => _sourcesOpen = false),
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      border: Border.all(color: AveraTokens.stroke, width: 0.5),
                    ),
                    child: const Text(
                      '收起',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
                ),
              ],
            ],
          ),
          const SizedBox(height: 12),
          const Text(
            '来源名称（可选）',
            style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
          ),
          const SizedBox(height: 6),
          TextField(
            controller: _sourceNameCtrl,
            enabled: !importing,
            style: const TextStyle(
              fontSize: 13,
              color: AveraTokens.textPrimary,
            ),
            decoration: InputDecoration(
              hintText: '例如：周末追更单',
              hintStyle: const TextStyle(
                fontSize: 13,
                color: AveraTokens.textFaint,
              ),
              filled: true,
              fillColor: pal.cardHi,
              isDense: true,
              contentPadding: const EdgeInsets.symmetric(
                horizontal: 12,
                vertical: 10,
              ),
              enabledBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: const BorderSide(
                  color: AveraTokens.stroke,
                  width: 0.75,
                ),
              ),
              focusedBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: BorderSide(
                  color: pal.ink.withValues(alpha: 0.55),
                  width: 0.9,
                ),
              ),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: const BorderSide(
                  color: AveraTokens.stroke,
                  width: 0.75,
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          const Text(
            '榜单或剧目链接内容（支持多行）',
            style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
          ),
          const SizedBox(height: 6),
          TextField(
            controller: _sourceContentCtrl,
            enabled: !importing,
            minLines: 4,
            maxLines: 7,
            onChanged: (_) => setState(() {}),
            style: const TextStyle(
              fontSize: 13,
              color: AveraTokens.textPrimary,
              height: 1.4,
            ),
            decoration: InputDecoration(
              hintText: '剧名 第 1 集 链接…',
              hintStyle: const TextStyle(
                fontSize: 13,
                color: AveraTokens.textFaint,
              ),
              filled: true,
              fillColor: pal.cardHi,
              contentPadding: const EdgeInsets.all(10),
              enabledBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: const BorderSide(
                  color: AveraTokens.stroke,
                  width: 0.75,
                ),
              ),
              focusedBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: BorderSide(
                  color: pal.ink.withValues(alpha: 0.55),
                  width: 0.9,
                ),
              ),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: const BorderSide(
                  color: AveraTokens.stroke,
                  width: 0.75,
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 10,
            runSpacing: 8,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              const Text(
                '同名摘录会替换原列表，已留在订阅池的内容不受影响。',
                style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
              ),
              Opacity(
                opacity: canSubmit ? 1.0 : 0.45,
                child: GestureDetector(
                  onTap: canSubmit ? _handleImport : null,
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 36),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      gradient: ctaGradient,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                    ),
                    child: Text(
                      importing ? '正在添加…' : '+ 添加来源',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: pal.onAccent,
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          if (feeds.isNotEmpty) ...[
            const SizedBox(height: 12),
            const Divider(color: AveraTokens.stroke, height: 1, thickness: 0.5),
            const SizedBox(height: 10),
            Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 8,
              runSpacing: 4,
              children: [
                Text(
                  '已添加来源（${feeds.length}）',
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const Text(
                  '移除不影响订阅池',
                  style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                ),
              ],
            ),
            const SizedBox(height: 8),
            for (final feed in feeds) ...[
              _buildFeedRow(pal, dangerColor, feed),
              const SizedBox(height: 8),
            ],
          ],
        ],
      ),
    );
  }

  Widget _buildFeedRow(
    AveraPalette pal,
    Color dangerColor,
    _ShortDramaFeed feed,
  ) {
    final confirming = _confirmRemoveId == feed.id;
    final removing = _busyType == 'remove' && _busyTarget == '${feed.id}';
    final updated = _formatUpdatedAt(feed.updatedAt);

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                feed.name,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: pal.accent.withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                ),
                child: Text(
                  _modeLabel(feed.mode),
                  style: TextStyle(fontSize: 10.5, color: pal.ink),
                ),
              ),
              Text(
                '${feed.count} 条',
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textDim,
                ),
              ),
              if (updated.isNotEmpty)
                Text(
                  '更新 $updated',
                  style: const TextStyle(
                    fontSize: 11,
                    color: AveraTokens.textFaint,
                  ),
                ),
            ],
          ),
          if (feed.warning.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              '提示：${feed.warning}',
              style: const TextStyle(
                fontSize: 11,
                color: AveraTokens.gold,
                height: 1.4,
              ),
            ),
          ],
          if (_canFetchNow &&
              _state?.feedTools == true &&
              feed.mode == 'feed' &&
              !confirming)
            _feedTools(feed.id),
          const SizedBox(height: 8),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              if (confirming) ...[
                const Text(
                  '确认移除？',
                  style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                ),
                const SizedBox(width: 8),
                Opacity(
                  opacity: _isBusy ? 0.5 : 1.0,
                  child: GestureDetector(
                    onTap: () => _handleRemoveFeed(feed.id),
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 5,
                      ),
                      decoration: BoxDecoration(
                        color: dangerColor.withValues(alpha: 0.28),
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                        border: Border.all(
                          color: dangerColor.withValues(alpha: 0.58),
                          width: 0.75,
                        ),
                      ),
                      child: Text(
                        removing ? '移除中…' : '确认移除',
                        style: const TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                GestureDetector(
                  onTap: () => setState(() => _confirmRemoveId = null),
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      border: Border.all(color: AveraTokens.stroke, width: 0.5),
                    ),
                    child: const Text(
                      '取消',
                      style: TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
                ),
              ] else
                Opacity(
                  opacity: _isBusy ? 0.45 : 1.0,
                  child: GestureDetector(
                    onTap: () {
                      if (!_isBusy) {
                        setState(() {
                          _editFeed(null);
                          _confirmRemoveId = feed.id;
                        });
                      }
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 5,
                      ),
                      decoration: BoxDecoration(
                        color: dangerColor.withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                        border: Border.all(
                          color: dangerColor.withValues(alpha: 0.35),
                          width: 0.5,
                        ),
                      ),
                      child: Text(
                        '移除',
                        style: TextStyle(fontSize: 11.5, color: dangerColor),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildDramaCard(
    Gradient ctaGradient,
    AveraPalette pal,
    _ShortDramaItem item,
  ) {
    final expanded = _expandedKeys.contains(item.key);
    final followBusy = _busyType == 'follow' && _busyTarget == item.key;
    final savedCount = item.savedCount;
    final clues =
        item.library?.episodes.isNotEmpty == true
            ? item.episodes.where((ep) => ep.kind != 'page').toList()
            : item.episodes;
    final epMeta =
        (item.episodeCount > 0 ? '${item.episodeCount} 集' : '') +
        (item.episodeCount != item.episodes.length
            ? '${item.episodeCount > 0 ? ' · ' : ''}${item.episodes.length} 条线索'
            : '');

    return Container(
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color:
              expanded ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: () => _toggleExpand(item.key),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  LayoutBuilder(
                    builder: (_, box) {
                      final narrow = box.maxWidth < 310;
                      final posterW = narrow ? 64.0 : 74.0;
                      final posterH = narrow ? 90.0 : 104.0;
                      return Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          _DramaPoster(
                            url: item.posterUrl,
                            title: item.title,
                            width: posterW,
                            height: posterH,
                          ),
                          const SizedBox(width: 11),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  item.title,
                                  maxLines: 3,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 15,
                                    fontWeight: FontWeight.w700,
                                    color: AveraTokens.textPrimary,
                                    height: 1.35,
                                  ),
                                ),
                                const SizedBox(height: 5),
                                Wrap(
                                  spacing: 6,
                                  runSpacing: 4,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  children: [
                                    if (item.ranked && item.rank > 0)
                                      _DramaBadge(
                                        label:
                                            '${item.rankSource.isNotEmpty ? item.rankSource : '来源榜'} · 第 ${item.rank} 名',
                                        fillColor:
                                            item.rank <= 3
                                                ? AveraTokens.gold.withValues(
                                                  alpha: 0.16,
                                                )
                                                : pal.accent.withValues(
                                                  alpha: 0.18,
                                                ),
                                        borderColor:
                                            item.rank <= 3
                                                ? AveraTokens.gold.withValues(
                                                  alpha: 0.42,
                                                )
                                                : pal.ink.withValues(
                                                  alpha: 0.38,
                                                ),
                                        textColor:
                                            item.rank <= 3
                                                ? AveraTokens.gold
                                                : pal.ink,
                                        bold: true,
                                      )
                                    else
                                      _DramaBadge(
                                        label:
                                            item.sources.length > 1
                                                ? '${item.sources.length} 个来源'
                                                : item.sources.isNotEmpty
                                                ? item.sources.first
                                                : '已收录',
                                        fillColor: pal.cardHi,
                                        borderColor: AveraTokens.stroke,
                                        textColor: AveraTokens.textDim,
                                      ),
                                    if (item.ranked && item.sources.length > 1)
                                      _DramaBadge(
                                        label: '${item.sources.length} 个来源',
                                        fillColor: pal.cardHi,
                                        borderColor: AveraTokens.stroke,
                                        textColor: AveraTokens.textDim,
                                      ),
                                    if (epMeta.isNotEmpty)
                                      _DramaBadge(
                                        label: epMeta,
                                        fillColor: pal.cardHi,
                                        borderColor: AveraTokens.stroke,
                                        textColor: AveraTokens.textDim,
                                      ),
                                  ],
                                ),
                                _DramaStatusSummary(
                                  pal: pal,
                                  library: item.library,
                                  following: item.following,
                                  savedPoolCount: savedCount,
                                ),
                              ],
                            ),
                          ),
                        ],
                      );
                    },
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    alignment: WrapAlignment.spaceBetween,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      Wrap(
                        spacing: 5,
                        runSpacing: 4,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          for (final src in item.sources.take(3))
                            ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: 140),
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 7,
                                  vertical: 2,
                                ),
                                decoration: BoxDecoration(
                                  color: pal.cardHi,
                                  borderRadius: BorderRadius.circular(
                                    AveraTokens.rPill,
                                  ),
                                  border: Border.all(
                                    color: AveraTokens.stroke,
                                    width: 0.5,
                                  ),
                                ),
                                child: Text(
                                  src,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 11,
                                    color: AveraTokens.textDim,
                                  ),
                                ),
                              ),
                            ),
                          if (item.sources.length > 3)
                            Text(
                              '+${item.sources.length - 3}',
                              style: const TextStyle(
                                fontSize: 11,
                                color: AveraTokens.textFaint,
                              ),
                            ),
                        ],
                      ),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Opacity(
                            opacity: _isBusy ? 0.5 : 1.0,
                            child: GestureDetector(
                              onTap: () => _handleFollow(item),
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 11,
                                  vertical: 5,
                                ),
                                decoration: BoxDecoration(
                                  color:
                                      item.following
                                          ? pal.accent.withValues(alpha: 0.20)
                                          : pal.cardHi,
                                  borderRadius: BorderRadius.circular(
                                    AveraTokens.rPill,
                                  ),
                                  border: Border.all(
                                    color:
                                        item.following
                                            ? pal.ink.withValues(alpha: 0.46)
                                            : AveraTokens.stroke,
                                    width: 0.75,
                                  ),
                                ),
                                child: Text(
                                  followBusy
                                      ? '处理中…'
                                      : (item.following ? '已追更' : '追更'),
                                  style: TextStyle(
                                    fontSize: 11.5,
                                    fontWeight:
                                        item.following
                                            ? FontWeight.w600
                                            : FontWeight.normal,
                                    color:
                                        item.following
                                            ? pal.ink
                                            : AveraTokens.textPrimary,
                                  ),
                                ),
                              ),
                            ),
                          ),
                          Text(
                            expanded ? '收起分集 ▴' : '展开分集 ▾',
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w500,
                              color: pal.ink,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          if (expanded) ...[
            const Divider(color: AveraTokens.stroke, height: 1, thickness: 0.5),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (item.library != null &&
                      (item.library!.episodes.isNotEmpty ||
                          item.library!.note.isNotEmpty)) ...[
                    _DramaLibraryPanel(
                      key: ValueKey('own-lib-${item.key}'),
                      pal: pal,
                      library: item.library,
                      legacyEpisodeNumbers: const [],
                      freshNumbers: const <int>{},
                      checkedAt: '',
                      disabled: false,
                      checking: false,
                      active: true,
                      manage: _canFetchNow,
                      following: item.following,
                      reference: false,
                      onOpenVersion: (v) => _openDramaVersion(context, v),
                    ),
                    if (clues.isNotEmpty) ...[
                      const SizedBox(height: 10),
                      const Divider(
                        color: AveraTokens.stroke,
                        height: 1,
                        thickness: 0.5,
                      ),
                      const SizedBox(height: 10),
                      Text(
                        '来源线索（${clues.length} 条）',
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      const SizedBox(height: 8),
                    ],
                  ],
                  if (clues.isEmpty &&
                      (item.library == null ||
                          (item.library!.episodes.isEmpty &&
                              item.library!.note.isEmpty)))
                    const Padding(
                      padding: EdgeInsets.symmetric(vertical: 8),
                      child: Text(
                        '当前来源暂未列出具体分集',
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          fontSize: 12,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    )
                  else if (clues.isNotEmpty) ...[
                    for (var i = 0; i < clues.length; i++) ...[
                      _buildEpisodeRow(ctaGradient, pal, clues[i]),
                      if (i + 1 < clues.length) const SizedBox(height: 8),
                    ],
                    if (item.hasKeepableEpisodes) ...[
                      const SizedBox(height: 8),
                      const Text(
                        '留在订阅池的剧集不会自动下载。',
                        style: TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textFaint,
                        ),
                      ),
                    ],
                  ],
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildEpisodeRow(
    Gradient ctaGradient,
    AveraPalette pal,
    _ShortDramaEpisode ep,
  ) {
    final keeping = _busyType == 'keep' && _busyTarget == '${ep.id}';
    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: pal.accent.withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Text(
                  ep.label,
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w600,
                    color: pal.ink,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(6),
                ),
                child: Text(
                  _kindLabel(ep.kind),
                  style: const TextStyle(
                    fontSize: 10.5,
                    color: AveraTokens.textDim,
                  ),
                ),
              ),
              if (ep.sizeText.isNotEmpty)
                Text(
                  ep.sizeText,
                  style: const TextStyle(
                    fontSize: 11,
                    color: AveraTokens.textFaint,
                  ),
                ),
            ],
          ),
          if (ep.title.isNotEmpty && ep.title != ep.label) ...[
            const SizedBox(height: 6),
            Text(
              ep.title,
              style: const TextStyle(
                fontSize: 12.5,
                color: AveraTokens.textPrimary,
                height: 1.4,
              ),
            ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                ep.sources.isNotEmpty
                    ? '来源：${ep.sources.join(' · ')}'
                    : '来源：未标注',
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textFaint,
                  height: 1.4,
                ),
              ),
              if (ep.kind == 'page')
                _DramaBadge(
                  label: '仅记录',
                  fillColor: pal.card,
                  borderColor: AveraTokens.stroke,
                  textColor: AveraTokens.textFaint,
                )
              else if (ep.saved)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: pal.accent.withValues(alpha: 0.18),
                    borderRadius: BorderRadius.circular(AveraTokens.rPill),
                    border: Border.all(
                      color: pal.ink.withValues(alpha: 0.42),
                      width: 0.6,
                    ),
                  ),
                  child: Text(
                    '✓ 已在订阅池',
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      color: pal.ink,
                    ),
                  ),
                )
              else
                Opacity(
                  opacity: _isBusy ? 0.45 : 1.0,
                  child: GestureDetector(
                    onTap: () => _handleKeep(ep),
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 11,
                        vertical: 6,
                      ),
                      decoration: BoxDecoration(
                        gradient: ctaGradient,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Text(
                        keeping ? '留存中…' : '+ 留在订阅池',
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: pal.onAccent,
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildLoadingCard(AveraPalette pal) {
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 28, horizontal: 16),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          SizedBox(
            width: 24,
            height: 24,
            child: CircularProgressIndicator(strokeWidth: 2.2, color: pal.ink),
          ),
          const SizedBox(height: 10),
          const Text(
            '正在读取热门短剧…',
            style: TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 4),
          const Text(
            '仅显示已同步的内容',
            style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
          ),
        ],
      ),
    );
  }

  Widget _buildInitialErrorCard(AveraPalette pal) {
    return Container(
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          const Text(
            '暂时无法打开热门短剧',
            style: TextStyle(
              fontSize: 15,
              fontWeight: FontWeight.w700,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 8),
          Text(
            _errorText,
            textAlign: TextAlign.center,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textDim,
              height: 1.45,
            ),
          ),
          const SizedBox(height: 14),
          GlassPrimaryButton(label: '重新加载', height: 36, onTap: _fetchState),
        ],
      ),
    );
  }

  Widget _buildNoItemsCard(Gradient ctaGradient, AveraPalette pal) {
    return Container(
      padding: const EdgeInsets.all(22),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          const Text(
            '还没有拿到剧目内容',
            style: TextStyle(
              fontSize: 15,
              fontWeight: FontWeight.w700,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 8),
          Text(
            _canFetchNow ? '点「手动嗅探」检查更新，或添加其他来源。' : '还没找到剧目。可以在「管理来源」粘贴新的列表。',
            textAlign: TextAlign.center,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textDim,
              height: 1.45,
            ),
          ),
          const SizedBox(height: 14),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.center,
            children: [
              if (_canFetchNow)
                Opacity(
                  opacity: _isBusy ? 0.45 : 1.0,
                  child: GestureDetector(
                    onTap: _handleSniff,
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 16,
                        vertical: 8,
                      ),
                      decoration: BoxDecoration(
                        gradient: ctaGradient,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Text(
                        _busyType == 'sniff' ? '嗅探中…' : '立即手动嗅探',
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w600,
                          color: pal.onAccent,
                        ),
                      ),
                    ),
                  ),
                ),
              GestureDetector(
                onTap: () => setState(() => _sourcesOpen = true),
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: pal.cardHi,
                    borderRadius: BorderRadius.circular(AveraTokens.rPill),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: const Text(
                    '管理来源',
                    style: TextStyle(
                      fontSize: 12.5,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildNoFollowingCard(AveraPalette pal) {
    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          const Text(
            '还没有追更的短剧',
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 6),
          const Text(
            '在短剧旁点「追更」，它就会排在前面。',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
          ),
          const SizedBox(height: 12),
          GestureDetector(
            onTap: () => setState(() => _onlyFollowing = false),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
              decoration: BoxDecoration(
                color: pal.accent.withValues(alpha: 0.18),
                borderRadius: BorderRadius.circular(AveraTokens.rPill),
                border: Border.all(
                  color: pal.ink.withValues(alpha: 0.42),
                  width: 0.6,
                ),
              ),
              child: Text(
                '查看全部剧目',
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: pal.ink,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
