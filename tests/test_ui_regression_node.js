/* Dependency-free regression tests of the actual production JS with a fake DOM
   and fake API; no browser/Web Speech/Ollama or external connections required.
   Run: node tests/test_ui_regression_node.js */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..','webui');
const source=fs.readFileSync(path.join(root,'app.js'),'utf8');
const html=fs.readFileSync(path.join(root,'index.html'),'utf8');
const elements=new Map();
let document;
function node(tag='div',id=''){
  const classes=new Set();
  return {id,tagName:tag.toUpperCase(),value:'',textContent:'',hidden:false,disabled:false,checked:false,dataset:{},children:[],options:[],handlers:{},isConnected:true,
    classList:{add(v){classes.add(v)},remove(v){classes.delete(v)},contains(v){return classes.has(v)},toggle(v,force){if(force??!classes.has(v)){classes.add(v);return true}classes.delete(v);return false}},
    append(...nodes){this.children.push(...nodes);this.options=this.children},
    replaceChildren(...nodes){this.children=nodes;this.options=this.children},
    remove(){},focus(){document.activeElement=this},setAttribute(k,v){this[k]=v},getAttribute(k){return this[k]},
    addEventListener(k,v){this.handlers[k]=v},closest(){return null},contains(other){return this===other||this.children.includes(other)},
    querySelector(sel){return this.children.find(c=>c.className===sel.slice(1))||null},
    querySelectorAll(){return []},getClientRects(){return [1]},click(){this.handlers.click?.({})}
  };
}
for(const m of html.matchAll(/<([a-z0-9]+)\b([^>]*\bid="([^"]+)"[^>]*)>/gi)){
  const obj=node(m[1],m[3]);obj.hidden=/\bhidden\b/.test(m[2]);obj.checked=/\bchecked\b/.test(m[2]);
  obj.value=/\bvalue="([^"]*)"/.exec(m[2])?.[1]||'';
  elements.set(m[3],obj);
}
const el=id=>{assert(elements.has(id),'missing DOM id '+id);return elements.get(id)};
const shell=node('div');
document={getElementById:el,querySelector:selector=>{assert.equal(selector,'.app-shell');return shell},
  createElement:node,createTextNode:text=>({textContent:text}),documentElement:node('html'),body:node('body'),activeElement:el('message')};
const storage=()=>{const values=new Map();return {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,String(v)),removeItem:k=>values.delete(k)}};
const sessionStorage=storage(),localStorage=storage();
const chats=[{id:'A',title:'Demo A',workspace:'C:/A',workspace_revision:1},{id:'B',title:'Demo B',workspace:'C:/B',workspace_revision:2}];
const requests=[];
function state(id='A',more={}){
  const chat=chats.find(c=>c.id===id);
  return {chat,chat_id:id,chats,config:{model:'local',ollama_url:'http://127.0.0.1:11434',workspace:chat.workspace,max_steps:40},events:[],busy:false,busy_chat_id:null,pending_approval_ids:[],pending_approval_chat_ids:[],checkpoint:false,...more};
}
const response=(value,status=200)=>({status,ok:status>=200&&status<300,json:async()=>value});
const wait=()=>new Promise(resolve=>setImmediate(resolve));
function defaultAPI(url,options={}){
  const u=new URL(String(url),'http://127.0.0.1:8765');
  if(u.pathname==='/api/state')return response(state(u.searchParams.get('chat_id')||'A'));
  if(u.pathname==='/api/voice/status')return response({installed:false,models:{}});
  if(u.pathname==='/api/health')return response({ok:true,model_found:true,message:'OK'});
  if(u.pathname==='/api/start')return response({error:'rejected'},409);
  if(u.pathname==='/api/files/select_project')return response({workspace:'C:/A/new',workspace_revision:3,project_name:'new'});
  return response({});
}
let api=defaultAPI;
const fetch=async(url,options={})=>{requests.push([String(url),options]);return api(url,options)};
const sandbox={console,URL,URLSearchParams,AbortController,Blob,sessionStorage,localStorage,document,fetch,setTimeout:()=>0,clearTimeout(){},
  window:{location:{hash:'#token=local-token',pathname:'/',search:'',origin:'http://127.0.0.1:8765'},history:{replaceState(_a,_b,next){this.path=next}},
    innerWidth:1280,addEventListener(){},setInterval(){},setTimeout(){},clearTimeout(){},confirm(){return false}},
  navigator:{},JSON,Map,Set,Promise,Date};
