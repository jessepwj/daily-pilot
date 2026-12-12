  // With years of history a native picker with thousands of options is slow to
  // build and hard to navigate. Populate only existing years, months and days.
  const longArchive=days.length>93;
  const dateIds=["one","two"];
  let calendar=null,dated=false;
  function seedSelect(id,value){
    if(!getDay.has(value))return;
    const node=$(id);
    if(!dated){
      node.replaceChildren(new Option(value,value));
    }else chooseDay(id,value);
  }
  function chooseDay(id,value){
    if(!getDay.has(value))return;
    if(!longArchive){$(id).value=value;return;}
    const year=value.slice(0,4),month=value.slice(5,7);
    const years=$(id+"-year"),months=$(id+"-month");
    const group=calendar.get(year);
    if(years.value!==year||!months.length){
      years.value=year;
      months.replaceChildren(...[...group.keys()].map(m=>new Option(Number(m)+"月",m)));
    }
    months.value=month;
    $(id).replaceChildren(...group.get(month).map(v=>new Option(Number(v.slice(8))+"日 · "+weekday(v),v)));
    $(id).value=value;
  }
  function bindPickers(){
    if(dated||days.length<2)return;
    const current=dateIds.map(id=>$(id).value);
    dated=true;
    if(longArchive){
      calendar=new Map();
      for(const {day} of days){
        const year=day.slice(0,4),month=day.slice(5,7);
        if(!calendar.has(year))calendar.set(year,new Map());
        const group=calendar.get(year);
        if(!group.has(month))group.set(month,[]);
        group.get(month).push(day);
      }
      $("date-help").hidden=false;
    }
    for(const [i,id] of dateIds.entries()){
      const select=$(id);
      if(longArchive){
        const frame=select.parentElement;
        const prefix=i===0?"第一天":"第二天";
        const row=el("div","month-selects");
        const years=el("select"),months=el("select");
        years.id=id+"-year";months.id=id+"-month";
        years.setAttribute("aria-label",prefix+"的年份");months.setAttribute("aria-label",prefix+"的月份");
        for(const y of calendar.keys())years.add(new Option(y+"年",y));
        row.append(years,months);frame.insertBefore(row,select);
        years.onchange=months.onchange=()=>{
          const group=calendar.get(years.value);
          const month=group.has(months.value)?months.value:group.keys().next().value;
          const options=group.get(month);
          const candidate=options.find(v=>v.slice(-2)===select.value.slice(-2));
          months.replaceChildren(); // force rebuilding the month options for the new year
          chooseDay(id,candidate||options[0]);compare();
        };
      }else select.replaceChildren(...days.map(d=>new Option(d.day,d.day)));
      chooseDay(id,current[i]);
      const around=el("div","around");
      const previous=button("← 上一篇","",()=>move(1)),next=button("下一篇 →","",()=>move(-1));
      function move(delta){
        const index=days.indexOf(getDay.get(select.value));
        if(index!==-1&&days[index+delta]){chooseDay(id,days[index+delta].day);compare();}
      }
      previous.setAttribute("aria-label",(i?"第二天":"第一天")+"选上一篇");
      next.setAttribute("aria-label",(i?"第二天":"第一天")+"选下一篇");
      around.append(previous,next);
      select.after(around);
    }
  }
  function stepAvailability(){
    if(!dated)return;
    for(const id of dateIds){
      const select=$(id),buttons=select.nextElementSibling.children;
      buttons[0].disabled=select.value===days[days.length-1].day;
      buttons[1].disabled=select.value===days[0].day;
    }
  }
  let peopleReady=false;
  function fillPeople(){
    if(peopleReady)return;
    peopleReady=true;
    for(const [name,n] of names)$("person").add(new Option(name+" · "+n+" 天",name));
  }
  function batches(target,values,build,first=16){
    let i=0;
    const more=button("","more",()=>{more.remove();append(20);});
    function append(size){
      const end=Math.min(i+size,values.length);
      for(;i<end;i++)target.append(build(values[i]));
      if(i<values.length){
        more.textContent="再看 "+Math.min(20,values.length-i)+" 条 · 还有 "+(values.length-i)+" 条";
        target.append(more);
      }
    }
    append(first);
  }
