import 'dart:async';
import 'dart:convert';
import 'package:shared_preferences/shared_preferences.dart';
import 'dart:io';
import 'dart:typed_data';
import 'package:http/http.dart' as http;
import 'models.dart';
import 'story_export.dart';

class ApiException implements Exception {
  ApiException(this.statusCode, this.message);
  final int statusCode;
  final String message;

  @override
  String toString() => 'HTTP $statusCode: $message';
}

class DownloadServiceChoice {
  const DownloadServiceChoice({required this.id, required this.name});

  final String id;
  final String name;
}

class DownloadSelectionRule {
  const DownloadSelectionRule({
    this.folder = '',
    required this.provider,
    required this.name,
    required this.key,
    required this.label,
    required this.available,
  });

  final String provider;
  final String name;
  final String key;
  final String label;
  final bool available;
  final String folder;

  static DownloadSelectionRule? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final provider = '${raw['provider'] ?? ''}'.trim();
    if (provider.isEmpty) return null;
    final name = '${raw['name'] ?? ''}'.trim();
    return DownloadSelectionRule(
      folder: '${raw['folder'] ?? ''}'.trim(),
      provider: provider,
      name: name.isEmpty ? provider : name,
      key: '${raw['key'] ?? ''}'.trim(),
      label: '${raw['label'] ?? ''}'.trim(),
      available: raw['available'] == true,
    );
  }
}

class DownloadSelectionPolicy {
  const DownloadSelectionPolicy({
    required this.revision,
    required this.routes,
  });

  static final RegExp _revisionRe = RegExp(r'^[0-9a-f]{32}$');

  final String revision;
  final Map<String, DownloadSelectionRule> routes;

  bool get hasAvailableRule => routes.values.any((r) => r.available);

  DownloadSelectionRule? ruleForUri(String uri) {
    final lower = uri.trim().toLowerCase();
    if (lower.startsWith('ed2k:')) return routes['ed2k'];
    if (lower.startsWith('magnet:')) return routes['magnet'];
    return null;
  }

  static DownloadSelectionPolicy? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final revision = '${raw['revision'] ?? ''}'.trim();
    if (!_revisionRe.hasMatch(revision)) return null;
    final rawRoutes = raw['routes'];
    if (rawRoutes is! Map) return null;
    final parsedRoutes = <String, DownloadSelectionRule>{};
    for (final key in const ['magnet', 'ed2k']) {
      final rule = DownloadSelectionRule.fromJson(rawRoutes[key]);
      if (rule != null) parsedRoutes[key] = rule;
    }
    if (parsedRoutes.isEmpty) return null;
    return DownloadSelectionPolicy(
      revision: revision,
      routes: Map<String, DownloadSelectionRule>.unmodifiable(parsedRoutes),
    );
  }
}

class DownloadChoices {
  const DownloadChoices({
    this.routes = const {},
    this.services = const [],
    this.dispatchEnabled = false,
    this.restricted = false,
    this.linkShelf = false,
    this.intentPreview = false,
    this.selection,
  });

  final Map<String, String> routes;
  final List<DownloadServiceChoice> services;
  final bool dispatchEnabled;
  final bool restricted;
  final bool linkShelf;
  final bool intentPreview;
  final DownloadSelectionPolicy? selection;

  bool get hasServices => services.isNotEmpty;

  String? routeForProtocol(String protocol) {
    final p = protocol.trim().toLowerCase();
    if (p == 'ed2k' || p == 'magnet') return routes[p];
    return null;
  }

  String? routeForUri(String uri) {
    final lower = uri.trim().toLowerCase();
    if (lower.startsWith('ed2k:')) return routes['ed2k'];
    if (lower.startsWith('magnet:')) return routes['magnet'];
    return null;
  }

  DownloadSelectionRule? selectionRuleForProtocol(String protocol) {
    if (!restricted) return null;
    final p = protocol.trim().toLowerCase();
    if (p == 'ed2k' || p == 'magnet') return selection?.routes[p];
    return null;
  }

  DownloadSelectionRule? selectionRuleForUri(String uri) {
    if (!restricted) return null;
    return selection?.ruleForUri(uri);
  }

  DownloadServiceChoice? serviceById(String? id) {
    if (id == null || id.isEmpty) return null;
    for (final s in services) {
      if (s.id == id) return s;
    }
    return null;
  }

  factory DownloadChoices.fromJson(Map<String, dynamic> json) {
    final parsedRoutes = <String, String>{};
    final rawRoutes = json['routes'];
    if (rawRoutes is Map) {
      for (final key in const ['magnet', 'ed2k']) {
        final rawVal = rawRoutes[key];
        if (rawVal is String) {
          final v = rawVal.trim();
          if (v.isNotEmpty) parsedRoutes[key] = v;
        }
      }
    }
    final parsedServices = <DownloadServiceChoice>[];
    final seenIds = <String>{};
    final rawServices = json['services'];
    if (rawServices is List) {
      for (final entry in rawServices) {
        if (entry is! Map) continue;
        final id = '${entry['id'] ?? ''}'.trim();
        if (id.isEmpty || !seenIds.add(id)) continue;
        final name = '${entry['name'] ?? ''}'.trim();
        parsedServices.add(
          DownloadServiceChoice(id: id, name: name.isEmpty ? id : name),
        );
      }
    }
    final restricted = json['restricted'] == true;
    return DownloadChoices(
      routes: Map<String, String>.unmodifiable(parsedRoutes),
      services: List<DownloadServiceChoice>.unmodifiable(parsedServices),
      dispatchEnabled: json['dispatch_enabled'] == true,
      restricted: restricted,
      linkShelf: json['link_shelf'] == true,
      intentPreview: json['intent_preview'] == true,
      selection: restricted ? DownloadSelectionPolicy.fromJson(json['selection']) : null,
    );
  }
}

class DownloadIntentInfo {
  const DownloadIntentInfo({
    this.source = '',
    this.decision = '',
    this.purpose = '',
    this.marks = const [],
    this.library = '',
    this.folder = '',
    this.destinationLabel = '',
    this.rule = '',
    this.service = '',
    this.protocol = '',
    this.explanation = '',
    this.fallback = '',
  });

  final String source;
  final String decision;
  final String purpose;
  final List<String> marks;
  final String library;
  final String folder;
  final String destinationLabel;
  final String rule;
  final String service;
  final String protocol;
  final String explanation;
  final String fallback;

  bool get isEmpty =>
      source.isEmpty &&
      decision.isEmpty &&
      purpose.isEmpty &&
      marks.isEmpty &&
      library.isEmpty &&
      folder.isEmpty &&
      destinationLabel.isEmpty &&
      rule.isEmpty &&
      service.isEmpty &&
      protocol.isEmpty &&
      explanation.isEmpty &&
      fallback.isEmpty;

  static DownloadIntentInfo? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final marks = <String>[];
    if (raw['marks'] is List) {
      for (final m in raw['marks'] as List) {
        final s = '$m'.trim();
        if (s.isNotEmpty && !marks.contains(s)) marks.add(s);
      }
    }
    final info = DownloadIntentInfo(
      source: '${raw['source'] ?? ''}'.trim(),
      decision: '${raw['decision'] ?? ''}'.trim(),
      purpose: '${raw['purpose'] ?? ''}'.trim(),
      marks: List<String>.unmodifiable(marks),
      library: '${raw['library'] ?? ''}'.trim(),
      folder: '${raw['folder'] ?? ''}'.trim(),
      destinationLabel: '${raw['destination_label'] ?? ''}'.trim(),
      rule: '${raw['rule'] ?? ''}'.trim(),
      service: '${raw['service'] ?? ''}'.trim(),
      protocol: '${raw['protocol'] ?? ''}'.trim().toLowerCase(),
      explanation: '${raw['explanation'] ?? ''}'.trim(),
      fallback: '${raw['fallback'] ?? ''}'.trim(),
    );
    return info.isEmpty ? null : info;
  }
}

class StoredLinkInfo {
  const StoredLinkInfo({
    required this.id,
    required this.title,
    required this.number,
    required this.source,
    required this.protocol,
    required this.marks,
    required this.createdAt,
    required this.submitted,
  });

  final String id;
  final String title;
  final String number;
  final String source;
  final String protocol;
  final List<String> marks;
  final String createdAt;
  final bool submitted;

  String get displayTitle =>
      title.isNotEmpty ? title : (number.isNotEmpty ? number : '未命名资源');

  static StoredLinkInfo? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty) return null;
    final proto = '${raw['protocol'] ?? ''}'.trim().toLowerCase();
    final marks = <String>[];
    if (raw['marks'] is List) {
      for (final m in raw['marks'] as List) {
        final s = '$m'.trim();
        if (s.isNotEmpty && !marks.contains(s)) marks.add(s);
      }
    }
    return StoredLinkInfo(
      id: id,
      title: '${raw['title'] ?? ''}'.trim(),
      number: '${raw['number'] ?? ''}'.trim(),
      source: '${raw['source'] ?? ''}'.trim(),
      protocol: proto == 'ed2k' ? 'ed2k' : 'magnet',
      marks: List<String>.unmodifiable(marks),
      createdAt: '${raw['created_at'] ?? ''}'.trim(),
      submitted: raw['submitted'] == true,
    );
  }
}

