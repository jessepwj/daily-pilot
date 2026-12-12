"""fbkit：每个网页都带的「反馈框 + 我的反馈小条 + 已办/已反馈标记」（2026-10-16 加）。

本人 10-16 08:35 要的：反馈在什么页面都要有（日页、总览页、别的页），样式和交法一样（一个框，语音输入一次说完，一次交）；
交的时候要记下是在哪个页面交的，整理时才知道说的是哪些事；已经办了、决定了的事和已经反馈过的事要标出来，别让他以为没反馈、没收到，免得重复反馈。

这里放两样东西（字符串），谁用谁嵌进自己的 <style> 和 <script>：
  CSS  反馈框、我的反馈小条、徽标的样式
  JS   window.TLFB：画反馈框和小条、读 GET /api/status、交反馈（POST /api/feedback，带 page 信息）、给页面上的条目找状态和徽标
用的页面：tl/view.py 的日页和总览页（自包含，file:// 也能打开，只是不能交）；tl/serve.py 对没带它的其他 html 页面在送出时塞一份（inject）。

页面怎么用：
  TLFB.init({type: "day"|"index"|"other", day, base, ctx: ()=>{open, view}, onStatus: ()=>{…}})   画框和小条、读状态；每次状态更新（含 60 秒一次、切回标签页时）调 onStatus
  TLFB.find(kind, text, who, n) → 状态接口里这条的信息 {ledger_id, st, fb}；TLFB.marksHtml(it, {hideSt}) → 徽标 HTML
  TLFB.state 是共享的状态（feedback 这页的反馈、recent 这页最近的、elsewhere 别处来的（会话、飞书、别的页面）、tags、items、pending、refs）；TLFB.postJ / TLFB.toast / TLFB.pageInfo 给页面自己的按钮用
  TLFB.addRef({kind, label, text, thread, n, ledger_id, day})   页面上条目旁边的「引」按钮调它：把 label（形如 〔阿梅约见·待办2：见面时定给阿梅…〕）插进反馈框光标处，
      记进 TLFB.state.refs（同一个 label 不重复记）；交反馈时把 label 还在文字里的那些随 body.refs 一起交（tl/serve.py 清洗后存进 answers.jsonl 的 refs）；交成功后清空 refs。
      草稿（localStorage）只存文字，不存 refs。
"""

