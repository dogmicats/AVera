import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bookmark, FolderOpen, RefreshCw, Shuffle, Users } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';

const base = '/api/v1/creators/discover/';
const tabs = [
  ['people','创作者'], ['account','新面孔'], ['pack','热门合集'], ['clip','零散作品'],
  ['saved','已收藏'], ['match','查重复'], ['cn_studio','国产厂牌'],
];
const pill = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-full text-xs border border-[var(--stroke)] hover:border-[var(--accent)] transition-colors';
type Entry = { key:string; kind:string; title:string; detail:string; images:string[]; preview_images?:string[]; avatar_url?:string; members:number[];
  pinned:boolean; url?:string; role?:boolean };
type Stream = { items:Entry[]; total:number; enabled:boolean; archive:boolean; identity:boolean; portraits?:boolean; deferred:boolean; failed:boolean; updating:boolean; progress:{filled?:number} };

export function Pin({id, saved}: {id:string; saved:boolean}) {
  const qc = useQueryClient();
  const {pushToast} = useApp();
  const mutation = useMutation({
    mutationFn: () => transport.request(base+'pin',{method:'POST', body:JSON.stringify({key:id,selected:!saved})}),
    onSuccess: async () => {
      await Promise.all(['cn-feed','v1-creator-discover'].map(key => qc.invalidateQueries({queryKey:[key]})));
    },
    onError: () => pushToast('收藏未变更，请刷新后重试','danger'),
  });
  return <button type="button" disabled={mutation.isPending} aria-pressed={saved} aria-label={saved?'取消收藏':'收藏'}
    className={pill+' '+(saved?'text-[var(--accent)]':'text-[var(--text-dim)]')} onClick={()=>mutation.mutate()}>
    <Bookmark size={14} fill={saved?'currentColor':'none'}/>{saved?'已收藏':'收藏'}
  </button>;
}