class StoredLinksResult {
  const StoredLinksResult({
    required this.items,
    required this.total,
    required this.userId,
  });

  final List<StoredLinkInfo> items;
  final int total;
  final int userId;

  factory StoredLinksResult.fromJson(Map<String, dynamic> json) {
    final parsed = <StoredLinkInfo>[];
    if (json['items'] is List) {
      for (final e in json['items'] as List) {
        final item = StoredLinkInfo.fromJson(e);
        if (item != null) parsed.add(item);
      }
    }
    final total = json['total'] is num ? (json['total'] as num).toInt() : parsed.length;
    final userId = json['user_id'] is num ? (json['user_id'] as num).toInt() : 0;
    return StoredLinksResult(
      items: List<StoredLinkInfo>.unmodifiable(parsed),
      total: total < 0 ? 0 : total,
      userId: userId < 0 ? 0 : userId,
    );
  }
}

class SelectionDraft {
  const SelectionDraft({
    this.itemId,
    this.selectedUri,
    this.linkId,
    required this.provider,
    this.useRoute = false,
    this.selectionRevision,
    this.folderKey,
    this.onceFolderId,
  });

  final int? itemId;
  final String? selectedUri;
  final String? linkId;
  final String provider;
  final bool useRoute;
  final String? selectionRevision;
  final String? folderKey;
  final String? onceFolderId;

  SelectionDraft copyWith({
    String? folderKey,
    String? onceFolderId,
    bool clearFolderKey = false,
    bool clearOnceFolderId = false,
  }) =>
      SelectionDraft(
        itemId: itemId,
        selectedUri: selectedUri,
        linkId: linkId,
        provider: provider,
        useRoute: useRoute,
        selectionRevision: selectionRevision,
        folderKey: clearFolderKey ? null : (folderKey ?? this.folderKey),
        onceFolderId: clearOnceFolderId ? null : (onceFolderId ?? this.onceFolderId),
      );

  Map<String, dynamic> toJson() {
    final selRev = selectionRevision?.trim() ?? '';
    final onceId = onceFolderId?.trim() ?? '';
    final fk = onceId.isEmpty ? (folderKey?.trim() ?? '') : '';
    return <String, dynamic>{
      if (itemId != null) 'item_id': itemId,
      if (selectedUri != null && selectedUri!.isNotEmpty) 'selected_uri': selectedUri,
      if (linkId != null && linkId!.isNotEmpty) 'link_id': linkId,
      'provider': provider,
      'use_route': useRoute,
      if (selRev.isNotEmpty) 'selection_revision': selRev,
      if (onceId.isNotEmpty) 'once_folder_id': onceId else if (fk.isNotEmpty) 'folder_key': fk,
    };
  }
}

class PreviewDestinationChoice {
  const PreviewDestinationChoice({
    required this.key,
    required this.name,
    required this.label,
  });

  final String key;
  final String name;
  final String label;

  String get displayText =>
      label.isNotEmpty && name.isNotEmpty
          ? '$label · $name'
          : (label.isNotEmpty ? label : (name.isNotEmpty ? name : key));

  static PreviewDestinationChoice? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = '${raw['key'] ?? ''}'.trim();
    if (key.isEmpty) return null;
    return PreviewDestinationChoice(
      key: key,
      name: '${raw['name'] ?? ''}'.trim(),
      label: '${raw['label'] ?? ''}'.trim(),
    );
  }
}

class SelectionPreviewItem {
  const SelectionPreviewItem({
    required this.intent,
    required this.revision,
    required this.canConfirm,
    required this.note,
    required this.title,
    required this.number,
    required this.provider,
    required this.folderKey,
    required this.existing,
    required this.destinations,
    this.canChooseFolder = false,
    this.serviceState = '',
    this.autoSubmit,
    this.historyObservedAt,
  });

  final DownloadIntentInfo intent;
  final String revision;
  final bool canConfirm;
  final String note;
  final String title;
  final String number;
  final String provider;
  final String folderKey;
  final bool existing;
  final List<PreviewDestinationChoice> destinations;
  final bool canChooseFolder;
  final String serviceState;
  final bool? autoSubmit;
  /// Present only when the server permits an explicit review of a legacy record.
  final String? historyObservedAt;

  static SelectionPreviewItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final dests = <PreviewDestinationChoice>[];
    if (raw['destinations'] is List) {
      for (final d in raw['destinations'] as List) {
        final parsed = PreviewDestinationChoice.fromJson(d);
        if (parsed != null) dests.add(parsed);
      }
    }
    return SelectionPreviewItem(
      intent: DownloadIntentInfo.fromJson(raw) ?? const DownloadIntentInfo(),
      revision: '${raw['revision'] ?? ''}'.trim(),
      canConfirm: raw['can_confirm'] == true,
      note: '${raw['note'] ?? ''}'.trim(),
      title: '${raw['title'] ?? ''}'.trim(),
      number: '${raw['number'] ?? ''}'.trim(),
      provider: '${raw['provider'] ?? ''}'.trim(),
      folderKey: '${raw['folder_key'] ?? ''}'.trim(),
      existing: raw['existing'] == true,
      destinations: List<PreviewDestinationChoice>.unmodifiable(dests),
      canChooseFolder: raw['can_choose_folder'] == true,
      serviceState: '${raw['service_state'] ?? ''}'.trim().toLowerCase(),
      autoSubmit: raw['auto_submit'] is bool ? raw['auto_submit'] as bool : null,
      historyObservedAt: raw['history_review'] is Map
          ? '${(raw['history_review'] as Map)['observed_at'] ?? ''}'.trim()
          : null,
    );
  }
}

class SelectionPreviewGroup {
  const SelectionPreviewGroup({
    required this.service,
    required this.folder,
    required this.count,
  });

  final String service;
  final String folder;
  final int count;

  static SelectionPreviewGroup? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final count = raw['count'] is num ? (raw['count'] as num).toInt() : 0;
    if (count <= 0) return null;
    return SelectionPreviewGroup(
      service: '${raw['service'] ?? ''}'.trim(),
      folder: '${raw['folder'] ?? ''}'.trim(),
      count: count,
    );
  }
}

class SelectionPreviewResponse {
  const SelectionPreviewResponse({
    required this.items,
    required this.groups,
  });

  final List<SelectionPreviewItem> items;
  final List<SelectionPreviewGroup> groups;

  factory SelectionPreviewResponse.fromJson(Map<String, dynamic> json) {
    final items = <SelectionPreviewItem>[];
    if (json['items'] is List) {
      for (final e in json['items'] as List) {
        final parsed = SelectionPreviewItem.fromJson(e);
        if (parsed != null) items.add(parsed);
      }
    }
    final groups = <SelectionPreviewGroup>[];
    if (json['groups'] is List) {
      for (final g in json['groups'] as List) {
        final parsed = SelectionPreviewGroup.fromJson(g);
        if (parsed != null) groups.add(parsed);
      }
    }
    return SelectionPreviewResponse(
      items: List<SelectionPreviewItem>.unmodifiable(items),
      groups: List<SelectionPreviewGroup>.unmodifiable(groups),
    );
  }
}

class BatchChoiceOption {
  const BatchChoiceOption({
    required this.provider,
    required this.name,
    required this.folder,
    required this.state,
    required this.available,
    required this.reason,
  });

  final String provider;
  final String name;
  final String folder;
  final String state;
  final bool available;
  final String reason;

  static BatchChoiceOption? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final provider = '${raw['provider'] ?? ''}'.trim();
    if (provider.isEmpty) return null;
    final name = '${raw['name'] ?? ''}'.trim();
    return BatchChoiceOption(
      provider: provider,
      name: name.isNotEmpty ? name : provider,
      folder: '${raw['folder'] ?? ''}'.trim(),
      state: '${raw['state'] ?? ''}'.trim().toLowerCase(),
      available: raw['available'] == true,
      reason: '${raw['reason'] ?? ''}'.trim(),
    );
  }
}

class BatchChoiceLast {
  const BatchChoiceLast({required this.name, required this.count});

  final String name;
  final int count;

  static BatchChoiceLast? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final name = '${raw['name'] ?? ''}'.trim();
    final count = raw['count'] is num ? (raw['count'] as num).toInt() : 0;
    if (name.isEmpty || count <= 0) return null;
    return BatchChoiceLast(name: name, count: count);
  }
}

class BatchChoiceInfo {
  const BatchChoiceInfo({
    required this.id,
    required this.label,
    required this.targetMark,
    required this.revision,
    required this.defaultText,
    required this.selected,
    required this.duration,
    required this.blocked,
    required this.options,
    this.last,
  });

  final String id;
  final String label;
  final String targetMark;
  final String revision;
  final String defaultText;
  final String selected;
  final String duration; // 'next' | 'always'
  final bool blocked;
  final List<BatchChoiceOption> options;
  final BatchChoiceLast? last;

  BatchChoiceOption? optionByProvider(String providerId) {
    final clean = providerId.trim();
    if (clean.isEmpty) return null;
    for (final opt in options) {
      if (opt.provider == clean) return opt;
    }
    return null;
  }

