  // One short-lived return ticket per tab. Only created for explicit day navigation.
  // Never write a search or a person's name to the URL or persistent localStorage.
  const returnKey="dp-back-v1-"+data.scope;
  const fieldNames=["q","start","end","person","review-from","review-to","one","two"];
  function rememberDeparture(){
    const payload={
      at:Date.now(),view:state.view,y:Math.round(window.scrollY),dy:Math.round(dialog.scrollTop),
      monthDay:dialog.open&&dialog.dataset.monthDay,monthKind:dialog.open&&dialog.dataset.monthKind,
      detail:dialog.open&&dialog.dataset.detail,trail:dialog.open&&dialog.dataset.trail,
      kind:state.kind,fresh:state.fresh,direct:state.direct,oldest:state.oldest,
      cap:state.cap,expanded:[...state.expanded],limits:!$("limits").hidden,
      fields:Object.fromEntries(fieldNames.map(id=>[id,$(id).value])),
      period:root.querySelector("[data-period][aria-pressed=true]")?.dataset.period,
      topicFocus:Boolean($("topic").querySelector(".ranges button:last-child[aria-pressed=true]")),
      topicCount:$("topic").querySelectorAll("article").length,
      contact:$("brief").querySelector("h2")?.textContent,
      more:[...$("brief").querySelectorAll("[aria-expanded=true]")].map(x=>x.parentNode.dataset.part),
      origin:state.view==="revisit"?$("revisit").dataset.origin:state.view,
      returnY:Number($("revisit").dataset.returnY)||0,
      seed:$("revisit").dataset.seed,
      phase:$("revisit").querySelector("[data-phase][aria-pressed=true]")?.dataset.phase,
      search:$("revisit").querySelector("input")?.value,
      reviewCounts:[...$("review").querySelectorAll(".review-group")].map(x=>x.querySelectorAll(".entry").length)
    };
    // Do not carry inputs from a different, hidden view.
    if(state.view!=="revisit"){delete payload.search;delete payload.seed;}
    if(payload.origin!=="brief")delete payload.contact;
    if(!["find","topic"].includes(payload.origin)){
      payload.fields.q="";payload.fields.person="";
    }
    try{sessionStorage.setItem(returnKey,JSON.stringify(payload));}catch(_){}
  }
  function consumeDeparture(){
    try{
      const raw=sessionStorage.getItem(returnKey);
      sessionStorage.removeItem(returnKey);
      if(!raw)return;
      const s=JSON.parse(raw);
      if(!s||!Number.isFinite(s.at)||Date.now()-s.at>900000||s.at>Date.now()+1000)return;
      const nav=performance.getEntriesByType("navigation")[0];
      if(nav?.type!=="back_forward"&&!window.DPApp&&!navigator.userAgent.includes("GlasscamApp/"))return;
      return s;
    }catch(_){return;}
  }
  function restoreDeparture(s){
    if(!s||!days.length||!s.fields)return;
    if(s.limits||s.fields.person)fillPeople();
    for(const id of fieldNames){
      const value=s.fields[id];
      if(typeof value!=="string")continue;
      if(id==="person"&&value&&!people.has(value))continue;
      if(id==="one"||id==="two"){seedSelect(id,value);continue;}
      $(id).value=value.slice(0,180);
    }
    if(allKinds.some(([key])=>s.kind===key))state.kind=s.kind;
    for(const key of ["fresh","direct","oldest"])state[key]=s[key]===true;
    state.cap=Number.isInteger(s.cap)?Math.max(10,Math.min(500,s.cap)):10;
    if(Array.isArray(s.expanded))state.expanded=new Set(s.expanded.filter(k=>getDay.has(k)));
    $("limits").hidden=!s.limits;$("filters").setAttribute("aria-expanded",String(!s.limits));
    periodChoice(s.period||"");
    update();
    function expand(container,selector,count){
      if(!Number.isInteger(count))return;
      for(let i=0;i<50&&container.querySelectorAll(selector).length<count;i++){
        const next=container.querySelector(".more,.expand");
        if(!next||next.disabled)break;
        next.click();
      }
    }
    const origin=s.view==="revisit"?s.origin:s.view;
    if(origin==="topic"){
      $("active").querySelector(".topic-open")?.click();
      if(s.topicFocus)$("topic").querySelector(".ranges button:last-child")?.click();
      expand($("topic"),"article",s.topicCount);
    }else if(origin==="brief"&&briefIndex.has(s.contact)){
      meeting(s.contact);
      for(const part of $("brief").querySelectorAll("[data-part]")){
        if(Array.isArray(s.more)&&s.more.includes(part.dataset.part))part.querySelector(".expand")?.click();
      }
    }else if(["review","compare","clips"].includes(origin)){
      show(origin);
      if(origin==="review"&&Array.isArray(s.reviewCounts)){
        $("review").querySelectorAll(".review-group").forEach((box,i)=>expand(box,".entry",s.reviewCounts[i]));
      }
    }
    if(s.view==="revisit"&&entries.get(s.seed)?.r.kind==="decision"){
      const {d,r}=entries.get(s.seed);revisit(d,r,s.returnY);
      for(const control of $("revisit").querySelectorAll("[data-phase]")){
        if(control.dataset.phase===s.phase)control.click();
      }
      const search=$("revisit").querySelector("input");
      if(typeof s.search==="string"){search.value=s.search.slice(0,150);search.dispatchEvent(new Event("input"));}
    }
    const detailItem=entries.get(s.detail),trailItem=entries.get(s.trail);
    if(s.view==="review"&&getDay.has(s.monthDay))browseMonth(s.monthDay,s.monthKind);
    else if(detailItem)detail(detailItem.d,detailItem.r);
    else if(trailItem){
      const g=groups.get(keyOf(trailItem.r));if(g)thread(g);
    }
    window.requestAnimationFrame(()=>{
      if(Number.isFinite(s.y))window.scrollTo(0,Math.max(0,s.y));
      if(dialog.open&&Number.isFinite(s.dy))dialog.scrollTop=Math.max(0,s.dy);
    });
  }
  function bindReturn(){
    root.addEventListener("click",e=>{
      if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.altKey||e.shiftKey)return;
      if(e.target.closest("a.open-day"))rememberDeparture();
    });
    window.addEventListener("pageshow",e=>{
      const departure=consumeDeparture();
      if(!e.persisted&&departure)window.setTimeout(()=>restoreDeparture(departure),0);
    });
    // Native viewers may consume a dismiss action before leaving the reader.
    window.dpRecallBusy=()=>Boolean(dialog.open||state.view!=="find"||state.kind!=="all"||
      state.expanded.size||state.oldest||state.cap>10||!$("limits").hidden||
      $("q").value||$("person").value||$("start").value||$("end").value||window.scrollY>48);
    window.dpRecallBack=()=>{
      if(dialog.open){dialog.close();return true;}
      if(state.view==="revisit"||state.view==="topic"){
        $(state.view).querySelector(".backline")?.click();return true;
      }
      if(state.view!=="find"){show("find");return true;}
      if(!$("limits").hidden){$("filters").click();return true;}
      return false;
    };
  }
