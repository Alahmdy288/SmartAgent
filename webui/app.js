'use strict';
const $ = (id) => document.getElementById(id);
const fragment = new URLSearchParams(window.location.hash.slice(1));
let token = fragment.get('token') || sessionStorage.getItem('smartagent_token') || '';
if(fragment.has('token')){
  sessionStorage.setItem('smartagent_token',token);
  window.history.replaceState(null,'',window.location.pathname+window.location.search);
}
let readyChatId=null, contextEpoch=0, workspaceRevision=null, serverWorkspace="", connected=false;
let sending=false, fileMutation=false, stopRequested=false, pollAgain=false;
let pendingApprovalChats=[];
let activeApprovalHash=null;
let lastReviewProgress=null, reviewSignature='';
let latestReport='';
const SESSION_ERROR='انتهت جلسة البرنامج. أعد تشغيل run.bat وافتح الرابط الجديد؛ مسودتك محفوظة.';
function contextReady(){
  return connected && !!selectedChatId && readyChatId===selectedChatId && $('workspace').dataset.chatId===selectedChatId;
}
function captureContext(){
  if(!contextReady())throw new Error('انتظر تحميل بيانات المحادثة أو أعد الاتصال.');
  return {chatId:selectedChatId,epoch:contextEpoch,revision:workspaceRevision,workspace:$('workspace').value.trim()};
}
function sameContext(ctx){
  return !!ctx && ctx.chatId===selectedChatId && ctx.epoch===contextEpoch;
}
function matchingCapture(ctx){
  return sameContext(ctx) && ctx.revision===workspaceRevision;
}
function requestHeaders(extra={}){
  return {'X-SmartAgent-Token':token,...extra};
}
function checkAuth(response){
  if(response.status===403){
    // Never replay mutations after a restart. User opens a fresh launcher URL.
    connected=false;readyChatId=null;
    $('statusText').textContent=SESSION_ERROR;
    $('connectionNotice').hidden=false;
    $('connectionNotice').textContent=SESSION_ERROR;
    updateControls();
    throw new Error(SESSION_ERROR);
  }
  return response;
}
function persistDraft(chatId,value){
  if(!chatId)return;
  drafts.set(chatId,value);
  try{if(value)sessionStorage.setItem('smartagent_draft_'+chatId,value);else sessionStorage.removeItem('smartagent_draft_'+chatId);}catch(_){}
}
function readDraft(chatId){
  if(drafts.has(chatId))return drafts.get(chatId);
  return sessionStorage.getItem('smartagent_draft_'+chatId)||'';
}
let initialized = false;
let busy = false;
let busyChatId = null;
let selectedChatId = sessionStorage.getItem('smartagent_selected_chat') || null;
let latest = 0;
let activeApproval = null;
let eventsCount = 0;
let lastChatListSignature = '';
let polling = false;
let voiceTaskChatId = null;
const pendingVoiceDrafts = new Map();
let voiceAnswerSpoken = false;
const drafts = new Map();
const processedApprovals = new Set();

