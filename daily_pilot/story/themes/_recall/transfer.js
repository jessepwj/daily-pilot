  // A recovery code is deliberately independent of the local folder path.
  // It carries references only. Preview uses text already present on this device.
  function transfer(){
    const family=(data.demo?"demo-":"")+(data.history?"history":data.mode);
    const label=(data.demo?"演示":"")+(data.history?"电脑快照":full?"时间线":"画册");
    const max=512*1024;
    const info=el("p","annotation",label+"的恢复码只含书签和决定关联的标记，不含日记原文。它没有加密，请自己保管。");
    const panel=el("section","transfer");
    const controls=el("div","transfer-actions");
    const code=el("textarea");
    code.rows=3;code.spellcheck=false;code.autocomplete="off";
    code.setAttribute("aria-label","标记恢复码");code.placeholder="在此粘贴另一台设备的恢复码";
    const note=el("p","desc","只备份当前版本能核对的条目。恢复时先预览，再合并。");
    note.setAttribute("role","status");
    const result=el("div","transfer-results");
    const make=button("生成恢复码","",()=>{
      readClips();readDecisions();result.replaceChildren();
      if(!clips.size&&!decisions.size){note.textContent="当前没有可以备份的标记。";return;}
      const refs=[...decisions].map(([id,set])=>[id,[...set]]);
      const value=JSON.stringify(["DP1",family,[...clips],refs]);
      if(value.length>max){note.textContent="标记太多，无法生成完整恢复码。这次没有复制。";return;}
      code.value=value;copyCode.disabled=false;
      note.textContent="包含 "+clips.size+" 条书签和 "+refs.length+" 份决定复盘。复制后请保存在自己的设备上。";
    });
    const copyCode=button("复制恢复码","",async()=>{
      const value=code.value;
      try{
        await navigator.clipboard.writeText(value);
        note.textContent="已复制。到另一台设备的「备份与恢复标记」粘贴，先检查再合并。";
      }catch(_){
        code.focus();code.select();
        let ok=false;
        try{ok=document.execCommand("copy");}catch(_){}
        note.textContent=ok?"已复制，请妥善保管。":"请长按选中文字，手动复制。";
      }
    });
    const preview=button("预览恢复","primary",()=>{
      readClips();readDecisions();result.replaceChildren();
      const raw=code.value.trim();
      if(raw.length>max){note.textContent="恢复码过长，未改动本机标记。";return;}
      let record;
      try{record=JSON.parse(raw);}catch(_){}
      const valid=Array.isArray(record)&&record.length===4&&record[0]==="DP1"&&
        Array.isArray(record[2])&&record[2].every(reference)&&Array.isArray(record[3])&&
        record[3].every(p=>Array.isArray(p)&&p.length===2&&reference(p[0])&&
          Array.isArray(p[1])&&p[1].every(id=>reference(id)&&id!==p[0]));
      if(!valid){note.textContent="无法识别恢复码，请检查是否完整复制。";return;}
      if(record[1]!==family){note.textContent="这份恢复码不属于"+label+"，请在对应的回看页恢复。";return;}
      const seen=new Set(),add=[];
      let skipped=0,existing=0;
      function include(id,seed){
        const key=seed?seed+id:id;
        if(seen.has(key))return;
        seen.add(key);
        if(!entries.has(id)||(seed&&entries.get(seed)?.r.kind!=="decision"))skipped++;
        else if(seed?decisions.get(seed)?.has(id):clips.has(id))existing++;
        else add.push({id,seed});
      }
      for(const id of record[2])include(id);
      for(const [seed,ids] of record[3])for(const id of ids)include(id,seed);
      note.textContent="可新增 "+add.length+" 个标记，已有 "+existing+" 个。"+
        (skipped?"找不到原句或类型不符 "+skipped+" 个。":"");
      if(!add.length)return;
      const list=el("div","transfer-list");
      batches(list,add,({id,seed})=>{
        const item=el("article");
        for(const key of seed?[seed,id]:[id]){
          const {r,d}=entries.get(key);
          item.append(el("small","",d.day+"　"+(seed?(key===seed?"决定":"关联记录"):"书签")),el("p","",r.text));
          if(r.warning)item.append(el("strong","warn",r.warning));
        }
        return item;
      },6);
      const merge=button("合并 "+add.length+" 个标记","primary",()=>{
        if(code.value.trim()!==raw){invalidate();return;}
        readClips();readDecisions();
        let added=0,changedClips=false,changedLinks=false;
        for(const {id,seed} of add){
          if(!seed){
            if(!clips.has(id)){clips.add(id);added++;changedClips=true;}
          }else{
            const picks=decisions.get(seed)||new Set();
            if(!picks.has(id)){picks.add(id);decisions.set(seed,picks);added++;changedLinks=true;}
          }
        }
        if(changedClips)persist();
        if(changedLinks)flushDecisions();
        renderClips();result.replaceChildren();
        const temporary=(changedClips&&!persistent)||(changedLinks&&!decisionStorage);
        note.textContent="已合并 "+added+" 个标记。"+(temporary?"部分只能临时保留，请保管好原恢复码。":"原有选择保持不变。");
        code.value="";copyCode.disabled=true;
      });
      merge.id="merge-code";
      const actions=el("div","brief-save");
      actions.append(merge);result.append(list,actions);
    });
    function invalidate(){
      result.replaceChildren();copyCode.disabled=true;note.textContent="只合并能核对的标记，请先检查预览。";
    }
    code.addEventListener("input",invalidate);
    copyCode.disabled=true;
    make.id="show-code";copyCode.id="copy-code";preview.id="check-code";
    controls.append(make,copyCode,preview);
    panel.append(info,code,controls,note,result);
    openDialog("备份与恢复标记",[panel]);
    dialog.addEventListener("close",()=>{code.value="";result.replaceChildren();},{once:true});
  }
