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
