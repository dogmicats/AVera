import { LibraryStats, MediaItem } from '../Types';
import {
  BatchCtx, Cand, GROUPS, Rare, ReasonPack, SeenEntry, WEEKDAYS, Ymd
} from './ReasonTypes';
import {
  dayNumber, daysFrom, decadeOf, festivalOf, firstCommon, firstCommonKey,
  hash32, kvMap, makeRng, mapInc, mapMax, pad2, parseYmd, phaseOf, pickText, ymdStr,
  prefixOf, rarestSafe, ratingOf, seasonOf, seenCountOf, shortTitle,
  sumFrom, tagSafe, topShared
} from './ReasonUtils';

export function makeCtx(items: MediaItem[], recent: MediaItem[], today: Date, seen: SeenEntry[],
  streak: number, stats: LibraryStats | undefined): BatchCtx {
  const scores: number[] = [];
  const runtimes: number[] = [];
  const years: number[] = [];
  const tags: Map<string, number> = new Map<string, number>();
  const actors: Map<string, number> = new Map<string, number>();
  const series: Map<string, number> = new Map<string, number>();
  const studios: Map<string, number> = new Map<string, number>();
  const prefixes: Map<string, number> = new Map<string, number>();
  const seenMap: Map<number, string> = new Map<number, string>();
  for (let i = 0; i < seen.length; i++) {
    seenMap.set(seen[i].id, seen[i].day);
  }

  let maxScore: number = 0;
  let minScore: number = 999;
  let sumScore: number = 0;
  let scoreN: number = 0;
  let maxRuntime: number = 0;
  let minRuntime: number = 99999;
  let maxYear: number = 0;
  let minYear: number = 9999;
  let unseen: number = 0;
  let rated: number = 0;
  let maxTags: number = 0;
  let maxActors: number = 0;
  let noMarks: number = 0;

  for (let i = 0; i < items.length; i++) {
    const it: MediaItem = items[i];
    scores.push(it.score);
    runtimes.push(it.runtime);
    if (it.score > 0) {
      sumScore += it.score;
      scoreN++;
      if (it.score > maxScore) {
        maxScore = it.score;
      }
      if (it.score < minScore) {
        minScore = it.score;
      }
    }
    if (it.runtime > 0) {
      if (it.runtime > maxRuntime) {
        maxRuntime = it.runtime;
      }
      if (it.runtime < minRuntime) {
        minRuntime = it.runtime;
      }
    }
    const rel: Ymd | undefined = parseYmd(it.release);
    const y: number = rel === undefined ? 0 : rel.y;
    years.push(y);
    if (y > 0) {
      if (y > maxYear) {
        maxYear = y;
      }
      if (y < minYear) {
        minYear = y;
      }
    }
    if (seenCountOf(it) === 0) {
      unseen++;
    }
    if (ratingOf(it) > 0) {
      rated++;
    }
    const tg: string[] = it.tags === undefined ? [] : it.tags;
    const ac: string[] = it.actors === undefined ? [] : it.actors;
    if (tg.length > maxTags) {
      maxTags = tg.length;
    }
    if (ac.length > maxActors) {
      maxActors = ac.length;
    }
    if (it.marks === undefined || it.marks.length === 0) {
      noMarks++;
    }
    for (let j = 0; j < tg.length; j++) {
      mapInc(tags, tg[j]);
    }
    for (let j = 0; j < ac.length; j++) {
      mapInc(actors, ac[j]);
    }
    mapInc(series, it.series);
    mapInc(studios, it.studio);
    mapInc(prefixes, prefixOf(it.number));
  }
  if (minScore === 999) {
    minScore = 0;
  }
  if (minRuntime === 99999) {
    minRuntime = 0;
  }
  if (minYear === 9999) {
    minYear = 0;
  }

  const recentSeries: Map<string, string> = new Map<string, string>();
  const recentActors: Map<string, string> = new Map<string, string>();
  const recentTags: Map<string, string> = new Map<string, string>();
  const recentStudios: Map<string, string> = new Map<string, string>();
  const recentYears: Map<string, string> = new Map<string, string>();
  let recentTopScore: number = 0;
  for (let i = 0; i < recent.length; i++) {
    const r: MediaItem = recent[i];
    const t: string = shortTitle(r.title.length > 0 ? r.title : r.number);
    if (r.series.length > 0) {
      recentSeries.set(r.series, t);
    }
    if (r.studio.length > 0) {
      recentStudios.set(r.studio, t);
    }
    if (r.release.length >= 4) {
      recentYears.set(r.release.substring(0, 4), t);
    }
    if (r.score > recentTopScore) {
      recentTopScore = r.score;
    }
    const ra: string[] = r.actors === undefined ? [] : r.actors;
    const rt: string[] = r.tags === undefined ? [] : r.tags;
    for (let j = 0; j < ra.length; j++) {
      if (!recentActors.has(ra[j])) {
        recentActors.set(ra[j], t);
      }
    }
    for (let j = 0; j < rt.length; j++) {
      if (!recentTags.has(rt[j])) {
        recentTags.set(rt[j], t);
      }
    }
  }

  const m: number = today.getMonth() + 1;
  const d: number = today.getDate();
  const doy: number = dayNumber(today.getFullYear(), m, d) -
    dayNumber(today.getFullYear(), 1, 1) + 1;
  const daysLeft: number = dayNumber(today.getFullYear() + 1, 1, 1) -
    dayNumber(today.getFullYear(), m, d);

  const lt: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.tags);
  const la: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.actors);
  const ls: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.series);
  const lst: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.studios);
  const lp: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.prefixes);
  const ly: Map<string, number> = stats === undefined ? new Map<string, number>() : kvMap(stats.years);
  const sb: number[] = stats === undefined ? [] : stats.score_bins;
  const rb: number[] = stats === undefined ? [] : stats.runtime_bins;

  return {
    n: items.length, scores: scores, runtimes: runtimes, years: years,
    maxScore: maxScore, minScore: minScore, avgScore: scoreN > 0 ? sumScore / scoreN : 0,
    maxRuntime: maxRuntime, minRuntime: minRuntime, maxYear: maxYear, minYear: minYear,
    unseen: unseen, rated: rated, maxTags: maxTags, maxActors: maxActors, noMarks: noMarks,
    tags: tags, actors: actors, series: series, studios: studios, prefixes: prefixes,
    recent: recent, recentSeries: recentSeries, recentActors: recentActors,
    recentTags: recentTags, recentStudios: recentStudios, recentYears: recentYears,
    recentTopScore: recentTopScore,
    today: today, seed: ymdStr(today), seen: seenMap, streak: streak,
    festival: festivalOf(m, d), season: seasonOf(m), weekday: WEEKDAYS[today.getDay()],
    phase: phaseOf(today.getHours()), dayOfYear: doy, daysLeft: daysLeft,
    stats: stats,
    libTotal: stats === undefined ? 0 : stats.total,
    libScored: stats === undefined ? 0 : stats.scored,
    libAvg: stats === undefined ? 0 : stats.avg_score,
    libMax: stats === undefined ? 0 : stats.max_score,
    libWatched: stats === undefined ? 0 : stats.watched,
    libFav: stats === undefined ? 0 : stats.favorites,
    libTagKinds: stats === undefined ? 0 : stats.tag_kinds,
    libActorKinds: stats === undefined ? 0 : stats.actor_kinds,
    libPrefixKinds: stats === undefined ? 0 : stats.prefix_kinds,
    libMinYear: stats === undefined ? 0 : stats.min_year,
    libMaxYear: stats === undefined ? 0 : stats.max_year,
    libScoreBins: sb, libRuntimeBins: rb,
    libTags: lt, libActors: la, libSeries: ls, libStudios: lst, libPrefixes: lp, libYears: ly
  };
}