export function IndependentFeed({admin, viewer, children}: {
  admin:boolean; viewer:string; children:(category:string, name:string)=>React.ReactNode;
}) {
  const navigate=useNavigate();
  const qc=useQueryClient();
  const sourcesRef=useRef<HTMLDivElement>(null);
  const [tab,setTab]=useState('people');
  const [name,setName]=useState('');
  const [shuffle,setShuffle]=useState(0);
  const [offset,setOffset]=useState(0);
  const [role,setRole]=useState(false);
  const [opened,setOpened]=useState('');
  const [text,setText]=useState('');
  const [sourcesOpen,setSourcesOpen]=useState(false);
  const [brokenUrls,setBrokenUrls]=useState<ReadonlySet<string>>(()=>new Set());
  const profiles=tab==='people'||tab==='cn_studio';
  const hasQuery=text.trim().length>0;
  const params=new URLSearchParams({tab:role&&tab==='account'?'role':tab,shuffle:String(shuffle),offset:String(offset),q:text});
  const {data,isLoading,isError,refetch,isFetching}=useQuery({
    queryKey:['cn-feed',viewer,params.toString()],
    queryFn:()=>transport.request<Stream>(base+'stream?'+params.toString()),
    enabled:!profiles, staleTime:15000, retry:false,
    refetchInterval: query=>tab==='account' && query.state.data?.updating ? 4000 : false,
  });
  const config=useMutation({
    mutationFn:(source:'bluesky'|'x'|'identity'|'portraits')=>transport.request(base+'directory',{
      method:'POST',body:JSON.stringify({source,enabled:source==='portraits'?!data?.portraits:source==='identity'?!data?.identity:source==='x'?!data?.archive:!data?.enabled})}),
    onSuccess:async ()=>{
      setOffset(0);
      await Promise.all(['cn-feed','v1-creator-discover'].map(key=>qc.invalidateQueries({queryKey:[key]})));
    },
  });
  useEffect(()=>{
    setSourcesOpen(false);
    setBrokenUrls(new Set());
  },[viewer]);
  function switchTab(next:string, query='') {
    if(next==='people') void qc.invalidateQueries({queryKey:['v1-creator-discover']});
    setTab(next); setName(query); setShuffle(0); setOffset(0); setOpened(''); setText(''); setRole(false); setSourcesOpen(false);
  }
  function markBroken(url:string) {
    setBrokenUrls(prev=>{
      if(prev.has(url)) return prev;
      const next=new Set(prev);
      next.add(url);
      return next;
    });
  }
  function openSourcesPanel() {
    setSourcesOpen(true);
    sourcesRef.current?.scrollIntoView({behavior:'smooth', block:'nearest'});
  }
  const hasDiscoverySource=Boolean(data?.enabled||data?.archive);
  const discoverySummary=data?.enabled&&data?.archive
    ?'Bluesky · X 归档'
    :data?.enabled
      ?'Bluesky'
      :data?.archive
        ?'X 归档'
        :'未开启';
  return <section className="space-y-4">
    <nav className="flex flex-wrap items-center gap-2" aria-label="发现范围">
      {tabs.map(([key,title])=><button type="button" key={key} aria-pressed={tab===key}
        className={pill+(tab===key?' bg-[var(--accent)] text-[var(--on-accent)]':' text-[var(--text-dim)]')+
          (key==='cn_studio'?' sm:ml-auto':'')} onClick={()=>switchTab(key)}>{title}</button>)}
    </nav>
    {profiles ? children(tab,name) : <>
      <div className="flex items-center flex-wrap gap-2">
        <input maxLength={80} aria-label="搜索本栏" placeholder="搜索本栏" value={text}
          className="glass-card px-4 py-2 text-sm w-full sm:w-60 min-w-0"
          onChange={e=>{setText(e.target.value);setOffset(0)}}/>
        {tab==='account'&&<button type="button" className={pill+(role?' border-[var(--accent)] text-[var(--accent)]':'')} aria-pressed={role} onClick={()=>{setRole(!role);setOffset(0)}}>
          {role?'✓ ':''}简介提到男性创作</button>}
        {tab==='clip'&&<button type="button" className={pill} onClick={()=>navigate('/library?ct=cn_selfie&unassigned=1')}>核对归属</button>}
        <button type="button" className={pill+' ml-auto'} disabled={isFetching} onClick={()=>{setBrokenUrls(new Set());void refetch()}}><RefreshCw size={14}/>刷新</button>
        {tab!=='match'&&<button type="button" className={pill} disabled={!data?.total} onClick={()=>{setOffset(0);setShuffle(v=>v+1);setOpened('')}}>
          <Shuffle size={14}/>换一批</button>}
      </div>
      {admin&&tab==='account'&&data&&<div ref={sourcesRef} className="glass-card px-3.5 py-2.5 text-xs space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 min-w-0">
            <span className="font-semibold text-sm">公开账号来源</span>
            <span className={data.identity?'text-[var(--accent)]':'text-[var(--text-dim)]'}>
              自动补图：{data.identity?'已开启':'未开启'}
            </span>
            <span className={hasDiscoverySource?'text-[var(--accent)]':'text-[var(--text-dim)]'}>
              发现新账号：{discoverySummary}
            </span>
            {typeof data.portraits==='boolean'&&<span className={data.portraits?'text-[var(--accent)]':'text-[var(--text-dim)]'}>
              第三方头像与封面：{data.portraits?'已开启':'未开启'}
            </span>}
          </div>
          <button type="button" aria-expanded={sourcesOpen}
            className={pill+(sourcesOpen?' border-[var(--accent)] text-[var(--accent)]':'')}
            onClick={()=>setSourcesOpen(v=>!v)}>
            {sourcesOpen?'收起设置':'管理来源'}
          </button>
        </div>
        {sourcesOpen&&<div className="pt-2.5 border-t border-[var(--stroke)] grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-2 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">自动补图（已有创作者）</span>
              <button type="button" disabled={config.isPending} aria-pressed={data.identity}
                className={pill+(data.identity?' bg-[var(--accent)] text-[var(--on-accent)]':'')}
                onClick={()=>config.mutate('identity')}>{data.identity?'关闭':'开启'}自动补图</button>
            </div>
            <p className="text-[var(--text-dim)] leading-relaxed">
              来源：定期核对 Fansly 与 X 公开账号（经 FxEmbed、vxTwitter）。仅查询公开账号标识以补全头像资料，不发送本地片库、收藏或搜索记录。
            </p>
          </div>
          <div className="space-y-2 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">发现新账号（新面孔列表）</span>
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" disabled={config.isPending} aria-pressed={data.enabled}
                  className={pill+(data.enabled?' bg-[var(--accent)] text-[var(--on-accent)]':'')}
                  onClick={()=>config.mutate('bluesky')}>{data.enabled?'关闭':'开启'} Bluesky</button>
                <button type="button" disabled={config.isPending} aria-pressed={data.archive}
                  className={pill+(data.archive?' bg-[var(--accent)] text-[var(--on-accent)]':'')}
                  onClick={()=>config.mutate('x')}>{data.archive?'关闭':'开启'} X 归档</button>
              </div>
            </div>
            <p className="text-[var(--text-dim)] leading-relaxed">
              来源：Bluesky 公开源与 X 公开归档。仅拉取公开账号目录，不发送本地片库、收藏或站内搜索记录。
            </p>
          </div>
          {typeof data.portraits==='boolean'&&<div className="md:col-span-2 pt-2.5 border-t border-[var(--stroke)] space-y-2 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">第三方头像与作品封面</span>
              <button type="button" disabled={config.isPending} aria-pressed={data.portraits}
                className={pill+(data.portraits?' bg-[var(--accent)] text-[var(--on-accent)]':'')}
                onClick={()=>config.mutate('portraits')}>{data.portraits?'关闭':'开启'}第三方头像与封面</button>
            </div>
            <p className="text-[var(--text-dim)] leading-relaxed">
              来源：用公开榜单账号核对 OnlyFinds 和 OnlySeeka；将公开榜单重复署名及内置创作者与白露 COS 社、图鉴社公开标签匹配以查作品封面，仅请求已公开的标签链接。私人搜索和片库不出站，作品封面不会作为头像。
            </p>
          </div>}
          {config.isError&&<p role="alert" className="md:col-span-2 text-[var(--accent)]">保存失败，请稍后重试</p>}
        </div>}
      </div>}
      {tab==='account'&&data?.deferred&&(data.enabled||data.archive||data.identity)&&<p role="status" className="text-xs text-[var(--text-dim)]">已暂停补图，下一轮榜单更新时自动重试。</p>}
      {tab==='account'&&data?.updating&&<p role="status" className="text-xs text-[var(--text-dim)]">正在检查新账号和头像…</p>}
      {tab==='account'&&!data?.updating&&data?.failed&&<p role="status" className="text-xs text-[var(--text-dim)]">暂时无法更新，保留上次结果。</p>}
      {isError?<button type="button" className={pill} onClick={()=>void refetch()}>加载失败，重试</button>:isLoading?<p>正在整理…</p>:
        !data?.total?<div className="text-sm text-[var(--text-dim)] py-10 text-center space-y-3">
          <p>
            {hasQuery
              ?'当前搜索没有匹配结果。'
              :tab==='saved'
                ?'收藏创作者或作品后，可在这里找回。'
                :tab==='match'
                  ?'当前范围没有同名同大小的作品。'
                  :tab==='account'&&!hasDiscoverySource
                    ?(admin?'尚未开启发现新账号来源，开启 Bluesky 或 X 归档后可在这里发现新面孔。':'当前暂无可浏览的新面孔。')
                    :tab==='account'&&role
                      ?'当前筛选条件下暂时没有匹配的新面孔。'
                      :'暂时没有匹配的内容。'}
          </p>
          {hasQuery
            ?<button type="button" className={pill} onClick={()=>{setText('');setOffset(0)}}>清空搜索</button>
            :admin&&tab==='account'&&!hasDiscoverySource&&!sourcesOpen
              ?<button type="button" className={pill} onClick={openSourcesPanel}>展开公开账号来源</button>
              :tab==='account'&&role&&hasDiscoverySource
                ?<button type="button" className={pill} onClick={()=>{setRole(false);setOffset(0)}}>取消筛选</button>
                :null}
        </div>:<>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3 items-start">
          {data.items.map(item=>{
            const rawAvatar=String(item.avatar_url||'').trim();
            const resolvedAvatarRaw=rawAvatar?transport.resolveMediaUrl(rawAvatar):'';
            const avatarUrl=resolvedAvatarRaw&&!brokenUrls.has(resolvedAvatarRaw)?resolvedAvatarRaw:'';
            const workImages:string[]=[];
            const seenImages=new Set<string>();
            for(const raw of [...(item.preview_images||[]),...(item.images||[])]) {
              const trimmed=String(raw||'').trim();
              if(!trimmed) continue;
              const resolved=transport.resolveMediaUrl(trimmed);
              if(!resolved || brokenUrls.has(resolved) || seenImages.has(resolved)) continue;
              if(avatarUrl && resolved===avatarUrl) continue;
              seenImages.add(resolved);
              workImages.push(resolved);
              if(workImages.length>=3) break;
            }
            return <article key={item.key} className="glass-card overflow-hidden flex flex-col min-w-0">
              {workImages.length>0?<div className="aspect-[16/10] overflow-hidden bg-[var(--soft)]">
                {workImages.length>=3?<div className="grid grid-cols-12 gap-0.5 w-full h-full">
                  <div className="col-span-7 h-full overflow-hidden">
                    <img key={workImages[0]} src={workImages[0]} alt="" loading="lazy"
                      className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[0])}/>
                  </div>
                  <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full">
                    <div className="overflow-hidden">
                      <img key={workImages[1]} src={workImages[1]} alt="" loading="lazy"
                        className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[1])}/>
                    </div>
                    <div className="overflow-hidden">
                      <img key={workImages[2]} src={workImages[2]} alt="" loading="lazy"
                        className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[2])}/>
                    </div>
                  </div>
                </div>:workImages.length===2?<div className="grid grid-cols-12 gap-0.5 w-full h-full">
                  <div className="col-span-7 h-full overflow-hidden">
                    <img key={workImages[0]} src={workImages[0]} alt="" loading="lazy"
                      className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[0])}/>
                  </div>
                  <div className="col-span-5 h-full overflow-hidden">
                    <img key={workImages[1]} src={workImages[1]} alt="" loading="lazy"
                      className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[1])}/>
                  </div>
                </div>:<img key={workImages[0]} src={workImages[0]} alt="" loading="lazy"
                  className="w-full h-full object-cover object-[50%_18%]" onError={()=>markBroken(workImages[0])}/>}
              </div>:!avatarUrl?<div aria-hidden="true" className="flex items-center gap-2 px-3.5 py-2.5 border-b border-[var(--stroke)] bg-[var(--soft)] text-xs text-[var(--text-dim)]">
                <span className="inline-flex items-center justify-center w-6 h-6 rounded-full border border-[var(--stroke)] shrink-0">
                  {tab==='account'||item.kind==='person'?<Users size={13}/>:<FolderOpen size={13}/>}
                </span>
                <span className="truncate">暂无预览图</span>
              </div>:null}
              <div className="flex flex-col gap-2 p-3.5 sm:p-4 flex-1 min-w-0">
                <div className="flex items-start gap-2.5 min-w-0">
                  {avatarUrl&&<img key={avatarUrl} src={avatarUrl} alt="" loading="lazy"
                    className={(workImages.length>0?'w-9 h-9':'w-11 h-11')+' rounded-full object-cover object-top border border-[var(--stroke)] bg-[var(--soft)] shrink-0 mt-0.5'}
                    onError={()=>markBroken(avatarUrl)}/>}
                  <div className="min-w-0 flex-1 space-y-1">
                    <h3 className="font-semibold text-sm [overflow-wrap:anywhere] line-clamp-2" title={item.title}>{item.title}</h3>
                    <p className="text-xs text-[var(--text-dim)] break-all line-clamp-2">{item.detail}</p>
                  </div>
                </div>
                <div className="mt-auto pt-2 flex items-center justify-between gap-2 flex-wrap">
                  {item.kind==='person'?<button type="button" className={pill} onClick={()=>switchTab('people',item.title)}><Users size={14}/>查看创作者</button>:
                   item.url?<a className={pill} href={item.url} target="_blank" rel="noopener noreferrer">公开主页 ↗</a>:
                   item.members.length?<button type="button" className={pill} onClick={()=>item.members.length===1?navigate('/item/'+item.members[0]):
                     setOpened(opened===item.key?'':item.key)}><FolderOpen size={14}/>{item.members.length===1?'查看作品':
                       opened===item.key?'收起':'查看 '+item.members.length+' 条'}</button>:
                   admin?<button type="button" className={pill} onClick={()=>switchTab('people',item.title.slice(0,80))}>带入搜词</button>:null}
                  {item.kind!=='match'&&<Pin id={item.key} saved={item.pinned}/>}
                </div>
                {opened===item.key&&<div className="flex flex-wrap gap-1 max-h-40 overflow-auto">
                  {item.members.map((id,i)=><button type="button" className={pill} key={id} onClick={()=>navigate('/item/'+id)}>作品 {i+1}</button>)}
                </div>}
              </div>
            </article>;
          })}
        </div>
        <div className="flex gap-3 items-center justify-center text-xs">
          <button type="button" className={pill} disabled={!offset} onClick={()=>setOffset(offset-24)}>上一批</button>
          {offset+1}–{offset+data.items.length} / {data.total}
          <button type="button" className={pill} disabled={offset+24>=data.total} onClick={()=>setOffset(offset+24)}>下一批</button>
        </div>
      </>}
    </>}
  </section>;
}