  static BatchChoiceInfo? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    final revision = '${raw['revision'] ?? ''}'.trim();
    if (id.isEmpty || revision.isEmpty) return null;
    final opts = <BatchChoiceOption>[];
    final seen = <String>{};
    if (raw['options'] is List) {
      for (final e in raw['options'] as List) {
        final parsed = BatchChoiceOption.fromJson(e);
        if (parsed != null && seen.add(parsed.provider)) opts.add(parsed);
      }
    }
    final dur = '${raw['duration'] ?? ''}'.trim().toLowerCase();
    final label = '${raw['label'] ?? ''}'.trim();
    return BatchChoiceInfo(
      id: id,
      label: label.isNotEmpty ? label : id,
      targetMark: '${raw['target_mark'] ?? ''}'.trim(),
      revision: revision,
      defaultText: '${raw['default_text'] ?? ''}'.trim(),
      selected: '${raw['selected'] ?? ''}'.trim(),
      duration: dur == 'always' ? 'always' : 'next',
      blocked: raw['blocked'] == true,
      options: List<BatchChoiceOption>.unmodifiable(opts),
      last: BatchChoiceLast.fromJson(raw['last']),
    );
  }
}

List<BatchChoiceInfo> parseBatchChoices(Object? raw) {
  if (raw is! List) return const [];
  final out = <BatchChoiceInfo>[];
  final seen = <String>{};
  for (final e in raw) {
    final parsed = BatchChoiceInfo.fromJson(e);
    if (parsed != null && seen.add(parsed.id)) out.add(parsed);
  }
  return List<BatchChoiceInfo>.unmodifiable(out);
}

class RetargetProviderOption {
  const RetargetProviderOption({
    required this.id,
    required this.name,
    required this.state,
    this.reason = '',
    this.quotaLeft,
    this.quotaTotal,
    this.needsLogin = false,
  });

  final String id;
  final String name;
  final String state;
  final String reason;
  final int? quotaLeft;
  final int? quotaTotal;
  final bool needsLogin;

  bool get canBrowseFolders =>
      !needsLogin && const {'ready', 'waiting_quota', 'waiting_space'}.contains(state);

  static int? _optInt(Object? raw) => raw is num ? raw.toInt() : null;

  static RetargetProviderOption? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? raw['provider'] ?? ''}'.trim();
    if (id.isEmpty) return null;
    final name = '${raw['name'] ?? ''}'.trim();
    final state = '${raw['state'] ?? raw['status'] ?? ''}'.trim().toLowerCase();
    final reason = '${raw['reason'] ?? raw['message'] ?? ''}'.trim();
    final quota = raw['quota'];
    final quotaLeft = _optInt(raw['quota_left']) ??
        (quota is Map ? (_optInt(quota['left']) ?? _optInt(quota['remaining'])) : null);
    final quotaTotal = _optInt(raw['quota_total']) ??
        (quota is Map ? (_optInt(quota['total']) ?? _optInt(quota['limit'])) : null);
    final needsLogin = state == 'waiting_login' ||
        state == 'unauthenticated' ||
        state == 'disconnected' ||
        raw['needs_login'] == true ||
        raw['authorized'] == false ||
        raw['logged_in'] == false;
    return RetargetProviderOption(
      id: id,
      name: name.isNotEmpty ? name : id,
      state: state,
      reason: reason,
      quotaLeft: quotaLeft,
      quotaTotal: quotaTotal,
      needsLogin: needsLogin,
    );
  }
}

List<RetargetProviderOption> parseRetargetProviders(Object? raw) {
  if (raw is! List) return const [];
  final out = <RetargetProviderOption>[];
  final seen = <String>{};
  for (final e in raw) {
    final parsed = RetargetProviderOption.fromJson(e);
    if (parsed != null && seen.add(parsed.id)) out.add(parsed);
  }
  return List<RetargetProviderOption>.unmodifiable(out);
}

class RetargetPreviewItem {
  const RetargetPreviewItem({
    required this.taskId,
    required this.revision,
    required this.title,
    required this.canonicalKey,
    required this.provider,
    required this.service,
    required this.folder,
    required this.protocol,
    required this.state,
    required this.paused,
    required this.eligible,
    required this.reason,
    required this.proof,
  });

  final String taskId;
  final int revision;
  final String title;
  final String canonicalKey;
  final String provider;
  final String service;
  final String folder;
  final String protocol;
  final String state;
  final bool paused;
  final bool eligible;
  final String reason;
  final String proof;

  bool get canSubmit => eligible && taskId.isNotEmpty && proof.isNotEmpty;

  static RetargetPreviewItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final taskId = '${raw['task_id'] ?? ''}'.trim();
    if (taskId.isEmpty) return null;
    final rev = raw['revision'] is num ? (raw['revision'] as num).toInt() : 0;
    if (raw['eligible'] is! bool || raw['revision'] is! int) return null;
    final rawProof = raw['proof'] is String ? raw['proof'] as String : '';
    return RetargetPreviewItem(
      taskId: taskId,
      revision: rev,
      title: '${raw['title'] ?? ''}'.trim(),
      canonicalKey: '${raw['canonical_key'] ?? ''}'.trim(),
      provider: '${raw['provider'] ?? ''}'.trim(),
      service: '${raw['service'] ?? ''}'.trim(),
      folder: '${raw['folder'] ?? ''}'.trim(),
      protocol: '${raw['protocol'] ?? ''}'.trim().toLowerCase(),
      state: '${raw['state'] ?? ''}'.trim().toLowerCase(),
      paused: raw['paused'] == true,
      eligible: raw['eligible'] == true,
      reason: '${raw['reason'] ?? ''}'.trim(),
      proof: rawProof,
    );
  }
}

class RetargetPreviewResponse {
  const RetargetPreviewResponse({
    required this.service,
    required this.folder,
    required this.state,
    this.quotaLeft,
    this.quotaTotal,
    required this.items,
    required this.eligible,
    this.recovery = false,
  });

  final String service;
  final String folder;
  final String state;
  final int? quotaLeft;
  final int? quotaTotal;
  final List<RetargetPreviewItem> items;
  final int eligible;
  final bool recovery;

  List<RetargetPreviewItem> get submittableItems =>
      items.where((e) => e.canSubmit).toList(growable: false);

  factory RetargetPreviewResponse.fromJson(Map<String, dynamic> json) {
    final parsed = <RetargetPreviewItem>[];
    final seen = <String>{};
    if (json['items'] is List) {
      for (final e in json['items'] as List) {
        final item = RetargetPreviewItem.fromJson(e);
        if (item != null && seen.add(item.taskId)) parsed.add(item);
      }
    }
    final eligibleCount = json['eligible'] is num
        ? (json['eligible'] as num).toInt()
        : parsed.where((e) => e.eligible).length;
    return RetargetPreviewResponse(
      service: '${json['service'] ?? ''}'.trim(),
      folder: '${json['folder'] ?? ''}'.trim(),
      state: '${json['state'] ?? ''}'.trim().toLowerCase(),
      quotaLeft: json['quota_left'] is num ? (json['quota_left'] as num).toInt() : null,
      quotaTotal: json['quota_total'] is num ? (json['quota_total'] as num).toInt() : null,
      items: List<RetargetPreviewItem>.unmodifiable(parsed),
      eligible: eligibleCount,
      recovery: json['recovery'] == true,
    );
  }
}

class RetargetConfirmItem {
  const RetargetConfirmItem({
    required this.taskId,
    required this.changed,
    required this.reason,
  });

  final String taskId;
  final bool changed;
  final String reason;

  static RetargetConfirmItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final taskId = '${raw['task_id'] ?? ''}'.trim();
    if (taskId.isEmpty) return null;
    if (raw['changed'] is! bool) return null;
    return RetargetConfirmItem(
      taskId: taskId,
      changed: raw['changed'] == true,
      reason: '${raw['reason'] ?? ''}'.trim(),
    );
  }
}

class RetargetConfirmResponse {
  const RetargetConfirmResponse({
    required this.changed,
    required this.items,
  });

  final int changed;
  final List<RetargetConfirmItem> items;

  factory RetargetConfirmResponse.fromJson(Map<String, dynamic> json) {
    final parsed = <RetargetConfirmItem>[];
    if (json['items'] is List) {
      for (final e in json['items'] as List) {
        final item = RetargetConfirmItem.fromJson(e);
        if (item != null) parsed.add(item);
      }
    }
    final changed = json['changed'] is num
        ? (json['changed'] as num).toInt()
        : parsed.where((e) => e.changed).length;
    return RetargetConfirmResponse(
      changed: changed,
      items: List<RetargetConfirmItem>.unmodifiable(parsed),
    );
  }
}

class DownloadSelectionResult {
  const DownloadSelectionResult({
    required this.created,
    required this.taskState,
    required this.taskTitle,
  });

  final bool created;
  final String taskState;
  final String taskTitle;

  factory DownloadSelectionResult.fromJson(Map<String, dynamic> json) {
    final rawTask = json['task'];
    final task = rawTask is Map ? rawTask : const <dynamic, dynamic>{};
    return DownloadSelectionResult(
      created: json['created'] == true,
      taskState: '${task['state'] ?? ''}'.trim(),
      taskTitle: '${task['title'] ?? ''}'.trim(),
    );
  }
}

