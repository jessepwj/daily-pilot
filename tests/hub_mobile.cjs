// Exercise real mirror callbacks with delayed replies and a fake native bridge.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[2], 'utf8').split('<script>')[1].split('</script>')[0];
const requests = [], cancelled = [], timers = new Map(), store = new Map();
let nextTimer = 1;
const fields = {};
const get = id => fields[id] ||= {
  value: '', style: {}, classList: {add(){}, remove(){}, contains(){return false;}, toggle(){}},
  setAttribute(){}, querySelectorAll(){return [];}, addEventListener(){}, focus(){}
};
const context = {
  document: {visibilityState:'visible', getElementById:get, addEventListener(){}, querySelectorAll(){return [];}},
  window: {addEventListener(){}, localStorage: {getItem:k=>store.get(k), setItem:(k,v)=>store.set(k,v)},
    DP_PC: {hubRequest:(id,host,verb,path)=>requests.push({id,host,verb,path}), hubCancel:id=>cancelled.push(id)}},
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
    writeSnapshotNow, trimDetailForSnap, mergeIncomingMessages, knownMark, mergeOptimisticMsgs, getOptList,
    view: () => ({currentDetail, sessionsByTool, etagCache, bootstrapEtag, detailCache, pending,
                  activePollReqId, pollTimer, draftsByKey}),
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
  app.getOptList('claude','s').push({_optId:'o1', markdown:'继续', ts_ms:Date.now(), afterSeq:2, state:'sent'});
  const old = [m(1,'user','继续'), m(2,'assistant','好')];
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',old)), ['继续','好','继续']);
  assert.deepEqual(texts(app.mergeOptimisticMsgs('claude','s',old.concat([m(3,'user','继续')]))), ['继续','好','继续']);
}
async function main() {
  receiving();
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
  assert.equal(app.view().draftsByKey['codex:another'],'recovered');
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
  const snap = JSON.parse(store.get('dp_ai_snap_v1'));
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
  console.log('mobile callbacks OK');
}
const watchdog = setTimeout(()=>{console.error('unsettled request');process.exit(1);},3000);
main().then(()=>clearTimeout(watchdog)).catch(err=>{console.error(err);process.exit(1);});
