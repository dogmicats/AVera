# AVera 插件示例

## 验证详情页入口

这个按钮只返回当前作品的标识，适合先验证注册和调用。准备好同名目录 `show_work_key/`，将以下两份文件放进去。试跑时给 `action_id` 传 `show_key`，给 `action_payload` 传 `{"canonical_key":"DEMO-001"}`。检查返回值里有没有 `DEMO-001`。缺少作品时应提示用户选择作品。

```json
{
  "id": "show_work_key",
  "name": "查看作品标识",
  "version": "1.0.0",
  "slot": "actions",
  "entry": "plugin.py",
  "default_enabled": false,
  "purposes": ["media"],
  "actions": [{"id": "show_key", "label": "查看作品标识", "placement": "detail"}]
}
```

```python
def setup(host):
    def show_key(payload):
        key = str(payload.get("canonical_key") or "").strip()
        if not key:
            return {"ok": False, "summary": "请先选择一部作品"}
        return {"ok": True, "summary": key}
    host.register_action("show_key", show_key)
```

## 按需求换入口

| 用户想做什么 | 对应入口 | 怎么验 |
|---|---|---|
| 增加一种收藏类型 | `scrapers` 中调用 `register_content_type` | 测一个匹配文件和一个不匹配的文件，停用后检查筛选项 |
| 增加资料站 | `scrapers` 和 `register_scraper_source` | 查到结果时仅返回可信字段，查不到返回 `None`，登录失效另行提示 |
| 增加字幕站 | `enrichers` 和 `register_subtitle_provider` | 分别验证搜索结果、`ref_payload` 回传和文件内容 |
| 从订阅源收候选 | `sources` 和 `fetch_rss_items` | 先预览标题和来源，指定拥有者后才写入，重复刷新不能重复添加 |
| 定期执行任务 | `automations` 和 `register_schedule` | 先用 `manual` 验证，确认运行时机和已有记录，再启用调度 |
| 增加外观或小组件 | `themes_widgets` | 先查当前宿主有没有实际渲染接口，仅有插槽名不足以显示页面 |

以下是回调写法。先用脱敏样本替换网络请求验证解析。示例假设资料服务有 `item`、字幕服务有 `search` 和 `file` 这三个路径，具体路径与字段必须对照用户实际服务。重复使用这些例子时换成唯一的来源标识。只允许用户指定的可信服务，保留超时和失败原因，不接受来自搜索结果的任意下载地址。

### 资料站

```python
from urllib.parse import quote

def setup(host):
    def fetch(canonical_key):
        base = str(host.get_config("base_url", "")).rstrip("/")
        if not base.startswith("https://"):
            raise ValueError("请在插件设置中填写资料站地址")
        url = base + "/item/" + quote(canonical_key, safe="")
        with host.http_client(target_url=url) as client:
            response = client.get(url, follow_redirects=False)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            doc = response.json()
        title = str(doc.get("title") or "").strip()
        return {"number": canonical_key, "title": title} if title else None
    host.register_scraper_source("my_catalog", fetch, label="我的资料站")
```

### 字幕站

```python
def setup(host):
    def request(path, params):
        base = str(host.get_config("base_url", "")).rstrip("/")
        if not base.startswith("https://"):
            raise ValueError("请先填写字幕服务地址")
        url = base + path
        with host.http_client(target_url=url) as client:
            response = client.get(url, params=params, follow_redirects=False)
            response.raise_for_status()
            return response

    def search(query):
        rows = request("/search", {"q": query}).json()
        return [{"name": row["name"], "lang": row.get("lang", "中文"),
                 "ext": "srt", "ref_payload": {"id": str(row["id"])}}
                for row in rows if row.get("id") and row.get("name")]

    def download(ref_payload):
        return request("/file", {"id": ref_payload["id"]}).content
    host.register_subtitle_provider("my_subtitles", search, download, name="我的字幕站")
```

### 只预览订阅数量

```python
def setup(host):
    def preview():
        feed = str(host.get_config("rss_url", "")).strip()
        if not feed:
            return {"ok": False, "summary": "请先填写订阅地址", "affected": 0}
        items = host.fetch_rss_items(feed)
        return {"ok": True, "summary": f"读到 {len(items)} 条，尚未入库", "affected": 0}
    host.register_schedule("my_feed_preview", preview, schedule_mode="manual", name="预览订阅")
```