async function getState(chatId = selectedChatId, after = latest) {
  const params = new URLSearchParams({after:String(after)});
  if (chatId) params.set('chat_id',chatId);
  const response = checkAuth(await fetch('/api/state?' + params, {cache:'no-store',headers:requestHeaders()}));
  if (!response.ok) {
    const error = await response.json().catch(()=>({}));
    throw new Error(error.error || 'تعذر الاتصال بواجهة الوكيل المحلية.');
  }
  return response.json();
}
async function post(path, data) {
  const response = checkAuth(await fetch(path, {method:'POST',headers:requestHeaders({'Content-Type':'application/json'}),body:JSON.stringify(data)}));
  const json = await response.json();
  if (!response.ok) throw new Error(json.error || 'تعذر تنفيذ الطلب.');
  return json;
}
function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  window.setTimeout(() => {$('toast').hidden = true;}, 5000);
}
function updateControls(){
  const ready=contextReady();
  $('sendBtn').disabled=!ready || sending || busy || fileMutation;
  $('continueBtn').disabled=!ready || sending || busy || fileMutation;
  $('stopBtn').disabled=!connected || !busy || stopRequested;
  $('micBtn').disabled=!ready || fileMutation;
  for(const id of ['filesBtn','reviewProjectBtn','chooseFilesBtn','exportProjectBtn','refreshFilesBtn','filesRootBtn','filesBackBtn']){
    $(id).disabled=!ready || fileMutation || sending || (id==='reviewProjectBtn' && busy) || (id==='chooseFilesBtn' && busy && busyChatId===selectedChatId);
  }
  $('workspace').disabled=!ready || fileMutation || sending;
  $('newChatBtn').disabled=!connected;
  $('healthBtn').disabled=!connected;
  $('message').disabled=false;
  $('conversation').setAttribute('aria-busy',String(busy && busyChatId===selectedChatId));
}
function applyBusy(isBusy,runningId,stopping=false){
  busy=!!isBusy;
  busyChatId=runningId;
  stopRequested=!!stopping;
  $('status').classList.toggle('running',busy);
  $('statusText').textContent=stopRequested && busy?'جارٍ الإيقاف…':busy
    ? (pendingApprovalChats.includes(busyChatId)?'بانتظار موافقتك':(busyChatId===selectedChatId?'ينفذ في هذه المحادثة…':'ينفذ في محادثة أخرى…'))
    : 'جاهز';
  const pendingOther=busy && pendingApprovalChats.includes(busyChatId) && busyChatId!==selectedChatId;
  $('pendingApprovalLink').hidden=!pendingOther;
  updateControls();
}
function scrollChat() {const el=$('conversation');el.scrollTop=el.scrollHeight;}
// Render a small Markdown subset using DOM text nodes only. In particular,
// NEVER use innerHTML: model output and uploaded source files are untrusted.
function appendSafeInline(target, value) {
  const text=String(value||'');
  const pattern=/(\*\*[^*\n]+\*\*|`[^`\n]+`|\*[^*\n]+\*)/g;
  let cursor=0;
  for(const match of text.matchAll(pattern)) {
    const index=match.index??0;
    if(index>cursor)target.append(document.createTextNode(text.slice(cursor,index)));
    const token=match[0];
    const el=document.createElement(token.startsWith('**')?'strong':token.startsWith('`')?'code':'em');
    el.textContent=token.slice(token.startsWith('**')?2:1,token.startsWith('**')?-2:-1);
    if(el.tagName==='CODE')el.dir='ltr';
    target.append(el);cursor=index+token.length;
  }
  if(cursor<text.length)target.append(document.createTextNode(text.slice(cursor)));
}
function renderSafeMarkdown(target, source) {
  const lines=String(source||'').replace(/\r\n/g,'\n').split('\n');
  target.replaceChildren();
  let list=null;
  const flushList=()=>{list=null;};
  for(let i=0;i<lines.length;i++) {
    const line=lines[i], trimmed=line.trim();
    if(!trimmed){flushList();continue;}
    if(trimmed.startsWith('```')) {
      flushList();const lang=trimmed.slice(3).trim();const code=[];
      while(++i<lines.length && !lines[i].trim().startsWith('```'))code.push(lines[i]);
      const pre=document.createElement('pre');const part=document.createElement('code');
      if(lang)part.dataset.language=lang.slice(0,24);
      part.textContent=code.join('\n');pre.append(part);target.append(pre);continue;
    }
    const heading=/^\s*(#{1,4})\s+(.+)$/.exec(line);
    if(heading){flushList();const h=document.createElement('h'+Math.min(5,heading[1].length+1));appendSafeInline(h,heading[2]);target.append(h);continue;}
    if(/^[-*_]{3,}$/.test(trimmed)){flushList();target.append(document.createElement('hr'));continue;}
    // Tables: header row, separator row, then content rows.
    const tableSep=/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i+1]||'');
    if(line.includes('|') && tableSep){
      flushList();const table=document.createElement('table');const thead=document.createElement('thead');
      const split=r=>r.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(x=>x.trim());
      const makeRow=(cells,th)=>{const tr=document.createElement('tr');for(const cell of cells){const node=document.createElement(th?'th':'td');appendSafeInline(node,cell);tr.append(node);}return tr;};
      thead.append(makeRow(split(line),true));table.append(thead);i++;
      const tbody=document.createElement('tbody');
      while(i+1<lines.length && lines[i+1].trim().startsWith('|')) {i++;tbody.append(makeRow(split(lines[i]),false));}
      table.append(tbody);target.append(table);continue;
    }
    const item=/^\s*(?:[-*+]\s+|(\d+)\.\s+)(.+)$/.exec(line);
    if(item){const ordered=!!item[1];if(!list || list.tagName!==(ordered?'OL':'UL')){
        list=document.createElement(ordered?'ol':'ul');target.append(list);
      }
      const li=document.createElement('li');appendSafeInline(li,item[2]);list.append(li);continue;
    }
    flushList();const p=document.createElement('p');p.dir='auto';appendSafeInline(p,line);target.append(p);
  }
}
function showMessage(kind, text) {
  $('welcome').hidden = true;
  const row = document.createElement('div'); row.className='message-row '+kind; row.dir='rtl';
  const bubble = document.createElement('article');bubble.className='bubble';bubble.dir='rtl';
  const who = document.createElement('div');who.className='who';
  who.textContent = kind === 'user' ? 'أنت' : kind === 'error' ? 'تنبيه' : 'الوكيل الذكي';
  const txt = document.createElement('div');txt.className='message-text';txt.dir='auto';
  if(kind==='agent')renderSafeMarkdown(txt,text);else txt.textContent=text;
  bubble.append(who,txt);
  // No manual auto-play for text conversations. Sound is reserved for voice-originated tasks.
  row.append(bubble);$('messages').append(row);scrollChat();
}
function showPlan(text){
  $('welcome').hidden=true;
  const item=document.createElement('details');item.className='workflow-plan';item.dir='rtl';
  const head=document.createElement('summary');head.textContent='خطة العمل · اضغط لعرض المراحل';
  const detail=document.createElement('div');detail.className='workflow-steps';detail.textContent=text;
  item.append(head,detail);$('messages').append(item);scrollChat();
}
function showArchiveArtifact(raw){
  let artifact;
  try {artifact=JSON.parse(raw);} catch {return;}
  if(artifact.type!=='archive' || !artifact.path || !artifact.path.startsWith('exports/'))return;
  $('welcome').hidden=true;
  const row=document.createElement('div');row.className='message-row agent';row.dir='rtl';
  const bubble=document.createElement('article');bubble.className='bubble';bubble.dir='rtl';
  const title=document.createElement('div');title.className='who';title.textContent='ملف المشروع المضغوط';
  const name=document.createElement('div');name.className='message-text';name.dir='auto';
  name.textContent=artifact.name+' • '+formatBytes(Number(artifact.size)||0);
  const button=document.createElement('button');button.type='button';button.className='archive-download';
  button.textContent='↓ تنزيل ZIP';button.title='تنزيل الملف المضغوط من مساحة العمل';
  const artifactCtx={chatId:selectedChatId,epoch:contextEpoch,revision:workspaceRevision,workspace:artifact.workspace||''};
  if(!artifact.workspace||artifact.workspace!==$('workspace').value.trim()){button.disabled=true;button.textContent='افتح مجلد المشروع الأصلي للتنزيل';}
  button.addEventListener('click',()=>downloadWorkspaceFile(artifact.path,false,artifactCtx));
  bubble.append(title,name,button);row.append(bubble);$('messages').append(row);scrollChat();
}
function showLog(type,text,time) {
  eventsCount++;
  $('activityCount').textContent=String(eventsCount);
  const item=document.createElement('div');item.className='logline '+type;item.dir='rtl';
  item.textContent=`[${time}] ${text}`;
  $('activity').append(item);
  if ($('activity').children.length>400) $('activity').firstChild.remove();
  $('activity').scrollTop=$('activity').scrollHeight;
}
let modalFocus = new Map();
function openModal(id,initial){
  const backdrop=$(id);
  if(backdrop.hidden)modalFocus.set(id,document.activeElement);
  backdrop.hidden=false;
  syncModalIsolation();
  $(initial).focus();
}
function closeModal(id){
  if($(id).hidden)return;
  $(id).hidden=true;
  syncModalIsolation();
  const prior=modalFocus.get(id);modalFocus.delete(id);
  if(prior?.isConnected && !prior.closest('[inert]'))prior.focus();
  else if(!$('filesBackdrop').hidden)$('closeFilesBtn').focus();
  else $('message').focus();
}
function syncModalIsolation(){
  const approvalOpen=!$('approvalBackdrop').hidden;
  const filesOpen=!$('filesBackdrop').hidden;
  document.querySelector('.app-shell').inert=approvalOpen||filesOpen;
  $('filesBackdrop').inert=approvalOpen;
}
function hideApproval() {activeApproval=null;activeApprovalHash=null;closeModal('approvalBackdrop');}
function showApproval(event) {
  if (processedApprovals.has(event.approval_id)) return;
  processedApprovals.add(event.approval_id);
  activeApproval=event.approval_id;activeApprovalHash=event.details_hash||null;
  $('approvalTool').textContent='الأداة: '+event.tool;
  $('approvalDetails').textContent=event.details;
  openModal('approvalBackdrop','rejectApproval');
}
function processEvent(event, pendingIds) {
  if (event.type==='user') {showMessage('user',event.text);latestReport='';renderReviewProgress(null);}
  else if (event.type==='artifact') showArchiveArtifact(event.text);
  else if (event.type==='answer') {
    showMessage('agent',event.text);latestReport=event.text;updateExportButtons();
    if(voiceTaskChatId===selectedChatId && $('voiceReplies').checked){
      speakArabic(event.text);voiceAnswerSpoken=true;
    }
  }
  else if (event.type==='error') {showMessage('error',event.text);showLog('error',event.text,event.time);}
  else if (event.type==='review_progress') {try{renderReviewProgress(JSON.parse(event.text));}catch(_){}}
  else if (event.type==='plan') {
    showPlan(event.text);
    showLog('plan','خطة العمل:\n'+event.text,event.time);
  }
  else if (event.type==='task_end') {
    showLog(event.outcome==='failed'?'error':'status',event.text,event.time);
    $('taskOutcome').textContent=event.text;$('taskOutcome').hidden=false;
    if(voiceTaskChatId===selectedChatId && $('voiceReplies').checked){
      if(event.outcome!=='completed' || !voiceAnswerSpoken) speakArabic(event.text);
    }
    if(voiceTaskChatId===selectedChatId){voiceTaskChatId=null;voiceAnswerSpoken=false;}
  }
  else if (event.type==='approval') {
    if (pendingIds.includes(event.approval_id)) showApproval(event);
    showLog('warning',event.text,event.time);
  } else if(event.type!=='finished') showLog(event.type,event.text,event.time);
}
function renderChats(chats) {
  $('chatCount').textContent=String(chats.length);
  const signature=JSON.stringify(chats.map(c=>[c.id,c.title,c.updated_at,c.workspace])) + selectedChatId + JSON.stringify(pendingApprovalChats);
  if(signature===lastChatListSignature)return;
  lastChatListSignature=signature;
  const list=$('chatList');list.replaceChildren();
  for(const chat of chats) {
    const row=document.createElement('div');row.className='chat-item'+(chat.id===selectedChatId?' selected':'');row.dir='rtl';
    const switchBtn=document.createElement('button');switchBtn.type='button';switchBtn.className='chat-select';
    switchBtn.title='فتح المحادثة';
    if(chat.id===selectedChatId)switchBtn.setAttribute('aria-current','true');
    const mark=document.createElement('span');mark.className='chat-mark';mark.textContent='◌';mark.setAttribute('aria-hidden','true');
    const caption=document.createElement('span');caption.className='chat-title';caption.textContent=chat.title;
    switchBtn.append(mark,caption);
    if(pendingApprovalChats.includes(chat.id)){const badge=document.createElement('span');badge.className='approval-badge';badge.textContent='موافقة';badge.title='بانتظار الموافقة';switchBtn.append(badge);}switchBtn.addEventListener('click',()=>switchChat(chat.id));
    const rename=document.createElement('button');rename.type='button';rename.className='chat-action';rename.title='إعادة تسمية المحادثة';rename.setAttribute('aria-label','إعادة تسمية المحادثة');rename.textContent='✎';
    rename.addEventListener('click',()=>renameChat(chat));
    const del=document.createElement('button');del.type='button';del.className='chat-action delete-action';del.title='حذف المحادثة';del.setAttribute('aria-label','حذف المحادثة');del.textContent='×';
    del.addEventListener('click',()=>deleteChat(chat));
    row.append(switchBtn,rename,del);list.append(row);
  }
  filterChats();
}
function filterChats(){
  const q=$('searchChats').value.trim().toLocaleLowerCase();
  for(const el of $('chatList').children) {
    const title=el.querySelector('.chat-title')?.textContent || '';
    el.hidden=!!q && !title.toLocaleLowerCase().includes(q);
  }
}
function resetChatView(){
  const welcome=$('welcome');
  $('messages').replaceChildren();
  $('messages').append(welcome);
  $('welcome').hidden=false;
  $('activity').replaceChildren();eventsCount=0;$('activityCount').textContent='0';
  $('activityDetails').open=false;latest=0;
  processedApprovals.clear();hideApproval();latestReport='';renderReviewProgress(null);$('taskOutcome').hidden=true;
}
function switchChat(chatId) {
  if (!chatId || chatId===selectedChatId) return;
  if(selectedChatId)persistDraft(selectedChatId,$('message').value);
  stopVoiceCapture(true);voiceTaskChatId=null;voiceAnswerSpoken=false;
  window.speechSynthesis?.cancel();
  selectedChatId=chatId;contextEpoch++;readyChatId=null;workspaceRevision=null;serverWorkspace='';
  $('workspace').value='';delete $('workspace').dataset.chatId;
  activeImportedProject='';browserFolder='';
  $('projectReviewActions').hidden=true;
  closeModal('filesBackdrop');
  sessionStorage.setItem('smartagent_selected_chat',chatId);
  resetChatView();
  $('message').value=readDraft(chatId);
  lastChatListSignature='';
  $('statusText').textContent='جارٍ تحميل المحادثة…';
  updateControls();
  poll();
  if(window.innerWidth<=720)setSidebar(false);
}
async function createChat(){
  try {const chat=await post('/api/chats/create',{});switchChat(chat.id);$('message').focus();}
  catch(error){toast(error.message);}
}
async function renameChat(chat){
  const newTitle=window.prompt('الاسم الجديد للمحادثة:',chat.title);
  if(newTitle===null)return;
  try {await post('/api/chats/rename',{chat_id:chat.id,title:newTitle.trim()});await poll();}
  catch(error){toast(error.message);}
}
async function deleteChat(chat){
  if(chat.id===busyChatId){toast('أوقف المهمة الجارية وانتظر انتهاءها قبل حذف هذه المحادثة.');return;}
  if(!window.confirm(`حذف المحادثة «${chat.title}» وجميع رسائلها نهائياً؟\nلن تُحذف ملفات المشاريع.`))return;
  try {
    const result=await post('/api/chats/delete',{chat_id:chat.id});
    persistDraft(chat.id,'');drafts.delete(chat.id);pendingVoiceDrafts.delete(chat.id);
    if(chat.id===selectedChatId){
      selectedChatId=null;
      switchChat(result.selected_chat_id);
    } else await poll();
  }catch(error){toast(error.message);}
}
async function poll(){
  if(polling){pollAgain=true;return;}
  if(!token){
    $('connectionNotice').textContent=SESSION_ERROR;$('connectionNotice').hidden=false;
    $('statusText').textContent='يلزم فتح رابط التشغيل';updateControls();return;
  }
  polling=true;
  const requested=selectedChatId, epoch=contextEpoch, cursor=latest;
  try {
    let state=await getState(requested,cursor);
    if(epoch!==contextEpoch || requested!==selectedChatId)return;
    if(!initialized){
      for(const name of ['model','ollama_url','max_steps'])$(name).value=state.config[name];
      $('autoContinue').checked=state.config.auto_continue!==false;
      initialized=true;
    }
    if(!requested){
      selectedChatId=state.chat_id;
      sessionStorage.setItem('smartagent_selected_chat',selectedChatId);
      $('message').value=readDraft(selectedChatId);
    }
    if(state.chat_id!==selectedChatId)return;
    connected=true;$('connectionNotice').hidden=true;
    const revision=state.chat.workspace_revision??0;
    if(!fileMutation && (readyChatId!==selectedChatId || workspaceRevision!==revision)){
      // An external tab changed the workspace: adopt the actual current path.
      if(readyChatId===selectedChatId && workspaceRevision!==revision){contextEpoch++;closeModal('filesBackdrop');}
      $('workspace').value=state.config.workspace;
      $('workspace').dataset.chatId=selectedChatId;
      workspaceRevision=revision;serverWorkspace=state.config.workspace;
    }
    readyChatId=selectedChatId;
    $('currentChatTitle').textContent=state.chat.title;
    $('currentChatDescription').textContent='محادثة مستقلة محفوظة على هذا الكمبيوتر';
    pendingApprovalChats=state.pending_approval_chat_ids||state.pending_approval_chats||[];
    renderChats(state.chats);
    const pendingIds=state.pending_approval_ids||[];
    for(const event of state.events){
      if(event.id>latest){processEvent(event,pendingIds);latest=event.id;}
    }
    if(activeApproval && !pendingIds.includes(activeApproval))hideApproval();
    applyBusy(state.busy,state.busy_chat_id,state.stop_requested);
    $('continueBtn').hidden=!state.checkpoint;
    if(state.review_progress)renderReviewProgress(state.review_progress);
    if(state.has_more && latest>cursor)pollAgain=true;
  }catch(error){
    if(epoch!==contextEpoch)return;
    connected=false;readyChatId=null;
    if(error.message.includes('المحادثة غير موجودة')){
      sessionStorage.removeItem('smartagent_selected_chat');
      selectedChatId=null;contextEpoch++;resetChatView();pollAgain=true;
    }
    $('connectionNotice').hidden=false;$('connectionNotice').textContent=error.message;
    $('statusText').textContent=error.message===SESSION_ERROR?'أعد فتح رابط التشغيل':'تعذر الاتصال بالخادم المحلي';
    updateControls();
  }finally{
    polling=false;
    if(pollAgain){pollAgain=false;setTimeout(poll,0);}
  }
}
async function sendMessage(event,options={}){
  if(event)event.preventDefault();
  if(busy||sending||fileMutation){toast('توجد عملية جارية. انتظر انتهاءها أو أوقف المهمة.');return false;}
  let ctx;
  try{ctx=captureContext();}catch(error){toast(error.message);return false;}
  const field=$('message'), snapshot=field.value;
  const message=String(options.message??snapshot).trim();
  if(!message){field.focus();return false;}
  const chatId=ctx.chatId;
  const separateRequest=options.message!==undefined;
  const voiceInput=options.fromVoice===true || (!separateRequest && pendingVoiceDrafts.get(chatId)===message);
  const values={chat_id:chatId,message,model:$('model').value.trim(),ollama_url:$('ollama_url').value.trim(),
    workspace:ctx.workspace,workspace_revision:ctx.revision,max_steps:parseInt($('max_steps').value||'40',10),auto_continue:$('autoContinue').checked};
  sending=true;updateControls();
  try {
    const accepted=await post('/api/start',values);
    if(sameContext(ctx) && accepted.workspace)applyWorkspaceResult(ctx,accepted);
    // Clear only the exact accepted draft; preserve changes typed during submission.
    if(!separateRequest){
      if(sameContext(ctx) && field.value===snapshot){persistDraft(chatId,'');field.value='';field.focus();}
      else if(!sameContext(ctx) && readDraft(chatId)===snapshot)persistDraft(chatId,'');
      pendingVoiceDrafts.delete(chatId);
    }
    if(sameContext(ctx)){
      voiceTaskChatId=voiceInput?chatId:null;voiceAnswerSpoken=false;
      if(voiceInput && $('voiceReplies').checked)speakArabic('استلمت طلبك، وسأبدأ تنفيذه الآن.');
    }
    applyBusy(true,chatId);
    await poll();return true;
  }catch(error){
    toast(error.message);if(sameContext(ctx))field.focus();return false;
  }finally{sending=false;updateControls();}
}
async function submitApproval(approved){
  if(!activeApproval)return;
  try {const id=activeApproval,chatId=selectedChatId;await post('/api/approve',{approval_id:id,approved,chat_id:chatId,details_hash:activeApprovalHash});if(activeApproval===id)hideApproval();await poll();}
  catch(error){toast(error.message);}
}

