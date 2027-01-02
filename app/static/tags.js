'use strict';
// 印が付いた後の追加分は、仕分けをもう一度頼むまで未分類。
const partTag=p=>p.tag||'unsure';
const tagName=key=>t(PART_NAMES[PARTS.indexOf(key)]);
const hasTags=n=>n.parts.some(p=>p.tag);

async function initialJudge(n){
  const rule=formatOf('split')?.templates[noteLanguage()];
  // ノートを開いた後に、録音の長さや基準が変わった。
  if(n.duration!==n.job.duration||rule!==n.templates?.split){
    return (await api(noteUrl(n)+'/note')).defaultJudge;
  }
  return n.defaultJudge;
}

function showJudge(n){
  const split=n.kind==='split';
  $('judge').hidden=!split;
  $('kindHint').hidden=split;
  for(const b of $('judge').children)b.setAttribute('aria-pressed',b.dataset.judge===n.judge);
  $('formatOpen').hidden=split&&n.judge!=='day';
  $('formatOpen').firstElementChild.textContent=split?t('仕分けの基準'):t('テンプレートの内容');
}

// 仕分けが終わった。入力中の本文やカーソルはそのままにして、印だけを取り込む。
async function syncTags(n,job){
  const finished=job.outputs?.split?.finished;
  if(!finished||finished===n.job.outputs?.split?.finished)return;
  const data=await api(noteUrl(n)+'/note');
  if(!n.open||data.version!==n.version||n.reshaping)return;
  const tags=new Map(data.parts.map(p=>[p.refs?.[0],p]));
  let changed=false;
  for(const p of n.parts){
    const next=tags.get(p.refs?.[0]);
    if(!next||p.aiTag==next.aiTag&&p.handTag==next.handTag)continue;
    Object.assign(p,{tag:next.tag,aiTag:next.aiTag,handTag:next.handTag});
    changed=true;
  }
  n.defaultJudge=data.defaultJudge;
  if(!changed)return;
  if(PARTS.includes(n.page))n.loaded=null;
  clearTagUndo(n);
  paintFullTags(n);
}

function tagButton(n,i){
  const p=n.parts[i],key=partTag(p),b=node('button','partTag');
  b.dataset.tag=key;
  b.setAttribute('aria-haspopup','dialog');
  b.setAttribute('aria-describedby','noteETA');
  b.setAttribute('aria-label',[timestamp(p.start),tagName(key),p.handTag?t('手動'):'',t('印を変更')].filter(Boolean).join(' · '));
  if(p.handTag)b.innerHTML='<svg class="i" aria-hidden="true"><use href="#pencil"/></svg>';
  b.append(tagName(key));
  b.insertAdjacentHTML('beforeend','<svg class="i down" aria-hidden="true"><use href="#chev"/></svg>');
  b.disabled=!!n.sorting;
  b.onclick=()=>chooseTag(n,i,b);
  return b;
}
function paintBadge(n,i,tagged){
  const row=n.rows[i];
  row.badge?.remove();
  row.badge=null;
  if(!tagged||row.part.tag==='business')return;
  row.badge=tagButton(n,i);
  row.speaker.after(row.badge);
}
function paintFullTags(n){
  const tagged=hasTags(n);
  n.rows.forEach((_,i)=>paintBadge(n,i,tagged));
}

function drawTagged(n){
  const key=n.page,box=$('minutesText'),rows=[],texts=[];
  n.parts.forEach((p,i)=>{
    n.rows[i].tagTime=null;
    if(partTag(p)!==key)return;
    const row=node('section','tagRow'),time=node('button','tagTime');
    time.innerHTML='<svg class="i" aria-hidden="true"><use href="#go"/></svg>';
    time.append(timestamp(p.start));
    time.disabled=n.rows[i].play.disabled;
    time.setAttribute('aria-label',timestamp(p.start)+t(' から再生'));
    time.onclick=()=>playPart(i);
    n.rows[i].tagTime=time;
    const who=node('b','',p.speaker);
    row.append(time,who,tagButton(n,i),node('div','tagWords',p.text));
    rows.push(row);
    texts.push('['+p.label+']'+(p.speaker?' '+p.speaker+'：':'')+'\n'+p.text+'\n');
  });
  n.loaded='tags/'+key+'/'+n.version;
  n.reportText=texts.join('\n');
  $('copyText').disabled=!rows.length;
  box.replaceChildren(...(rows.length?rows:[t('発言なし')]));
  paintPlayer();
}