/// AVera `/api/v1/*` typed HTTP client with LAN/WAN dual-line switching.
///
/// Security invariant:
/// - Auth uses `Authorization: Bearer <token>` header ONLY; NEVER `?token=`.
class AveraApiClient {
  AveraApiClient({http.Client? httpClient})
      : _client = httpClient ?? http.Client();

  final http.Client _client;
  final Set<String> _uncertainDownloadLinks = {};
  static final Set<String> _inFlightDownloadLinks = {};

  String lanUrl = '';
  String wanUrl = '';
  String mode = 'auto'; // auto | lan | wan
  String activeBase = '';
  bool onWan = false;
  String _token = '';
  int _sessionGeneration = 0;
  String get token => _token;
  set token(String value) {
    if (_token == value) return;
    _token = value;
    _sessionGeneration++;
  }

  bool get isConfigured => lanUrl.isNotEmpty || wanUrl.isNotEmpty;
  bool get hasAuth => token.isNotEmpty;

  /// Verified HTTPS is required for credentialed receiver connect;
  /// plain HTTP is exempted strictly for local loopback addresses.
  static bool isTrustedConnectTransportUri(Uri uri) {
    final scheme = uri.scheme.toLowerCase();
    final host = uri.host.toLowerCase();
    if (host.isEmpty || uri.userInfo.isNotEmpty) return false;
    if (scheme == 'https') return true;
    if (scheme == 'http') {
      return host == 'localhost' ||
          host == '127.0.0.1' ||
          host == '::1' ||
          host == '[::1]';
    }
    return false;
  }

  bool get isSecureConnectTransport {
    if (!isConfigured) return false;
    try {
      return isTrustedConnectTransportUri(_uri('/api/v1/health'));
    } catch (_) {
      return false;
    }
  }

  /// Stable server + auth session fingerprint for stale-response & cross-account guards.
  String get sessionKey {
    final hasPair = lanUrl.isNotEmpty || wanUrl.isNotEmpty;
    final sameServerBase =
        activeBase.isEmpty || activeBase == lanUrl || activeBase == wanUrl;
    final server = hasPair && sameServerBase
        ? '$lanUrl|$wanUrl'
        : '$lanUrl|$wanUrl|$activeBase';
    return '$server|${identityHashCode(this)}|$_sessionGeneration';
  }

  /// Resolve LAN vs WAN endpoint automatically on boot / network change.
  Future<String> resolveEndpoint() async {
    if (mode == 'lan' && lanUrl.isNotEmpty) {
      activeBase = lanUrl;
      onWan = false;
      return activeBase;
    }
    if (mode == 'wan' && wanUrl.isNotEmpty) {
      activeBase = wanUrl;
      onWan = true;
      return activeBase;
    }
    // Auto mode: probe LAN fast (1.2s), fall back to WAN seamlessly
    if (lanUrl.isNotEmpty) {
      final ok = await probeHealth(lanUrl, timeout: const Duration(milliseconds: 1200));
      if (ok) {
        activeBase = lanUrl;
        onWan = false;
        return activeBase;
      }
    }
    if (wanUrl.isNotEmpty) {
      activeBase = wanUrl;
      onWan = true;
      return activeBase;
    }
    activeBase = lanUrl;
    onWan = false;
    return activeBase;
  }

  /// Re-probe LAN right before starting playback so home playback never routes via WAN.
  Future<bool> preferLanForPlay() async {
    if (!onWan || lanUrl.isEmpty) return false;
    final ok = await probeHealth(lanUrl, timeout: const Duration(milliseconds: 1200));
    if (ok) {
      activeBase = lanUrl;
      onWan = false;
      return true;
    }
    return false;
  }

