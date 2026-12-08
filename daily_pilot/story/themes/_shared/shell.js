(function(){
  var doc=document,root=doc.documentElement;
  if(window.self!==window.top){root.classList.add('dp-in-frame');return;}
  root.classList.add('dp-has-shell');
  var nav=doc.getElementById('dp-shell-nav'),bg=doc.getElementById('dp-sheet-bg');
  var openBtn=doc.getElementById('dp-open-styles'),closeBtn=doc.getElementById('dp-close-styles');
  var pinBtn=doc.getElementById('dp-pin-theme');
  var themeId=nav?nav.getAttribute('data-theme')||'':'';
  var KEY='dp_story_pin_theme';
  function getPin(){try{return localStorage.getItem(KEY)||'';}catch(e){return '';}}
  function setPin(v){try{if(v)localStorage.setItem(KEY,v);else localStorage.removeItem(KEY);}catch(e){}}
  function syncPin(){
    if(!pinBtn)return;
    var p=getPin(),on=!!(p&&p===themeId);
    pinBtn.classList.toggle('is-on',on);
    pinBtn.textContent=on?'✓ 已固定此风格（点此恢复自动）':'记住并固定此风格';
  }
  function openSheet(){if(!bg)return;syncPin();bg.classList.add('is-open');bg.setAttribute('aria-hidden','false');doc.body.style.overflow='hidden';}
  function closeSheet(){if(!bg)return;bg.classList.remove('is-open');bg.setAttribute('aria-hidden','true');doc.body.style.overflow='';}
  if(openBtn)openBtn.addEventListener('click',openSheet);
  if(closeBtn)closeBtn.addEventListener('click',closeSheet);
  if(bg)bg.addEventListener('click',function(e){if(e.target===bg)closeSheet();});
  doc.addEventListener('keydown',function(e){if(e.key==='Escape')closeSheet();});
  if(pinBtn)pinBtn.addEventListener('click',function(){
    var cur=getPin();
    setPin(cur===themeId?'':themeId);
    syncPin();
  });
  syncPin();
  /* 若用户显式固定了某画风，点击画册/日页进入默认根页时自动延续（仅当用户主动开启固定） */
  doc.addEventListener('click',function(e){
    var a=e.target&&e.target.closest?e.target.closest('a[data-dp-from]'):null;
    if(!a||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    var from=a.getAttribute('data-dp-from')||'';
    var href=a.getAttribute('href')||'';
    if(!from||!href||href.indexOf('from=')>=0)return;
    e.preventDefault();
    location.href=href+(href.indexOf('?')>=0?'&':'?')+'from='+encodeURIComponent(from);
  });
})();