/** 一条事实的入口：group 用于配额，fact 用于事实去重，a/b/c 是同义说法。 */
export function add(out: Cand[], group: string, fact: string, a: string, b: string = '', c: string = ''): void {
  if (a.length > 0) {
    out.push({ group: group, fact: fact, key: `${fact}#0`, text: a });
  }
  if (b.length > 0) {
    out.push({ group: group, fact: fact, key: `${fact}#1`, text: b });
  }
  if (c.length > 0) {
    out.push({ group: group, fact: fact, key: `${fact}#2`, text: c });
  }
}

/**
 * 给一部片收集所有成立的事实。
 * 写在这里的每一条都必须能被 item / ctx 里的某个数字或字段证实，不许凭空编。
 */
export function collect(item: MediaItem, index: number, c: BatchCtx): Cand[] {
  const out: Cand[] = [];
  const rel: Ymd | undefined = parseYmd(item.release);
  const upd: Ymd | undefined = parseYmd(item.updated_at);
  const ty: number = c.today.getFullYear();
  const tm: number = c.today.getMonth() + 1;
  const td: number = c.today.getDate();
  const r: number = ratingOf(item);
  const pct: number = seenCountOf(item);
  const rt: number = item.runtime;
  const tags: string[] = item.tags === undefined ? [] : item.tags;
  const acts: string[] = item.actors === undefined ? [] : item.actors;
  const marks: string[] = item.marks === undefined ? [] : item.marks;
  const sc: number = item.score;

  // ── history：历史上的今天、入库、季节、节日、时段、本地记忆 ───────────────
  if (rel !== undefined) {
    const age: number = ty - rel.y;
    if (rel.m === tm && rel.d === td && age > 0) {
      add(out, 'history', 'same-day',
        `${age} 年前的今天，它发行`,
        `发行日正好是今天，${age} 年前`,
        `${rel.y}-${pad2(rel.m)}-${pad2(rel.d)} 发行，和今天同一天`);
    }
    if (rel.m === tm && rel.d !== td && age > 0) {
      add(out, 'history', 'same-month',
        `${rel.y} 年 ${rel.m} 月上架的，也是这个月`,
        `和这个月同月，${age} 年前`);
    }
    if (age >= 10 && age % 10 === 0) {
      add(out, 'history', 'anniversary', `发行满 ${age} 周年`, `整整 ${age} 年了`);
    }
    if (age > 15) {
      add(out, 'history', 'old',
        `${rel.y} 年的片子，比你以为的还老`,
        `${age} 年前的东西，今天翻出来了`);
    } else if (age >= 0 && age <= 2) {
      add(out, 'history', 'new', `才 ${Math.max(1, age)} 年前的东西`, `${rel.y} 年，算新的`);
    }
    if (age > 0) {
      const season: string = seasonOf(rel.m);
      add(out, 'history', 'rel-season', `${age} 年前${season}天发行的`);
    }
    add(out, 'history', 'decade', `${decadeOf(rel.y)}的片子`, `来自 ${rel.y} 年`);
    // 发行纪念日前后 5 天（不跨年）
    if (rel.m === tm) {
      const diff: number = rel.d - td;
      if (diff > 0 && diff <= 5) {
        add(out, 'history', 'soon-anniv', `再过 ${diff} 天就是它的发行纪念日`);
      } else if (diff < 0 && diff >= -5) {
        add(out, 'history', 'past-anniv', `${-diff} 天前刚过发行纪念日`);
      }
    }
  }
  if (upd !== undefined) {
    const days: number = daysFrom(upd, c.today);
    if (days >= 0) {
      if (upd.m === tm && upd.d === td && days >= 365) {
        add(out, 'history', 'in-same-day', `${Math.floor(days / 365)} 年前的今天进的库`);
      }
      if (days > 30) {
        add(out, 'history', 'in-days',
          `在你库里躺了 ${days} 天`,
          `进库 ${days} 天，一直没等到你`,
          `${days} 天前收进来的`);
      } else if (days >= 1) {
        add(out, 'history', 'in-recent', `刚进库 ${days} 天，还热乎`, `本周新来的，进库 ${days} 天`);
      } else {
        add(out, 'history', 'in-today', '今天刚进库');
      }
      if (days >= 365) {
        add(out, 'history', 'in-years', `进库 ${Math.floor(days / 365)} 年多，第一次被翻到`);
      }
      const wd: number = new Date(upd.y, upd.m - 1, upd.d).getDay();
      add(out, 'history', 'in-weekday', `某个${WEEKDAYS[wd]}收进来的`);
    }
  }
  if (c.festival.length > 0) {
    add(out, 'history', 'festival',
      `${c.festival}，翻到一部${rel === undefined ? '' : ` ${rel.y} 年的`}`,
      `${c.festival}夜，来点 ${rt > 0 ? `${rt} 分钟的` : '短的'}`,
      `${c.festival}，今天这批有点应景`);
  }
  add(out, 'history', 'phase', `${c.phase}翻到它`, `${c.phase}的第 ${index + 1} 张`);
  add(out, 'history', 'weekday', `${c.weekday}的推荐位`, `一个${c.weekday}，翻到它`);
  add(out, 'history', 'season-now', `${c.season}天里翻出来的`, `外头是${c.season}天了`);
  add(out, 'history', 'doy', `今年第 ${c.dayOfYear} 天`, `今年还剩 ${c.daysLeft} 天`);
  if (c.streak >= 2) {
    add(out, 'history', 'streak', `连着第 ${c.streak} 天翻牌`, `第 ${c.streak} 天了，还在翻`);
  }
  const last: string | undefined = c.seen.get(item.id);
  if (last !== undefined && last !== c.seed) {
    const a: number = dayNumber(Number(last.substring(0, 4)), Number(last.substring(5, 7)),
      Number(last.substring(8, 10)));
    const b: number = dayNumber(ty, tm, td);
    const gap: number = b - a;
    if (gap > 0 && gap < 120) {
      add(out, 'history', 'last-seen',
        `上次翻到它是 ${gap} 天前`,
        `隔了 ${gap} 天又见面`,
        `${gap} 天前也在推荐位上见过`);
    }
  }

  // ── rank：只写「这部片自己」的属性 ──────────────────────────────────
  // 2026-11-16 用户：原来那套「这批 12 部里评分第 3 / 这批里最长」不像推荐语，
  // 像在解释算法怎么挑的，全部去掉，不做任何跨批比较。
  if (sc > 0) {
    add(out, 'rank', 'score', `${sc.toFixed(1)} 分`);
  }
  if (rt > 0) {
    add(out, 'rank', 'runtime', `${rt} 分钟`);
  }
  // 番号前缀（原来在 batch 段里算的，那段删掉后要在这里补回来，后面 meta 还在用）
  const dashAt: number = item.number.indexOf('-');
  const pre: string = dashAt > 0 ? item.number.substring(0, dashAt) : '';

  // ── behavior：我和这部片已经发生过的事 ──────────────────────────────────
  if (pct === 0) {
    add(out, 'behavior', 'never', '一次都没点开过', '至今没看过', '你还没碰过它');
  } else if (pct < 90) {
    const mins: number = Math.round(item.position / 60);
    const left: number = Math.max(1, Math.round((item.duration - item.position) / 60));
    add(out, 'behavior', 'halfway',
      `上次停在 ${mins} 分钟，还剩 ${left} 分钟`,
      `看了 ${pct}%，没看完`,
      `进度条卡在 ${pct}%`);
  } else {
    const left: number = Math.max(0, Math.round((item.duration - item.position) / 60));
    add(out, 'behavior', 'almost',
      left > 0 ? `就差最后 ${left} 分钟` : '差一点点就看完',
      `已经看到 ${pct}%`,
      '你看完了，今天又翻到');
  }
  if (r > 0) {
    if (r >= 5) {
      add(out, 'behavior', 'rate5', '你给过满分', '标过 ★5', '你自己打的五星');
    } else if (r <= 2) {
      add(out, 'behavior', 'rate-low', `你只给了 ${r} 星，今天又翻到`);
    } else {
      add(out, 'behavior', 'rate-mid', `你给过 ★${r}`);
    }
    if (sc > 0) {
      add(out, 'behavior', 'rate-vs-score', `你给 ★${r}，外面评 ${sc.toFixed(1)} 分`);
    }
  }
  let sLink: string = '';
  if (item.series.length > 0) {
    const v: string | undefined = c.recentSeries.get(item.series);
    sLink = v === undefined ? '' : v;
  }
  if (sLink.length > 0) {
    add(out, 'behavior', 'link-series', `和正在看的《${sLink}》同一个系列`);
  }
  const aLink: string = firstCommon(acts, c.recentActors);
  if (aLink.length > 0) {
    add(out, 'behavior', 'link-actor', `和正在看的《${aLink}》有同一位演员`);
  }
  const tLink: string = firstCommon(tags, c.recentTags);
  const tKey: string = firstCommonKey(tags, c.recentTags);
  if (tLink.length > 0) {
    add(out, 'behavior', 'link-tag',
      `和正在看的《${tLink}》都带「${tKey}」`,
      `和《${tLink}》撞了同一个标签「${tKey}」`);
  }
  let stLink: string = '';
  if (item.studio.length > 0) {
    const v: string | undefined = c.recentStudios.get(item.studio);
    stLink = v === undefined ? '' : v;
  }
  if (stLink.length > 0) {
    add(out, 'behavior', 'link-studio', `和正在看的《${stLink}》同一个厂牌`);
  }
  let yLink: string = '';
  if (rel !== undefined) {
    const v: string | undefined = c.recentYears.get(`${rel.y}`);
    yLink = v === undefined ? '' : v;
  }
  if (yLink.length > 0) {
    add(out, 'behavior', 'link-year', `和正在看的《${yLink}》同年`);
  }
  if (c.recentTopScore > 0 && sc > c.recentTopScore) {
    add(out, 'behavior', 'vs-continue', `比正在看的那部还高 ${(sc - c.recentTopScore).toFixed(1)} 分`);
  }

  // ── meta：纯元数据 ─────────────────────────────────────────────────────
  if (rt > 0) {
    if (rt < 60) {
      add(out, 'meta', 'short', `${rt} 分钟，一杯咖啡的事`, `${rt} 分钟，不用专门留一晚`);
    } else if (rt > 150) {
      add(out, 'meta', 'long', `${rt} 分钟，得留一整晚`, `${rt} 分钟，不是随手能看完的`);
    } else {
      add(out, 'meta', 'mid', `${rt} 分钟，刚好一部的时间`);
    }
  }
  if (sc >= 8.5) {
    add(out, 'meta', 'high-score', `${sc.toFixed(1)} 分，不常见`);
  } else if (sc === 0) {
    add(out, 'meta', 'no-score', '这部还没人打分', '评分栏空着');
  }
  if (tags.length >= 3) {
    add(out, 'meta', 'tag-count', `身上挂了 ${tags.length} 个标签`);
  }
  if (acts.length >= 3) {
    add(out, 'meta', 'actor-count', `${acts.length} 位演员同台`);
  }
  if (item.series.length > 0) {
    add(out, 'meta', 'series', `属于「${item.series}」系列`);
  }
  if (item.studio.length > 0) {
    add(out, 'meta', 'studio', `出自 ${item.studio}`);
  }
  if (pre.length > 0) {
    add(out, 'meta', 'prefix', `番号前缀 ${pre}`);
  }
  if (item.fanart_ratio !== undefined && item.fanart_ratio >= 2.0) {
    add(out, 'meta', 'wide', '这张横图特别宽', `横图比例 ${item.fanart_ratio.toFixed(2)}，比一般宽`);
  }
  if (item.plot.length > item.title.length * 3 && item.title.length > 0) {
    add(out, 'meta', 'plot', '简介写得比片名长得多');
  }
  if (item.title.length > 24) {
    add(out, 'meta', 'long-title', '片名比番号长得多');
  }
  if (item.content_type.length > 0) {
    add(out, 'meta', 'ctype', `类型标的是 ${item.content_type}`);
  }
  if (marks.length === 0) {
    add(out, 'meta', 'no-marks', '卡上一个标记都没有');
  }

  // ── library：全库级事实 ────────────────────────────────────────────────
  // 老服务端没有 library_stats、或统计失败（total=0）时整段跳过，
  // 绝不拿这批 12 张卡去假装成全库数字。
  if (c.stats !== undefined && c.libTotal > 0) {
    const T: number = c.libTotal;

    // 评分百分位：服务端 score_bins 是 0.5 分一档，下标 = round(score*2)
    if (sc > 0 && c.libScored > 0) {
      const bi: number = Math.max(0, Math.min(20, Math.round(sc * 2)));
      const higher: number = sumFrom(c.libScoreBins, bi + 1);
      const pctTop: number = Math.max(1, Math.round((higher * 100) / c.libScored));
      add(out, 'library', 'lib-top-pct',
        `全库 ${c.libScored} 部有评分，它排前 ${pctTop}%`,
        `评分进了全库前 ${pctTop}%`,
        `全库前 ${pctTop}% 的位置`);
      add(out, 'library', 'lib-higher',
        `全库只有 ${higher} 部比它分高`,
        `比它分高的，全库 ${higher} 部`);
      if (c.libAvg > 0 && sc > c.libAvg) {
        add(out, 'library', 'lib-above-avg',
          `全库平均 ${c.libAvg.toFixed(2)} 分，它 ${sc.toFixed(1)}`,
          `比全库平均高 ${(sc - c.libAvg).toFixed(1)} 分`);
      }
      if (c.libMax > 0 && sc >= c.libMax - 0.01) {
        add(out, 'library', 'lib-max-score', `全库最高分 ${sc.toFixed(1)}，就是它`);
      }
      const elite: number = sumFrom(c.libScoreBins, 9);
      if (elite > 0 && sc >= 4.5) {
        add(out, 'library', 'lib-elite', `全库 4.5 分以上只有 ${elite} 部，它算一部`);
      }
    } else if (sc === 0 && c.libScored > 0) {
      add(out, 'library', 'lib-unscored', `全库 ${T - c.libScored} 部没评分，它是其中之一`);
    }

    // 稀有标签：先过滤露骨词，只挑能大方念出来的
    const rareTag: Rare = rarestSafe(c.libTags);
    if (rareTag.k.length > 0) {
      add(out, 'library', 'lib-rare-tag',
        `「${rareTag.k}」这个标签，全库只有 ${rareTag.n} 部`,
        `全库 ${rareTag.n} 部带「${rareTag.k}」`,
        `「${rareTag.k}」是冷门标签，全库 ${rareTag.n} 部`);
      const share: number = Math.max(1, Math.round((rareTag.n * 100) / T));
      add(out, 'library', 'lib-tag-share', `这个标签只占全库 ${share}%`);
    }
    if (c.libTagKinds > 0) {
      add(out, 'library', 'lib-tag-kinds',
        `全库一共 ${c.libTagKinds} 个标签`, `${c.libTagKinds} 个标签里，它挂了几个`);
    }

    if (acts.length > 0) {
      const an: number | undefined = c.libActors.get(acts[0]);
      if (an !== undefined && an > 0) {
        add(out, 'library', 'lib-actor',
          `${acts[0]}在你库里出现 ${an} 次`,
          `这位演员全库 ${an} 部`,
          `全库有 ${an} 部是${acts[0]}的`);
        if (an <= 5) {
          add(out, 'library', 'lib-rare-actor', `${acts[0]}全库只有 ${an} 部，稀客`);
        }
      }
    }
    if (c.libActorKinds > 0) {
      add(out, 'library', 'lib-actor-kinds', `全库 ${c.libActorKinds} 位演员`);
    }
    if (item.series.length > 0) {
      const sn: number | undefined = c.libSeries.get(item.series);
      if (sn !== undefined && sn > 0) {
        add(out, 'library', 'lib-series',
          `「${item.series}」系列全库 ${sn} 部`,
          `这个系列你收了 ${sn} 部`);
        if (sn <= 5) {
          add(out, 'library', 'lib-rare-series', `「${item.series}」全库只有 ${sn} 部`);
        }
      }
    }
    if (item.studio.length > 0) {
      const stn: number | undefined = c.libStudios.get(item.studio);
      if (stn !== undefined && stn > 0) {
        add(out, 'library', 'lib-studio', `${item.studio}的片子，全库 ${stn} 部`);
      }
    }
    if (pre.length > 0) {
      const pn: number | undefined = c.libPrefixes.get(pre);
      if (pn !== undefined && pn > 0) {
        add(out, 'library', 'lib-prefix',
          `${pre} 开头的番号，全库 ${pn} 部`,
          `全库 ${pn} 部都是 ${pre} 开头`);
      }
    }
    if (c.libPrefixKinds > 0) {
      add(out, 'library', 'lib-prefix-kinds', `全库 ${c.libPrefixKinds} 种番号前缀`);
    }
    if (rel !== undefined) {
      const yn: number | undefined = c.libYears.get(`${rel.y}`);
      if (yn !== undefined && yn > 0) {
        add(out, 'library', 'lib-year', `${rel.y} 年的片子，全库只有 ${yn} 部`);
      }
      if (c.libMinYear > 0 && rel.y === c.libMinYear) {
        add(out, 'library', 'lib-oldest', `全库最老的一批，${rel.y} 年`);
      }
      if (c.libMaxYear > 0 && rel.y === c.libMaxYear) {
        add(out, 'library', 'lib-newest', `全库最新的一批，${rel.y} 年`);
      }
    }
    if (c.libMinYear > 0 && c.libMaxYear > c.libMinYear) {
      add(out, 'library', 'lib-year-span',
        `全库从 ${c.libMinYear} 到 ${c.libMaxYear}，横跨 ${c.libMaxYear - c.libMinYear} 年`);
    }
    if (c.libWatched > 0) {
      add(out, 'library', 'lib-watched',
        `全库 ${T} 部，你看过 ${c.libWatched} 部`,
        `全库 ${T} 部，你才碰过 ${c.libWatched} 部`);
    }
    if (c.libFav > 0) {
      add(out, 'library', 'lib-fav', `全库收藏了 ${c.libFav} 部`);
    }
    add(out, 'library', 'lib-share',
      `全库 ${T} 部，今天只翻出 ${c.n} 张`,
      `从 ${T} 部里挑了 ${c.n} 张`);
    if (rt > 0) {
      const rb: number = Math.max(0, Math.min(11, Math.floor(rt / 30)));
      const longer: number = sumFrom(c.libRuntimeBins, rb + 1);
      add(out, 'library', 'lib-longer',
        `全库比它长的只有 ${longer} 部`,
        `比 ${rt} 分钟还长的，全库 ${longer} 部`);
    }
  }

  // ── whim：天马行空 / 气氛组 ────────────────────────────────────────────
  // 这一族明说自己不是事实：玄学、拟人、气氛、自嘲，靠语气成立。
  // 分寸：点到为止，含蓄撩拨，不复述露骨标签、不描写具体行为、不拿人开低俗玩笑。
  const waited: number = upd !== undefined ? daysFrom(upd, c.today) : -1;
  const waitTxt: string = waited > 30 ? `${waited} 天` : '一阵子';
  const lenTxt: string = rt > 0 ? `${rt} 分钟` : '一部片';

  add(out, 'whim', 'whim-almanac',
    '今日宜独自观影，忌开新坑',
    `黄历说：今晚宜 ${lenTxt}，忌快进`,
    '今日宜翻旧片，宜把手机调静音');
  add(out, 'whim', 'whim-fortune',
    '本周运势：宜重看，忌贪多',
    `${c.weekday}运势：宜点开，忌犹豫`,
    '今日宜慢，忌倍速');
  add(out, 'whim', 'whim-persona',
    waited > 30 ? `它在库里等了 ${waitTxt}，今天终于排到号` : '躺了这么久，今天终于轮到它',
    '它大概是今晚最想被点开的一部',
    '别告诉别的片，今天我偏心它');
  add(out, 'whim', 'whim-wait',
    waited > 30 ? `进库 ${waitTxt}，今天第一次被翻到` : '被翻出来也算有个交代',
    '它没催过你，是今天自己排上来的');
  add(out, 'whim', 'whim-tease-light',
    '适合把灯调暗一点再看',
    '建议戴耳机，别问为什么',
    '别在通勤路上点开');
  add(out, 'whim', 'whim-tease-night',
    '今晚别安排别的了',
    `${c.phase}了，留 ${lenTxt} 给它`,
    '看完可能睡不着，慎点');
  add(out, 'whim', 'whim-tease-alone',
    '一个人看比较合适',
    '建议先把手边的事放下',
    '有些片子适合白天，这部不太适合');
  add(out, 'whim', 'whim-heart',
    '心率可能会有点不稳定',
    '别怪我，是它先动的手',
    '气氛组今晚值班');
  add(out, 'whim', 'whim-cosmic',
    '宇宙射线翻转了一个比特，于是它出现了',
    '平行宇宙里，你昨天已经看完了',
    '随机数生成器今天很坚持');
  add(out, 'whim', 'whim-lottery',
    '抽签器说：就是它，别挑了',
    '如果推荐位有情绪，今天它有点上头',
    `第 ${index + 1} 张，手气替你做了决定`);
  add(out, 'whim', 'whim-dare',
    '敢不敢今晚就点开',
    '看完再来评价我眼光',
    '赌五毛你会看到最后');
  add(out, 'whim', 'whim-snark',
    '封面最安静的一部，未必最安分',
    '它不需要理由，它需要你点开',
    '看着就不是很起眼');
  add(out, 'whim', 'whim-honest',
    '算法？没有算法，就是手气',
    '翻到它是运气，不是品味',
    '说不出理由，但就是想点它');
  add(out, 'whim', 'whim-poem',
    `${c.season}天的夜，适合 ${lenTxt} 的它`,
    `${c.weekday}晚上，留 ${lenTxt} 给自己`,
    c.festival.length > 0 ? `${c.festival}，翻到它算应景` : `外头${c.season}天了，屋里正好看片`);

  // ── mood：承认它是随机的，低频出现 ──────────────────────────────────────
  add(out, 'mood', `order-${index}`, `今天第 ${index + 1} 张，翻牌翻到它`, `抽签顺序把它排在第 ${index + 1}`);
  add(out, 'mood', 'shrug', '连翻牌的也没想到会是它', '它自己也不知道为什么在这');
  add(out, 'mood', 'honest', '纯粹是今天手气', '不加理由也行，但既然问了……');
  return out;
}

