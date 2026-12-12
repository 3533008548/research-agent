'use strict';
const $ = id => document.getElementById(id);
const paper = $('paper'), view = $('view'), question = $('question');
let meta, page = 6, mode = 'area', zoom = 1, lines = [], selected = [];
let adding = false, busy = false, version = 0, reading = 0, drag = null;
let docked = false, draftRevision = 0, draggedTab = false;
let inspectedSources=null;
const turns = [];
const measure = document.createElement('canvas').getContext('2d');
const node = (tag, cls, value) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value !== undefined) el.textContent = value;
  return el;
};
const btn = (label, cls, handler) => {
  const b = node('button', cls, label); b.type = 'button'; b.onclick = handler; return b;
};
function status(message, kind = '') {
  $('status').className = kind; $('status').textContent = message;
}
async function api(url, body) {
  const response = await fetch(url, body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json','X-Reader-Token':meta.token},
    body:JSON.stringify(body)
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : '请求失败，请重试。');
  }
  return response.json();
}
function setMode(value) {
  mode=value; paper.className=value+'-mode';
  $('textMode').setAttribute('aria-pressed',String(mode==='text'));
  $('areaMode').setAttribute('aria-pressed',String(mode==='area'));
  refreshHint();
}
function refreshHint() {
  const msg=mode==='text' ? '选中原文，引用即进入会话草稿。' : '拖框选择公式、算法或图片，松开后即可在会话中编辑问题。';
  $('hint').textContent=adding ? '对照选择中 · 可先翻页，再选择第二处原文。' : msg;
  $('hint').classList.toggle('em',adding);
}
function relativeBox(el,box) {
  const [w,h]=meta.sizes[page-1];
  Object.assign(el.style,{left:box[0]/w*100+'%',top:box[1]/h*100+'%',
    width:(box[2]-box[0])/w*100+'%',height:(box[3]-box[1])/h*100+'%'});
}
function layout() {
  if (!meta || !view.clientWidth) return;
  const [w,h]=meta.sizes[page-1], css=getComputedStyle(view);
  const inner=view.clientWidth-parseFloat(css.paddingLeft)-parseFloat(css.paddingRight);
  const display=Math.max(120,Math.floor(inner*zoom));paper.style.width=display+'px';
  paper.style.height=display*h/w+'px';$('scale').value=Math.round(zoom*100)+'%';
  const factor=display/w;
  for(const span of $('lines').children) {
    const box=lines[Number(span.dataset.line)].box;
    const size=Math.max(1,(box[3]-box[1])*factor);
    span.style.fontSize=size+'px';
    measure.font=size+'px "Times New Roman"';
    const natural=measure.measureText(span.textContent).width;
    span.style.transform='scaleX('+((box[2]-box[0])*factor/Math.max(.01,natural))+')';
  }
}
async function openPage(n) {
  if (!meta||n<1||n>meta.sizes.length) return false;
  const tick=++reading;page=n;
  $('pages').value=String(n);$('prev').disabled=n===1;$('next').disabled=n===meta.sizes.length;
  $('lines').replaceChildren();lines=[];$('marks').replaceChildren();$('scan').src='/pages/'+n+'/image';
  $('scan').alt='BJOR 论文第 '+n+' 页';view.scrollTo(0,0);
  layout();drawMarks();
  const data=await api('/pages/'+n+'/lines');
  if (tick!==reading) return false;
  lines=data;
  const fragment=document.createDocumentFragment();
  data.forEach((line,i)=>{
    const span=node('span','line',line.text);span.dataset.line=i;
    const [w,h]=meta.sizes[n-1];span.style.left=line.box[0]/w*100+'%';span.style.top=line.box[1]/h*100+'%';
    fragment.append(span);
  });
  $('lines').replaceChildren(fragment);layout();return true;
}
function drawMarks() {
  $('marks').replaceChildren();
  (inspectedSources||selected).forEach((sel,i)=>{
    if(sel.page!==page) return;
    sel.rects.forEach((b,j)=>{
      const mark=node('span','mark'+(i?' alt':'')+(j===0?' first':'')+(sel.spec.mode==='text'?' txt':''));
      mark.dataset.id='S'+(i+1);relativeBox(mark,b);$('marks').append(mark);
    });
  });
}
async function locate(sel) {
  if (!docked) showCenter('paper');
  if(page!==sel.page && !await openPage(sel.page)) return;
  const [w,h]=meta.sizes[page-1], [x0,y0]=sel.box;
  const b=paper.getBoundingClientRect(),v=view.getBoundingClientRect();
  view.scrollBy({left:b.left-v.left+x0/w*b.width-22,top:b.top-v.top+y0/h*b.height-38,behavior:'instant'});
  if(innerWidth<=650)view.scrollIntoView({block:'center',behavior:'smooth'});
}
function key(list) {return JSON.stringify(list.map(s=>s.spec));}
function showCenter(tab) {
  $('readerPanel').hidden=tab!=='paper';
  $('centerChat').hidden=tab!=='chat'||docked;
  $('paperTab').classList.toggle('active',tab==='paper');
  $('chatTab').classList.toggle('active',docked||tab==='chat');
  layout();
}
function moveChat(toRight) {
  docked=toRight;
  const host=toRight ? $('rightChat') : $('centerChat');
  const tabs=toRight ? $('rightTabs') : $('centerTabs');
  const tab=$('chatTab');
  if (tab.parentElement!==tabs) tabs.insertBefore(tab,toRight?$('moveBack'):null);
  if ($('chatSurface').parentElement!==host) host.append($('chatSurface'));
  $('chatSurface').hidden=false;
  $('rightChat').hidden=!toRight;
  $('dockEmpty').hidden=toRight;
  $('rightTitle').hidden=toRight;
  $('moveBack').hidden=!toRight;
  tab.title=toRight?'拖回工作台，或按 Alt+Shift+←':'拖到右侧栏，或按 Alt+Shift+→';
  showCenter(toRight?'paper':'chat');
}
function clearDrag() {
  draggedTab=false;
  document.body.classList.remove('drag-to-center','drag-to-right');
  $('rightPane').classList.remove('over');
  $('workbench').classList.remove('over');
}
const dragType='application/x-research-workbench-tab';
$('chatTab').addEventListener('dragstart',e=>{
  e.dataTransfer.setData(dragType,'chat');
  e.dataTransfer.effectAllowed='move';
  draggedTab=true;document.body.classList.add(docked?'drag-to-center':'drag-to-right');
});
$('chatTab').addEventListener('dragend',clearDrag);
for (const [target,toRight] of [[$('rightPane'),true],[$('workbench'),false]]) {
  target.addEventListener('dragover',e=>{
    if (!draggedTab||docked===toRight) return;
    e.preventDefault();e.dataTransfer.dropEffect='move';target.classList.add('over');
  });
  target.addEventListener('dragleave',e=>{
    if (!target.contains(e.relatedTarget)) target.classList.remove('over');
  });
  target.addEventListener('drop',e=>{
    if(!draggedTab||docked===toRight||e.dataTransfer.getData(dragType)!=='chat') return;
    e.preventDefault();clearDrag();moveChat(toRight);$('chatTab').focus();
  });
}
$('paperTab').onclick=()=>showCenter('paper');
$('chatTab').onclick=()=>{if(!docked)showCenter('chat');question.focus({preventScroll:true});};
$('dockNow').onclick=()=>moveChat(true);
$('moveBack').onclick=()=>moveChat(false);
$('chatTab').onkeydown=e=>{
  if(e.altKey&&e.shiftKey&&['ArrowLeft','ArrowRight'].includes(e.key)){
    e.preventDefault();moveChat(e.key==='ArrowRight');$('chatTab').focus();
  }
};
function referencesChanged() {
  inspectedSources=null;
  draftRevision++;
}
function setAdding(on) {
  adding=on;$('compare').textContent=on?'取消对照':'＋ 加一处对照';
  $('compare').setAttribute('aria-pressed',String(on));refreshHint();
}
function renderCards() {
  const cards=$('cards');cards.replaceChildren();
  selected.forEach((s,i)=>{
    const card=node('article','card'),head=node('div','card-head'),body=node('div','card-body');
    head.append(node('b','','S'+(i+1)),node('span','','第 '+s.page+' 页 · '+s.name),
      btn('定位 ↗','link',()=>locate(s)),btn('×','remove',()=>{
        ++version;selected=selected.filter((_,j)=>i!==j);referencesChanged();setAdding(false);renderCards();
      }));
    head.lastChild.setAttribute('aria-label','移除选区 S'+(i+1));
    if(s.image){const im=node('img');im.src=s.image;im.alt='将发送的原页裁图';body.append(im);}
    else body.append(node('p','quote',s.quote));
    card.append(head,body);cards.append(card);
  });
  $('compare').hidden=selected.length!==1;
  $('send').disabled=busy||!question.value.trim();drawMarks();
}
async function choose(spec,reveal=false) {
  const tick=++version;const previous=selected;
  const append=adding&&previous.length===1;
  try {
    const selection=await api('/selection',spec);
    if(tick!==version) return;
    if(append&&key(previous)===key([selection])) {status('这处已经加入，请再选另一处。');return;}
    selected=append?[previous[0],selection]:[selection];
    setAdding(false);
    referencesChanged();
    if(!docked) moveChat(true);
    if(!busy)status('');
    renderCards();if(reveal) await locate(selection);
    if(tick===version){
      question.focus({preventScroll:true});
      question.setSelectionRange(question.value.length,question.value.length);
      if(innerWidth<=650) $('askForm').scrollIntoView({block:'nearest'});
    }
  } catch(error){status(error.message,'error');}
}
function selectionText() {
  if(mode!=='text') return;
  const selection=window.getSelection();
  if(!selection.rangeCount||selection.isCollapsed) return;
  const range=selection.getRangeAt(0),layer=$('lines');
  if(!layer.contains(range.startContainer)||!layer.contains(range.endContainer))return;
  const slices=[];
  for(const span of layer.children){
    if(!range.intersectsNode(span))continue;
    const text=span.firstChild;
    if(!text)continue;
    // DOM ranges use UTF-16 offsets. PyMuPDF character indices count Unicode scalars.
    const offset=i=>Array.from(text.data.slice(0,i)).length;
    const a=range.startContainer===text?offset(range.startOffset):0;
    const b=range.endContainer===text?offset(range.endOffset):Array.from(text.data).length;
    if(b>a && text.data.trim())slices.push({line:Number(span.dataset.line),start:a,end:b});
  }
  if(!slices.length)return;
  selection.removeAllRanges();void choose({document:meta.sha,page,mode:'text',slices});
}
function point(e) {
  const r=paper.getBoundingClientRect(), [w,h]=meta.sizes[page-1];
  return [Math.min(w,Math.max(0,(e.clientX-r.left)*w/r.width)),Math.min(h,Math.max(0,(e.clientY-r.top)*h/r.height))];
}
function ordered(a,b){return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];}
let textStart=null;
function textPoint(e){
  const caret=document.caretPositionFromPoint?.(e.clientX,e.clientY);
  const range=caret?null:document.caretRangeFromPoint?.(e.clientX,e.clientY);
  const text=caret?.offsetNode??range?.startContainer;
  if(text?.nodeType!==Node.TEXT_NODE||!$('lines').contains(text)) return null;
  return {text,offset:caret?.offset??range.startOffset};
}
paper.addEventListener('pointerdown',e=>{
  if(e.button!==0||!e.isPrimary)return;
  if(mode==='text'){
    textStart=e.pointerType==='mouse'?textPoint(e):null;
    return;
  }
  e.preventDefault();drag={start:point(e),id:e.pointerId,page};paper.setPointerCapture(e.pointerId);
  $('dragbox').hidden=false;relativeBox($('dragbox'),ordered(drag.start,drag.start));
});
paper.addEventListener('pointermove',e=>{
  if(drag&&drag.id===e.pointerId)relativeBox($('dragbox'),ordered(drag.start,point(e)));
});
paper.addEventListener('pointerup',e=>{
  if(!drag){
    if(mode==='text'){
      const end=textStart&&textPoint(e);
      // Some Chromium layouts move a collapsed caret across the PDF text layer.
      // Rebuild the dragged range from its actual text endpoints in that case.
      if(end&&getSelection().isCollapsed&&textStart.text.isConnected){
        getSelection().setBaseAndExtent(textStart.text,textStart.offset,end.text,end.offset);
      }
      textStart=null;setTimeout(selectionText,0);
    }
    return;
  }
  if(drag.id!==e.pointerId)return;
  const bounds=ordered(drag.start,point(e)),originalPage=drag.page;
  drag=null;$('dragbox').hidden=true;
  if(bounds[2]-bounds[0]>=3&&bounds[3]-bounds[1]>=3&&originalPage===page)
    void choose({document:meta.sha,page,mode:'area',box:bounds.map(v=>Number(v.toFixed(3)))});
});
paper.addEventListener('pointercancel',()=>{drag=null;textStart=null;$('dragbox').hidden=true;});
document.addEventListener('keyup',e=>{if(e.shiftKey||e.key==='Shift')selectionText();});
function inspectSource(turn,source) {
  inspectedSources=turn.sources;drawMarks();void locate(source);
}
function renderTurns(){
  const area=$('conversation');area.replaceChildren();
  $('chatEmpty').hidden=turns.length>0;
  for(const turn of turns){
    const block=node('article','turn'),user=node('div','user-msg');
    user.append(node('div','by','你'),node('p','',turn.question));
    turn.sources.forEach((s,i)=>user.append(btn('S'+(i+1)+' · 第 '+s.page+' 页 · '+s.name,'cite',()=>inspectSource(turn,s))));
    block.append(user,node('div','by','Codex'));
    if(!turn.answer){
      block.append(node('p',turn.failed?'error':'loading',turn.failed?'本次发送失败。':'正在回答…'));
      area.append(block);continue;
    }
    const answer=node('p');
    for(const part of turn.answer.split(/(\[S[12]\])/g)){
      const match=part.match(/^\[S([12])\]$/);const sel=match&&turn.sources[Number(match[1])-1];
      if(sel)answer.append(btn(part,'cite',()=>inspectSource(turn,sel)));
      else answer.append(document.createTextNode(part));
    }
    const foot=node('div','turn-foot');
    if(turn.sources.length)foot.append(btn('引用原选区追问','link',()=>{
      ++version;selected=[...turn.sources];inspectedSources=null;setAdding(false);
      draftRevision++;renderCards();question.focus();
    }));
    block.append(answer,foot);area.append(block);
  }
}
$('askForm').addEventListener('submit',async e=>{
  e.preventDefault();const q=question.value.trim();if(!q||busy)return;
  const sources=[...selected];
  const history=turns.filter(t=>t.answer).slice(-3).map(t=>({
    question:t.question,answer:t.answer.slice(0,9000),
    sources:t.sources.map(s=>({page:s.page,name:s.name,quote:s.quote.slice(0,900)}))
  }));
  const turn={sources,question:q,answer:''},revision=++draftRevision;
  turns.push(turn);busy=true;question.value='';selected=[];
  inspectedSources=sources;setAdding(false);renderCards();renderTurns();
  $('messages').scrollTop=$('messages').scrollHeight;status('');
  try{
    const data=await api('/ask',{question:q,selections:sources.map(s=>s.spec),history});
    turn.answer=data.answer;
  }catch(error){
    turn.failed=true;status(error.message,'error');
    if(draftRevision===revision){
      selected=sources;inspectedSources=null;question.value=q;
    }
  }
  finally{busy=false;renderTurns();renderCards();$('messages').scrollTop=$('messages').scrollHeight;}
});
$('textMode').onclick=()=>setMode('text');$('areaMode').onclick=()=>setMode('area');
$('compare').onclick=()=>setAdding(!adding);
$('pages').onchange=e=>openPage(Number(e.target.value)).catch(err=>status(err.message,'error'));
$('prev').onclick=()=>openPage(page-1);$('next').onclick=()=>openPage(page+1);
function changeZoom(delta){zoom=Math.min(2.5,Math.max(.75,zoom+delta));layout();}
$('smaller').onclick=()=>changeZoom(-.25);$('larger').onclick=()=>changeZoom(.25);
question.oninput=()=>{draftRevision++;$('send').disabled=busy||!question.value.trim();};
question.onkeydown=e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter')$('askForm').requestSubmit();};
new ResizeObserver(layout).observe(view);
async function boot(){
  $('centerChat').append($('chatSurface'));$('chatSurface').hidden=false;
  meta=await api('/paper');
  meta.sizes.forEach((_,i)=>{const opt=node('option','','第 '+(i+1)+' / '+meta.sizes.length+' 页');opt.value=i+1;$('pages').append(opt);});
  for(const preset of meta.presets){
    $('presets').append(btn(preset.name,'',()=>{
      setMode(preset.spec.mode);void choose(preset.spec,true);
    }));
  }
  await openPage(6);setMode('area');
  renderCards();
}
boot().catch(err=>status('论文打开失败。'+err.message,'error'));
