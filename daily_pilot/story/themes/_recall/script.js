(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const data = JSON.parse($("recall-data").textContent);
  const days = data.days, full = data.mode === "timeline";
  const root = $("recall"), dialog = $("detail");
  const getDay = new Map(days.map(d => [d.day, d]));
  const entries = new Map(), groups = new Map(), people = new Map();
  const labels = {decision:"决定", todo:"待办", carry:"此前待办", done:"办完", note:"片段",
                  person:"人物", question:"要确认", waiting:"等对方", agent:"AI 代办"};
  const tasks = new Set(["todo","carry","done","waiting","agent"]);
  const defs = [["all","全部"],["decision","决定"],["todo","待办"],["done","办完"],["question","要确认"],
                ["waiting","等对方"],["agent","AI 代办"],["person","人物"],["note","片段"]];
  const state = {view:"find",kind:"all",fresh:false,direct:false,oldest:false,cap:10,expanded:new Set()};
  const ns = "dp-clips-v1-" + data.scope;
  const svg = {
    clip:'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 4q0-1 1-1h10q1 0 1 1v17l-6-4-6 4z"/></svg>',
    arrow:'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>'
  };
  function el(tag,cls,value){
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(value!=null)n.textContent=value;
    return n;
  }
  function button(label,cls,run){
    const n=el("button",cls,label);
    n.type="button";n.addEventListener("click",run);return n;
  }
  const norm = s => s.trim().toLowerCase().normalize("NFKC");
  const dayLabel = day => Number(day.slice(5,7))+"月"+Number(day.slice(8))+"日";
  const weekday = day => "周"+"日一二三四五六"[new Date(day+"T12:00:00Z").getUTCDay()];
  const rowType = r => r.kind==="carry"?"todo":r.kind;
  const where = r => [r.time,r.name,r.source!==labels[r.kind]?r.source:"",r.since?("原记于 "+r.since):""].filter(Boolean).join(" · ");
  const keyOf = r => r.group || r.hint || JSON.stringify([r.name||"",r.text]);
  const ledger=data.history?.tasks||{};
  const stateNames={open:"还要做",waiting:"等对方",ai:"交给 AI",maybe:"待核实",done:"已办完",dropped:"已取消"};
  const terminal=st=>st==="done"||st==="dropped";
  const snapshotTime=()=>data.history.asOf.slice(0,16).replace("T"," ");
  const stateLabel=item=>{
    const last=item.changes[item.changes.length-1];
    return item.state==="done"&&last?.by==="auto"?"自动收起":stateNames[item.state];
  };
  const reopened=item=>item.changes.some(c=>terminal(c.from)&&!terminal(c.to));
  const types = new Set();
  for(const d of days){
    d.search=norm([d.title,d.mood,weekday(d)].join(" "));
    for(const name of d.people)people.set(name,(people.get(name)||0)+1);
    for(const r of d.items){
      entries.set(r.id,{d,r});types.add(rowType(r));
      r.search=norm([r.text,r.name,r.source,r.time].filter(Boolean).join(" "));
      if(tasks.has(r.kind)){
        const k=keyOf(r);
        if(!groups.has(k))groups.set(k,[]);
        groups.get(k).push({d,r});
      }
    }
  }
  // Equal wording is a reading hint. Never infer a live status or merge real tasks.
  const trails = [...groups.values()].filter(g=>g[0].d.day!==g[g.length-1].d.day);
  const names=[...people].sort((a,b)=>b[1]-a[1]);
  let clips=new Set(), persistent=true;
  try{
    const saved=JSON.parse(localStorage.getItem(ns)||"[]");
    if(Array.isArray(saved))clips=new Set(saved.filter(id=>entries.has(id)));
  }catch(_){persistent=false;}
  function persist(){
    try{
      if(clips.size)localStorage.setItem(ns,JSON.stringify([...clips]));
      else localStorage.removeItem(ns);
      persistent=true;
    }catch(_){persistent=false;}
    $("clip-count").textContent=clips.size;
    root.querySelectorAll("[data-clip]").forEach(refreshClip);
    $("manual").hidden=true;$("manual").value="";
    $("save-info").textContent=persistent?"只在当前浏览器记住所选条目的标记。原文改动后，可能需要重新选择。":"浏览器没有提供本机存储，关闭页面前请先保存摘录。";
  }
  let messageTimer;
  function toast(message){
    const bar=root.querySelector(".toast");
    bar.textContent=message;bar.hidden=false;
    clearTimeout(messageTimer);
    messageTimer=setTimeout(()=>{bar.hidden=true;},2600);
  }
  function refreshClip(btn){
    const id=btn.dataset.clip, active=clips.has(id),{r,d}=entries.get(id);
    btn.setAttribute("aria-pressed",String(active));
    btn.title=active?"从摘录夹移除":"加入摘录夹";
    btn.setAttribute("aria-label",btn.title+" · "+d.day+" "+labels[r.kind]+" "+r.text);
  }
  function toggleClip(id){
    if(clips.has(id))clips.delete(id);else clips.add(id);
    persist();
    if(state.view==="clips")renderClips();
    if(!dialog.open)toast(!persistent?"当前仅临时保留，请及时导出":clips.has(id)?"已放进摘录夹":"已从摘录夹移除");
  }
  function highlight(parent,value,terms){
    if(!terms.length){parent.textContent=value;return;}
    const needle=terms.slice().sort((a,b)=>b.length-a.length).map(t=>t.replace(/[.*+?^$()|[\]\\]/g,"\\$&")).join("|");
    const regex=new RegExp(needle,"gi");
    let last=0;
    for(const m of value.matchAll(regex)){
      parent.append(value.slice(last,m.index),el("mark","",m[0]));last=m.index+m[0].length;
    }
    parent.append(value.slice(last));
  }
  function href(d,r){
    const target=d.day+".html";
    return r&&r.anchor?target+"#th-"+encodeURIComponent(r.anchor):target;
  }
  function dayLink(d,r){
    const a=el("a","open-day",r&&r.anchor?"定位原项":"打开当天");
    a.href=href(d,r);
    a.insertAdjacentHTML("beforeend",svg.arrow);
    a.setAttribute("aria-label",a.textContent+" "+d.day);
    return a;
  }
  function head(d,terms=[]){
    const box=el("div","day-head");
    if(d.picture){
      const pic=el("img");pic.loading="lazy";pic.alt="";pic.src=d.picture;
      pic.addEventListener("error",()=>pic.remove(),{once:true});box.append(pic);
    }
    const intro=el("div","title"), t=el("h3");
    highlight(t,d.title||"这一天",terms);
    intro.append(el("p","date",[d.day,weekday(d.day),d.mood].filter(Boolean).join(" · ")),t);
    box.append(intro,dayLink(d));return box;
  }
  function entry(d,r,terms=[],mode="normal"){
    const row=el("div","entry "+r.kind),b=el("div","entry-body"),top=el("div","caption");
    const info=el("span");highlight(info,where(r),terms);
    top.append(el("span","tag",labels[r.kind]),info);
    const p=el("p");highlight(p,r.text,terms);
    b.append(top,p);
    if(r.warning)b.append(el("span","warn",r.warning));
    if(mode==="normal" || mode==="compact" || mode==="review"){
      b.append(button("看上下文","context",()=>detail(d,r)));
      const g=tasks.has(r.kind)&&groups.get(keyOf(r));
      if(g&&ledger[r.group]){
        b.append(button("看账本变化 ↗","trace",()=>thread(g)));
      }else if(g&&g[0].d.day!==g[g.length-1].d.day){
        b.append(button("看前后记录 ↗","trace",()=>thread(g)));
      }
    }else if(mode==="thread"||r.anchor)b.append(dayLink(d,r));
    const tools=el("div","row-tools");
    const clip=button("","clip",()=>toggleClip(r.id));
    clip.innerHTML=svg.clip;clip.dataset.clip=r.id;refreshClip(clip);
    tools.append(clip);row.append(b,tools);return row;
  }
  function boxDay(d,items,terms=[],mode="normal"){
    const box=el("article","day-block");box.dataset.day=d.day;
    box.append(head(d,terms));
    const expanded=state.expanded.has(d.day), limit=mode==="normal"&&!expanded?3:items.length;
    for(const r of items.slice(0,limit))box.append(entry(d,r,terms,mode));
    if(items.length>3&&mode==="normal"){
      const expand=button(expanded?"收起多余条目":"再看当天 "+(items.length-3)+" 条","expand",()=>{
        if(expanded)state.expanded.delete(d.day);else state.expanded.add(d.day);
        const next=boxDay(d,items,terms,mode);
        box.replaceWith(next);
        if(expanded)next.querySelector(".expand").focus();
        else{
          const first=next.querySelectorAll(".entry")[3];
          first.tabIndex=-1;first.focus({preventScroll:true});
        }
      });
      expand.setAttribute("aria-expanded",String(expanded));box.append(expand);
    }
    return box;
  }
  function empty(title,desc,action,cb){
    const box=el("div","empty");box.append(el("h3","",title),el("p","",desc));
    if(action)box.append(button(action,"primary",cb));return box;
  }
  function openDialog(title,children){
    $("detail-name").textContent=title;$("inside").replaceChildren(...children);
    if(!dialog.open)dialog.showModal();
    dialog.scrollTop=0;
  }
  function detail(d,r){
    const body=el("div","day-block");
    body.append(head(d));
    let target;
    for(const it of d.items){
      const line=entry(d,it,[],"detail");body.append(line);
      if(r.id===it.id){line.classList.add("target");target=line;}
    }
    const content=[body];
    if(days.length>1)content.unshift(button("拿这一天做对照 →","backline",()=>{dialog.close();pair(d.day);}));
    openDialog("当天的上下文",content);
    requestAnimationFrame(()=>{if(dialog.open&&target)target.scrollIntoView({block:"center"});});
  }
  function historyCard(item,g){
    const section=el("section","panel changes");
    const primary=g[0].r.text,first=g[g.length-1].r.text;
    section.append(el("b","event-pill"+(terminal(item.state)?" closed":""),stateLabel(item)),el("h3","",primary));
    if(first!==primary)section.append(el("p","desc","最早的写法　"+first));
    section.append(el("p","desc","账本快照取于 "+snapshotTime()+"，之后的变化请查原账本。"));
    if(item.gap)section.append(el("p","warn","记录有缺口或与账本不一致，以下只列能读出的变化。"));
    const list=el("ol","moments");
    const begin=el("li");
    begin.append(el("small","",item.start),el("strong","","记下这件事"));
    list.append(begin);
    for(const c of item.changes){
      const li=el("li"),actor={user:"本人",ai:"整理助手",auto:"自动收起"}[c.by]||"";
      const reopen=terminal(c.from)&&!terminal(c.to);
      const move=stateNames[c.from]+" → "+(c.to==="done"&&c.by==="auto"?"自动收起":stateNames[c.to]);
      li.append(el("small","",c.at+(actor?" · "+actor:"")),el("strong","",move));
      if(reopen)li.append(el("b","event-pill","重新打开"));
      list.append(li);
    }
    section.append(list);
    if(!item.changes.length)section.append(el("p","desc","没有可核对的变化记录。"));
    if(item.changes.some(c=>c.by==="auto"))section.append(el("p","desc","自动收起不代表本人确认做完。"));
    return section;
  }
  function ledgerBoard(){
    const box=$("history");
    box.hidden=false;
    const head=el("div","ledger-head");
    const text=el("div");
    text.append(el("span","label","电脑上的私人快照"),el("h2","","后来怎么样了？"));
    const summary=el("p","desc","只看画册里能对上编号的事项。");
    summary.append(el("span","stamp","账本快照　"+snapshotTime()+"　·　重新生成后更新"));
    head.append(text);
    const rows=Object.entries(ledger).filter(([key])=>groups.has(key)).map(([key,item])=>{
      const g=groups.get(key);
      const last=item.changes[item.changes.length-1];
      return {g,item,at:last?last.at:item.start};
    }).sort((a,b)=>b.at.localeCompare(a.at));
    const tabs=el("div","ledger-filters"),list=el("div","ledger-list");
    const choices=[["全部",()=>true],["重新打开过",reopened],["等待和代办",r=>["waiting","ai"].includes(r.state)],
                   ["待核实",r=>r.state==="maybe"||r.gap],["已结束",r=>terminal(r.state)]];
    function paint(i){
      Array.from(tabs.children).forEach((b,j)=>b.setAttribute("aria-pressed",String(i===j)));
      list.replaceChildren();
      const pool=rows.filter(x=>choices[i][1](x.item));
      let n=0;
      const more=button("查看更多","more",()=>{more.remove();append();});
      function append(){
        const end=Math.min(n+6,pool.length);
        for(;n<end;n++){
          const {item,g}=pool[n],row=button("","ledger-item",()=>thread(g));
          const info=el("span","ledger-info");
          const tag=el("b","event-pill",stateLabel(item));
          if(terminal(item.state))tag.classList.add("closed");
          info.append(tag,el("small","","最早 "+item.start+(reopened(item)?" · 重新打开过":"")));
          if(item.gap)info.append(el("small","warn","记录有缺口"));
          row.append(info,el("strong","",g[0].r.text),el("small","",item.changes.length+" 次变化　·　查看经过 →"));
          list.append(row);
        }
        if(n<pool.length)list.append(more);
      }
      append();
    }
    choices.forEach(([label,pred],i)=>{
      const n=rows.filter(({item})=>pred(item)).length;
      const tab=button(label+" "+n,"",()=>paint(i));tab.disabled=!n;tabs.append(tab);
    });
    box.append(head,summary);
    if(!rows.length){
      box.append(el("p","annotation","当前没有能唯一对上的编号。旧记录仍可在下方按原文查找。"));return;
    }
    const fold=button("收起","fold-history",()=>{
      list.hidden=tabs.hidden=!list.hidden;
      fold.textContent=list.hidden?"展开":"收起";fold.setAttribute("aria-expanded",String(!list.hidden));
    });
    fold.setAttribute("aria-expanded","true");head.append(fold);
    box.append(tabs,list);paint(0);
  }
  function thread(g){
    const records=g.slice().reverse();
    const item=ledger[g[0].r.group];
    const children=[];
    if(item)children.push(historyCard(item,g));
    const numbered=g[0].r.group;
    const changes=new Set(g.map(x=>x.r.text)).size>1;
    const desc=numbered?"按账本编号关联"+(changes?"，不同日期的措辞有变化。":"。")+"以下保留当日的写法。":"按待办原文完全相同的记录排列。同名事项可能不同，请回原页确认。";
    children.push(el("p","annotation",desc));
    const first=records[0].d.day,last=records[records.length-1].d.day;
    if(first!==last)children.push(button("对照 "+dayLabel(first)+" 和 "+dayLabel(last)+" →","backline",()=>{dialog.close();pair(first,last);}));
    for(const {d,r} of records){
      const section=el("div","day-block");
      section.append(el("h3","",d.day+" · "+weekday(d.day)),entry(d,r,[],"thread"));children.push(section);
    }
    openDialog(item?"事项变化":"前后记录",children);
  }
  function listTrails(){
    const content=[el("p","annotation","只列出跨天再次出现的待办。未找到后续不代表仍未完成。")];
    for(const g of trails){
      const line=button("","lead-link",()=>thread(g));
      line.append(el("small","",g[g.length-1].d.day+" → "+g[0].d.day+" · "+labels[g[0].r.kind]),document.createTextNode(g[0].r.text));
      content.push(line);
    }
    const panel=el("div","panel");panel.append(...content);
    openDialog("跨天出现的待办",[panel]);
  }
  function personResults(name,direct=true){
    if(dialog.open)dialog.close();
    reset(false);$("person").value=name;state.direct=direct;show("find");
  }
  // The Python projector and assistant command provide one shared evidence index.
  const briefIndex=new Map(Object.entries(data.briefs||{}));
  const briefParts=[
    ["moments","最近提到"],["decisions","定过的事"],
    ["questions","当时要确认"],["waiting","当时等对方"],
    ["tasks","记下的行动"],["done","记为办完"],["agent","交给 AI"]
  ];
  function meeting(name){
    const card=briefIndex.get(name);
    if(!card){personResults(name);return;}
    if(dialog.open)dialog.close();
    const page=$("brief"),top=el("div","brief-head"),heading=el("div","brief-title");
    const who=el("h2","",name);who.tabIndex=-1;
    const sub=el("div");
    sub.append(el("span","label","会前一页"),who);
    heading.append(el("span","portrait",Array.from(name).slice(-1)[0]),sub);
    const stats=el("p","",card.days+" 天有记录　·　最近一次 "+card.last);
    top.append(heading,stats,el("p","desc","仅按署名和明确提及整理。同名可能是不同的人，行动进度请回原页核对。"));
    const actions=el("div","brief-actions"),grid=el("div","brief-grid");
    const visible=()=>[...grid.querySelectorAll("[data-evidence]")].filter(n=>!n.hidden).map(n=>entries.get(n.dataset.evidence));
    const review=button("预览会前摘录","primary",()=>previewMeeting(name,visible()));
    actions.append(review,button("看 "+card.count+" 条原记录 →","all-direct",()=>personResults(name)));
    const chooser=button("← 换一个人","backline",meet);
    page.replaceChildren(chooser,top,actions,grid);
    for(const [key,title] of briefParts){
      const bucket=card.sections[key];
      if(!bucket?.ids.length)continue;
      const box=el("section","panel brief-part");
      box.dataset.part=key;
      box.append(el("h3","",title));
      const lines=bucket.ids.map(id=>{
        const {d,r}=entries.get(id);
        const item=entry(d,r,[], "compact");
        item.querySelector(".caption").prepend(el("b","date",d.day));
        item.dataset.evidence=id;
        return item;
      });
      box.append(...lines);
      if(lines.length>1){
        let raised=false;
        const btn=button("","expand",()=>{raised=!raised;paint();});
        function paint(){
          lines.slice(1).forEach(n=>n.hidden=!raised);
          btn.textContent=raised?"收起":"再看 "+(lines.length-1)+" 条";
          btn.setAttribute("aria-expanded",String(raised));
        }
        paint();box.append(btn);
      }
      grid.append(box);
    }
    review.disabled=!grid.children.length;
    if(review.disabled)grid.append(empty("只记下了名字","没有适合单列的会前片段。可以打开原记录，回看当天发生的事。"));
    page.append(el("p","fine","每类先展示最近一条，展开最多看三条。相同编号的待办只列最后一次明确提及，更多细节可从原记录查看。"));
    show("brief");who.focus({preventScroll:true});
  }
  function previewMeeting(name,refs){
    const intro=el("p","annotation","只保存下面勾选的原文、日期、出处和姓名。请先核对内容，其他书签不会一起带走。");
    const list=el("div","brief-picks"),selected=new Set();
    const save=button("","primary",()=>{
      const sections=refs.filter(({r})=>selected.has(r.id)).map(({d,r})=>({d,items:[r]}));
      if(!sections.length)return;
      readingPage("会前摘录 · "+name,sections,"会前摘录");
    });
    function count(){
      save.textContent="保存 "+selected.size+" 条为阅读页";save.disabled=!selected.size;
    }
    for(const {d,r} of refs){
      const line=el("label"),check=el("input"),body=el("div");
      check.type="checkbox";check.checked=true;selected.add(r.id);
      check.onchange=()=>{if(check.checked)selected.add(r.id);else selected.delete(r.id);count();};
      body.append(el("small","",d.day+" · "+[labels[r.kind],where(r)].filter(Boolean).join(" · ")),el("p","",r.text));
      if(r.warning)body.append(el("span","warn",r.warning));
      line.append(check,body);list.append(line);
    }
    count();
    const bottom=el("div","brief-save");bottom.append(save);
    openDialog("核对会前摘录",[intro,list,bottom]);
  }
  function meet(){
    const intro=el("p","annotation","按人物记录、署名和明确提及查找。同名可能是不同的人，请结合当天记录确认。");
    const input=el("input");input.type="search";input.placeholder="输入名字";input.setAttribute("aria-label","查找人物");
    const list=el("div","contacts");
    function filter(){
      const found=names.filter(([name])=>norm(name).includes(norm(input.value)));
      list.replaceChildren();
      for(const [name,n] of found){
        const b=button("","contact",()=>meeting(name));
        b.append(el("span","portrait",Array.from(name).slice(-1)[0]),el("b","",name),el("small","",n+" 天 ↗"));
        list.append(b);
      }
      if(!found.length)list.append(el("p","fine","没有这个名字，试试回到正文查找。"));
    }
    input.oninput=filter;filter();openDialog("见面前，回看和谁的记录？",[intro,input,list]);input.focus();
  }
  function suggestions(){
    const side=$("side"), hints=$("hints");
    if(!days.length)return;
    hints.append(el("span","","试试"));
    if(trails.length){
      hints.append(button("看后续","",listTrails));
      const box=el("div","panel");
      box.append(el("h3","","后来怎么样了？"),el("p","desc","跨天出现的待办，点开看前后记录。"));
      for(const g of trails.slice(0,3)){
        const item=button("","lead-link",()=>thread(g));
        item.append(el("small","",dayLabel(g[g.length-1].d.day)+" → "+dayLabel(g[0].d.day)+" · "+labels[g[0].r.kind]),document.createTextNode(g[0].r.text));
        box.append(item);
      }
      if(trails.length>3)box.append(button("查看全部 "+trails.length+" 组 →","backline",listTrails));
      side.append(box);
    }
    if(types.has("decision"))hints.append(button("定过什么","",()=>choose("decision",true)));
    if(names.length)hints.append(button("见面前","",meet));
    else if(types.has("todo"))hints.append(button("记过什么待办","",()=>choose("todo",true)));
    if(!hints.querySelector("button"))hints.hidden=true;
    if(names.length){
      const box=el("div","panel"), list=el("div","people-list");
      box.append(el("h3","","一起出现的人"),el("p","desc","按出场天数排，点名字看会前一页。"));
      for(const [name,n] of names.slice(0,9)){
        const b=button(name,"",()=>meeting(name));
        b.append(el("span",""," · "+n+" 天"));list.append(b);
      }
      box.append(list,button("查看所有人 →","backline",meet));side.append(box);
    }
    if(days.length>1){
      const box=el("div","panel");
      box.append(el("h3","","看看两天的变化"),el("p","desc","把两天的决定和待办放在一起读。"),
                 button("去对照 →","backline",()=>pair(days[1].day,days[0].day)));
      side.append(box);
    }
  }
  function parse(raw){
    const words=[],dates=[];
    for(const t of norm(raw).split(/\s+/).filter(Boolean)){
      const m=/^(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})日?$/.exec(t);
      if(m)dates.push((m[1]?m[1]+"-":"")+m[2].padStart(2,"0")+"-"+m[3].padStart(2,"0"));
      else words.push(t);
    }
    return {words,dates};
  }
  const allKinds=defs.filter(([k])=>k==="all"||types.has(k));
  function choose(kind,fromHint=false){
    if(fromHint)reset(false);state.fresh=false;state.kind=kind;update(true);
  }
  function reset(refresh=true){
    for(const id of ["q","person","start","end"])$(id).value="";
    state.kind="all";state.fresh=false;state.direct=false;state.oldest=false;
    if(refresh)update(true);
  }
  function active(name,clear){
    const b=button(name+" ×","",()=>{clear();update(true);});b.setAttribute("aria-label","取消筛选 "+name);$("active").append(b);
  }
  function update(changed=false){
    if(changed){state.cap=10;state.expanded.clear();}
    const {words,dates}=parse($("q").value);
    const start=$("start").value,end=$("end").value,name=$("person").value;
    const reverse=start&&end&&start>end;
    const totals={all:0},hits=[];
    let count=0;
    for(const d of days){
      if((start&&d.day<start)||(end&&d.day>end)||(name&&!d.people.includes(name))||dates.some(t=>!d.day.endsWith(t)))continue;
      const terms=words.filter(w=>!d.search.includes(w));
      const items=[];
      for(const r of d.items){
        if(name&&state.direct&&r.name!==name&&!(r.mentions||[]).includes(name))continue;
        if((state.fresh&&r.kind==="carry")||terms.some(w=>!r.search.includes(w)))continue;
        const k=rowType(r);totals[k]=(totals[k]||0)+1;totals.all++;
        if(state.kind==="all"||state.kind===k)items.push(r);
      }
      if(items.length){count+=items.length;hits.push({d,items});}
    }
    $("clear").hidden=!$("q").value;
    $("sort").textContent=state.oldest?"从晚到早 ↓":"从早到晚 ↑";
    $("sort").hidden=hits.length<2;
    if(state.oldest)hits.reverse();
    for(const btn of $("type-filters").children){
      const k=btn.dataset.kind, n=totals[k]||0;
      btn.querySelector("b").textContent=n;
      btn.setAttribute("aria-pressed",String(state.kind===k));
      btn.setAttribute("aria-label",btn.firstChild.textContent+" "+n+" 条");
    }
    $("active").replaceChildren();
    if(state.fresh)active("不含此前待办",()=>{state.fresh=false;});
    if(name){
      active((state.direct?"提到 · ":"出场 · ")+name,()=>{$("person").value="";state.direct=false;});
      if(briefIndex.has(name))$("active").append(button("会前一页","open-brief",()=>meeting(name)));
      $("active").append(button(state.direct?"看这些天的全部记录":"只看明确提到的条目","",()=>{state.direct=!state.direct;update(true);}));
    }
    if(start||end)active((start||"最早")+" 至 "+(end||"最近"),()=>{$("start").value=$("end").value="";});
    if(count&&(name||words.length)){
      // Text matching a day title is useful for navigation. A topic should only
      // count entries with direct evidence, even when a whole day matched.
      const open=button("按主题复盘 →","topic-open",()=>topic(hits,words,name));
      $("active").append(open);
    }
    if(data.history)$("history").hidden=Boolean(start||end||name||$("q").value||state.kind!=="all");
    $("count").textContent=reverse?"请检查日期":hits.length+" 天 · "+count+" 条记录";
    const list=$("results");list.replaceChildren();
    if(!days.length)list.append(empty("还没有记录","有了第一篇日记，就可以在这里回看。"));
    else if(reverse)list.append(empty("开始日期晚于结束日期","可以交换它们，保留其他筛选。","交换日期",()=>{$("start").value=end;$("end").value=start;update(true);}));
    else if(!count)list.append(empty("没找到这条记录","试试只记得的几个字，或换个时间范围。","清除筛选",()=>reset()));
    for(const {d,items} of hits.slice(0,state.cap))list.append(boxDay(d,items,words));
    $("more").hidden=hits.length<=state.cap;
    $("more").textContent="再看 "+Math.min(10,Math.max(0,hits.length-state.cap))+" 天";
  }
  function topic(hits,words,name){
    const page=$("topic");
    const rows=hits.map(({d,items})=>({d,items:items.filter(r=>
      (!name||r.name===name||(r.mentions||[]).includes(name))&&words.every(w=>r.search.includes(w))
    )})).filter(x=>x.items.length);
    if(!state.oldest)rows.reverse();
    const back=button("← 回到搜索结果","backline",()=>{
      show("find");
      const open=$("active").querySelector(".topic-open");
      if(open){open.focus({preventScroll:true});open.scrollIntoView({block:"center"});}
    });
    const title=el("h2","",[name,$("q").value.trim()].filter(Boolean).join(" · "));
    title.tabIndex=-1;
    const banner=el("div","topic-banner");
    banner.append(el("p","label","主题复盘　/　按日期从早到晚"),title);
    page.replaceChildren(back,banner);
    show("topic");title.focus({preventScroll:true});
    if(!rows.length){
      page.append(empty("没有直接相关的条目","命中的是当天的标题、心情或出场名单。返回搜索页，可以继续查看当天记录。","回到结果",()=>back.click()));
      return;
    }
    const first=rows[0].d.day,last=rows[rows.length-1].d.day;
    const items=rows.flatMap(x=>x.items);
    const action=r=>tasks.has(r.kind)||r.kind==="decision"||r.kind==="question";
    const n=items.filter(action).length;
    const span=first+(last===first?"":" 至 "+last);
    banner.append(el("p","",span+"　·　"+rows.length+" 天 "+items.length+" 条"));
    const controls=el("div","topic-tools");
    const all=button("全部 "+items.length,"",()=>paint(false));
    const focus=button("决定与行动 "+n,"",()=>{if(n)paint(true);});
    const tabs=el("div","ranges");
    tabs.append(all,focus);controls.append(tabs);
    if(!n||n===items.length)tabs.hidden=true;
    const compareDays=el("button","backline","对照首尾两天 →");
    if(first!==last)controls.append(compareDays);
    const stream=el("div","topic-list");
    page.append(el("p","fine","从当前结果里，只取原句、署名或出处能对上的条目。同一个词也可能指向不同的事。"),controls,stream);
    function paint(actions){
      all.setAttribute("aria-pressed",String(!actions));
      focus.setAttribute("aria-pressed",String(actions));
      const shown=actions?rows.map(({d,items})=>({d,items:items.filter(action)})).filter(x=>x.items.length):rows;
      const a=shown[0].d.day,b=shown[shown.length-1].d.day;
      compareDays.hidden=a===b;compareDays.onclick=()=>pair(a,b);
      stream.replaceChildren();
      let idx=0;
      const more=button("继续看","more",()=>{more.remove();append();});
      function append(){
        const end=Math.min(idx+10,shown.length);
        for(;idx<end;idx++)stream.append(boxDay(shown[idx].d,shown[idx].items,words,"compact"));
        if(idx<shown.length){
          more.textContent="继续看 "+Math.min(10,shown.length-idx)+" 天";stream.append(more);
        }
      }
      append();
    }
    paint(false);
  }
  function pair(a,b){
    $("one").value=a;
    $("two").value=b||days.find(d=>d.day!==a).day;
    show("compare");
  }
  function compare(){
    const page=$("comparison"), a=getDay.get($("one").value), b=getDay.get($("two").value);
    page.replaceChildren();
    if(!a||!b||days.length<2){
      page.append(empty("还需要另一天","至少有两篇记录后，再来对照。","返回查找",()=>show("find")));return;
    }
    if(a===b){page.append(empty("选了同一天","换一个日期，或者帮你选相邻的一篇。","选相邻的一天",()=>{
      const i=days.indexOf(a);$("two").value=(days[i+1]||days[i-1]).day;compare();
    }));return;}
    const headers=el("div","compare-line");
    for(const d of [a,b]){
      const card=el("div","day-block");card.append(head(d));headers.append(card);
    }
    page.append(headers);
    const shared=a.people.filter(w=>b.people.includes(w));
    if(shared.length)page.append(el("p","annotation","两天都出现过 · "+shared.join("、")));
    const sharedTasks=new Set(b.items.filter(r=>tasks.has(r.kind)).map(keyOf));
    const repeats=new Set(a.items.filter(r=>tasks.has(r.kind)&&sharedTasks.has(keyOf(r))).map(keyOf));
    if(repeats.size){
      const f=el("div","panel shared");f.append(el("h3","","两天都提到的事"));
      for(const key of repeats){
        const g=groups.get(key);
        const selected=[a,b].map(d=>d.items.find(r=>tasks.has(r.kind)&&keyOf(r)===key));
        const [left,right]=selected;
        const link=button("","lead-link",()=>thread(g));
        link.append(el("small","",dayLabel(a.day)+" "+labels[left.kind]+" → "+dayLabel(b.day)+" "+labels[right.kind]),
                    document.createTextNode((a.day<b.day?right:left).text+" ↗"));
        f.append(link);
      }
      page.append(f);
    }
    for(const [title,kinds] of [["定下的事",["decision"]],["当时的待办",["todo","carry"]],["记录为办完",["done"]],
                                ["还要确认",["question"]],["等待和代办",["waiting","agent"]],["人物",["person"]],["当天片段",["note"]]]){
      const cols=[a,b].map(d=>d.items.filter(r=>kinds.includes(r.kind)));
      if(!cols.some(list=>list.length))continue;
      page.append(el("h3","compare-title",title));
      const grid=el("div","compare-line");
      [a,b].forEach((d,i)=>{
        const card=el("article","day-block");
        card.append(el("p","date",d.day));
        for(const row of cols[i])card.append(entry(d,row,[],"compact"));
        if(!cols[i].length)card.append(el("p","desc","当天没有记到"));
        grid.append(card);
      });
      page.append(grid);
    }
  }
  function chosen(){
    const rows=[];
    for(const d of days.slice().reverse()){
      const items=d.items.filter(r=>clips.has(r.id));
      if(items.length)rows.push({d,items});
    }
    return rows;
  }
  function renderClips(){
    const page=$("saved");
    page.replaceChildren();
    document.querySelector("#recall .export-tools").hidden=!clips.size;
    $("export-note").hidden=!clips.size;
    if(!clips.size){
      page.append(empty("把想留的几句话放在一起","点记录旁的书签，可以跨天摘录。","去找记录",()=>show("find")));return;
    }
    for(const {d,items} of chosen())page.append(boxDay(d,items,[],"compact"));
  }
  function excerpt(markdown){
    // Escape formatting, HTML and Obsidian links in authored text. Only generate links to day pages.
    const safe=s=>markdown?s.replace(/([\\`*_{}[\]()#+.!|~$>\-])/g,"\\$1").replace(/&/g,"&amp;").replace(/</g,"&lt;"):s;
    const title=$("doc-name").value.trim()||"回看摘录";
    const lines=[(markdown?"# ":"")+safe(title),"","以下均为当日记录中的摘录，当前进度请另行核对。"];
    for(const {d,items} of chosen()){
      lines.push("",(markdown?"## ":"")+d.day);
      for(const r of items){
        const origin=[labels[r.kind],where(r),r.warning].filter(Boolean).join(" · ");
        lines.push("",(markdown?"- ":"")+"【"+safe(origin)+"】 "+safe(r.text));
        if(markdown)lines.push("  [查看当天]("+href(d,r).replace(/\(/g,"%28").replace(/\)/g,"%29")+")");
      }
    }
    return lines.join("\n")+"\n";
  }
  async function copy(){
    const note=excerpt(false);
    try{
      await navigator.clipboard.writeText(note);toast("已复制选中的摘录");
    }catch(_){
      const t=$("manual");t.value=note;t.hidden=false;t.focus();t.select();toast("已选中文字，可以手动复制");
    }
  }
  function download(){
    const blob=new Blob([excerpt(true)],{type:"text/markdown;charset=utf-8"});
    saveFile(blob,"md");
    toast("文内链接需与原日页放在同一目录");
  }
  function toTop(){window.scrollTo(0,0);}
  function show(view){
    state.view=view;root.querySelector(".toast").hidden=true;
    $("topic").hidden=view!=="topic";
    $("brief").hidden=view!=="brief";
    for(const btn of root.querySelectorAll("[data-view]")){
      const key=btn.dataset.view;
      $(key).hidden=key!==view;
      btn.setAttribute("aria-pressed",String(key===(view==="topic"||view==="brief"?"find":view)));
    }
    if(view==="review")review();
    if(view==="compare")compare();
    if(view==="clips")renderClips();
    if(view==="find")update();
    toTop();
  }
  function recent(n){
    const last=days[0].day,t=new Date(last+"T12:00:00Z");
    t.setUTCDate(t.getUTCDate()-n+1);
    $("start").value=t.toISOString().slice(0,10);$("end").value=last;update(true);
  }
  function saveFile(blob,ext,base){
    const url=URL.createObjectURL(blob),a=document.createElement("a");
    a.download=(base||("回看摘录-"+chosen()[0].d.day))+"."+ext;a.href=url;
    root.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  function handout(){
    readingPage($("doc-name").value.trim()||"回看摘录",chosen(),"回看摘录");
  }
  function readingPage(title,sections,prefix){
    if(!sections.length)return;
    // New document, not a copy of the app. Unselected rows and all private app state stay behind.
    const doc=document.implementation.createHTMLDocument(title);
    doc.documentElement.lang="zh-CN";
    const view=doc.createElement("meta");view.name="viewport";view.content="width=device-width,initial-scale=1";
    const utf=doc.createElement("meta");utf.setAttribute("charset","utf-8");doc.head.prepend(utf,view);
    const style=doc.createElement("style");
    style.textContent="body{font:17px/1.75 system-ui,sans-serif;color:#21372f;background:#f8f6ef;margin:0 auto;max-width:720px;padding:28px 20px;overflow-wrap:anywhere}h1{line-height:1.35}h2{font-size:19px;color:#185343;margin-top:30px}article{padding:16px 19px;border:1px solid #e2e3d8;border-radius:13px;background:white;margin-bottom:10px;break-inside:avoid}small{color:#54675e}p{margin:5px 0}strong{color:#8a4609}";
    doc.head.append(style);doc.body.append(el("h1","",doc.title),el("small","","当日摘录 · 仅供回查，当时的安排可能已有变化。"));
    let prior="";
    for(const {d,items} of sections){
      if(prior!==d.day)doc.body.append(el("h2","",d.day));
      prior=d.day;
      for(const r of items){
        const node=el("article");
        node.append(el("small","",[labels[r.kind],where(r)].filter(Boolean).join(" · ")),el("p","",r.text));
        if(r.warning)node.append(el("strong","",r.warning));
        doc.body.append(node);
      }
    }
    saveFile(new Blob(["<!doctype html>\n",doc.documentElement.outerHTML],{type:"text/html;charset=utf-8"}),"html",prefix+"-"+sections[0].d.day);
  }
  function shift(day,offset){
    const t=new Date(day+"T12:00:00Z");t.setUTCDate(t.getUTCDate()+offset);
    return t.toISOString().slice(0,10);
  }
  function periodChoice(value){
    for(const b of root.querySelectorAll("[data-period]"))b.setAttribute("aria-pressed",String(b.dataset.period===value));
  }
  function period(value,paint=true){
    const last=days[0].day;
    $("review-from").value=value==="all"?days[days.length-1].day:shift(last,1-Number(value));
    $("review-to").value=last;periodChoice(value);
    if(paint)review();
  }
  function review(){
    const page=$("recap"),from=$("review-from").value,to=$("review-to").value;
    page.replaceChildren();
    if(!days.length){page.append(empty("等第一篇日记","有了记录后，可以自己选一段日子回顾。"));return;}
    if(!from||!to||from>to||to.length!==10||from.length!==10){
      page.append(empty("需要一段有效的日期","请检查起止日期。","回到最近 7 天",()=>period("7")));return;
    }
    const span=1+Math.round((Date.parse(to)-Date.parse(from))/86400000);
    const selected=days.filter(d=>from<=d.day&&d.day<=to);
    if(!selected.length){page.append(empty("这段时间没有可用记录","只统计实际生成的日子。","查看全部",()=>period("all")));return;}
    const tally=selected.flatMap(d=>d.items),people=new Set(selected.flatMap(d=>d.people));
    const count=k=>tally.filter(r=>r.kind===k).length;
    const overview=el("div","panel overview"),title=el("h3","",from+" 至 "+to);
    const coverage=span===selected.length?"所选日期都有记录":(span-selected.length)+" 天没有记录，不能据此判断当天是否有事";
    overview.append(title,el("p","desc",coverage+"。"));
    const tiles=el("div","tiles");
    const stats=[["有记录",selected.length+" / "+span,"all"],["记下决定",count("decision"),"decision"],
      ["当天待办",count("todo"),"todo"],full?["要确认",count("question"),"question"]:["标为办完",count("done"),"done"]];
    for(const [label,n,type] of stats){
      const b=button("","stat",()=>{reset(false);$("start").value=from;$("end").value=to;state.kind=type;state.fresh=type==="todo";show("find");});
      b.disabled=!n;
      b.append(el("b","",n),el("span","",label));tiles.append(b);
    }
    overview.append(tiles);
    const activity=el("div","activity");
    if(span<=62){
      for(let i=0;i<span;i++){
        const iso=shift(from,i),d=getDay.get(iso);
        const cell=button(iso.slice(-2),"",()=>{reset(false);$("q").value=iso;show("find");});
        cell.disabled=!d;cell.title=iso+(d?" · "+d.items.length+" 条":" · 没有记录");
        cell.setAttribute("aria-label",cell.title);if(d)cell.dataset.level=String(Math.min(3,Math.ceil(d.items.length/7)));
        activity.append(cell);
      }
      overview.append(activity,el("p","desc","越深表示留下的条目越多，虚线是没有记录的日期。点日子可回查。"));
    }
    const note=full?"只数原页展示给本人的待办。等对方和 AI 代办另列。":"待办数字只计当天记下的条目，不重复算此前带入的事项。";
    overview.append(el("p","desc","出现过 "+people.size+" 位人物。"+note));
    page.append(overview);
    const onDays=trails.map(g=>g.filter(({d})=>from<=d.day&&d.day<=to)).filter(g=>g.length>1&&g[0].d.day!==g[g.length-1].d.day);
    if(onDays.length){
      const box=el("div","panel follow");
      box.append(el("h3","","这段时间里有后续的事"),el("p","desc","按相同编号或同文线索回查，点开能看到包含区间外的全部记录。"));
      for(const g of onDays){
        const last=g[0],first=g[g.length-1];
        const b=button("","lead-link",()=>thread(groups.get(keyOf(last.r))));
        b.append(el("small","",dayLabel(first.d.day)+" "+labels[first.r.kind]+" → "+dayLabel(last.d.day)+" "+labels[last.r.kind]),document.createTextNode(last.r.text+" ↗"));
        box.append(b);
      }
      page.append(box);
    }
    for(const [heading,kinds] of [["定过的事",["decision"]],["办完的事",["done"]],["记下的待办",["todo"]],["还要核对",["question"]],["等待和代办",["waiting","agent"]]]){
      const lines=selected.flatMap(d=>d.items.filter(r=>kinds.includes(r.kind)).map(r=>({d,r})));
      if(!lines.length)continue;
      const box=el("div","panel review-group"),head=el("h3","",heading+" · "+lines.length);
      box.append(head);
      function paint(limit){
        box.replaceChildren(head);
        for(const {d,r} of lines.slice(0,limit)){
          const item=entry(d,r,[],"review");
          item.querySelector(".caption").prepend(el("b","date",d.day));box.append(item);
        }
        if(lines.length>limit)box.append(button("继续看 "+Math.min(20,lines.length-limit)+" 条","expand",()=>paint(limit+20)));
      }
      paint(4);page.append(box);
    }
  }

  function bind(){
    $("back").querySelector("span").textContent=full?"时间线":"画册";
    $("demo").hidden=!data.demo;
    if(data.history){
      document.title="事项变化 · Daily Pilot";
      ledgerBoard();
    }
    document.documentElement.dataset.skin=data.skin;
    if(full){
      try{document.documentElement.dataset.skin=localStorage.getItem("dp-skin")||data.skin;}catch(_){}
    }
    if(data.hero&&/^assets\/[\w.-]+\/[\w.-]+$/.test(data.hero)){
      root.querySelector(".hero-pic").style.backgroundImage="url("+data.hero+")";
    }else root.querySelector(".hero").classList.add("plain");
    $("span").textContent=days.length?"已记录 "+days.length+" 天 · "+entries.size+" 条":"日常点滴";
    $("boundary").textContent=(full?"只查已整理的时间线条目，不含原始消息、录音与折叠内容。":"只查已生成的画册内容，不含原始消息和录音。")+" 待办显示当时的记录，当前状态请查原账本。";
    for(const [type,label] of allKinds){
      const b=button(label,"",()=>choose(type));
      b.dataset.kind=type;b.append(el("b"));$("type-filters").append(b);
    }
    for(const [name,n] of names)$("person").add(new Option(name+" · "+n+" 天",name));
    if(!names.length)$("person").parentElement.hidden=true;
    for(const d of days){
      for(const select of [$("one"),$("two")])select.add(new Option(d.day,d.day));
    }
    if(days.length>1)$("one").value=days[1].day;else root.querySelector(".pickers").hidden=true;
    for(const id of ["start","end"])$(id).addEventListener("change",()=>update(true));
    $("person").onchange=()=>{state.direct=false;update(true);};
    for(const id of ["one","two"])$(id).addEventListener("change",compare);
    for(const b of root.querySelectorAll("[data-view]"))b.addEventListener("click",()=>show(b.dataset.view));
    $("swap").onclick=()=>pair($("two").value,$("one").value);
    $("filters").onclick=()=>{
      $("limits").hidden=!$("limits").hidden;
      $("filters").setAttribute("aria-expanded",String(!$("limits").hidden));
    };
    $("reset").onclick=()=>reset();
    $("seven").onclick=()=>recent(7);$("month").onclick=()=>recent(30);
    $("q").oninput=e=>{if(!e.isComposing)update(true);};
    $("q").oncompositionend=()=>update(true);
    $("search").onsubmit=e=>{e.preventDefault();update(true);$("q").blur();};
    $("clear").onclick=()=>{$("q").value="";update(true);$("q").focus();};
    $("sort").onclick=()=>{state.oldest=!state.oldest;update(true);};
    $("dismiss").onclick=()=>dialog.close();
    $("more").onclick=()=>{state.cap+=10;update();};
    $("handout").onclick=handout;
    for(const b of root.querySelectorAll("[data-period]"))b.onclick=()=>period(b.dataset.period);
    for(const id of ["review-from","review-to"])$(id).onchange=()=>{periodChoice("");review();};
    if(days.length)period("7",false);else root.querySelector(".period").hidden=true;
    $("download").onclick=download;$("copy").onclick=copy;
    $("doc-name").oninput=()=>{$("manual").hidden=true;$("manual").value="";};
    $("unclip").onclick=()=>{
      if(confirm("清空摘录夹里的 "+clips.size+" 个标记？原记录会保留。")){
        clips.clear();persist();renderClips();toast("已清空摘录夹");
      }
    };
    window.addEventListener("pageshow",ev=>{
      if(!ev.persisted)return;
      try{
        const ids=JSON.parse(localStorage.getItem(ns)||"[]");
        if(persistent&&Array.isArray(ids))clips=new Set(ids.filter(id=>entries.has(id)));
        $("clip-count").textContent=clips.size;
        root.querySelectorAll("[data-clip]").forEach(refreshClip);
        if(state.view==="clips")renderClips();
      }catch(_){}
    });
    if(!days.length){
      $("search").hidden=true;root.querySelector(".modes").hidden=true;
      root.querySelector(".hero h2").textContent="从第一天开始";
    }
    $("clip-count").textContent=clips.size;
    $("save-info").textContent=persistent?"只在当前浏览器记住条目标记。没有改动原记录。":"浏览器没有提供本机存储，关闭页面前请先保存摘录。";
    if(data.history)$("boundary").textContent="电脑上的静态快照。画册原文和账本状态分开显示，变化的具体原因没有写入本页。";
    suggestions();update(true);
  }
  bind();
})();