/** 今天各族的权重：由日期种子决定，让每天气质不同。 */
export function groupWeights(seed: string): Map<string, number> {
  const r: () => number = makeRng(hash32(`w|${seed}`));
  const m: Map<string, number> = new Map<string, number>();
  for (let i = 0; i < GROUPS.length; i++) {
    let base: number = 0.75 + r() * 0.9;
    if (GROUPS[i] === 'mood') {
      // 自嘲句刻意压低：偶尔出现才有意思
      base = 0.28;
    } else if (GROUPS[i] === 'library') {
      // 全库级事实是这次的主角，每天得有几条
      base = 1.1 + r() * 0.7;
    } else if (GROUPS[i] === 'whim') {
      // 气氛组要有存在感，但不压过事实族
      base = 0.85 + r() * 0.6;
    }
    m.set(GROUPS[i], base);
  }
  return m;
}

export function chooseFor(items: MediaItem[], c: BatchCtx): string[] {
  const rDay: () => number = makeRng(hash32(`d|${c.seed}`));
  const weights: Map<string, number> = groupWeights(c.seed);
  const baseQuota: number = Math.max(2, Math.ceil(items.length / GROUPS.length) + 1);
  const used: Map<string, number> = new Map<string, number>();
  const usedKeys: Map<string, boolean> = new Map<string, boolean>();
  const usedFacts: Map<string, boolean> = new Map<string, boolean>();
  const out: string[] = [];
  const extras: string[] = [];
  for (let g = 0; g < GROUPS.length; g++) {
    used.set(GROUPS[g], 0);
  }

  for (let i = 0; i < items.length; i++) {
    const it: MediaItem = items[i];
    const r: () => number = makeRng(hash32(`${c.seed}|${it.id}|${i}`));
    const cands: Cand[] = collect(it, i, c);
    // 先按 group 归拢，过滤掉配额满 / 句式用过的
    const byGroup: Map<string, Cand[]> = new Map<string, Cand[]>();
    for (let g = 0; g < GROUPS.length; g++) {
      byGroup.set(GROUPS[g], []);
    }
    for (let j = 0; j < cands.length; j++) {
      const cd: Cand = cands[j];
      if (usedKeys.has(cd.key) || usedFacts.has(cd.fact)) {
        continue;
      }
      const n: number | undefined = used.get(cd.group);
      const q: number = (cd.group === 'library' || cd.group === 'whim') ? baseQuota + 1 : baseQuota;
      if (n !== undefined && n >= q) {
        continue;
      }
      const bucket: Cand[] | undefined = byGroup.get(cd.group);
      if (bucket !== undefined) {
        bucket.push(cd);
      }
    }
    // 轮盘赌：权重 × 用得越少越容易中
    const pool: string[] = [];
    const score: number[] = [];
    let total: number = 0;
    for (let g = 0; g < GROUPS.length; g++) {
      const name: string = GROUPS[g];
      const bucket: Cand[] | undefined = byGroup.get(name);
      if (bucket === undefined || bucket.length === 0) {
        continue;
      }
      const w: number | undefined = weights.get(name);
      const usedN: number | undefined = used.get(name);
      const s: number = (w === undefined ? 1 : w) / (1 + (usedN === undefined ? 0 : usedN) * 0.55) +
        (rDay() + r()) * 0.14;
      pool.push(name);
      score.push(s);
      total += s;
    }
    let chosen: string = '';
    let extra: string = '';
    if (total > 0) {
      let x: number = r() * total;
      let idx: number = 0;
      for (let k = 0; k < pool.length; k++) {
        x -= score[k];
        if (x <= 0) {
          idx = k;
          break;
        }
      }
      const gname: string = pool[idx];
      const bucket: Cand[] | undefined = byGroup.get(gname);
      if (bucket !== undefined && bucket.length > 0) {
        const cd: Cand = bucket[Math.floor(r() * bucket.length) % bucket.length];
        chosen = cd.text;
        usedKeys.set(cd.key, true);
        usedFacts.set(cd.fact, true);
        const n: number | undefined = used.get(gname);
        used.set(gname, (n === undefined ? 0 : n) + 1);
      }
      // 约 1/5 的卡再补一句不同族的短句，制造「话没说完」的层次
      if (r() < 0.22 && pool.length > 1) {
        let alt: number = Math.floor(r() * pool.length) % pool.length;
        if (pool[alt] === gname) {
          alt = (alt + 1) % pool.length;
        }
        if (pool[alt] !== gname) {
          const b2: Cand[] | undefined = byGroup.get(pool[alt]);
          if (b2 !== undefined && b2.length > 0) {
            const cd2: Cand = b2[Math.floor(r() * b2.length) % b2.length];
            const n2: number | undefined = used.get(pool[alt]);
            const q2: number = (pool[alt] === 'library' || pool[alt] === 'whim')
              ? baseQuota + 1 : baseQuota;
            if (!usedKeys.has(cd2.key) && !usedFacts.has(cd2.fact) &&
              (n2 === undefined || n2 < q2)) {
              extra = cd2.text;
              usedKeys.set(cd2.key, true);
              usedFacts.set(cd2.fact, true);
              used.set(pool[alt], (n2 === undefined ? 0 : n2) + 1);
            }
          }
        }
      }
    }
    out.push(chosen);
    extras.push(extra);
  }
  for (let i = 0; i < extras.length; i++) {
    if (extras[i].length > 0 && out[i].length > 0) {
      out[i] = `${out[i]}｜${extras[i]}`;
    }
  }
  return out;
}

