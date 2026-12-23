import type {
  ActorDetail,
  ActorItem,
  AiConfigData,
  CalendarDay,
  ChaptersPayload,
  CollectionItem,
  ContrastPair,
  FacetItem,
  HighlightsPayload,
  HomeData,
  ItemDetail,
  LlmUsageResp,
  MediaItem,
  PlotTagItem,
  RadarResponse,
  ShortsItem,
  SmartSearchResponse,
  StatsOverview,
  StillItem,
  StorageReport,
  StoryScriptResp,
  TasteResponse,
  VisualChannel,
  WardrobeTag,
} from '@/types/amane';

function svgCard(
  code: string,
  subtitle: string,
  c1: string,
  c2: string,
  w = 640,
  h = 900,
): string {
  const safeCode = code.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  const safeSub = subtitle.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
    <defs>
      <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="${c1}"/>
        <stop offset="55%" stop-color="#141118"/>
        <stop offset="100%" stop-color="${c2}"/>
      </linearGradient>
      <radialGradient id="r" cx="25%" cy="22%" r="65%">
        <stop offset="0%" stop-color="${c2}" stop-opacity="0.55"/>
        <stop offset="100%" stop-color="#0B0B0F" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <rect width="100%" height="100%" fill="url(#g)"/>
    <rect width="100%" height="100%" fill="url(#r)"/>
    <circle cx="${Math.round(w * 0.78)}" cy="${Math.round(h * 0.28)}" r="${Math.round(Math.min(w, h) * 0.24)}" fill="${c1}" fill-opacity="0.22"/>
    <rect x="28" y="28" width="${w - 56}" height="${h - 56}" rx="20" fill="none" stroke="rgba(255,255,255,0.12)" stroke-width="1.5"/>
    <text x="48" y="${h - 152}" fill="rgba(255,255,255,0.92)" font-family="system-ui,sans-serif" font-size="${w > 700 ? 44 : 34}" font-weight="700" letter-spacing="2">${safeCode}</text>
    <text x="48" y="${h - 108}" fill="rgba(255,255,255,0.62)" font-family="system-ui,sans-serif" font-size="${w > 700 ? 22 : 18}">${safeSub}</text>
  </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export const DEMO_ITEMS: MediaItem[] = [
  {
    id: 1001,
    number: 'AMN-301',
    title: '雨夜电车与末班车厢里的微光告白',
    plot: '梅雨季的深夜末班电车，两位久别重逢的旧友在摇曳的冷蓝车窗光影间打破沉默，从试探到坦诚，演绎一段细腻而克制的都市情感长篇。',
    actors: ['星野葵', '白石凛'],
    tags: ['雨夜', '电车', '剧情向', '久别重逢', '中字'],
    studio: 'Velvet Cinema',
    series: '午夜轨跡',
    release: '2026-10-18',
    runtime: 128,
    score: 9.1,
    my_rating: 5,
    favorite: true,
    watch_later: false,
    marks: ['中字', '4K'],
    position: 2410,
    duration: 7680,
    versions: 2,
    reason_kind: 'taste',
    reason_text: '与你近期高频五星收藏的「雨夜 · 剧情向 · 星野葵」高度契合',
    has_chapters: true,
    has_story: true,
    poster: svgCard('AMN-301', '雨夜电车 · 剧情章节', '#311528', '#D95382', 480, 680),
    fanart: svgCard('AMN-301', 'Velvet Cinema · 午夜轨跡', '#1A1328', '#D95382', 1280, 720),
    palette: { dominant: '#D95382', secondary: '#4E7AE6', muted_bg: '#181119', glow: '#F28CB0' },
  },
  {
    id: 1002,
    number: 'AMN-302',
    title: '箱根暖灯温泉旅馆：三日两夜的静谧胶片纪行',
    plot: '深秋山谷间的木质老旅馆，暖琥珀色廊灯与雾气交织。从黄昏初遇、深夜对酌到清晨雪落，镜头质感如 35mm 复古电影。',
    actors: ['朝仓纱织'],
    tags: ['温泉旅馆', '暖光胶片', '轻熟', '剧情向', '中字'],
    studio: 'Amber Frame',
    series: '旅馆手记',
    release: '2026-11-04',
    runtime: 142,
    score: 8.8,
    my_rating: 4,
    favorite: true,
    watch_later: true,
    marks: ['中字', '破解'],
    position: 1120,
    duration: 8520,
    versions: 1,
    reason_kind: 'series',
    reason_text: '「旅馆手记」系列新作，镜头暖光与慢节奏叙事延续高口碑',
    has_chapters: true,
    has_story: true,
    poster: svgCard('AMN-302', '箱根温泉 · 复古胶片', '#2B1E10', '#D4913B', 480, 680),
    fanart: svgCard('AMN-302', 'Amber Frame · 旅馆手记', '#1C140B', '#D4913B', 1280, 720),
    palette: { dominant: '#D4913B', secondary: '#D96857', muted_bg: '#18140F', glow: '#F4C97E' },
  },
  {
    id: 1003,
    number: 'AMN-303',
    title: '高楼落地窗后的深海霓虹：加班夜的失控边界',
    plot: '写字楼三十层的落地窗外下着冷雨，平时一丝不苟的上司在方案定稿后的独处时刻展现出截然不同的一面。',
    actors: ['神崎怜奈'],
    tags: ['办公室', '高冷反差', '夜景', '黑丝', '中字'],
    studio: 'Noir Studio',
    series: '都市反差录',
    release: '2026-09-22',
    runtime: 118,
    score: 8.9,
    my_rating: 5,
    favorite: false,
    watch_later: true,
    marks: ['中字', '无码'],
    position: 0,
    duration: 7080,
    versions: 1,
    reason_kind: 'similar',
    reason_text: '喜欢「都市反差」与「高冷反差」桥段的影迷高分推荐',
    has_chapters: true,
    has_story: false,
    poster: svgCard('AMN-303', '深海霓虹 · 反差张力', '#12192E', '#4E7AE6', 480, 680),
    fanart: svgCard('AMN-303', 'Noir Studio · 都市反差录', '#0E1424', '#4E7AE6', 1280, 720),
    palette: { dominant: '#4E7AE6', secondary: '#7E62E8', muted_bg: '#111520', glow: '#80B3FF' },
  },
  {
    id: 1004,
    number: 'AMN-304',
    title: '仲夏海滨泳池与青透阳光的午后秘密',
    plot: '蝉鸣不断的盛夏海边别墅，微风吹动白色纱帘，水波折射出清透松石蓝光影。',
    actors: ['夏目晴香', '星野葵'],
    tags: ['海边', '阳光', '清纯', '双人共演', '中字'],
    studio: 'Azure Film',
    series: '夏日微风',
    release: '2026-08-15',
    runtime: 135,
    score: 8.5,
    my_rating: 0,
    favorite: false,
    watch_later: false,
    marks: ['中字'],
    position: 0,
    duration: 8100,
    versions: 2,
    reason_kind: 'fresh',
    reason_text: '库内高分未看新片，松石青光影视觉频道精选代表作',
    has_chapters: true,
    has_story: true,
    poster: svgCard('AMN-304', '仲夏海滨 · 清透日光', '#0F2625', '#2BA89C', 480, 680),
    fanart: svgCard('AMN-304', 'Azure Film · 夏日微风', '#0C1E1E', '#2BA89C', 1280, 720),
    palette: { dominant: '#2BA89C', secondary: '#45B075', muted_bg: '#101818', glow: '#6ADBD0' },
  },
  {
    id: 1005,
    number: 'AMN-305',
    title: '暮紫爵士酒吧：午夜微醺的隐秘对白',
    plot: '地下黑胶酒吧的绒面卡座里，萨克斯风与低沉对话交织，光影在暮紫与赤陶之间缓慢流动。',
    actors: ['月城美羽'],
    tags: ['酒吧', '微醺', '御姐', '剧情向'],
    studio: 'Velvet Cinema',
    series: '午夜轨跡',
    release: '2026-11-20',
    runtime: 122,
    score: 8.7,
    my_rating: 4,
    favorite: false,
    watch_later: false,
    marks: ['中字', '破解'],
    position: 4320,
    duration: 7320,
    versions: 1,
    reason_kind: 'explore',
    reason_text: '探索推荐：低饱和暮紫影调与慢热对白戏份极佳',
    has_chapters: true,
    has_story: false,
    poster: svgCard('AMN-305', '暮紫爵士 · 午夜微醺', '#1E1535', '#7E62E8', 480, 680),
    fanart: svgCard('AMN-305', 'Velvet Cinema · 爵士夜色', '#17112A', '#7E62E8', 1280, 720),
    palette: { dominant: '#7E62E8', secondary: '#D95382', muted_bg: '#14121E', glow: '#B197FC' },
  },
  {
    id: 1006,
    number: 'AMN-306',
    title: '森林玻璃花房与晨雾里的温柔守护',
    plot: '远离喧嚣的山间植物园玻璃房，清晨薄雾与低饱和青苔绿构筑出极具呼吸感的治愈篇章。',
    actors: ['白石凛'],
    tags: ['清晨', '温柔', '治愈', '中字'],
    studio: 'Moss Pictures',
    series: '四季花房',
    release: '2026-07-11',
    runtime: 110,
    score: 8.4,
    my_rating: 0,
    favorite: true,
    watch_later: false,
    marks: ['中字'],
    position: 0,
    duration: 6600,
    versions: 1,
    reason_kind: 'explore',
    reason_text: '白石凛代表作之一，自然光构图口碑出众',
    has_chapters: false,
    has_story: false,
    poster: svgCard('AMN-306', '晨雾花房 · 森系光影', '#10241A', '#45B075', 480, 680),
    fanart: svgCard('AMN-306', 'Moss Pictures · 四季花房', '#0E1C14', '#45B075', 1280, 720),
    palette: { dominant: '#45B075', secondary: '#2BA89C', muted_bg: '#101714', glow: '#86E0AC' },
  },
];

export const DEMO_HOME: HomeData = {
  hero: DEMO_ITEMS.slice(0, 4),
  continue: DEMO_ITEMS.filter((i) => (i.position || 0) > 0),
  recommend: DEMO_ITEMS,
  banners: DEMO_ITEMS.slice(0, 5),
  libraries: [
    { id: 1, name: '云端甄选库', count: 1898, cover: DEMO_ITEMS[0].fanart },
    { id: 2, name: '本地 4K 典藏', count: 642, cover: DEMO_ITEMS[1].fanart },
    { id: 3, name: '剧情中字库', count: 1205, cover: DEMO_ITEMS[2].fanart },
    { id: 4, name: '特摄与番外', count: 418, cover: DEMO_ITEMS[4].fanart },
  ],
  rows: [
    { kind: 'recent', id: 'recent', title: '最近入库', count: 6, items: DEMO_ITEMS },
    { kind: 'top', id: 'top', title: '高分口碑精选', count: 6, items: [...DEMO_ITEMS].sort((a, b) => (b.score || 0) - (a.score || 0)) },
  ],
  generated_at: new Date().toISOString(),
  home_date: new Date().toISOString().slice(0, 10),
};

export function getDemoDetail(id: number): ItemDetail {
  const base = DEMO_ITEMS.find((i) => i.id === id) ?? DEMO_ITEMS[0];
  return {
    ...base,
    favorite: Boolean(base.favorite),
    position: base.position || 0,
    duration: base.duration || 7200,
    finished: false,
    marks: base.marks || ['中字'],
    files: [
      {
        id: id * 10 + 1,
        path: `/media/local/${base.number}/${base.number}-4K-C.mp4`,
        size: 6_840_000_000,
        duration: base.duration || 7200,
        definition: '4K',
        mosaic: '破解',
        has_subtitle_in_name: true,
        has_external_subtitle: true,
        library_id: 2,
      },
      {
        id: id * 10 + 2,
        path: `/media2/cloud/${base.number}/${base.number}-1080p.mkv`,
        size: 3_420_000_000,
        duration: base.duration || 7200,
        definition: '1080P',
        mosaic: '原版',
        has_subtitle_in_name: false,
        has_external_subtitle: true,
        library_id: 1,
      },
    ],
    stills: [
      svgCard(`${base.number} · 剧照 01`, '片头氛围定场', base.palette?.dominant || '#D95382', '#1C1624', 960, 540),
      svgCard(`${base.number} · 剧照 02`, '主线对话转折', '#241B35', base.palette?.secondary || '#4E7AE6', 960, 540),
      svgCard(`${base.number} · 剧照 03`, '特写光影张力', '#2D1A18', base.palette?.dominant || '#D4913B', 960, 540),
      svgCard(`${base.number} · 剧照 04`, '终幕余韵定格', '#122224', base.palette?.secondary || '#2BA89C', 960, 540),
    ],
    still_likes: [],
    comments: [
      {
        id: 1,
        body: '画面构图与对白节奏极其克制，配合剧情章节的「只看剧情」体验堪比独立电影。',
        created_at: '2026-11-28 21:14',
        updated_at: '2026-11-28 21:14',
        mine: true,
      },
    ],
    collection_ids: [1],
    plot_summary: base.plot,
    plot_tags: ['久别重逢', '雨夜微光', '反差张力'],
    has_chapters: true,
    chapter_count: 5,
    has_story: true,
    story_styles: ['ultimate', 'light_novel', 'noir'],
  };
}

export function getDemoChapters(id: number): ChaptersPayload {
  const item = DEMO_ITEMS.find((i) => i.id === id) ?? DEMO_ITEMS[0];
  return {
    ok: true,
    metadata_id: id,
    status: 'done',
    summary: item.plot || 'AI 剧情拆解已完成，包含 5 幕起承转合章节。',
    llm_configured: true,
    paused: false,
    tags: [
      { id: 1, name: '久别重逢', category: '情感脉络', count: 28 },
      { id: 2, name: '雨夜独处', category: '空间氛围', count: 41 },
      { id: 3, name: '高冷反差', category: '人物弧光', count: 64 },
    ],
    chapters: [
      {
        idx: 1,
        start_ms: 0,
        end_ms: 920_000,
        kind: 'plot',
        title: '第一幕 · 末班车窗外的冷雨',
        detail: '人物在深夜站台意外相遇，简短寒暄背后埋下三年前未说出口的伏笔。',
        quote_text: '「没想到过了这么久，你还是习惯坐最后一节车厢。」',
        thumb: svgCard('CH 01', '00:00 · 站台重逢', '#1C1628', '#4E7AE6', 640, 360),
      },
      {
        idx: 2,
        start_ms: 920_000,
        end_ms: 2_280_000,
        kind: 'plot',
        title: '第二幕 · 暖灯下的试探与留白',
        detail: '两人避雨进入巷尾咖啡馆，灯光由冷转暖，过往误会逐层揭开。',
        quote_text: '「当时没追出去，是我这些年最后悔的一件事。」',
        thumb: svgCard('CH 02', '15:20 · 暖灯留白', '#2A1D12', '#D4913B', 640, 360),
      },
      {
        idx: 3,
        start_ms: 2_280_000,
        end_ms: 4_120_000,
        kind: 'nsfw',
        title: '第三幕 · 失控边缘的情感宣泄',
        detail: '情绪压抑到顶点后的释放段落，镜头节奏转为高密度近景。',
        spoiler: true,
        thumb: svgCard('CH 03', '38:00 · 情感宣泄', '#331724', '#D95382', 640, 360),
      },
      {
        idx: 4,
        start_ms: 4_120_000,
        end_ms: 5_840_000,
        kind: 'plot',
        title: '第四幕 · 黎明前夜的坦白',
        detail: '雨势渐歇，窗帘缝隙透进微蓝晨光，人物完成内心和解。',
        quote_text: '「天亮之前，就当时间停在今晚吧。」',
        thumb: svgCard('CH 04', '68:40 · 晨光和解', '#111C28', '#2BA89C', 640, 360),
      },
      {
        idx: 5,
        start_ms: 5_840_000,
        end_ms: 7_680_000,
        kind: 'nsfw',
        title: '终幕 · 余韵与定格',
        detail: '收尾高潮与长镜头余韵，留白收束全片。',
        thumb: svgCard('CH 05', '97:20 · 终幕定格', '#261830', '#7E62E8', 640, 360),
      },
    ],
  };
}

export function getDemoStory(id: number, style = 'ultimate'): StoryScriptResp {
  const item = DEMO_ITEMS.find((i) => i.id === id) ?? DEMO_ITEMS[0];
  return {
    ok: true,
    metadata_id: id,
    style,
    story_title: item.title,
    epigraph: '「所有看似偶然的重逢，都是被时间藏起来的伏笔。」',
    word_count: 1480,
    cached: true,
    novelized: true,
    available_styles: ['ultimate', 'light_novel', 'noir', 'poetic', 'diary', 'script'],
    pages: [
      {
        idx: 1,
        start_ms: 0,
        end_ms: 920_000,
        kind: 'plot',
        title: '序章 · 梅雨季的末班站台',
        epigraph: '23:42 · 站台广播回荡在潮湿空气里',
        context: '玻璃窗外雨滴拉成细长的银线，车厢冷白灯照亮了角落里熟悉的侧影。',
        narration:
          '雨点敲打着铁皮雨棚，发出细碎而连绵的节奏。她收起透明雨伞时，指尖还沾着微凉的水珠。车门合拢前的最后一秒，视线越过空荡的车厢落在对面座位——那个人抬头望过来的瞬间，三年的空白仿佛在荧光灯轻闪的一刹那折叠起来。',
        quote: '「没想到过了这么久，你还是习惯坐最后一节车厢。」',
        thumb: svgCard('SCENE 01', '00:00 · 末班站台', '#1A1628', '#4E7AE6', 960, 540),
      },
      {
        idx: 2,
        start_ms: 920_000,
        end_ms: 2_280_000,
        kind: 'plot',
        title: '二章 · 琥珀灯影与未竟之言',
        context: '巷口老店只剩靠窗一盏钨丝灯，蒸汽在玻璃杯口缓慢散开。',
        narration:
          '暖黄色的灯光柔和地勾勒出桌面纹理，隔绝了门外湿冷的夜风。对话起初像小心翼翼的试探，每一句都留着半拍沉默；直到杯中热茶渐凉，压在心底多年的误会才随着低声叹息被轻轻推开。',
        quote: '「当时没追出去，是我这些年最后悔的一件事。」',
        thumb: svgCard('SCENE 02', '15:20 · 琥珀灯影', '#2A1D12', '#D4913B', 960, 540),
      },
      {
        idx: 3,
        start_ms: 4_120_000,
        end_ms: 5_840_000,
        kind: 'plot',
        title: '终章 · 破晓微光',
        context: '窗外天色泛出深海蓝，雨后的风带着淡淡草木气息。',
        narration:
          '一夜长谈之后，城市远端亮起第一道灰蓝色的天际线。那些曾以为永远解不开的结，在黎明前的安静呼吸里化作笃定的目光。镜头缓缓拉远，留下一帧安静而温暖的定格。',
        quote: '「天亮之前，就当时间停在今晚吧。」',
        thumb: svgCard('SCENE 03', '68:40 · 破晓微光', '#122224', '#2BA89C', 960, 540),
      },
    ],
  };
}

export const DEMO_ACTORS: ActorItem[] = [
  { id: 1, name: '星野葵', count: 38, gender: 'female', favorite: true, cup: 'D', height: 163, birthday: '1999-04-12', image: svgCard('星野葵', 'Hoshino Aoi · 38 部', '#331724', '#D95382', 420, 420) },
  { id: 2, name: '朝仓纱织', count: 29, gender: 'female', favorite: true, cup: 'E', height: 166, birthday: '1997-11-02', image: svgCard('朝仓纱织', 'Asakura Saori · 29 部', '#2B1D10', '#D4913B', 420, 420) },
  { id: 3, name: '神崎怜奈', count: 44, gender: 'female', favorite: true, cup: 'C', height: 168, birthday: '1998-06-21', image: svgCard('神崎怜奈', 'Kanzaki Reina · 44 部', '#141B30', '#4E7AE6', 420, 420) },
  { id: 4, name: '白石凛', count: 21, gender: 'female', favorite: false, cup: 'D', height: 160, birthday: '2001-01-19', image: svgCard('白石凛', 'Shiraishi Rin · 21 部', '#12261C', '#45B075', 420, 420) },
  { id: 5, name: '月城美羽', count: 33, gender: 'female', favorite: false, cup: 'F', height: 165, birthday: '1996-09-08', image: svgCard('月城美羽', 'Tsukishiro Miu · 33 部', '#21183A', '#7E62E8', 420, 420) },
  { id: 6, name: '夏目晴香', count: 17, gender: 'female', favorite: false, cup: 'C', height: 159, birthday: '2002-07-30', image: svgCard('夏目晴香', 'Natsume Haruka · 17 部', '#102626', '#2BA89C', 420, 420) },
];

export function getDemoActorDetail(id: number): ActorDetail {
  const a = DEMO_ACTORS.find((x) => x.id === id) ?? DEMO_ACTORS[0];
  return {
    ...a,
    aliases: ['Aoi H.', '星野あおい'],
    measurements: 'B88 / W58 / H86',
    debut: '2021',
    sns: [
      { platform: 'X', label: 'X / Twitter', handle: '@hoshino_official', url: 'https://x.com' },
      { platform: 'Instagram', label: 'Instagram', handle: '@hoshino.aoi', url: 'https://instagram.com' },
    ],
  };
}

export const DEMO_WARDROBE: WardrobeTag[] = [
  { name: 'OL 职场套装', count: 14, category: '职业装扮', sample_url: DEMO_ITEMS[2].poster },
  { name: '温泉和服', count: 9, category: '氛围衣橱', sample_url: DEMO_ITEMS[1].poster },
  { name: '雨夜风衣', count: 7, category: '都市街头', sample_url: DEMO_ITEMS[0].poster },
  { name: '清纯白裙', count: 11, category: '日光清透', sample_url: DEMO_ITEMS[3].poster },
];

export const DEMO_CONTRAST_PAIRS: ContrastPair[] = [
  {
    id: 'cb_1',
    front: svgCard('表 · 写真 01', '清透自然光人像', '#18243E', '#80B3FF', 520, 700),
    back: svgCard('里 · 剧照 01', 'AMN-301 · 深夜张力片段', '#331724', '#D95382', 900, 600),
    front_source: 'gravure',
    metadata_id: 1001,
    number: 'AMN-301',
    title: '雨夜电车与末班车厢里的微光告白',
  },
  {
    id: 'cb_2',
    front: svgCard('表 · 写真 02', '复古胶片街拍', '#2B1F11', '#F4C97E', 520, 700),
    back: svgCard('里 · 剧照 02', 'AMN-302 · 温泉夜话片段', '#361C18', '#D96857', 900, 600),
    front_source: 'poster',
    metadata_id: 1002,
    number: 'AMN-302',
    title: '箱根暖灯温泉旅馆：三日两夜的静谧胶片纪行',
  },
  {
    id: 'cb_3',
    front: svgCard('表 · 写真 03', '工作室精修封面', '#1D1834', '#B197FC', 520, 700),
    back: svgCard('里 · 剧照 03', 'AMN-303 · 落地窗反差镜头', '#141B2D', '#4E7AE6', 900, 600),
    front_source: 'still_clean',
    metadata_id: 1003,
    number: 'AMN-303',
    title: '高楼落地窗后的深海霓虹：加班夜的失控边界',
  },
];

export const DEMO_PLOT_TAGS: PlotTagItem[] = [
  { id: 1, name: '久别重逢', category: '情感脉络', count: 42, hook_quote: '「三年没见，你还是没变。」', cover: DEMO_ITEMS[0].fanart },
  { id: 2, name: '高冷反差', category: '人物弧光', count: 68, hook_quote: '「门关上以后，就别再叫我课长了。」', cover: DEMO_ITEMS[2].fanart },
  { id: 3, name: '温泉夜话', category: '空间氛围', count: 31, hook_quote: '「雪下大了，今晚回不去了。」', cover: DEMO_ITEMS[1].fanart },
  { id: 4, name: '雨夜独处', category: '空间氛围', count: 55, hook_quote: '「衣服全湿透了，先别走。」', cover: DEMO_ITEMS[4].fanart },
];

export const DEMO_VISUAL_CHANNELS: VisualChannel[] = [
  { id: 1, name: '霓虹雨夜', prompt_text: '雨夜 霓虹 反光 冷暖对比', color_hint: '#D95382', is_builtin: 1, count: 146, covers: [DEMO_ITEMS[0].fanart!, DEMO_ITEMS[2].fanart!] },
  { id: 2, name: '暖光胶片', prompt_text: '35mm 暖调 温泉 木质旅馆', color_hint: '#D4913B', is_builtin: 1, count: 98, covers: [DEMO_ITEMS[1].fanart!, DEMO_ITEMS[4].fanart!] },
  { id: 3, name: '清透日光', prompt_text: '自然光 白纱 泳池 海风', color_hint: '#2BA89C', is_builtin: 1, count: 112, covers: [DEMO_ITEMS[3].fanart!, DEMO_ITEMS[5].fanart!] },
  { id: 4, name: '暮紫微醺', prompt_text: '爵士 酒吧 丝绒 暗调张力', color_hint: '#7E62E8', is_builtin: 2, count: 74, covers: [DEMO_ITEMS[4].fanart!, DEMO_ITEMS[0].fanart!] },
];

export const DEMO_STILLS: StillItem[] = DEMO_ITEMS.flatMap((it) => [
  { url: it.fanart!, metadata_id: it.id, number: it.number, title: it.title, ratio: 1.77, liked: Boolean(it.favorite), actors: it.actors },
  { url: it.poster!, metadata_id: it.id, number: it.number, title: it.title, ratio: 0.71, liked: false, actors: it.actors },
]);

export const DEMO_RADAR: RadarResponse = {
  ok: true,
  syncing: false,
  follows: [
    { actor_id: 1, actor_name: '星野葵', avatar: DEMO_ACTORS[0].image, owned_count: 34, total_count: 38, missing_count: 4, last_status: 'ok' },
    { actor_id: 2, actor_name: '朝仓纱织', avatar: DEMO_ACTORS[1].image, owned_count: 25, total_count: 29, missing_count: 4, last_status: 'ok' },
    { actor_id: 3, actor_name: '神崎怜奈', avatar: DEMO_ACTORS[2].image, owned_count: 41, total_count: 44, missing_count: 3, last_status: 'ok' },
  ],
  tab_counts: { all: 6, upcoming: 2, new: 2, missing: 4, owned: 2 },
  items: [
    { number: 'AMN-318', title: '冬日初雪前的最后一次约会', actor_id: 1, actor_name: '星野葵', release_date: '2026-12-24', owned: false, bucket: 'upcoming', cover: svgCard('AMN-318', '即将发售 · 12-24', '#331724', '#D95382', 480, 680) },
    { number: 'AMN-315', title: '深夜电台主持人的私密来信', actor_id: 3, actor_name: '神崎怜奈', release_date: '2026-12-18', owned: false, bucket: 'upcoming', cover: svgCard('AMN-315', '即将发售 · 12-18', '#141B30', '#4E7AE6', 480, 680) },
    { number: 'AMN-309', title: '京都古宅秋枫物语', actor_id: 2, actor_name: '朝仓纱织', release_date: '2026-11-28', owned: false, bucket: 'new', cover: svgCard('AMN-309', '新作缺片 · 11-28', '#2B1D10', '#D4913B', 480, 680) },
    { number: 'AMN-301', title: '雨夜电车与末班车厢里的微光告白', actor_id: 1, actor_name: '星野葵', release_date: '2026-10-18', owned: true, bucket: 'owned', metadata_id: 1001, cover: DEMO_ITEMS[0].poster },
  ],
  noise_count: 12,
  providers: [
    { provider: 'javdb', fail_count: 0, in_cooldown: false, cooldown_mins: 0, last_error: '' },
    { provider: 'dmm', fail_count: 0, in_cooldown: false, cooldown_mins: 0, last_error: '' },
  ],
};

export const DEMO_SHORTS: ShortsItem[] = DEMO_ITEMS.map((it, idx) => ({
  meta_id: it.id,
  number: it.number,
  title: it.title,
  start: 920 + idx * 310,
  dur: 12,
  score: 0.89 - idx * 0.03,
  poster: it.poster,
  thumb: it.fanart,
  actor: it.actors?.[0] || '星野葵',
  actor_img: DEMO_ACTORS[idx % DEMO_ACTORS.length].image,
  actor_id: DEMO_ACTORS[idx % DEMO_ACTORS.length].id,
  palette: it.palette,
  cues: [{ s: 920 + idx * 310, e: 926 + idx * 310, t: '「这一幕的光影和情绪张力，正好卡在转折点上。」' }],
}));

export const DEMO_FACETS: Record<string, FacetItem[]> = {
  tag: [
    { id: 1, name: '剧情向', count: 482, favorite: true, cover: DEMO_ITEMS[0].fanart },
    { id: 2, name: '高冷反差', count: 215, favorite: true, cover: DEMO_ITEMS[2].fanart },
    { id: 3, name: '温泉旅馆', count: 164, favorite: false, cover: DEMO_ITEMS[1].fanart },
    { id: 4, name: '雨夜微光', count: 93, favorite: false, cover: DEMO_ITEMS[4].fanart },
  ],
  series: [
    { id: 10, name: '午夜轨跡', count: 24, favorite: true, cover: DEMO_ITEMS[0].fanart },
    { id: 11, name: '旅馆手记', count: 18, favorite: false, cover: DEMO_ITEMS[1].fanart },
    { id: 12, name: '都市反差录', count: 31, favorite: true, cover: DEMO_ITEMS[2].fanart },
  ],
  studio: [
    { id: 20, name: 'Velvet Cinema', count: 128, favorite: true, cover: DEMO_ITEMS[0].fanart },
    { id: 21, name: 'Amber Frame', count: 96, favorite: false, cover: DEMO_ITEMS[1].fanart },
    { id: 22, name: 'Noir Studio', count: 142, favorite: true, cover: DEMO_ITEMS[2].fanart },
  ],
  director: [
    { id: 30, name: '黑泽凉介', count: 54, favorite: true, cover: DEMO_ITEMS[0].fanart },
    { id: 31, name: '青山透', count: 39, favorite: false, cover: DEMO_ITEMS[1].fanart },
  ],
};

export const DEMO_TASTE: TasteResponse = {
  preset: 'balanced',
  explore_ratio: 0.35,
  presets: [
    { key: 'taste', label: '更懂我', desc: '多一点你熟悉的口味' },
    { key: 'balanced', label: '均衡', desc: '老口味和新发现各来一些' },
    { key: 'explore', label: '多惊喜', desc: '多推你还没碰过的' },
  ],
  samples: { rated: 86, favorites: 124, watched: 318, seeds: 92 },
  actors: [
    { name: '星野葵', count: 18, ratio: 0.32 },
    { name: '神崎怜奈', count: 14, ratio: 0.25 },
    { name: '朝仓纱织', count: 11, ratio: 0.2 },
    { name: '月城美羽', count: 8, ratio: 0.14 },
  ],
  tags: [
    { name: '剧情向', count: 44, ratio: 0.31 },
    { name: '高冷反差', count: 29, ratio: 0.21 },
    { name: '雨夜微光', count: 22, ratio: 0.16 },
    { name: '暖光胶片', count: 19, ratio: 0.14 },
  ],
  series: [
    { name: '午夜轨跡', count: 12, ratio: 0.45 },
    { name: '都市反差录', count: 9, ratio: 0.34 },
  ],
  studios: [
    { name: 'Velvet Cinema', count: 26, ratio: 0.48 },
    { name: 'Noir Studio', count: 18, ratio: 0.33 },
  ],
  plot_tags: [
    { name: '久别重逢', count: 15, ratio: 0.38 },
    { name: '高冷反差', count: 13, ratio: 0.32 },
  ],
};

export const DEMO_STATS: StatsOverview = {
  favorites: 124,
  history: 318,
  finished: 204,
  library_items: 4163,
  total_hours: 412.5,
  streak_days: 9,
  active_days: 162,
  avg_rating: 4.3,
};

export function getDemoCalendar(): CalendarDay[] {
  const days: CalendarDay[] = [];
  const now = new Date();
  for (let i = 364; i >= 0; i--) {
    const d = new Date(now.getTime() - i * 86400_000);
    const seed = (d.getDate() * 17 + d.getMonth() * 31 + i * 7) % 11;
    const count = seed > 6 ? seed - 6 : 0;
    days.push({ date: d.toISOString().slice(0, 10), count, seconds: count * 2800 });
  }
  return days;
}

export const DEMO_COLLECTIONS: CollectionItem[] = [
  { id: 1, name: '深夜必看剧情佳作', count: 24, covers: [DEMO_ITEMS[0].poster!, DEMO_ITEMS[1].poster!] },
  { id: 2, name: '绝美电影感构图', count: 18, covers: [DEMO_ITEMS[2].poster!, DEMO_ITEMS[4].poster!] },
  { id: 3, name: '反复回味 Top 20', count: 20, covers: [DEMO_ITEMS[3].poster!, DEMO_ITEMS[5].poster!] },
];

export const DEMO_AI_CONFIG: AiConfigData = {
  llm_base_url: 'https://api.deepseek.com/v1',
  llm_api_key_set: true,
  llm_api_key_hint: 'sk-****8f2a',
  llm_model: 'deepseek-chat',
  llm_price_in: 1.0,
  llm_price_out: 2.0,
  daily_max_films: 30,
  daily_max_tokens: 500000,
  warm_mode: 'idle',
  backfill_offpeak_only: true,
  paused: false,
  pause_reason: '',
  llm_configured: true,
  profiles: [
    { id: 1, name: 'DeepSeek V4 (默认)', base_url: 'https://api.deepseek.com/v1', api_key_set: true, api_key_hint: 'sk-****8f2a', model: 'deepseek-chat' },
    { id: 2, name: '本地局域网 LiteLLM', base_url: 'http://192.168.1.50:8000/v1', api_key_set: true, api_key_hint: 'sk-****local', model: 'sakura-14b' },
  ],
};

export const DEMO_LLM_USAGE: LlmUsageResp = {
  ok: true,
  currency: 'CNY',
  today: { films: 6, calls: 14, tokens: 48200, cost: 0.14 },
  month30: { films: 182, calls: 410, tokens: 1_640_000, cost: 4.82 },
  all_time: { films: 420, calls: 980, tokens: 3_820_000, cost: 11.36 },
  limits: { daily_max_films: 30, daily_max_tokens: 500000 },
  paused: false,
  analyzed_total: 420,
  backfill: { status: 'idle', total: 600, done: 420, skipped: 48, failed: 3, running: false },
  recent: [
    { id: 1, number: 'AMN-301', model: 'deepseek-chat', tok_in: 5400, tok_out: 1800, cost: 0.018, status: 'ok', feature_label: '剧情章节拆解', created_at: '2026-12-09 10:12' },
    { id: 2, number: 'AMN-302', model: 'deepseek-chat', tok_in: 6200, tok_out: 2400, cost: 0.024, status: 'ok', feature_label: '视觉小说生成', created_at: '2026-12-09 09:44' },
  ],
};

export const DEMO_STORAGE: StorageReport = {
  ok: true,
  total_mb: 3420,
  free_gb: 642.5,
  blocks: [
    { key: 'play', label: '播放缓存', desc: '网盘片流式分块缓存', used_mb: 1840, limit_mb: 4096, cleanable: true, status: 'ok' },
    { key: 'img', label: '图片缓存', desc: '封面与剧照代理 LRU 缓存', used_mb: 412, limit_mb: 512, cleanable: true, status: 'near' },
    { key: 'vision_model', label: 'SigLIP 2 视觉模型', desc: '本地语义向量推理权重', used_mb: 720, limit_mb: null, cleanable: true, status: 'ok' },
    { key: 'vision_out', label: '语义视觉产出', desc: '剧照向量与主题聚类索引', used_mb: 368, limit_mb: 1024, cleanable: true, status: 'ok' },
    { key: 'frames', label: '截帧与预览图', desc: '雪碧图与高亮截帧', used_mb: 64, limit_mb: 256, cleanable: true, status: 'ok' },
    { key: 'db', label: '用户数据库', desc: 'user.db 观影资产核心库', used_mb: 16, limit_mb: null, cleanable: false, status: 'ok' },
  ],
};

export function getDemoHighlights(id: number): HighlightsPayload {
  const item = DEMO_ITEMS.find((i) => i.id === id) ?? DEMO_ITEMS[0];
  return {
    ok: true,
    id,
    file_id: id * 10 + 1,
    file_key: `f${id * 10 + 1}`,
    duration: item.duration || 7200,
    items: [12, 28, 44, 61, 78, 91].map((m, idx) => ({
      t: m * 60,
      ms: m * 60_000,
      url: svgCard(`${item.number} · ${m}:00`, `高光节点 #${idx + 1}`, item.palette?.dominant || '#D95382', item.palette?.secondary || '#4E7AE6', 640, 360),
      picked: idx === 1 || idx === 4,
      metadata_id: id,
      number: item.number,
      title: item.title,
    })),
  };
}

export function getDemoSmartSearch(q: string): SmartSearchResponse {
  const kw = q.trim().toLowerCase();
  const movies = kw
    ? DEMO_ITEMS.filter(
        (m) =>
          m.number.toLowerCase().includes(kw) ||
          m.title.toLowerCase().includes(kw) ||
          (m.tags || []).some((t) => t.toLowerCase().includes(kw)) ||
          (m.actors || []).some((a) => a.toLowerCase().includes(kw)),
      )
    : DEMO_ITEMS;
  const matched = movies.length > 0 ? movies : DEMO_ITEMS.slice(0, 3);
  return {
    ok: true,
    q,
    chips: kw
      ? [
          { id: 'c1', kind: 'semantic', label: q },
          { id: 'c2', kind: 'mark', label: '中字优先' },
        ]
      : [],
    movies: matched,
    stills: DEMO_STILLS.filter((s) => matched.some((m) => m.id === s.metadata_id)),
    scenes: matched.map((m) => ({
      metadata_id: m.id,
      number: m.number,
      title: m.title,
      poster: m.poster,
      thumb: m.fanart,
      chapter_title: '第二幕 · 暖灯下的试探与留白',
      start_ms: 920_000,
      quote_text: '「没想到过了这么久，你还是习惯坐最后一节车厢。」',
    })),
    followups: ['雨夜剧情向高分', '温泉暖光中字', '高冷反差办公室'],
  };
}
