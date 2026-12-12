  // Use the local calendar day once per query. All arithmetic below is on
  // calendar days in UTC so DST and mobile time zones cannot shift a boundary.
  function dateWindow(token,today){
    const utc=iso=>new Date(iso+"T12:00:00Z");
    const iso=d=>d.toISOString().slice(0,10);
    const move=(d,n)=>new Date(d.getTime()+86400000*n);
    const pad=n=>String(n).padStart(2,"0");
    function span(from,to=from){
      if(from.getUTCFullYear()<1||to.getUTCFullYear()>9999)return;
      return {start:iso(from),end:iso(to),annual:""};
    }
    const y=today.getUTCFullYear();
    const delta={今天:0,今日:0,昨天:1,昨日:1,前天:2};
    if(Object.prototype.hasOwnProperty.call(delta,token))return span(move(today,-delta[token]));
    let m=/^(上|本|这)(?:周|星期)([一二三四五六日天]?)$/.exec(token);
    if(m){
      const mon=move(today,-((today.getUTCDay()+6)%7)-(m[1]==="上"?7:0));
      return m[2]?span(move(mon,"一二三四五六日".indexOf(m[2].replace("天","日")))):span(mon,move(mon,6));
    }
    if(["上月","上个月","本月","这月","这个月"].includes(token)){
      const start=new Date(today);
      start.setUTCDate(1);
      if(token.startsWith("上"))start.setUTCMonth(start.getUTCMonth()-1);
      const end=new Date(start);end.setUTCMonth(end.getUTCMonth()+1,0);
      return span(start,end);
    }
    m=/^(\d{4}|今|去)年$/.exec(token);
    if(m){
      const year=m[1]==="今"?y:m[1]==="去"?y-1:Number(m[1]);
      if(year>0)return span(utc(String(year).padStart(4,"0")+"-01-01"),utc(String(year).padStart(4,"0")+"-12-31"));
      return;
    }
    const month=/^(?:(\d{4})年|(今年|去年))?(\d{1,2})月$/.exec(token);
    const short=/^(\d{4})[/-](\d{1,2})$/.exec(token);
    if(month||short){
      const n=Number(short?short[2]:month[3]);
      if(n<1||n>12)return;
      if(month&&!month[1]&&!month[2])return {start:"",end:"",annual:pad(n)};
      const year=Number(short?short[1]:month[1]||y-(month[2]==="去年"?1:0));
      if(!year)return;
      const start=utc(String(year).padStart(4,"0")+"-"+pad(n)+"-01");
      const end=new Date(start);end.setUTCMonth(end.getUTCMonth()+1,0);
      return span(start,end);
    }
    m=/^(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})[日号]?$/.exec(token);
    if(m){
      const value=(m[1]||"2000")+"-"+pad(m[2])+"-"+pad(m[3]);
      const d=utc(value);
      if(!isNaN(d)&&iso(d)===value)return m[1]?span(d):{start:"",end:"",annual:value.slice(5)};
    }
  }
  function parse(raw){
    const words=[],dates=[];
    const parts=raw.normalize("NFKC").match(/"[^"]+"|“[^”]+”|\S+/g)||[];
    const now=new Date();
    const today=new Date(Date.UTC(now.getFullYear(),now.getMonth(),now.getDate(),12));
    parts.forEach((part,index)=>{
      const quoted=/^(?:"(.+)"|“(.+)”)$/.exec(part);
      if(quoted&&part.slice(1,-1).trim()){
        words.push(norm(part.slice(1,-1)));return;
      }
      const token=norm(part),filter=dateWindow(token,today);
      if(filter)dates.push({...filter,token,index});
      else words.push(token);
    });
    return {words,dates,parts};
  }
  function dateMatch(day,dates){
    return dates.every(d=>d.annual?day.startsWith(d.annual,5):day>=d.start&&day<=d.end);
  }
  function dateChoices({dates,parts},container,input,refresh){
    if(!dates.length)return;
    const row=el("div","date-choices");
    for(const {start,end,annual,token,index} of dates){
      const label=annual?"每年 "+Number(annual.slice(0,2))+" 月"+(annual.length>2?" "+Number(annual.slice(3))+" 日":"")
                         :start===end?start:start+" 至 "+end;
      function change(value){
        input.value=parts.map((v,i)=>index===i?value:v).filter(Boolean).join(" ");
        const keyboard=document.activeElement?.matches(':focus-visible');
        refresh();
        if(keyboard)input.focus({preventScroll:true});
      }
      const group=el("div","date-choice");
      const remove=button(label+" ×","",()=>change(""));
      remove.setAttribute("aria-label","取消日期筛选 "+token+" "+label);
      const literal=button("改搜原文「"+token+"」","literal",()=>change("“"+parts[index]+"”"));
      group.append(remove,literal);row.append(group);
    }
    container.append(row);
  }