/** 行级策展词：一句话说清「今天这批是什么气质」，替换掉原来那句没信息量的副标题。 */
export function makeHeadline(items: MediaItem[], c: BatchCtx): string {
  const r: () => number = makeRng(hash32(`h|${c.seed}|${items.length}`));
  const pool: string[] = [];
  const ty: number = c.today.getFullYear();
  let sameDay: number = 0;
  let old: number = 0;
  let short: number = 0;
  for (let i = 0; i < items.length; i++) {
    const rel: Ymd | undefined = parseYmd(items[i].release);
    if (rel !== undefined) {
      if (rel.m === c.today.getMonth() + 1 && rel.d === c.today.getDate() && ty - rel.y > 0) {
        sameDay++;
      }
      if (ty - rel.y >= 15) {
        old++;
      }
    }
    if (items[i].runtime > 0 && items[i].runtime < 80) {
      short++;
    }
  }
  if (sameDay > 0) {
    pool.push(`今天有 ${sameDay} 部是「历史上的今天」`, `巧了，${sameDay} 部跟今天同月同日发行`);
  }
  if (old >= Math.ceil(c.n / 3)) {
    pool.push('今天翻出来的，年份都挺早', '这一批偏老，压箱底的那种', '今天走怀旧路线');
  }
  if (c.unseen >= Math.ceil(c.n * 0.4)) {
    pool.push('这批里，大半你还没点开', '今天多是没碰过的', '一堆生面孔');
  }
  if (c.avgScore >= 7.0) {
    pool.push('今天这批，分都不低', '手气不错，评分都挺高');
  }
  if (short >= Math.ceil(c.n / 3)) {
    pool.push('今晚这批都不长', '都是能一口气看完的长度');
  }
  const sh: string = topShared(c.series);
  if (sh.length > 0) {
    pool.push(`今天像是「${sh}」系列专场`);
  }
  if (c.maxYear > 0 && c.minYear > 0 && c.maxYear - c.minYear >= 15) {
    pool.push(`从 ${c.minYear} 到 ${c.maxYear}，跨度有点大`);
  }
  if (c.festival.length > 0) {
    pool.push(`${c.festival}，翻一批应景的`, `${c.festival}的推荐位`);
  }
  if (c.streak >= 3) {
    pool.push(`连着第 ${c.streak} 天翻牌`, `第 ${c.streak} 天，照例换一批`);
  }
  if (c.phase === '深夜' || c.phase === '凌晨') {
    pool.push('这个点，适合短片', '深夜档，随便翻翻');
  }
  if (c.weekday === '周六' || c.weekday === '周日') {
    pool.push('周末，翻一批没看过的', '休息日，慢慢挑');
  }
  if (c.season.length > 0) {
    pool.push(`${c.season}天的这一批`);
  }
  if (c.daysLeft <= 30 && c.daysLeft > 0) {
    pool.push(`今年还剩 ${c.daysLeft} 天`);
  }
  // 带具体数字的候选：即使没触发上面的「气质」判断，这句话也不是空话
  if (c.unseen >= 2) {
    if (c.unseen === c.n) {
      pool.push(`今天这 ${c.n} 部，你一部都没看过`, `全是生面孔，${c.n} 部`, `这批清一色没点开过`);
    } else {
      pool.push(`这批 ${c.n} 部里，${c.unseen} 部是生面孔`, `${c.unseen} 部没看过，${c.n - c.unseen} 部见过`);
    }
  }
  if (c.maxScore > 0 && c.minScore > 0 && c.maxScore - c.minScore >= 0.8) {
    pool.push(`评分从 ${c.minScore.toFixed(1)} 到 ${c.maxScore.toFixed(1)}`);
  }
  if (c.maxYear > 0 && c.minYear > 0 && c.maxYear - c.minYear >= 5) {
    pool.push(`从 ${c.minYear} 到 ${c.maxYear}，横跨 ${c.maxYear - c.minYear} 年`);
  }
  if (c.maxRuntime > 0 && c.minRuntime > 0 && c.maxRuntime - c.minRuntime >= 40) {
    pool.push(`最短 ${c.minRuntime} 分钟，最长 ${c.maxRuntime} 分钟`);
  }
  const shTag: string = topShared(c.tags);
  if (shTag.length > 0) {
    const tagN: number | undefined = c.tags.get(shTag);
    if (tagN !== undefined && tagN >= 2) {
      pool.push(`这批 ${tagN} 部都带「${shTag}」`);
    }
  }
  if (c.streak >= 2) {
    pool.push(`连着第 ${c.streak} 天翻牌`);
  }
  pool.push(c.unseen === c.n ? `今天 ${c.n} 部，全是没看过的` : `今天 ${c.n} 部，${c.unseen} 部是生面孔`,
    `${c.n} 部，换个手气`, '今天这批，慢慢看');
  return pickText(pool, r);
}

export function makeTopic(pack: ReasonPack, c: BatchCtx): string {
  if (c.stats !== undefined && c.libTotal > 0) {
    return `从 ${c.libTotal} 部片库里挑出这 ${c.n} 部，留给今天的你。`;
  }
  return `今天挑出这 ${c.n} 部，慢慢翻翻看。`;
}

