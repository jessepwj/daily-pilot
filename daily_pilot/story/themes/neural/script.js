(() => {
  'use strict';
  const get = selector => document.querySelector(selector);
  const all = selector => Array.from(document.querySelectorAll(selector));
  const scope = get('.scope'), canvas = scope.querySelector('canvas'), pen = canvas.getContext('2d');
  if (!pen) return;
  const rail = get('.relay'), small = rail.querySelector('svg'), targets = get('.targets');
  const motion = (function(){var m=document.documentElement.getAttribute('data-motion'),q=matchMedia('(prefers-reduced-motion: reduce)');if(!m)return q;return {matches:m==='off',addEventListener:function(){},removeEventListener:function(){},addListener:function(){},removeListener:function(){}};})(), wide = matchMedia('(min-width:900px)');
  const clamp = (value, low = 0, high = 1) => Math.min(high, Math.max(low, value));
  const pad = value => String(value).padStart(2, '0');
  const normal = value => value.normalize('NFKC').replace(/\s+/g, ' ').trim().toLowerCase();
  const records = all('.memory'), timed = records.filter(card => card.dataset.dayPct !== '').sort((left, right) => Number(left.dataset.dayPct) - Number(right.dataset.dayPct));
  let timedIndex = 0;
  const ordered = records.map(card => card.dataset.dayPct === '' ? card : timed[timedIndex++]);
  const reordered = ordered.some((item,rank)=>item!==records[rank]);
  const originalLinks = new Map(all('.event').map(link => [link.dataset.for, link]));
  const events = ordered.map((card, index) => {
    if (reordered) card.parentNode.append(card);
    const link = originalLinks.get(card.id), tag = pad(index + 1), time = card.dataset.time;
    card.querySelector('.ordinal').textContent = tag;
    targets.append(link);
    return {kind:'event', card, link, tag, title:`记忆 ${tag}${time ? ' · ' + time : ''}`, time,
      who:normal(card.dataset.who), caption:normal(card.querySelector('.caption').textContent)};
  });
  if (!events.length) return;
  function makeLink(card, kind) {
    const link = document.createElement('a');
    link.href = '#' + card.id; link.className = 'target ' + kind; link.append(document.createElement('span')); targets.append(link);
    return link;
  }
  const people = all('.person').map((card, index) => {
    card.id = 'contact-' + (index + 1);
    const name = card.dataset.name, key = normal(name);
    const related = events.filter(event => key && (event.who === key || event.who.split(/[、，,；;\/&]/).some(who => who.trim() === key) || event.caption.includes(key)));
    for (const event of related) {
      const link = document.createElement('a'); link.href = '#' + event.card.id; link.textContent = '↗ ' + (event.time || event.tag);
      link.setAttribute('aria-label', name + '出现在' + event.title); card.querySelector('.relations').append(link);
    }
    return {kind:'contact', card, related, link:makeLink(card,'contact'), title:'人物 · ' + name, tag:name.length <= 4 ? name : name.split(/\s+/).map(word => Array.from(word)[0]).slice(0,2).join('')};
  });
  const outlet = get('.outlet'), outputs = outlet.querySelector('.layer') ? [{kind:'exit', card:outlet, link:makeLink(outlet,'exit'), tag:'输出', title:'输出 · 决定与待办'}] : [];
  if (outputs.length) outputs[0].title = '输出 · ' + [...outlet.querySelectorAll('h2')].map(heading => heading.firstChild.textContent).join('、');
  const nodes = [...events, ...people, ...outputs], byId = new Map(nodes.map(node => [node.card.id,node]));
  nodes.forEach(node => {
    node.link.firstElementChild.textContent = node.tag; node.link.title = node.title; node.link.setAttribute('aria-label',node.title);
  });
  const anchors = [[.12,.21],[.31,.14],[.51,.23],[.71,.15],[.86,.30],[.74,.44],[.48,.51],[.31,.43],[.14,.59],[.30,.75],[.53,.81],[.76,.72]];
  const positions = events.length === 1 ? [[.5,.5]] : events.length === 2 ? [[.38,.48],[.72,.62]] : events.length === 3 ? [[.15,.28],[.48,.51],[.76,.72]] : events.map((node,index) => anchors[Math.round(index * (anchors.length - 1) / (events.length - 1))]);
  events.forEach((node,index) => { [node.ax,node.ay] = positions[index]; });
  const core = events.reduce((best,node) => Math.hypot(node.ax-.5,node.ay-.5) < Math.hypot(best.ax-.5,best.ay-.5) ? node : best);
  outputs.forEach(node => {node.ax=.899; node.ay=.875;});
  const edges = [];
  const edge = (start,end,type) => edges.push({start,end,type});
  events.slice(1).forEach((node,index) => edge(events[index],node,'spine'));
  people.forEach(person => person.related.forEach(node => edge(node,person,'branch')));
  outputs.forEach(node => edge(events[events.length-1],node,'output'));
  const coreIndex=events.indexOf(core), depth=Math.max(1,coreIndex,events.length-1-coreIndex)+1;
  events.forEach((node,index)=>{node.birth=.76*Math.abs(index-coreIndex)/depth;});
  people.forEach(node=>{node.birth=node.related.length?Math.min(...node.related.map(event=>event.birth))+.76/depth:.76;});
  outputs.forEach(node=>{node.birth=events[events.length-1].birth+.76/depth;});
  let width=0, height=0, ratio=1, cached=null, coreArt=null, coreRadius=0, stars=[], active=core, hover=null, locked=null;
  let visible=true, frame=0, previous=-100, elapsed=0, born=performance.now(), grown=document.documentElement.getAttribute('data-motion')==='calm', scrollFrame=0;
  const fullTurn = Math.PI*2, lerp=(first,last,part)=>first+(last-first)*part;
  function rng(seed) {return () => {seed=(Math.imul(seed,1664525)+1013904223)>>>0; return seed/4294967296;};}
  function point(curve, progress) {
    const rest=1-progress, start=curve[0], ctrl1=curve[1], ctrl2=curve[2], end=curve[3];
    return [rest**3*start[0]+3*rest**2*progress*ctrl1[0]+3*rest*progress**2*ctrl2[0]+progress**3*end[0],rest**3*start[1]+3*rest**2*progress*ctrl1[1]+3*rest*progress**2*ctrl2[1]+progress**3*end[1]];
  }
  function path(ctx, curve) {ctx.beginPath();ctx.moveTo(...curve[0]);ctx.bezierCurveTo(...curve[1],...curve[2],...curve[3]);}
  function disc(ctx, left, top, radius, color) {ctx.fillStyle=color;ctx.beginPath();ctx.arc(left,top,radius,0,fullTurn);ctx.fill();}
  function halo(ctx, left, top, size, tint, power=1) {
    const light=ctx.createRadialGradient(left,top,0,left,top,size);
    light.addColorStop(0,`rgba(${tint},${.57*power})`);light.addColorStop(.16,`rgba(${tint},${.34*power})`);
    light.addColorStop(.49,`rgba(${tint},${.12*power})`);light.addColorStop(1,`rgba(${tint},0)`);
    ctx.fillStyle=light;ctx.fillRect(left-size,top-size,size*2,size*2);
  }
  function bend(start,end,amount) {
    const dx=end[0]-start[0], dy=end[1]-start[1];
    return [start,[start[0]+dx*.36-dy*amount,start[1]+dy*.36+dx*amount],[end[0]-dx*.32+dy*amount*.45,end[1]-dy*.32-dx*amount*.45],end];
  }
  function place() {
    const taken=[...events,...outputs];
    const cols=[.077,.22,.37,.52,.67,.82,.925], rows=[.081,.32,.61,.89];
    for (const person of [...people].sort((left,right)=>right.related.length-left.related.length)) {
      let best=null, bestCost=Infinity;
      const refs=person.related, home=refs.length ? refs.reduce((sum,node)=>[sum[0]+node.ax/refs.length,sum[1]+node.ay/refs.length],[0,0]) : [.85,.075];
      for (const ay of rows) for (const ax of cols) {
        const space=Math.min(...taken.map(node=>Math.hypot((ax-node.ax)*width,(ay-node.ay)*height)));
        const cost=Math.max(0,51-space)*25+Math.hypot((ax-home[0])*width,(ay-home[1])*height)*.8-Math.min(space,76)*.3;
        if(cost<bestCost){bestCost=cost;best=[ax,ay];}
      }
      [person.ax,person.ay]=best;taken.push(person);
    }
    nodes.forEach(node=>{
      node.px=node.ax*width;node.py=node.ay*height;
      node.link.style.left=(node.ax*100)+'%';node.link.style.top=(node.ay*100)+'%';
      const labelY=node.ay<.11 || (node.kind==='event' && node.ay>.66) ? 16 : -16;
      node.link.style.setProperty('--ly',labelY+'px');
    });
    edges.forEach((line,index)=>{line.curve=bend([line.start.px,line.start.py],[line.end.px,line.end.py],(index%2 ? -1:1)*(line.type==='spine'?.21:.36));});
  }
  function drawFibre(ctx,curve,strength,color,random) {
    const ribs=Math.round(strength*3)+1;
    for(let strand=0;strand<ribs;strand++) {
      const spread=(random()-.5)*strength*4;
      const fibre=[curve[0],[curve[1][0]+spread,curve[1][1]-spread*1.3],[curve[2][0]-spread*.5,curve[2][1]+spread],curve[3]];
      path(ctx,fibre);ctx.lineWidth=strand===0 ? .95 : .45+random()*.45;ctx.strokeStyle=`rgba(${color},${strand===0 ? .83 : .16+random()*.26})`;ctx.stroke();
    }
  }
  function cable(ctx,curve,amount,random) {
    const samples=Array.from({length:43},(_,index)=>point(curve,index/42));
    for(let strand=0;strand<17;strand++){
      const warp=(random()-.42)*amount, phase=random()*fullTurn, twist=2+random()*2.4;
      const grains=[];
      ctx.beginPath();
      samples.forEach(([left,top],index)=>{
        const part=index/42,next=samples[Math.min(42,index+1)],prev=samples[Math.max(0,index-1)], angle=Math.atan2(next[1]-prev[1],next[0]-prev[0]);
        const offset=warp*Math.pow(Math.sin(part*Math.PI),.65)*(.39+.72*Math.sin(part*twist*Math.PI+phase))*(1+.21*Math.cos(part*17+phase));
        const px=left-Math.sin(angle)*offset,py=top+Math.cos(angle)*offset;if(index)ctx.lineTo(px,py);else ctx.moveTo(px,py);
        if(index%3===1 && strand%3===0) grains.push([px,py]);
      });
      ctx.strokeStyle=strand%3===0?'rgba(255,183,120,.48)':'rgba(242,65,104,.30)';ctx.lineWidth=strand%4===0?.8:.43;ctx.stroke();
      for(const grain of grains)disc(ctx,...grain,.42,`rgba(255,194,162,${.45+random()*.3})`);
    }
  }
  function tissue(ctx,random) {
    const left=core.px,top=core.py,scale=clamp(width/390,.88,1.55),quiet=events.length<3;
    const veins=quiet?6:10;
    for(let vein=0;vein<veins;vein++){
      const angle=(vein+.25+random()*.48)*fullTurn/veins,extent=(.61+random()*.27)*Math.hypot(width,height);
      const axis=[Math.cos(angle),Math.sin(angle)], across=[-axis[1],axis[0]], swing=(vein%2?1:-1)*(.11+random()*.13)*extent;
      const pos=(along,off)=>[left+axis[0]*along+across[0]*off,top+axis[1]*along+across[1]*off];
      const origin=pos(2,0), end=pos(extent,0), curve=[origin,pos(extent*.25,swing*.14),pos(extent*.57,swing),end];
      const pale=vein%3===0?'189,77,152':vein%3===1?'237,76,70':'204,44,100';
      const strength=quiet?.65:1;
      for(let strand=0;strand<(quiet?7:12);strand++){
        const wave=random()*fullTurn, breadth=(4+random()*22)*scale;
        ctx.beginPath();
        for(let section=0;section<=38;section++){
          const part=section/38,base=point(curve,part),off=breadth*Math.sin(part*Math.PI*.82)*Math.sin(part*10+wave)*(.5+part);
          const px=base[0]+across[0]*off,py=base[1]+across[1]*off;
          if(!section)ctx.moveTo(px,py);else ctx.lineTo(px,py);
        }
        ctx.lineWidth=strand===0?1.2:.55;ctx.strokeStyle=`rgba(${pale},${(.09+random()*.23)*strength})`;ctx.stroke();
      }
      for(let twig=0;twig<(quiet?9:18);twig++){
        const part=.17+random()*.76, root=point(curve,part), reach=(6+random()*24)*scale, sign=random()<.5?1:-1;
        const tip=[root[0]+axis[0]*reach+across[0]*sign*reach*.56,root[1]+axis[1]*reach+across[1]*sign*reach*.56];
        path(ctx,bend(root,tip,sign*.34));ctx.strokeStyle=`rgba(${pale},${.10+random()*.20})`;ctx.lineWidth=.55;ctx.stroke();disc(ctx,...tip,.48,`rgba(${pale},.6)`);
      }
    }
  }
  function cell(ctx,node,random) {
    const central=node===core, fire=central?'255,89,46':'237,55,99', scale=clamp(width/390,.86,1.48);
    const size=(central ? (events.length<3 ? 29:20) : 6.5+random()*2.8)*scale;
    const left=node.px, top=node.py, count=central?12:6, arms=[];
    halo(ctx,left,top,size*5,fire,central?1:.72);
    for(let limb=0;limb<count;limb++) {
      const angle=(limb+random()*.65)*fullTurn/count, length=size*(2.7+random()*(central?3.4:2.5));
      const tangent=angle+(random()-.5)*1.25;
      const end=[left+Math.cos(angle)*length,top+Math.sin(angle)*length];
      const fibre=[[left,top],[left+Math.cos(tangent)*size*1.4,top+Math.sin(tangent)*size*1.4],[end[0]-Math.cos(angle+.64)*length*.47,end[1]-Math.sin(angle+.64)*length*.47],end];
      drawFibre(ctx,fibre,central?1.6:.85,fire,random);arms.push({angle:tangent,reach:.74+random()*.53});
      for(let fork=0;fork<(central?4:2);fork++) {
        const root=point(fibre,.32+random()*.59), turn=angle+(random()>.5?1:-1)*(.28+random()*.97), twig=length*(.22+random()*.52);
        const tip=[root[0]+Math.cos(turn)*twig,root[1]+Math.sin(turn)*twig], forkline=bend(root,tip,(random()-.5)*.61);
        path(ctx,forkline);ctx.lineWidth=.45;ctx.strokeStyle=`rgba(${fire},${.14+random()*.35})`;ctx.stroke();
        if (fork%2===0) disc(ctx,...tip,.56,`rgba(${fire},.75)`);
      }
    }
    arms.sort((left,right)=>left.angle-right.angle);
    ctx.save();ctx.translate(left,top);
    for(let ring=0;ring<8;ring++) {
      const radius=size*(1-ring*.092);ctx.beginPath();
      for(let step=0;step<=132;step++) {
        const angle=step*fullTurn/132;
        let reach=.57+.09*Math.sin(3*angle+ring*.13);
        for(const arm of arms) reach+=arm.reach*Math.pow(Math.max(0,Math.cos(angle-arm.angle)),central?70:38);
        const lon=Math.cos(angle)*radius*reach, lat=Math.sin(angle)*radius*reach;
        if(step===0) ctx.moveTo(lon,lat);else ctx.lineTo(lon,lat);
      }
      ctx.closePath();ctx.fillStyle=ring===0?`rgba(${fire},.19)`:`rgba(${fire},.06)`;ctx.fill();ctx.lineWidth=.45;ctx.strokeStyle=`rgba(${central?'255,185,103':'255,131,135'},${.32-ring*.022})`;ctx.stroke();
    }
    halo(ctx,0,0,size*1.68,central?'255,146,65':fire,1);
    if(central){
      for(let grain=0;grain<280;grain++){
        const angle=random()*fullTurn, radius=size*(.3+random()*1.11)*(1+.18*Math.cos(angle*4));
        disc(ctx,Math.cos(angle)*radius,Math.sin(angle)*radius,.2+random()*.53,`rgba(255,213,160,${random()*.62+.12})`);
      }
      const nucleus=ctx.createRadialGradient(-size*.14,-size*.11,0,0,0,size*.55);
      nucleus.addColorStop(0,'#ffe0a1');nucleus.addColorStop(.30,'#feac55');nucleus.addColorStop(.64,'#c95030');nucleus.addColorStop(.86,'#92283a');nucleus.addColorStop(1,'#ffc184');
      ctx.beginPath();ctx.ellipse(0,0,size*.55,size*.46,-.5,0,fullTurn);ctx.fillStyle=nucleus;ctx.fill();ctx.strokeStyle='#ffbe75';ctx.lineWidth=.85;ctx.stroke();
    }
    if(!central)disc(ctx,-size*.1,-size*.04,size*.34,'#ffbbb4');disc(ctx,-size*.14,-size*.07,size*(central?.105:.13),'#fff6e4');ctx.restore();
  }
  function buildArt() {
    cached=document.createElement('canvas');cached.width=canvas.width;cached.height=canvas.height;
    const ctx=cached.getContext('2d'),random=rng(92714+events.length);ctx.scale(ratio,ratio);
    halo(ctx,core.px,core.py,width*.53,'139,34,58',.72);halo(ctx,width*.86,height*.68,width*.31,'91,35,113',.36);
    const count=clamp(Math.round(width*height/1270),45,220);
    for(let index=0;index<count;index++){
      const left=random()*width, top=random()*height;disc(ctx,left,top,random()*.65+.23,`rgba(245,181,182,${random()*.44+.1})`);
    }
    tissue(ctx,random);ctx.strokeStyle='#694254';ctx.lineWidth=.65;
    for(let mark=12;mark<height-8;mark+=12){const reach=mark%48===0?6:3;ctx.beginPath();ctx.moveTo(0,mark);ctx.lineTo(reach,mark);ctx.moveTo(width-reach,mark);ctx.lineTo(width,mark);ctx.stroke();}
    for(let index=0;index<edges.length;index++){
      const line=edges[index], spine=line.type==='spine', color=spine?'255,110,79':line.type==='branch'?'177,131,247':'255,85,148';
      if(spine){path(ctx,line.curve);ctx.lineWidth=7;ctx.strokeStyle='rgba(250,65,56,.09)';ctx.stroke();cable(ctx,line.curve,clamp(width/19,16,32),random);}
      drawFibre(ctx,line.curve,spine?2.8:.5,color,random);
      if(spine) for(let step=1;step<18;step++) {
        const location=point(line.curve,step/18);disc(ctx,location[0]+(random()-.5)*6,location[1]+(random()-.5)*6,.45,`rgba(${color},.72)`);
      }
    }
    events.filter(node=>node!==core).forEach(node=>cell(ctx,node,random));
    coreRadius=Math.ceil((events.length<3?260:182)*clamp(width/390,.86,1.48));
    coreArt=document.createElement('canvas');coreArt.width=coreArt.height=Math.ceil(coreRadius*2*ratio);
    const cellPen=coreArt.getContext('2d');cellPen.scale(ratio,ratio);cellPen.translate(coreRadius-core.px,coreRadius-core.py);cell(cellPen,core,random);
    ctx.drawImage(coreArt,core.px-coreRadius,core.py-coreRadius,coreRadius*2,coreRadius*2);
    for(const node of [...people,...outputs]){
      ctx.save();ctx.translate(node.px,node.py);const person=node.kind==='contact', tint=person?'181,139,255':'253,89,155';halo(ctx,0,0,15,tint,.7);
      if(person)ctx.rotate(Math.PI/4);ctx.strokeStyle=person?'#c5aafa':'#fb81ae';ctx.lineWidth=1.15;ctx.fillStyle='#241427';ctx.fillRect(-3.6,-3.6,7.2,7.2);ctx.strokeRect(-3.6,-3.6,7.2,7.2);ctx.fillStyle='#f4dff3';ctx.fillRect(-1,-1,2,2);ctx.restore();
    }
    stars=Array.from({length:clamp(Math.floor(width*height/5200),10,53)},()=>({ax:random(),ay:random(),seed:random()*fullTurn}));
  }
  function miniature(){
    const ns='http://www.w3.org/2000/svg';small.replaceChildren();
    function make(tag,attrs){const shape=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([key,value])=>shape.setAttribute(key,value));small.append(shape);return shape;}
    edges.forEach(line=>make('line',{x1:line.start.ax*104,y1:line.start.ay*44,x2:line.end.ax*104,y2:line.end.ay*44,stroke:line.type==='spine'?'#dc775c':'#825d90','stroke-width':line.type==='spine'?1.1:.7}));
    for(const node of nodes)node.mini=make('circle',{cx:node.ax*104,cy:node.ay*44,r:1.8,fill:node.kind==='event'?'#e98368':'#b391d3'});
    updateMini();
  }
  function updateMini(){for(const node of nodes){if(!node.mini)continue;node.mini.setAttribute('r',node===active?3.8:1.8);node.mini.setAttribute('stroke',node===active?'#fff1d9':'none');}get('.relay-text').textContent=active.title;get('.locator').textContent='定位 / '+active.title;}
  function germinate(part){
    const finish=clamp((part-.43)/.57), blend=finish*finish*(3-2*finish);
    pen.globalAlpha=.055+.945*blend;pen.drawImage(cached,0,0,width,height);pen.globalAlpha=1-blend;
    const swell=coreRadius*(.84+.16*Math.sin(Math.min(1,part*4)*Math.PI/2));
    halo(pen,core.px,core.py,swell*.45,'255,90,47',.82);pen.drawImage(coreArt,core.px-swell,core.py-swell,swell*2,swell*2);
    for(const line of edges){
      const reverse=line.type==='spine'&&line.end.birth<line.start.birth, source=reverse?line.end:line.start;
      const growth=clamp((part-source.birth)/(.76/depth)),spine=line.type==='spine';if(!growth)continue;
      const steps=Math.ceil(growth*24);pen.beginPath();let tip;
      for(let step=0;step<=steps;step++){const pos=growth*step/steps;tip=point(line.curve,reverse?1-pos:pos);if(step)pen.lineTo(...tip);else pen.moveTo(...tip);}
      pen.lineWidth=spine?4:2;pen.strokeStyle=spine?'#ff653f39':'#c591f42b';pen.stroke();pen.lineWidth=spine?1.45:.9;pen.strokeStyle=spine?'#ffa066':'#cc9cf3';pen.stroke();
      if(growth<1){halo(pen,...tip,spine?12:6,spine?'255,113,57':'190,130,247',1);disc(pen,...tip,spine?2.1:1.35,'#fff0c8');}
    }
    for(const node of events){const wake=clamp((part-node.birth)*11);if(node!==core&&wake){halo(pen,node.px,node.py,6+12*wake,'255,79,95',.9);disc(pen,node.px,node.py,2.1*wake,'#ffd3a5');}}
    pen.globalAlpha=1;
  }
  function draw(now){
    pen.setTransform(ratio,0,0,ratio,0,0);pen.clearRect(0,0,width,height);
    const still=motion.matches, time=still?0:elapsed*.001, opening=grown||still ? 1:clamp((now-born)/1380);
    if(opening>=1){grown=true;if(coreArt){coreArt.width=coreArt.height=1;coreArt=null;}}
    const driftX=still?0:Math.sin(time*.52)*1.8, driftY=still?0:Math.sin(time*.68)*1.25;
    pen.save();pen.translate(driftX,driftY);
    if(opening<1){
      germinate(opening);pen.restore();return;
    }
    pen.drawImage(cached,0,0,width,height);
    halo(pen,core.px,core.py,(events.length<3?37:26)*(1+.1*Math.sin(time*2)), '255,145,74',.52+.22*Math.sin(time*2));
    if(!still){
      for(const dust of stars){const phase=time*.30+dust.seed;disc(pen,dust.ax*width+Math.sin(phase)*4,dust.ay*height+Math.cos(phase)*3,.65,`rgba(255,160,161,${.3+.22*Math.sin(phase)})`);}
      for(const [index,line] of edges.entries()){
        const spine=line.type==='spine', part=(time*(spine?.27:.17)+index*.37)%1;
        const bright=point(line.curve,part), tail=point(line.curve,Math.max(0,part-.085));
        const highlight=line.start===(hover||active)||line.end===(hover||active);
        pen.beginPath();pen.moveTo(...tail);pen.lineTo(...bright);pen.strokeStyle=spine?'#ff975c':highlight?'#e5b9ff':'#a57da8';pen.lineWidth=spine?1.7:1;pen.stroke();
        if(spine)halo(pen,...bright,5.5,'255,137,73',.8);
        disc(pen,...bright,spine?1.75:1.15,spine?'#fff0cb':'#e9c5ff');
      }
    }
    const chosen=hover||active;
    edges.filter(line=>line.type==='branch'&&(line.start===chosen||line.end===chosen)).forEach(line=>{path(pen,line.curve);pen.lineWidth=1.55;pen.strokeStyle='#d6b4efb0';pen.stroke();});
    const rim=(chosen===core?23:12)+Math.sin(time*2)*1.2;
    pen.lineWidth=1;pen.strokeStyle='#ffe4c7';
    for(let arc=0;arc<3;arc++){const angle=arc*fullTurn/3+time*.28;pen.beginPath();pen.arc(chosen.px,chosen.py,rim,angle,angle+1.18);pen.stroke();}
    pen.restore();
  }
  function tick(now){frame=0;if(!visible||document.hidden)return;
    if(now-previous>=31||motion.matches){elapsed+=previous<0?0:Math.min(now-previous,65);previous=now;draw(now);}
    if(!motion.matches)frame=requestAnimationFrame(tick);
  }
  function schedule(){if(!cached||!visible||document.hidden)return;if(motion.matches){draw(performance.now());return;}if(!frame)frame=requestAnimationFrame(tick);}
  function pause(){cancelAnimationFrame(frame);frame=0;previous=-100;}
  function resize(){const nextWidth=scope.clientWidth,nextHeight=scope.clientHeight,nextRatio=Math.min(window.devicePixelRatio||1,2);if(!nextWidth||!nextHeight||(nextWidth===width&&nextHeight===height&&ratio===nextRatio))return;
    width=nextWidth;height=nextHeight;ratio=nextRatio;canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
    place();buildArt();miniature();if(visible&&!document.hidden)draw(performance.now());schedule();}
  function select(node){if(!node)return;active.link.removeAttribute('aria-current');active.card.classList.remove('current');active=node;
    node.link.setAttribute('aria-current','location');node.card.classList.add('current');updateMini();schedule();}
  function track(){scrollFrame=0;
    const pinned=!wide.matches&&get('.reader').getBoundingClientRect().top<=1;rail.classList.toggle('pinned',pinned);
    if(!window.IntersectionObserver){const rect=scope.getBoundingClientRect();visible=rect.bottom>0&&rect.top<innerHeight;if(!visible)pause();else schedule();}
    if(locked||(!wide.matches&&!pinned))return;
    const line=Math.min(innerHeight*.34,285);let best=null, distance=Infinity;
    for(const node of nodes){const rect=node.card.getBoundingClientRect();if(rect.bottom<=0||rect.top>=innerHeight)continue;
      const score=Math.max(rect.top-line,line-rect.bottom,0);if(score<distance){best=node;distance=score;}}
    if(best&&best!==active)select(best);
  }
  function onScroll(){if(window.scrollY>3)grown=true;hover=null;if(!scrollFrame)scrollFrame=requestAnimationFrame(track);}
  function jump(node){locked=node;grown=true;hover=null;select(node);node.card.focus({preventScroll:true});
    const topOff=Math.max(0,node.card.getBoundingClientRect().top+window.scrollY-102);
    try{window.scrollTo({top:topOff,behavior:motion.matches?'auto':'smooth'});}catch(e){node.card.scrollIntoView({block:'start'});}
    node.card.classList.remove('flash');void node.card.offsetWidth;node.card.classList.add('flash');}
  nodes.forEach(node=>{
    node.link.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();jump(node);});
  });
  document.addEventListener('click',event=>{const link=event.target.closest('a');if(!link||event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
    if(link===rail){event.preventDefault();locked=active;grown=true;active.link.focus({preventScroll:true});get('#atlas').scrollIntoView({behavior:motion.matches?'auto':'smooth'});return;}
    const href=link.getAttribute('href')||'';if(href.startsWith('#')&&byId.has(href.slice(1))){event.preventDefault();jump(byId.get(href.slice(1)));}});
  for(const type of ['touchstart','wheel','pointerdown','keydown'])window.addEventListener(type,()=>{locked=null;},{passive:true});
  nodes.forEach(node=>{const peek=()=>{hover=node;schedule();}, clear=()=>{hover=null;schedule();};node.link.addEventListener('pointerenter',event=>{if(event.pointerType==='mouse')peek();});node.link.addEventListener('pointerleave',clear);node.link.addEventListener('focus',peek);node.link.addEventListener('blur',clear);});
  document.documentElement.classList.add('mapped','enhanced');resize();select(core);track();
  window.addEventListener('scroll',onScroll,{passive:true});window.addEventListener('resize',()=>{resize();track();},{passive:true});
  if(window.ResizeObserver)new ResizeObserver(resize).observe(scope);
  if(window.IntersectionObserver){new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;if(visible)schedule();else pause();}).observe(scope);
    const arrival=new IntersectionObserver(entries=>{for(const item of entries)if(item.isIntersecting){item.target.classList.add('arrive');arrival.unobserve(item.target);}});events.forEach(node=>arrival.observe(node.card));}
  document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();else schedule();});
  const motionChange=()=>{pause();grown=true;schedule();};if(motion.addEventListener)motion.addEventListener('change',motionChange);else motion.addListener(motionChange);
})();
