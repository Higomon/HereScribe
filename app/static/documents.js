'use strict';
// 作った文書の画面。見出しと項目に分けて並べ、その場で直し、時刻から録音を聞く。
// 文書そのものは 1 つのテキストで、1 行ずつ直す。直していない行は、1 文字も変えない。
const LINE=/^(\s*)((?:・|[-•]\s|\d+[.．]\s?)?)([^]*?)((?:\s*\[\d+:\d\d:\d\d\])*)\s*$/;
const ENDED=8000;  // 「元に戻す」を出しておく時間
function readLines(text){
  const raws=text.replace(/\r/g,'').replace(/\n+$/,'').split('\n');
  return raws.map((raw,i)=>{
    let m;
    if(m=raw.match(/^【(.+)】\s*$/))return {raw,kind:'h3',before:'【',parts:[m[1]],after:'】'};
    if(m=raw.match(/^(■\s*)(.+)$/))return {raw,kind:'h4',before:m[1],parts:[m[2]],after:''};
    if(/^[A-Z][A-Z ,'&/-]{2,}$/.test(raw))return {raw,kind:'h3',before:'',parts:[raw],after:''};
    if(!raw.trim())return {raw,kind:'gap'};
    const [,space,mark,body,times]=raw.match(LINE);
    // 空行のあとの「1. 目的」は、続く行が番号でなければ見出し
    if(/^\d/.test(mark)&&!times&&!space&&body.length<=30&&!raws[i-1]?.trim()&&!/^\d+[.．]/.test(raws[i+1]||''))
      return {raw,kind:'h3',before:'',parts:[raw],after:''};
    return {raw,kind:mark?'item':space?'more':'line',before:space,mark,parts:mark?body.split(/(\s*[｜|]\s*)/):[body],after:times};
  });
}
const writeLine=line=>line.kind==='gap'?line.raw:line.before+(line.mark||'')+line.parts.join('')+line.after;
class NoteDocument{
  constructor(n,key,text,mark){
    Object.assign(this,{n,key,mark,lines:readLines(text),dirty:false,blocked:false,saving:null,timer:0,savedAt:0});
  }
  get text(){return this.lines.map(l=>l.raw).join('\n')+'\n'}
  get shown(){return note===this.n&&this.n.doc===this}
  get held(){return this.dirty||this.saving||$('minutesText').contains(document.activeElement)||Date.now()-this.savedAt<4000}
  touch(line){
    if(line)line.raw=writeLine(line);
    this.n.reportText=this.text;this.dirty=true;
    clearTimeout(this.timer);
    if(this.blocked)return;
    $('saved').className='';$('saved').textContent=t('保存中…');
    this.timer=setTimeout(()=>this.flush(),650);
  }
  // 戻り値は、全部保存できたか
  async flush(){
    clearTimeout(this.timer);
    if(this.saving)await this.saving;
    if(this.blocked)return false;
    if(!this.dirty)return true;
    this.dirty=false;
    this.saving=(async()=>{
      try{
        const r=await api(noteUrl(this.n)+'/'+this.key,'PUT',JSON.stringify({text:this.text,mark:this.mark}));
        this.mark=this.n.loaded=r.mark;this.savedAt=Date.now();
        if(this.shown){$('saved').className='';$('saved').textContent=t('保存済み');$('retry').hidden=true}
      }catch(e){
        this.dirty=this.blocked=true;
        if(!this.shown)return;
        $('saved').className='error';
        $('saved').textContent=e.code===409?t('別の画面で更新されました。コピーしてから開き直してください。'):t('未保存です。再試行またはダウンロードしてください。');
        $('retry').hidden=e.code===409;
      }
    })();
    await this.saving;this.saving=null;
    return !this.blocked&&(!this.dirty||this.flush());
  }
  retry(){this.blocked=false;return this.flush()}
  draw(focus,caret=0){
    const box=$('minutesText');
    box.replaceChildren(...this.lines.map((line,i)=>this.row(line,i)).filter(Boolean));
    paintTimes();
    if(focus===undefined)return;
    const field=box.querySelector('[data-line="'+focus+'"] [contenteditable]');
    if(!field)return;
    field.focus();
    const range=document.createRange(),text=field.firstChild;
    text?range.setStart(text,Math.min(caret,text.length)):range.setStart(field,0);
    getSelection().removeAllRanges();getSelection().addRange(range);
  }
  row(line,i){
    if(line.kind==='gap')return null;
    const el=node(line.kind==='h3'||line.kind==='h4'?line.kind:'div','docLine '+line.kind);
    el.dataset.line=i;
    if(line.mark)el.append(node('span','docMark',line.mark.trim()));
    const words=node('div','docWords');
    line.parts.forEach((part,k)=>{
      if(k%2)return;
      const field=node('span',k?'docSide':'',part);
      field.contentEditable='plaintext-only';field.spellcheck=false;
      field.oninput=()=>{line.parts[k]=field.textContent.replace(/\s*\n\s*/g,' ');this.touch(line)};
      field.onkeydown=e=>this.key_(e,field,line,i,k);
      words.append(field);
    });
    el.append(words);
    const times=line.after.match(/\d+:\d\d:\d\d/g);
    if(times)el.append(...times.slice(0,3).map(timeButton));
    return el;
  }
  // 改行で項目を増やし、空の項目は Backspace で消す
  key_(e,field,line,i,k){
    if(e.isComposing||e.keyCode===229)return;
    if(e.key==='Enter'){
      e.preventDefault();
      if(k||!['item','more','line'].includes(line.kind))return;
      const at=caretIn(field),text=line.parts[0],next={kind:line.kind,before:line.before,mark:line.mark,parts:[text.slice(at)],after:''};
      line.parts[0]=text.slice(0,at);line.raw=writeLine(line);
      this.lines.splice(i+1,0,next);this.renumber(next);this.draw(i+1);
    }else if(e.key==='Backspace'&&!k&&!line.parts.join('').trim()&&['item','more','line'].includes(line.kind)){
      e.preventDefault();
      this.lines.splice(i,1);this.renumber();
      const prev=this.lines.findLastIndex((l,n)=>n<i&&l.kind!=='gap');
      this.draw(Math.max(0,prev),Infinity);
    }
  }
  renumber(fresh){
    if(fresh)fresh.raw=writeLine(fresh);
    let count=0;
    for(const l of this.lines){
      if(l.kind==='h3'||l.kind==='h4')count=0;
      if(l.kind!=='item'||!/^\d/.test(l.mark))continue;
      l.mark=l.mark.replace(/^\d+/,++count);l.raw=writeLine(l);
    }
    this.touch();
  }
}
function caretIn(field){
  const s=getSelection();
  if(!s.rangeCount||!field.contains(s.anchorNode))return field.textContent.length;
  const r=s.getRangeAt(0),all=document.createRange();
  all.selectNodeContents(field);all.setEnd(r.startContainer,r.startOffset);
  return all.toString().length;
}
// 時刻。押すと、その発言から録音を聞く
function timeButton(time){
  const b=node('button','docTime'),[h,m,s]=time.split(':').map(Number);
  b.innerHTML='<svg class="i" aria-hidden="true"><use href="#go"/></svg>';b.append(time);
  b.dataset.at=h*3600+m*60+s;
  b.onclick=async()=>{
    const a=$('reviewAudio'),n=note;
    if(n.hearing===b&&!a.paused)return a.pause();
    n.hearing=b;n.flow=true;goTo(Number(b.dataset.at));
    try{await a.play()}catch(e){if(e.name!=='AbortError')message(t('音声を再生できません。'))}
    paintTimes();
  };
  return b;
}
function paintTimes(){
  const a=$('reviewAudio');
  for(const b of $('minutesText').querySelectorAll('.docTime')){
    const on=note?.hearing===b&&!a.paused;
    b.disabled=!note||!note.file&&!note.job.hasAudio;
    b.classList.toggle('on',on);
    b.querySelector('use').setAttribute('href',on?'#pauseIcon':'#go');
    b.setAttribute('aria-label',on?t('一時停止'):timestamp(Number(b.dataset.at))+t(' から再生'));
  }
}
// 文書を消す。すぐには消さず、しばらくは元に戻せる。画面を離れたら、その時点で消す
const splitKeys=['split',...PARTS];
async function dropDocument(id){
  const n=note,whole=PARTS.includes(id);
  if(!whole&&!await confirmAction(t('文書を削除しますか？'),$(id+'Tab').dataset.name,t('文字起こしは残ります。'),t('削除')))return;
  if(whole&&!await confirmAction(t('仕分けを削除しますか？'),bareName(n.job.name),t('「業務」「プライベート」「未分類」をまとめて削除。文字起こしは残る'),t('削除')))return;
  if(n!==note||!await saveDocument(n))return;
  await commitDrop();
  if(n!==note)return;
  const kind=whole?'split':id,name=whole?t('仕分け'):$(id+'Tab').dataset.name;
  const keys=Array.from($('documentTabs').querySelectorAll('[id$=Tab]')).map(b=>b.id.slice(0,-3)),at=keys.indexOf(id);
  clearTagUndo(n);
  n.dropped={kind,keys:whole?splitKeys:[kind],timer:setTimeout(commitDrop,ENDED)};
  const left=keys.filter(k=>!n.dropped.keys.includes(k)&&PARTS.includes(k)===whole&& !$(k+'Tab').disabled);
  n.doc=null;
  selectTab(left.length?left[Math.min(at,left.length-1)]:whole?'text':'docs');
  $('undoText').textContent=name+t('を削除 ').trimEnd();$('undoBar').hidden=false;
}
function undoDrop(){
  const n=note,d=n?.dropped;
  if(!d)return;
  clearTimeout(d.timer);n.dropped=null;$('undoBar').hidden=true;
  selectTab(d.kind);
}
// 消している途中の文書。消える前に受け取った一覧で、タブが戻らないようにする
const leavingDocs=new Set();
function hideLeaving(j){
  for(const [k,v] of Object.entries(j.outputs||{}))if(leavingDocs.has(j.id+'/'+k+'/'+v.finished))delete j.outputs[k];
}
async function commitDrop(leaving=false){
  const n=note,d=n?.dropped;
  if(!d||d.going)return d?.going;
  clearTimeout(d.timer);$('undoBar').hidden=true;
  const path=noteUrl(n)+'/'+d.kind;
  if(leaving){
    const marks=d.keys.filter(k=>n.job.outputs[k]).map(k=>n.job.id+'/'+k+'/'+n.job.outputs[k].finished);
    marks.forEach(m=>leavingDocs.add(m));hideLeaving(n.job);n.dropped=null;
    const failed=()=>{marks.forEach(m=>leavingDocs.delete(m));refresh()};
    fetch('.'+path,{method:'DELETE',keepalive:true,headers:{'X-Voice':'1'}}).then(r=>{if(!r.ok&&r.status!==404)failed()},failed);
    return;
  }
  d.going=api(path,'DELETE').then(()=>{for(const k of d.keys)delete n.job.outputs[k]},e=>{if(e.code!==404)message(problem(e))});
  await d.going;
  if(n.dropped===d)n.dropped=null;
  refresh();
  if(n===note)updateTabs();
}
const saveDocument=async n=>!n.doc||n.doc.flush();
function setupDocuments(){
  $('undoDrop').onclick=()=>{
    const last=note?.tagUndo;
    if(last)queueTag(note,last.p,last.tag,true);
    else undoDrop();
  };
  $('minutesText').addEventListener('focusout',()=>{if(note)saveDocument(note)});
  $('reviewAudio').addEventListener('play',paintTimes);
  $('reviewAudio').addEventListener('pause',paintTimes);
  window.addEventListener('pagehide',()=>commitDrop(true));
}
