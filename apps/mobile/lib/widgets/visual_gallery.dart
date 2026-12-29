import 'dart:async';
import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';

class VisualGallery extends StatefulWidget {
  const VisualGallery({super.key, required this.legacy});
  final Widget Function() legacy;
  @override
  State<VisualGallery> createState() => _VisualGalleryState();
}

class _VisualGalleryState extends State<VisualGallery> {
  static const views = {
    'featured': '精选',
    'mine': '我的',
    'scene': '场景',
    'outfit': '穿搭',
    'look': '外观',
    'state': '状态',
    'action': '动作',
    'angle': '视角',
  };
  String owner = '', view = 'featured', error = '';
  bool loading = false, legacy = false, results = false, managing = false;
  int seq = 0, offset = 0;
  Map<String, dynamic> data = {};
  Map<String, List<String>> groups = {};
  final Set<String> excluded = {};
  List<String> refs = [];
  String actor = '', excludeActor = '';
  final TextEditingController text = TextEditingController();
  Map<String, dynamic> get query => {
    'groups': groups.values.where((e) => e.isNotEmpty).toList(),
    'exclude': excluded.toList(),
    'refs': refs,
    'text': text.text.trim(),
    if (actor.isNotEmpty) 'actor': actor,
    if (excludeActor.isNotEmpty) 'exclude_actor': excludeActor,
  };
  String scope(AveraAppState app) =>
      '${app.api.sessionKey}|${app.currentUser.id}|${app.role}';
  bool valid(AveraAppState app) =>
      app.isLoggedIn && app.api.hasAuth && scope(app) == owner;
  List<Map<String, dynamic>> maps(dynamic value) =>
      value is List
          ? value
              .whereType<Map>()
              .map((e) => Map<String, dynamic>.from(e))
              .toList()
          : [];

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final current = scope(app);
    if (owner == current) return;
    owner = current;
    seq++;
    data = {};
    groups = {};
    excluded.clear();
    refs = [];
    actor = '';
    excludeActor = '';
    text.clear();
    view = 'featured';
    offset = 0;
    results = false;
    legacy = false;
    error = '';
    managing = false;
    if (valid(app))
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(load());
      });
  }

  @override
  void dispose() {
    seq++;
    text.dispose();
    super.dispose();
  }

  Future<void> load() async {
    final app = AveraAppScope.of(context);
    if (!valid(app)) return;
    final s = ++seq;
    setState(() {
      loading = true;
      error = '';
    });
    try {
      final response = await app.api.postJson(
        '/api/v1/gallery/browse',
        body: {
          'view': view,
          'query': query,
          'offset': offset,
          'limit': 36,
          'incognito': false,
        },
      );
      if (!mounted || s != seq || !valid(AveraAppScope.of(context))) return;
      setState(() {
        data = response;
        loading = false;
      });
    } catch (e) {
      if (!mounted || s != seq || !valid(AveraAppScope.of(context))) return;
      setState(() {
        loading = false;
        if (e is ApiException && e.statusCode == 404) {
          legacy = true;
        } else {
          error = '画廊加载失败，请重试。';
        }
      });
    }
  }

  Future<void> manage(Map<String, dynamic> action) async {
    final app = AveraAppScope.of(context);
    if (managing || !valid(app)) return;
    final captured = owner;
    setState(() => managing = true);
    try {
      final response = await app.api.postJsonOnce(
        '/api/v1/gallery/manage',
        body: {...action, 'incognito': false},
      );
      if (!mounted || owner != captured || !valid(AveraAppScope.of(context)))
        return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            response['ok'] == true
                ? '${response['message'] ?? '已更新'}'
                : '未收到更新确认，请刷新核对。',
          ),
        ),
      );
      await load();
    } catch (_) {
      if (mounted && owner == captured && valid(AveraAppScope.of(context))) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('操作结果未确认，请刷新核对。')));
      }
    } finally {
      if (mounted && owner == captured) setState(() => managing = false);
    }
  }

  Widget picture(Map<String, dynamic> photo) {
    final app = AveraAppScope.of(context);
    final path = '${photo['url'] ?? ''}';
    // Gallery images require the current account. Never forward its token to another host.
    if (!path.startsWith('/api/v1/gallery/images/'))
      return const ColoredBox(color: Colors.black12);
    return Image.network(
      app.api.resolveUrl(path),
      fit: BoxFit.cover,
      headers: {'Authorization': 'Bearer ${app.api.token}'},
      errorBuilder:
          (_, _, _) => const Center(child: Icon(Icons.broken_image_outlined)),
    );
  }

  void openPhoto(List<Map<String, dynamic>> photos, int index) {
    final startOwner = owner;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder:
            (_) => _GalleryViewer(
              photos: photos,
              index: index,
              picture: picture,
              isCurrent:
                  (app) =>
                      mounted &&
                      startOwner == owner &&
                      scope(app) == startOwner &&
                      app.isLoggedIn &&
                      app.api.hasAuth,
              feedback: (photo) => feedback(photo),
            ),
      ),
    );
  }

  void feedback(Map<String, dynamic> photo) {
    final captured = owner;
    bool sameOwner() =>
        mounted && owner == captured && valid(AveraAppScope.of(context));
    void act(Map<String, dynamic> action) {
      if (sameOwner()) unawaited(manage(action));
    }

    final available = maps(data['terms']);
    final tags =
        photo['tags'] is List
            ? (photo['tags'] as List).map((e) => '$e').toSet()
            : <String>{};
    final terms =
        available.where((term) => tags.contains('${term['id']}')).toList();
    showModalBottomSheet<void>(
      context: context,
      builder:
          (sheet) => SafeArea(
            child: ListView(
              shrinkWrap: true,
              children: [
                ListTile(
                  title: Text(photo['liked'] == true ? '取消收藏这张图' : '收藏这张图'),
                  onTap: () {
                    Navigator.pop(sheet);
                    act({
                      'op': 'like',
                      'photo': photo['id'],
                      'value': photo['liked'] != true,
                    });
                  },
                ),
                for (final term in terms) ...[
                  ListTile(
                    title: Text('${term['name']}：这次不要'),
                    onTap: () {
                      Navigator.pop(sheet);
                      if (!sameOwner()) return;
                      setState(() {
                        excluded.add('${term['id']}');
                        for (final values in groups.values) {
                          values.remove('${term['id']}');
                        }
                        results = true;
                        offset = 0;
                      });
                      load();
                    },
                  ),
          if (term['markable'] == true) ListTile(
                    title: Text('${term['name']}：识别不对'),
                    onTap: () {
                      Navigator.pop(sheet);
                      act({
                        'op': 'negative',
                        'term': term['id'],
                        'photo': photo['id'],
                      });
                    },
                  ),
                  ListTile(
                    title: Text('${term['name']}：以后少推荐'),
                    onTap: () {
                      Navigator.pop(sheet);
                      act({'op': 'reduce', 'term': term['id'], 'value': true});
                    },
                  ),
                  ListTile(
                    title: Text('${term['name']}：撤销上次识别修正'),
                    onTap: () {
                      Navigator.pop(sheet);
                      act({'op': 'undo', 'term': term['id']});
                    },
                  ),
                ],
                for (final term in available.where(
                  (t) => t['markable'] == true && t['person'] != true,
                ))
                  ListTile(
                    title: Text('个人标记：${term['name']}'),
                    onTap: () {
                      final marked = maps(
                        photo['marks'],
                      ).any((m) => m['id'] == term['id'] && m['subject'] == 0);
                      Navigator.pop(sheet);
                      act({
                        'op': 'mark',
                        'term': term['id'],
                        'photo': photo['id'],
                        'subject': 0,
                        'value': !marked,
                      });
                    },
                  ),
              ],
            ),
          ),
    );
  }

  void chooseCard(Map<String, dynamic> card) {
    final q = card['query'];
    if (q is! Map) return;
    final rawGroups = q['groups'];
    setState(() {
      groups = {};
      var i = 0;
      if (rawGroups is List) {
        for (final g in rawGroups) {
          if (g is List) groups['card${i++}'] = g.map((x) => '$x').toList();
        }
      }
      excluded
        ..clear()
        ..addAll(
          (q['exclude'] is List ? q['exclude'] as List : []).map((e) => '$e'),
        );
      refs =
          (q['refs'] is List ? q['refs'] as List : [])
              .map((e) => '$e')
              .toList();
      actor = '${q['actor'] ?? ''}';
      excludeActor = '${q['exclude_actor'] ?? ''}';
      text.text = '${q['text'] ?? ''}';
      results = true;
      offset = 0;
    });
    load();
  }

  Future<void> saveQuery() async {
    final captured = owner;
    final controller = TextEditingController();
    final name = await showDialog<String>(
      context: context,
      builder:
          (dialog) => AlertDialog(
            title: const Text('保存这个组合'),
            content: TextField(
              controller: controller,
              maxLength: 100,
              decoration: const InputDecoration(labelText: '名称'),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(dialog),
                child: const Text('取消'),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(dialog, controller.text.trim()),
                child: const Text('保存'),
              ),
            ],
          ),
    );
    controller.dispose();
    if (name == null ||
        name.isEmpty ||
        !mounted ||
        owner != captured ||
        !valid(AveraAppScope.of(context)))
      return;
    await manage({'op': 'save', 'name': name, 'query': query});
  }

  @override
  Widget build(BuildContext context) {
    if (!valid(AveraAppScope.of(context)))
      return const Center(child: Text('请登录后查看画廊'));
    if (legacy) return widget.legacy();
    final sections = maps(data['sections']);
    final photos = maps(data['photos']);
    final terms = maps(data['terms']);
    final capturedOwner = owner;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Wrap(
          spacing: 6,
          children: [
            for (final entry in views.entries)
              ChoiceChip(
                label: Text(entry.value),
                selected: view == entry.key,
                onSelected: (_) {
                  setState(() {
                    view = entry.key;
                    groups = {};
                    excluded.clear();
                    refs = [];
                    actor = '';
                    excludeActor = '';
                    text.clear();
                    results = false;
                    offset = 0;
                  });
                  load();
                },
              ),
          ],
        ),
        TextField(
          controller: text,
          maxLength: 160,
          decoration: const InputDecoration(labelText: '描述想找的画面'),
          onSubmitted: (_) {
            setState(() {
              results = true;
              offset = 0;
            });
            load();
          },
        ),
        Wrap(
          spacing: 6,
          children: [
            FilledButton(
              onPressed:
                  loading
                      ? null
                      : () {
                        setState(() {
                          results = true;
                          offset = 0;
                        });
                        load();
                      },
              child: const Text('查看结果'),
            ),
            TextButton(
              onPressed: () {
                setState(() {
                  groups = {};
                  excluded.clear();
                  refs = [];
                  actor = '';
                  excludeActor = '';
                  text.clear();
                  results = false;
                  offset = 0;
                });
                load();
              },
              child: const Text('清除条件'),
            ),
            TextButton(
              onPressed: loading || managing ? null : saveQuery,
              child: const Text('保存组合'),
            ),
          ],
        ),
        if (terms.isNotEmpty) const Text('点选包含，长按排除；同类任选，不同类组合'),
        Wrap(
          spacing: 6,
          children: [
            for (final term in terms)
              GestureDetector(
                onLongPress: () {
                  final id = '${term['id']}';
                  setState(() {
                    excluded.contains(id)
                        ? excluded.remove(id)
                        : excluded.add(id);
                    for (final values in groups.values) {
                      values.remove(id);
                    }
                  });
                },
                child: FilterChip(
                  label: Text(
                    '${term['name']}${excluded.contains('${term['id']}') ? ' · 排除' : ''}',
                  ),
                  selected: groups.values.any(
                    (g) => g.contains('${term['id']}'),
                  ),
                  onSelected: (v) {
                    final id = '${term['id']}';
                    final group = '${term['group']}';
                    setState(() {
                      excluded.remove(id);
                      final values = groups.putIfAbsent(group, () => []);
                      v ? values.add(id) : values.remove(id);
                    });
                  },
                ),
              ),
          ],
        ),
        if (loading)
          const Center(child: CircularProgressIndicator())
        else if (error.isNotEmpty)
          Column(
            children: [
              TextButton(onPressed: load, child: Text('$error 点击重试')),
              TextButton(
                onPressed: () => setState(() => legacy = true),
                child: const Text('打开原视觉频道'),
              ),
            ],
          )
        else if (results) ...[
          Text('${data['message'] ?? ''}  ${data['total'] ?? photos.length} 张'),
          GridView.builder(
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            itemCount: photos.length,
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 2,
              crossAxisSpacing: 8,
              mainAxisSpacing: 8,
            ),
            itemBuilder:
                (_, i) => GestureDetector(
                  key: ValueKey('gallery-photo-${photos[i]['id']}'),
                  onTap: () => openPhoto(photos, i),
                  onLongPress: () => feedback(photos[i]),
                  child: picture(photos[i]),
                ),
          ),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              TextButton(
                onPressed:
                    offset > 0
                        ? () {
                          setState(
                            () => offset = (offset - 36).clamp(0, 10000000),
                          );
                          load();
                        }
                        : null,
                child: const Text('上一页'),
              ),
              TextButton(
                onPressed:
                    data['more'] == true
                        ? () {
                          setState(() => offset += 36);
                          load();
                        }
                        : null,
                child: const Text('下一页'),
              ),
            ],
          ),
        ] else ...[
          for (final section in sections) ...[
            Text(
              '${section['title'] ?? ''}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            for (final card in maps(section['cards'])) ...[
              ListTile(
                title: Text('${card['name'] ?? ''}'),
                subtitle: Text('${card['works'] ?? 0} 部'),
                onTap: () => chooseCard(card),
                trailing: PopupMenuButton<String>(
                  onSelected: (op) async {
                    if (!mounted ||
                        owner != capturedOwner ||
                        !valid(AveraAppScope.of(context)))
                      return;
                    if (op == 'delete') {
                      final accepted = await showDialog<bool>(
                        context: context,
                        builder:
                            (dialog) => AlertDialog(
                              title: const Text('移除这个组合？'),
                              content: const Text('原图和收藏会保留。'),
                              actions: [
                                TextButton(
                                  onPressed: () => Navigator.pop(dialog, false),
                                  child: const Text('取消'),
                                ),
                                FilledButton(
                                  onPressed: () => Navigator.pop(dialog, true),
                                  child: const Text('移除'),
                                ),
                              ],
                            ),
                      );
                      if (accepted == true &&
                          mounted &&
                          owner == capturedOwner &&
                          valid(AveraAppScope.of(context))) {
                        await manage({'op': 'delete', 'card': card['id']});
                      }
                    } else {
                      manage({
                        'op': op,
                        'card': card['id'],
                        'query': card['query'],
                        if (op == 'pin') 'name': card['name'],
                        'value':
                            card[op == 'pin' ? 'pinned' : 'hidden'] != true,
                      });
                    }
                  },
                  itemBuilder:
                      (_) => [
                        PopupMenuItem(
                          value: 'pin',
                          child: Text(card['pinned'] == true ? '取消置顶' : '置顶'),
                        ),
                        PopupMenuItem(
                          value: 'hide',
                          child: Text(card['hidden'] == true ? '恢复显示' : '隐藏'),
                        ),
                        if (card['personal'] == true)
                          const PopupMenuItem(
                            value: 'delete',
                            child: Text('移除组合'),
                          ),
                      ],
                ),
              ),
              SizedBox(
                height: 100,
                child: Row(
                  children: [
                    for (final (i, photo)
                        in maps(card['photos']).take(3).indexed)
                      Expanded(
                        flex: i == 0 ? 2 : 1,
                        child: GestureDetector(
                          onTap: () => openPhoto(maps(card['photos']), i),
                          child: SizedBox.expand(child: picture(photo)),
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ],
          if (sections.isEmpty) Text('${data['message'] ?? '暂无画廊内容'}'),
        ],
      ],
    );
  }
}

class _GalleryViewer extends StatefulWidget {
  const _GalleryViewer({
    required this.photos,
    required this.index,
    required this.picture,
    required this.isCurrent,
    required this.feedback,
  });
  final List<Map<String, dynamic>> photos;
  final int index;
  final Widget Function(Map<String, dynamic>) picture;
  final bool Function(AveraAppState) isCurrent;
  final void Function(Map<String, dynamic>) feedback;
  @override
  State<_GalleryViewer> createState() => _GalleryViewerState();
}

class _GalleryViewerState extends State<_GalleryViewer> {
  late int index = widget.index;
  late final PageController controller = PageController(
    initialPage: widget.index,
  );
  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.isCurrent(AveraAppScope.of(context)))
      return const Scaffold(body: Center(child: Text('账号已切换，请返回')));
    return Scaffold(
      appBar: AppBar(
        title: Text('${index + 1} / ${widget.photos.length}'),
        actions: [
          IconButton(
            onPressed: () => widget.feedback(widget.photos[index]),
            icon: const Icon(Icons.more_horiz),
          ),
        ],
      ),
      body: PageView.builder(
        controller: controller,
        itemCount: widget.photos.length,
        onPageChanged: (i) => setState(() => index = i),
        itemBuilder:
            (_, i) => InteractiveViewer(
              child: Center(child: widget.picture(widget.photos[i])),
            ),
      ),
    );
  }
}
