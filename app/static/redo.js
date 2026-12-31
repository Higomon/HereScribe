'use strict';
// 選んだ区間だけの、文字起こしのやり直し。選ぶ → 待つ → 違いを見て、使う所を決める。
const redoing=j=>j.kind==='redo'&&['queued','running','restarting','stopping'].includes(j.state);
function lasting(seconds){
  const s=Math.max(1,Math.round(seconds)),m=Math.floor(s/60);
  return (m?m+t('分'):'')+(s%60||!m?s%60+t('秒'):'');
}
function pickSections(on,first=-1){
  const n=note;
  if(!n)return;
  $('reader').classList.toggle('picking',on);
  $('redoBar').hidden=!on;
  for(const box of $('sections').querySelectorAll('.pick'))box.remove();
  for(const row of n.rows)row.section.querySelector('.edit').inert=on;  // 選んでいる間は、本文を直せない
  setupRedoMaterials(n,on);
  if(!on)return;
  hush();
  if(n.rows.length===1)first=0;  // 1 つしかなければ、選ぶまでもない
  redoWords=null;$('redoTerms').value='saved';paintRedoTerms();
  let last=first;
  n.rows.forEach((row,i)=>{
    const box=node('input','pick');
    box.type='checkbox';box.setAttribute('aria-label',timestamp(row.part.start)+t(' を選ぶ'));box.checked=i===first;
    row.section.querySelector('.transport').prepend(box);
    // Shift を押しながらだと、前に選んだ所からまとめて選ぶ。
    box.onclick=e=>{
      if(e.shiftKey&&last>=0)for(let k=Math.min(i,last);k<=Math.max(i,last);k++)n.rows[k].section.querySelector('.pick').checked=box.checked;
      last=i;countPicked();
    };
  });
  countPicked();
  (first<0?$('redoBar'):n.rows[first].section).scrollIntoView({block:'nearest'});
}
// 使う辞書。何を変えて聞き直すのかが分かるよう、区間を選ぶ所で見せる。
let redoWords=null;  // ファイルから選んだもの
function paintRedoTerms(){
  const n=savedTerms().length,pick=$('redoTerms'),kind=pick.value,at=k=>pick.querySelector('[value='+k+']');
  at('saved').textContent=n?t('保存済み ')+n+t('件'):t('なし');
  at('none').hidden=at('none').disabled=!n;
  at('file').textContent=redoWords?redoWords.name+t('（')+redoWords.rows.length+t('件）'):t('ファイルを選ぶ');
  $('redoEdit').hidden=kind!=='saved';$('redoEdit').textContent=n?t('編集'):t('用語を追加');
  $('redoPick').hidden=kind!=='file';
  if(note)countPicked();
}
const picked=()=>note.rows.flatMap((row,i)=>row.section.querySelector('.pick')?.checked?[i]:[]);
function countPicked(){
  const chosen=picked(),seconds=chosen.reduce((sum,i)=>sum+note.rows[i].end-note.rows[i].part.start,0);
  $('redoCount').textContent=chosen.length?chosen.length+(lang==='en'?chosen.length===1?' section':' sections':t('区間'))+'・'+lasting(seconds):t('直したい所を選択');
  $('redoRun').disabled=!chosen.length||$('redoTerms').value==='file'&&!redoWords;
}
async function runRedo(){
  const n=note,sections=picked();
  $('redoRun').disabled=true;
  try{
    if(!await n.flush())throw Object.assign(new Error(),{code:409});
    await api(noteUrl(n)+'/redo','POST',JSON.stringify({version:n.version,sections,...redoMaterialModel(),...{none:{terms:[]},file:{terms:redoWords?.rows}}[$('redoTerms').value]}));
    n.reviewed=false;
    Object.assign(n.job,{kind:'redo',state:'queued',redo:false});
    if(n===note){pickSections(false);syncRedo()}  // 待つ間に別のノートを開いていれば、そちらの画面は変えない
    refresh();
  }catch(e){
    if(n===note)$('redoRun').disabled=false;
    message(problem(e));
  }
}
function syncRedo(){
  const n=note,j=n.job,busy=redoing(j);
  $('redoText').textContent=j.redo?t('結果を確認'):t('再文字起こし');
  $('redoOpen').hidden=n.page!=='text'||!j.hasAudio||!!j.imported;
  $('redoOpen').disabled=!!n.sendingMaterials||['queued','running','restarting','stopping'].includes(j.state);
  $('reader').classList.toggle('canRedo',n.page==='text'&&!!j.hasAudio&&!j.imported&&!j.redo&&!$('redoOpen').disabled);
  $('reader').classList.toggle('redoing',busy);
  if(busy){
    $('noteETA').hidden=true;
    $('redoCount').textContent=j.state==='queued'?t('再文字起こしの順番待ち'):j.stage==='資料を読んでいます'?say(j.stage):t('再文字起こし中 ')+(j.percent||0)+'%';
    $('redoStop').disabled=j.state==='stopping';
  }
  if(busy||n.redoing)$('redoBar').hidden=!busy;
  if(n.redoing&&j.kind==='redo'&&j.state==='failed')message(say(j.error));
  n.redoing=busy;
  if(j.redo&&!n.reviewed)reviewRedo();
}
const drop=(n,id)=>api(noteUrl(n)+'/redo','DELETE',JSON.stringify({id})).then(()=>{n.job.redo=false;refresh()});
async function reviewRedo(){
  const n=note;
  n.reviewed=true;
  if(!await n.flush()){n.reviewed=false;return}  // 保存してから比べ、比べた本文にだけ入れる
  let rows,terms,id,version;
  try{({rows,terms,id,version}=await api(noteUrl(n)+'/redo'))}catch(e){n.reviewed=false;return}
  if(n!==note)return;
  if(version!==n.version)return message(problem({code:409}));  // ほかで本文が直された。古い表示のまま入れると、その直しを消す
  if(n.reshaping){n.reviewed=false;return}  // 分割・結合が済んだ区間で比べる。
  const changed=rows.filter(r=>r.diff.length);
  if(!changed.length){message(t('変わった所はありませんでした。'),true);return drop(n,id)}
  const find=r=>r.index??-1;  // いまの本文の何番目か。本文が変わって当たらなければ -1
  const lines=changed.map(r=>{
    const li=node('li',''),label=node('label',''),box=node('input',''),head=node('div','redoHead'),body=node('p','redoText');
    box.type='checkbox';box.checked=!r.edited&&find(r)>=0;box.disabled=find(r)<0;box.onchange=count;
    const who=node('span','who');who.dataset.tone=tone(r.speaker);who.append(node('b','',r.speaker||t('話者不明')));
    label.append(box,node('time','',timestamp(r.start)),who);
    head.append(label);
    if(box.disabled)head.append(node('small','',t('本文が変わったため使用不可')));
    else if(r.edited)head.append(node('small','',t('手で直した区間')));
    const play=button(t('聞く'),'go','',()=>{const i=find(r);if(i>=0)playPart(i)});
    play.row=()=>find(r);head.append(play);
    for(const [mark,text] of r.diff)body.append(mark==='='?text:node(mark==='-'?'del':'ins','',text));
    li.append(head,body);
    body.onclick=()=>{if(!box.disabled&&!String(getSelection())){box.checked=!box.checked;count()}};  // 文のどこを押しても選べる
    return {r,box,li};
  });
  function count(){
    const some=lines.filter(l=>l.box.checked).length;
    $('redoUse').disabled=!some;$('redoUse').textContent=t('採用する')+(some?t('（')+some+t('区間）'):'');
  }
  $('redoWith').textContent=t('用語辞書')+' '+(terms?terms+t('件'):t('なし'));
  $('redoList').replaceChildren(...lines.map(l=>l.li));
  const same=rows.length-changed.length;
  $('redoSame').textContent=same?t('変化なし ')+same+t('区間'):'';
  count();
  $('redoUse').onclick=async()=>{
    if(n!==note)return $('redoBox').close();
    $('redoUse').disabled=true;
    const used=lines.filter(l=>l.box.checked).map(l=>l.r);
    try{
      if(!await n.flush())return $('redoBox').close();
      if(version!==n.version)throw {code:409};
      const done=await api(noteUrl(n)+'/redo','PUT',JSON.stringify({id,version,rows:used.map(r=>rows.indexOf(r))}));
      n.version=done.version;n.job.redo=false;
      for(const [i,text] of Object.entries(done.texts))showNew(n,Number(i),text);
      updateMaterialChanges(n,done);
      refresh();
    }catch(e){message(problem(e))}
    $('redoBox').close();
  };
  $('redoDrop').onclick=async()=>{
    try{await drop(n,id);$('redoBox').close()}catch(e){message(problem(e))}
  };
  $('redoBox').showModal();$('redoBox').scrollTop=0;
}
function setupRedo(){
  $('redoOpen').onclick=()=>note.job.redo?reviewRedo():pickSections(true);
  $('redoTerms').onchange=()=>{paintRedoTerms();if($('redoTerms').value==='file'&&!redoWords)$('redoFile').click()};
  $('redoPick').onclick=()=>$('redoFile').click();
  $('redoFile').onchange=async e=>{
    const f=e.target.files[0];e.target.value='';
    if(!f)return;
    try{redoWords={name:f.name,rows:await readTerms(f)}}catch(x){message(x.message)}
    paintRedoTerms();
  };
  $('redoEdit').onclick=()=>openDictionary(suggest(note.parts.map(p=>p.text).join('\n'),note.job.language==='en'));
  $('redoCancel').onclick=()=>pickSections(false);
  // Esc は、いまの操作だけをやめる。ノートは閉じない。押したボタンが消えると、どこも選ばれていないので、画面全体で受ける。
  document.addEventListener('keydown',e=>{
    if(e.key!=='Escape'||e.isComposing||e.keyCode===229||!$('reader').open||document.querySelector('dialog[open]:not(#reader)'))return;
    const picking=$('reader').classList.contains('picking'),field=e.target.closest('#sections textarea');
    if(!picking&&!field)return;
    e.preventDefault();
    if(!picking)return field.blur();
    pickSections(false);
    // 画面を動かさずに、見えているボタンへ戻す。
    const seen=b=>{const r=b.getBoundingClientRect();return !b.disabled&&r.top>70&&r.bottom<innerHeight-100};
    [$('redoOpen'),...note.rows.map(row=>row.play)].find(seen)?.focus({preventScroll:true});
  });
  $('redoRun').onclick=runRedo;
  $('redoStop').onclick=()=>{$('redoStop').disabled=true;api(noteUrl(note)+'/stop','POST').then(refresh,e=>message(problem(e)))};
  const a=$('reviewAudio');
  $('redoBox').addEventListener('close',()=>a.pause());
  for(const type of ['play','pause'])a.addEventListener(type,()=>{
    if($('redoBox').open)for(const b of $('redoList').querySelectorAll('button'))b.querySelector('use').setAttribute('href',!a.paused&&note.selected===b.row()?'#pauseIcon':'#go');
  });
  // 選んでいる間は、区間のどこを押しても選べる。
  $('sections').addEventListener('click',e=>{
    if(!$('reader').classList.contains('picking')||e.target.classList.contains('pick'))return;
    e.target.closest('.section')?.querySelector('.pick').dispatchEvent(new MouseEvent('click',{shiftKey:e.shiftKey}));
  });
  $('sections').addEventListener('mousedown',e=>{if(e.shiftKey&&$('reader').classList.contains('picking'))e.preventDefault()});
}