  Future<bool> probeHealth(String baseUrl, {Duration timeout = const Duration(seconds: 2)}) async {
    if (baseUrl.isEmpty) return false;
    try {
      final resp = await _client
          .get(Uri.parse('$baseUrl/api/v1/health'))
          .timeout(timeout);
      return resp.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Turn relative signed media/image paths into absolute URLs (never appends `?token=`).
  String resolveUrl(String raw) {
    final s = raw.trim();
    if (s.isEmpty) return '';
    if (s.startsWith('http://') || s.startsWith('https://')) return s;
    if (activeBase.isEmpty) return s;
    if (s.startsWith('/')) return '$activeBase$s';
    return '$activeBase/$s';
  }

  Map<String, String> _headers({bool jsonBody = false}) => {
        'Accept': 'application/json',
        if (jsonBody) 'Content-Type': 'application/json',
        if (token.isNotEmpty) 'Authorization': 'Bearer $token',
      };

  Uri _uri(String path, [Map<String, String>? query]) {
    final cleanBase = activeBase.isNotEmpty
        ? activeBase
        : (lanUrl.isNotEmpty ? lanUrl : wanUrl);
    final base = Uri.parse('$cleanBase$path');
    if (query == null || query.isEmpty) return base;
    final filtered = <String, String>{};
    for (final e in query.entries) {
      if (e.value.isNotEmpty) filtered[e.key] = e.value;
    }
    if (filtered.isEmpty) return base;
    return base.replace(queryParameters: {...base.queryParameters, ...filtered});
  }

  bool get _canFailoverToWan =>
      mode == 'auto' && !onWan && wanUrl.trim().isNotEmpty && activeBase != wanUrl.trim();

  Future<http.Response> _sendWithFailover(
    Future<http.Response> Function() send, {
    required Duration timeout,
  }) async {
    final canFailover = _canFailoverToWan;
    final firstTimeout = canFailover && timeout > const Duration(seconds: 4)
        ? const Duration(seconds: 4)
        : timeout;
    try {
      return await send().timeout(firstTimeout);
    } on TimeoutException {
      if (!canFailover) rethrow;
    } on SocketException {
      if (!canFailover) rethrow;
    } on http.ClientException {
      if (!canFailover) rethrow;
    }
    // Single-shot automatic LAN -> WAN failover when leaving home Wi-Fi
    activeBase = wanUrl.trim().replaceAll(RegExp(r'/+$'), '');
    onWan = true;
    return await send().timeout(timeout);
  }

  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 15),
  }) async {
    final resp = await _sendWithFailover(
      () => _client.get(_uri(path, query), headers: _headers()),
      timeout: timeout,
    );
    return _decode(resp);
  }

  Future<Map<String, dynamic>> postJson(
    String path, {
    Map<String, dynamic>? body,
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    final encoded = jsonEncode(body ?? const {});
    final resp = await _sendWithFailover(
      () => _client.post(
        _uri(path, query),
        headers: _headers(jsonBody: true),
        body: encoded,
      ),
      timeout: timeout,
    );
    return _decode(resp);
  }

  /// For writes whose outcome must be checked before any retry.
  Future<Map<String, dynamic>> postJsonOnce(String path, {Map<String, dynamic>? body}) async {
    final resp = await _client.post(
      _uri(path), headers: _headers(jsonBody: true),
      body: jsonEncode(body ?? const {}),
    ).timeout(const Duration(seconds: 20));
    return _decode(resp);
  }

  Future<Map<String, dynamic>> putJson(
    String path, {
    Map<String, dynamic>? body,
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    final encoded = jsonEncode(body ?? const {});
    final resp = await _sendWithFailover(
      () => _client.put(
        _uri(path, query),
        headers: _headers(jsonBody: true),
        body: encoded,
      ),
      timeout: timeout,
    );
    return _decode(resp);
  }

  Future<Map<String, dynamic>> patchJson(
    String path, {
    Map<String, dynamic>? body,
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    final encoded = jsonEncode(body ?? const {});
    final resp = await _sendWithFailover(
      () => _client.patch(
        _uri(path, query),
        headers: _headers(jsonBody: true),
        body: encoded,
      ),
      timeout: timeout,
    );
    return _decode(resp);
  }

  Future<Map<String, dynamic>> deleteJson(
    String path, {
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 15),
  }) async {
    final resp = await _sendWithFailover(
      () => _client.delete(_uri(path, query), headers: _headers()),
      timeout: timeout,
    );
    return _decode(resp);
  }

  Map<String, dynamic> _decode(http.Response resp) {
    final text = utf8.decode(resp.bodyBytes);
    final trimmed = text.trim();
    Map<String, dynamic> data = const {};
    if (trimmed.isNotEmpty) {
      try {
        final decoded = jsonDecode(trimmed);
        if (decoded is Map<String, dynamic>) {
          data = decoded;
        } else {
          data = {'data': decoded};
        }
      } catch (_) {
        final lower = trimmed.toLowerCase();
        if (resp.statusCode < 400 && (lower.startsWith('<!doctype html') || lower.startsWith('<html'))) {
          throw ApiException(502, '服务器返回了网页内容而非接口数据，请检查登录状态或反代配置');
        }
        data = {'raw': text};
      }
    }
    if (resp.statusCode >= 400) {
      final msg = '${data['detail'] ?? data['message'] ?? data['reason'] ?? '请求失败 (${resp.statusCode})'}';
      throw ApiException(resp.statusCode, msg);
    }
    return data;
  }

  // --- System & Auth ---

  Future<Map<String, dynamic>> health() => getJson('/api/v1/health');
  Future<CapabilitiesInfo> capabilities() async =>
      CapabilitiesInfo.fromJson(await getJson('/api/v1/capabilities'));

  Future<Map<String, dynamic>> discoverPublic({String? baseOverride}) async {
    final base = (baseOverride ?? activeBase).trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return const {};
    final resp = await _client
        .get(Uri.parse('$base/api/v1/discover'), headers: const {'Accept': 'application/json'})
        .timeout(const Duration(seconds: 3));
    return _decode(resp);
  }

  Future<({List<PublicUserCard> users, String hiddenReason})> getPublicUsers({String? baseOverride}) async {
    final base = (baseOverride ?? (activeBase.isNotEmpty ? activeBase : (lanUrl.isNotEmpty ? lanUrl : wanUrl)))
        .trim()
        .replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return (users: const <PublicUserCard>[], hiddenReason: '');
    final resp = await _client
        .get(Uri.parse('$base/api/v1/auth/public-users'), headers: const {'Accept': 'application/json'})
        .timeout(const Duration(seconds: 4));
    final data = _decode(resp);
    final raw = (data['items'] as List?) ?? const [];
    return (
      users: raw.whereType<Map<String, dynamic>>().map(PublicUserCard.fromJson).toList(),
      hiddenReason: '${data['hidden_reason'] ?? ''}',
    );
  }

  Future<Map<String, dynamic>> setupInitialAdmin({
    required String username,
    required String password,
  }) =>
      postJson('/api/v1/auth/setup', body: {'username': username, 'password': password});

  Future<List<PoolChannelInfo>> listPoolChannels() async {
    final res = await getJson('/api/v1/pool/channels');
    final raw = (res['channels'] as List?) ?? const [];
    return raw.whereType<Map<String, dynamic>>().map(PoolChannelInfo.fromJson).toList();
  }

  Future<PoolChannelInfo> updatePoolChannel(String channel, Map<String, dynamic> patch) async {
    final res = await putJson('/api/v1/pool/channels/${Uri.encodeComponent(channel)}', body: patch);
    final ch = (res['channel'] as Map<String, dynamic>?) ?? res;
    return PoolChannelInfo.fromJson(ch);
  }

  Future<Map<String, dynamic>> login({
    required String username,
    required String password,
    String deviceName = 'AVera Mobile',
  }) =>
      postJson('/api/v1/auth/login', body: {
        'username': username,
        'password': password,
        'device_name': deviceName,
        'device_type': 'mobile',
      });

  Future<Map<String, dynamic>> setupAdmin({
    required String username,
    required String password,
  }) =>
      postJson('/api/v1/auth/setup', body: {
        'username': username,
        'password': password,
      });

  Future<Map<String, dynamic>> me() => getJson('/api/v1/auth/me');

  Future<Map<String, dynamic>> createQrSession({String deviceName = 'AVera Mobile'}) =>
      postJson('/api/v1/auth/qr/create', body: {'device_name': deviceName});

  Future<Map<String, dynamic>> pollQrSession(String code) =>
      getJson('/api/v1/auth/qr/poll', query: {'code': code});

  Future<Map<String, dynamic>> approveQrSession(String code) =>
      postJson('/api/v1/auth/qr/approve', body: {'code': code});

  // --- Preferences ---

  Future<UserPreferences> getPreferences() async {
    final res = await getJson('/api/v1/user/preferences');
    return UserPreferences.fromJson(res['preferences'] as Map<String, dynamic>?);
  }

  Future<UserPreferences> updatePreferences(Map<String, dynamic> patch) async {
    final res = await putJson('/api/v1/user/preferences', body: patch);
    return UserPreferences.fromJson(res['preferences'] as Map<String, dynamic>?);
  }

  // --- Libraries & Catalog ---

  Future<List<LibraryInfo>> listLibraries() async {
    final res = await getJson('/api/v1/libraries');
    final raw = res['items'] ?? res['libraries'];
    final list = raw is List ? raw : const [];
    return list.whereType<Map<String, dynamic>>().map(LibraryInfo.fromJson).toList();
  }

  Future<({List<MediaItem> items, int total})> listCatalogItems(
    Map<String, String> query,
  ) async {
    final res = await getJson('/api/v1/catalog/items', query: query);
    final raw = (res['items'] as List?) ?? const [];
    final items = raw.whereType<Map<String, dynamic>>().map(MediaItem.fromJson).toList();
    return (items: items, total: (res['total'] as num?)?.toInt() ?? items.length);
  }

  Future<MediaDetail> getItemDetail(String canonicalKey) async {
    final res = await getJson('/api/v1/catalog/items/${Uri.encodeComponent(canonicalKey)}');
    return MediaDetail.fromJson(res);
  }

  Future<({bool ok, String undoKey})> removeCatalogMetadata({
    required int itemId,
    required String revision,
  }) async {
    final rev = revision.trim();
    if (itemId <= 0 || rev.isEmpty) {
      throw ArgumentError('Invalid catalog metadata removal parameters');
    }
    final res = await postJson(
      '/api/v1/catalog/$itemId/remove-metadata',
      body: {
        'revision': rev,
        'confirm': true,
      },
    );
    final ok = res['ok'] == true;
    final undoKey =
        res['undo_key'] is String ? (res['undo_key'] as String).trim() : '';
    return (ok: ok, undoKey: undoKey);
  }

  Future<bool> undoRemoveCatalogMetadata({
    required int itemId,
    required String undoKey,
  }) async {
    final key = undoKey.trim();
    if (itemId <= 0 || key.isEmpty) {
      throw ArgumentError('Invalid undo metadata removal parameters');
    }
    final res = await postJson(
      '/api/v1/catalog/$itemId/remove-metadata/undo',
      body: {
        'undo_key': key,
      },
    );
    return res['ok'] == true;
  }

  Future<List<MediaItem>> getSimilarItems(String canonicalKey, {int limit = 12}) async {
    final res = await getJson(
      '/api/v1/catalog/items/${Uri.encodeComponent(canonicalKey)}/similar',
      query: {'limit': '$limit'},
    );
    return ((res['items'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(MediaItem.fromJson)
        .toList();
  }

  Future<List<MediaItem>> getBanners({int limit = 8}) async {
    final res = await getJson('/api/v1/banners', query: {'limit': '$limit'});
    return ((res['items'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(MediaItem.fromJson)
        .toList();
  }

  Future<Map<String, dynamic>> getDaily({int limit = 16}) =>
      getJson('/api/v1/daily', query: {'limit': '$limit'});

  Future<Map<String, dynamic>> getUserHome() => getJson('/api/user/home');

  Future<List<MediaItem>> getUserHistory({int limit = 60}) async =>
      (await userHistoryPage(limit: limit)).items;

  Future<({List<MediaItem> items, int total})> userHistoryPage({
    int limit = 60,
    int offset = 0,
  }) async {
    final res = await getJson('/api/user/history', query: {'limit': '$limit', 'offset': '$offset'});
    final raw = (res['items'] as List?) ?? const [];
    final items = raw.whereType<Map>().map((e) => MediaItem.fromJson(Map<String, dynamic>.from(e))).toList();
    return (items: items, total: (res['total'] as num?)?.toInt() ?? items.length);
  }

  // --- User Actions (History, Favorites, Ratings, Watch Later, Comments, Annotations) ---

  Future<void> upsertHistory({
    required String canonicalKey,
    required double position,
    required double duration,
    bool finished = false,
    String? fileKey,
  }) async {
    final now = DateTime.now();
    final nowMs = now.millisecondsSinceEpoch;
    final fk = normalizeMediaFileKey(fileKey);
    await postJson('/api/v1/user/history', body: {
      'canonical_key': canonicalKey,
      if (fk.isNotEmpty) 'file_key': fk,
      'position': position,
      'duration': duration,
      'finished': finished,
      'client_ts': nowMs / 1000.0,
      'client_ts_ms': nowMs,
      'local_date':
          '${now.year.toString().padLeft(4, '0')}-${now.month.toString().padLeft(2, '0')}-${now.day.toString().padLeft(2, '0')}',
      'local_hour': now.hour,
      'src': 'mobile_flutter',
    });
  }

  Future<void> setFavorite(String canonicalKey, bool fav) async {
    final enc = Uri.encodeComponent(canonicalKey);
    if (fav) {
      await putJson('/api/v1/user/favorites/$enc');
    } else {
      await deleteJson('/api/v1/user/favorites/$enc');
    }
  }

  Future<void> setRating(String canonicalKey, int score) async {
    await putJson(
      '/api/v1/user/ratings/${Uri.encodeComponent(canonicalKey)}',
      body: {'score': score},
    );
  }

  Future<void> setWatchLater(String canonicalKey, bool add) async {
    final enc = Uri.encodeComponent(canonicalKey);
    if (add) {
      await postJson('/api/v1/watch-later/$enc');
    } else {
      await deleteJson('/api/v1/watch-later/$enc');
    }
  }

  Future<void> addComment(String canonicalKey, String body) =>
      postJson('/api/v1/comments/${Uri.encodeComponent(canonicalKey)}', body: {'body': body});

  Future<void> deleteComment(String canonicalKey, int cid) =>
      deleteJson('/api/v1/comments/${Uri.encodeComponent(canonicalKey)}/$cid');

  Future<void> addAnnotation(String canonicalKey, int tMs, String body, {String fileKey = ''}) =>
      postJson('/api/v1/annotations/${Uri.encodeComponent(canonicalKey)}', body: {
        't_ms': tMs,
        'body': body,
        'file_key': fileKey,
      });

  Future<void> snapHighlight(String canonicalKey, int ms, {String fileKey = ''}) =>
      postJson('/api/v1/highlights/${Uri.encodeComponent(canonicalKey)}/snap', body: {
        'ms': ms,
        if (fileKey.isNotEmpty) 'file_key': fileKey,
      });

  // --- AI Experience (Palette, Chapters, Story, Shorts, Blindbox, Vision, 3D Search) ---

  Future<ItemPalette> getPalette(String canonicalKey) async {
    final res = await getJson('/api/v1/ai/palette/${Uri.encodeComponent(canonicalKey)}');
    return ItemPalette.fromJson(res);
  }

  Future<List<PlotChapter>> getChapters(String canonicalKey) async {
    final res = await getJson('/api/v1/ai/chapters/${Uri.encodeComponent(canonicalKey)}');
    final data = res['data'] as Map<String, dynamic>?;
    final raw = (data?['chapters'] ?? res['chapters'] ?? const []) as List;
    return raw.whereType<Map<String, dynamic>>().map(PlotChapter.fromJson).toList();
  }

  Future<Map<String, dynamic>> getStoryMode(String canonicalKey, {String style = 'cinematic'}) =>
      postJson('/api/v1/ai/story/${Uri.encodeComponent(canonicalKey)}', body: {'style': style});

  Future<Map<String, dynamic>> getExperienceCapabilities(int itemId) =>
      getJson(
        '/api/v1/experience/capabilities',
        query: {'item_id': '$itemId'},
      );

  Future<Map<String, dynamic>> getUserStory(
    int itemId, {
    String style = 'ultimate',
    bool auto = true,
    bool readOnly = false,
    bool previous = false,
    bool regenerate = false,
    String revision = '',
    void Function(int written, int total)? onProgress,
    bool Function()? stillReading,
  }) async {
    final path = '/api/user/story/$itemId';
    var response = await getJson(
        path,
        query: {
          if (auto) 'auto': '1',
          if (style.isNotEmpty) 'style': style,
          'voices': '1',
          if (readOnly) 'read_only': '1',
          if (previous) 'previous': '1',
          'deferred': '1',
          if (regenerate) 'regen': '1',
          if (revision.isNotEmpty) 'revision': revision,
        },
        timeout: const Duration(seconds: 45),
      );
    while (response['pending'] == true) {
      final ticket = response['job_id'];
      if (ticket is! String || ticket.isEmpty) {
        throw const FormatException('未取得写作进度');
      }
      onProgress?.call(
        response['written'] is num ? (response['written'] as num).toInt() : 0,
        response['total'] is num ? (response['total'] as num).toInt() : 0,
      );
      await Future<void>.delayed(const Duration(milliseconds: 2400));
      if (stillReading != null && !stillReading()) return {};
      response = await getJson(path, query: {'read_only': '1', 'wait_for': ticket, 'voices': '1'});
    }
    return response;
  }

  Future<Map<String, dynamic>> resumeUserStory(
    int itemId, {
    required String ticket,
    void Function(int written, int total)? onProgress,
    bool Function()? stillReading,
  }) async {
    final cleanTicket = ticket.trim();
    if (itemId <= 0 || cleanTicket.isEmpty) {
      throw const FormatException('缺少写作记录标识');
    }
    final path = '/api/user/story/$itemId';
    final query = <String, String>{
      'voices': '1',
      'resume_job': cleanTicket,
      'read_only': '1',
    };
    var response = await getJson(
      path,
      query: query,
      timeout: const Duration(seconds: 45),
    );
    while (response['pending'] == true) {
      final written =
          response['written'] is num ? (response['written'] as num).toInt() : 0;
      final total =
          response['total'] is num ? (response['total'] as num).toInt() : 0;
      onProgress?.call(written, total);
      await Future<void>.delayed(const Duration(milliseconds: 2400));
      if (stillReading != null && !stillReading()) return {};
      response = await getJson(
        path,
        query: query,
        timeout: const Duration(seconds: 45),
      );
    }
    return response;
  }

  Future<Map<String, dynamic>> getUserWriting() => getJson('/api/user/writing');

  Future<void> markWritingSeen(String ticket) async {
    final clean = ticket.trim();
    if (clean.isEmpty) return;
    await postJson(
      '/api/user/writing/${Uri.encodeComponent(clean)}/seen',
      body: const <String, dynamic>{},
    );
  }

  Future<Map<String, dynamic>> selectChapterVoice(
    int itemId, {
    required String style,
    required String revision,
    required String voiceRevision,
    required int position,
    required String pov,
    required bool write,
    required bool Function() stillReading,
    void Function()? onPending,
  }) async {
    final path = '/api/user/story/$itemId/voice';
    var response = await postJson(path, body: {
      'style': style, 'revision': revision, 'voice_revision': voiceRevision,
      'position': position, 'pov': pov, if (write) 'write': true,
    });
    var notifiedPending = false;
    while (response['pending'] == true) {
      final ticket = response['job_id'];
      if (ticket is! String || ticket.isEmpty) {
        throw const FormatException('未取得写作进度');
      }
      if (!notifiedPending) {
        notifiedPending = true;
        onPending?.call();
      }
      await Future<void>.delayed(const Duration(milliseconds: 1200));
      if (!stillReading()) return {};
      response = await getJson(path, query: {'wait_for': ticket});
    }
    return response;
  }

  Future<Map<String, dynamic>> swapStoryDrafts(
    int itemId, String style, String current, String previous,
  ) =>
      postJson('/api/user/story/$itemId/swap', body: {
        'style': style,
        'active_revision': current,
        'previous_revision': previous,
      });

  Future<Uint8List> exportUserStoryHtml(
    StoryExportRequest request, {
    Duration timeout = const Duration(seconds: 60),
  }) async {
    if (!hasAuth) {
      throw const StoryExportException(
        StoryExportErrorKind.authDenied,
        '请先登录后再导出图文网页。',
      );
    }
    final uri = _uri(request.path, request.toQueryParameters());
    if (uri.scheme != 'http' && uri.scheme != 'https') {
      throw const StoryExportException(
        StoryExportErrorKind.networkFailed,
        '尚未连接服务端，请检查连接后重试。',
      );
    }
    final req = http.Request('GET', uri)..followRedirects = false;
    req.headers['Accept'] = 'text/html, application/json;q=0.9';
    req.headers['Authorization'] = 'Bearer $token';

    try {
      final streamed = await _client.send(req).timeout(timeout);
      if (streamed.statusCode != 200) {
        unawaited(streamed.stream.listen((_) {}).cancel());
        switch (streamed.statusCode) {
          case 401:
          case 403:
            throw const StoryExportException(
              StoryExportErrorKind.authDenied,
              '当前登录状态已失效或无权限导出，请重新登录后重试。',
            );
          case 404:
          case 405:
          case 501:
            throw const StoryExportException(
              StoryExportErrorKind.unsupportedServer,
              '当前服务端暂不支持导出图文网页，请升级服务端后重试；若已升级请重新打开阅读页。',
            );
          case 409:
            throw const StoryExportException(
              StoryExportErrorKind.draftChanged,
              '当前正在阅读的稿件或单章视角已变动，请刷新或重新打开阅读页后再导出。',
            );
          case 422:
            throw const StoryExportException(
              StoryExportErrorKind.noEmbeddedImages,
              '当前故事缺少可内嵌配图或暂不满足图文导出条件，未生成无图文件。',
            );
          default:
            throw const StoryExportException(
              StoryExportErrorKind.networkFailed,
              '导出图文网页失败，请稍后重试。',
            );
        }
      }

      if (streamed.contentLength != null &&
          streamed.contentLength! > kStoryExportMaxBytes) {
        unawaited(streamed.stream.listen((_) {}).cancel());
        throw const StoryExportException(
          StoryExportErrorKind.tooLarge,
          '导出的图文网页超过 12 MiB 上限，无法保存。',
        );
      }

      String? contentType;
      for (final entry in streamed.headers.entries) {
        if (entry.key.toLowerCase() == 'content-type') {
          contentType = entry.value;
          break;
        }
      }
      final ctLower = (contentType ?? '').trim().toLowerCase();
      if (ctLower.isNotEmpty && !ctLower.contains('text/html')) {
        unawaited(streamed.stream.listen((_) {}).cancel());
        throw const StoryExportException(
          StoryExportErrorKind.unsupportedServer,
          '当前服务端暂不支持导出内嵌图文网页，请升级服务端后再试。',
        );
      }

      final bytes = await _readBoundedBytes(
        streamed.stream,
        maxBytes: kStoryExportMaxBytes,
        timeout: timeout,
      );
      return validateIllustratedStoryHtml(bytes, contentType: contentType);
    } on StoryExportException {
      rethrow;
    } on TimeoutException {
      throw const StoryExportException(
        StoryExportErrorKind.networkFailed,
        '导出超时，请检查网络连接后重试。',
      );
    } catch (_) {
      throw const StoryExportException(
        StoryExportErrorKind.networkFailed,
        '导出图文网页失败，请检查网络连接后重试。',
      );
    }
  }

  Future<Uint8List> _readBoundedBytes(
    http.ByteStream stream, {
    required int maxBytes,
    required Duration timeout,
  }) {
    final builder = BytesBuilder(copy: false);
    final completer = Completer<Uint8List>();
    late final StreamSubscription<List<int>> sub;
    Timer? timer;

    void fail(Object error) {
      if (completer.isCompleted) return;
      timer?.cancel();
      unawaited(sub.cancel());
      completer.completeError(error);
    }

    timer = Timer(timeout, () {
      fail(TimeoutException('story export timed out', timeout));
    });

    sub = stream.listen(
      (chunk) {
        if (completer.isCompleted) return;
        if (builder.length + chunk.length > maxBytes) {
          fail(const StoryExportException(
            StoryExportErrorKind.tooLarge,
            '导出的图文网页超过 12 MiB 上限，无法保存。',
          ));
          return;
        }
        builder.add(chunk);
      },
      onError: (Object error, StackTrace _) => fail(error),
      onDone: () {
        if (completer.isCompleted) return;
        timer?.cancel();
        completer.complete(builder.takeBytes());
      },
      cancelOnError: true,
    );

    return completer.future;
  }

  Future<List<ShortClip>> getShortsFeed({
    int limit = 12,
    int dur = 15,
    String pace = 'balanced',
    Map<String, String> extra = const {},
  }) async {
    final res = await getJson('/api/v1/shorts/feed', query: {
      'limit': '$limit',
      'dur': '$dur',
      'pace': pace,
      ...extra,
    });
    return ((res['items'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(ShortClip.fromJson)
        .toList();
  }

  Future<void> sendShortsFeedback(String canonicalKey, String action, {int watchMs = 0}) =>
      postJson('/api/v1/shorts/feedback', body: {
        'canonical_key': canonicalKey,
        'action': action,
        'watch_ms': watchMs,
      });

  Future<List<ContrastPair>> getContrastBlindbox({int limit = 12, String actor = ''}) async {
    final res = await getJson('/api/v1/ai/contrast-blindbox', query: {
      'limit': '$limit',
      if (actor.isNotEmpty) 'actor': actor,
    });
    return ((res['items'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(ContrastPair.fromJson)
        .toList();
  }

  Future<Map<String, dynamic>> smartSearch(String q, {List<String> dropChips = const [], bool interpret = false}) =>
      postJson('/api/v1/search/smart', body: {
        'q': q,
        if (dropChips.isNotEmpty) 'drop_chips': dropChips,
        if (interpret) 'interpret': true,
      });

  Future<Map<String, dynamic>> getSubtitlesForItem(String canonicalKey) =>
      getJson('/api/v1/ai/subtitles/${Uri.encodeComponent(canonicalKey)}');

  Future<void> saveStreamChoice(String canonicalKey, String fileKey) =>
      putJson('/api/v1/stream-choice/${Uri.encodeComponent(canonicalKey)}',
          body: {'file_key': fileKey});

  Future<String> getStreamChoice(String canonicalKey) async {
    try {
      final res = await getJson('/api/v1/stream-choice/${Uri.encodeComponent(canonicalKey)}');
      return '${res['file_key'] ?? ''}';
    } catch (_) {
      return '';
    }
  }

  // --- Downloads ---

  Future<DownloadChoices> getDownloadChoices() async {
    final res = await getJson('/api/v1/downloads/choices');
    return DownloadChoices.fromJson(res);
  }

  Future<DownloadSelectionResult> selectDownload({
    required int itemId,
    required String selectedUri,
    required String provider,
    required bool useRoute,
    String? selectionRevision,
    String? planRevision,
    String? folderKey,
  }) async {
    final rev = selectionRevision?.trim() ?? '';
    final planRev = planRevision?.trim() ?? '';
    final fk = folderKey?.trim() ?? '';
    final res = await postJson(
      '/api/v1/downloads/selections',
      body: {
        'item_id': itemId,
        'selected_uri': selectedUri,
        'provider': provider,
        'use_route': useRoute,
        if (rev.isNotEmpty) 'selection_revision': rev,
        if (planRev.isNotEmpty) ...{
          'plan_revision': planRev,
          'folder_key': fk,
        },
      },
    );
    return DownloadSelectionResult.fromJson(res);
  }

  Future<({bool created, String id})> saveDownloadLink({
    required String selectedUri,
    int? itemId,
    int? catalogId,
    String? canonicalKey,
    String? title,
    String origin = 'manual',
  }) async {
    final ck = canonicalKey?.trim() ?? '';
    final cleanTitle = title?.trim() ?? '';
    final res = await postJson(
      '/api/v1/downloads/links/save',
      body: {
        'selected_uri': selectedUri,
        if (itemId != null && itemId > 0) 'item_id': itemId,
        if (catalogId != null && catalogId > 0) 'catalog_id': catalogId,
        if ((itemId == null || itemId <= 0) && ck.isNotEmpty) 'canonical_key': ck,
        if (cleanTitle.isNotEmpty) 'title': cleanTitle,
        'origin': origin,
      },
    );
    return (created: res['created'] == true, id: '${res['id'] ?? ''}'.trim());
  }

  Future<StoredLinksResult> listStoredLinks({
    String q = '',
    int offset = 0,
    int limit = 30,
  }) async {
    final res = await postJson(
      '/api/v1/downloads/links/list',
      body: {
        'q': q,
        'offset': offset,
        'limit': limit,
      },
    );
    return StoredLinksResult.fromJson(res);
  }

  Future<List<String>> copyStoredLinks(List<String> ids) async {
    final res = await postJson(
      '/api/v1/downloads/links/copy',
      body: {'ids': ids},
    );
    final out = <String>[];
    if (res['uris'] is List) {
      for (final u in res['uris'] as List) {
        final s = '$u'.trim();
        if (s.isNotEmpty) out.add(s);
      }
    }
    return List<String>.unmodifiable(out);
  }

  Future<int> removeStoredLinks(List<String> ids) async {
    final res = await postJson(
      '/api/v1/downloads/links/remove',
      body: {'ids': ids},
    );
    return res['removed'] is num ? (res['removed'] as num).toInt() : 0;
  }

  Future<SelectionPreviewResponse> previewDownloads(
    List<SelectionDraft> picks,
  ) async {
    final res = await postJson(
      '/api/v1/downloads/preview',
      body: {'picks': picks.map((p) => p.toJson()).toList(growable: false)},
    );
    return SelectionPreviewResponse.fromJson(res);
  }

  String _downloadGuardKey(String linkId) {
    final hasPair = lanUrl.isNotEmpty || wanUrl.isNotEmpty;
    final sameServerBase =
        activeBase.isEmpty || activeBase == lanUrl || activeBase == wanUrl;
    final server = hasPair && sameServerBase
        ? '$lanUrl|$wanUrl'
        : '$lanUrl|$wanUrl|$activeBase';
    var h1 = 0x811c9dc5;
    var h2 = 0x9e3779b9;
    for (final b in utf8.encode(token)) {
      h1 = ((h1 ^ b) * 0x01000193) & 0xffffffff;
      h2 = ((h2 ^ (b + 31)) * 0x27d4eb2d) & 0xffffffff;
    }
    final acct = '${h1.toRadixString(16).padLeft(8, '0')}${h2.toRadixString(16).padLeft(8, '0')}';
    return 'download_unconfirmed_${base64Url.encode(utf8.encode('$server|$acct|$linkId'))}';
  }

  Future<DownloadSelectionResult> confirmDownloadSelection(
    SelectionDraft draft,
    String planRevision, {
    bool confirmHistory = false,
  }
  ) async {
    final onceId = draft.onceFolderId?.trim() ?? '';
    // A timeout does not establish whether the server accepted the request.
    // Never replay a submission through automatic LAN-to-WAN failover.
    final linkId = draft.linkId?.trim() ?? '';
    final uncertaintyKey = '$sessionKey|$linkId';
    final initialSession = sessionKey;
    final guardKey = _downloadGuardKey(linkId);
    if (linkId.isNotEmpty && (_uncertainDownloadLinks.contains(uncertaintyKey) ||
        !_inFlightDownloadLinks.add(linkId))) {
      throw StateError('提交结果未明，请先核对原任务');
    }
    try {
      SharedPreferences? guard;
      if (linkId.isNotEmpty) {
        guard = await SharedPreferences.getInstance();
        if (guard.getBool(guardKey) == true) throw StateError('提交结果未明，请先核对原任务');
        // Persist before sending, including across process exit or client replacement.
        if (!await guard.setBool(guardKey, true)) throw StateError('无法保存核对状态');
        if (sessionKey != initialSession) {
          await guard.remove(guardKey);
          throw StateError('账号已切换，请重新预览');
        }
      }
      final resp = await _client.post(
        _uri('/api/v1/downloads/selections'),
        headers: _headers(jsonBody: true),
        body: jsonEncode({
        ...draft.toJson(),
        'plan_revision': planRevision.trim(),
        if (confirmHistory) 'confirm_history': true,
        if (onceId.isEmpty && (draft.folderKey?.trim().isEmpty ?? true)) 'folder_key': '',
        }),
      ).timeout(const Duration(seconds: 20));
      if (resp.statusCode >= 500 && linkId.isNotEmpty) _uncertainDownloadLinks.add(uncertaintyKey);
      if ([400, 403, 409, 422].contains(resp.statusCode)) await guard?.remove(guardKey);
      final res = _decode(resp);
      if (res['created'] is! bool || res['task'] is! Map) {
        throw const FormatException('下载确认缺少有效回执');
      }
      await guard?.remove(guardKey);
      return DownloadSelectionResult.fromJson(res);
    } on ApiException {
      rethrow;
    } catch (_) {
      if (linkId.isNotEmpty) _uncertainDownloadLinks.add(uncertaintyKey);
      rethrow;
    } finally {
      if (linkId.isNotEmpty) _inFlightDownloadLinks.remove(linkId);
    }
  }

  /// Clear a persisted uncertain-submission lock only after the user explicitly
  /// reconciled the order in the download center.
  Future<bool> isUncertainDownloadLink(String linkId) async {
    final clean = linkId.trim();
    if (clean.isEmpty) return false;
    final session = sessionKey;
    final key = _downloadGuardKey(clean);
    final guard = await SharedPreferences.getInstance();
    return _uncertainDownloadLinks.contains('$session|$clean') || guard.getBool(key) == true;
  }

  Future<void> clearUncertainDownloadLink(String linkId) async {
    final clean = linkId.trim();
    if (clean.isEmpty) return;
    if (!_inFlightDownloadLinks.add(clean)) throw StateError('提交仍在进行，请稍后核对');
    final session = sessionKey;
    final key = _downloadGuardKey(clean);
    try {
      final guard = await SharedPreferences.getInstance();
      if (sessionKey != session) throw StateError('账号已切换，请重新核对');
      if (!await guard.remove(key)) throw StateError('无法解除核对状态');
      _uncertainDownloadLinks.remove('$session|$clean');
    } finally {
      _inFlightDownloadLinks.remove(clean);
    }
  }

  Future<DownloadSelectionResult> selectDownloadWithOnceFolder({
    required int itemId,
    required String selectedUri,
    required String provider,
    required bool useRoute,
    String? selectionRevision,
    required String planRevision,
    required String onceFolderId,
  }) async {
    final rev = selectionRevision?.trim() ?? '';
    final res = await postJson(
      '/api/v1/downloads/selections',
      body: {
        'item_id': itemId,
        'selected_uri': selectedUri,
        'provider': provider,
        'use_route': useRoute,
        if (rev.isNotEmpty) 'selection_revision': rev,
        'plan_revision': planRevision.trim(),
        'once_folder_id': onceFolderId.trim(),
      },
    );
    return DownloadSelectionResult.fromJson(res);
  }

  Future<Map<String, dynamic>> chooseDownloadTaskFolder({
    required String taskId,
    required int revision,
    required String folderId,
  }) async {
    return postJson(
      '/api/v1/downloads/tasks/${Uri.encodeComponent(taskId)}/folder',
      body: {
        'revision': revision,
        'folder_id': folderId.trim(),
        'confirm': true,
      },
    );
  }

  Future<BatchChoiceInfo?> setDownloadBatchChoice({
    required String id,
    required String revision,
    required String provider,
    required String duration,
  }) async {
    final cleanProvider = provider.trim();
    final cleanDuration =
        cleanProvider.isEmpty ? 'next' : (duration == 'always' ? 'always' : 'next');
    final res = await postJson(
      '/api/v1/downloads/batch-choice',
      body: <String, dynamic>{
        'id': id.trim(),
        'revision': revision.trim(),
        'provider': cleanProvider,
        'duration': cleanDuration,
        'confirm': true,
      },
    );
    return BatchChoiceInfo.fromJson(res) ??
        BatchChoiceInfo.fromJson(res['item']) ??
        BatchChoiceInfo.fromJson(res['choice']);
  }

  Future<RetargetPreviewResponse> previewRetargetDownloads({
    required String provider,
    required String folderId,
    required List<({String taskId, int revision})> items,
    bool recover = false,
  }) async {
    final cleanProvider = provider.trim();
    final cleanFolder = folderId.trim();
    if (cleanProvider.isEmpty ||
        cleanFolder.isEmpty ||
        cleanFolder == '0' ||
        items.isEmpty ||
        (recover && items.length != 1)) {
      throw ApiException(400, '');
    }
    final dedup = <String>{};
    final payloadItems = <Map<String, dynamic>>[];
    for (final item in items) {
      final tid = item.taskId.trim();
      if (tid.isEmpty || !dedup.add(tid)) continue;
      payloadItems.add({'task_id': tid, 'revision': item.revision});
      if (payloadItems.length >= 50) break;
    }
    if (payloadItems.isEmpty || payloadItems.length != items.length) throw ApiException(400, '');
    final res = await postJson(
      '/api/v1/downloads/retarget/preview',
      body: <String, dynamic>{
        'provider': cleanProvider,
        'folder_id': cleanFolder,
        'items': payloadItems,
        if (recover) 'recover': true,
      },
    );
    final expected = {for (final item in items) item.taskId: item.revision};
    final preview = RetargetPreviewResponse.fromJson(res);
    if (res['items'] is! List || (res['items'] as List).length != items.length ||
        preview.items.length != items.length || preview.service.isEmpty || preview.folder.isEmpty ||
        res['eligible'] is! int || preview.eligible != preview.submittableItems.length ||
        preview.items.any((p) => expected[p.taskId] != p.revision || p.eligible != p.canSubmit)) {
      throw ApiException(409, '');
    }
    return preview;
  }

  Future<RetargetConfirmResponse> confirmRetargetDownloads({
    required String provider,
    required String folderId,
    required List<({String taskId, int revision, String proof})> items,
    bool recover = false,
    bool failureConfirmed = false,
  }) async {
    final cleanProvider = provider.trim();
    final cleanFolder = folderId.trim();
    if (cleanProvider.isEmpty ||
        cleanFolder.isEmpty ||
        cleanFolder == '0' ||
        items.isEmpty ||
        (recover && (!failureConfirmed || items.length != 1))) {
      throw ApiException(400, '');
    }
    final dedup = <String>{};
    final payloadItems = <Map<String, dynamic>>[];
    for (final item in items) {
      final tid = item.taskId.trim();
      if (tid.isEmpty || item.proof.isEmpty || !dedup.add(tid)) continue;
      payloadItems.add({
        'task_id': tid,
        'revision': item.revision,
        'proof': item.proof,
      });
      if (payloadItems.length >= 50) break;
    }
    if (payloadItems.isEmpty || payloadItems.length != items.length) throw ApiException(400, '');
    final res = await postJson(
      '/api/v1/downloads/retarget/confirm',
      body: <String, dynamic>{
        'provider': cleanProvider,
        'folder_id': cleanFolder,
        'confirm': true,
        'items': payloadItems,
        if (recover) 'recover': true,
        if (recover && failureConfirmed) 'failure_confirmed': true,
      },
    );
    final result = RetargetConfirmResponse.fromJson(res);
    if (res['items'] is! List || (res['items'] as List).length != items.length ||
        result.items.length != items.length || result.items.any((r) => !dedup.remove(r.taskId)) ||
        res['changed'] is! int || result.changed != result.items.where((e) => e.changed).length) {
      throw ApiException(409, '');
    }
    return result;
  }

  /// Dedicated current-session request for connecting an account-auth download
  /// provider: requires verified HTTPS (or loopback), disables redirects,
  /// disables caching, never retries on timeout, and never echoes inputs.
  Future<Map<String, dynamic>> connectDownloadProvider({
    required String providerId,
    required String expectedSessionKey,
    required String driver,
    required String endpoint,
    required String username,
    required String password,
    required String otp,
    required String revision,
    required bool confirm,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    if (!hasAuth || sessionKey != expectedSessionKey) {
      throw ApiException(401, '');
    }
    final cleanId = providerId.trim();
    if (cleanId.isEmpty || !confirm) {
      throw ApiException(400, '');
    }
    final uri = _uri(
      '/api/v1/downloads/providers/${Uri.encodeComponent(cleanId)}/connect',
    );
    if (!isTrustedConnectTransportUri(uri)) {
      throw ApiException(400, '');
    }
    final req = http.Request('POST', uri)
      ..followRedirects = false
      ..maxRedirects = 0
      ..headers.addAll({
        ..._headers(jsonBody: true),
        'Cache-Control': 'no-store',
        'Pragma': 'no-cache',
      })
      ..body = jsonEncode(<String, dynamic>{
        'endpoint': endpoint,
        'username': username,
        'password': password,
        'otp': otp,
        'driver': driver,
        'revision': revision,
        'confirm': true,
      });
    final streamed = await _client.send(req).timeout(timeout);
    final resp = await http.Response.fromStream(streamed).timeout(timeout);
    if (!hasAuth || sessionKey != expectedSessionKey) {
      throw ApiException(401, '');
    }
    if (resp.statusCode >= 300 && resp.statusCode < 400) {
      throw ApiException(resp.statusCode, '');
    }
    if (resp.statusCode >= 400) {
      throw ApiException(resp.statusCode, '');
    }
    final text = utf8.decode(resp.bodyBytes);
    if (text.trim().isEmpty) return const <String, dynamic>{};
    final decoded = jsonDecode(text);
    if (decoded is Map<String, dynamic>) return decoded;
    return const <String, dynamic>{};
  }
}
