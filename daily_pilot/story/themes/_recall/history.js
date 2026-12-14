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
