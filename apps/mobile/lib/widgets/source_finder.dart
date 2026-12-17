import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'stored_links.dart';

const Set<String> _retryableSources = <String>{'javdb', 'javbus', 'sukebei'};

final RegExp _invalidCodeRe = RegExp(r'[/?#]');
final RegExp _unsafeTextRe = RegExp(
  r'(://|magnet:|ed2k:|www\.|[a-zA-Z]:\\|\\\\|/(?:mnt|volume\d*|data|media|srv|home|users|var|tmp)/|提取码|访问码|密码|口令|\b(?:pwd|pass|passwd|password|secret|token)\s*[:=])',
  caseSensitive: false,
);

class SourceFinderSheet extends StatefulWidget {
  const SourceFinderSheet({
    super.key,
    required this.itemId,
    required this.code,
    required this.title,
    required this.canSniff,
    required this.onChanged,
    required this.onRepair,
    this.poolItemId,
    this.canonicalKey = '',
  });

  final int itemId;
  final String code;
  final String title;
  final bool canSniff;
  final VoidCallback onChanged;
  final VoidCallback onRepair;
  final int? poolItemId;
  final String canonicalKey;

  @override
  State<SourceFinderSheet> createState() => _SourceFinderSheetState();
}

class _SourceFinderSheetState extends State<SourceFinderSheet>
    with WidgetsBindingObserver {
  final TextEditingController _queryCtrl = TextEditingController();

  String _boundScope = '';
  String? _account;
  bool _summaryFailed = false;
  bool _closing = false;
  int _sniffSeq = 0;
  int _fileSeq = 0;
  int _pairSeq = 0;
  int _choicesSeq = 0;
  int _saveSeq = 0;
  DownloadChoices? _downloadChoices;
  final Set<String> _savingUris = <String>{};
  final Set<String> _savedUris = <String>{};
  bool _noticeCanViewSaved = false;

  // Sniff state
  List<_LinkRow> _links = const <_LinkRow>[];
  List<String> _failedSources = const <String>[];
  bool _loadingLinks = false;
  bool _sniffing = false;
  bool _sniffDone = false;
  bool _skippedUnreleased = false;
  String? _sniffError;

  // Admin file-match state
  bool _filesOpen = false;
  bool _filesLoading = false;
  bool _filesMore = false;
  String _filesTarget = '';
  String _activeQuery = '';
  List<int> _offsetHistory = <int>[0];
  int _lastPageCount = 0;
  List<_FileRow> _fileItems = const <_FileRow>[];
  List<_FileRow> _assignedFiles = const <_FileRow>[];
  String? _filesError;
  String? _queryHint;

  // Confirm & submit state
  _FileRow? _pick;
  bool _pickIsUndo = false;
  bool _pairBusy = false;
  String? _pairError;
  String? _notice;

  bool get _effectiveCanSniff {
    final c = widget.code.trim();
    return widget.canSniff &&
        c.isNotEmpty &&
        !c.startsWith('NONSTD-') &&
        !_invalidCodeRe.hasMatch(c);
  }

  String _scopeOf(AveraAppState app) {
    if (!app.isLoggedIn || !app.api.hasAuth) return '';
    final key = app.api.sessionKey.trim();
    if (key.isEmpty) return '';
    return '$key|${app.currentUser.id}|${app.role}|${app.isAdmin ? 1 : 0}|${app.canDownload ? 1 : 0}|${widget.itemId}|${widget.poolItemId ?? 0}|${widget.code.trim()}|${widget.canonicalKey.trim()}|${widget.canSniff}';
  }

  bool _hasDownloadPerm(AveraAppState app) =>
      app.isLoggedIn &&
      app.api.hasAuth &&
      app.canDownload &&
      app.role.trim().toLowerCase() != 'demo';

  bool _canSaveToCenter(AveraAppState app) =>
      _hasDownloadPerm(app) && _downloadChoices?.linkShelf == true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _queryCtrl.text = widget.code.trim();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncScope();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _choicesSeq++;
      _saveSeq++;
      if (mounted) {
        setState(() {
          _downloadChoices = null;
          _savingUris.clear();
          _savedUris.clear();
          _notice = null;
          _noticeCanViewSaved = false;
        });
      } else {
        _downloadChoices = null;
        _savingUris.clear();
        _savedUris.clear();
      }
    } else if (state == AppLifecycleState.resumed &&
        mounted &&
        !_closing &&
        _downloadChoices == null &&
        _effectiveCanSniff) {
      final app = AveraAppScope.of(context);
      final scope = _scopeOf(app);
      if (scope.isNotEmpty && scope == _boundScope && _hasDownloadPerm(app)) {
        unawaited(_loadDownloadChoices(app, scope));
      }
    }
  }

  @override
  void didUpdateWidget(covariant SourceFinderSheet oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.itemId != widget.itemId ||
        oldWidget.poolItemId != widget.poolItemId ||
        oldWidget.code != widget.code ||
        oldWidget.canonicalKey != widget.canonicalKey ||
        oldWidget.canSniff != widget.canSniff) {
      _syncScope();
    }
  }

  @override
  void dispose() {
    _sniffSeq++;
    _fileSeq++;
    _pairSeq++;
    _choicesSeq++;
    _saveSeq++;
    WidgetsBinding.instance.removeObserver(this);
    _queryCtrl.dispose();
    super.dispose();
  }

  void _syncScope() {
    final app = AveraAppScope.of(context);
    final next = _scopeOf(app);
    final account =
        '${app.api.sessionKey}|${app.currentUser.id}|${app.role}|${app.isAdmin}|${app.canDownload}';
    _account ??= account;
    if (next.isEmpty || _closing || account != _account) {
      final shouldPop = !_closing;
      _resetAll('');
      _closing = true;
      if (shouldPop) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted &&
              _closing &&
              ModalRoute.of(context)?.isCurrent == true &&
              Navigator.of(context).canPop()) {
            Navigator.of(context).pop();
          }
        });
      }
      return;
    }
    if (next == _boundScope) return;
    _resetAll(next);
    _queryCtrl.text = widget.code.trim();
    if (widget.itemId <= 0 && (widget.poolItemId ?? 0) <= 0) return;
    if (_effectiveCanSniff) {
      _loadCachedLinks(app, next);
      if (_hasDownloadPerm(app)) {
        unawaited(_loadDownloadChoices(app, next));
      }
    }
    if (app.isAdmin && widget.itemId > 0) {
      _loadAssignedSummary(app, next);
    }
  }

  void _resetAll(String scope) {
    _boundScope = scope;
    _summaryFailed = false;
    _closing = false;
    _sniffSeq++;
    _fileSeq++;
    _pairSeq++;
    _choicesSeq++;
    _saveSeq++;
    _downloadChoices = null;
    _savingUris.clear();
    _savedUris.clear();
    _noticeCanViewSaved = false;
    _links = const <_LinkRow>[];
    _failedSources = const <String>[];
    _loadingLinks = false;
    _sniffing = false;
    _sniffDone = false;
    _skippedUnreleased = false;
    _sniffError = null;
    _filesOpen = false;
    _filesLoading = false;
    _filesMore = false;
    _filesTarget = '';
    _activeQuery = '';
    _offsetHistory = <int>[0];
    _lastPageCount = 0;
    _fileItems = const <_FileRow>[];
    _assignedFiles = const <_FileRow>[];
    _filesError = null;
    _queryHint = null;
    _pick = null;
    _pickIsUndo = false;
    _pairBusy = false;
    _pairError = null;
    _notice = null;
  }

  Future<void> _loadDownloadChoices(AveraAppState app, String reqScope) async {
    if (!_hasDownloadPerm(app)) return;
    final seq = ++_choicesSeq;
    try {
      final res = await app.api.getDownloadChoices();
      if (!mounted || seq != _choicesSeq || _scopeOf(AveraAppScope.of(context)) != reqScope) {
        return;
      }
      setState(() => _downloadChoices = res);
    } catch (_) {}
  }

  void _openStoredLinks() {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!_canSaveToCenter(app) || _scopeOf(app) != _boundScope) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => StoredLinksPage(initialChoices: _downloadChoices),
      ),
    );
  }

  Future<void> _saveLink(_LinkRow row, int index) async {
    final uri = row.uri.trim();
    final lower = uri.toLowerCase();
    if (!(lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|')) ||
        RegExp(r'[\x00-\x1f\x7f]').hasMatch(uri)) {
      return;
    }
    final app = AveraAppScope.of(context);
    final reqScope = _boundScope;
    if (reqScope.isEmpty ||
        _scopeOf(app) != reqScope ||
        !_canSaveToCenter(app) ||
        _savingUris.contains(uri)) {
      return;
    }

    final saveEpoch = _saveSeq;
    setState(() {
      _savingUris.add(uri);
      _notice = null;
      _noticeCanViewSaved = false;
    });
    try {
      final poolId = widget.poolItemId;
      final ({bool created, String id}) res;
      if (poolId != null && poolId > 0) {
        res = await app.api.saveDownloadLink(
          selectedUri: uri,
          itemId: poolId,
          origin: 'discovery',
        );
      } else {
        final rawCk =
            widget.canonicalKey.trim().isNotEmpty
                ? widget.canonicalKey.trim()
                : widget.code.trim();
        final reliableCode =
            rawCk.isNotEmpty &&
            !rawCk.startsWith('NONSTD-') &&
            !_invalidCodeRe.hasMatch(rawCk);
        final rawTitle = widget.title.trim();
        final safeTitle =
            (rawTitle.isNotEmpty && !_isUnsafeText(rawTitle))
                ? rawTitle
                : _safeResourceName(row.title, row.label, index);
        if (reliableCode) {
          res = await app.api.saveDownloadLink(
            selectedUri: uri,
            catalogId: widget.itemId > 0 ? widget.itemId : null,
            canonicalKey: rawCk,
            title: safeTitle,
            origin: 'sniff',
          );
        } else {
          res = await app.api.saveDownloadLink(
            selectedUri: uri,
            title: safeTitle,
            origin: 'discovery',
          );
        }
      }
      if (!mounted ||
          saveEpoch != _saveSeq ||
          _scopeOf(AveraAppScope.of(context)) != reqScope) {
        return;
      }
      setState(() {
        _savingUris.remove(uri);
        _savedUris.add(uri);
        _notice = res.created ? '链接已保存，尚未下载' : '该链接已在下载中心已存链接中';
        _noticeCanViewSaved = true;
      });
    } catch (_) {
      if (!mounted ||
          saveEpoch != _saveSeq ||
          _scopeOf(AveraAppScope.of(context)) != reqScope) {
        return;
      }
      setState(() {
        _savingUris.remove(uri);
        _notice = '保存链接失败，请稍后重试';
        _noticeCanViewSaved = false;
      });
    }
  }

  Future<void> _copyText(String value, String label) async {
    final text = value.trim();
    final reqScope = _boundScope;
    if (text.isEmpty ||
        reqScope.isEmpty ||
        _scopeOf(AveraAppScope.of(context)) != reqScope) {
      return;
    }
    try {
      await Clipboard.setData(ClipboardData(text: text));
      if (!mounted || _boundScope != reqScope) return;
      setState(() {
        _notice = '已复制$label';
        _noticeCanViewSaved = false;
      });
    } catch (_) {
      if (!mounted || _boundScope != reqScope) return;
      setState(() {
        _notice = '复制失败，请重试';
        _noticeCanViewSaved = false;
      });
    }
  }

  Future<void> _loadCachedLinks(AveraAppState app, String reqScope) async {
    final code = widget.code.trim();
    if (code.isEmpty || !_effectiveCanSniff) return;
    final seq = ++_sniffSeq;
    _loadingLinks = true;
    try {
      final res = await app.api.getJson(
        '/api/v1/ingest/sniff/${Uri.encodeComponent(code)}',
      );
      if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _links = _parseLinks(res['items']);
        _loadingLinks = false;
      });
    } catch (_) {
      if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
      setState(() => _loadingLinks = false);
    }
  }

  Future<void> _runSniff([String? source]) async {
    if (_sniffing || !_effectiveCanSniff) return;
    if (source != null && !_retryableSources.contains(source)) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeOf(app);
    final code = widget.code.trim();
    if (reqScope.isEmpty || reqScope != _boundScope || code.isEmpty) return;
    final seq = ++_sniffSeq;
    setState(() {
      _loadingLinks = false;
      _sniffing = true;
      _sniffError = null;
      _notice = null;
    });
    try {
      final encoded = Uri.encodeComponent(code);
      final res = await app.api.postJson(
        '/api/v1/ingest/sniff/$encoded/active',
        query: source != null ? <String, String>{'source': source} : null,
        body: const <String, dynamic>{},
        timeout: const Duration(seconds: 30),
      );
      if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
      final incomingFailed = _parseFailedSources(res['failed_sources']);
      final nextFailed =
          <String>{
            if (source != null) ..._failedSources.where((s) => s != source),
            for (final s in incomingFailed)
              if (source == null || !_failedSources.contains(s) || s == source)
                s,
          }.toList();
      final skipped = _asBool(res['skipped_unreleased']);
      var items = res['items'] is List ? _parseLinks(res['items']) : _links;
      try {
        final refreshed = await app.api.getJson(
          '/api/v1/ingest/sniff/$encoded',
        );
        if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
        items = _parseLinks(refreshed['items']);
      } catch (_) {}
      if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _links = items;
        _failedSources = nextFailed;
        _skippedUnreleased = skipped;
        _sniffDone = true;
        _sniffing = false;
        _sniffError = null;
      });
    } catch (_) {
      if (!mounted || seq != _sniffSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _sniffing = false;
        _sniffDone = true;
        _sniffError = '部分链接未能查完，可以再试或先复制番号。';
      });
    }
  }

  Future<void> _loadAssignedSummary(AveraAppState app, String reqScope) async {
    if (!app.isAdmin || widget.itemId <= 0) return;
    final seq = ++_fileSeq;
    try {
      final res = await app.api.getJson(
        '/api/v1/catalog/items/${widget.itemId}/files',
        query: const <String, String>{'q': '', 'offset': '0'},
      );
      if (!mounted || seq != _fileSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _filesTarget = _asString(res['target']);
        _summaryFailed = false;
        _assignedFiles =
            _parseFiles(
              res['assigned'],
            ).where((f) => f.assigned && f.ownerId == widget.itemId).toList();
      });
    } catch (_) {
      if (mounted && seq == _fileSeq && _scopeOf(app) == reqScope) {
        setState(() => _summaryFailed = true);
      }
    }
  }

  Future<void> _searchFiles({required bool reset, int? offsetOverride}) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeOf(app);
    if (!app.isAdmin ||
        reqScope.isEmpty ||
        reqScope != _boundScope ||
        widget.itemId <= 0) {
      return;
    }
    if (_pairBusy) return;
    FocusManager.instance.primaryFocus?.unfocus();
    final q = reset ? _queryCtrl.text.trim() : _activeQuery;
    if (q.isEmpty) {
      setState(() {
        _queryHint = '请输入文件名、片名或番号再查找';
        _filesError = null;
      });
      return;
    }
    final nextOffset = reset ? 0 : (offsetOverride ?? _offsetHistory.last);
    final seq = ++_fileSeq;
    setState(() {
      _activeQuery = q;
      if (reset) {
        _offsetHistory = <int>[0];
        _lastPageCount = 0;
        _pick = null;
        _pickIsUndo = false;
        _pairError = null;
      }
      _queryHint = null;
      _filesLoading = true;
      _filesError = null;
    });
    try {
      final res = await app.api.getJson(
        '/api/v1/catalog/items/${widget.itemId}/files',
        query: <String, String>{'q': q, 'offset': '$nextOffset'},
      );
      if (!mounted || seq != _fileSeq || _scopeOf(app) != reqScope) return;
      final items = _parseFiles(res['items']);
      setState(() {
        _filesTarget = _asString(res['target']);
        _fileItems = items;
        _summaryFailed = false;
        _assignedFiles =
            _parseFiles(
              res['assigned'],
            ).where((f) => f.assigned && f.ownerId == widget.itemId).toList();
        _filesMore = _asBool(res['more']);
        _lastPageCount = items.length;
        _filesLoading = false;
        _filesError = null;
      });
    } catch (_) {
      if (!mounted || seq != _fileSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _filesLoading = false;
        _filesError = '暂时无法查找，请核对片库或网络后重试。';
      });
    }
  }

  void _toggleFilesPanel() {
    if (_pairBusy) return;
    if (_filesOpen) {
      setState(() {
        _filesOpen = false;
        _pick = null;
        _pickIsUndo = false;
        _pairError = null;
        _queryHint = null;
      });
      return;
    }
    setState(() {
      _filesOpen = true;
      _pick = null;
      _pickIsUndo = false;
      _pairError = null;
    });
    if (_queryCtrl.text.trim().isNotEmpty) {
      _searchFiles(reset: true);
    } else {
      setState(() => _queryHint = '请输入文件名、片名或番号再查找');
    }
  }

  void _goNextPage() {
    if (_filesLoading || !_filesMore || _lastPageCount <= 0) return;
    final nextOffset = _offsetHistory.last + _lastPageCount;
    _offsetHistory = <int>[..._offsetHistory, nextOffset];
    _searchFiles(reset: false, offsetOverride: nextOffset);
  }

  void _goPrevPage() {
    if (_filesLoading || _offsetHistory.length <= 1) return;
    _offsetHistory = _offsetHistory.sublist(0, _offsetHistory.length - 1);
    _searchFiles(reset: false, offsetOverride: _offsetHistory.last);
  }

  Future<void> _submitPair() async {
    final pick = _pick;
    if (_pairBusy || _pairError != null || _filesLoading || pick == null) {
      return;
    }
    final app = AveraAppScope.of(context);
    final reqScope = _scopeOf(app);
    if (!app.isAdmin ||
        reqScope.isEmpty ||
        reqScope != _boundScope ||
        widget.itemId <= 0) {
      return;
    }
    final isUndo = _pickIsUndo;
    final candidates = isUndo ? _assignedFiles : _fileItems;
    if (pick.assigned != isUndo ||
        !candidates.any(
          (f) =>
              f.id == pick.id &&
              f.version == pick.version &&
              f.assigned == isUndo,
        )) {
      setState(() {
        _pick = null;
        _pickIsUndo = false;
        _pairError = '文件状态已变化，请刷新核实。';
      });
      return;
    }
    final target = _filesTarget;
    if (target.isEmpty || pick.version.isEmpty) {
      setState(() => _pairError = '文件状态已过期，请刷新核实后再试。');
      return;
    }
    final seq = ++_pairSeq;
    _fileSeq++;
    setState(() {
      _pairBusy = true;
      _pairError = null;
      _notice = null;
    });
    try {
      final res = await app.api.postJson(
        '/api/v1/catalog/items/${widget.itemId}/files',
        body: <String, dynamic>{
          'target': target,
          'source_id': pick.id,
          'version': pick.version,
          'undo': isUndo,
        },
      );
      if (!mounted || seq != _pairSeq || _scopeOf(app) != reqScope) return;
      if (!_asBool(res['ok'])) {
        setState(() {
          _pairBusy = false;
          _pairError = '未能更新归属，请刷新核实当前状态后再试。';
        });
        return;
      }
      setState(() {
        _pairBusy = false;
        _pick = null;
        _pickIsUndo = false;
        _pairError = null;
        _notice = isUndo ? '已恢复原归属' : '已指定文件归属';
        _filesTarget = '';
        _fileItems = const [];
        _assignedFiles = const [];
      });
      widget.onChanged();
      if (_filesOpen &&
          _activeQuery.isNotEmpty &&
          _queryCtrl.text.trim().isNotEmpty) {
        _searchFiles(reset: true);
      } else {
        _loadAssignedSummary(app, reqScope);
      }
    } catch (_) {
      if (!mounted || seq != _pairSeq || _scopeOf(app) != reqScope) return;
      setState(() {
        _pairBusy = false;
        _pairError = '暂时无法确认归属，请先刷新核实。';
      });
    }
  }

  void _refreshAfterPairError() {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeOf(app);
    setState(() {
      _pick = null;
      _pickIsUndo = false;
      _pairError = null;
    });
    if (_filesOpen && _activeQuery.isNotEmpty) {
      _searchFiles(reset: true);
    } else if (reqScope.isNotEmpty) {
      _loadAssignedSummary(app, reqScope);
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (_closing || _scopeOf(app).isEmpty || _boundScope != _scopeOf(app)) {
      return const SizedBox.shrink();
    }
    final pal = AveraThemeScope.paletteOf(context);
    final bottomInset = MediaQuery.viewInsetsOf(context).bottom + MediaQuery.paddingOf(context).bottom;
    final maxH = MediaQuery.sizeOf(context).height * 0.88;
    final code = widget.code.trim();
    final title = widget.title.trim();

    return PopScope(
      canPop: !_pairBusy,
      child: AnimatedPadding(
        duration: const Duration(milliseconds: 160),
        curve: Curves.easeOut,
        padding: EdgeInsets.only(bottom: bottomInset),
        child: Container(
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
          ),
          child: ConstrainedBox(
            constraints: BoxConstraints(maxHeight: maxH),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const SizedBox(height: 10),
                Container(
                  width: 36,
                  height: 4,
                  decoration: BoxDecoration(
                    color: AveraTokens.strokeHi,
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 10, 8, 8),
                  child: Row(
                    children: [
                      const Expanded(
                        child: Text(
                          '查找片源',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: AveraTokens.tTitle,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ),
                      IconButton(
                        onPressed:
                            _pairBusy
                                ? null
                                : () => Navigator.of(context).pop(),
                        icon: const Icon(
                          Icons.close_rounded,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    ],
                  ),
                ),
                const Divider(height: 1, color: AveraTokens.stroke),
                if (_notice != null)
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: pal.soft,
                      border: const Border(
                        bottom: BorderSide(color: AveraTokens.stroke),
                      ),
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          child: Wrap(
                            spacing: 8,
                            runSpacing: 4,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              Text(
                                _notice!,
                                style: TextStyle(fontSize: 12.5, color: pal.ink),
                              ),
                              if (_noticeCanViewSaved && _canSaveToCenter(app))
                                InkWell(
                                  onTap: _openStoredLinks,
                                  borderRadius: BorderRadius.circular(6),
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 4,
                                      vertical: 2,
                                    ),
                                    child: Text(
                                      '去查看',
                                      style: TextStyle(
                                        fontSize: 12.5,
                                        fontWeight: FontWeight.w700,
                                        color: pal.accent,
                                      ),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          onPressed:
                              () => setState(() {
                                _notice = null;
                                _noticeCanViewSaved = false;
                              }),
                          icon: const Icon(
                            Icons.close_rounded,
                            size: 16,
                            color: AveraTokens.textDim,
                          ),
                        ),
                      ],
                    ),
                  ),
                Flexible(
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
                    child:
                        widget.itemId <= 0 && (widget.poolItemId ?? 0) <= 0
                            ? const Padding(
                              padding: EdgeInsets.symmetric(vertical: 28),
                              child: Text(
                                '当前作品信息不可用。',
                                style: TextStyle(
                                  fontSize: 13,
                                  color: AveraTokens.textDim,
                                ),
                              ),
                            )
                            : Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                _buildItemSummary(pal, code, title),
                                const SizedBox(height: AveraTokens.gM),
                                if (_effectiveCanSniff)
                                  _buildSniffSection(pal, code, app),
                                if (app.isAdmin && widget.itemId > 0) ...[
                                  const SizedBox(height: AveraTokens.gL),
                                  const Divider(
                                    height: 1,
                                    color: AveraTokens.stroke,
                                  ),
                                  const SizedBox(height: AveraTokens.gM),
                                  _buildAdminSection(pal, code, title),
                                ],
                              ],
                            ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildItemSummary(AveraPalette pal, String code, String title) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (title.isNotEmpty)
            Text(
              title,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: AveraTokens.tBody,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
          if (code.isEmpty && title.isNotEmpty)
            _capsule(
              pal: pal,
              label: '复制片名',
              icon: Icons.copy_outlined,
              onTap: () => _copyText(title, '片名'),
            ),
          if (code.isNotEmpty) ...[
            if (title.isNotEmpty) const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  code,
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: pal.ink,
                  ),
                ),
                _capsule(
                  pal: pal,
                  icon: Icons.copy_rounded,
                  label: '复制番号',
                  onTap: () => _copyText(code, '番号'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildSniffSection(AveraPalette pal, String code, AveraAppState app) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            _capsule(
              pal: pal,
              icon: Icons.link_rounded,
              label: _sniffing ? '查找中…' : '嗅探资源链接',
              primary: true,
              onTap: _sniffing ? null : () => _runSniff(),
            ),
            if (_links.length > 1)
              _capsule(
                pal: pal,
                icon: Icons.copy_all_rounded,
                label: '复制全部',
                onTap:
                    () =>
                        _copyText(_links.map((e) => e.uri).join('\n'), '全部链接'),
              ),
          ],
        ),
        if (_failedSources.isNotEmpty) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final src in _failedSources)
                _capsule(
                  pal: pal,
                  icon: Icons.refresh_rounded,
                  label: '补查 $src',
                  onTap: _sniffing ? null : () => _runSniff(src),
                ),
              if (AveraAppScope.of(context).isAdmin)
                _capsule(
                  pal: pal,
                  icon: Icons.build_outlined,
                  label: '修复站点',
                  onTap: _pairBusy ? null : widget.onRepair,
                ),
            ],
          ),
        ],
        if (_loadingLinks && _links.isEmpty && !_sniffing) ...[
          const SizedBox(height: 10),
          const Text(
            '正在读取已有链接…',
            style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
          ),
        ],
        if (_sniffError != null) ...[
          const SizedBox(height: 8),
          Text(
            _sniffError!,
            style: const TextStyle(fontSize: 12.5, color: AveraTokens.gold),
          ),
        ] else if (_skippedUnreleased) ...[
          const SizedBox(height: 8),
          const Text(
            '尚未到发行日，可先追更。',
            style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
          ),
        ] else if (_sniffDone &&
            _links.isEmpty &&
            !_loadingLinks &&
            !_sniffing) ...[
          const SizedBox(height: 8),
          const Text(
            '暂时没有可用链接。',
            style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
          ),
        ],
        if (_links.isNotEmpty) ...[
          const SizedBox(height: 10),
          for (var i = 0; i < _links.length; i++) ...[
            if (i > 0) const SizedBox(height: 8),
            _buildLinkTile(pal, _links[i], i, app),
          ],
        ],
      ],
    );
  }

  Widget _buildLinkTile(
    AveraPalette pal,
    _LinkRow row,
    int index,
    AveraAppState app,
  ) {
    final name = _safeResourceName(row.title, row.label, index);
    final size = _safeSizeText(row.sizeText);
    final canSave = _canSaveToCenter(app);
    final saving = _savingUris.contains(row.uri);
    final saved = _savedUris.contains(row.uri);
    if (!canSave) {
      return Material(
        color: pal.cardHi,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rDefault),
          side: const BorderSide(color: AveraTokens.stroke),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: () => _copyText(row.uri, '链接'),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        name,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      if (size.isNotEmpty) ...[
                        const SizedBox(height: 3),
                        Text(
                          size,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textDim,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(width: 10),
                Icon(Icons.copy_rounded, size: 15, color: pal.ink),
                const SizedBox(width: 4),
                Text('复制', style: TextStyle(fontSize: 12, color: pal.ink)),
              ],
            ),
          ),
        ),
      );
    }
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            name,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              color: AveraTokens.textPrimary,
            ),
          ),
          if (size.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              size,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textDim,
              ),
            ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              _capsule(
                pal: pal,
                icon:
                    saved
                        ? Icons.bookmark_added_outlined
                        : Icons.bookmark_add_outlined,
                label:
                    saving
                        ? '保存中…'
                        : (saved ? '已存到下载中心' : '保存链接到下载中心'),
                active: true,
                onTap: saving ? null : () => _saveLink(row, index),
              ),
              _capsule(
                pal: pal,
                icon: Icons.copy_rounded,
                label: '复制',
                onTap: () => _copyText(row.uri, '链接'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildAdminSection(AveraPalette pal, String code, String title) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (_summaryFailed)
          TextButton(
            onPressed: _refreshAfterPairError,
            child: const Text('无法核实已指定文件，点此重试'),
          ),
        if (_assignedFiles.isNotEmpty && _pick == null) ...[
          for (final f in _assignedFiles) ...[
            Container(
              width: double.infinity,
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(AveraTokens.rDefault),
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      '已指定 · ${_displayFileName(f.file)}',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  _capsule(
                    pal: pal,
                    label: '撤销指定',
                    onTap:
                        _pairBusy || _filesLoading
                            ? null
                            : () => setState(() {
                              _pick = f;
                              _pickIsUndo = true;
                              _pairError = null;
                            }),
                  ),
                ],
              ),
            ),
          ],
        ],
        _capsule(
          pal: pal,
          icon: Icons.manage_search_rounded,
          label: _filesOpen ? '收起查找' : '指定库内文件',
          active: _filesOpen,
          onTap: _pairBusy ? null : _toggleFilesPanel,
        ),
        if (_filesOpen && _pick == null) ...[
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _queryCtrl,
                  maxLength: 128,
                  textInputAction: TextInputAction.search,
                  onSubmitted: (_) => _searchFiles(reset: true),
                  style: const TextStyle(
                    fontSize: 13,
                    color: AveraTokens.textPrimary,
                  ),
                  decoration: InputDecoration(
                    counterText: '',
                    isDense: true,
                    hintText: '搜原文件名、片名或番号',
                    hintStyle: const TextStyle(
                      fontSize: 12.5,
                      color: AveraTokens.textFaint,
                    ),
                    filled: true,
                    fillColor: AveraTokens.bgRoot,
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 10,
                    ),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(AveraTokens.rDefault),
                      borderSide: const BorderSide(color: AveraTokens.stroke),
                    ),
                    enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(AveraTokens.rDefault),
                      borderSide: const BorderSide(color: AveraTokens.stroke),
                    ),
                    focusedBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(AveraTokens.rDefault),
                      borderSide: BorderSide(color: pal.accent),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _capsule(
                pal: pal,
                label: '查找',
                primary: true,
                onTap: _filesLoading ? null : () => _searchFiles(reset: true),
              ),
            ],
          ),
          if (_queryHint != null) ...[
            const SizedBox(height: 8),
            Text(
              _queryHint!,
              style: const TextStyle(
                fontSize: 12.5,
                color: AveraTokens.textDim,
              ),
            ),
          ] else if (_filesLoading) ...[
            const SizedBox(height: 10),
            const Text(
              '正在查找…',
              style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
            ),
          ] else if (_filesError != null) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  _filesError!,
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AveraTokens.gold,
                  ),
                ),
                _capsule(
                  pal: pal,
                  label: '重试',
                  onTap: () => _searchFiles(reset: false),
                ),
              ],
            ),
          ] else if (_activeQuery.isNotEmpty && _fileItems.isEmpty) ...[
            const SizedBox(height: 10),
            const Text(
              '没在其他条目中找到在线文件，可试试原文件名中的几个字。',
              style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
            ),
          ],
          if (_fileItems.isNotEmpty &&
              !_filesLoading &&
              _filesError == null) ...[
            const SizedBox(height: 10),
            for (var i = 0; i < _fileItems.length; i++) ...[
              if (i > 0) const SizedBox(height: 8),
              _buildFileCandidateCard(pal, _fileItems[i]),
            ],
          ],
          if (_offsetHistory.length > 1 || _filesMore) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (_offsetHistory.length > 1)
                  _capsule(
                    pal: pal,
                    label: '上一页',
                    onTap: _filesLoading ? null : _goPrevPage,
                  ),
                if (_filesMore)
                  _capsule(
                    pal: pal,
                    label: '下一页',
                    onTap: _filesLoading ? null : _goNextPage,
                  ),
              ],
            ),
          ],
        ],
        if (_pick != null && _pairError == null) ...[
          const SizedBox(height: 10),
          _buildConfirmCard(pal, _pick!, code, title),
        ],
        if (_pairError != null) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                _pairError!,
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AveraTokens.danger,
                ),
              ),
              _capsule(
                pal: pal,
                label: '刷新核实',
                onTap: _pairBusy ? null : _refreshAfterPairError,
              ),
            ],
          ),
        ],
      ],
    );
  }

  Widget _buildFileCandidateCard(AveraPalette pal, _FileRow f) {
    final meta = _fileMeta(f);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _displayFileName(f.file),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w500,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                if (meta.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    meta,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
                const SizedBox(height: 4),
                Text(
                  '当前归属 · ${_ownerLabel(f)}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 11.5, color: pal.ink),
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          if (f.assigned)
            const Padding(
              padding: EdgeInsets.only(top: 4),
              child: Text(
                '已手动指定',
                style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
              ),
            )
          else
            _capsule(
              pal: pal,
              label: '选择',
              onTap:
                  _pairBusy
                      ? null
                      : () => setState(() {
                        _pick = f;
                        _pickIsUndo = false;
                        _pairError = null;
                      }),
            ),
        ],
      ),
    );
  }

  Widget _buildConfirmCard(
    AveraPalette pal,
    _FileRow pick,
    String code,
    String title,
  ) {
    final fromLabel = _ownerLabel(pick);
    final toLabel = <String>[code, title].where((s) => s.isNotEmpty).join(' ');
    final meta = _fileMeta(pick);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        border: Border.all(color: pal.accent),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            _displayFileName(pick.file),
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
          if (meta.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              meta,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textDim,
              ),
            ),
          ],
          const SizedBox(height: 8),
          Text(
            _pickIsUndo
                ? '撤销这次指定，把文件从「$fromLabel」还给原条目？'
                : '从「$fromLabel」改到「${toLabel.isEmpty ? '当前作品' : toLabel}」？',
            style: const TextStyle(
              fontSize: 13,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 6),
          const Text(
            '仅更改这一个文件的归属，不移动原文件。原件、其他版本与两边记录均保留。',
            style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              _capsule(
                pal: pal,
                label: _pairBusy ? '正在更新…' : (_pickIsUndo ? '确认撤销' : '确认指定'),
                primary: true,
                onTap:
                    _pairBusy ||
                            _filesLoading ||
                            _filesTarget.isEmpty ||
                            pick.version.isEmpty
                        ? null
                        : _submitPair,
              ),
              _capsule(
                pal: pal,
                label: '取消',
                onTap:
                    _pairBusy
                        ? null
                        : () => setState(() {
                          _pick = null;
                          _pickIsUndo = false;
                          _pairError = null;
                        }),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _capsule({
    required AveraPalette pal,
    required String label,
    IconData? icon,
    bool primary = false,
    bool active = false,
    VoidCallback? onTap,
  }) {
    final bg = primary ? pal.accent : (active ? pal.soft : pal.card);
    final fg =
        primary ? pal.onAccent : (active ? pal.ink : AveraTokens.textPrimary);
    final labelColor = onTap == null ? AveraTokens.textFaint : fg;
    final border = primary || active ? pal.accent : AveraTokens.strokeHi;
    return Material(
      color: bg,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AveraTokens.rPill),
        side: BorderSide(color: border),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (icon != null) ...[
                Icon(icon, size: 15, color: labelColor),
                const SizedBox(width: 5),
              ],
              Flexible(
                child: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  softWrap: false,
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: labelColor,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _LinkRow {
  const _LinkRow({
    required this.uri,
    required this.title,
    required this.label,
    required this.sizeText,
  });

  final String uri;
  final String title;
  final String label;
  final String sizeText;
}

class _FileRow {
  const _FileRow({
    required this.id,
    required this.version,
    required this.ownerId,
    required this.number,
    required this.title,
    required this.file,
    required this.library,
    required this.size,
    required this.duration,
    required this.isStrm,
    required this.assigned,
  });

  final int id;
  final String version;
  final int ownerId;
  final String number;
  final String title;
  final String file;
  final String library;
  final int size;
  final int duration;
  final bool isStrm;
  final bool assigned;
}

List<_LinkRow> _parseLinks(Object? raw) {
  if (raw is! List) return const <_LinkRow>[];
  final seen = <String>{};
  final out = <_LinkRow>[];
  for (final item in raw) {
    if (item is! Map) continue;
    final uri = _asString(item['uri']).trim();
    final lower = uri.toLowerCase();
    if (!(lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|')) ||
        RegExp(r'[\x00-\x1f\x7f]').hasMatch(uri)) {
      continue;
    }
    if (!seen.add(uri)) continue;
    out.add(
      _LinkRow(
        uri: uri,
        title: _asString(item['title']).trim(),
        label: _asString(item['label']).trim(),
        sizeText: _asString(item['size_text']).trim(),
      ),
    );
  }
  return out;
}

List<String> _parseFailedSources(Object? raw) {
  if (raw is! List) return const <String>[];
  final out = <String>[];
  for (final item in raw) {
    final s = _asString(item).trim().toLowerCase();
    if (_retryableSources.contains(s) && !out.contains(s)) {
      out.add(s);
    }
  }
  return out;
}

List<_FileRow> _parseFiles(Object? raw) {
  if (raw is! List) return const <_FileRow>[];
  final out = <_FileRow>[];
  for (final item in raw) {
    if (item is! Map) continue;
    final id = _asInt(item['id']);
    if (id <= 0 ||
        _asInt(item['owner_id']) <= 0 ||
        _asString(item['version']).isEmpty) {
      continue;
    }
    out.add(
      _FileRow(
        id: id,
        version: _asString(item['version']),
        ownerId: _asInt(item['owner_id']),
        number: _asString(item['number']).trim(),
        title: _asString(item['title']).trim(),
        file: _asString(item['file']).trim(),
        library: _asString(item['library']).trim(),
        size: _asInt(item['size']),
        duration: _asInt(item['duration']),
        isStrm: _asBool(item['is_strm']),
        assigned: _asBool(item['assigned']),
      ),
    );
  }
  return out;
}

String _safeResourceName(String title, String label, int index) {
  for (final candidate in <String>[title, label]) {
    final cleaned = candidate.trim();
    if (cleaned.isEmpty) continue;
    if (_isUnsafeText(cleaned)) continue;
    return cleaned;
  }
  return '资源 ${index + 1}';
}

String _safeSizeText(String raw) {
  final s = raw.trim();
  if (s.isEmpty || _isUnsafeText(s)) return '';
  return s;
}

bool _isUnsafeText(String s) {
  if (_unsafeTextRe.hasMatch(s)) return true;
  if (s.startsWith('/') && s.indexOf('/', 1) > 0) return true;
  return false;
}

String _displayFileName(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '未命名文件';
  final parts = s.split(RegExp(r'[/\\]+')).where((p) => p.isNotEmpty).toList();
  return parts.isNotEmpty ? parts.last : s;
}

String _ownerLabel(_FileRow f) {
  final text = <String>[f.number, f.title].where((s) => s.isNotEmpty).join(' ');
  return text.isNotEmpty ? text : '条目 #${f.ownerId}';
}

String _fileMeta(_FileRow f) {
  final parts = <String>[
    if (f.library.isNotEmpty) f.library,
    if (f.isStrm) 'STRM',
    if (f.duration > 0)
      f.duration < 60 ? '${f.duration} 秒' : '${(f.duration / 60).round()} 分钟',
    if (f.size > 0) _formatBytes(f.size),
  ];
  return parts.join(' · ');
}

String _formatBytes(int bytes) {
  const mb = 1048576.0;
  const gb = 1073741824.0;
  if (bytes >= gb) return '${(bytes / gb).toStringAsFixed(2)} GB';
  return '${(bytes / mb).toStringAsFixed(1)} MB';
}

int _asInt(Object? v) =>
    v is int
        ? v
        : (v is num
            ? v.toInt()
            : (v is String ? int.tryParse(v.trim()) ?? 0 : 0));

bool _asBool(Object? v) =>
    v is bool
        ? v
        : (v is num
            ? v != 0
            : (v is String &&
                (v.trim().toLowerCase() == 'true' || v.trim() == '1')));

String _asString(Object? v) => v is String ? v : '';
