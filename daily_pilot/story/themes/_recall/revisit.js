  // Manual links, local to this archive. Search is deliberately separate from selecting evidence.
  const decisions=new Map();
  const decisionsKey="dp-revisit-v1-"+data.scope;
  let decisionStorage=true,pendingLinks=[],syncCurrentDecision;
  function readDecisions(){
    if(!decisionStorage)return;
    try{
      const saved=JSON.parse(localStorage.getItem(decisionsKey)||"[]");
      if(!Array.isArray(saved))throw new Error("Bad link list");
      pendingLinks=[];decisions.clear();
      for(const pair of saved){
        if(!Array.isArray(pair))continue;
        const [seed,ids]=pair;
        if(!reference(seed)||!Array.isArray(ids))continue;
        const known=entries.get(seed)?.r.kind==="decision";
        const picks=new Set(),missing=new Set();
        for(const id of ids){
          if(!reference(id)||id===seed)continue;
          if(known&&entries.has(id))picks.add(id);else missing.add(id);
        }
        if(missing.size)pendingLinks.push([seed,[...missing]]);
        if(picks.size)decisions.set(seed,new Set([...(decisions.get(seed)||[]),...picks]));
      }
    }catch(_){decisionStorage=false;}
  }
  readDecisions();
  function decisionLabel(id){
    return decisions.has(id)?"查复盘 · "+decisions.get(id).size:"复盘决定";
  }
  function flushDecisions(){
    if(decisionStorage){
      try{
        const pairs=[...decisions].map(([key,ids])=>[key,[...ids]]).concat(pendingLinks);
        if(pairs.length)localStorage.setItem(decisionsKey,JSON.stringify(pairs));
        else localStorage.removeItem(decisionsKey);
      }catch(_){decisionStorage=false;}
    }
    for(const b of root.querySelectorAll("[data-revisit]"))b.textContent=decisionLabel(b.dataset.revisit);
    refreshShelf();
  }
  function writeDecisions(seed,picks){
    if(picks.size)decisions.set(seed,new Set(picks));
    else decisions.delete(seed);
    flushDecisions();
  }
  function refreshShelf(){
    const shelf=$("revisit-shelf");
    shelf.hidden=!decisions.size;
    shelf.replaceChildren();
    if(!decisions.size)return;
    const open=button("已整理的决定复盘 · "+decisions.size+" →","",()=>{
      const body=el("div","panel");
      body.append(el("p","desc","只在这个浏览器保存条目标记，原句改动后可能需要重选。"));
      const list=[...decisions].map(([key,ids])=>({...entries.get(key),n:ids.size})).sort((a,b)=>b.d.day.localeCompare(a.d.day));
      for(const {d,r,n} of list){
        const item=button("","lead-link",()=>{dialog.close();revisit(d,r);});
        item.append(el("small","",d.day+" · 自选 "+n+" 条"),document.createTextNode(r.text));
        body.append(item);
      }
      openDialog("我的决定复盘",[body]);
    });
    shelf.append(open);
  }
  function revisit(d,r,returnY){
    const page=$("revisit");page.dataset.seed=r.id;
    const prev=state.view,scroll=Number.isFinite(returnY)?returnY:window.scrollY,focus=document.activeElement;
    page.dataset.origin=prev;page.dataset.returnY=String(scroll);
    const picks=new Set(decisions.get(r.id)||[]);
    const origin=el("article","decision-origin");
    const heading=el("h2","",r.text);heading.tabIndex=-1;
    origin.append(el("small","",d.day+"　/　当时的决定"),heading);
    if(r.warning)origin.append(el("span","warn",r.warning));
    origin.append(button("看当天上下文","context",()=>detail(d,r)));
    const back=button("← 回到原处","backline",()=>{
      show(prev==="revisit"?"find":prev);
      if(focus?.isConnected)focus.focus({preventScroll:true});
      window.scrollTo(0,scroll);
    });
    const guide=el("p","desc","用几个关键词找线索。只有你点过「关联」的记录会进入复盘。");
    const toolbar=el("div","decision-tools");
    const inspect=button("","primary",preview);
    const reset=button("清空关联","",()=>{
      if(confirm("移除这次复盘选中的关联？日记、决定和摘录夹都会保留。")){
        const seen=new Set(picks);
        readDecisions();picks.clear();
        for(const id of decisions.get(r.id)||[])if(!seen.has(id))picks.add(id);
        writeDecisions(r.id,picks);refresh();
      }
    });
    const hint=el("p","warn","当前只能临时保留，请在离开前保存阅读页。");
    toolbar.append(inspect,reset);
    const query=el("input");
    query.type="search";query.placeholder="搜相关的原话或人名";query.maxLength=150;query.autocomplete="off";
    query.setAttribute("aria-label","查找与这个决定有关的记录");
    const phases=el("div","ranges"),choices=[["after","之后"],["same","当天"],["before","之前"]];
    let scope=days[0].day>d.day?"after":"same";
    const find=el("section","decision-find"),list=el("div","decision-list"),count=el("p","desc");
    count.setAttribute("role","status");
    for(const [key,label] of choices){
      const item=button(label,"",()=>{scope=key;paint();});
      item.dataset.phase=key;phases.append(item);
    }
    const filterBox=el("div","decision-search");
    filterBox.append(phases,query);
    find.append(guide,filterBox,count,list);
    page.replaceChildren(back,origin,toolbar,hint,find);
    function refresh(){
      inspect.textContent=picks.size?"查看复盘 · "+picks.size+" 条关联":"请选择关联记录";
      inspect.disabled=reset.disabled=!picks.size;
      hint.hidden=decisionStorage;
      for(const b of list.querySelectorAll("[data-link]")){
        const selected=picks.has(b.dataset.link);
        b.setAttribute("aria-pressed",String(selected));
        b.textContent=selected?"已关联":"＋ 关联";
      }
    }
    syncCurrentDecision=()=>{
      const next=decisions.get(r.id)||new Set();
      if(next.size===picks.size&&[...picks].every(id=>next.has(id)))return;
      picks.clear();
      for(const id of next)picks.add(id);
      refresh();
      if(dialog.open&&dialog.querySelector(".revisit-picked")){
        dialog.close();toast("关联有变化，请重新预览后保存。");
      }
    };
    function toggle(id){
      const wasChosen=picks.has(id);
      if(decisionStorage){
        readDecisions();
        picks.clear();
        for(const key of decisions.get(r.id)||[])picks.add(key);
      }
      if(wasChosen)picks.delete(id);else picks.add(id);
      writeDecisions(r.id,picks);
      refresh();
    }
    function preview(){
      const refs=[{d,r},...[...picks].map(id=>entries.get(id))];
      refs.sort((a,b)=>a.d.day.localeCompare(b.d.day));
      const desc=el("p","annotation","按日期排列。先后顺序不能证明因果，分享前请核对原文。");
      const body=el("div","revisit-picked"),output=[];
      const controls=el("div","brief-save");
      for(const ref of refs){
        const seed=ref.r.id===r.id;
        const phase=seed?"当时的决定":ref.d.day===d.day?"当天其他记录":ref.d.day<d.day?"此前的记录":"后来的记录";
        const node=el("article",seed?"selected-seed":"");
        node.append(el("small","",phase+"　·　"+ref.d.day+"　·　"+labels[ref.r.kind]),el("p","",ref.r.text));
        if(ref.r.warning)node.append(el("span","warn",ref.r.warning));
        if(!seed)node.append(button("移除关联","remove-link",()=>{
          toggle(ref.r.id);
          if(!picks.size)dialog.close();else preview();
        }));
        body.append(node);output.push({d:ref.d,items:[ref.r],phase});
      }
      controls.append(button("保存决定复盘页","primary",()=>readingPage("决定复盘 · "+d.day,output,"决定复盘")));
      openDialog("这一决定的前后记录",[desc,body,controls]);
    }
    function paint(){
      for(const b of phases.children)b.setAttribute("aria-pressed",String(b.dataset.phase===scope));
      const criteria=parse(query.value), {words,dates}=criteria, pool=[];
      const order=scope==="after"?days.slice().reverse():days;
      for(const day of order){
        if(scope==="before"?day.day>=d.day:scope==="after"?day.day<=d.day:day.day!==d.day)continue;
        if(!dateMatch(day.day,dates))continue;
        for(const row of day.items){
          if(row.id===r.id||!words.every(w=>row.search.includes(w)))continue;
          pool.push({day,row});
        }
      }
      list.replaceChildren();
      count.textContent="找到 "+pool.length+" 条候选记录，按离决定日期从近到远排列。";
      dateChoices(criteria,list,query,paint);
      if(!pool.length)list.append(empty("这个范围没有匹配记录","可以换个时间范围，或减少关键词。"));
      const more=button("再看一些","more",()=>{more.remove();append();});
      let index=0;
      function append(){
        const limit=Math.min(pool.length,index+8);
        for(;index<limit;index++){
          const {day,row}=pool[index];
          const card=el("article","candidate");
          const first=el("div","caption");
          first.append(el("small","",day.day),el("span","tag",labels[row.kind]));
          const p=el("p");highlight(p,row.text,words);
          const pick=button("","add-link",()=>toggle(row.id));
          pick.dataset.link=row.id;pick.setAttribute("aria-label","关联记录 "+day.day+" "+row.text);
          const tail=el("div","link-tools");
          tail.append(button("核对原文","context",()=>detail(day,row)),pick);
          card.append(first,p);
          if(where(row))card.append(el("small","",where(row)));
          if(row.warning)card.append(el("span","warn",row.warning));
          card.append(tail);list.append(card);
        }
        if(index<pool.length)list.append(more);
        refresh();
      }
      append();
    }
    query.oninput=e=>{if(!e.isComposing)paint();};
    query.oncompositionend=paint;
    paint();show("revisit");heading.focus({preventScroll:true});
  }