# CSS 里 .sb 样式后面的 @media(max-width:640px){.sb{white-space:normal}}（2026-10-17）：窄屏下徽标（「已反馈 … · 已处理 …」）太长要换行，不然撑出屏幕、整个页面能左右拖（总览页、日页都有）；写在这里不写进 CSS，注释会随页面发出去。
CSS = r"""
/* 反馈（宽屏固定在右侧跟着滚动、窄屏收为右下角悬浮轻胶囊，点开弹出流畅底抽屉） */
.fb{padding:16px 18px 14px;margin:4px 0 14px;border:var(--cbw,1px) solid var(--line);border-radius:var(--r,14px);background:var(--card);box-shadow:var(--shadow)}
.fb h3{margin:0 0 4px;font-size:15px;font-weight:800;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;color:var(--ink)}
.fb h3 small{font-weight:400;font-size:12px;color:var(--ink3)}
.fb .fh{margin:10px 0 0;font-size:12px;color:var(--ink3);line-height:1.6}
.fb textarea{display:block;width:100%;min-height:96px;margin-top:8px;resize:vertical;border:1px solid var(--line2,var(--line));border-radius:12px;padding:11px 13px;font:inherit;font-size:15px;line-height:1.6;background:var(--bg2,var(--bg));color:var(--ink)}
.fb textarea::placeholder{color:var(--ink3)}
.fb textarea:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft,rgba(29,78,216,.12));background:var(--card)}
.fb textarea:disabled{opacity:.65}
.fb-row{display:flex;align-items:center;gap:10px;margin-top:10px;flex-wrap:wrap}
.fb-btn{min-width:96px;min-height:42px;padding:0 22px;border:0;border-radius:10px;background:var(--accent);color:var(--accent-ink,#fff);font-size:14.5px;font-weight:700;cursor:pointer;transition:opacity .15s,transform .12s}
.fb-btn:active{transform:scale(.97)}
.fb-btn:disabled{opacity:.42;cursor:default}
.fb-msg{font-size:12.5px;color:var(--ink2);line-height:1.5}
.fb-msg.err{color:var(--bad,#dc2626)}.fb-msg.ok{color:var(--ok,#15803d);font-weight:600}
.fb-off{font-size:12.5px;color:var(--ink2,#525867);line-height:1.65;overflow-wrap:anywhere;margin:2px 0 6px}
.fb-off summary{cursor:pointer;width:fit-content;padding:5px 0;font-weight:600}
.fb-off code{display:block;margin:4px 0;user-select:all;font-size:12px}
.fb-list{margin-top:12px;display:flex;flex-direction:column;gap:8px}
.fb-list:empty{display:none}
.fb-fab{display:none}
.fb-head-x{display:none}
@media(min-width:1100px){
  body.has-fb{padding-right:364px}
  body.has-fb #s-fb{position:fixed;top:16px;right:16px;width:332px;max-height:calc(100vh - 32px);overflow:auto;z-index:60}
  body.has-fb #s-fb .fb{margin:0;box-shadow:var(--shadow-lg,var(--shadow))}
  body.has-fb #s-fb .fb textarea{min-height:150px}
}
.fb-it{padding:9px 12px;border-radius:10px;background:var(--bg2,var(--bg));border:1px solid var(--line);font-size:13.5px;line-height:1.6;cursor:pointer}
.fb-it .tx{white-space:pre-wrap;word-break:break-word;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
.fb-it.open .tx{display:block;-webkit-line-clamp:unset}
.fb-it .mt{margin-top:5px;font-size:11.5px;color:var(--ink3);display:flex;gap:4px 8px;flex-wrap:wrap;align-items:center}
.fb-it .rs{margin-top:4px;font-size:12px;color:var(--ink2);line-height:1.5}
.fb-more{align-self:flex-start;border:1px solid var(--line);background:var(--card);border-radius:999px;padding:4px 13px;font-size:12px;color:var(--ink2);cursor:pointer}
.fb-more:hover{border-color:var(--accent);color:var(--accent)}
.stp{display:inline-block;padding:1px 8px;border-radius:999px;font-weight:600;font-size:11.5px}
.stp.pend{background:var(--warn-soft,rgba(234,88,12,.11));color:var(--warn,#c2410c)}.stp.done{background:var(--ok-soft,rgba(21,128,61,.11));color:var(--ok,#15803d)}
.pgl{display:inline-block;padding:1px 8px;border-radius:999px;background:var(--bg2,var(--bg));color:var(--ink2);font-size:11.5px}
/* 顶部「我的反馈」小条 */
.fbbar{margin:0 0 12px;padding:11px 14px 9px;border:var(--cbw,1px) solid var(--line);border-radius:var(--r,14px);background:var(--card)}
.fbbar.is-compact{padding:7px 12px;margin:0 0 10px;background:var(--bg2,var(--card));box-shadow:none;border-style:dashed}
.fbbar.is-compact .fbbar-h{align-items:center;gap:6px}
.fbbar.is-compact .fbbar-h b{font-size:12.5px;color:var(--ink2)}
.fbbar.is-compact .fb-more{margin-top:4px;padding:2px 10px;font-size:11.5px}
.fbbar-h{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.fbbar-h b{font-size:13.5px;font-weight:800}
.fbbar-h .sm{font-size:12px;color:var(--ink2)}
.fbbar-h .sm.pend{color:var(--warn,#c2410c);font-weight:600}
.fbbar-l{display:flex;flex-direction:column;margin-top:6px}
.fbr{padding:7px 0;border-top:1px solid var(--line);cursor:pointer;font-size:13px;line-height:1.55}
.fbr:first-child{border-top:0}
.fbr-h{display:flex;gap:4px 8px;flex-wrap:wrap;align-items:center;color:var(--ink3);font-size:12px}
.fbr-h time{font-variant-numeric:tabular-nums;color:var(--ink2);font-weight:600}
.fbr-r{color:var(--ink);margin-top:2px}
.rsl{margin:2px 0 0;padding-left:18px}
.rsl li{margin:2px 0;line-height:1.5}
.fb-it .more{font-size:11.5px;color:var(--ink3)}
.fb-it.open .more{display:none}
.fbr-x{display:none;margin-top:6px;padding:8px 10px;border-radius:10px;background:var(--bg2,var(--bg));color:var(--ink2);font-size:12.5px;word-break:break-word}
.fbr.open .fbr-x{display:block}
.fbr-r.fold{color:var(--ink3);cursor:pointer}
.fbr-r.unfold{display:none}
.fbr.open .fbr-r.fold{display:none}
.fbr.open .fbr-r.unfold{display:block}
.fbr-x .q{white-space:pre-wrap}
.fbr-x ul{margin:6px 0 0;padding-left:18px}
.fbr-x h5{margin:6px 0 2px;font-size:11.5px;color:var(--ink3);font-weight:600}
.fbbar .fb-more{margin-top:6px;margin-right:8px}
.fbbar-else{margin-top:8px;padding-top:4px;border-top:1px dashed var(--line)}
.fbbar-else .else-h{font-size:12px;color:var(--ink3);margin:4px 0 0}
.fbpg{margin:0 0 10px;padding:8px 12px;border-radius:12px;background:var(--warn-soft,rgba(234,88,12,.1));color:var(--warn,#c2410c);font-size:12.5px;line-height:1.6}
/* 条目上的徽标 */
.stm{margin:4px 0 2px;display:flex;flex-wrap:wrap;gap:4px 6px;align-items:baseline;font-size:12px;line-height:1.5}
.stm:empty{display:none}
.sb{display:inline-block;padding:1px 8px;border-radius:999px;font-weight:600;font-size:11.5px;white-space:nowrap}
.sb.done{background:var(--ok-soft,rgba(21,128,61,.12));color:var(--ok,#15803d)}
.sb.drop{background:var(--bg2,var(--bg));color:var(--ink3)}
.sb.wait{background:var(--warn-soft,rgba(234,88,12,.12));color:var(--warn,#c2410c)}
.sb.sched{background:var(--accent-soft,rgba(29,78,216,.12));color:var(--accent)}
.sb.fbd{background:var(--ok-soft,rgba(21,128,61,.12));color:var(--ok,#15803d)}
.sb.fbp{background:var(--warn-soft,rgba(234,88,12,.12));color:var(--warn,#c2410c)}
@media(max-width:640px){.sb{white-space:normal}}
.sn{flex:1 1 100%;color:var(--ink2);word-break:break-word}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:95;background:var(--ink);color:var(--card);padding:9px 16px;border-radius:999px;font-size:13px;font-weight:600;line-height:1.5;max-width:88vw;box-shadow:0 10px 28px rgba(0,0,0,.28)}
.toast.err{background:#dc2626;color:#fff}
/* 窄屏（手机）：默认收成右下角极轻悬浮胶囊，彻底不占底屏空间；点开滑出底抽屉 */
@media(max-width:640px){
 body.has-fb{padding-bottom:74px}
 .fb-fab{display:inline-flex;align-items:center;gap:6px;position:fixed;right:14px;bottom:calc(16px + env(safe-area-inset-bottom,0px));z-index:72;height:44px;padding:0 16px;border:var(--cbw,1px) solid var(--line);border-radius:999px;background:var(--ink);color:var(--bg);font-size:13px;font-weight:700;box-shadow:0 10px 26px -6px rgba(0,0,0,.35);cursor:pointer;-webkit-tap-highlight-color:transparent}
 .fb-fab .fbn{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--highlight,#ea580c);color:#fff;font-size:11px;font-weight:800}
 .fb-fab .fbn:empty{display:none}
 body.fb-open .fb-fab{display:none}
 body.has-fb #s-fb{position:fixed;left:0;right:0;bottom:0;z-index:78;visibility:hidden;transform:translateY(110%);transition:transform .24s cubic-bezier(.2,.8,.2,1);pointer-events:none}
 body.has-fb.fb-open #s-fb{visibility:visible;transform:translateY(0);pointer-events:auto}
 body.has-fb #s-fb .fb{margin:0;border:0;border-top:1px solid var(--line);border-radius:22px 22px 0 0;padding:12px 14px calc(14px + env(safe-area-inset-bottom,0px));box-shadow:0 -12px 36px rgba(0,0,0,.22);max-height:74vh;overflow:auto}
 body.has-fb #s-fb .fb .fh,body.has-fb #s-fb .fb .fb-list{display:none}
 body.has-fb #s-fb .fb h3{display:flex;justify-content:space-between;align-items:center;margin:0 0 8px;font-size:14.5px}
 body.has-fb #s-fb .fb h3 small{display:none}
 .fb-head-x{display:inline-flex;align-items:center;justify-content:center;border:0;background:var(--bg2,var(--bg));color:var(--ink2);border-radius:999px;padding:3px 11px;font-size:12px;font-weight:600;cursor:pointer}
 body.has-fb #s-fb .fb textarea{min-height:84px;max-height:34vh;margin-top:0;font-size:16px}
 body.has-fb #s-fb .fb-btn{width:100%;min-height:44px;border-radius:12px;font-size:15px}
 body.has-fb .toast{bottom:calc(72px + env(safe-area-inset-bottom,0px))}
}
"""