// Voice input is push-to-talk. Only accepted tasks are announced as 'started'.
// Browser speech recognition may use the browser vendor's online service.
let voiceCapture=null;
let voiceSequence=0;
let voiceModeRunning='';
const speechLocaleFor=(language,locale)=>language==='en'?'en-US':language==='ar'?(locale.startsWith('ar-')?locale:'ar-SA'):locale;
const speechPrefKeys = ['speechMode','speechLocale','transcriptLanguage','localModel','ttsVoice','autoSendVoice','voiceReplies'];
for(const key of speechPrefKeys){
  const element=$(key);
  const saved=localStorage.getItem('smartagent_'+key);
  if(saved!==null){ if(element.type==='checkbox')element.checked=(saved==='true');else element.value=saved; }
  element.addEventListener('change',()=>localStorage.setItem('smartagent_'+key, element.type==='checkbox'?String(element.checked):element.value));
}
function voiceStatus(message, mode=''){
  $('voiceState').textContent=message;
  $('voiceState').className='voice-state '+mode;
}
function micAppearance(active){
  $('micBtn').classList.toggle('recording',active);
  $('micBtn').setAttribute('aria-pressed', String(active));
  $('micBtn').textContent=active?'⏹ إيقاف التسجيل':'🎙️ تحدث';
  $('micBtn').setAttribute('aria-label',active?'إيقاف التسجيل الصوتي':'بدء التسجيل الصوتي');
}
function speakArabic(utterance){
  if(!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)){
    voiceStatus('النطق الصوتي غير مدعوم في هذا المتصفح. استخدم Chrome أو Edge.');return;
  }
  let text=String(utterance||'').replace(/https?:\/\/\S+/g,'رابط').replace(/[`*_#]/g,' ').trim().slice(0,650);
  if(!text)return;
  try{
    window.speechSynthesis.cancel();
    window.speechSynthesis.resume();
    const say=new SpeechSynthesisUtterance(text);
    say.lang='ar-SA';say.rate=0.97;say.pitch=1;
    const voices=window.speechSynthesis.getVoices();
    const selected=$('ttsVoice').value;
    const voice=(selected==='auto' ? voices.find(v=>v.lang.toLowerCase().startsWith('ar'))
                                  : voices.find(v=>(v.voiceURI||v.name)===selected));
    if(voice){say.voice=voice;say.lang=voice.lang;}
    else if(selected!=='auto')voiceStatus('الصوت المحدد لم يعد متاحاً. سيتم استخدام صوت المتصفح الافتراضي.');
    say.onerror=(event)=>voiceStatus('تعذّر نطق الرد: '+(event.error||'تحقق من أصوات Windows ومخرج الصوت'));
    window.speechSynthesis.speak(say);
  }catch(error){voiceStatus('تعذّر تشغيل الصوت. تحقق من أصوات العربية في Windows.');}
}
function refreshTtsVoices(){
  if(!window.speechSynthesis)return;
  const box=$('ttsVoice');
  const previouslyChosen=localStorage.getItem('smartagent_ttsVoice') || box.value || 'auto';
  const choices=window.speechSynthesis.getVoices();
  box.replaceChildren();
  const automatic=document.createElement('option');automatic.value='auto';automatic.textContent='تلقائي - صوت عربي متاح';box.append(automatic);
  for(const voice of choices){
    const opt=document.createElement('option');
    opt.value=voice.voiceURI||voice.name;
    opt.textContent=voice.name+' ('+voice.lang+')'+(voice.localService?' • محلي':'');
    box.append(opt);
  }
  if([...box.options].some(v=>v.value===previouslyChosen))box.value=previouslyChosen;
  else {box.value='auto'; if(previouslyChosen!=='auto'){
      const missing=document.createElement('option');missing.value=previouslyChosen;
      missing.textContent='الصوت المحفوظ غير متاح حالياً';box.append(missing);box.value=previouslyChosen;
  }}
}
if(window.speechSynthesis){
  refreshTtsVoices();
  window.speechSynthesis.addEventListener?.('voiceschanged',refreshTtsVoices);
  // A few browsers don't implement addEventListener on speechSynthesis.
  if(!('addEventListener' in window.speechSynthesis))window.speechSynthesis.onvoiceschanged=refreshTtsVoices;
}
$('testVoiceBtn').addEventListener('click',()=>speakArabic('مرحباً، هذا اختبار صوت الوكيل الذكي.'));

function captureValid(capture){
  return !!capture && voiceCapture===capture && !capture.cancelled && sameContext(capture.context);
}
function beginVoiceCapture(mode){
  let ctx;
  try{ctx=captureContext();}catch(error){voiceStatus(error.message);return null;}
  stopVoiceCapture(true);
  const capture={id:++voiceSequence,context:ctx,mode,cancelled:false,parts:[],timer:null,stream:null,recorder:null,recognition:null,controller:null};
  voiceCapture=capture;voiceModeRunning=mode;micAppearance(true);
  return capture;
}
function finishCapture(capture){
  if(capture.timer){clearTimeout(capture.timer);capture.timer=null;}
  capture.stream?.getTracks().forEach(t=>t.stop());capture.stream=null;
  if(voiceCapture===capture){voiceCapture=null;voiceModeRunning='';micAppearance(false);}
}
async function useTranscript(text,capture){
  if(!captureValid(capture))return;
  const clean=String(text||'').trim();
  if(!clean){voiceStatus('لم ألتقط كلاماً واضحاً. جرّب التحدث بوضوح وبالقرب من الميكروفون.');return;}
  const input=$('message');
  input.value=(input.value.trim()?input.value.trim()+'\n':'')+clean;
  input.focus();
  voiceStatus('تم تحويل الكلام إلى نص. راجعه قبل الإرسال: '+clean.slice(0,110));
  persistDraft(capture.context.chatId,input.value);
  pendingVoiceDrafts.set(capture.context.chatId,input.value.trim());
  // Even in auto-send mode, speech is fallible and may include a sensitive
  // operation. Require explicit confirmation of the recognized text.
  if($('autoSendVoice').checked && window.confirm('هل راجعت النص وتريد إرساله الآن؟\n\n'+input.value.slice(0,1000))){
    if(!captureValid(capture))return;
    const accepted=await sendMessage(null,{fromVoice:true});
    if(!accepted && captureValid(capture))voiceStatus('احتفظت بالنص في مربع الكتابة؛ لم يُقبل الإرسال.');
  }
}
function stopVoiceCapture(cancel=false){
  const capture=voiceCapture;
  if(!capture)return;
  if(capture.timer){clearTimeout(capture.timer);capture.timer=null;}
  if(cancel){
    capture.cancelled=true;capture.controller?.abort();
    try{capture.recognition?.abort();}catch(_){}
    try{if(capture.recorder && capture.recorder.state!=='inactive')capture.recorder.stop();}catch(_){}
    finishCapture(capture);voiceStatus('تم إلغاء التسجيل.');return;
  }
  if(capture.mode==='browser' && capture.recognition){try{capture.recognition.stop();}catch(_){}}
  else if(capture.mode==='local' && capture.recorder && capture.recorder.state!=='inactive'){
    try{capture.recorder.stop();voiceStatus('أحلل التسجيل محلياً…','processing');}catch(_){}
  }else{stopVoiceCapture(true);}
}
async function startBrowserRecognition(){
  const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!SpeechRecognition){voiceStatus('التعرف الصوتي عبر المتصفح غير مدعوم. جرّب Chrome أو Edge، أو استخدم Whisper المحلي.');return;}
  const capture=beginVoiceCapture('browser');if(!capture)return;
  const rec=new SpeechRecognition();capture.recognition=rec;
  rec.lang=speechLocaleFor($('transcriptLanguage').value,$('speechLocale').value);
  rec.interimResults=true;rec.continuous=false;rec.maxAlternatives=1;
  let finalTranscript='',interimTranscript='',browserSpeechError=false;
  rec.onresult=event=>{
    if(!captureValid(capture))return;
    let interim='';
    for(let i=event.resultIndex;i<event.results.length;i++){
      const result=event.results[i];
      if(result.isFinal)finalTranscript+=(result[0].transcript||'')+' ';
      else interim+=(result[0].transcript||'')+' ';
    }
    interimTranscript=interim.trim();
    if(interimTranscript)voiceStatus('أسمعك: '+interimTranscript,'listening');
  };
  rec.onerror=event=>{
    if(!captureValid(capture))return;
    browserSpeechError=true;
    const explanations={'not-allowed':'الميكروفون مرفوض. اسمح للموقع باستخدامه من إعدادات المتصفح.','no-speech':'لم أسمع كلاماً واضحاً. أعد المحاولة.','network':'خدمة التعرف الصوتي غير متاحة عبر الشبكة. اختر Whisper المحلي.','audio-capture':'الميكروفون غير متاح. تحقق من إعدادات Windows.','language-not-supported':'خدمة التعرف لا تدعم هذه اللغة. جرّب لغة أخرى أو Whisper المحلي.','service-not-allowed':'خدمة التعرف الصوتي للمتصفح ممنوعة.'};
    voiceStatus(explanations[event.error]||('خطأ التعرف الصوتي: '+event.error));
  };
  rec.onend=async()=>{
    if(!captureValid(capture))return;
    const text=(finalTranscript.trim() || interimTranscript.trim());
    if(text && !browserSpeechError)await useTranscript(text,capture);
    else if(!browserSpeechError)voiceStatus('انتهى الاستماع. لم يصل نص للتعرف.');
    finishCapture(capture);
  };
  try{
    window.speechSynthesis?.cancel();
    rec.onstart=()=>{if(captureValid(capture))voiceStatus('بدأ الاستماع عبر المتصفح. تحدث الآن…','listening');};
    rec.start();voiceStatus('جارٍ طلب تشغيل التعرف الصوتي…','listening');
    capture.timer=setTimeout(()=>{if(captureValid(capture))stopVoiceCapture(false);},25000);
  }catch(error){finishCapture(capture);voiceStatus('تعذّر تشغيل تعرف المتصفح: '+error.message);}
}
async function uploadRecording(blob,mime,capture,model,language){
  if(!captureValid(capture))return;
  capture.controller=new AbortController();
  try{
    const response=checkAuth(await fetch('/api/transcribe',{
      method:'POST',headers:requestHeaders({'Content-Type':mime,'X-Voice-Model':model,'X-Voice-Language':language}),body:blob,signal:capture.controller.signal
    }));
    const result=await response.json();
    if(!response.ok)throw new Error(result.error||'تعذّر التعرف على التسجيل.');
    if(captureValid(capture))await useTranscript(result.text,capture);
  }catch(error){if(captureValid(capture)){voiceStatus('فشل التعرف المحلي: '+error.message);toast(error.message);}}
}
async function startLocalRecording(){
  const requested=$('localModel').value;
  if(cachedWhisperState && (!cachedWhisperState.installed || !cachedWhisperState.compatible || !cachedWhisperState.models?.[requested])){
    voiceStatus('نموذج Whisper '+requested+' غير جاهز. اختر نموذجاً منزّلاً أو نزّله أولاً.');return;
  }
  if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder){voiceStatus('التسجيل غير مدعوم في هذا المتصفح. استخدم Chrome أو Edge على العنوان المحلي.');return;}
  const mime=['audio/webm;codecs=opus','audio/webm','audio/ogg','audio/mp4'].find(v=>MediaRecorder.isTypeSupported(v));
  if(!mime){voiceStatus('لا توجد صيغة تسجيل مدعومة. استخدم Chrome أو Edge.');return;}
  const capture=beginVoiceCapture('local');if(!capture)return;
  const language=$('transcriptLanguage').value;
  try{
    window.speechSynthesis?.cancel();
    voiceStatus('جارٍ طلب إذن الميكروفون…');
    const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
    if(!captureValid(capture)){stream.getTracks().forEach(t=>t.stop());return;}
    capture.stream=stream;
    const rec=new MediaRecorder(stream,{mimeType:mime});capture.recorder=rec;
    rec.ondataavailable=e=>{if(captureValid(capture)&&e.data.size)capture.parts.push(e.data);};
    rec.onstop=async()=>{
      capture.stream?.getTracks().forEach(t=>t.stop());capture.stream=null;
      if(capture.timer){clearTimeout(capture.timer);capture.timer=null;}
      if(!captureValid(capture)){finishCapture(capture);return;}
      voiceStatus('جارٍ تحويل التسجيل إلى نص…','processing');
      $('micBtn').textContent='إلغاء التحويل';
      const blob=new Blob(capture.parts,{type:mime});capture.parts=[];
      await uploadRecording(blob,mime.split(';')[0],capture,requested,language);
      finishCapture(capture);
    };
    rec.onerror=()=>{if(captureValid(capture)){stopVoiceCapture(true);voiceStatus('تعطّل التسجيل. تحقق من أذونات الميكروفون.');}};
    rec.start(500);voiceStatus('أسمعك محلياً. اضغط «إيقاف التسجيل» عند الانتهاء.','listening');
    capture.timer=setTimeout(()=>{if(captureValid(capture))stopVoiceCapture(false);},25000);
  }catch(error){
    if(!captureValid(capture))return;
    finishCapture(capture);
    const details=({NotAllowedError:'اسمح للمتصفح باستخدام الميكروفون من إعدادات الموقع وWindows.',NotFoundError:'لم يتم العثور على ميكروفون.',NotReadableError:'الميكروفون مستخدم في تطبيق آخر أو تعذر فتحه.'})[error.name] || error.message;
    voiceStatus('تعذّر الوصول إلى الميكروفون: '+details);
  }
}
$('micBtn').addEventListener('click',()=>{
  if(voiceModeRunning){stopVoiceCapture(!!voiceCapture?.controller);return;}
  if(!contextReady()){voiceStatus('اتصال الواجهة لم يكتمل بعد. حاول مجدداً.');return;}
  if($('speechMode').value==='local')startLocalRecording();else startBrowserRecognition();
});
$('healthBtn').addEventListener('click',async()=>{
  $('healthResult').textContent='جارٍ فحص Ollama…';
  try{
    const model=$('model').value.trim(),ollama_url=$('ollama_url').value.trim();
    const response=checkAuth(await fetch('/api/health?'+new URLSearchParams({model,ollama_url}),{cache:'no-store',headers:requestHeaders()})),result=await response.json();
    $('healthResult').textContent='النموذج المختبر: '+model+' — '+(result.message||result.error||'تعذّر الفحص')+' '+(result.model_found?'النموذج جاهز.':'');
  }catch(error){$('healthResult').textContent=error.message;}
});

$('sendForm').addEventListener('submit',sendMessage);
$('message').addEventListener('input',()=>persistDraft(selectedChatId,$('message').value));
$('message').addEventListener('keydown',(event)=>{
  if(event.key==='Enter' && !event.shiftKey && !event.ctrlKey && !event.altKey && !event.isComposing){
    event.preventDefault();sendMessage();
  }
});
$('continueBtn').addEventListener('click',()=>{
  if(busy)return;
  sendMessage(null,{message:'تابع المهمة السابقة من حيث توقفت، وأكمل الخطوات التي لم تنجزها مع التحقق من النتائج.'});
});
$('newChatBtn').addEventListener('click',createChat);
$('searchChats').addEventListener('input',filterChats);
$('stopBtn').addEventListener('click',async()=>{
  try{const running=busyChatId;await post('/api/stop',{chat_id:running});stopRequested=true;$('statusText').textContent='جارٍ الإيقاف…';updateControls();await poll();}catch(error){toast(error.message);}
});
$('rejectApproval').addEventListener('click',()=>submitApproval(false));
$('allowApproval').addEventListener('click',()=>submitApproval(true));
$('pendingApprovalLink').addEventListener('click',()=>switchChat(busyChatId));
// Check hardware input independently of Web Speech services. No sound is uploaded.
$('testMicBtn').addEventListener('click', async()=>{
  const button=$('testMicBtn');let stream=null,ctx=null;
  button.disabled=true;$('micDiagnostic').textContent='جارٍ فحص إذن الميكروفون…';
  try{
    if(!window.isSecureContext)throw new Error('افتح الواجهة عبر http://127.0.0.1 وليس عنوان الشبكة.');
    if(!navigator.mediaDevices?.getUserMedia)throw new Error('هذا المتصفح لا يدعم الوصول إلى الميكروفون.');
    stream=await navigator.mediaDevices.getUserMedia({audio:true});
    const track=stream.getAudioTracks()[0];
    if(!track || track.readyState!=='live')throw new Error('لم يعمل مسار الصوت من الميكروفون.');
    const AudioContextClass=window.AudioContext||window.webkitAudioContext;
    let signal='';
    if(AudioContextClass){
      ctx=new AudioContextClass();const source=ctx.createMediaStreamSource(stream);
      const analyser=ctx.createAnalyser();analyser.fftSize=1024;source.connect(analyser);
      const values=new Float32Array(analyser.fftSize);let peak=0;
      for(let i=0;i<12;i++){
        analyser.getFloatTimeDomainData(values);
        let sum=0;for(const v of values)sum+=v*v;
        peak=Math.max(peak,Math.sqrt(sum/values.length));
        await new Promise(resolve=>setTimeout(resolve,90));
      }
      signal=peak>0.005?'توجد إشارة صوتية.':'لم أكتشف صوتاً واضحاً أثناء الفحص. جرّب التحدث قرب الميكروفون.';
    }
    $('micDiagnostic').textContent='الميكروفون متاح في المتصفح. '+signal+' إذا فشل التعرف بعد ذلك فالمشكلة غالباً في خدمة SpeechRecognition، وليس في التقاط الصوت.';
  }catch(error){
    const hints={NotAllowedError:'الإذن مرفوض: اسمح بالميكروفون من إعدادات الموقع وخصوصية Windows.',NotFoundError:'لا يوجد ميكروفون متصل أو مفعّل.',NotReadableError:'تعذّر تشغيل الميكروفون: ربما يستعمله تطبيق آخر.'};
    $('micDiagnostic').textContent=hints[error.name]||('فشل فحص الميكروفون: '+error.message);
  }finally{
    stream?.getTracks().forEach(t=>t.stop());
    if(ctx)await ctx.close().catch(()=>{});
    button.disabled=false;
  }
});
let whisperBusy=false;
let cachedWhisperState=null;
async function refreshWhisperStatus(){
  try{
    if(!token)return;
    const response=checkAuth(await fetch('/api/voice/status',{cache:'no-store',headers:requestHeaders()}));
    if(!response.ok)throw new Error('خادم Whisper غير متاح.');
    const info=await response.json();
    cachedWhisperState=info;
    const selected=$('localModel').value;
    const incompatible=info.installed && info.compatible===false;
    const ready=!!info.installed && !!info.models?.[selected] && !incompatible;
    const verified=info.model_validation?.[selected]==='load_verified';
    const installedModels=Object.entries(info.models||{}).filter(([name, cached])=>cached).map(([name])=>name);
    $('cachedWhisperModels').textContent='النماذج المحفوظة على جهازك: '+(installedModels.length?installedModels.join('، '):'لا يوجد');
    $('whisperStatus').textContent=info.busy?info.message:(incompatible ? info.compatibility_warning : (ready?(verified?'النموذج '+selected+' تم تحميله والتحقق منه.':'النموذج '+selected+' موجود محلياً؛ لم يُتحقق من تحميله بعد. جرّب تسجيلًا قصيرًا.'):(!info.installed?'مكتبة Whisper غير مثبتة.':'النموذج '+selected+' غير منزّل. اضغط التنزيل إذا أردت استخدامه.')));
    $('modelHint').textContent=selected==='tiny'?'أخف نموذج، أسرع مع دقة أقل في اللهجات العربية.':selected==='base'?'متوازن، ويُفضل البدء به.':selected==='small'?'دقة أعلى للعربية، لكن أبطأ من base.':selected==='medium'?'يحتاج ذاكرة ووقت معالجة أكبر على CPU.':'large-v3 كبير جداً؛ قد يكون بطيئاً على المعالج، ولا تستخدمه إلا عند الحاجة.';
    $('installWhisperBtn').disabled=info.busy || whisperBusy || ready;
    $('installWhisperBtn').textContent=info.busy?'جارٍ تجهيز Whisper…':ready?(verified?'Whisper تم التحقق منه ✓':'النموذج موجود — جرّب تسجيلًا للتحقق'):(incompatible?'إصلاح توافق Whisper':(info.installed?'تنزيل نموذج Whisper '+selected:'تثبيت Whisper وتنزيل النموذج'));
  }catch(error){$('whisperStatus').textContent='تعذّر فحص حالة Whisper: '+error.message;}
}
$('installWhisperBtn').addEventListener('click',async()=>{
  const model=$('localModel').value;
  if(!window.confirm('هل تريد تنزيل نموذج Whisper '+model+' إلى جهازك؟ لن يتم حذف النماذج الأخرى. يتطلب الإنترنت لأول تنزيل.'))return;
  whisperBusy=true;
  $('installWhisperBtn').disabled=true;
  $('whisperStatus').textContent='جارٍ بدء تنزيل Whisper…';
  try{
    const result=await post('/api/voice/install',{model});
    $('whisperStatus').textContent=result.message;
  }catch(error){$('whisperStatus').textContent='تعذّر بدء تنزيل Whisper: '+error.message;toast(error.message);}
  finally{whisperBusy=false;await refreshWhisperStatus();}
});
$('localModel').addEventListener('change',refreshWhisperStatus);
$('speechMode').addEventListener('change',()=>{
  if($('speechMode').value==='browser')voiceStatus('إذا لم يتعرف المتصفح على الكلام، استخدم «فحص الميكروفون» ثم Whisper المحلي.');
  else voiceStatus('اختر نموذج Whisper واضغط زر التنزيل إذا لم يكن مثبتاً، ثم تحدث.');
});



// v0.8.5: Project-aware workspace file transfer. All requests remain local and token-authenticated.
let browserFolder='';
let activeImportedProject='';
let browseRequest=0, projectsRequest=0;
function showFiles(open){
  $('filesBtn').setAttribute('aria-expanded',String(open));
  if(!open){closeModal('filesBackdrop');return;}
  let ctx;try{ctx=captureContext();}catch(error){toast(error.message);return;}
  openModal('filesBackdrop','closeFilesBtn');
  fileProgress('جارٍ تحميل الملفات…');
  syncFiles(ctx);
}
function fileProgress(message,ctx=null){if(!ctx||sameContext(ctx))$('fileProgress').textContent=message;}
function fileApiUrl(path,params={},ctx=captureContext()){
  const url=new URL(path,window.location.origin);
  url.searchParams.set('chat_id',ctx.chatId);
  if(ctx.revision!==null)url.searchParams.set('workspace_revision',String(ctx.revision));
  for(const [key,value] of Object.entries(params))url.searchParams.set(key,String(value));
  return url;
}
function applyWorkspaceResult(ctx,result){
  if(!sameContext(ctx))return false;
  $('workspace').value=result.workspace;
  $('workspace').dataset.chatId=ctx.chatId;
  workspaceRevision=result.workspace_revision??ctx.revision;serverWorkspace=result.workspace;
  ctx.revision=workspaceRevision;ctx.workspace=result.workspace;
  return true;
}
async function saveWorkspaceForFiles(ctx){
  if(!sameContext(ctx))throw new Error('تغيّرت المحادثة.');
  if(!ctx.workspace)throw new Error('حدد مسار المشروع أولاً من الإعدادات.');
  if(ctx.workspace===serverWorkspace)return {workspace:serverWorkspace,workspace_revision:ctx.revision};
  const result=await post('/api/files/workspace',{chat_id:ctx.chatId,workspace:ctx.workspace,workspace_revision:ctx.revision});
  if(!applyWorkspaceResult(ctx,result))throw new Error('تغيّرت المحادثة.');
  return result;
}
async function syncFiles(ctx){
  if(fileMutation)return;
  fileMutation=true;updateControls();
  try{await saveWorkspaceForFiles(ctx);if(sameContext(ctx)){await refreshImportedProjects(ctx);await refreshWorkspaceFiles(ctx);}}
  catch(error){fileProgress(error.message,ctx);}
  finally{fileMutation=false;updateControls();await poll();}
}
function downloadBlob(blob,name){
  const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=name;
  document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(link.href),3000);
}
async function downloadWorkspaceFile(path='',zip=false,sourceContext=null){
  let ctx;
  try{
    ctx=sourceContext||captureContext();
    if(!matchingCapture(ctx)||ctx.workspace!==$('workspace').value.trim())throw new Error('تغير المشروع؛ افتح الملف مرة أخرى من قائمة المشروع الصحيح.');
    const route=zip?'/api/files/export':'/api/files/download';
    const response=checkAuth(await fetch(fileApiUrl(route,{path},ctx),{headers:requestHeaders()}));
    if(!response.ok){const error=await response.json().catch(()=>({}));throw new Error(error.error||'تعذّر التنزيل.');}
    const blob=await response.blob();
    if(!matchingCapture(ctx))return;
    const name=zip?(path?path.split('/').at(-1)+'.zip':'SmartAgent_Project.zip'):path.split('/').at(-1);
    downloadBlob(blob,name);fileProgress('تم تجهيز التنزيل: '+name,ctx);
  }catch(error){fileProgress('تعذّر التنزيل: '+error.message,ctx);toast(error.message);}
}
function formatBytes(size){
  if(size<1024)return size+' B';
  if(size<1048576)return (size/1024).toFixed(1)+' KB';
  return (size/1048576).toFixed(1)+' MB';
}
function renderWorkspaceFiles(items,ctx){
  const list=$('fileList');list.replaceChildren();
  if(!items.length){const empty=document.createElement('p');empty.className='files-foot';empty.textContent='المجلد فارغ. ارفع ملفاً أو مشروعاً مضغوطاً للبدء.';list.append(empty);return;}
  for(const item of items){
    const row=document.createElement('div');row.className='file-item';
    const info=document.createElement('div');info.className='file-details';
    const label=document.createElement('div');label.className='file-label';label.dir='auto';label.textContent=(item.directory?'📁 ':'📄 ')+item.path;
    const size=document.createElement('small');size.className='file-size';size.textContent=item.directory?'مجلد':formatBytes(item.size);
    info.append(label,size);
    const btn=document.createElement('button');btn.type='button';btn.textContent=item.directory?'↓ ZIP':'↓ تنزيل';
    btn.addEventListener('click',()=>downloadWorkspaceFile(item.path,item.directory,ctx));
    if(item.directory){
      const open=document.createElement('button');open.type='button';open.textContent='فتح';
      open.addEventListener('click',()=>{if(!matchingCapture(ctx))return;browserFolder=item.path;refreshWorkspaceFiles(ctx);});
      row.append(info,open,btn);
    }else row.append(info,btn);
    list.append(row);
  }
}
async function refreshWorkspaceFiles(ctx=null){
  try{
    ctx=ctx||captureContext();
    if(!matchingCapture(ctx))return;
    const folder=browserFolder,request=++browseRequest;
    const response=checkAuth(await fetch(fileApiUrl('/api/files/browse',{path:folder},ctx),{headers:requestHeaders()}));
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||'تعذّر قراءة الملفات.');
    if(!matchingCapture(ctx)||request!==browseRequest||folder!==browserFolder)return;
    $('filesWorkspace').textContent=data.workspace;
    renderWorkspaceFiles(data.items||[],{...ctx});
    $('filesLocation').textContent=folder||'/';
    if(data.truncated)fileProgress('تم عرض أول 200 عنصر في هذا المجلد.',ctx);
  }catch(error){fileProgress(error.message,ctx);}
}
async function uploadFiles(files){
  const selected=Array.from(files||[]);
  if(!selected.length||fileMutation)return;
  if(busy&&busyChatId===selectedChatId){toast('أوقف المهمة الحالية قبل رفع ملفات إلى مشروعها.');return;}
  let ctx;
  try{ctx=captureContext();}catch(error){toast(error.message);return;}
  const allowExtract=$('extractZip').checked;
  fileMutation=true;updateControls();
  let successful=0;
  try{
    await saveWorkspaceForFiles(ctx);
    for(const [index,file] of selected.entries()){
      if(!matchingCapture(ctx))break;
      if(file.size>100*1024*1024){fileProgress('تم تخطي '+file.name+': أكبر من 100 MB.',ctx);continue;}
      const extract=allowExtract && file.name.toLowerCase().endsWith('.zip');
      fileProgress(`رفع ${index+1} من ${selected.length}: ${file.name} (${formatBytes(file.size)})…`,ctx);
      try{
        const response=checkAuth(await fetch(fileApiUrl('/api/files/upload',{name:file.name,extract:extract?'1':'0'},ctx),{
          method:'POST',headers:requestHeaders({'Content-Type':'application/octet-stream'}),body:file
        }));
        const data=await response.json();
        if(!response.ok)throw new Error(data.error||'فشل رفع الملف.');
        successful++;
        if(!matchingCapture(ctx))break;
        fileProgress('تم رفع '+data.name+(data.extracted?' وفك المشروع في '+data.project_path:''),ctx);
        if(data.extracted && data.recommended_project_path){
          try{await chooseImportedProject(data.recommended_project_path,ctx,true);
            fileProgress('✓ المشروع جاهز للمراجعة: '+data.recommended_project_name+' ('+data.framework+')',ctx);
          }catch(error){fileProgress('تم الاستيراد، لكن لم يُفعّل المشروع: '+error.message,ctx);}
        }
      }catch(error){fileProgress('فشل رفع «'+file.name+'»: '+error.message,ctx);toast(error.message);if(!connected)break;}
    }
    if(matchingCapture(ctx)){
      $('uploadInput').value='';
      await refreshImportedProjects(ctx);await refreshWorkspaceFiles(ctx);
      if(successful===selected.length&&!activeImportedProject)fileProgress('اكتمل رفع '+successful+' ملف(ات).',ctx);
    }
  }catch(error){fileProgress(error.message,ctx);toast(error.message);}
  finally{fileMutation=false;updateControls();await poll();}
}
async function chooseImportedProject(projectPath,ctx=null,withinUpload=false){
  if(busy||sending||(!withinUpload&&fileMutation))throw new Error('أوقف العملية الحالية قبل تبديل المشروع.');
  ctx=ctx||captureContext();
  if(!matchingCapture(ctx))throw new Error('تغيرت المحادثة أو المشروع.');
  if(!withinUpload){fileMutation=true;updateControls();}
  try{
    const result=await post('/api/files/select_project',{chat_id:ctx.chatId,project_path:projectPath,workspace_revision:ctx.revision});
    if(!applyWorkspaceResult(ctx,result))return null;
    activeImportedProject=projectPath;browserFolder='';
    $('projectReviewActions').hidden=false;
    $('activeProjectName').textContent='المشروع الحالي: '+result.project_name;
    return result;
  }finally{
    if(!withinUpload){fileMutation=false;updateControls();await poll();}
  }
}
async function refreshImportedProjects(ctx=null){
  try{
    ctx=ctx||captureContext();
    if(!matchingCapture(ctx))return;
    const request=++projectsRequest;
    const response=checkAuth(await fetch(fileApiUrl('/api/files/projects',{},ctx),{headers:requestHeaders()}));
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||'تعذر قراءة المشاريع المستوردة');
    if(!matchingCapture(ctx)||request!==projectsRequest)return;
    const list=$('importedProjects');list.replaceChildren();
    activeImportedProject='';$('projectReviewActions').hidden=true;
    if(!data.items.length){
      const none=document.createElement('small');none.textContent='لا توجد مشاريع مستوردة بعد.';
      list.append(none);return;
    }
    for(const item of data.items){
      const card=document.createElement('div');card.className='imported-project-card';
      const label=document.createElement('div');label.className='imported-project-description';
      const name=document.createElement('strong');name.textContent=item.recommended_project_name;
      const meta=document.createElement('small');meta.textContent=item.framework+' · '+item.archive_path;
      label.append(name,meta);
      const select=document.createElement('button');select.type='button';select.className='file-primary';select.textContent='اختيار للمحادثة';
      const itemContext={...ctx};
      select.addEventListener('click',async()=>{
        try{
          if(!matchingCapture(itemContext))return;
          const result=await chooseImportedProject(item.recommended_project_path,itemContext);
          if(result&&matchingCapture(itemContext)){await refreshImportedProjects(itemContext);await refreshWorkspaceFiles(itemContext);fileProgress('أصبح المشروع الحالي: '+item.recommended_project_name,itemContext);}
        }catch(error){fileProgress(error.message,itemContext);toast(error.message);}
      });
      card.append(label,select);list.append(card);
      if(data.active_workspace && data.active_workspace.replaceAll('\\','/').endsWith(item.recommended_project_path)){
        activeImportedProject=item.recommended_project_path;
        $('projectReviewActions').hidden=false;
        $('activeProjectName').textContent='المشروع الحالي: '+item.recommended_project_name;
      }
    }
  }catch(error){fileProgress('تعذر تحميل قائمة المشاريع: '+error.message,ctx);}
}
$('filesRootBtn').addEventListener('click',()=>{browserFolder='';refreshWorkspaceFiles();});
$('filesBackBtn').addEventListener('click',()=>{
  browserFolder=browserFolder.includes('/')?browserFolder.slice(0,browserFolder.lastIndexOf('/')):'';
  refreshWorkspaceFiles();
});
$('reviewProjectBtn').addEventListener('click',async()=>{
  if(busy||fileMutation||!contextReady()){toast('توجد عملية جارية أو لم يكتمل تحميل المشروع.');return;}
  showFiles(false);
  await sendMessage(null,{fromVoice:false,message:'راجع المشروع الحالي المرفوع مراجعة فنية حقيقية. ابدأ بأداة project_overview ثم اقرأ ملفات README وملفات الإعداد والكود والاختبارات الأساسية. حدد المشاكل والأخطاء والأجزاء الناقصة واقترح تعديلات محددة بأسماء الملفات. لا تغيّر أي ملف في هذه المرحلة، ولا تدّعِ فحص ملف لم تقرأه.'});
});
$('filesBtn').addEventListener('click',()=>showFiles($('filesBackdrop').hidden));
$('closeFilesBtn').addEventListener('click',()=>showFiles(false));
$('filesOverlay').addEventListener('click',()=>showFiles(false));
$('chooseFilesBtn').addEventListener('click',()=>$('uploadInput').click());
$('uploadInput').addEventListener('change',event=>uploadFiles(event.target.files));
$('refreshFilesBtn').addEventListener('click',()=>refreshWorkspaceFiles());
$('exportProjectBtn').addEventListener('click',()=>downloadWorkspaceFile('',true));
$('dropZone').addEventListener('dragover',event=>{event.preventDefault();$('dropZone').classList.add('dragging');});
$('dropZone').addEventListener('dragleave',()=>$('dropZone').classList.remove('dragging'));
$('dropZone').addEventListener('drop',event=>{event.preventDefault();$('dropZone').classList.remove('dragging');uploadFiles(event.dataTransfer.files);});
function setSidebar(open){
  const sidebar=$('sidebar'), shell=document.querySelector('.app-shell');
  if(window.innerWidth<=720){
    sidebar.classList.toggle('open',open);sidebar.inert=!open;
  }else{
    shell.classList.toggle('hide-desktop-sidebar',!open);sidebar.classList.remove('open');
    sidebar.inert=!open;localStorage.setItem('smartagent_sidebar_hidden',String(!open));
  }
  $('toggleSidebar').setAttribute('aria-expanded',String(open));
  $('toggleSidebar').setAttribute('aria-label',open?'إخفاء الإعدادات':'إظهار الإعدادات');
}
function syncSidebar(){
  setSidebar(window.innerWidth<=720?$('sidebar').classList.contains('open'):localStorage.getItem('smartagent_sidebar_hidden')!=='true');
}
$('toggleSidebar').addEventListener('click',()=>{
  const isOpen=window.innerWidth<=720?$('sidebar').classList.contains('open'):!document.querySelector('.app-shell').classList.contains('hide-desktop-sidebar');
  setSidebar(!isOpen);
  if(!isOpen)$('newChatBtn').focus();
});
window.addEventListener('resize',syncSidebar);
window.addEventListener('keydown',event=>{
  const active=!$('approvalBackdrop').hidden?$('approvalBackdrop'):(!$('filesBackdrop').hidden?$('filesBackdrop'):null);
  if(event.key==='Escape'){
    if(active===$('approvalBackdrop')){event.preventDefault();$('rejectApproval').focus();return;}
    if(active===$('filesBackdrop')){event.preventDefault();showFiles(false);return;}
    if(window.innerWidth<=720&&$('sidebar').classList.contains('open')){setSidebar(false);$('toggleSidebar').focus();}
  }
  if(active&&event.key==='Tab'){
    const elements=[...active.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]')].filter(el=>!el.hidden&&el.getClientRects().length>0);
    if(!elements.length)return;
    const first=elements[0],last=elements.at(-1);
    if(!active.contains(document.activeElement)){event.preventDefault();first.focus();}
    else if(event.shiftKey && document.activeElement===first){event.preventDefault();last.focus();}
    else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first.focus();}
  }
});
syncSidebar();

function setTheme(theme){
  const dark=theme==='dark';
  document.documentElement.dataset.theme=dark?'dark':'light';
  $('themeBtn').textContent=dark?'☀ الوضع الفاتح':'☾ الوضع الداكن';
  $('themeBtn').setAttribute('aria-pressed',String(dark));
  localStorage.setItem('smartagent_theme',dark?'dark':'light');
}
setTheme(localStorage.getItem('smartagent_theme')==='dark'?'dark':'light');
$('themeBtn').addEventListener('click',()=>setTheme(document.documentElement.dataset.theme==='dark'?'light':'dark'));

function updateExportButtons(){
  $('exportReviewMd').disabled=!latestReport&&!lastReviewProgress;
  $('exportReviewHtml').disabled=!latestReport&&!lastReviewProgress;
  $('exportReviewJson').disabled=!latestReport&&!lastReviewProgress;
  $('reviewExports').hidden=!latestReport&&!lastReviewProgress;
}
function renderReviewProgress(data){
  const next=data&&typeof data==='object'&&!Array.isArray(data)?data:null;
  const signature=JSON.stringify(next);
  if(signature===reviewSignature){updateExportButtons();return;}
  reviewSignature=signature;lastReviewProgress=next;
  const panel=$('reviewProgress'),list=$('reviewFileList'),stats=$('reviewStats');
  panel.hidden=!lastReviewProgress;list.replaceChildren();stats.replaceChildren();
  updateExportButtons();
  if(!lastReviewProgress)return;
  const progress=lastReviewProgress;
  const files=Array.isArray(progress.files)?progress.files:[], counts=progress.counts||progress;
  const total=Number(counts.targeted??counts.total??files.length)||0;
  const full=Number(counts.full??counts.complete??counts.read_complete)||0;
  const partial=Number(counts.partial)||0;
  const unread=Number(counts.unread??Math.max(0,total-full-partial))||0;
  for(const [title,value] of [['مستهدف',total],['مقروء بالكامل',full],['جزئي',partial],['غير مقروء',unread]]){
    const cell=document.createElement('div'),strong=document.createElement('strong'),label=document.createElement('span');
    strong.textContent=String(value);label.textContent=title;cell.append(strong,label);stats.append(cell);
  }
  $('reviewReadMeter').max=Math.max(1,total);$('reviewReadMeter').value=Math.min(full,total);
  $('reviewSummary').textContent='قراءة '+full+' من '+total+' ملف مستهدف'+(progress.discovered!=null?'؛ المكتشف: '+progress.discovered:'')+(progress.excluded!=null?'؛ المستبعد: '+(Array.isArray(progress.excluded)?progress.excluded.length:progress.excluded):'')+'؛ القراءة وحدها ليست إثبات تحليل أو اختبار.';
  const tests=progress.tests||progress.tested||[];
  const testsNode=$('reviewTests');testsNode.replaceChildren();
  const testsSummary=document.createElement('div');
  testsSummary.textContent=Array.isArray(tests)&&tests.length?'أدلة الاختبارات المسجلة: '+tests.length:'لا يوجد دليل اختبار مسجّل في هذه المراجعة.';
  testsNode.append(testsSummary);
  if(Array.isArray(tests)&&tests.length){
    const testList=document.createElement('ul');
    for(const test of tests){
      const item=document.createElement('li');
      if(typeof test==='object'&&test){item.textContent=String(test.command??test.path??'اختبار')+' — '+(test.ok===true?'نجح':test.ok===false?'فشل':'النتيجة غير محددة');}
      else item.textContent=String(test);
      item.dir='auto';testList.append(item);
    }testsNode.append(testList);
  }
  for(const file of files){
    if(!file||typeof file!=='object')continue;
    const entry=document.createElement('li'),path=document.createElement('bdi'),status=document.createElement('span');
    path.textContent=String(file.path||file.name||'');path.dir='auto';
    status.textContent=String(file.status||'')+(file.total!=null?' · '+file.total+' سطر':'')+(Array.isArray(file.ranges)&&file.ranges.length?' · النطاقات: '+file.ranges.map(r=>Array.isArray(r)?r.join('–'):String(r)).join('، '):'')+(file.reason?' · '+file.reason:'');
    entry.append(path,status);list.append(entry);
  }
}
function exportReview(format){
  const snapshot={chat_id:selectedChatId,exported_at:new Date().toISOString(),report:latestReport,review_progress:lastReviewProgress};
  if(!snapshot.report&&!snapshot.review_progress)return;
  const name='SmartAgent_Review_'+new Date().toISOString().slice(0,10);
  if(format==='json'){downloadBlob(new Blob([JSON.stringify(snapshot,null,2)],{type:'application/json;charset=utf-8'}),name+'.json');return;}
  let text=snapshot.report||'';
  if(snapshot.review_progress)text+='\n\n## سجل أدلة القراءة\n\n```json\n'+JSON.stringify(snapshot.review_progress,null,2)+'\n```';
  if(format==='md'){downloadBlob(new Blob([text],{type:'text/markdown;charset=utf-8'}),name+'.md');return;}
  const rendered=document.createElement('div');renderSafeMarkdown(rendered,text);
  downloadBlob(new Blob(['<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><title>تقرير SmartAgent</title><style>body{max-width:900px;margin:32px auto;padding:16px;font-family:Arial,sans-serif;line-height:1.8}pre{direction:ltr;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere;background:#eee;padding:12px}td,th{padding:8px;border:1px solid #bbb}</style><body>'+rendered.outerHTML+'</body></html>'],{type:'text/html;charset=utf-8'}),name+'.html');
}
$('exportReviewMd').addEventListener('click',()=>exportReview('md'));
$('exportReviewHtml').addEventListener('click',()=>exportReview('html'));
$('exportReviewJson').addEventListener('click',()=>exportReview('json'));
updateExportButtons();updateControls();
poll();refreshWhisperStatus();window.setInterval(poll,700);window.setInterval(refreshWhisperStatus,4000);