const ctx=vm.createContext(sandbox);
const evaluate=script=>vm.runInContext(script,ctx);
vm.runInContext(source,ctx,{filename:'app.js'});
(async()=>{
  await wait();await wait();
  assert.equal(evaluate('readyChatId'),'A');assert.equal(sessionStorage.getItem('smartagent_token'),'local-token');
  assert.equal(sandbox.window.history.path,'/');
  assert.equal(requests[0][1].headers['X-SmartAgent-Token'],'local-token');
  console.log('PASS authenticated bootstrap, fragment removed');

  let resolveState;
  api=(url,opt)=>String(url).includes('/api/state')?new Promise(r=>resolveState=r):defaultAPI(url,opt);
  evaluate("switchChat('B')");
  assert.equal(el('sendBtn').disabled,true);
  el('message').value='task B';
  const sentBefore=requests.filter(([u])=>u==='/api/start').length;
  assert.equal(await evaluate('sendMessage(null)'),false);
  assert.equal(requests.filter(([u])=>u==='/api/start').length,sentBefore);
  api=defaultAPI;resolveState(response(state('B')));await wait();
  assert.equal(el('workspace').value,'C:/B');
  await evaluate('sendMessage(null)');
  const startData=JSON.parse(requests.filter(([u])=>u==='/api/start').at(-1)[1].body);
  assert.equal(startData.workspace,'C:/B');assert.equal(startData.chat_id,'B');assert.equal(startData.workspace_revision,2);
  console.log('PASS blocked stale project send; B revision attached');

  el('message').value='valuable draft B';
  await el('reviewProjectBtn').handlers.click();
  assert.equal(el('message').value,'valuable draft B');
  console.log('PASS review action preserves draft on rejected request');

  evaluate("switchChat('A')");await wait();
  let resolveProject;
  api=(url,opt)=>String(url)==='/api/files/select_project'?new Promise(r=>resolveProject=r):defaultAPI(url,opt);
  const selecting=evaluate("chooseImportedProject('projects/new')");
  evaluate("switchChat('B')");await wait();
  api=defaultAPI;resolveProject(response({workspace:'C:/A/new',workspace_revision:3,project_name:'new'}));await selecting;await wait();
  assert.equal(el('workspace').value,'C:/B');assert.equal(el('workspace').dataset.chatId,'B');
  console.log('PASS stale project-selection response cannot mutate another chat');

  evaluate("switchChat('A')");await wait();
  let resolveVoice;
  api=(url,opt)=>String(url)==='/api/transcribe'?new Promise(r=>resolveVoice=r):defaultAPI(url,opt);
  evaluate("var captureA=beginVoiceCapture('local')");
  const recording=evaluate("uploadRecording(new Blob(['sound']),'audio/webm',captureA,'base','en')");
  evaluate("switchChat('B')");await wait();evaluate("beginVoiceCapture('local')");
  const draftBefore=el('message').value;
  api=defaultAPI;resolveVoice(response({text:'private transcript from A'}));await recording;
  assert.equal(el('message').value,draftBefore);
  assert.equal(requests.filter(([u])=>u==='/api/transcribe').at(-1)[1].headers['X-Voice-Language'],'en');
  console.log('PASS stale Whisper response discarded and language sent');

  evaluate("stopVoiceCapture(true)");
  el('model').value='fresh-model';el('ollama_url').value='http://localhost:11434';
  await el('healthBtn').handlers.click();
  assert(requests.some(([u])=>u.includes('/api/health?')&&u.includes('model=fresh-model')));
  assert(el('healthResult').textContent.includes('fresh-model'));
  console.log('PASS diagnostics check edited model');

  api=(url,opt)=>String(url).includes('/api/state')?response({error:'bad session'},403):defaultAPI(url,opt);
  const draftBefore403=el('message').value;
  await evaluate('poll()');
  assert.equal(el('sendBtn').disabled,true);assert.equal(el('message').value,draftBefore403);
  assert(el('connectionNotice').textContent.includes('run.bat'));assert.equal(el('connectionNotice').hidden,false);
  console.log('PASS rejected session preserves draft and requests fresh launcher');

  evaluate("setTheme('dark')");assert.equal(document.documentElement.dataset.theme,'dark');
  evaluate("renderReviewProgress({counts:{targeted:3,full:1,partial:1,unread:1},files:[{path:'a.py',status:'جزئي',ranges:[[1,3]]}],tests:[{command:'test',ok:false}]})");
  assert.equal(el('reviewReadMeter').value,1);assert.equal(el('reviewReadMeter').max,3);assert.equal(el('reviewExports').hidden,false);
  assert.equal(el('reviewFileList').children.length,1);assert.equal(el('exportReviewJson').disabled,false);
  console.log('PASS dark mode and structured progress/export controls');
  console.log('8/8 UI mock regressions passed');
})().catch(error=>{console.error(error);process.exitCode=1});
