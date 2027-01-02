'use strict';
let note=null;  // 開いているノート（NoteSession）。閉じれば null
const formatHints=()=>({
  summary:t('結論と要点を短く'),minutes:t('決定事項・担当・議題ごとの要点'),
  meeting:t('要望・合意・持ち帰り'),report:t('目的・結果・今後の方針'),
  actions:t('次にすること・担当・期限'),
  workday:t('業務の概要・振り返り・ToDo'),homeday:t('私用の概要・振り返り・ToDo')
});
const unknown=name=>name==='話者不明'||name==='Unknown speaker';
const dateText=t=>new Date(t*1000).toLocaleString(locale,{hourCycle:'h23',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const noteUrl=n=>'/jobs/'+n.job.id;
const transcript=n=>n.parts.map(p=>'['+p.label+']'+(p.speaker?' '+p.speaker+'：':'')+'\n'+p.text).join('\n\n');
const currentText=n=>n.page==='text'?transcript(n)+(n.unheard?'\n\n'+n.unheard:''):n.reportText||'';

function filterNotes(){
  const key=$('filter').value.normalize('NFKC').toLowerCase();
  const entries=Array.from($('list').children);
  $('total').textContent=entries.length;
  $('find').hidden=!entries.length;
  for(const el of entries)el.hidden=!el.querySelector('.name').textContent.normalize('NFKC').toLowerCase().includes(key);
  $('nothing').hidden=!entries.length||entries.some(el=>!el.hidden);
}
async function syncNote(jobs){
  if(!note)return;
  const j=jobs.find(j=>j.id===note.job.id&&j.state!=='deleting');
  if(!j?.hasText){
    if(await closeNote(true)){
      if(j)message(t('話者を分け直しています。終わると、一覧から開けます。'),true);
      else message(t('このノートは削除されました。'));
    }
    return;
  }
  const n=note;
  await syncTags(n,j);
  if(!n.open)return;
  const expired=note.job.hasAudio&&!j.hasAudio;
  const changed=note.job.state!==j.state;
  note.job=j;
  if(changed)loadMaterials(note);
  if(expired){
    attachPlayer(localAudio.forPlayback(j.id));
    if($('saveBox').open)describeAudio(j);
  }
  if(note.requested&&j.state==="done"&&j.outputs?.[note.requested]&&j.outputs[note.requested].finished!==note.last){
    const key=note.requested;note.requested=null;await switchTab(key);return;
  }
  if(note.requested&&["failed","stopped"].includes(j.state)){note.requested=null;$("saved").textContent=t('生成')+labels()[j.state]}
  updateTabs();
}
const PARTS=['business','private','unsure'],PART_NAMES=['業務','プライベート','未分類'];
const sortedPart=outputs=>PARTS.find(id=>outputs?.[id]);
async function showSplit(){
  const n=note;
  if(!n||!$('splitList').open||$('splitText').textContent)return;
  try{
    const text=await api(noteUrl(n)+'/split');
    if(note===n)$('splitText').textContent=text;
  }catch(e){if(note===n){$('splitList').open=false;message(problem(e))}}
}
function updateTabs(){
  const n=note,j=n.job,busy=['queued','running','restarting','stopping'].includes(j.state);
  const speakerCount=new Set(n.parts.map(p=>p.speaker).filter(s=>s&&!unknown(s)&&!s.includes('／'))).size;
  const voices=speakerCount?t('　／　話者 ')+speakerCount+t('人（推定）'):'';
  $('noteMeta').textContent=(j.recorded?dateText(j.recorded)+t(' 録音')+(j.guess?t('（日付は推定）'):''):dateText(j.created)+(j.imported?t(' インポート'):t(' 受付')))+voices+(j.audioLost?j.audioLost==='away'?t('　／　音声の保存先が未接続'):t('　／　音声ファイルなし'):'')+(j.audioExpires||j.expires?t('　／　削除予定　')+[j.audioExpires?t('音声 ')+dateText(j.audioExpires):'',j.expires?t('ノート ')+dateText(j.expires):''].filter(Boolean).join('　'):'');
  $('noteSource').textContent=(j.from?j.from+(j.original?'　／　':''):'')+(j.original?t('元のファイル名　')+j.original+(j.parts?t('　ほか')+(j.parts-1)+t('件を結合'):''):'');
  const sorting=busy&&j.kind==='minutes'&&j.reportKind==='split';
  if(n.sorting!==sorting){
    n.sorting=sorting;
    if(sorting){$('tagMenu').close();clearTagUndo(n)}
    for(const b of $('reader').querySelectorAll('.partTag'))b.disabled=sorting;
  }
  $('noteETA').textContent=[sorting?t('仕分け中'):'',completion(j)].filter(Boolean).join(' · ');
  $('noteETA').hidden=!$('noteETA').textContent;
  $('makeMinutes').disabled=busy;
  $('voicesOpen').hidden=n.page!=='text'||!j.hasAudio||!!j.imported;$('voicesOpen').disabled=busy;
  syncRedo();
  syncMaterialActions(n);
  if(n.sound!==undefined)syncHear();
  // 仕分けた抜粋は会話記録の下、生成した文書は作成文書の下に並べる。
  const made=j.outputs||{},split=!n.dropped?.keys.includes('split')&&made.split;
  const tagged=hasTags(n),parts=tagged&&PARTS.includes(n.page),showParts=split||parts;
  const making=busy&&j.kind==='minutes'?j.reportKind:'',gone=n.dropped?.keys||[];
  const tabs=Object.entries(made).filter(([id])=>id!=='split'&&!(showParts&&PARTS.includes(id))&&!gone.includes(id))
    .map(([id,v])=>[id,say(v.name||n.templateNames[id])]);
  // 仕分けのファイルを消した後でも、議事録から除外した発言を見られる。
  if(showParts)PARTS.forEach(id=>{if(tagged||id!=='unsure'||made[id])tabs.push([id,tagName(id)])});
  if(making&&!tabs.some(([id])=>id===making)&&!(making==='split'&&split))tabs.push([making,say(j.reportTitle)||t('文書')]);
  $('splitList').hidden=!split||!PARTS.includes(n.page)||tagged;
  $('playback').hidden=n.page!=='text'&&!parts;
  if(split&&n.split!==split.finished){n.split=split.finished;$('splitList').open=false;$('splitText').textContent=''}
  const tag=JSON.stringify(tabs);
  if(tag!==n.tabTag){
    $('documentTabs').replaceChildren(...tabs.map(([id,name])=>{
      const tab=node('span','tab'),btn=node('button','',name),drop=node('button','tabDrop');
      btn.id=id+'Tab';btn.dataset.name=name;btn.onclick=()=>switchTab(id);
      drop.innerHTML='<svg class="i" aria-hidden="true"><use href="#dots"/></svg>';
      drop.title=(PARTS.includes(id)?t('仕分け'):name)+t('を削除');drop.setAttribute('aria-label',drop.title);drop.onclick=()=>dropDocument(id);
      tab.append(btn,drop);
      return tab;
    }));
    n.tabTag=tag;
  }
  const speech=n.page==='text'||PARTS.includes(n.page),overview=n.page==='overview';
  $('textTab').setAttribute('aria-pressed',speech);
  $('overviewTab').setAttribute('aria-pressed',overview);
  $('docsTab').setAttribute('aria-pressed',!speech&&!overview);
  $('allSpeech').hidden=!speech;
  $('allSpeech').setAttribute('aria-pressed',n.page==='text');
  $('subTabs').hidden=overview||!tabs.some(([id])=>PARTS.includes(id)===speech);
  $('subTabs').classList.toggle('tagged',tagged&&speech);
  $('noDocs').hidden=n.page!=='docs'||!$('subTabs').hidden;
  if(overview)drawOverview(n);
  for(const [id,name] of tabs){
    const btn=$(id+'Tab');
    btn.parentElement.hidden=PARTS.includes(id)!==speech;
    btn.setAttribute('aria-pressed',n.page===id);
    btn.disabled=!made[id]&&!(showParts&&PARTS.includes(id));
    const count=tagged&&PARTS.includes(id)?' '+n.parts.filter(p=>partTag(p)===id).length:'';
    btn.textContent=name+count+(id===making?' '+(j.state==='queued'?t('順番待ち'):(j.percent||0)+'%'):'');
    btn.nextElementSibling.hidden=n.page!==id||busy||parts&&!split;
  }
  const out=j.outputs?.[n.page];
  const excluded=out?.excluded;
  $('excluded').hidden=!excluded||!tagged;
  if(excluded)$('excluded').textContent=t('プライベート {n}件を除外').replace('{n}',excluded);
  $('minutesActions').hidden=parts;
  if(parts){
    $('minutesState').textContent='';
    if(n.loaded!=='tags/'+n.page+'/'+n.version)drawTagged(n);
  }else if(out){
    $('minutesState').textContent=(out.stale?t('本文か仕分けの変更前に作成。再生成で反映できます。　'):'')+
      dateText(out.finished)+t(' 作成　')+out.model+t('　／　AIによる下書き')+(out.edited?t('　／　手直しあり'):'');
    // 直している間は、読み直してカーソルを飛ばさない。作り直されたときは、新しい文書に替える
    if(n.loaded!==out.mark&&!(n.doc?.key===n.page&&n.doc.held&&n.doc.mark.split('/')[0]===out.mark.split('/')[0]))showReport(n,n.page,out.mark);
  }else if(split&&PARTS.includes(n.page)){
    n.loaded=null;n.reportText='';n.doc=null;
    $('minutesState').textContent='';$('minutesText').textContent=t('発言なし');
  }
}
async function showReport(n,key,mark){
  n.loaded=mark;n.reportText='';n.doc=null;
  $('copyText').disabled=true;
  $('minutesText').textContent='';
  try{
    const text=await api(noteUrl(n)+'/'+key);
    if(note===n&&n.page===key&&n.loaded===mark){
      n.reportText=text;
      $('copyText').disabled=false;
      $('minutesText').textContent=text;
      if(!splitKeys.includes(key)){n.doc=new NoteDocument(n,key,text,mark);n.doc.draw()}  // 仕分けた発言は、文字起こしの方で直す
    }
  }catch(e){if(note===n&&n.page===key){n.loaded=null;$('minutesText').textContent=problem(e)}}
}
async function switchTab(key){
  const n=note;
  if(await n.flush()&&n===note)selectTab(key);
}
function selectTab(key){
  if(!note)return;
  $('reviewAudio').pause();
  if(key==='split')key=sortedPart(note.job.outputs)||PARTS[0];
  note.page=key;pickSections(false);paintMode();
  $('copyError').textContent='';
  $('copyText').disabled=key!=='text';
  note.loaded=null;note.hearing=null;
  note.doc=null;note.reportText='';
  $('overviewPane').hidden=key!=='overview';
  $('minutesPane').hidden=['text','overview','docs'].includes(key);
  $('listen').hidden=$('noteActs').hidden=key!=='text';
  updateTabs();
  $(key+'Tab')?.scrollIntoView({block:'nearest',inline:'center'});
  $('reader').scrollTop=0;
}
// 開いている 1 つのノートと、まだ保存していない修正。
// 返事を待つ間に、閉じられたり別のノートに替わったりする。画面を変える前に open を確かめる。
class NoteSession{
  constructor(data,job){
    Object.assign(this,data,{job,dirty:new Map(),rows:[],tones:new Map(),page:'text',selected:-1});
    this.tagQueue=[];this.saving=null;this.timer=0;this.blocked=false;this.reshaping=false;
  }
  get open(){return this===note}
  edit(i,text=this.parts[i].text){
    const part=this.parts[i];
    part.text=text;
    this.dirty.set(i,{text,speaker:part.speaker});
    clearTimeout(this.timer);
    if(this.blocked)return;
    $('saved').textContent=t('保存中…');
    this.timer=setTimeout(()=>this.flush(),650);
  }
  async send(change){
    const r=await api(noteUrl(this)+'/note','PUT',JSON.stringify({version:this.version,...change}));
    this.version=r.version;
    return r;
  }
  // 残っている修正を保存する。戻り値は、全部保存できたか。
  async flush(){
    clearTimeout(this.timer);
    if(!await saveDocument(this))return false;
    while(this.open&&!this.blocked){
      if(this.saving){await this.saving;continue}
      if(!this.dirty.size&&!this.tagQueue.length)return true;
      // 本文の次に印を送り、返った版で次の変更を保存する。
      const send=this.dirty.size?this.store(new Map(this.dirty)):storeTag(this,this.tagQueue.shift());
      this.saving=send.catch(e=>{
        this.tagQueue.length=0;
        if(!this.open)return;
        if(e.code===409){
          this.blocked=true;
          $('saved').className='error';
          $('saved').textContent=t('別の画面で更新されました。変更をダウンロードして開き直してください。');
        }else message(problem(e));
      }).finally(()=>{this.saving=null});
      await this.saving;
    }
    this.tagQueue.length=0;
    return false;
  }
  async store(pending){
    try{
      const rows=[...pending];
      const r=await this.send({changes:Object.fromEntries(rows.map(([i,v])=>[i,v.text])),
        speakers:Object.fromEntries(rows.filter(([,v])=>v.speaker).map(([i,v])=>[i,v.speaker]))});
      for(const [i,v] of rows)if(this.dirty.get(i)===v)this.dirty.delete(i);
      if(!this.open)return;
      updateMaterialChanges(this,r);
      $('saved').textContent=this.dirty.size?t('保存中…'):t('保存済み');
      $('saved').className='';
      $('retry').hidden=true;
    }catch(e){
      if(!this.open)return;
      this.blocked=true;
      $('saved').className='error';
      $('saved').textContent=e.code===409?t('別の画面で更新されました。変更をダウンロードして開き直してください。'):t('未保存です。再試行またはダウンロードしてください。');
      $('retry').hidden=e.code===409;
    }
  }
  retry(){this.blocked=false;return this.flush()}
}
async function openNote(job){
  hideLeaving(job);
  const data=await api('/jobs/'+job.id+'/note');
  if(note)return;
  note=new NoteSession(data,job);
  openNoteMaterials(note);
  hearWish='clear';
  showName();
  $('noteEnd').textContent=(job.quality&&!job.quality.model?t('AIによる校正をしていない文字起こしです。'):job.quality?.missed?job.quality.missed+t('区間は校正できず、認識結果をそのまま載せています。'):t('AIによる文字起こしです。'))+t('人名・数字・決定事項は音声でご確認ください。');
  if(/話者分離に失敗|Speaker separation failed/.test(data.footer||''))$('noteEnd').textContent=t('話者分離に失敗しました。話者を手動で設定できます。');
  const times=data.footer?.match(/^(?:※ 未認識区間　|\* Unrecognized segments )(.+)$/m)?.[1];
  if(times){
    note.unheard=t('未認識区間　')+times;
    $('noteEnd').append(document.createElement('br'),note.unheard);
  }
  $('saved').textContent=t('自動保存');
  $('saved').className='';
  $('retry').hidden=true;
  $('audioNote').textContent='';
  $('relink').hidden=true;
  $('relink').disabled=false;
  $('relink').textContent=t('手元の音声を選ぶ');
  $('speed').value='1';
  drawSections();
  attachPlayer(job.hasAudio?null:localAudio.forPlayback(job.id));
  selectTab('text');
  $('reader').showModal();
  enterSearch();
  $('reader').scrollTop=0;
}
// ノートの名前。押すとその場で直せる。Enter か外を押すと保存、Esc で取り消し。拡張子は変えないので出さない。
const bareName=name=>name.replace(/\.[^.]+$/,'');
function showName(){
  $('noteName').hidden=true;$('renameNote').hidden=false;
  $('renameNote').firstElementChild.textContent=bareName(note.job.name);
}
function drawSections(){
  note.rows=[];
  $('sections').replaceChildren(...note.parts.map(makeSection));
  paintFullTags(note);
  drawMaterialChanges(note);
  countDoubts();
}
function reviewReason(reason){
  if(reason==='cough')return t('咳や咳払い、くしゃみを言葉として拾った可能性があります。');
  if(reason==='disagreement')return t('複数の認識結果で、同じ言葉を確認できませんでした。');
  if(reason==='short_reply')return t('物音や咳払いを短い返事として拾った可能性があります。');
  return t('録音から、この言葉をはっきり確認できませんでした。');
}
// 抜けの候補だけが追加できる。誤認識の印を消しても本文はそのまま。
function doubtsOf(i,field){
  const n=note;  // 返事を待つ間に、ノートが閉じたり替わったりする
  return (n.doubts||[]).filter(d=>d.index===i).map(d=>{
    const box=node('div','doubt');box.dataset.id=d.id;
    const line=node('p','',d.review?reviewReason(d.review):d.text),acts=node('div','doubtActs');
    const hear=button(t('聞く'),'go','hear',async()=>{
      const a=$('reviewAudio');
      if(!a.paused)return a.pause();
      n.flow=true;goTo(Math.max(d.review?0:n.parts[i].start,d.time-3));
      try{await a.play()}catch(e){if(e.name!=='AbortError')$('audioNote').textContent=t('音声を再生できません。')}
    });
    const done=async()=>{
      await api(noteUrl(n)+'/doubts','POST',JSON.stringify({id:d.id}));
      gone();
    };
    const gone=()=>{n.doubts=n.doubts.filter(x=>x!==d);box.remove();if(n===note)countDoubts()};
    if(d.review){
      box.classList.add('misrecognition');
      acts.append(hear,button(t('確認済みにする'),'','',done));
      box.append(node('b','',t('誤認識の可能性')+'　'+timestamp(d.time)+' – '+timestamp(d.end)),line,acts);
      return box;
    }
    acts.append(hear,button(t('本文に追加'),'','',async()=>{
      const undo=n.rows[i]?.undo;
      field.readOnly=true;if(undo)undo.disabled=true;  // 返事を待つ間の入力で、追加した文を消さない
      try{
        if(!await n.flush())return;
        const r=await api(noteUrl(n)+'/doubts','POST',JSON.stringify({id:d.id,use:true,version:n.version}));
        n.version=r.version;showNew(n,r.index,r.text);updateMaterialChanges(n,r);gone();
      }finally{field.readOnly=false;if(undo)undo.disabled=false}
    }),button(t('無視'),'','',done));
    box.append(node('b','',t('抜けの可能性')),line,acts);
    return box;
  });
}
// 抜けていそうな文を、時刻と一緒に並べる。押すと、その場所へ移る。多いときは、始めの 3 つだけ。
function countDoubts(){
  drawOmitted();
  const rows=(note.doubts||[]).filter(d=>!d.heard).sort((a,b)=>a.time-b.time),shown=note.allDoubts||rows.length<=4?rows:rows.slice(0,3);
  $('doubtList').hidden=!rows.length;
  const flagged=rows.filter(d=>d.review).length,missing=rows.length-flagged;
  $('doubtTitle').textContent=[
    missing?t('抜けの可能性 ')+missing+t('か所'):'',
    flagged?t('誤認識の可能性')+' '+flagged+t('か所'):'',
  ].filter(Boolean).join('　');
  $('doubtRows').replaceChildren(...shown.map(d=>{
    const row=node('button','');
    row.innerHTML='<svg class="i" aria-hidden="true"><use href="#chev"/></svg>';
    const label=d.review?t('誤認識の可能性')+' · '+reviewReason(d.review):d.text;
    row.prepend(node('time','',timestamp(d.time)),node('span','',label));
    row.onclick=()=>showDoubt(d);
    return row;
  }));
  $('doubtMore').hidden=shown.length===rows.length;
  $('doubtMore').textContent=t('残り')+(rows.length-shown.length)+t('か所を表示');
}
// 認識の結果が割れて、本文に入れなかった音。言葉らしいものから並べ、その場で聞いて足せるようにする。
function drawOmitted(){
  const n=note,rows=(n.doubts||[]).filter(d=>d.heard).sort((a,b)=>(b.heard>1)-(a.heard>1)||a.time-b.time);
  const shown=n.allOmitted||rows.length<=6?rows:rows.slice(0,5);
  $('omitted').hidden=!rows.length;
  $('omittedTitle').textContent=t('本文に入れなかった音　')+rows.length+t('か所');
  $('omittedRows').replaceChildren(...shown.map(d=>{
    const row=node('div',''),gone=()=>{n.doubts=n.doubts.filter(x=>x!==d);if(n===note)drawOmitted()};
    const hear=button(timestamp(d.time),'go','hear',()=>playClip(d));
    hear.setAttribute('aria-label',timestamp(d.time)+t(' から再生'));
    row.dataset.id=d.id;
    row.append(hear,node('span','',d.text),button(t('本文に追加'),'','',()=>addOmitted(d)),button(t('無視'),'','',async()=>{
      await api(noteUrl(n)+'/doubts','POST',JSON.stringify({id:d.id}));
      gone();
    }));
    return row;
  }));
  $('omittedMore').hidden=shown.length===rows.length;
  $('omittedMore').textContent=t('残り')+(rows.length-shown.length)+t('か所を表示');
}
// その音の終わりで止める。もう一度押すと止まる。
async function playClip(d){
  const a=$('reviewAudio'),n=note;
  if(n.clip===d&&!a.paused)return a.pause();
  a.pause();n.flow=false;selectRow(-1);n.clip=d;goTo(d.time);
  try{await a.play()}catch(e){if(e.name!=='AbortError')$('audioNote').textContent=t('音声を再生できません。')}
}
async function addOmitted(d){
  const n=note;
  if(n.reshaping)return;
  await change(n,async()=>{
    const r=await api(noteUrl(n)+'/doubts','POST',JSON.stringify({id:d.id,use:true,version:n.version}));
    n.version=r.version;
    return r;
  },r=>{
    const row=n.rows[r.index];
    row.section.scrollIntoView({block:'center'});
    row.field.focus({preventScroll:true});
  });
}
let aimed=null;  // 一覧から移った先の「聞く」。スペースキーで、そのまま聞ける
function showDoubt(d){
  const box=$('sections').querySelector('.doubt[data-id="'+d.id+'"]');
  if(!box)return;
  box.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
  aimed=box.querySelector('.hear');aimed.focus({preventScroll:true});
}
// 改行した所で区間を分け、後ろを別の話者にする。ふたりなら、もうひとりのほうになる。
function otherSpeaker(i){
  const now=note.parts[i].speaker,known=p=>!vague(p.speaker)&&p.speaker!==now;
  const near=note.parts.slice(0,i).findLast(known)||note.parts.slice(i+1).find(known);
  if(near)return near.speaker;
  const used=new Set(note.parts.map(p=>p.speaker)),word=note.job.language==='en'?'Speaker ':'話者';
  let k=1;while(used.has(word+k))k++;
  return word+k;
}
function reshape(edit,focus,caret){
  const n=note;
  if(n.reshaping)return;
  return change(n,()=>n.send({changes:{},...edit}),()=>{
    const field=n.rows[focus].field;
    field.focus({preventScroll:true});field.setSelectionRange(caret,caret);
    n.rows[focus].section.scrollIntoView({block:'nearest'});
  });
}
// 区間の数が変わる操作。send の返事の区間で描き直し、then で移る。
async function change(n,send,then){
  // 区間番号が変わる間も、スマホのキーボードを閉じない。
  const rows=n.rows,buttons=$('sections').querySelectorAll('.edit button:enabled:not(.hear)');
  n.reshaping=true;
  try{
    for(const row of rows)row.field.readOnly=true;
    for(const b of buttons)b.disabled=true;
    if(!await n.flush()||n!==note)return;
    const r=await send();
    if(!n.open)return;
    clearTagUndo(n);
    n.parts=r.parts;n.doubts=r.doubts;n.material_changes=r.material_changes;n.lastJoin=null;
    const top=$('reader').scrollTop,ready=$('dockTotal').textContent&&!$('dock').hidden;
    const going=n.selected>=0&&!n.flow;
    n.selected=-1;drawSections();
    if(going)selectRow(n.parts.findLastIndex(p=>p.start<=$('reviewAudio').currentTime+.05));  // 区間だけの再生は、分けた後の区間の終わりで止める
    for(const next of n.rows)next.play.disabled=!ready;
    $('reader').scrollTop=top;
    then(r);
    paintVoices();paintDock();paintPlayer();
    $('saved').textContent=t('保存済み');$('saved').className='';
  }catch(e){
    if(n===note){$('saved').className='error';$('saved').textContent=e.code===409?t('別の画面で更新されました。変更をダウンロードして開き直してください。'):problem(e)}
  }finally{
    n.reshaping=false;
    for(const row of rows)row.field.readOnly=false;
    for(const b of buttons)b.disabled=false;
  }
}
// i 番目を、ひとつ上につなげる。話者は上に合わせる。
async function joinUp(i){
  if(note.reshaping)return;
  const n=note,a=n.parts[i-1],b=n.parts[i];
  if(a.text.length+b.text.length>=20000)return message(t('長すぎるため結合できません。'));
  const last={index:i-1,at:Array.from(a.text).length,speaker:b.speaker};
  await reshape({join:i},i-1,a.text.length);
  if(n===note)n.lastJoin=last;
}
function editBreaks(field,i){
  let plain=false;
  field.addEventListener('keydown',e=>{
    plain=e.shiftKey;
    if(e.key!=='Backspace'||e.isComposing||field.selectionStart||field.selectionEnd||!i)return;
    e.preventDefault();
    joinUp(i);
  });
  // キーではなく入力の種類で見るので、変換の確定では分かれず、スマホの改行でも分かれる。
  field.addEventListener('beforeinput',e=>{
    if(plain||e.isComposing||!['insertLineBreak','insertParagraph'].includes(e.inputType))return;
    e.preventDefault();
    if(canSplit(field))splitHere(field,i);
  });
}
// カーソルの前と後ろの、両方に文があるか。
function canSplit(field){
  const at=field.selectionStart;
  return !!(field.value.slice(0,at).trim()&&field.value.slice(at).trim());
}
function splitHere(field,i){
  const at=Array.from(field.value.slice(0,field.selectionStart)).length,last=note.lastJoin;
  // 結合した所でそのまま分けると、元の話者に戻る。
  return reshape({split:{index:i,at,speaker:last?.index===i&&last.at===at?last.speaker||t('話者不明'):otherSpeaker(i)}},i+1,0);
}
function markChanged(i,value){
  note.edit(i,value);
  note.rows[i].undo.hidden=value===note.parts[i].original;
}
// サーバーが本文に入れた文を、画面に映す。保存は済んでいる。
function showNew(n,i,text){
  n.parts[i].text=text;
  const row=n.rows[i];
  if(!row)return;
  row.field.value=row.field.parentElement.dataset.value=text;
  row.undo.hidden=text===n.parts[i].original;
}
async function closeNote(automatic=false){
  const n=note;
  if(!n||n.reshaping)return false;
  $('reviewAudio').pause();
  const saved=await n.flush();
  if(n!==note||n.reshaping)return false;
  if(!saved||n.dirty.size){
    if(automatic){
      if(n.page!=='text'&&!n.doc?.dirty)selectTab('text');
      return false;
    }
    if(!confirm(t('未保存の修正を破棄して閉じますか？')))return false;
  }
  commitDrop(true);
  for(const id of ['tagMenu','saveBox','speakerBox','glossary','formatBox','voicesBox','materialsBox','redoBox','reader'])$(id).close();
  return true;
}
function timestamp(t){
  const s=Math.floor(t||0),m=Math.floor(s/60);
  return (m>=60?Math.floor(m/60)+':'+String(m%60).padStart(2,'0'):m)+':'+String(s%60).padStart(2,'0');
}
// 色は、話した順に割り当てる。だれか決められない所（不明、声の重なり）は灰色にする。
const vague=name=>!name||unknown(name)||name.includes('／');
function tone(name){
  if(vague(name))return 'check';
  const tones=note.tones;
  if(!tones.has(name)){
    // 使わなくなった名前の色は空ける。
    const names=new Set(note.parts.map(p=>p.speaker));
    for(const old of tones.keys())if(!names.has(old))tones.delete(old);
    const used=new Set(tones.values());
    const free=[0,1,2,3,4,5,6,7].find(i=>!used.has(i));
    tones.set(name,free??tones.size%8);
  }
  return String(tones.get(name));
}
function paintSpeaker(row){
  const name=row.part.speaker||t('話者を設定');
  row.speaker.firstChild.textContent=name;
  row.speaker.dataset.tone=tone(row.part.speaker);
}
function changeSpeaker(i){
  const n=note,part=n.parts[i],name=part.speaker;
  const choices=[...new Set(n.parts.map(p=>p.speaker).filter(s=>s&&!s.includes('／')&&!unknown(s)))];
  const input=$('speakerName'),all=$('allSpeakers');
  input.value=name||'';
  $('speakerChoices').replaceChildren(...choices.map(s=>button(s,'','',()=>{input.value=s;all.checked=false;input.oninput()})));
  $('speakerTitle').textContent=timestamp(part.start)+t('　話者の変更');
  all.checked=false;
  $('allLabel').hidden=!name||unknown(name)||name.includes('／')||n.parts.filter(p=>p.speaker===name).length<2;
  input.oninput=()=>{$('speakerApply').disabled=!input.value.trim()||/[：:]/.test(input.value)};
  input.oninput();
  $('speakerCancel').onclick=()=>$('speakerBox').close();
  $('speakerApply').onclick=()=>{
    if(note!==n)return;
    const next=input.value.trim();
    if(all.checked&&!vague(next)&&!n.tones.has(next)&&n.tones.has(name))n.tones.set(next,n.tones.get(name));
    n.parts.forEach((p,index)=>{
      if(index!==i&&(!all.checked||p.speaker!==name))return;
      p.speaker=next;
      paintSpeaker(n.rows[index]);
      markChanged(index,p.text);
    });
    $('speakerBox').close();
    paintVoices();paintDock();n.flush();
  };
  $('speakerBox').showModal();input.select();
}
// Cues use Unicode code points, not UTF-16 indices. Do not alter the editable text.
function playbackRanges(part,text,end){
  const chars=Array.from(text),ranges=[];
  const timed=part.text===part.original&&part.cues?.length;
  let offset=0;
  if(timed){
    for(const [pos,start,stop] of part.cues){
      const unit=chars.slice(offset,pos).join('');
      const prev=ranges.at(-1);
      if(prev&&(/^[、。！？…,.!?「」\s]+$/u.test(unit)||prev.stop-prev.start<.14&&start-prev.stop<.1)){
        prev.to=pos;
        if(start-prev.stop<.1)prev.stop=/^[、。！？…,.!?「」\s]+$/u.test(unit)?Math.min(stop,start+.35):stop;
      }else if(unit.trim())ranges.push({from:offset,to:pos,start,stop});
      offset=pos;
    }
  }else if(end>part.start){
    // Legacy notes and edited text have no reliable word offsets.
    const step=(end-part.start)/chars.length;
    for(let i=0;i<chars.length;i++){
      if(i-offset<3&&!/[、。！？\n]/u.test(chars[i])&&i+1<chars.length)continue;
      ranges.push({from:offset,to:i+1,start:part.start+offset*step,stop:part.start+(i+1)*step});
      offset=i+1;
    }
  }
  return {text,chars,ranges,estimated:!timed};
}
function clearPosition(row){
  row.mirror?.remove();
  row.mirror=null;
  row.position=null;
  row.hint.hidden=true;
}
function showPosition(row,time){
  const {field,part}=row;
  if(document.activeElement===field||!field.value){
    if(row.mirror)clearPosition(row);
    return;
  }
  if(row.words?.text!==field.value){
    clearPosition(row);
    row.words=playbackRanges(part,field.value,row.end);
  }
  const {chars,ranges,estimated}=row.words;
  const range=ranges.find(r=>r.start<=time&&time<r.stop);
  if(!range){if(row.mirror)clearPosition(row);return}
  if(row.position===range)return;
  if(!row.mirror){
    row.mirror=node('div','followText');
    row.mirror.setAttribute('aria-hidden','true');
    field.before(row.mirror);
  }
  row.hint.hidden=!estimated;
  row.position=range;
  row.mirror.replaceChildren(chars.slice(0,range.from).join(''),
    node('mark','',chars.slice(range.from,range.to).join('')),chars.slice(range.to).join(''));
}
function makeSection(part,i){
  const section=node('section','section'),controls=node('div','transport');
  const play=button('','go','',()=>playPart(i));
  const stamp=node('time','');
  const edit=node('div','edit'),grow=node('div','grow'),field=node('textarea','');
  field.rows=1;field.maxLength=20000;field.spellcheck=false;
  field.setAttribute('aria-label',timestamp(part.start)+t(' の本文'));
  field.value=grow.dataset.value=part.text;
  field.oninput=()=>{grow.dataset.value=field.value;markChanged(i,field.value)};
  const undo=button(t('元に戻す'),'undo','revert',()=>{
    field.value=part.original;field.oninput();field.focus();
  });
  undo.hidden=part.text===part.original;
  const speaker=button('','','speaker',()=>changeSpeaker(i));
  speaker.innerHTML='<b></b><svg class="i" aria-hidden="true"><use href="#pencil"/></svg>';
  speaker.title=t('話者を変更');
  const hint=node('small','positionHint',t('再生位置は目安'));
  hint.hidden=true;
  const row={section,play,stamp,undo,part,field,speaker,hint};
  editBreaks(field,i);
  field.onfocus=()=>clearPosition(row);
  field.onblur=()=>{if(note?.rows[note.selected]===row)track()};
  paintSpeaker(row);
  note.rows.push(row);
  play.disabled=true;
  play.setAttribute('aria-label',timestamp(part.start)+t(' から再生'));
  updateTime(row);
  // 本文を選んでいる間だけ出す。押しても、本文の選択は外さない。
  const joins=node('div','joins'),split=node('button','split',t('ここで分割'));
  // 文の途中にカーソルがあるときだけ押せる。
  const ready=()=>{split.disabled=!canSplit(field)};
  split.onclick=()=>splitHere(field,i);
  for(const kind of ['focus','keyup','pointerup','input','select','selectionchange'])field.addEventListener(kind,()=>setTimeout(ready));
  joins.append(split);
  if(i)joins.append(button(t('上と結合'),'','',()=>joinUp(i)));
  if(i<note.parts.length-1)joins.append(button(t('下と結合'),'','',()=>joinUp(i+1)));
  joins.append(button(t('再文字起こし'),'','again',()=>{document.activeElement.blur();pickSections(true,i)}));
  joins.onclick=e=>e.stopPropagation();  // 選ぶ画面に替わった後で、区間を押したことにしない
  joins.onpointerdown=e=>e.preventDefault();
  grow.append(field);edit.append(speaker,hint,joins,grow,undo,...doubtsOf(i,field));
  const hear=hearSwitch();
  controls.append(play,stamp,hear);
  paintHear(hear,note.sound,note.unclear?'none':note.job.clear);
  section.append(controls,edit);
  return section;
}
function updateTime(row){
  const {part,stamp}=row;
  const end=part.end||$('reviewAudio').duration;
  row.end=end>part.start?end:part.start+1;
  stamp.textContent=timestamp(part.start)+(end?' – '+timestamp(end):'');
}
function releasePlayer(){
  const audio=$('reviewAudio');
  audio.onerror=audio.onloadedmetadata=audio.onpause=audio.onplay=audio.onended=audio.ontimeupdate=null;
  audio.pause();
  if(audio.src.startsWith('blob:'))URL.revokeObjectURL(audio.src);
  audio.removeAttribute('src');audio.load();
  $('original').value='';
}
// crypto.subtle は、証明書のないページでは使えない。そのときは同じ計算を自分でする。
async function sha256(data){
  if(crypto.subtle)return crypto.subtle.digest('SHA-256',data);
  const {k,h:first}=sha256.table||(sha256.table=(()=>{
    const k=[],h=[],part=x=>(x-Math.floor(x))*4294967296|0;
    for(let n=2;k.length<64;n++){
      let prime=true;
      for(let d=2;d*d<=n;d++)if(n%d===0){prime=false;break}
      if(prime){if(h.length<8)h.push(part(Math.sqrt(n)));k.push(part(Math.cbrt(n)))}
    }
    return {k:Int32Array.from(k),h};
  })());
  const bytes=ArrayBuffer.isView(data)?data:new Uint8Array(data),size=bytes.length,whole=size-size%64;
  const last=new Uint8Array(size%64<56?64:128),w=new Int32Array(64),h=Int32Array.from(first);
  last.set(bytes.subarray(whole));last[size%64]=128;
  const end=new DataView(last.buffer);
  end.setUint32(last.length-8,Math.floor(size/536870912));end.setUint32(last.length-4,size*8>>>0);
  const run=(source,to)=>{
    for(let at=0;at<to;at+=64){
      for(let i=0;i<16;i++){const p=at+4*i;w[i]=source[p]<<24|source[p+1]<<16|source[p+2]<<8|source[p+3]}
      for(let i=16;i<64;i++){
        const x=w[i-15],y=w[i-2];
        w[i]=w[i-16]+((x>>>7|x<<25)^(x>>>18|x<<14)^x>>>3)+w[i-7]+((y>>>17|y<<15)^(y>>>19|y<<13)^y>>>10)|0;
      }
      let [a,b,c,d,e,f,g,z]=h;
      for(let i=0;i<64;i++){
        const t1=z+((e>>>6|e<<26)^(e>>>11|e<<21)^(e>>>25|e<<7))+(e&f^~e&g)+k[i]+w[i]|0;
        const t2=((a>>>2|a<<30)^(a>>>13|a<<19)^(a>>>22|a<<10))+(a&b^a&c^b&c)|0;
        z=g;g=f;f=e;e=d+t1|0;d=c;c=b;b=a;a=t1+t2|0;
      }
      h[0]+=a;h[1]+=b;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=z;
    }
  };
  run(bytes,whole);run(last,last.length);
  const out=new DataView(new ArrayBuffer(32));
  h.forEach((v,i)=>out.setInt32(4*i,v));
  return out.buffer;
}
// sha256-4m-v1 = SHA-256 of the concatenated binary SHA-256 block digests.
async function audioFingerprint(file,n=null){
  const block=4*1024*1024, digests=new Uint8Array(32*Math.ceil(file.size/block));
  for(let pos=0;pos<file.size;pos+=block){
    if(n&&note!==n)return;
    if(n)$('audioNote').textContent=t('ファイルを照合中　')+Math.floor(pos/file.size*100)+'%';
    const data=await file.slice(pos,pos+block).arrayBuffer();
    const hash=await sha256(data);
    digests.set(new Uint8Array(hash),32*(pos/block));
  }
  const final=new Uint8Array(await sha256(digests));
  return 'sha256-4m-v1:'+Array.from(final,b=>b.toString(16).padStart(2,'0')).join('');
}
// The bounded JSON slice goes to /jobs/import, then the audio to /jobs/<id>/sound.
// VNOTE01 + LF, little-endian uint32 JSON length, JSON, verified original audio or extracted MP3.
const bundleTag='VNOTE01\n',noteLimit=16000000,audioLimit=20000000000;
function bundleFingerprint(job){
  return job.extractedFingerprint||(!isVideo(job.name)?job.audioFingerprint:null);
}
function bundledType(data){
  if(data.extractedFingerprint)return 'audio/mpeg';
  const ext=data.name.split('.').pop().toLowerCase();
  return ({mp3:'audio/mpeg',m4a:'audio/mp4',wav:'audio/wav',ogg:'audio/ogg',opus:'audio/ogg',
    flac:'audio/flac',aac:'audio/aac',wma:'audio/x-ms-wma',aif:'audio/aiff',aiff:'audio/aiff',
    caf:'audio/x-caf',amr:'audio/amr'})[ext]||'application/octet-stream';
}
function canBundle(job){
  return !!(bundleFingerprint(job)&&(localAudio.forSaving(job)||job.hasAudio));
}
const amount=bytes=>bytes>=1e9?(bytes/1e9).toFixed(2)+' GB':bytes>=1e6?(bytes/1e6).toFixed(1)+' MB':Math.ceil(bytes/1000)+' KB';
// 聞くための音だけを、1 つのファイルで渡す。作っている途中なら、進み具合を出して待ってもらう。
function describeClear(n){
  const clear=n.unclear?'none':n.job.clear,ready=clear==='ready';
  $('saveClear').hidden=!n.job.hasAudio||clear==='none';
  $('saveClear').disabled=!ready||!!n.savingClear;
  $('clearChoice').textContent=ready?t('雑音を抑え、声を大きくした音声のみ')+' ・ '+amount(n.job.clearBytes):t('準備中')+' '+(clear||0)+'%';
}
function describeAudio(job){
  const video=isVideo(job.name);
  const ready=canBundle(job);
  const wav=/\.wav$/i.test(job.name);
  const bytes=localAudio.forSaving(job)?.size||job.playbackBytes||(!job.extractedFingerprint?job.size:0);
  const size=amount(bytes);
  const format=video?t('MP3（映像なし）'):wav?(job.extractedFingerprint?'MP3':t('元のWAV')):t('音声');
  $('audioChoice').textContent=ready?t('ノートと')+format+t('を1ファイルに保存')+(bytes?' ・ '+size:''):
    (video?t('音声付きノート・元動画を選ぶ'):t('音声付きノート・元音声を選ぶ'));
  $('exportAudio').classList.toggle('needsAudio',!ready);
  $('audioSaveIcon').setAttribute('href',ready?'#exportIcon':'#folder');
  $('saveHint').textContent=ready?(wav&&job.extractedFingerprint?t('再生用に圧縮済み。元のWAVは含みません。'):t('インポートすると音声を聞きながら編集できます。')):
    wav&&job.extractedFingerprint?t('元のWAVで再生できます。MP3付きの再保存には、保存済みの音声付きノートが必要です。'):
    video?t('元動画があれば、この端末で照合して再生できます。'):t('手元のファイルを照合して、このノートにつなぎ直します。');
}
async function readArchive(file){
  const header=await file.slice(0,12).arrayBuffer();
  if(new TextDecoder().decode(header.slice(0,8))!==bundleTag){
    if(file.size>noteLimit)throw Error();
    return {json:file};
  }
  const size=new DataView(header).getUint32(8,true),offset=12+size;
  if(!size||size>noteLimit||file.size<=offset||file.size-offset>audioLimit)throw Error();
  const json=file.slice(12,offset,'application/json');
  const data=JSON.parse(await json.text()),fingerprint=bundleFingerprint(data);
  if(!fingerprint||(!data.extractedFingerprint&&file.size-offset!==data.size))throw Error();
  const audio=file.slice(offset,file.size,bundledType(data));
  if(await audioFingerprint(audio)!==fingerprint)throw Error();
  return {json,audio,fingerprint};
}
function withAudio(json,audio){
  const size=new DataView(new ArrayBuffer(4));
  size.setUint32(0,json.size,true);
  return new Blob([bundleTag,size.buffer,json,audio],{type:'application/octet-stream'});
}
async function relinkAudio(file){
  const n=note;
  if(!file||!n||n.checking)return;
  const job=n.job,status=$('audioNote');
  $('original').value='';
  if(bundleFingerprint(job)&&/\.(herescribe|voicenote)$/i.test(file.name)){
    n.checking=true;
    $('relink').disabled=true;
    status.textContent=t('音声を確認中…');
    try{
      const archive=await readArchive(file);
      if(archive.fingerprint!==bundleFingerprint(job))throw Error();
      if(note!==n)return;
      localAudio.keepExtracted(job.id,archive.audio);
      status.textContent='';
      attachPlayer(archive.audio);
    }catch{
      if(note===n)status.textContent=t('このノートと一致する音声付きノートを選んでください。');
    }finally{
      n.checking=false;
      if(note===n)$('relink').disabled=false;
    }
    return;
  }
  if(!file.size||(job.size&&file.size!==job.size)){
    status.textContent=t('容量が異なります。元のファイルを選んでください。');
    return;
  }
  if(job.audioFingerprint){
    n.checking=true;
    $('relink').disabled=true;
    try{
      const actual=await audioFingerprint(file,n);
      if(note!==n)return;
      if(actual!==job.audioFingerprint){
        status.textContent=t('元のファイルと一致しません。別のファイルを選んでください。');
        return;
      }
    }catch{
      if(note===n)status.textContent=t('照合できません。ファイルを確認してください。');
      return;
    }finally{
      n.checking=false;
      if(note===n)$('relink').disabled=false;
    }
  }else if(!confirm(t('このノートには音声の照合情報がありません。元の録音ですか？\n\nノート　')+job.name+t('\n選択　　')+file.name)){
    return;
  }
  status.textContent='';
  localAudio.keepOriginal(job.id,file);
  attachPlayer(file);
}
function attachPlayer(file){
  const a=$('reviewAudio'),n=note;
  if(n.selected>=0)selectRow(-1);
  releasePlayer();
  n.flow=false;$('dock').hidden=true;
  for(const row of n.rows){row.play.disabled=true;if(row.tagTime)row.tagTime.disabled=true}
  for(const b of $('materialRows').querySelectorAll('.hear'))b.disabled=!file&&!n.job.hasAudio;
  $('relink').textContent=isVideo(n.job.name)?t('音声付きノート・元動画を選ぶ'):t('音声付きノート・元音声を選ぶ');
  if(!file&&!n.job.hasAudio){
    $('reader').classList.add('noHear');
    $('audioNote').textContent=(n.job.imported?'':t('音声の保管期間が終了しました。'))+
      (isVideo(n.job.name)?t('音声付きノートか元動画を選ぶと、この端末で再生できます。'):n.job.audioFingerprint?t('音声付きノートか元音声を選ぶと、この端末で再生できます。'):t('元の音声を選ぶと、この端末で再生できます。'));
    $('relink').hidden=false;
    return;
  }
  n.selected=-1;
  a.onerror=()=>{
    if(note===n&&n.sound==='clear'){n.unclear=true;syncHear();return}  // 強調した音が開けなければ、原音に戻す
    if(note===n)selectRow(-1);
    $('dock').hidden=true;
    $('audioNote').textContent=t('音声を再生できません。元ファイルを選び直してください。');
    $('relink').hidden=false;
    for(const row of n.rows){row.play.disabled=true;if(row.tagTime)row.tagTime.disabled=true}
  };
  a.onloadedmetadata=()=>{
    const unverified=file&&!n.job.audioFingerprint;
    $('audioNote').textContent=unverified?t('照合情報なし　')+file.name:'';
    $('relink').hidden=!unverified;
    if(unverified)$('relink').textContent=t('音声を選び直す');
    a.playbackRate=Number($('speed').value);
    $('dock').hidden=!Number.isFinite(a.duration);
    $('dockSeek').max=a.duration;$('dockTotal').textContent=timestamp(a.duration);paintDock();paintVoices();
    for(const row of n.rows){
      updateTime(row);
      row.play.disabled=false;
      if(row.tagTime)row.tagTime.disabled=false;
    }
    if(n.material_changes?.some(m=>!n.parts[m.index].end))drawMaterialChanges(n);
  };
  a.onpause=a.onplay=()=>{paintPlayer();paintDock()};
  a.onended=()=>{n.flow=false;selectRow(-1);paintDock()};
  a.ontimeupdate=track;
  n.file=!!file;n.sound='';
  if(file)a.src=URL.createObjectURL(file);
  syncHear();
}
// 聞く音。「声を強調」は、開いたときに裏で作る。できるまでは原音で聞ける。
// 切り替えは、再生の帯と、聞いている区間（PC では、マウスを重ねた区間も）に出す。どこで選んでも、ノート全体に効く。
// ノートを開くたびに「声を強調」から始める。原音は、開いているノートだけ。
let hearWish='clear',saveTurn=0;  // saveTurn は、保存の小窓を開いた回数
function hearSwitch(){
  const box=node('span','hearPick');box.setAttribute('role','group');box.setAttribute('aria-label',t('聞く音'));
  for(const [wish,name] of [['clear',t('声を強調')],['raw',t('原音')]]){
    const b=node('button','',name);b.type='button';b.dataset.hear=wish;
    b.onclick=e=>{
      e.stopPropagation();hearWish=wish;
      syncHear();
    };
    box.append(b);
  }
  return box;
}
// 押された形は、いま鳴る方の音。
function paintHear(box,sound,clear){
  const [strong,raw]=box.children,making=typeof clear==='number';
  strong.disabled=clear!=='ready';
  box.setAttribute('aria-label',t('聞く音'));raw.textContent=t('原音');  // 途中で言語を変えたときのため
  const dock=box.parentElement?.id==='hear',name=t('声を強調');
  strong.textContent=dock?name+(making?' '+clear+'%':''):name.split(' ')[0];  // 区間のそばは狭いので、英語では Clear だけ
  strong.setAttribute('aria-pressed',sound==='clear');raw.setAttribute('aria-pressed',sound==='audio');
}
function syncHear(){
  const n=note,a=$('reviewAudio'),clear=n.unclear?'none':n.job.clear,none=clear==='none';
  $('reader').classList.toggle('noHear',n.file||!n.job.hasAudio||none);
  describeClear(n);
  if(n.file||!n.job.hasAudio)return;
  const wants=!none&&hearWish==='clear';
  if(!none&&clear===undefined&&!n.asked){n.asked=true;api(noteUrl(n)+'/clear','POST').then(refresh,()=>{n.asked=false})}
  const sound=wants&&clear==='ready'?'clear':'audio';
  for(const box of $('reader').querySelectorAll('.hearPick'))paintHear(box,sound,clear);
  if(n.sound===sound)return;
  // 途中で替わっても、同じ所から続ける。読み込む間に場所を変えたり止めたりしたら、そちらに従う（goTo と hush）。
  if(n.sound)n.next={at:n.next?.at??a.currentTime,on:n.next?.on??!a.paused};
  n.sound=sound;
  a.src='.'+noteUrl(n)+'/'+sound;
  const next=n.next;
  if(next)a.addEventListener('loadedmetadata',()=>{
    if(n!==note||n.next!==next)return;
    n.next=undefined;
    a.currentTime=next.at;track();
    if(next.on)a.play().catch(()=>{});
  },{once:true});
}
function goTo(time){
  if(note.next)note.next.at=time;
  $('reviewAudio').currentTime=time;
}
function hush(){
  if(note?.next)note.next.on=false;
  $('reviewAudio').pause();
}
// 下の帯は録音を通して再生し、いまの発言を追いかける。区間の再生ボタンは、その区間だけを再生する。
function paintDock(){
  const a=$('reviewAudio');
  $('dockPlay').querySelector('use').setAttribute('href',a.paused?'#go':'#pauseIcon');
  $('dockPlay').setAttribute('aria-label',a.paused?t('再生'):t('一時停止'));
  $('dockPlay').title=(a.paused?t('再生'):t('一時停止'))+t('（スペースキー）');
  $('dockSeek').value=a.currentTime;
  $('dockRest').style.left=(a.duration?a.currentTime/a.duration*100:0)+'%';
  labelVoice($('dockWho'),a.currentTime);
  $('dockSeek').setAttribute('aria-valuetext',timestamp(a.currentTime)+' '+$('dockWho').textContent);
  $('dockNow').textContent=timestamp(a.currentTime);
}
// 話している人の色で、録音を 1 本の帯に塗る。同じ人が続く所はつなげる。
function paintVoices(){
  const canvas=$('voices'),n=note,total=$('reviewAudio').duration,w=canvas.clientWidth,h=canvas.clientHeight;
  if(!n||!w||!Number.isFinite(total))return;
  const dpr=window.devicePixelRatio||1,ctx=canvas.getContext('2d'),css=getComputedStyle(canvas);
  canvas.width=w*dpr;canvas.height=h*dpr;ctx.scale(dpr,dpr);
  const runs=[];
  n.parts.forEach((p,i)=>{
    const end=p.end||n.parts[i+1]?.start||total,color=tone(p.speaker),last=runs.at(-1);
    if(last&&last.color===color&&p.start-last.end<Math.max(5,total*2/w))last.end=Math.max(last.end,end);
    else runs.push({color,start:p.start,end});
  });
  for(const r of runs){
    ctx.fillStyle=css.getPropertyValue(r.color==='check'?'--edge':'--t'+r.color);
    const from=Math.round(r.start/total*w*dpr)/dpr,to=Math.round(r.end/total*w*dpr)/dpr;
    ctx.fillRect(from,0,Math.max(1,to-from),h);
  }
}
const partAt=time=>note.parts[Math.max(0,note.parts.findLastIndex(p=>p.start<=time+.05))];
function labelVoice(box,time){
  const name=partAt(time)?.speaker;
  box.dataset.tone=tone(name);
  box.querySelector('b').textContent=name?.includes('／')?t('声の重なり'):vague(name)?t('話者不明'):name;
}
function followRow(){
  const n=note,time=$('reviewAudio').currentTime;
  const i=n.parts.findLastIndex(p=>p.start<=time+.05);
  if(i===n.selected)return;
  selectRow(i);
  const section=n.rows[i]?.section,box=section?.getBoundingClientRect();
  if(box&&document.activeElement?.tagName!=='TEXTAREA'&&(box.top<80||box.bottom>$('dock').getBoundingClientRect().top))
    section.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
}
function setupDock(){
  // 上の帯は、狭い画面や英語で 2 段になる。再文字起こしの帯を、その下に付ける
  new ResizeObserver(()=>$('reader').style.setProperty('--bar',document.querySelector('.noteBar').offsetHeight+'px')).observe(document.querySelector('.noteBar'));
  new ResizeObserver(paintVoices).observe($('voices'));
  const a=$('reviewAudio');
  // 触れた所の話者と時刻を見せる。
  const seek=$('dockSeek'),tip=$('dockTip');
  seek.onpointermove=e=>{
    const box=seek.getBoundingClientRect(),x=Math.min(box.width,Math.max(0,e.clientX-box.left)),time=x/box.width*a.duration;
    if(!Number.isFinite(time))return;
    labelVoice(tip,time);
    tip.querySelector('time').textContent=timestamp(time);
    tip.hidden=false;
    tip.style.left=Math.min(box.width-tip.offsetWidth/2,Math.max(tip.offsetWidth/2,x))+'px';
  };
  seek.onpointerleave=seek.onpointercancel=()=>{tip.hidden=true};
  seek.onpointerup=e=>{if(e.pointerType!=='mouse')tip.hidden=true};
  // スペースキーで、再生と一時停止。文字を入力しているときと、キーボードでボタンを選んでいるときは、いつもの働きのまま。
  let tabbed=false;  // Tab でボタンを選んでいるか。マウスで押しただけのボタンと区別する
  document.addEventListener('pointerdown',()=>{tabbed=false},true);
  document.addEventListener('keydown',e=>{
    if(e.key==='Tab')tabbed=true;
    if(e.key!==' '||e.isComposing||e.keyCode===229||e.metaKey||e.ctrlKey||e.altKey||e.shiftKey)return;
    if(!$('reader').open||document.querySelector('dialog[open]:not(#reader)')||!$('dock').getClientRects().length||$('dockPlay').disabled)return;
    const at=e.target,first=at===aimed;
    aimed=null;
    if(first)return;
    // 再生の帯の中では、聞く音や速度を選んだあとでも、必ず再生と一時停止。
    if(!$('dock').contains(at)&&(at.matches('textarea,select,input:not([type=range])')||at.matches('button,a,summary')&&tabbed))return;
    e.preventDefault();
    if(at.matches('button'))at.blur();  // 押したばかりのボタンが、もう一度押されないように
    if(!e.repeat)$('dockPlay').click();
  });
  // マウスで選んだあとは、またスペースキーで再生できるようにする。
  $('speed').addEventListener('change',()=>{if(!tabbed)$('speed').blur()});
  $('dockPlay').onclick=async()=>{
    if(!a.paused)return a.pause();
    note.flow=true;followRow();
    try{await a.play()}catch(e){if(e.name!=='AbortError')$('audioNote').textContent=t('音声を再生できません。')}
  };
  $('dockSeek').oninput=()=>{note.flow=true;goTo(Number($('dockSeek').value));track()};
}
function selectRow(i){
  const prev=note.rows[note.selected];
  if(prev){clearPosition(prev);updateTime(prev);paintPlayer(false);prev.section.classList.remove('here')}
  note.selected=i;
  note.rows[i]?.section.classList.add('here');
  paintPlayer();
}
function paintPlayer(force){
  const a=$('reviewAudio'),row=note?.rows[note.selected];
  if(!row)return;
  const running=force!==false&&!a.paused;
  row.section.classList.toggle('playing',running);
  for(const b of [row.play,row.tagTime]){
    if(!b)continue;
    b.querySelector('use').setAttribute('href',running?'#pauseIcon':'#go');
    b.setAttribute('aria-label',running?t('一時停止'):timestamp(row.part.start)+t(' から再生'));
    b.classList.toggle('on',running);
  }
}
function track(){
  const a=$('reviewAudio');
  if(!note)return;
  paintDock();
  if(note.clip){
    if(note.flow||note.selected>=0)note.clip=null;
    else if(a.currentTime>=note.clip.end&&!a.seeking){a.pause();note.clip=null}
    return;
  }
  if(note.flow)followRow();
  const row=note.rows[note.selected];
  if(!row)return;
  const end=row.part.end||a.duration;
  if(a.currentTime>=end&&!a.seeking&&!note.flow){
    a.pause();selectRow(-1);
  }else{
    showPosition(row,a.currentTime);
  }
}
async function playPart(i){
  const a=$('reviewAudio'),n=note,row=n.rows[i];
  n.flow=false;
  if(n.selected===i&&!a.paused){a.pause();return}
  if(n.selected!==i){
    a.pause();selectRow(i);goTo(row.part.start);
  }else if(a.currentTime>=row.end-0.04)goTo(row.part.start);
  try{await a.play()}catch(e){if(e.name!=='AbortError')$('audioNote').textContent=t('音声を再生できません。')}
}
function chooseFormat(kind){
  const n=note,now=formatOf(kind);
  n.kind=kind;
  showJudge(n);
  for(const b of $('kinds').querySelectorAll('[data-kind]'))b.setAttribute('aria-pressed',b.dataset.kind===kind);
  $('kindHint').textContent=formatHints()[kind]||'';
  const name=formatLabel(now);
  $('generate').textContent=kind==='split'?t('仕分けを開始'):lang==='en'?'Create '+(now.own?name:name.toLowerCase()):name+'を作る';
  $('reportInfo').className='';
  $('reportInfo').textContent=onlyBusiness(n,now)?t('業務の発言だけから作り、作成済みの文書を置き換え'):n.job.outputs?.[madeAs(n,now)]?.edited?t('手直しした文書は置き換え'):n.job.outputs?.[madeAs(n,now)]||['workday','homeday'].includes(kind)&&n.job.outputs?.split?.stale?t('作成済みの文書は置き換え'):'';
}
function showKinds(kind){
  const add=button(t('テンプレートを追加'),'plusIcon','',()=>editFormat(null,noteLanguage(),showKinds,true));
  $('kinds').replaceChildren(...formatList.map(f=>{
    const b=node('button','',formatLabel(f));
    b.dataset.kind=f.kind;b.insertAdjacentHTML('beforeend','<svg class="i check" aria-hidden="true"><use href="#checkIcon"/></svg>');
    b.onclick=()=>{
      chooseFormat(f.kind);
      if(f.kind==='split')$('generate').scrollIntoView({block:'nearest'});
    };
    return b;
  }),add);
  chooseFormat(formatOf(kind)?kind:'summary');
}
const noteLanguage=()=>note.job.language==='en'?'en':'ja';
function showModels(){
  const chosen=$('model').value,models=settings?.models||[];
  $('model').replaceChildren(...models.map(m=>new Option(m,m)),...moreOptions());
  $('model').value=models.includes(chosen)?chosen:settings?.defaultModel||models[0]||'';
  $('model').disabled=!models.length&&!settings?.more?.length;
  $('generate').disabled=!models.length;
  $('modelHelp').hidden=!!models.length;
}
async function openFormats(){
  const n=note;
  await commitDrop();
  try{
    await loadFormats();
    if(n!==note)return;
    n.judge=await initialJudge(n);
  }catch(e){return message(problem(e))}
  if(n!==note)return;
  $('model').value=settings?.defaultModel||settings?.models[0]||'';
  showModels();
  showKinds(PARTS.includes(n.page)&&hasTags(n)?'split':n.page);
  $('formatBox').showModal();
  $('formatBox').scrollTop=0;
}
// 書式を消して作り直すと、同じ名前でも種類の番号が変わる。前に作った方を置き換える。
function madeAs(n,now){
  const made=n.job.outputs||{};
  return made[now.kind]||!now.own?now.kind:Object.keys(made).find(k=>k.startsWith('custom-')&&made[k].name===now.name)||now.kind;
}
// 業務の発言だけから作る文書か。まだ作っていないものは、名前でも見分ける。
function onlyBusiness(n,now){
  const made=n.job.outputs?.[madeAs(n,now)],only=n.job.businessOnly||{};
  return made?made.source==='business':now.kind in only||now.own&&Object.values(only).includes(now.name);
}
async function generate(){
  const n=note,now=formatOf(n.kind),model=$('model').value;
  const data={kind:madeAs(n,now),template:now.templates[noteLanguage()],...now.own&&{name:now.name}};
  if(data.kind==='split')data.judge=n.judge;
  $('generate').disabled=true;
  try{
    if(!await n.flush()){$('formatBox').close();return}
    if(n!==note)return;
    await api(noteUrl(n)+'/minutes','POST',JSON.stringify({...data,model,resort:$('reportInfo').textContent!==''||!n.job.outputs?.split}));
    n.requested=data.kind;
    n.last=n.job.outputs?.[data.kind]?.finished;
    $('formatBox').close();
    $('makeMinutes').disabled=true;
    refresh();
  }catch(e){$('reportInfo').textContent=problem(e);$('reportInfo').className='error'}
  finally{$('generate').disabled=!settings?.models.length}
}
async function sendSound(job,audio){
  const sent=await fetch('./jobs/'+job.id+'/sound',{method:'PUT',headers:{'X-Voice':'1'},body:audio}).catch(()=>null);
  if(!sent?.ok)message(sent?.status===507?problem({code:507}):t('音声を保存できませんでした。この画面を閉じるまでは再生できます。'));
}
async function chooseNote(file){
  if(!file)return;
  let data,archive;
  try{
    archive=await readArchive(file);
    data=JSON.parse(await archive.json.text());
    if(data?.format!=='voice-note/1'||typeof data.name!=='string'||!Array.isArray(data.parts)||
      !data.parts.length||!data.documents)throw new Error();
  }catch{return message(t('ノートを読み取れません。保存した .herescribe ファイルを確認してください。'))}
  const box=$('importBox'),apply=$('importApply');
  if(document.querySelector('dialog[open]'))return;
  $('importName').textContent=data.name;
  $('importAudioInfo').hidden=!archive.audio;
  $('importInfo').textContent=t('文字起こし ')+data.parts.length+t('区間　／　作成文書 ')+Object.keys(data.documents).length+t('件');
  apply.disabled=false;
  box.onclose=()=>{apply.onclick=null};
  box.oncancel=e=>{if(apply.disabled)e.preventDefault()};
  apply.onclick=async()=>{
    apply.disabled=$('importCancel').disabled=true;
    try{
      const job=await api('/jobs/import','POST',archive.json);
      if(archive.audio){
        localAudio.keepExtracted(job.id,archive.audio);
        await sendSound(job,archive.audio);
      }
      $('filter').value='';
      box.close();
      refresh();
      try{await openNote(job)}catch{message(t('インポートしました。ノート一覧から開いてください。'),true)}
    }catch(e){
      box.close();
      message(e.code===400?t('このノートは読み取れません。保存したファイルを確認してください。'):problem(e));
    }finally{apply.disabled=$('importCancel').disabled=false}
  };
  box.showModal();
}
function downloadText(job,text,page='text'){
  const name=Array.from(job.name.replace(/\.[^.]+$/,''));
  while(encodeURIComponent(name.join('')).replace(/%../g,'x').length>120)name.pop(); // 長い題名で、後ろの種類が切れないように
  save(name.join('')+'_'+(job.outputs?.[page]&&say(job.outputs[page].name)||t('文字起こし'))+'.txt',text);
}
async function copyResult(button,text){
  try{
    if(typeof text==='string')await copyText(text);
    else if(window.ClipboardItem&&navigator.clipboard?.write){
      const content=text.then(value=>new Blob([value],{type:'text/plain'}));
      await navigator.clipboard.write([new ClipboardItem({'text/plain':content})]);
    }else{
      const value=await text;
      await copyText(value);
    }
    button.textContent=t('コピー済み');
    clearTimeout(button.resetText);
    button.resetText=setTimeout(()=>button.textContent=button===$('copyText')?t('コピー'):t('全文コピー'),1800);
  }catch{
    const error=t('コピーできませんでした。「TXTで保存」をお試しください。');
    if(button===$('copyText'))$('copyError').textContent=error;
    else message(error);
  }
}
async function useResult(button,copy){
  const id=tracked?.id;
  if(!id)return;
  button.disabled=true;
  try{
    const text=api('/jobs/'+id+'/note').then(transcript);
    if(copy)await copyResult(button,text);
    else downloadText({name:file.name},await text);
  }catch(e){message(problem(e))}
  finally{button.disabled=false}
}
function setupNotes(){
  $('resultCopy').onclick=()=>useResult($('resultCopy'),true);
  $('resultTxt').onclick=()=>useResult($('resultTxt'),false);
  $('importNote').onclick=()=>$('noteFile').click();
  $('noteFile').onchange=e=>{const file=e.target.files[0];e.target.value='';chooseNote(file)};
  $('importCancel').onclick=()=>$('importBox').close();
  $('saveMenu').onclick=()=>{
    const busy=['running','queued','restarting','stopping'].includes(note.job.state);
    const j=note.job;
    describeAudio(j);describeClear(note);
    $('exportAudio').disabled=$('exportNote').disabled=busy;
    $('saveText').disabled=note.page!=='text'&&!note.reportText;
    $('exportPage').textContent=t('表示中の「')+(say(note.job.outputs?.[note.page]?.name)||t('文字起こし'))+t('」のみ');
    $('saveError').textContent=busy?t('ノート一式は文書の作成後に保存できます。'):'';
    saveTurn++;$('saveBox').showModal();
  };
  $('saveClose').onclick=()=>$('saveBox').close();
  $('saveMarkdown').onclick=async()=>{
    const n=note,turn=saveTurn,here=()=>note===n&&turn===saveTurn&&$('saveBox').open;
    $('saveMarkdown').disabled=true;
    $('saveError').textContent='';
    try{
      if(!await n.flush()){
        if(here())$('saveError').textContent=t('未保存の修正があります。先にテキストを保存してください。');
        return;
      }
      if(!here())return;
      const blob=await api(noteUrl(n)+'/markdown','GET',null,n.version);
      if(!here())return;
      save(bareName(n.job.name).replace(/[\\\/:*?"<>|\x00-\x1f]/g,'_')+'.md',blob);
      $('saveBox').close();
    }catch(e){
      if(here())$('saveError').textContent=problem(e);
    }finally{$('saveMarkdown').disabled=false}
  };
  $('saveClear').onclick=async()=>{
    const n=note,name=bareName(n.job.name).replace(/[\\/:*?"<>|\x00-\x1f]/g,'_')+'_'+t('声を強調')+'.m4a';
    const turn=saveTurn,here=()=>note===n&&turn===saveTurn&&$('saveBox').open;
    $('saveError').textContent='';
    n.savingClear=true;describeClear(n);
    try{
      let place;
      if(window.showSaveFilePicker)  // 置く場所を選べるブラウザ。ほかでは「ダウンロード」に入る
        place=await showSaveFilePicker({suggestedName:name,types:[{accept:{'audio/mp4':['.m4a']}}]});
      const sound=await api(noteUrl(n)+'/clear');
      if(place){
        const file=await place.createWritable();
        await file.write(sound);await file.close();
      }else save(name,sound);
      if(here())$('saveBox').close();
    }catch(e){
      if(e.name==='AbortError')return;  // 場所を選ぶ画面を閉じた
      const why=e instanceof DOMException&&e.name!=='TimeoutError'?t('音声を保存できません。保存先と空き容量を確認してください。'):problem(e);
      if(here())$('saveError').textContent=why;else message(why);
    }
    finally{n.savingClear=false;if(note===n)describeClear(n)}
  };
  $('exportNote').onclick=$('exportAudio').onclick=async e=>{
    const n=note,includeAudio=e.currentTarget===$('exportAudio');
    if(includeAudio&&!canBundle(n.job)){
      $('saveBox').close();
      if(n.page!=='text')selectTab('text');
      $('original').click();
      return;
    }
    $('exportAudio').disabled=$('exportNote').disabled=true;
    $('saveError').textContent='';
    if(includeAudio)$('saveHint').textContent=t('音声をまとめています…');
    try{
      if(!await n.flush()){
        $('saveError').textContent=t('未保存の修正があります。先にテキストを保存してください。');
        return;
      }
      let blob=await api(noteUrl(n)+'/backup','GET',null,n.version);
      if(includeAudio){
        const audio=localAudio.forSaving(n.job)||await api(noteUrl(n)+'/audio');
        if(audio.size>audioLimit||await audioFingerprint(audio)!==bundleFingerprint(n.job)){
          $('saveError').textContent=t('音声を確認できません。「ノートのみ」で保存してください。');
          return;
        }
        blob=withAudio(blob,audio);
      }
      if(note!==n||!$('saveBox').open)return;
      save(n.job.name.replace(/\.[^.]+$/,'')+(includeAudio?t('_音声付き'):'')+'.herescribe',blob);
      $('saveBox').close();
    }catch(e){
      $('saveError').textContent=e.code===413?t('ノートが16MBを超えています。テキストで保存してください。'):
        e.code===422?t('このノートは一式で保存できません。テキストで保存してください。'):
        e.code===409?t('ノートが更新中です。開き直してから保存してください。'):problem(e);
    }finally{
      $('exportAudio').disabled=$('exportNote').disabled=false;
      if(includeAudio&&note===n)describeAudio(n.job);
    }
  };
  $('renameNote').onclick=()=>{
    const field=$('noteName');
    field.value=bareName(note.job.name);
    $('renameNote').hidden=true;field.hidden=false;field.focus();field.select();
  };
  $('noteName').onkeydown=e=>{
    if(e.isComposing||e.keyCode===229)return;
    if(e.key==='Enter'){e.preventDefault();e.target.blur()}
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();e.target.value='';e.target.blur()}
  };
  $('noteName').onblur=async e=>{
    const n=note,name=e.target.value.trim();
    if(!n||e.target.hidden)return;
    if(name&&name!==bareName(n.job.name)){
      try{n.job.name=(await api('/jobs/'+n.job.id+'/name','POST',JSON.stringify({name}))).name;refresh()}
      catch(err){message(problem(err))}
    }
    if(note===n)showName();
  };
  $('filter').oninput=filterNotes;
  // 定期更新でボタンが有効に戻っても、編集中の区間は書き換えない。
  $('reader').addEventListener('click',e=>{
    if(note?.reshaping&&e.target.closest('#renameNote,#makeMinutes,#noteActs,#redoBar,#retry,.edit button:not(.hear)'))e.stopPropagation();
  },true);
  $('back').onclick=()=>closeNote();
  $('reader').oncancel=e=>{e.preventDefault();closeNote()};
  $('reader').onclose=()=>{
    if(note){clearTimeout(note.timer);clearTagUndo(note)}
    pickSections(false);note=null;releasePlayer();
    leaveSearch();
    $('overviewPane').replaceChildren();
    $('sections').replaceChildren();
    $('noteMaterialPick').onchange=null;
    $('materialList').replaceChildren();$('materialRows').replaceChildren();$('materialStatus').textContent='';
    $('renameNote').firstElementChild.textContent=$('noteName').value='';
    for(const id of ['noteMeta','minutesText','instruction','minutesState'])$(id).textContent='';
    $('instruction').value='';
  };
  $('retry').onclick=()=>{note.doc?.blocked?note.doc.retry():note.retry()};
  window.addEventListener('beforeunload',e=>{if(note?.dirty.size||note?.tagQueue.length||note?.saving||note?.doc?.dirty){e.preventDefault();e.returnValue=true}});
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&note)note.flush()});
  $('sections').addEventListener('focusout',e=>{if(note&&e.target.tagName==='TEXTAREA')note.flush()});
  $('original').onchange=e=>relinkAudio(e.target.files[0]);
  $('relink').onclick=()=>$('original').click();
  setupDock();setupRedo();setupDocuments();setupTags();
  $('omittedMore').onclick=()=>{note.allOmitted=true;drawOmitted()};
  $('doubtMore').onclick=()=>{note.allDoubts=true;countDoubts()};
  let count=2;
  const counts=[2,3,4,5,6,7,8].map(k=>{
    const b=node('button','',k+t('人'));
    b.onclick=()=>{count=k;for(const x of counts)x.setAttribute('aria-pressed',x===b)};
    return b;
  });
  $('voicesCount').replaceChildren(...counts);
  $('voicesOpen').onclick=()=>{counts.forEach((b,i)=>b.textContent=i+2+t('人'));counts[0].click();$('voicesBox').showModal()};
  $('voicesClose').onclick=()=>$('voicesBox').close();
  $('voicesRun').onclick=async()=>{
    const n=note;
    $('voicesRun').disabled=true;
    try{
      if(!await n.flush())throw Object.assign(new Error(),{code:409});
      await api(noteUrl(n)+'/voices','POST',JSON.stringify({count}));
      refresh();
    }catch(e){$('voicesBox').close();message(problem(e));$('saved').className='error';$('saved').textContent=problem(e)}
    finally{$('voicesRun').disabled=false}
  };
  $('speed').onchange=()=>{$('reviewAudio').playbackRate=Number($('speed').value)};
  $('hear').append(hearSwitch());
  let timer;
  $('reviewAudio').addEventListener('play',()=>{clearInterval(timer);timer=setInterval(track,40)});
  $('reviewAudio').addEventListener('pause',()=>clearInterval(timer));
  $('extract').onclick=()=>openDictionary(suggest(note.parts.map(p=>p.text).join('\n'),note.job.language==='en'));
  $('saveText').onclick=()=>{
    $('saveBox').close();
    downloadText(note.job,currentText(note),note.page);
  };
  $('copyText').onclick=()=>{
    $('copyError').textContent='';
    copyResult($('copyText'),currentText(note));
  };
  $('textTab').onclick=$('allSpeech').onclick=()=>switchTab('text');
  $('overviewTab').onclick=()=>switchTab('overview');
  $('docsTab').onclick=()=>{
    const first=[...$('documentTabs').querySelectorAll('[id$=Tab]')].find(b=>!b.disabled&&!PARTS.includes(b.id.slice(0,-3)));
    switchTab(first?.id.slice(0,-3)||'docs');
  };
  $('splitList').ontoggle=showSplit;
  $('makeMinutes').onclick=openFormats;
  $('formatOpen').onclick=()=>editFormat(note.kind,noteLanguage(),kind=>showKinds(kind),true);
  $('dismiss').onclick=()=>$('formatBox').close();
  $('generate').onclick=generate;
}

// 概要は保存済みの要約と、本文から拾った発言を分けて表示する。開くだけでは生成しない。
async function drawOverview(n){
  const summary=n.job.outputs?.summary,box=$('overviewPane');
  const tag=JSON.stringify([n.version,summary?.mark,summary?.stale,!!n.dropped]);
  if(tag===n.overview)return;
  n.overview=tag;
  const card=node('section','recap');
  card.append(node('h3','',t('振り返り')));
  box.replaceChildren(card);
  const show=summary&&!summary.stale&&!n.dropped?.keys.includes('summary');
  if(!show){
    card.append(node('p','',summary?.stale?t('会話記録が変わりました。要約を作り直せます。'):t('要約を作ると、ここで振り返れます。')),
      button(t('要約を作る'),'plusIcon','',()=>openFormats()));
  }
  box.append(node('small','',t('以下は言葉を手がかりに拾った発言です。前後の会話も確認してください。')));
  for(const [title,pattern] of [
    [t('決定事項'),/決定|決ま|決め|合意|で進め|にしましょう|decid|agreed/i],
    [t('約束・依頼'),/お願い|ください|頼[むみま]|までに|引き受け|約束|please|will you|i.ll |deadline/i],
  ]){
    const rows=n.parts.flatMap((p,i)=>pattern.test(p.text)?[i]:[]).slice(0,6);
    if(!rows.length)continue;
    box.append(node('h3','',title));
    for(const i of rows){
      const p=n.parts[i],line=button('','','recapLine',()=>jumpToSpeech(i,false));
      line.append(node('time','',timestamp(p.start)),node('span','',p.text));
      box.append(line);
    }
  }
  if(!box.querySelector('.recapLine'))box.append(node('p','',t('決定や依頼を示す言葉は見つかりませんでした。')));
  if(show){
    try{
      const text=await api(noteUrl(n)+'/summary');
      if(n.open&&n.overview===tag)card.append(node('small','',t('AIによる下書き')+(summary.edited?t('　／　手直しあり'):'')),node('p','',text),button(t('要約を開く'),'docIcon','',()=>switchTab('summary')));
    }catch(e){card.append(node('p','',problem(e)))}
  }
}