function chooseTag(n,i,button){
  if(!n.open||n.reshaping||n.sorting)return;
  const p=n.parts[i],menu=$('tagMenu'),at=button.getBoundingClientRect();
  const choose=tag=>{
    menu.close();
    queueTag(n,p,tag);
  };
  menu.replaceChildren(...PARTS.map(key=>{
    const b=node('button','',tagName(key));
    b.dataset.tag=key;
    b.setAttribute('aria-pressed',key===partTag(p));
    if(key===partTag(p))b.insertAdjacentHTML('beforeend','<svg class="i" aria-hidden="true"><use href="#checkIcon"/></svg>');
    b.onclick=()=>choose(key);
    return b;
  }));
  if(p.handTag){
    const reset=node('button','restoreTag',p.aiTag?t('AIの印に戻す'):t('印を解除'));
    reset.onclick=()=>choose(null);
    menu.append(reset);
  }
  menu.showModal();
  const h=menu.offsetHeight;
  menu.style.left=Math.max(8,Math.min(at.right-menu.offsetWidth,innerWidth-menu.offsetWidth-8))+'px';
  menu.style.top=Math.max(8,at.bottom+h+14<innerHeight?at.bottom+6:at.top-h-6)+'px';
  menu.querySelector('[aria-pressed=true]').focus({preventScroll:true});
}
function clearTagUndo(n){
  if(!n.tagUndo)return;
  clearTimeout(n.tagUndo.timer);
  n.tagUndo=null;
  if(n.open&&!n.dropped)$('undoBar').hidden=true;
}
function queueTag(n,p,tag,undo=false){
  if(!n.open||n.sorting||n.reshaping)return;
  clearTagUndo(n);
  n.tagQueue.push({p,tag,undo});
  n.flush();
}
async function storeTag(n,{p,tag,undo}){
  const i=n.parts.indexOf(p);
  if(i<0||n.sorting)return;
  const before=p.handTag||null;
  if(tag===before||tag===p.tag&&!undo)return;
  await commitDrop();
  const data=await api(noteUrl(n)+'/tag','PUT',JSON.stringify({version:n.version,ref:p.refs[0],tag}));
  n.version=data.version;
  p.handTag=tag;p.tag=tag||p.aiTag;
  if(!n.open)return;
  const focus=document.activeElement.closest('.partTag');
  const position=[...$('minutesText').querySelectorAll('.partTag')].indexOf(focus);
  if(hasTags(n))paintBadge(n,i,true);
  else paintFullTags(n);
  updateTabs();
  if(focus&&!focus.isConnected){
    const next=$('minutesText').querySelectorAll('.partTag');
    const b=n.page==='text'?n.rows[i].badge||n.rows[i].speaker:next[Math.min(position,next.length-1)]||$(n.page+'Tab');
    b?.focus({preventScroll:true});
  }
  if(!undo&&!n.tagQueue.length){
    n.tagUndo={p,tag:before,timer:setTimeout(()=>clearTagUndo(n),ENDED)};
    $('undoText').textContent=t('印を変更')+' · '+tagName(partTag(p));
    $('undoBar').hidden=false;
  }
  refresh();
}

function setupTags(){
  for(const b of $('judge').children)b.onclick=()=>{
    note.judge=b.dataset.judge;
    showJudge(note);
  };
  $('excluded').onclick=()=>switchTab('private');
  const menu=$('tagMenu');
  menu.onclick=e=>{
    if(e.target!==menu)return;
    const r=menu.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)menu.close();
  };
  menu.onkeydown=e=>{
    if(!['ArrowUp','ArrowDown'].includes(e.key))return;
    e.preventDefault();
    const buttons=[...menu.children],step=e.key==='ArrowDown'?1:-1;
    buttons[(buttons.indexOf(document.activeElement)+buttons.length+step)%buttons.length].focus();
  };
}
