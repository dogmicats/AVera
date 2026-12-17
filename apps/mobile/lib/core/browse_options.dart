/// Shared sort & filter options across all list pages (1:1 from amane-hap BrowseOptions.ets).

class ChipOption {
  const ChipOption(this.key, this.label);
  final String key;
  final String label;
}

class SortOption {
  const SortOption(this.key, this.label, this.defaultOrder);
  final String key;
  final String label;
  final String defaultOrder;
}

const List<SortOption> kSortOptions = [
  SortOption('recent', '最近更新', 'desc'),
  SortOption('release', '发行日期', 'desc'),
  SortOption('score', '评分', 'desc'),
  SortOption('myrating', '我的评分', 'desc'),
  SortOption('cast_age', '出演年龄', 'asc'),
  SortOption('number', '编号', 'asc'),
  SortOption('title', '标题', 'asc'),
  SortOption('runtime', '时长', 'desc'),
  SortOption('versions', '版本数', 'desc'),
  SortOption('random', '随机', 'desc'),
];

const List<SortOption> kLibrarySortOptions = [
  SortOption('recent', '首次收录', 'desc'),
  SortOption('first_source', '首次有文件', 'desc'),
  SortOption('latest_source', '新增片源', 'desc'),
  SortOption('metadata_updated', '资料更新', 'desc'),
  SortOption('release', '发行日期', 'desc'),
  SortOption('file_size', '文件大小', 'desc'),
  SortOption('file_duration', '实测时长', 'desc'),
  SortOption('score', '评分', 'desc'),
  SortOption('myrating', '我的评分', 'desc'),
  SortOption('cast_age', '出演年龄', 'asc'),
  SortOption('number', '编号', 'asc'),
  SortOption('title', '标题', 'asc'),
  SortOption('runtime', '片库时长', 'desc'),
  SortOption('versions', '版本数', 'desc'),
  SortOption('random', '随机', 'desc'),
];

const List<ChipOption> kStateOptions = [
  ChipOption('', '全部'),
  ChipOption('unwatched', '未看过'),
  ChipOption('watched', '已看完'),
  ChipOption('playing', '播放中'),
  ChipOption('online', '仅在线'),
  ChipOption('offline', '冷盘离线'),
];

const List<ChipOption> kSubOptions = [
  ChipOption('', '全部'),
  ChipOption('1', '有中字'),
  ChipOption('0', '无中字'),
];

const List<ChipOption> kMosaicOptions = [
  ChipOption('', '全部'),
  ChipOption('uncensored', '无码'),
  ChipOption('cracked', '破解'),
  ChipOption('ltx', 'LTX'),
  ChipOption('leaked', '流出'),
];

const List<ChipOption> kVersionOptions = [
  ChipOption('', '全部'),
  ChipOption('1', '多版本'),
  ChipOption('0', '单文件'),
];

const List<ChipOption> kMyRatingOptions = [
  ChipOption('', '全部'),
  ChipOption('5', '5 星'),
  ChipOption('4', '4 星以上'),
  ChipOption('3', '3 星以上'),
  ChipOption('2', '2 星以上'),
  ChipOption('1', '1 星以上'),
  ChipOption('none', '未评分'),
];

const List<ChipOption> kScoreOptions = [
  ChipOption('', '全部'),
  ChipOption('4.5', '4.5+'),
  ChipOption('4.0', '4.0+'),
  ChipOption('3.5', '3.5+'),
];

const List<ChipOption> kYearOptions = [
  ChipOption('', '全部'),
  ChipOption('2026', '2026+'),
  ChipOption('2025', '2025+'),
  ChipOption('2024', '2024+'),
  ChipOption('old', '2023 及以前'),
];

const List<ChipOption> kMoodOptions = [
  ChipOption('', '全部色感'),
  ChipOption('warm', '暖光'),
  ChipOption('cool', '冷调'),
  ChipOption('neon', '霓虹暗夜'),
];

const List<ChipOption> kAgeBands = [
  ChipOption('', '全部'),
  ChipOption('18-24', '18–24 岁'),
  ChipOption('25-29', '25–29 岁'),
  ChipOption('30-34', '30–34 岁'),
  ChipOption('35-90', '35 岁以上'),
];

String sortLabelOf(String key) {
  for (final opt in kSortOptions) {
    if (opt.key == key) return opt.label;
  }
  for (final opt in kLibrarySortOptions) {
    if (opt.key == key) return opt.label;
  }
  return '最近更新';
}

String sortDefOf(String key) {
  for (final opt in kSortOptions) {
    if (opt.key == key) return opt.defaultOrder;
  }
  for (final opt in kLibrarySortOptions) {
    if (opt.key == key) return opt.defaultOrder;
  }
  return 'desc';
}