# 没有 view.py 的基础样式的页面（送出时塞进去的其他 html）要自带这几个变量和卡片样式
BASE_FALLBACK = r"""
:root{--bg:#fafafa;--bg2:#f3f4f6;--card:#fff;--ink:#0f1115;--ink2:#5e6470;--ink3:#9aa0ac;--line:#e6e8ee;--line2:#d0d5df;--accent:#1d4ed8;--accent-ink:#fff;--accent-soft:rgba(29,78,216,.09);--highlight:#ea580c;--ok:#15803d;--ok-soft:rgba(21,128,61,.1);--warn:#c2410c;--warn-soft:rgba(234,88,12,.1);--bad:#dc2626;--shadow:0 1px 2px rgba(15,17,21,.04);--r:12px;--cbw:1px}
#s-fb,#s-fbbar,#s-fb *,#s-fbbar *{box-sizing:border-box}
#s-fb,#s-fbbar{font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;color:var(--ink);text-align:left}
#s-fb .card,#s-fbbar .card{background:var(--card);border-radius:var(--r);box-shadow:var(--shadow);border:1px solid var(--line)}
#s-fb button,#s-fbbar button{font:inherit}
"""

JS = r"""
(function(){
"use strict";
if(window.TLFB)return;
var CAN=/^https?:$/.test(location.protocol);
var CFG={type:"other",day:"",base:"",ctx:null,onStatus:null};
var S={feedback:[],recent:[],elsewhere:[],items:[],tags:{},pending:{n:0,last_at:""},run:null,refs:[],loaded:false,err:"",showAll:false,barAll:false,elseOpen:false};
var TOASTT=null,POLL=null,BYK={};
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function $(id){return document.getElementById(id);}
function oneLine(s){return String(s==null?"":s).replace(/\s+/g," ").trim();}
function clip(s,n){s=String(s==null?"":s);var a=Array.from(s);return a.length>n?a.slice(0,n).join("")+"…":s;}
function normT(s){return String(s==null?"":s).replace(/[\s!-\/:-@\[-`{-~ -⁯　-〿＀-＠［-｀｛-･]+/g,"").toLowerCase();}
function bgm(s){var t=normT(s),o={},i;for(i=0;i<t.length-1;i++)o[t.substr(i,2)]=1;return o;}
function dice(a,b){var A=bgm(a),B=bgm(b),n=0,na=0,nb=0,k;for(k in A){na++;if(B[k])n++;}for(k in B)nb++;return na&&nb?2*n/(na+nb):0;}
function toast(msg,err){
  var el=$("toast");if(!el){el=document.createElement("div");el.id="toast";document.body.appendChild(el);}
  el.className="toast"+(err?" err":"");el.textContent=msg;el.hidden=false;
  clearTimeout(TOASTT);TOASTT=setTimeout(function(){el.hidden=true;},err?5000:2200);
}
function postJ(url,body,cb){
  fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}).then(function(r){
    return r.json().catch(function(){return {ok:false,error:"服务返回的不是 JSON（"+r.status+"）"};});
  }).then(function(j){cb(j&&j.ok?null:((j&&j.error)||"没成功"),j);}).catch(function(e){cb("连不上服务（"+((e&&e.message)||e)+"）",null);});
}
/* 交反馈时一起记下的「在哪个页面交的」：页面类型、路径、日页的日期、地址里的 #片段、页面上展开的区块、当时看到哪一块 */
function pageInfo(){
  var o={type:CFG.type,path:location.pathname||"",day:CFG.type==="day"?CFG.day:"",hash:location.hash||"",open:[],view:""};
  if(/GlasscamApp\//.test(navigator.userAgent||""))o.via="app";      /* 手机 App「时间线」标签的 WebView（User-Agent 带 GlasscamApp/），记下反馈是从 App 交的 */
  try{var c=CFG.ctx?CFG.ctx():null;if(c){o.open=(c.open||[]).slice(0,12);o.view=c.view||"";}}catch(e){}
  return o;
}
function draftKey(){return "tl-fb-draft-"+(CFG.type==="day"?CFG.day:CFG.type==="index"?"index":"other-"+location.pathname);}
function saveDraft(v){try{if(v)localStorage.setItem(draftKey(),v);else localStorage.removeItem(draftKey());}catch(e){}}
/* 窄屏输入栏：一行起步、按内容长高（最高 40% 屏）；宽屏不动 */
function fit(){
  var ta=$("fb-text");if(!ta)return;
  var narrow=window.matchMedia&&window.matchMedia("(max-width:640px)").matches;
  if(ta.getAttribute("data-ph")==null)ta.setAttribute("data-ph",ta.placeholder||"");
  ta.placeholder=narrow&&CAN?"哪些办了、哪些不对、补充什么":ta.getAttribute("data-ph");   /* 输入栏只有一行，提示语要短 */
  if(!narrow){ta.style.height="";return;}
  ta.style.height="44px";
  ta.style.height=Math.max(44,Math.min(ta.scrollHeight+2,Math.round(window.innerHeight*0.4)))+"px";
}
function setFbh(){
  var box=$("s-fb"),c=box&&box.firstElementChild;
  document.documentElement.style.setProperty("--fbh",(c&&c.getBoundingClientRect?Math.ceil(c.getBoundingClientRect().height):64)+"px");
}
function setFbMsg(t,cls){var m=$("fb-msg");if(m){m.textContent=t||"";m.className="fb-msg"+(cls?" "+cls:"");}}
function pgLabel(f){return (f.page&&f.page.label)||"";}
/* 处理结果：一件一句完整的话，全部列出来（本人 10-16：缩短可以，但不能「…」截断、不能只报条数，过后回来看要看得懂） */
function resHtml(f){var ls=(f.result_lines&&f.result_lines.length)?f.result_lines:(f.result?[f.result]:[]);
  return ls.length>1?'<ul class="rsl">'+ls.map(function(t){return '<li>'+esc(t)+'</li>';}).join("")+'</ul>':esc(ls[0]||"");}
function chip(f){
  return f.state==="processed"?'<span class="stp done">已处理'+(f.done_at?' '+esc(f.done_at):'')+'</span>':'<span class="stp pend">已收到，下次整理时处理</span>';
}

/* ---------- 反馈框里这一页的反馈（最近 3 条，点一条展开原话） ---------- */
function renderBoxList(){
  var el=$("fb-list");if(!el)return;
  if(!CAN){el.innerHTML="";return;}
  if(S.err){el.innerHTML='<div class="fb-msg err">'+esc(S.err)+'</div>';return;}
  if(!S.loaded){el.innerHTML='<div class="fb-msg">正在读你说过的…</div>';return;}
  if(!S.feedback.length){el.innerHTML='<div class="fb-msg">'+(CFG.type==="day"?"这一天":"这一页")+'还没说过什么</div>';return;}
  var rows=S.showAll?S.feedback:S.feedback.slice(0,3);
  el.innerHTML=rows.map(function(f){
    return '<div class="fb-it"><div class="tx">'+esc(f.text)+'</div>'+(Array.from(String(f.text||"")).length>110?'<div class="more">（只显示了前 4 行，点一下看你的全文）</div>':'')+'<div class="mt"><span>'+esc(f.at_short||f.at)+'</span>'+(pgLabel(f)?'<span class="pgl">'+esc(pgLabel(f))+'</span>':'')+chip(f)+'</div>'+
      (f.state==="processed"&&f.result?'<div class="rs">'+resHtml(f)+'</div>':'')+'</div>';
  }).join("")+(!S.showAll&&S.feedback.length>3?'<button type="button" class="fb-more" data-fbmore="1">更早的 '+(S.feedback.length-3)+' 条</button>':'');
}

/* ---------- 顶部「我的反馈」小条 ---------- */
/* 顶部小条：最新那条的处理结果直接列出来；更早的只写一行「已处理，点开看处理结果（N 件）」，点开才列全（本人 10-16：信息量太大看不下去；不截断，点开就是全文） */
function barRow(f,i){
  return '<div class="fbr" data-fid="'+esc(f.id)+'"><div class="fbr-h"><time>'+esc(f.at_short||f.at)+'</time>'+(pgLabel(f)?'<span class="pgl">来自 '+esc(pgLabel(f))+'</span>':'')+chip(f)+'</div>'+
    (f.state==="processed"?(i===0?'<div class="fbr-r">'+resHtml(f)+'</div>':'<div class="fbr-r fold">已处理，点开看处理结果（'+((f.result_lines&&f.result_lines.length)||1)+' 件）</div><div class="fbr-r unfold">'+resHtml(f)+'</div>'):'')+'<div class="fbr-x"><h5>你的原话</h5><div class="q">'+esc(f.text)+'</div></div></div>';
}
function renderBar(){
  var el=$("s-fbbar");if(!el)return;
  if(!CAN){el.innerHTML="";return;}
  if(S.err){el.innerHTML='<div class="card fbbar"><div class="fbbar-h"><b>我说过的</b><span class="sm">读不到状态（'+esc(S.err)+'）</span></div></div>';return;}
  if(!S.loaded){el.innerHTML="";return;}
  /* 这一页自己的反馈（在这个页面交的）；会话里说的、飞书回复、别的页面交的单列在「别处来的反馈」里折叠着，不混在一起（本人 10-17），也不丢 */
  var all=S.recent||[],rows=S.barAll?all:all.slice(0,3),np=all.filter(function(f){return f.state!=="processed";}).length,ex=S.elsewhere||[];
  var sm=!all.length?"这一页还没说过什么。":(np?'<span class="sm pend">'+np+' 条已收到，等下次整理处理（不用重复交，要补充直接再交一条）</span>':'<span class="sm">这一页 '+all.length+' 条都已处理</span>');
  el.innerHTML='<div class="card fbbar'+(!all.length?' is-compact':'')+'"><div class="fbbar-h"><b>我说过的</b>'+(all.length?sm:'<span class="sm">'+sm+'</span>')+'</div>'+
    (rows.length?'<div class="fbbar-l">'+rows.map(barRow).join("")+'</div>':"")+
    (!S.barAll&&all.length>3?'<button type="button" class="fb-more" data-barmore="1">再看 '+(all.length-3)+' 条</button>':"")+
    (ex.length?'<button type="button" class="fb-more" data-elsemore="1">'+(S.elseOpen?'收起在别处说的':'在别处说的 '+ex.length+' 条（会话、飞书、别的页面）')+'</button>':"")+
    (ex.length&&S.elseOpen?'<div class="fbbar-else"><div class="else-h">这些不是在这一页交的，只是和这一页有关或是最近说的，列在这里免得你以为没收到</div><div class="fbbar-l">'+ex.map(function(f){return barRow(f,1);}).join("")+'</div></div>':"")+'</div>';
}

/* ---------- 引用：页面上条目旁边的「引」按钮把一串 label 插进反馈框光标处（还是一个框、一次说完，语音输入照常） ---------- */
function cutN(s,n){return Array.from(String(s==null?"":s)).slice(0,n).join("");}
function syncFab(){
  var f=$("fb-fab");if(!f)return;
  var n=f.querySelector(".fbn"),ta=$("fb-text");
  if(n)n.textContent=S.refs.length?String(S.refs.length):(ta&&ta.value.trim()?"1":"");
}
function openDrawer(on){
  document.body.classList.toggle("fb-open",!!on);
  var fab=$("fb-fab");
  if(fab){fab.setAttribute("aria-expanded",String(!!on));if(!on)fab.focus({preventScroll:true});}
  if(on){var ta=$("fb-text");if(ta&&!ta.disabled)try{ta.focus({preventScroll:true});}catch(x){}}
}
function addRef(ref){
  ref=ref||{};
  var label=oneLine(ref.label),ta=$("fb-text");
  if(!label||!CAN||!ta||ta.disabled)return false;
  var v=ta.value,inText=v.indexOf(label)>=0;
  var s=typeof ta.selectionStart==="number"?ta.selectionStart:v.length,e=typeof ta.selectionEnd==="number"?ta.selectionEnd:s;      /* 先读光标（focus 之前），再把焦点还给文本框 */
  if(!S.refs.some(function(r){return r.label===label;}))
    S.refs.push({kind:cutN(oneLine(ref.kind),20),label:label,text:cutN(oneLine(ref.text),120),thread:cutN(oneLine(ref.thread),80),n:+ref.n>0?Math.floor(+ref.n):0,ledger_id:cutN(ref.ledger_id,80),day:cutN(ref.day,10)});
  if(window.matchMedia&&window.matchMedia("(max-width:640px)").matches)openDrawer(true);
  try{ta.focus({preventScroll:true});}catch(x){ta.focus();}
  if(inText){toast("这一条已经引用在框里了");return true;}      /* 连点两下、或已经引过：不重复插 */
  var pre=v.slice(0,s),post=v.slice(e),ins=(pre&&!/\s$/.test(pre)?" ":"")+label+(post&&/^\s/.test(post)?"":" "),pos=pre.length+ins.length;
  ta.value=pre+ins+post;
  try{ta.setSelectionRange(pos,pos);}catch(x){}
  if(pos>=ta.value.length)ta.scrollTop=ta.scrollHeight;
  syncFab();
  try{ta.dispatchEvent(new Event("input",{bubbles:true}));}catch(x){var ev=document.createEvent("Event");ev.initEvent("input",true,false);ta.dispatchEvent(ev);}      /* 存草稿、窄屏长高 */
  return true;
}
/* 交的时候带上的引用：label 还在最终文字里的才带（本人删掉的不算），最多 30 条，每条 text 截 120 字；整个请求体别超过服务端的 64KB（超了就从后面丢引用，反馈本身一定要交得上） */
function refsFor(v){
  var out=S.refs.filter(function(r){return v.indexOf(r.label)>=0;}).slice(0,30).map(function(r){
    var o={kind:r.kind,label:r.label,text:cutN(r.text,120),thread:r.thread};if(r.n>0)o.n=r.n;if(r.ledger_id)o.ledger_id=r.ledger_id;return o;});
  return out;
}
function bodyBytes(b){var j=JSON.stringify(b);try{return new Blob([j]).size;}catch(x){return j.length*3;}}

/* ---------- 交 ---------- */
function sendFb(){
  var ta=$("fb-text"),btn=$("fb-send"),v=ta.value.trim();
  if(!v){setFbMsg("先说点什么再交","err");return;}
  btn.disabled=true;setFbMsg("正在交…","");
  var body={text:v,page:pageInfo()};if(CFG.type==="day")body.day=CFG.day;
  var rs=refsFor(v);if(rs.length){body.refs=rs;while(rs.length&&bodyBytes(body)>56000)rs.pop();if(!rs.length)delete body.refs;}
  postJ("/api/feedback",body,function(err,j){
    btn.disabled=false;
    if(err){setFbMsg("没交上："+err+"。文字还在框里，没丢。","err");return;}
    ta.value="";saveDraft("");S.refs=[];fit();syncFab();openDrawer(false);
    var row=j.row||{id:j.id,at:j.time||"",at_short:String(j.time||"").slice(11),text:v,state:"received",result:"已收到，下次整理时处理",done_at:"",page:{label:""},touched:[]};
    if(!j.duplicate){S.feedback.unshift(row);S.recent.unshift(row);}
    S.loaded=true;S.err="";
    renderBoxList();renderBar();setFbMsg("已收到 "+(row.at_short||"")+"，下次整理时处理。页面顶部「我说过的」能看到处理进度","ok");
    toast("记下了 ✓");
    load();
  });
}

/* ---------- 画框和小条 ---------- */
function ensureBox(){
  var box=$("s-fb"),bar=$("s-fbbar");
  if(!box||!bar){
    var host=document.querySelector(".wrap")||document.body;
    if(!bar){bar=document.createElement("div");bar.id="s-fbbar";}
    if(!box){box=document.createElement("div");box.id="s-fb";}
    var first=host.firstElementChild;
    host.insertBefore(bar,first);host.insertBefore(box,first);
  }
  return box;
}
function buildBox(){
  var el=ensureBox();
  // A saved page has no feedback endpoint. Don't reserve an input rail on
  // desktop or an inaccessible, permanently closed drawer on phones.
  if(!CAN){
    var url=(CFG.base||"http://127.0.0.1:8765")+(CFG.type==="day"?"/"+CFG.day+".html":CFG.type==="index"?"/index.html":"");
    el.innerHTML='<details class="fb-off"><summary>只读 · 如何补充？</summary>'+
      '从正在运行的 Daily Pilot 打开这个地址，就能用「说一句」补充或纠正内容。<code>'+esc(url)+'</code></details>';
    return;
  }
  document.body.classList.add("has-fb");
  var hint=(CFG.type==="day"?'<p class="fh">待办旁边的小按钮也可以直接标：已办 / 不用做了 / 还在等 / 写一句。每件事、每条旁边的小「引」能把它引用到这个框里，接着说你的意见就行</p>':(CFG.type==="index"?'<p class="fh">在总览页说的，会连同这页上的待办一起记下，整理时能对上你说的是哪几条。</p>':'<p class="fh">在这页说的，会记下是在哪个页面说的。</p>'));
  el.innerHTML='<div class="card fb"><h3><span>说一句 <small>补充遗漏，或告诉我哪里记错了</small></span><button type="button" class="fb-head-x" id="fb-close">收起</button></h3>'+
    '<textarea id="fb-text" rows="5" aria-label="补充或纠正记录" placeholder="打字或用语音输入，下一次整理时会一起看。" autocomplete="off"></textarea>'+
    '<div class="fb-row"><button type="button" id="fb-send" class="fb-btn">提交补充</button><span id="fb-msg" class="fb-msg" role="status"></span></div>'+hint+'<div id="fb-list" class="fb-list"></div></div>';
  if(!$("fb-fab")){
    var fab=document.createElement("button");fab.type="button";fab.id="fb-fab";fab.className="fb-fab";
    fab.setAttribute("aria-controls","s-fb");fab.setAttribute("aria-expanded","false");
    el.addEventListener("keydown",function(e){
      if(e.key==="Escape"&&!e.isComposing&&document.body.classList.contains("fb-open"))openDrawer(false);
    });
    fab.innerHTML='<span>🎙️ 说一句</span><span class="fbn"></span>';
    fab.addEventListener("click",function(){openDrawer(true);});
    document.body.appendChild(fab);
  }
  var cl=$("fb-close");if(cl)cl.addEventListener("click",function(){openDrawer(false);});
  var ta=$("fb-text");
  try{var dv=localStorage.getItem(draftKey());if(dv)ta.value=dv;}catch(e){}
  ta.addEventListener("input",function(){saveDraft(ta.value);fit();syncFab();if($("fb-msg").className.indexOf("ok")>=0)setFbMsg("");});
  fit();setFbh();syncFab();
  window.addEventListener("resize",function(){fit();setFbh();});
  if(window.ResizeObserver&&el.firstElementChild)new ResizeObserver(setFbh).observe(el.firstElementChild);
  $("fb-send").addEventListener("click",sendFb);
  el.addEventListener("click",function(ev){
    if(ev.target.closest&&ev.target.closest("[data-fbmore]")){S.showAll=true;renderBoxList();return;}
    var it=ev.target.closest?ev.target.closest(".fb-it"):null;if(it)it.classList.toggle("open");});
  renderBoxList();
  var bar=$("s-fbbar");
  if(bar)bar.addEventListener("click",function(ev){
    if(ev.target.closest&&ev.target.closest("[data-barmore]")){S.barAll=true;renderBar();return;}
    if(ev.target.closest&&ev.target.closest("[data-elsemore]")){S.elseOpen=!S.elseOpen;renderBar();return;}
    var r=ev.target.closest?ev.target.closest(".fbr"):null;if(r)r.classList.toggle("open");});
}

/* ---------- 读状态 ---------- */
function itemKey(kind,text,who){
  var t=oneLine((kind==="待办"&&who&&who!=="本人"?who+"：":"")+(text==null?"":text));
  return clip(t,90);
}
function reindex(){
  BYK={};
  S.items.forEach(function(it){var k=it.kind+"|"+it.text;(BYK[k]=BYK[k]||[]).push(it);});
}
/* 页面上的一条（待办 / 决定 / 问题）→ 状态接口里的同一条：先按总览页的序号，再按文字完全一样，再按去掉标点后一样，最后文字很像（≥0.8）。找不到返回 null */
function find(kind,text,who,n){
  var key=itemKey(kind,text,who),hit;
  if(n&&S.items[n-1]&&S.items[n-1].kind===kind&&S.items[n-1].text===key)return S.items[n-1];
  hit=BYK[kind+"|"+key];
  if(hit&&hit.length)return hit[0];
  var nk=normT(key),i,it,best=null,bs=0,sc;
  for(i=0;i<S.items.length;i++){
    it=S.items[i];if(it.kind!==kind)continue;
    if(normT(it.text)===nk)return it;
    sc=dice(key,it.text);if(sc>bs){bs=sc;best=it;}
  }
  return bs>=0.8?best:null;
}
function marksHtml(it,opt){
  if(!it)return "";
  var h="",st=it.st,fb=it.fb||[],notes=[];
  if(st&&!(opt&&opt.hideSt)){
    h+='<span class="sb '+esc(st.tone)+'">'+esc(st.label)+(st.at?' · '+esc(st.at):'')+'</span>';
    var sn=String(st.note||"").slice(0,20);      /* 账本里最后一笔多半就是反馈处理时写的那句，反馈标记里已经有了就不写两遍 */
    if(st.note&&!fb.some(function(m){return m.text&&sn&&m.text.indexOf(sn)>=0;}))notes.push(st.note);
  }
  fb.forEach(function(m){
    h+='<span class="sb '+(m.state==="processed"?'fbd':'fbp')+'">说过了 '+esc(m.at)+(m.state==="processed"?' · 已处理 '+esc(m.done_at):' · 已收到，下次整理处理')+'</span>';
    if(m.text)notes.push(m.text);
  });
  return h+notes.map(function(t){return '<span class="sn">'+esc(t)+'</span>';}).join("");
}
function fire(){try{if(CFG.onStatus)CFG.onStatus(S);}catch(e){if(window.console)console.error(e);}}
function load(cb){
  if(!CAN){if(cb)cb();return;}
  var q=CFG.type==="day"?"day="+encodeURIComponent(CFG.day):"page="+encodeURIComponent(CFG.type);
  fetch("/api/status?"+q,{cache:"no-store"}).then(function(r){return r.json();}).then(function(j){
    if(!j||!j.ok)throw new Error((j&&j.error)||"读取失败");
    S.feedback=j.feedback||[];S.recent=j.recent||[];S.elsewhere=j.elsewhere||[];S.items=j.items||[];S.tags=j.tags||{};S.pending=j.pending_page||{n:0,last_at:""};S.run=j.run||null;
    S.loaded=true;S.err="";reindex();
  }).catch(function(e){S.err="读不到你说过的："+((e&&e.message)||e)+"（服务没开？看日志目录里的 tl-serve.log）";}).then(function(){
    renderBoxList();renderBar();fire();if(cb)cb();
  });
}
/* 本页有反馈已收到、还没整理：在条目上没法知道指的哪几条，所以在列表上方提醒一句（pageNote 返回这句话的文字，页面把它放到合适的位置；没有要提醒的返回空） */
function pageNote(){
  if(!S.pending||!S.pending.n)return "";
  return "这一页你说过 "+S.pending.n+" 条（最近 "+S.pending.last_at+"），已收到，下次整理时处理；整理之前，下面条目的状态还没按它改。不用重复交。";
}

function init(cfg){
  CFG=Object.assign(CFG,cfg||{});
  S.type=CFG.type;
  buildBox();
  load();
  if(CAN){
    document.addEventListener("visibilitychange",function(){if(!document.hidden)load();});
    clearInterval(POLL);POLL=setInterval(function(){if(!document.hidden)load();},60000);
  }
}
window.TLFB={init:init,load:load,find:find,marksHtml:marksHtml,pageNote:pageNote,state:S,postJ:postJ,toast:toast,pageInfo:pageInfo,esc:esc,CAN:CAN,itemKey:itemKey,dice:dice,normT:normT,addRef:addRef};
})();
"""


def snippet(base=""):
    """给没带反馈框的其他 html 页面：送出时塞到 </body> 前的一段（样式 + 脚本 + 启动）。"""
    import json
    return ('<style id="tl-fb-css">' + BASE_FALLBACK + CSS + '</style><script id="tl-fb-kit">' + JS + '</script>'
            '<script>TLFB.init({type:"other",base:' + json.dumps(base) + '});</script>')
