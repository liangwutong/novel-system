'use strict';
const $=q=>document.querySelector(q), screenEl=$('#screen'),pop=$('#pop')
const esc=v=>String(v??'').replace(/[&<>"']/g,a=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[a]))
const fmt=n=>Number(n).toLocaleString('zh-CN'),icon=n=>n?'<svg viewBox="0 0 24 24" aria-hidden="true">'+icons[n]+'</svg>':''
const btn=(a,s,n='',cl='secondary',id='')=>'<button type="button" class="'+cl+'" data-act="'+a+'" data-id="'+esc(id)+'">'+icon(n)+esc(s)+'</button>'
const tag=(s,amber=false)=>'<span class="pill '+(amber?'amber':'')+'">'+esc(s)+'</span>'
const desc=s=>'<p class="subtitle">'+esc(s)+'</p>'
const card=(t,body,n='')=>'<div class="block pad"><h3 class="tooltitle">'+icon(n)+esc(t)+'</h3><div class="body">'+body+'</div></div>'
const num=n=>String(n).padStart(2,'0'), words=s=>Array.from(s.matchAll(/[\p{L}\p{Nd}]/gu)).length
const opt=(k,s,selected)=>'<option value="'+esc(k)+'" '+(selected?'selected':'')+'>'+esc(s)+'</option>'
const paragraph=(s,q)=>s.split(/\n+/).filter(x=>x.trim()).map((l,i)=>'<p data-l="'+i+'">'+(q?esc(l.trim()).split(esc(q)).join('<mark>'+esc(q)+'</mark>'):esc(l.trim()))+'</p>').join('')
let home={books:[]},b=null,idx=0,tab='task',page='home',cat=null,filter='',results=null,comp=0,reading='',toastT,jobT,term='',chosenBook='',size=18,delayed=0
const pages={home:['作品书架','LibraryBig'],desk:['创作工作台','NotebookPen'],plan:['大纲与规划','ScrollText'],memory:['记忆回查','Waypoints'],review:['审校与版本','FileCheck2'],study:['作品学习库','BookOpen'],jobs:['运行与交付','Layers']}
function flash(s){
 if(pop.open){$('.err').textContent=s;return}
 clearTimeout(toastT);$('#notice').textContent=s;$('#notice').hidden=false;toastT=setTimeout(()=>$('#notice').hidden=true,3900)
}
async function api(op,data={}){
 const r=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Studio':$('meta[name=studio]').content},body:JSON.stringify({op,...data})})
 if(!r.ok)throw Error((await r.json()).error||'请求失败')
 return op==='download'?await r.blob():r.json()
}
function modal(title,s,ok='',action=''){
 pop.innerHTML='<div class="modalTop spread"><h2>'+esc(title)+'</h2>'+btn('close','关闭','X','bare')+'</div><div class="modalBody">'+s+'<p class="err"></p>'+(ok?'<div class="end">'+btn('close','取消','', 'bare')+btn(action,ok,'Check','primary')+'</div>':'')+'</div>'
 if(!pop.open)pop.showModal()
 pop.scrollTop=0
}
const current=()=>b?.chapters[idx]
// Coverage coordinates count the original blank lines. Displayed paragraphs do not.
function footprint(chapter,line){
 const visible=[],omitted=[],unknown=[]
 for(const later of b.chapters){
  if(later.n<=chapter.n)continue
  const src=later.coverage?.find(v=>v.chapter===chapter.n)
  if(!src||src.paragraphs!==chapter.body.split(/\r?\n/).length||!Array.isArray(src.ranges)){unknown.push(later);continue}
  if(src.ranges.some(([a,z])=>a<=line&&line<=z))visible.push(later)
  else omitted.push(later)
 }
 return {visible,omitted,unknown}
}
function trace(n,initial){
 const c=b.chapters[n],lines=c.body.split(/\r?\n/)
 const first=initial||lines.findIndex(l=>l.trim())+1,current=first-1
 const {visible,omitted,unknown}=footprint(c,first)
 const rows=(list,title)=>list.length?'<hr><h3>'+title+' · '+list.length+' 章</h3><div class="row">'+list.map(x=>btn('readChapter','第 '+x.n+' 章','','chip',x.n-1)).join('')+'</div>':''
 modal('原句在后文中的使用范围','<h3>第 '+c.n+' 章 · '+esc(c.title)+'</h3><label>选择采用稿原文行<select data-select="trace" data-n="'+n+'">'+lines.map((l,i)=>l.trim()?opt(i+1,'第 '+(i+1)+' 行　'+l.trim().slice(0,24),i===current):'').join('')+'</select></label><div class="prose">'+paragraph(lines[current])+'</div>'+
 rows(visible,'主笔输入包含该行')+rows(omitted,'已知节选未包含该行')+rows(unknown,'缺少对应范围，无法判断')+(c.n===b.chapters.length?desc('该章之后尚无章节。'):'')+desc('按实际前文范围核对。行号包括原文空行。进入输入只说明主笔当时看得到，是否采用仍须打开后文核实。'))
}

function chapterSelect(){
 return '<select data-select="chapter" aria-label="章节" style="width:auto;max-width:250px">'+b.chapters.map((c,i)=>opt(i,num(c.n)+'  '+c.title,idx===i)).join('')+'</select>'
}
function frame(title,buttons=''){
 const nav=k=>btn('page',pages[k][0],pages[k][1],page===k?'on':'',k)
 $('#rail').innerHTML='<div class="brand"><b><span class="seal">'+icon('Feather')+'</span>叙章</b><small>中文网络小说自主创作系统</small></div>'+nav('home')+nav('study')+'<div class="label">当前作品</div>'+(home.books.length?'<select id="selectBook" aria-label="选择作品">'+home.books.map(d=>opt(d.id,d.title,d.id===b?.id)).join('')+'</select>':'')+['desk','plan','memory','review','jobs'].map(nav).join('')+'<footer>'+btn('help',home.live?'正式运行模式':'本机工作区',home.live?'ShieldCheck':'CloudOff','foot')+'</footer>'
 $('header').innerHTML='<div class="row min">'+btn('menu','菜单','Menu','mobile bare')+(b&&page!=='home'&&page!=='study'?btn('page',b.title.slice(0,16),'','muted wide','home')+icon('ChevronRight'):'')+'<strong>'+esc(title)+'</strong></div><div class="toolbar">'+buttons+'</div>'
 screenEl.className=page==='desk'?'desk':''
 document.title=title+' · 叙章'
}
async function select(key,index=0){
 b=await api('detail',{id:key});idx=Math.max(0,Math.min(b.chapters.length-1,index));comp=0;tab='task';term=''
}
async function go(p){
 document.body.classList.remove('nav','reader')
 clearTimeout(jobT)
 if(!['home','study'].includes(p)&&!b)return form(false)
 page=p;window.scrollTo(0,0)
 if(p==='home'){home=await api('home');return shelf()}
 if(p==='jobs'){home=await api('home');await select(b.id,idx)}
 if(p==='study'&&!cat){frame('作品学习库');screenEl.innerHTML='<div class="block pad">核对本机书目与章节目录…</div>';cat=await api('catalog');if(page!=='study')return}
 ;({desk,plan,memory,review,study,jobs})[p]()
}
function shelf(){
 frame('作品书架','<span class="muted row"><i class="dot"></i>'+(home.live?'正式模式 · 逐书确认':'本机模式 · 模型外发关闭')+'</span>')
 const quick=(p,t,d)=>'<button class="quick" data-act="page" data-id="'+p+'"><span class="tile">'+icon(pages[p][1])+'</span><span class="grow"><b>'+t+'</b><small>'+d+'</small></span>'+icon('ChevronRight')+'</button>'
 screenEl.innerHTML='<div class="hero"><span class="eyebrow">叙章  /  小说创作工作区</span><h1>从一份大纲，到一部小说</h1><p>安排故事走向，查阅人物经历，逐章审读与修订。</p><div class="row">'+btn('new','新建作品','Plus','primary')+btn('importText','导入书稿','FileUp')+'</div></div>'+
 '<div class="split"><div><div class="spread sectionHead"><h2>我的作品 <small> · '+home.books.length+'</small></h2>'+btn('refresh','刷新','RefreshCw','bare')+'</div><div class="block">'+
 (home.books.map((d,i)=>'<div class="book"><div class="cover c'+(i%3)+'"><b>'+esc(d.title.slice(0,6))+'</b></div><div class="min grow"><div class="row"><h2 class="clip">'+esc(d.title)+'</h2>'+tag(d.status,d.archive)+'</div><small>'+esc(d.form)+'　·　'+(d.size?d.size+' 章　·　'+fmt(d.chars)+' 字':'目标约 '+fmt(d.target)+' 字')+'</small><div class="toolbar">'+btn('open',d.size?'打开作品':'查看委托','BookOpenText','primary',d.id)+btn('inspect',d.archive?'对照阅读':'任务进度','ChevronRight','bare',d.id)+'</div></div></div>').join('')||'<div class="pad">从上方新建委托，或导入已有的 TXT 书稿。</div>')+'</div></div><div><h2 class="sectionHead">常用工具</h2><div class="block">'+quick('study','选读参考作品','查找片段，扩展至前后章节')+quick('memory','回查故事细节','按人物、物件或事件寻找原句')+quick('review','对照不同版本','比较修订前后的人物与情节')+'</div></div></div>'
}
function form(edit=false,importing=false){
 const x=edit?b:{title:'',target:45000,view:'第三人称限知',form:'独立故事单元',outline:''}
 modal(edit?'编辑委托':importing?'导入已有书稿':'新建作品',
 (importing?'<label>小说原文 · TXT<input id="file" type="file" accept=".txt"></label>'+desc('保留原文，依卷章标题拆分。没有标题时保留为一篇正文。'):'')+
 '<label>作品名称<input id="title" maxlength="65" placeholder="输入书名" value="'+esc(x.title)+'"></label><div class="row"><label>形式<select id="form">'+['独立故事单元','长篇','超长篇'].map(t=>opt(t,t,t===x.form)).join('')+'</select></label><label>预期字数<input type="number" id="target" min="1" max="50000000" value="'+x.target+'"></label></div>'+
 '<label>叙事视角<input id="view" value="'+esc(x.view)+'"></label><label>故事大纲与设定<textarea rows="7" id="outline" placeholder="交代人物、初始处境、关键冲突和终点。写清必须保留与可自由发挥的部分。">'+esc(x.outline)+'</textarea></label>'+
 (!importing?'<label>从 TXT 读取委托<input id="outlineFile" type="file" accept=".txt"></label>':'')+desc('保存到当前电脑。预期规模用于叙事取舍。不会因保存委托而启动付费模型。'),edit?'保存修改':importing?'导入书稿':'创建作品',edit?'saveSpec':importing?'saveImport':'saveBook')
}
async function txt(file){
 if(!file||!file.size||file.size>33554432)throw Error('请选择 32 MiB 以内的非空 TXT 文件')
 let a=await file.arrayBuffer()
 try{return new TextDecoder('utf-8',{fatal:true}).decode(a)}catch{return new TextDecoder('gb18030',{fatal:true}).decode(a)}
}
function values(...keys){return Object.fromEntries(keys.map(k=>[k,$('#'+k).value]))}
async function update(op,data={},p=page,n=idx){
 let doc=await api(op,{id:b?.id,revision:b?.revision,...data})
 b=doc;idx=Math.max(0,Math.min(n,b.chapters.length-1));comp=0;pop.close()
 home=await api('home');await go(p)
}
function blank(){
 screenEl.innerHTML='<div class="block pad"><h2>'+esc(b.title)+'</h2>'+desc('本书还没有正文。你可以编辑章务、添加本地稿件，或查看正式创作的运行条件。')+'<div class="gap"></div><div class="row">'+btn('page','查看委托','ScrollText','secondary','plan')+(!b.registered?btn('chapter','添加本地章节','Plus','secondary','new'):'')+btn('page','运行与交付','ArrowRight','primary','jobs')+'</div></div>'
 screenEl.className=''
}
function desk(){
 let c=current()
 frame('创作工作台',(c?btn('reader',document.body.classList.contains('reader')?'返回工作台':'沉浸阅读','BookOpen','bare')+btn('export','导出','Download'):'')+(b.archive||b.registered?btn('page','查看章务','ScrollText','primary','plan'):btn('chapter','新增章节','Plus','primary','new')))
 if(!c)return blank()
 screenEl.innerHTML='<div class="editor"><div class="chaplist"><div class="spread"><h3>章节目录</h3><small>'+b.chapters.length+' 章</small></div>'+b.chapters.map((r,i)=>'<button class="chapter '+(i===idx?'on':'')+'" data-act="jump" data-id="'+i+'"><small>'+num(r.n)+'</small><span class="clip">'+esc(r.title)+'</span>'+(i===idx?'<i class="current"></i>':'')+'</button>').join('')+'</div>'+
 '<div id="paper"><div class="sheet"><div class="spread"><div class="row">'+tag('第 '+c.n+' 章')+'<span class="muted small">'+(b.archive?'只读 · ':'')+esc(c.state)+'　·　'+fmt(words(c.body))+' 字</span></div><div class="toolbar">'+(!b.archive&&!b.registered?btn('chapter','编辑','SquarePen','bare'):'')+btn('font','小','Minus','bare','-1')+btn('font','大','Plus','bare','1')+'</div></div><h1>'+esc(c.title)+'</h1>'+
 '<article class="prose" style="font-size:'+size+'px">'+(paragraph(c.body,term)||'尚未写入正文')+'</article><div class="chapterfoot">'+(idx?btn('jump','上一章','ChevronLeft','bare',idx-1):'<span></span>')+(idx<b.chapters.length-1?btn('jump','下一章','ChevronRight','primary',idx+1):tag('已至末章'))+'</div></div></div>'+
 '<div class="tools"></div></div>'
 $('.chapter.on').scrollIntoView({block:'nearest',inline:'nearest'})
 side()
 if(term)$('mark')?.scrollIntoView({block:'center'})
}
function side(){
 const c=current(), p=c.picked, coverage=c.coverage||[], tabs={task:'章务',ctx:'前文',ver:'版本'}
 $('.tools').innerHTML='<div class="tabset">'+Object.entries(tabs).map(([k,v])=>btn('tab',v,'','tab '+(k===tab?'on':''),k)).join('')+'</div>'+
 (tab==='task'?card('本章任务',esc(c.shown||c.plan||'未登记本章任务。'),'ClipboardList')+(c.hint?card('审读要点',esc(c.hint),'Eye'):'')+
 (p&&c.received?card('主笔实收','《'+esc(p.work)+'》 · 第 '+esc(p.c)+' 章'+desc(esc(c.mode)+' · '+p.size+' 字符'),'BookMarked'):'')+
 (c.writerTokens?'<p class="source">主笔输入 '+fmt(c.writerTokens)+' 词元</p>':''):
 tab==='ctx'?card('本次前文范围',coverage.length?coverage.map(x=>'<div class="spread"><span>第 '+x.chapter+' 章</span>'+btn('jump',x.complete?'全文':'节选 '+x.ranges.map(w=>w.join('–')).join('、'),'','bare',x.chapter-1)+'</div>').join(''):'此处没有可核实的前文接收清单。','History')+btn('page','搜索已写正文','Search','secondary','memory'):
 card('正文状态',esc(c.state)+(c.receipt?desc('收件号 '+c.receipt):'')+desc('另有 '+(c.versions||[]).length+' 份可对读文本。'),'FileCheck2')+btn('page','打开审校与版本','ArrowRight','primary','review')+(b.chapters.some(v=>v.coverage?.some(h=>h.chapter===c.n))?'<div class="gap"></div>'+btn('trace','追踪原句','Waypoints','secondary',idx):''))
}
function editChapter(add){
 let c=add?{title:'',plan:'',body:''}:current()
 modal(add?'添加本地章节':'保存为新稿','<label>章名<input id="name" value="'+esc(c.title)+'"></label><label>本章任务<textarea id="plan">'+esc(c.plan)+'</textarea></label><label>正文<textarea id="body" rows="10">'+esc(c.body)+'</textarea></label>'+desc('本地书稿独立保存，旧稿可在版本对读中查看。手工编辑不构成系统锁章。'), '保存到本机',add?'append':'edit')
}
function plan(){
 frame('大纲与规划',btn('page','运行与交付','Play','primary','jobs'))
 screenEl.innerHTML='<div class="split"><div class="vertical"><div class="block pad"><div class="spread"><h2>'+esc(b.title)+'</h2>'+(!b.archive&&!b.registered?btn('spec','编辑委托','SquarePen'):tag(b.status))+'</div>'+desc(esc(b.form)+' · 约 '+fmt(b.target)+' 字 · '+b.view)+'<hr><div class="body">'+esc(b.outline)+'</div></div>'+
 (b.direction?card('全书构思',esc(b.direction),'Waypoints'):'')+(b.materials||[]).map(d=>'<details class="block pad"><summary>'+esc(d.title)+'</summary><div class="body">'+esc(d.text)+'</div></details>').join('')+'</div><div class="block"><div class="pad"><h2>分章任务</h2>'+desc('点击章节回到对应正文。')+'</div>'+
 (b.chapters.map((c,j)=>'<button class="hot" data-act="jump" data-id="'+j+'"><strong>'+num(c.n)+'　'+esc(c.title)+'</strong><p class="mini">'+esc(c.shown||c.plan||c.state)+'</p></button>').join('')||'<div class="pad">还没有分章结果。'+(!b.registered?btn('chapter','添加本地章务','Plus','bare','new'):'')+'</div>')+'</div></div>'
}
function searchbar(id,v,a,hint){return '<div class="searchbox">'+icon('Search')+'<input id="'+id+'" aria-label="'+hint+'" placeholder="'+hint+'" value="'+esc(v)+'">'+btn(a,'检索','','primary')+'</div>'}
function memory(){
 frame('记忆回查',b.archive?'':btn('note','添加记录','Plus','primary'))
 screenEl.innerHTML='<div class="split"><div>'+searchbar('keyword',term,'find','查找人物、别名、物件或一句话')+'<div class="gap"></div><div id="matches"></div></div><div class="vertical">'+card('查阅范围','回查本书已经写出的实际段落。用空格分隔多个称呼，命中其一即可显示。'+desc('检索结果是原句线索，不能据此直接认定人物知情或事实成立。'),'Search')+
 (b.notes||[]).map((n,i)=>card(n.kind+' · '+n.name,esc(n.content)+'<div class="spread">'+btn('recall','查正文','Search','bare',n.name)+btn('forget','移除','','bare',i)+'</div>','StickyNote')).join('')+
 (desc('查阅笔记仅保存在本机。正式记忆和规划在“大纲与规划”中另列。'))+'</div></div>'
 find()
}
function find(){
 term=$('#keyword').value.trim()
 const q=term.split(/\s+/).filter(Boolean), hits=[]
 for(let i=0;i<b.chapters.length;i++){
  let j=0
  for(let line of b.chapters[i].body.split(/\n+/)){
   if(!line.trim())continue
   j++;let k=q.find(t=>line.includes(t))
   if(k)hits.push({i,j,k,line})
  }
 }
 $('#matches').innerHTML='<div class="block"><div class="pad"><h3>'+(q.length?hits.length+' 段原文 · '+new Set(hits.map(x=>x.i)).size+' 章'+(hits.length>80?'，显示前 80 处':''):'按章节回查')+'</h3></div>'+
 (q.length?hits.slice(0,80).map((x,n)=>'<button class="hot" data-act="locate" data-id="'+x.i+'|'+x.j+'|'+esc(x.k)+'">'+tag('第 '+(x.i+1)+' 章 · 第 '+x.j+' 段')+'<p>'+paragraph(x.line.slice(Math.max(0,x.line.indexOf(x.k)-60),x.line.indexOf(x.k)+125),x.k)+'</p></button>').join('')||'<div class="pad">没有命中，请换一个称呼或缩短关键词。</div>':b.chapters.map((c,i)=>'<button class="hot" data-act="jump" data-id="'+i+'">'+esc(c.title)+'<p>'+esc(c.body.slice(0,95))+'…</p></button>').join('')||'<div class="pad">当前作品尚无正文。</div>')+'</div>'
}
function review(){
 const c=current()
 frame('审校与版本',c?chapterSelect():'')
 if(!c)return blank()
 const versions=c.versions||[]
 comp=versions[comp]?comp:0
 const other=versions[comp]
 let findings=[], seen=new Map()
 for(let [i,r] of b.chapters.slice(0,idx+1).entries()){
   let line=0
   for(let p of r.body.split(/\n+/)){
    p=p.trim();if(!p)continue;line++
    if(i===idx&&p.length>=26&&seen.has(p))findings.push('第 '+line+' 段与'+seen.get(p)+'文字相同')
    seen.set(p,'第 '+r.n+' 章第 '+line+' 段')
   }
 }
 for(const [x,y]of [['“','”'],['「','」'],['（','）']])if(c.body.split(x).length!==c.body.split(y).length)findings.push(x+y+' 的开闭数不同，请核对是否跨段')
 const pane=(t,v)=>'<div class="block pad"><div class="spread"><h3>'+esc(t)+'</h3>'+tag(fmt(words(v.body))+' 字')+'</div><div class="prose">'+(paragraph(v.body)||'<small>仅有章务</small>')+'</div></div>'
 screenEl.innerHTML='<div class="spread"><div><h2>'+esc(c.title)+'</h2>'+desc('本地保存记录按版本保留。左侧显示当前正文。')+'</div>'+(other?'<select style="width:auto;max-width:270px" data-select="version" aria-label="对读版本">'+versions.map((v,j)=>opt(j,v.title,comp===j)).join('')+'</select>':!b.archive&&!b.registered?btn('chapter','编辑本章','PenLine','primary'):'')+'</div><div class="gap"></div><div class="'+(findings.length?'callout':'notice')+'">本地检查　'+(findings.length?esc(findings.slice(0,4).join(' / ')):'未发现整段重复（26 字符起）或成对符号数量异常。')+' 仅供校读，不代表语义核验通过。</div><div class="gap"></div>'+
 '<div class="twins">'+pane(c.state,c)+(other?pane(other.title,other):card('对读版本','当前章没有其他可对照的正文。'+desc('本章任务')+esc(c.shown||c.plan||'未登记'),'History'))+'</div>'
}
function study(){
 frame('作品学习库',btn('addSource','导入参考书','Plus','primary'))
 screenEl.innerHTML='<div class="split"><div>'+searchbar('query',filter,'search','检索人名、关键词或点选下方主题')+
 '<div class="row" style="gap:7px;margin:14px 0">'+cat.topics.map((t,i)=>btn('topic',t.id,'','chip '+(filter===t.question?'on':''),i)).join('')+'</div><div id="hits"></div></div><div class="vertical"><div class="block"><div class="spread pad"><h2>书目范围</h2>'+btn('scope','全部 '+cat.books.length+' 部','','bare')+'</div>'+
 cat.books.map((r,i)=>'<button class="hot" data-act="scope" data-id="'+esc(r.id)+'"><div class="spread"><b>'+esc(r.title)+'</b>'+(r.id===chosenBook?icon('Check'):tag('本地'))+'</div><small>'+esc(r.author||'个人导入')+'　·　'+fmt(r.chapters)+' 条目录</small></button>').join('')+'</div><div class="mini muted">'+esc(cat.warnings.join(' ')||'仅限本机选读，不自动外发。')+'</div></div></div>'
 hits()
}
function hits(){
 const refs=b?.refs||[]
 $('#hits').innerHTML=results?'<div class="spread sectionHead"><h3>'+esc(results.mode)+' · '+results.hits.length+' 段</h3>'+btn('clearSearch','重置','RotateCcw','bare')+'</div><div class="block">'+(results.hits.map(r=>'<button class="hot" data-act="passage" data-id="'+esc(r.id)+'"><div class="spread"><b>《'+esc(r.title)+'》　'+esc(r.heading)+'</b><small>'+r.first+'–'+r.last+' 段</small></div><p>'+esc(r.preview)+'</p><span class="link">'+esc(r.reason)+'　·　展开阅读 ›</span></button>').join('')||'<p class="pad">未找到相关内容。可更换检索词或书目。</p>')+'</div>':
 '<div class="block pad"><h2>按情境选读</h2>'+desc('导入参考书后，选择情境或输入关键词，在本机书目中检索。点击片段可回读整章与相邻章节。')+'<hr>'+cat.topics.slice(0,5).map((t,i)=>'<button class="hot" data-act="topic" data-id="'+i+'">'+icon('ArrowUpRight')+'　'+esc(t.question)+'</button>').join('')+'</div>'+
 (refs.length?'<div class="gap"></div><h3>《'+esc(b.title)+'》的选读标记</h3>'+refs.map((x,i)=>'<div class="spread step">'+btn('pick',x.title+' · '+x.heading,'Bookmark','bare',i)+btn('unpin','移除','','bare',i)+'</div>').join(''):'')
}
async function lookup(){
 filter=$('#query').value.trim();if(!filter)return flash('请填写检索内容')
 const n=++delayed
 $('#hits').innerHTML='<div class="pad">正在核对原文位置…</div>'
 let r=await api('search',{q:filter,keys:chosenBook?[chosenBook]:[]})
 if(page==='study'&&n===delayed){results=r;study()}
}
async function read(id,span='passage',sha=''){
 let v=await api('read',{hit:id,span,sha})
 reading=id
 modal(v.title+' · '+v.heading,'<div class="toolbar">'+['片段','本章','相邻章节'].map((x,i)=>btn('range',x,'',['passage','chapter','sequence'][i]===span?'primary':'secondary',['passage','chapter','sequence'][i])).join('')+
 (b&&!b.archive?btn('pin','标记至当前书','Bookmark','bare'):'')+'</div>'+desc('原段 '+v.first+'–'+v.last+'　·　'+fmt(v.chars)+' 字符　·　仅限本机回读，不进入导出与生成')+'<article class="prose">'+paragraph(v.text)+'</article>')
}
const stages={D01:'委托已受理',I01:'提取大纲与设定',D02:'提取完成',I02:'身份与冲突消解',D03:'身份已整理',D06:'开书记忆',D09:'全书规划',D10:'分卷规划',D12:'章节规划',E14:'章节创作与核验',E12:'收束与交付'}
function jobs(){
 frame('运行与交付',btn('refresh','刷新','RefreshCw')+(b.chapters.length?btn('export','导出正文','Download','primary'):''))
 const s=b.snapshot,active=home.active===b.id,ready=home.live&&!b.archive
 const take=()=>s?(!s.released?btn('permit','核对并放行','ShieldCheck','primary'):!s.next_stage||s.blocked?'':btn('generate','安排创作','Play','primary')):!b.chapters.length?btn('register','正式受理','FileCheck2','primary'):''
 const next=s?.next_stage
 const msg={volume_handoff_required:'到达换卷交接点，需从工程入口衔接。',long_closing_required:'长篇整书收束尚未通过验收。',read:'需补读证据。',replan:'需重新规划。'}
 screenEl.innerHTML='<div class="split"><div class="vertical"><div class="block pad"><div class="spread"><h2>'+esc(b.title)+'</h2>'+tag(b.status)+'</div>'+desc(b.form+' · 预期 '+fmt(b.target)+' 字 · '+(b.view||'视角未限定'))+'<hr>'+
 (b.archive?desc('本书已归档，仅可查阅和导出。'):
 s?'<p class="body">当前阶段　'+esc(stages[s.stage]||s.stage)+'<br>已锁定　'+s.locked+' 章　·　收件号 '+esc(s.receipt_id)+'<br>下一步　'+esc(msg[s.blocked]||s.blocked||stages[next]||'无待执行步骤')+(s.next_chapter?' · 第 '+s.next_chapter+' 章':'')+'</p>':
 desc(b.chapters.length?'导入稿与本地编辑稿可校读和导出。需要从头自动创作时，请另建空白委托。':'未送入正式运行区。受理后委托将固定，笔记与本机选读标记不自动外发。'))+
 (b.message?'<div class="callout">'+esc(b.message)+'</div>':'')+
 '<div class="row" style="margin-top:20px">'+btn('page','查看委托','ScrollText','secondary','plan')+(ready?(active?btn('pause','本步结束后暂停','Pause','secondary'):take()+(s?btn('sync','同步回执','RefreshCw'):'')):'')+'</div></div>'+
 '<div class="block pad"><h3>正文与候选</h3>'+b.chapters.map((r,i)=>'<div class="spread step">'+btn('jump',num(r.n)+'　'+r.title,'','bare',i)+'<small>'+esc(r.state)+'　'+fmt(words(r.body))+' 字</small></div>').join('')+
 (b.drafts||[]).map(v=>'<details class="step"><summary>未锁定候选 · '+esc(v.title||v.number)+'</summary><article class="prose">'+paragraph(v.text)+'</article></details>').join('')+(!b.chapters.length&&!b.drafts?.length?desc('暂无章稿。'):'')+'</div></div><div class="vertical">'+
 card('模型运行',home.live?'正式模式 · 逐书确认'+desc('查询统一账本，不重置累计费用。')+btn('budget','查询余额','RefreshCw','bare'):'本机模式 · 不发起模型请求'+desc('正式受理请用项目内授权运行入口，需要有效凭据、许可与原账。')+btn('help','运行说明','Info','bare'),'ShieldCheck')+
 card('原生创作流程',['委托与初始记忆','全书、分卷、章节规划','主笔写作与审校','返修与锁章','独立故事收束'].map((t,i)=>'<div class="step"><span class="num">'+num(i+1)+'</span>'+t+'</div>').join('')+desc('实际进度以回执为准。长篇在跨卷及最终收束前停下。'),'Layers')+'</div></div>'
 if(active)jobT=setTimeout(()=>{if(!pop.open)go('jobs').catch(e=>flash(e.message));else jobT=setTimeout(()=>{if(page==='jobs')jobs()},2400)},3500)
}
function help(){
 modal('关于叙章','<h3>本机工作区</h3><p class="body">委托、章节、笔记与个人选读保留在项目 workspace/studio 中。本机模式支持书稿导入、规划记录、前文回查、学习库查询、版本校读与导出。</p><hr><h3>正式创作</h3><p class="body">关闭本机进程后，从项目的授权运行入口启动。正式受理固定本书委托，逐书放行后，另行明确每批步数。模型调用只走本机授权的 DeepSeek Flash 与 Pro 网关。请在运行页核对预算上限与报告条件。授权失效、账本异常或预占不足时停止。运行中关闭页面不会停止当前批次，请先要求暂停。</p><hr>'+desc('本机选读标记不会发送原文。正式长篇换卷、整书收束和所有作品的自动学习仍需单独验证。'))
}
async function click(a,x){
 const id=+x
 if(a==='page'){if(pop.open)pop.close();return go(x)}
 if(a==='menu')document.body.classList.toggle('nav')
 if(a==='close')pop.close()
 if(a==='refresh')return go(page)
 if(a==='help')help()
 if(a==='new'||a==='importText'||a==='spec')form(a==='spec',a==='importText')
 if(['saveBook','saveSpec','saveImport'].includes(a)){
  const data=values('title','form','target','view','outline');data.target=Number(data.target)
  if(a==='saveImport'){data.text=await txt($('#file').files[0]);data.outline||='本地导入 · 尚未提供大纲'}
  tab='task';term=''
  await update(a==='saveSpec'?'spec':'new',data,a==='saveImport'?'desk':'plan',0)
 }
 if(a==='open'||a==='inspect'){
  await select(x)

  return go(a==='inspect'?(b.archive?'review':'jobs'):(b.chapters.length?'desk':'plan'))
 }
 if(a==='trace')return trace(id)
 if(a==='readChapter'){pop.close();tab='ctx';return click('jump',x)}
 if(a==='jump'){idx=id;term='';comp=0;return go('desk')}
 if(a==='tab'){tab=x;side()}
 if(a==='reader'){document.body.classList.toggle('reader');let y=$('#paper').scrollTop;desk();$('#paper').scrollTop=y}
 if(a==='font'){size=Math.min(28,Math.max(14,size+id));$('article').style.fontSize=size+'px'}
 if(a==='chapter')editChapter(x==='new')
 if(a==='edit'||a==='append'){let n=a==='append'?b.chapters.length:idx;term='';await update('edit',{index:n,...values('name','body','plan')},'desk',n)}
 if(a==='find')find()
 if(a==='recall'){$('#keyword').value=x;find()}
 if(a==='locate'){
  let [n,line,...q]=x.split('|');term=q.join('|');idx=+n
  await go('desk');$('article p[data-l="'+(+line-1)+'"]')?.scrollIntoView({block:'center'})
 }
 if(a==='note')modal('本机回查笔记','<label>类型<select id="kind"><option>人物</option><option>物件</option><option>地点</option><option>事件</option><option>设定</option></select></label><label>名称或多个称呼<input id="name" placeholder="多个称呼以空格分开"></label><label>内容与依据<textarea id="content"></textarea></label>', '保存笔记','memo')
 if(a==='memo')await update(a,values('name','content','kind'))
 if(a==='forget'||a==='unpin'){
  if(confirm('只移除这条本地记录，原文保留。继续吗？'))await update(a,{index:id})
 }
 if(a==='addSource')modal('导入本机参考书','<label>原文 TXT<input type="file" id="file" accept=".txt"></label><label>书名<input id="title"></label><label>作者<input id="author"></label>'+desc('请使用拥有本机阅读处理权限的文件。支持 UTF-8、GB18030，最大 32 MiB。'),'导入并分章','source')
 if(a==='source'){
  const doc=await api('import',{...values('title','author'),text:await txt($('#file').files[0])});pop.close();cat=null;chosenBook=doc.id;results=null;filter='';await go('study');flash('已导入本机书目并选中')
 }
 if(a==='scope'){chosenBook=x===chosenBook?'':x;filter=$('#query').value;results=null;study();if(filter)await lookup()}
 if(a==='search')await lookup()
 if(a==='topic'){$('#query').value=cat.topics[id].question;await lookup()}
 if(a==='clearSearch'){results=null;filter='';chosenBook='';study()}
 if(a==='passage')return read(x)
 if(a==='pick')return read(b.refs[id].id,'passage',b.refs[id].sha256)
 if(a==='range')return read(reading,x)
 if(a==='pin'){results=null;filter='';await update('pin',{hit:reading});flash('已保存原段位置，未向模型发送')}
 if(a==='export')modal('导出当前正文','<h3>'+esc(b.title)+'</h3>'+desc('仅导出已有章名与正文。未锁候选、本机笔记、参考书与其他版本不会随书稿导出。')+'<div class="gap"></div><div class="row">'+btn('dl','Word 文档','FileText','primary','docx')+btn('dl','TXT 文本','AlignLeft','secondary','txt')+'</div>')
 if(a==='dl'){
   let data=await api('download',{id:b.id,fmt:x}),el=document.createElement('a')
   el.download=b.title+'.'+x;el.href=URL.createObjectURL(data);el.click();setTimeout(()=>URL.revokeObjectURL(el.href),30000);pop.close()
 }
 if(a==='budget'||a==='generate'){
   let v=await api('budget'), f=n=>(Number(n)/1e9).toFixed(4)
   const totals='<p class="body">累计已结算 ¥'+f(v.settled)+'　·　可用 ¥'+f(v.remaining)+'<br>已预占 ¥'+f(v.held)+'　·　待核 ¥'+f(v.unknown)+'</p>'+desc('预算上限 ¥'+(v.limit_fen/100).toFixed(2)+'，累计达到 ¥'+(v.report_fen/100).toFixed(2)+' 时报告。待核费用继续占用。')
   if(a==='budget'||v.report_due)return modal('累计费用',totals+(v.report_due?desc('已达报告条件，请先核对并报告费用。暂停新派发。'):''))
   modal('安排正式创作',totals+'<hr><h3>'+esc(b.title)+' · '+esc(stages[b.snapshot.next_stage])+'</h3><label>自动推进步数（1 至 36）<input type="number" min="1" max="36" id="steps" value="1"></label><p class="callout">确认后将向 DeepSeek 官方接口发送本书已获准内容并产生费用。每步可能包含多次模型调用。关闭页面不会停止任务。请在运行页选择暂停。</p>','确认付费执行','start')
 }
 if(a==='register'||a==='permit'){
  modal(a==='permit'?'确认本书材料权限':'正式受理委托','<h3>'+esc(b.title)+'</h3>'+desc(b.form+' · '+fmt(b.target)+' 字 · '+b.view)+'<div class="body" style="max-height:280px;overflow:auto">'+esc(b.outline)+'</div><hr><p class="callout">'+(a==='permit'?'仅在你有权向已授权的 DeepSeek 官方中国区 Flash、Pro 提交本书材料用于规划、执笔和核验，并接受服务端缓存、日志与留存时确认。仍需单独安排执行。':'正式登记会固定此稿。不会直接生成，不发送学习库标记、笔记或其他稿件。')+'</p>',a==='permit'?'确认本书允许外发':'确认受理',a==='permit'?'release':'submit')
 }
 if(['submit','release','start','sync'].includes(a))await update(a==='submit'?'register':a,{confirmed:true,steps:a==='start'?+$('#steps').value:undefined},'jobs')
 if(a==='pause'){await api(a,{id:b.id});flash('当前步骤完成后不再派发下一步')}
}
document.addEventListener('click',async e=>{
 if(document.body.classList.contains('nav')&&!e.target.closest('aside')){document.body.classList.remove('nav');return}
 const el=e.target.closest('[data-act]');if(!el||el.disabled)return
 el.disabled=true
 try{await click(el.dataset.act,el.dataset.id)}catch(err){flash(err.message)}finally{el.disabled=false}
})
document.addEventListener('change',async e=>{
 const t=e.target
 try{
 if(t.id==='selectBook'){await select(t.value);await go(b.chapters.length?'desk':'plan')}
 if(t.id==='file'&&t.files[0]&&!$('#title').value)$('#title').value=t.files[0].name.replace(/\.txt$/i,'')
 if(t.id==='outlineFile'&&t.files[0])$('#outline').value=await txt(t.files[0])
 if(t.dataset.select==='trace')return trace(+t.dataset.n,+t.value)
 if(t.dataset.select==='chapter'){idx=+t.value;comp=0;review()}
 if(t.dataset.select==='version'){comp=+t.value;review()}
 }catch(e){flash(e.message)}
})
document.addEventListener('keydown',e=>{
 if(e.key==='Enter'&&e.target.id==='query')lookup().catch(e=>flash(e.message))
 if(e.key==='Enter'&&e.target.id==='keyword')find()
 if(e.key==='Escape'&&!pop.open){document.body.classList.remove('nav');if(document.body.classList.contains('reader'))click('reader','')}
})
;(async()=>{await go('home');if(home.books.length)await select(home.books[0].id)})().catch(e=>flash(e.message))
