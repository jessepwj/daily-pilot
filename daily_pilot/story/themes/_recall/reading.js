  function bindReading(){
    const key="dp-reading-v1";
    const sizes=[["normal","标准"],["large","大号"],["xl","特大"]];
    const themes=[["inherit","跟随"],["paper","暖纸"],["swiss","清爽"],["aurora","夜色"]];
    let base=data.skin,size="normal",theme="inherit";
    try{
      const saved=JSON.parse(localStorage.getItem(key)||"{}");
      if(sizes.some(x=>x[0]===saved.size))size=saved.size;
      if(themes.some(x=>x[0]===saved.theme))theme=saved.theme;
      if(full){
        const app=localStorage.getItem("dp-skin");
        if(["swiss","aurora","pop"].includes(app))base=app;
      }
    }catch(_){}
    function paint(){
      document.documentElement.dataset.skin=theme==="inherit"?base:theme;
      root.dataset.size=size;
      $("reading").setAttribute("aria-label","阅读样式，当前"+sizes.find(x=>x[0]===size)[1]+"正文");
    }
    window.dpSetSkin=skin=>{
      if(["swiss","aurora","pop"].includes(skin)){base=skin;paint();}
    };
    paint();
    $("reading").onclick=()=>{
      const note=el("p","desc","立即预览，设置只影响当前浏览器里的回看页。");
      note.setAttribute("role","status");
      const sample=el("div","type-sample","上次定下的事，后来有了哪些变化？");
      function save(){
        // Retain the first visible sentence while changing the type size.
        const header=$("recall").querySelector(".mast").getBoundingClientRect().bottom;
        const anchor=[...root.querySelectorAll("section:not([hidden]) .entry-body p")].find(x=>{
          const r=x.getBoundingClientRect();return r.bottom>header&&r.top<innerHeight&&!dialog.contains(x);
        });
        const top=anchor?.getBoundingClientRect().top;
        paint();
        if(anchor&&window.scrollY>header)window.scrollBy(0,anchor.getBoundingClientRect().top-top);
        try{localStorage.setItem(key,JSON.stringify({size,theme}));}
        catch(_){note.textContent="浏览器不允许保存，这次浏览仍然可以使用。";}
      }
      function choices(label,values,current,set){
        const row=el("div","reading-options");row.setAttribute("role","group");
        row.setAttribute("aria-label",label);
        for(const [value,title] of values){
          const b=button(title,"",()=>{
            set(value);
            for(const n of row.children)n.setAttribute("aria-pressed",String(n===b));
            save();
          });
          b.dataset.choice=value;b.setAttribute("aria-pressed",String(value===current));row.append(b);
        }
        return row;
      }
      const panel=el("section","reading-panel");
      panel.append(sample,el("h3","","正文字号"),choices("正文字号",sizes,size,v=>{size=v;}),
                   el("h3","","页面配色"),choices("页面配色",themes,theme,v=>{theme=v;}),note);
      openDialog("阅读样式",[panel]);
    };
    const mast=root.querySelector(".mast");
    const fit=()=>root.style.setProperty("--bar",Math.ceil(mast.getBoundingClientRect().height)+"px");
    if("ResizeObserver" in window)new ResizeObserver(fit).observe(mast);
    fit();
    // Browser scrolling accounts for the viewport, but does not always see the
    // sticky header of a dialog or the export bar covering the last checkbox.
    dialog.addEventListener("focusin",event=>{
      const node=event.target;
      if(!$("inside").contains(node)||!node.matches(":focus-visible"))return;
      requestAnimationFrame(()=>{
        if(!dialog.open||document.activeElement!==node)return;
        const bounds=node.getBoundingClientRect();
        const top=dialog.querySelector(".dialog-head").getBoundingClientRect().bottom+5;
        const save=dialog.querySelector(".brief-save");
        const bottom=(save?save.getBoundingClientRect().top:dialog.getBoundingClientRect().bottom)-5;
        if(bounds.top<top)dialog.scrollTop-=top-bounds.top;
        else if(bounds.bottom>bottom)dialog.scrollTop+=bounds.bottom-bottom;
      });
    });
  }
