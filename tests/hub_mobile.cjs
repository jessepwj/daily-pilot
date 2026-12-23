// Exercise real mirror callbacks with delayed replies and a fake native bridge.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[2], 'utf8').split('<script>')[1].split('</script>')[0];
const uploads = [], dropped = [], watched = [];
let hosts = [];
const requests = [], cancelled = [], timers = new Map(), store = new Map();
let nextTimer = 1;
const fields = {};
const get = id => fields[id] ||= {
  value: '', style: {}, classList: {add(){}, remove(){}, contains(){return false;}, toggle(){}},
  setAttribute(){}, querySelectorAll(){return [];}, addEventListener(){}, focus(){}
};
const context = {
  document: {visibilityState:'visible', getElementById:get, addEventListener(){}, querySelector(){return null;}, querySelectorAll(){return [];}},
  window: {addEventListener(){}, localStorage: {getItem:k=>store.get(k), setItem:(k,v)=>store.set(k,v)},
    DP_PC: {hubRequest:(id,host,verb,path,body)=>requests.push({id,host,verb,path,body}), hubCancel:id=>cancelled.push(id),
      hubUpload:(id,host,localId)=>uploads.push({id,host,localId}), clearPicked:id=>dropped.push(id),
      state:()=>JSON.stringify({skin:'swiss', hosts}), setDefault:id=>hosts.forEach(h=>h.default_host = h.id === id),
      watchSession:j=>watched.push(JSON.parse(j))}},
  setTimeout(fn,ms) {timers.set(++nextTimer,fn); return nextTimer;},
  clearTimeout(id) {timers.delete(id);}
};
const cut = source.indexOf('  /* Bind events */');
assert.ok(cut > 0);
vm.runInNewContext(source.slice(0,cut) + `
  renderSidebar = syncSidebarBadge = autoGrow = syncSendBtn = renderStream = applyTheme = function(){};
  activeHostId = 'local';
  currentDetail = {tool:'claude', id:'first', messages:[{seq:1,markdown:'abc'}], status:'idle'};
  window.test = {
    refreshCurrent, cancelActivePoll, schedulePoll, openLeft, restoreQueuedText, hydrateSnapshot, rememberDetail,
    writeSnapshotNow, trimDetailForSnap, mergeIncomingMessages, knownMark, mergeOptimisticMsgs, lastSaidSeq, getOptList, rowsOf, workFacts,
    saveUnsent, loadUnsent, dispatchOptimisticSend, retryOptimisticMsg, dropPictures, putBackPictures, fetchPic, restoreDraft, onSendOrStop,
    takeAgents, hydrateAgents, toolNames, labelOf, iconOf, moveSession, names: () => agents.map(a => a.tool), goTo(t) {activeTool = t;},
    forget() {optimisticByKey = {}; uploadedAs = {};}, strip: () => pendingAtts, at(d) {currentDetail = d;},
    view: () => ({currentDetail, sessionsByTool, etagCache, bootstrapEtag, detailCache, pending,
                  activePollReqId, pollTimer, draftsByKey}),
    loadLocalState, useHost, hostName, host: () => activeHostId, sids: () => activeSessionIdByTool,
    switchTool(t) {activeTool = t; ++loadEpoch;},
    show(k) {currentDetail = detailCache[k];},
    clear() {detailCache = {};},
    nextHost() {activeHostId = 'other';}
  };
})();`,context);
const app = context.window.test;
const reply = (id, data) => context.window.__dpHubCb(id,JSON.stringify(data));
const plain = v => JSON.parse(JSON.stringify(v));
function receiving() {
  const m = (seq, role, markdown, extra) => ({seq, role, markdown, key: 'k' + seq, ...extra});
  const held = [m(1,'user','a'), m(2,'assistant','b'), m(3,'assistant','正在执行…')];
  assert.equal(app.knownMark(held), '2:k2');
  assert.equal(app.knownMark([m(1,'user','a')]), '');
  const texts = list => plain(list).map(x => x.markdown);
  // everything after 2 is replaced, also a line that is gone on the computer
  assert.deepEqual(texts(app.mergeIncomingMessages(held, [m(3,'assistant','c'), m(4,'user','d')], true, 2)), ['a','b','c','d']);
  assert.deepEqual(texts(app.mergeIncomingMessages(held, [], true, 2)), ['a','b']);
  // the lists did not match: the computer's tail is the truth
  assert.deepEqual(texts(app.mergeIncomingMessages(held, [m(7,'user','x')], false, 0)), ['x']);
  // details the user already opened stay
  const opened = [m(1,'user','a'), m(2,'assistant','b',{thinking:'整段', thinking_lazy:false}), m(3,'assistant','c')];
  assert.equal(plain(app.mergeIncomingMessages(opened, [m(2,'assistant','b',{thinking:'整…', thinking_lazy:true})], true, 1))[1].thinking, '整段');
  // the same words again: the new bubble is not taken for the old message, and goes away when the real one arrives
  const bubble = (id, markdown, seen) => app.getOptList('claude','s').push({_optId:id, markdown, ts_ms:Date.now(), afterSeq:app.lastSaidSeq({messages:seen}), state:'sent'});
  bubble('o1', '继续', [m(1,'user','继续'), m(2,'assistant','好')]);
  const old = [m(1,'user','继续'), m(2,'assistant','好')];
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',old)), ['继续','好','继续']);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',old.concat([m(3,'user','继续')]))), ['继续','好','继续']);
  // sent into a running answer: it takes that answer's place in the count and is still the same message
  const going = [m(1,'user','做这个'), m(2,'assistant','正在做')];
  bubble('o2', '插一句', going);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',going)), ['做这个','正在做','插一句']);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',[m(1,'user','做这个'), m(2,'user','插一句'), m(3,'assistant','正在做')])), ['做这个','插一句','正在做']);
  // the same twice in a row are two, whenever they arrive
  bubble('o3', '继续', old); bubble('o4', '继续', old);
  const one = old.concat([m(3,'user','继续')]);
  for (let i = 0; i < 2; i++) assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',one)), ['继续','好','继续','继续']);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',one.concat([m(4,'user','继续')]))), ['继续','好','继续','继续']);
  // a short word inside a longer message is not that message
  bubble('o5', '好', old);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',old.concat([m(3,'user','好的，接着做')]))), ['继续','好','好的，接着做','好']);
  app.forget();
}
async function pictures() {
  const tick = () => new Promise(r => setImmediate(r)), last = a => a[a.length - 1];
  const here = {tool:'claude', id:'pic', title:'t', messages:[], status:'idle'};
  const send = (o, ids) => { app.at(here); app.getOptList('claude','pic').push(o); return app.dispatchOptimisticSend('claude','pic','t',o,ids,''); };
  // the picture is on the computer, the message did not go: sending again uses that picture, it is not sent up twice
  const op = {_optId:'p1', cid:'c1', markdown:'', images:['data:x'], ts_ms:Date.now(), state:'uploading', attLocalIds:['L1']};
  let going = send(op, ['L1']);
  reply(last(uploads).id, {ok:true, attachment_id:'A1.jpg'}); await tick();
  assert.deepEqual(JSON.parse(last(requests).body).attachment_ids, ['A1.jpg']);
  reply(last(requests).id, {ok:false, code:'hub_offline', error:'连不上'}); await going;
  assert.equal(op.state, 'failed');
  // the app closes and opens again: message, picture and thumbnail are still there, and go out
  app.forget(); app.loadUnsent();
  const back = app.getOptList('claude','pic')[0];
  assert.deepEqual([back.state, plain(back.images), plain(back.attLocalIds)], ['failed', ['data:x'], ['L1']]);
  const n = uploads.length;
  app.retryOptimisticMsg(back._optId); await tick();
  assert.equal(uploads.length, n);
  assert.deepEqual(JSON.parse(last(requests).body).attachment_ids, ['A1.jpg']);
  // the computer has cleaned that picture up: the next try says so instead of leaving it out
  reply(last(requests).id, {ok:false, code:'invalid_attachment', error:'附件不存在或已过期'}); await tick();
  app.retryOptimisticMsg(back._optId); await tick();
  assert.equal(last(uploads).localId, 'L1');
  reply(last(uploads).id, {ok:false, error:'本地图片已失效，请重新选择'}); await tick();
  assert.equal(back.errText, '本地图片已失效，请重新选择');
  // two pictures, the app is closed after the first went up: that one is not asked of the phone again
  app.forget(); app.at(here);
  send({_optId:'p3', cid:'c3', markdown:'两张', images:[], ts_ms:Date.now(), state:'uploading', attLocalIds:['L5','L6']}, ['L5','L6']);
  reply(uploads.at(-2).id, {ok:true, attachment_id:'A5.jpg'}); await tick();
  app.forget(); app.loadUnsent(); app.retryOptimisticMsg(app.getOptList('claude','pic').at(-1)._optId); await tick();
  assert.deepEqual(uploads.slice(-3).map(u => u.localId), ['L5','L6','L6']);
  app.forget(); app.saveUnsent(); app.at(here);
  // dropped: the file kept on the phone goes too; taken back to edit: the picture is in the strip again
  app.dropPictures(['L1']); assert.deepEqual(dropped, ['L1']);
  app.restoreDraft('claude','pic');
  app.putBackPictures('claude','pic',['L2'],['data:y']);
  assert.deepEqual(plain(app.strip()), [{local_id:'L2', thumb:'data:y'}]);
  // pictures stay with their conversation: another one neither shows nor sends them
  app.putBackPictures('claude','other',['L3'],[]);
  app.restoreDraft('claude','other'); assert.deepEqual(plain(app.strip()).map(a => a.local_id), ['L3']);
  app.restoreDraft('claude','pic'); assert.deepEqual(plain(app.strip()).map(a => a.local_id), ['L2']);
  assert.deepEqual(dropped, ['L1']);
  // the app is closed between the picture going up and the message going out: the next start knows the picture is there
  app.forget(); app.at(here);
  going = send({_optId:'p2', cid:'c2', markdown:'看图', images:[], ts_ms:Date.now(), state:'uploading', attLocalIds:['L4']}, ['L4']);
  reply(last(uploads).id, {ok:true, attachment_id:'A4.jpg'}); await tick();
  app.forget(); app.loadUnsent();
  app.retryOptimisticMsg(app.getOptList('claude','pic')[0]._optId); await tick();
  assert.deepEqual([last(uploads).localId, JSON.parse(last(requests).body).attachment_ids], ['L4', ['A4.jpg']]);
  assert.equal(uploads.filter(u => u.localId === 'L4').length, 1);
  // waiting in line, then the computer says the picture is gone: the old name is not used again (the phone then asks to choose it anew)
  app.at({...here, status:'running'}); let up = uploads.length;
  going = app.onSendOrStop(); reply(last(uploads).id, {ok:true, attachment_id:'A2.jpg'}); await tick();
  reply(last(requests).id, {ok:false, code:'invalid_attachment'}); await going;
  assert.deepEqual(plain(app.strip()).map(a => a.local_id), ['L2']);
  going = app.onSendOrStop(); assert.equal(uploads.length, up + 2); reply(last(uploads).id, {ok:false, error:'x'}); await going;
  // a preview: a bad connection is not "gone", the computer saying so is
  const el = {getAttribute: k => ({'data-tool':'claude','data-sid':'pic','data-ref':'r1'})[k]};
  let got = app.fetchPic(el, 360); reply(last(requests).id, {ok:false, code:'hub_offline'}); assert.equal(await got, null);
  got = app.fetchPic(el, 360); reply(last(requests).id, {ok:false, code:'image_gone'}); assert.equal(await got, '');
}
function folding() {
  let n = 0;
  const m = (role, markdown, steps = 0, extra = {}) => ({seq: ++n, role, markdown, ts_ms: n * 60000, tag: '', steps: Array.from({length: steps}, (_, i) => ({summary: 's' + n + i})), ...extra});
  const see = (status, ...messages) => { n = 0; return plain(app.rowsOf({status, messages})).map(r => r.kind === 'work' ? [r.id, r.live, app.workFacts(r).label] : r.kind === 'note' ? [r.id, r.text] : [r.id]); };
  const work = () => [m('user','改一下'), m('assistant','先看看',1), m('assistant','找到了',4), m('user','（上下文已压缩延续）',0,{tag:'系统'}), m('assistant','改好了',3)];
  // done: one line and the last answer, whatever was said in between
  assert.deepEqual(see('idle', ...work()), [['m1'], ['w2','','做了 8 步'], ['m5']]);
  // still at it: the first words and the last two stay, and the last line says what it does
  assert.deepEqual(see('running', ...work(), m('assistant','还差测试',1), m('assistant','',2)),
    [['m1'], ['w2','','s20'], ['m2'], ['w3','','做了 7 步'], ['m5'], ['w6','','s60'], ['m6'], ['w7','run','正在：s71']]);
  assert.deepEqual(see('running', m('user','在吗')), [['m1'], ['live','run','正在想…']]);
  assert.deepEqual(see('waiting_user', m('user','选'), m('assistant','两个做法',1), m('assistant','',1)), [['m1'], ['w2','','s20'], ['m2'], ['w3','ask','等你回应：s30']]);
  // an answer is never folded away by what a timer or a finished background job sets off later
  const end = {end: true};
  assert.deepEqual(see('idle', m('user','几点'), m('assistant','查',1), m('assistant','三点',1,end), m('assistant','测试也过了',1,end),
      m('user','巡检',0,{tag:'定时'}), m('assistant','看看',1), m('assistant','正常',2,end), m('user','巡检',0,{tag:'定时'}), m('assistant','',1)),
    [['m1'], ['w2','','做了 2 步'], ['m3'], ['w4','','s40'], ['m4'], ['w5','','定时：巡检'], ['m7'], ['w8','','定时：巡检'], ['none','它停下了，这一轮一个字没写']]);
  assert.deepEqual(see('idle', m('user','查一下'), m('assistant','',1,end)), [['m1'], ['w2','','s20'], ['none','它停下了，这一轮一个字没写']]);
  assert.deepEqual(see('idle', m('user','查一下'), m('assistant','',1,end), m('user','继续',0,{_optId:'o9'})), [['m1'], ['w2','','s20'], ['oo9']]);
  // stopped, mail, a message still on its way, and a page that starts in the middle of an answer
  assert.deepEqual(see('idle', m('assistant','接着上页',2), m('user','停'), m('user','（已停止）',0,{tag:'中断',ts_ms:0}), m('user','来信',0,{tag:'来自 值班'}), m('user','路上',0,{_optId:'o1'})),
    [['w1','','做了 2 步'], ['m1'], ['m2'], ['m3','已停止'], ['m4'], ['oo1']]);
  assert.deepEqual(see('idle', m('user','（上下文已压缩延续）',0,{tag:'系统'})), [['w1','','前面的内容太长，已自动压缩']]);
  // one more while it is still at the last one; the first message after an answer or a stop; one while it works
  const going = {_optId:'o2'};
  assert.deepEqual(see('running', m('user','数数'), m('user','插一句',0,going)), [['m1'], ['live','run','正在想…'], ['oo2']]);
  assert.deepEqual(see('running', m('user','数数'), m('assistant','好',0,end), m('user','再来',0,going)), [['m1'], ['m2'], ['oo2']]);
  assert.deepEqual(see('running', m('user','停'), m('user','（已停止）',0,{tag:'中断',ts_ms:0}), m('user','再来',0,going)), [['m1'], ['m2','已停止'], ['oo2']]);
  assert.deepEqual(see('running', m('user','数数'), m('assistant','',1), m('user','插一句',0,going)), [['m1'], ['w2','run','正在：s20'], ['oo2']]);
}
function whateverIsOpen() {
  const four = ['claude','antigravity','codex','gemini'];
  app.hydrateAgents();
  assert.deepEqual(plain(app.names()), four); // nothing heard from the computer yet, or an older one: as it always was
  app.takeAgents(undefined); assert.deepEqual(plain(app.names()), four);
  app.takeAgents([{tool:'grok-bot', label:'Grok <b>Bot</b>', generic:true, bundle:'x'}, {tool:'gemini', label:'Gemini'}, {tool:'claude', label:'Claude'}]);
  assert.deepEqual(plain(app.names()), ['claude','gemini','grok-bot']); // the known ones keep their places
  assert.equal(app.labelOf('grok-bot'), 'Grok <b>Bot</b>');
  assert.match(app.iconOf('grok-bot'), /class="lt-ic"[^>]*>G</);
  const bar = get('appTabs').innerHTML;
  assert.match(bar, /data-ai="grok-bot"/); assert.doesNotMatch(bar, /<b>Bot/);
  assert.deepEqual(plain(app.view().sessionsByTool['grok-bot']), []);
  // closed on the computer while the phone is still looking at it: the tab stays until one goes elsewhere
  app.goTo('grok-bot'); app.takeAgents([{tool:'claude', label:'Claude'}]);
  assert.deepEqual(plain(app.toolNames()), ['claude','grok-bot']);
  app.goTo('claude'); assert.deepEqual(plain(app.toolNames()), ['claude']);
  assert.deepEqual(Object.keys(JSON.parse(store.get('dp_ai_agents_v1'))), ['local']); // remembered per computer
  // a new conversation gets its name after the first answer: draft, unsent message and place go along
  const v = app.view();
  v.draftsByKey['local|grok-bot:新对话'] = '写了一半';
  v.detailCache['grok-bot:新对话'] = {tool:'grok-bot', id:'新对话'};
  app.getOptList('grok-bot','新对话').push({_optId:'o9', markdown:'在路上'});
  app.moveSession('grok-bot','新对话','周报提纲');
  assert.deepEqual([v.draftsByKey['local|grok-bot:周报提纲'], v.draftsByKey['local|grok-bot:新对话']], ['写了一半', undefined]);
  assert.equal(app.getOptList('grok-bot','周报提纲')[0].markdown, '在路上');
  assert.ok(v.detailCache['grok-bot:周报提纲']);
  app.forget(); delete v.draftsByKey['local|grok-bot:周报提纲']; app.clear();
  store.delete('dp_ai_agents_v1'); app.takeAgents(four.map(t => ({tool:t, label:app.labelOf(t)})));
}
async function twoComputers() {
  const tick = () => new Promise(r => setImmediate(r)), last = a => a[a.length - 1];
  hosts = [{id:'local', name:'潘家的Mac', short:'Mac', default_host:true}, {id:'office', name:'办公室'}];
  assert.equal(app.loadLocalState(), false); // still the same one: nothing to load again
  assert.match(get('metaLink').innerHTML, /<b>Mac<\/b>/);
  const here = {tool:'claude', id:'a1', title:'t', messages:[], status:'idle', queued_items:[]};
  app.at(here); app.sids().claude = 'a1'; get('chatInput').value = '写了一半';
  // a message with a picture is on its way when the other computer is chosen: all of it goes to the first one
  const op = {_optId:'h1', cid:'h1', markdown:'图', images:[], ts_ms:Date.now(), state:'uploading', attLocalIds:['H1']};
  app.getOptList('claude','a1').push(op);
  const going = app.dispatchOptimisticSend('claude','a1','t',op,['H1'],{seq:3});
  assert.equal(last(uploads).host, 'local');
  assert.equal(app.useHost('office'), true);
  assert.deepEqual([app.host(), hosts[1].default_host, app.view().currentDetail, get('chatInput').value], ['office', true, null, '']);
  assert.deepEqual([plain(app.sids()), app.view().draftsByKey['local|claude:a1']], [{}, '写了一半']);
  assert.equal(Object.keys(app.view().detailCache).length, 0);
  assert.match(get('metaLink').innerHTML, /<b>办公室<\/b>/);
  reply(last(uploads).id, {ok:true, attachment_id:'H1.jpg'}); await tick();
  assert.deepEqual([last(requests).host, JSON.parse(last(requests).body).attachment_ids], ['local', ['H1.jpg']]);
  reply(last(requests).id, {ok:false, error:'没发出去'}); await going;
  // a conversation of the same name here does not show it, also after the app was closed; back there it is
  app.forget(); app.loadUnsent();
  const shown = () => plain(app.mergeOptimisticMsgs('claude','a1',[])).length;
  assert.equal(shown(), 0);
  assert.equal(app.useHost('nowhere'), false);
  app.useHost('local');
  assert.deepEqual([shown(), app.sids().claude], [1, 'a1']);
  app.at(here); app.retryOptimisticMsg(app.getOptList('claude','a1')[0]._optId); await tick();
  reply(last(requests).id, {ok:true}); await tick();
  assert.deepEqual([last(requests).host, last(watched).host_id, last(watched).session_id], ['local', 'local', 'a1']);
  // the one in use is taken off the list: on to the one that is left, and one needs no name
  hosts = hosts.filter(h => h.id !== 'local');
  assert.equal(app.loadLocalState(), true);
  assert.equal(app.host(), 'office');
  assert.doesNotMatch(String(get('metaLink').textContent), /办公室/);
  app.forget();
}
async function main() {
  receiving();
  folding();
  whateverIsOpen();
  const first = app.refreshCurrent(true);
  const id1 = requests.at(-1).id;
  const second = app.refreshCurrent(true);
  const id2 = requests.at(-1).id;
  assert.deepEqual(cancelled,[id1]);
  assert.equal((await first).cancelled,true);
  assert.equal(app.view().activePollReqId,id2);
  reply(id1,{ok:true,status:'error'});
  assert.equal(app.view().currentDetail.status,'idle');
  reply(id2,{ok:true,not_modified:true,_etag:'current'});
  assert.equal((await second).ok,true);
  assert.equal(Object.keys(app.view().pending).length,0);
  assert.ok(timers.has(app.view().pollTimer));
  context.document.visibilityState='hidden';
  app.schedulePoll(50);
  assert.ok(!timers.has(app.view().pollTimer));
  await app.refreshCurrent(true);
  assert.equal(requests.length,2);
  context.document.visibilityState='visible';

  app.openLeft();
  const old = requests.at(-1);
  assert.match(old.path,/sessions\?tool=claude/);
  app.switchTool('codex');
  reply(old.id,{ok:true,sessions:[{id:'wrong'}],_etag:'old'});
  await Promise.resolve();
  assert.equal(app.view().sessionsByTool.codex.length,0);
  get('chatInput').value='kept';
  app.restoreQueuedText('codex','another','recovered');
  assert.equal(get('chatInput').value,'kept');
  assert.equal(app.view().draftsByKey['local|codex:another'],'recovered');
  app.restoreQueuedText('claude','first','before');
  assert.equal(get('chatInput').value,'before\nkept');

  const key = 'claude:first';
  const state = app.view();
  state.sessionsByTool.claude = [{id:'first'}];
  state.detailCache[key] = {...state.currentDetail,messages:[
    {seq:1,markdown:'x'.repeat(9000)}, {seq:900001,_optId:'pending',markdown:'unsent'}
  ]};
  state.etagCache[key] = 'full';
  state.bootstrapEtag.claude = 'bootstrap';
  app.writeSnapshotNow();
  const snap = JSON.parse(store.get('dp_ai_snap_v1:local'));
  assert.equal(snap.etags,undefined);
  assert.equal(snap.bootstrapEtag,undefined);
  assert.equal(snap.details[key].messages.length,1);
  assert.equal(snap.details[key].messages[0].markdown.length,8000);
  app.clear();
  app.hydrateSnapshot();
  app.show(key);
  const fresh = app.refreshCurrent(true);
  const page = requests.at(-1);
  assert.doesNotMatch(page.path,/from_seq|_inm/);
  assert.match(page.path,/limit=18/);
  reply(page.id,{ok:true,session:{id:'first'},messages:[{seq:1,markdown:'full'}]});
  assert.equal((await fresh).ok,true);
  assert.equal(app.view().currentDetail._snapshot,undefined);
  for (let i=0; i<50; i++) app.rememberDetail('codex:'+i,{id:String(i)});
  assert.equal(Object.keys(app.view().detailCache).length,24);
  assert.ok(app.view().detailCache[key]);
  assert.ok(!app.view().detailCache['codex:0']);
  app.clear();
  app.nextHost();
  app.hydrateSnapshot();
  assert.equal(app.view().detailCache[key],undefined);
  await pictures();
  await twoComputers();
  console.log('mobile callbacks OK');
}
const watchdog = setTimeout(()=>{console.error('unsettled request');process.exit(1);},3000);
main().then(()=>clearTimeout(watchdog)).catch(err=>{console.error(err);process.exit(1);});
