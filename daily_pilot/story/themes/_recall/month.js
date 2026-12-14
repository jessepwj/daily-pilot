  // The monthly view spans the archive, including days without a published page.
  // Build one month on demand, even for a ten-year album.
  function browseMonth(initial,mode){
    if(!days.length)return;
    const months=new Map();
    for(const d of days){
      const id=d.day.slice(0,7);
      if(!months.has(id))months.set(id,[]);
      months.get(id).push(d);
    }
    const ids=[...months.keys()];
    const first=days[days.length-1].day,last=days[0].day;
    const start=days.find(d=>d.day<=initial)||days[days.length-1];
    let selected=start.day;
    const choices=[["all","全部"],["decision","决定"],["todo","新待办"],["done","办完"]];
    let kind=choices.some(([key])=>key===mode)?mode:"all";
    const block=el("div","month-book"),nav=el("div","month-nav");
    const chooser=el("select");chooser.setAttribute("aria-label","选择有记录的月份");
    for(const id of ids)chooser.add(new Option(id.slice(0,4)+" 年 "+Number(id.slice(-2))+" 月",id));
    const earlier=button("←","",()=>step(1)),later=button("→","",()=>step(-1));
    earlier.setAttribute("aria-label","上一个有记录的月份");later.setAttribute("aria-label","下一个有记录的月份");
    nav.append(earlier,chooser,later);
    const filters=el("div","month-modes");
    filters.setAttribute("role","group");filters.setAttribute("aria-label","按哪一类记录计数");
    for(const [key,text] of choices){
      const item=button(text,"",()=>{kind=key;draw();});
      item.dataset.metric=key;filters.append(item);
    }
    const caption=el("p","month-count"),grid=el("div","month-grid");
    grid.setAttribute("role","group");grid.setAttribute("aria-label","日期和记录数，方向键移动，翻页键换月");
    const info=el("div","month-info");
    const current=el("div");current.setAttribute("aria-live","polite");current.setAttribute("aria-atomic","true");
    const actions=el("div","month-actions");info.append(current,actions);
    const jump=button("复盘这个月","",()=>{
      const active=months.get(chooser.value);
      $("review-from").value=active[active.length-1].day;$("review-to").value=active[0].day;
      periodChoice("");dialog.close();show("review");$("month-grid").focus({preventScroll:true});
    });
    const note=el("p","desc","只列有记录的月份。横线表示范围内没有日页，空白表示超出画册起止日期。新待办不计此前带入的事。");
    block.append(nav,filters,caption,grid,info,jump,note);
    function matches(d){return kind==="all"?d.items:d.items.filter(r=>r.kind===kind);}
    function go(id,focus=false){
      const available=months.get(id);if(!available)return;
      selected=(available.find(d=>d.day.slice(-2)===selected.slice(-2))||available[0]).day;
      draw(focus);
    }
    function step(n,focus=false){go(ids[ids.indexOf(chooser.value)+n],focus);}
    chooser.onchange=()=>go(chooser.value);
    function detailForDay(){
      dialog.dataset.monthDay=selected;dialog.dataset.monthKind=kind;
      const d=getDay.get(selected),inside=selected>=first&&selected<=last;
      current.replaceChildren(el("small","",selected+" · "+weekday(selected)));
      actions.replaceChildren();
      if(!d){
        current.append(el("p","",inside?"这天没有日页，无法判断当天发生了什么。":"这天在画册的记录范围以外。"));
        return;
      }
      const rows=matches(d);
      current.append(el("h3","",d.title||"当天记录"));
      const item=rows[0];
      current.append(el("p","",item?item.text:"当天有日页，没有这类记录。"));
      if(item?.warning)current.append(el("strong","warn",item.warning));
      if(rows.length){
        actions.append(button("查这 "+rows.length+" 条","",()=>{
          dialog.close();reset(false);$("q").value=selected;state.kind=kind;state.fresh=kind==="todo";show("find");
        }));
      }
      actions.append(dayLink(d));
    }
    function draw(focus=false){
      const month=selected.slice(0,7),base=month+"-01";
      chooser.value=month;
      earlier.disabled=month===ids[ids.length-1];later.disabled=month===ids[0];
      const body=months.get(month),total=body.reduce((n,d)=>n+matches(d).length,0);
      const metric=choices.find(([key])=>key===kind)[1];
      caption.textContent=body.length+" 天有日页　·　"+metric+" "+total+" 条";
      for(const b of filters.children)b.setAttribute("aria-pressed",String(b.dataset.metric===kind));
      grid.replaceChildren();
      for(const title of "一二三四五六日")grid.append(el("span","weekday",title));
      const stamp=new Date(base+"T12:00:00Z"),offset=(stamp.getUTCDay()+6)%7;
      stamp.setUTCMonth(stamp.getUTCMonth()+1,0);
      const end=stamp.getUTCDate();
      for(let i=0;i<offset;i++)grid.append(el("span"));
      for(let i=1;i<=end;i++){
        const iso=month+"-"+String(i).padStart(2,"0"),d=getDay.get(iso);
        const n=d?matches(d).length:0,inside=iso>=first&&iso<=last;
        const b=button("","month-day",()=>{
          selected=iso;
          for(const c of grid.querySelectorAll("button")){
            c.tabIndex=c===b?0:-1;c.setAttribute("aria-pressed",String(c===b));
          }
          detailForDay();
        });
        b.dataset.day=iso;
        b.dataset.level=d?String(n===0?0:n<3?1:n<7?2:3):inside?"gap":"outside";
        b.setAttribute("aria-pressed",String(iso===selected));b.tabIndex=iso===selected?0:-1;
        const count=d?String(n):inside?"—":"";
        b.append(el("b","",i),el("small","",count));
        b.setAttribute("aria-label",iso+" "+weekday(iso)+" "+(d?metric+" "+n+" 条":inside?"没有日页":"范围外"));
        grid.append(b);
      }
      grid.onkeydown=e=>{
        const b=e.target.closest("button");if(!b)return;
        if(e.key==="PageUp"||e.key==="PageDown"){
          e.preventDefault();step(e.key==="PageUp"?1:-1,true);return;
        }
        const day=Number(b.dataset.day.slice(-2)),column=(offset+day-1)%7;
        const moves={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7,Home:-column,End:6-column};
        if(!Number.isInteger(moves[e.key]))return;
        e.preventDefault();
        const n=Math.min(end,Math.max(1,day+moves[e.key]));
        const next=grid.querySelectorAll("button")[n-1];next.click();next.focus();
      };
      detailForDay();
      if(focus)grid.querySelector("[tabindex='0']").focus();
    }
    openDialog("按月看记录",[block]);draw();
  }
