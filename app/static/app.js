'use strict';
const $=id=>document.getElementById(id);
// 開始コマンドが渡す鍵を cookie に替える。鍵は URL の # の後ろなので、通信にも履歴にも残さない。
const entryKey=location.hash.slice(1);
if(entryKey)history.replaceState(null,'','./');
const opened=/^[0-9a-f]{64}$/.test(entryKey)?fetch('./session',{method:'POST',headers:{'X-Voice':'1'},body:JSON.stringify({key:entryKey})}).catch(()=>{}):null;
// Tailscale を通して、別の端末から開いているか。
// 新しい端末の QR コードを読み取って開いたときの、許可を待つ依頼。
let scanned=/^allow-([0-9a-f]{32})$/.exec(entryKey)?.[1];
// 通知のメールのリンクから開くノート。登録の画面をはさんでも、済んだら続きから開く。
const wantedKey='local-transcribe-open',noteIn=hash=>/^#?note-([0-9a-f]{32})$/.exec(hash)?.[1];
let wanted=noteIn(entryKey);
try{wanted=wanted||sessionStorage.getItem(wantedKey);sessionStorage.removeItem(wantedKey)}catch{}
addEventListener('hashchange',()=>{
  const id=noteIn(location.hash);
  if(id){wanted=id;history.replaceState(null,'','./');refresh()}
});
async function openWanted(rows){
  const job=rows.find(j=>j.id===wanted);
  wanted=null;
  if(!job?.hasText)return message(problem({code:404}));
  if(note){
    const shut=new Promise(done=>$('reader').addEventListener('close',done,{once:true}));
    await closeNote();
    if($('reader').open)return;  // 書きかけを残すと選んだ
    await shut;
  }
  await openNote(job);
}
const away=location.hostname!=='127.0.0.1';
const addedKey='local-transcribe-added';
let file,blob,loading=false,again=false,selectedJob,noticeTimer;
const uploads=new Map();
// この画面が手元に持っている音声。選んだ元のファイルと、書き出したファイルから取り出したもの。
class LocalAudio{
  constructor(){this.originals=new Map();this.extracted=new Map()}
  keepOriginal(id,file){this.originals.set(id,file)}
  keepExtracted(id,file){this.extracted.set(id,file)}
  dropOriginal(id){this.originals.delete(id)}
  forget(id){this.originals.delete(id);this.extracted.delete(id)}
  forPlayback(id){return this.extracted.get(id)||this.originals.get(id)}
  // 書き出しに使えるもの。音声を取り出し直した録音や動画の元ファイルは、ノートの音声と中身が違う。
  forSaving(job){return this.extracted.get(job.id)||(!job.extractedFingerprint&&!isVideo(job.name)?this.originals.get(job.id):null)}
  // 消えたノートの分を手放す。送っている途中のものは残す。
  prune(alive,sending){
    for(const id of this.extracted.keys())if(!alive.has(id))this.extracted.delete(id);
    for(const id of this.originals.keys())if(!alive.has(id)&&!sending.has(id))this.originals.delete(id);
  }
}
const localAudio=new LocalAudio();
let attachment=null, submitting=false, editingFile=false;
let tracked=null,availableBytes=null;
let longest=Infinity,batch=[];
let settings=null,settingsTag='',correctorChosen=false;
const isVideo=name=>/\.(mp4|mov|mkv|webm|3gp)$/i.test(name);
const readableSize=n=>n>=1e12?Math.floor(n/1e11)/10+' TB':n>=1e9?Math.floor(n/1e8)/10+' GB':n>=1e6?Math.floor(n/1e6)+' MB':Math.floor(n/1000)+' KB';
function showCapacity(bytes){
  if(!Number.isFinite(bytes))return;
  availableBytes=bytes;
  const room=$('capacity');
  room.hidden=!!tracked||!!bytes&&(!file||file.size<=bytes);
  room.classList.toggle('full',!room.hidden);
  room.textContent=bytes?t('今の空き容量で受け取れるのは')+readableSize(bytes)+t('までです。ディスクの空きを増やしてください。'):t('保存先のディスクに空きがありません。不要なノートを削除するか、空きを増やしてください。');
}
const labels=()=>({ready:t('準備中'),uploading:t('送信中'),queued:t('順番待ち'),running:t('処理中'),stopped:t('停止中'),stopping:t('停止中…'),restarting:t('再起動中…'),done:t('完了'),failed:t('処理できませんでした'),deleting:t('削除中…')});
// 見れば分かること（消えた、保存された）は言わない。言う必要があることだけを、上のカプセルに短く出す。
const message=(text,success=false)=>{
  const box=$('notice'),mark=node('span','mark');
  mark.innerHTML='<svg class="i" aria-hidden="true"><use href="#'+(success?'checkIcon':'alertIcon')+'"/></svg>';
  box.classList.toggle('success',success);
  if(box.matches(':popover-open'))box.hidePopover();  // 開いている画面より手前に出し直す
  box.showPopover();
  box.replaceChildren(mark,node('span','',text));
  clearTimeout(noticeTimer);
  noticeTimer=setTimeout(()=>box.hidePopover(),success?2600:6500);
};
async function api(path,method='GET',body=null,version=null){
  const headers={'X-Voice':'1'};
  if(version!==null)headers['X-Note-Version']=version;
  const sound=method==='GET'&&/\/(audio|clear|original)$/.test(path);
  await opened;
  const res=await fetch('.'+path,{method,headers,body,cache:'no-store',signal:AbortSignal.timeout(sound||path==='/search'||method==='POST'&&/^\/(auto|place)$/.test(path)?610000:away?40000:12000)});
  if(!res.ok){
    const err=new Error();
    err.code=res.status;
    throw err;
  }
  if(version!==null||sound)return res.blob();
  return res.headers.get('Content-Type').startsWith('text/plain')?res.text():res.json();
}
function problem(e){
  return ({413:t('ファイルが上限を超えています。分割して選び直してください。'),400:t('ファイルを受け付けられません。形式と名前を確認して選び直してください。'),401:away?t('この端末は登録されていません。'):t('この画面は開き直しが必要です。デスクトップの「HereScribe」を開いてください。'),403:t('画面を開き直してください。'),404:t('このファイルは削除されたか、期限が切れました。'),409:t('状態が変わりました。もう一度確認してください。'),503:t('保存先のディスクを使えません。接続と空き容量を確認してください。'),507:t('保存先のディスクに空きがありません。不要なノートを削除してください。')})[e.code]||(away?t('Macにつながりません。この端末のTailscaleと、Macで「HereScribe」が動いているかを確認してください。'):t('HereScribeが動いていません。デスクトップの「HereScribe」を開いてください。'));
}
function showOptions(){$('options').hidden=!file&&!attachment}
function reset(){
  trackUpload(null);
  $('audio').pause();
  resetPreview();
  $('audio').removeAttribute('src');
  $('audio').load();
  if(blob) URL.revokeObjectURL(blob);
  file=blob=attachment=null;batch=[];meetingFiles.clear();showOptions();
  $('cap').selectedIndex=0;
  chooseDefaultCorrector();
  $('pick').value='';
  $('empty').hidden=false;
  $('selected').hidden=true;
  $('run').hidden=true;
  showCapacity(availableBytes);
  renderDictionary();
}
function choose(files){
  if(!files.length||submitting)return;
  if(files.length===1&&/\.(herescribe|voicenote)$/i.test(files[0].name))return chooseNote(files[0]);
  const dicts=Array.from(files).filter(f=>/\.txt$/i.test(f.name));
  const audio=Array.from(files).filter(f=>!dicts.includes(f));
  $('pick').value='';
  if(dicts.length>1)return message(t('辞書（.txt）は1件まで選べます。'));
  if(!audio.length){if(tracked)reset();return attachDictionary(dicts[0])}
  for(const item of audio)if(!/\.(mp3|m4a|wav|aac|flac|ogg|opus|wma|mp4|mov|aiff?|caf|webm|mkv|amr|3gp)$/i.test(item.name)||!item.size)
    return message((audio.length>1?item.name+t('：'):'')+(!item.size?t('ファイルが空です。録音を確認して選び直してください。'):t('この形式には対応していません。MP3・WAV・MP4・MOV・MKVなどを選んでください。')));
  if(tracked)reset();
  if(file){
    $('audio').pause();
    URL.revokeObjectURL(blob);
  }
  $('notice').textContent='';
  meetingFiles.clear();
  batch=audio.length>1?audio:[];
  file=batch.length?{name:batch.length+t('件の録音'),size:batch.reduce((n,f)=>n+f.size,0)}:audio[0];
  showOptions();
  $('videoInfo').hidden=!audio.some(f=>isVideo(f.name));
  showCapacity(availableBytes);
  $('filename').textContent=file.name;
  $('fileSize').textContent=file.size>=1e9?(file.size/1e9).toFixed(2)+' GB':
    file.size>=1e6?(file.size/1e6).toFixed(1)+' MB':Math.ceil(file.size/1000)+' KB';
  resetPreview();
  if(batch.length){blob=null;$('audio').removeAttribute('src');$('previewPlayer').hidden=true}
  else $('audio').src=blob=URL.createObjectURL(file);
  $('empty').hidden=true;
  $('selected').hidden=false;
  $('run').hidden=false;
  if(dicts.length)attachDictionary(dicts[0]);
  else {renderDictionary();$('filename').focus({preventScroll:true})}
}
// Keep the preview and settings in place until the user chooses another file.
function trackUpload(job){
  tracked=job;
  showCapacity(availableBytes);
  $('drop').classList.toggle('tracking',!!job);
  $('start').inert=!!job;
  $('taskPane').hidden=$('nextFile').hidden=!job;
  $('attachment').inert=!!job;
  if(job){
    $('notice').textContent='';
    paintUpload(job);
  }
  updateStart();
}
function syncUpload(rows){
  if(!tracked?.id)return;
  const job=rows.find(j=>j.id===tracked.id);
  if(job){
    tracked.seen=true;
    paintUpload(job);
  }else if(tracked.seen||selectedJob===tracked.id){
    reset();
  }
}
// Translate worker stages without inventing progress between server updates.
function speechStep(job){
  const stage=job.stage||'';
  if(stage==='変換'||stage==='区切り')return t('音声を準備中');
  if(stage==='校正')return t('文章を校正中');
  if(stage.includes('話者'))return t('話者を識別中');
  if(stage==='資料を読んでいます'||stage==='再生用MP3を作成中'||stage==='ノートの名前を作成中')return say(stage);
  return stage?t('文字起こし中'):t('処理を開始中');
}
function taskHint(job){
  if(job.videoError)return say(job.error)||t('音声が入っているかと、長すぎないかを確認して選び直してください。');
  if(job.extracting)return t('抽出が終わると、受け取った動画は削除します。');
  if(job.state==='failed')return say(job.error)||t('もう一度お試しください。');
  if(job.state==='stopped')return t('もう一度処理できます。');
  if(job.state==='queued')return t('順番が来ると自動で始まります。');
  if(job.state==='uploading')return t('送信が終わるまで画面を開いてください。');
  return '';
}
function paintUpload(job){
  const done=job.hasText&&job.state!=='deleting';
  const state=done?'done':job.state;
  const xhr=uploads.get(job.id);
  const sending=!!xhr&&!job.extracting&&['ready','uploading'].includes(state);
  const percent=sending?xhr.percent:state==='running'?job.percent:null;
  const activeBar=['ready','uploading','queued','running','restarting'].includes(state);
  const text=job.extracting?t('動画から音声を抽出中'):job.videoError?t('動画から音声を取り出せませんでした'):
    done?t('文字起こし完了'):
    sending?t('ファイルを送信中'):state==='running'?speechStep(job):
    state==='queued'&&job.ahead?t('順番待ち（前に')+job.ahead+t('件）'):
    state==='failed'?t('文字起こしに失敗しました'):state==='stopped'?t('処理を停止しました'):labels()[state];
  const pane=$('taskPane');
  pane.dataset.state=state;
  if($('taskState').textContent!==text)$('taskState').textContent=text;
  const eta=done?[]:completionParts(job);
  const hint=done?'':sending&&away?t('送信が終わるまで、この画面を開いたままにしてください'):taskHint(job);
  if(eta.length)$('taskETA').replaceChildren(...eta.map((part,i)=>node(i?'time':'strong','',part)));
  else $('taskETA').textContent=hint;
  $('taskPercent').textContent=percent==null||percent===0?'':percent+'%';
  const bar=$('taskBar');
  bar.hidden=!activeBar;
  if(percent==null||percent===0)bar.removeAttribute('value');else bar.value=percent;
  $('resultTools').hidden=!done;
  const action=$('taskAction');
  const stop=state==='running'||state==='queued';
  const retry=job.videoError||state==='stopped'||state==='failed';
  action.hidden=!(done||stop||retry||sending||job.extracting);
  // 止めたあと、やめると決めた人が、一覧まで探しに行かなくて済むようにする。
  $('taskDelete').hidden=!retry;$('taskDelete').onclick=()=>removeNote(job);
  action.className=done?'primary':stop||sending?'trash':'';
  action.textContent=job.extracting?t('中止'):job.videoError?t('選び直す'):done?t('ノートを開く'):sending?t('送信を中止'):stop?t('停止'):t('再試行');
  action.onclick=async()=>{
    action.disabled=true;
    try{
      if(job.extracting){
        await api('/jobs/'+job.id,'DELETE');
        selectedJob=job.id;
        trackUpload(null);
        refresh();
        return;
      }
      if(job.videoError){$('pick').click();return}
      if(done){$('audio').pause();await openNote(job);return}
      if(sending){await cancelUpload(job.id);return}
      await api('/jobs/'+job.id+(stop?'/stop':'/restart'),'POST');
      refresh();
    }catch(e){message(problem(e))}
    finally{action.disabled=false}
  };
}
async function cancelUpload(id){
  const xhr=uploads.get(id);
  if(!xhr)return;
  xhr.canceled=true;
  xhr.abort();
  if(tracked?.id===id)trackUpload(null);
  await discardUpload(id);
}
async function discardUpload(id){
  try{
    await api('/jobs/'+id,'DELETE');
  }catch(e){
    if(e.code!==404)message(t('送信は中止しました。ノート一覧に残っている場合は削除してください。'));
  }
  refresh();
}
// 送信中に画面が消えると、スマホは通信を止める。証明書のないページでは画面を消さない機能（Wake Lock）が使えないので、
// 真っ黒で無音の動画（20 秒）を再生して消えないようにする。押した直後に呼ぶ。loop や消音にすると、iPhone では効かない。
const blank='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AAAABUGaYBX1ARggBwAAAAVBmoAV9QEYIAcBGCAHARggBwEYIAcAAAAFQZqgFfUBGCAHARggBwEYIAcAAAAFQZrAFfUBGCAHARggBwEYIAcBGCAHAAAABUGa4BX1ARggBwEYIAcBGCAHARggBwAAAAVBmwAV9QEYIAcBGCAHARggBwEYIAcAAAAFQZsgFfUBGCAHARggBwEYIAcBGCAHAAAABUGbQBX1ARggBwEYIAcBGCAHARggBwAAAAVBm2AV9QEYIAcBGCAHARggBwEYIAcAAAAFQZuAFfUBGCAHARggBwEYIAcBGCAHAAAABUGboBX1ARggBwEYIAcBGCAHARggBwAAAAVBm8AV9QEYIAcBGCAHARggBwEYIAcAAAAFQZvgFfUBGCAHARggBwEYIAcAAAAFQZoAFfUBGCAHARggBwEYIAcBGCAHAAAABUGaIBX1ARggBwEYIAcBGCAHARggBwAAAAVBmkAV9QEYIAcBGCAHARggBwEYIAcAAAAFQZpgFfUBGCAHARggBwEYIAcBGCAHAAAABUGagBT1ARggBwEYIAcBGCAHARggBwAAAAVBmqAU9QEYIAcBGCAHARggBwEYIAcAAAAFQZrAFPUBGCAHARggBwEYIAcBGCAHAAAABUGa4BL1ARggBwEYIAcBGCAHARggBw==';
let blankVideo,awakeCount=0;
function keepAwake(){
  if(!away)return ()=>{};
  if(!blankVideo){
    blankVideo=document.createElement('video');
    blankVideo.id='awake';
    blankVideo.setAttribute('playsinline','');
    blankVideo.setAttribute('aria-hidden','true');
    blankVideo.disableRemotePlayback=true;
    blankVideo.src=URL.createObjectURL(new Blob([Uint8Array.from(atob(blank),c=>c.charCodeAt(0))],{type:'video/mp4'}));
    blankVideo.ontimeupdate=()=>{if(blankVideo.currentTime>15)blankVideo.currentTime=0};
    document.body.append(blankVideo);
    document.addEventListener('visibilitychange',()=>{if(awakeCount&&!document.hidden)blankVideo.play().catch(()=>{})});
  }
  awakeCount++;
  blankVideo.play().catch(()=>{});
  let held=true;
  return ()=>{if(held){held=false;if(!--awakeCount)blankVideo.pause()}};
}
// navigator.clipboard は、証明書のないページでは使えない。
async function copyText(text){
  if(navigator.clipboard)return navigator.clipboard.writeText(text);
  const area=document.createElement('textarea'),box=document.querySelector('dialog[open]')||document.body,back=document.activeElement;
  area.value=text;area.readOnly=true;area.className='copyArea';
  box.append(area);area.focus({preventScroll:true});area.setSelectionRange(0,text.length);
  const done=document.execCommand('copy');
  area.remove();back?.focus?.({preventScroll:true});
  if(!done)throw Error();
}
const tooLong=()=>t('このMacのメモリで一度に処理できるのは、約')+Math.floor(longest/3600)+t('時間までです。録音を分けてからお試しください。');
// 複数の録音は、同じ設定で 1 件ずつ送る。画面はすぐに空け、進み具合は一覧に出す。
async function sendBatch(files,options){
  let failed=0,skipped=0;
  for(const f of files){
    try{
      if(await sameNote(f)){skipped++;continue}
      const {id}=await api('/jobs','POST',JSON.stringify({name:f.name,size:f.size,...options}));
      if(!await send(id,f))failed++;
    }catch(e){failed++;message(f.name+t('：')+problem(e))}
  }
  if(skipped)message(t('インポート済みの録音を除外　')+skipped+t('件'));
  else if(!failed)message(files.length+t('件を受け付けました。'),true);
}
function send(id,f){
  return new Promise(resolve=>{
    const xhr=new XMLHttpRequest();
    xhr.open('PUT','./jobs/'+id);
    xhr.setRequestHeader('X-Voice','1');
    xhr.upload.onprogress=e=>{
      if(!e.lengthComputable)return;
      xhr.percent=Math.floor(100*e.loaded/e.total);
      if(tracked?.id===id)paintUpload({id,state:'uploading'});
    };
    xhr.onloadend=()=>{
      uploads.delete(id);
      if(xhr.status!==200)localAudio.dropOriginal(id);
      if(xhr.status!==200&&!xhr.canceled){
        if(tracked?.id===id)trackUpload(null);
        message((batch.length||tracked?.id!==id?f.name+t('：'):'')+(xhr.status===422?t('音声を読み取れません。再生できるか、長すぎないかを確認してください。'):
          xhr.status===413?tooLong():t('ファイルを送信できませんでした。接続を確認し、もう一度開始してください。')));
      }
      refresh();
      resolve(xhr.status===200);
    };
    localAudio.keepOriginal(id,f);
    uploads.set(id,xhr);
    if(tracked?.id===id)paintUpload({id,state:'uploading'});
    xhr.send(f);
    refresh();
  });
}
// 中身が同じ録音のノート。大きさが合うものがあるときだけ、中身を読んで比べる。
async function sameNote(f){
  const rows=(latest?.items||[]).filter(j=>!j.videoError&&(f.size===j.size||f.size===j.playbackBytes||j.extractedFingerprint&&!j.playbackBytes)&&(j.audioFingerprint||j.extractedFingerprint));
  if(!rows.length)return null;
  const mark=await audioFingerprint(f);
  return rows.find(j=>mark===j.audioFingerprint||mark===j.extractedFingerprint)||null;
}
async function start(event,again){
  if(tracked||!file||submitting||(attachment&&!attachment.rows))return;
  if(!batch.length&&Number.isFinite($('audio').duration)&&$('audio').duration>longest+0.1)return message(tooLong());
  const f=file,maxSpeakers=Number($('cap').value),corrector=$('corrector').value||null;
  submitting=true;
  const rest=keepAwake();
  let sending;
  renderDictionary();
  try{
    const same=!batch.length&&!again&&!meetingFiles.hasUnusable&&await sameNote(f);
    if(file!==f)return;
    if(same){
      askSame(same,()=>start(null,true));
      return;
    }
    await dictionaryReady;
    const terms=attachment?attachment.rows:($('useTerms').checked?savedTerms():[]);
    $('audio').pause();
    const options={terms,maxSpeakers,corrector,language:$('language').value};
    if(batch.length){const files=batch;reset();sending=sendBatch(files,options);return}
    meetingFiles.prepare();
    trackUpload({id:null,state:'ready'});
    const {id}=await api('/jobs','POST',JSON.stringify({name:f.name,size:f.size,...options}));
    tracked.id=id;
    if(meetingFiles.items.length&&!await meetingFiles.send(id))return;
    sending=send(id,f);
  }catch(e){trackUpload(null);message(problem(e))}
  finally{Promise.resolve(sending).finally(rest);submitting=false;renderDictionary();refresh()}
}
{
  // iPhone と iPad の「ファイル」は、種類を絞ると m4a などの録音まで選べなくすることがある。形式は選んだあとに確かめる。
  if(/iPhone|iPad/.test(navigator.userAgent)||/Macintosh/.test(navigator.userAgent)&&navigator.maxTouchPoints>1)
    for(const input of document.querySelectorAll('input[type=file]'))input.removeAttribute('accept');
  $('choose').onclick=()=>$('pick').click();
  $('language').value=savedLanguage();
  $('language').onchange=()=>{
    try{localStorage.setItem(speechKey,$('language').value)}catch{}
    renderDictionary();
  };
  $('cap').onchange=$('useTerms').onchange=renderDictionary;
  $('corrector').onchange=()=>{
    if(fetchChosen($('corrector')))return;
    correctorChosen=true;
    try{localStorage.setItem(correctorKey,$('corrector').value)}catch{}
    renderDictionary();
  };
  $('pick').onchange=e=>choose(e.target.files);
  setupPreview();
  $('nextFile').onclick=()=>$('pick').click();
  $('clear').onclick=()=>{reset();$('choose').focus()};
  $('start').onclick=start;
  $('list').addEventListener('click',event=>{
    if(event.defaultPrevented||event.target.closest('button,a,input,select,textarea,label'))return;
    const row=event.target.closest('.row.openable');
    if(!row)return;
    const selection=window.getSelection();
    if(selection&&!selection.isCollapsed&&row.contains(selection.anchorNode))return;
    row.querySelector('button.name')?.click();
  });
  window.ondragover=e=>{e.preventDefault();$('drop').classList.add('active')};
  window.ondragleave=e=>{if(!e.relatedTarget)$('drop').classList.remove('active')};
  window.ondrop=e=>{e.preventDefault();$('drop').classList.remove('active');if(!document.querySelector('dialog[open]')&&!meetingFiles.drop(e.dataTransfer.files))choose(e.dataTransfer.files)};
  for(let i=1;i<8;i++)$('cap').add(new Option(i+t('人'),i));
  setupMaterials();
  setupNotes();
  setupSearch();
  updateStart();
}
function clock(s){
  const d=new Date(s*1000);
  return d.getHours()+':'+String(d.getMinutes()).padStart(2,'0');
}
function node(tag,cls,text){
  const n=document.createElement(tag);n.className=cls;if(text)n.textContent=text;return n;
}
function button(title,icon,cls,fn){
  const b=node('button',cls);
  if(icon)b.innerHTML='<svg class="i" aria-hidden="true"><use href="#'+icon+'"/></svg>';
  b.append(title);
  b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){message(problem(e))}finally{b.disabled=false}};
  return b;
}
// 赤いボタンは、消える・使えなくなる操作だけ。足すだけの操作は add を付ける。
function confirmAction(title,subject,details,label,add=false){
  const box=$('deleteBox');
  if(box.open)return Promise.resolve(false);
  $('yes').className=add?'primary':'danger';
  $('confirmTitle').textContent=title;
  $('target').textContent=subject;
  $('explain').textContent=details;
  $('yes').textContent=label;
  return new Promise(resolve=>{
    let yes=false;
    $('yes').onclick=()=>{yes=true;box.close()};
    box.addEventListener('close',()=>resolve(yes),{once:true});
    box.showModal();
    $('cancel').focus();
  });
}
async function promptAction(title,subject,details,label,fn,add=false){
  if(!await confirmAction(title,subject,details,label,add))return false;
  try{await fn()}catch(e){message(problem(e))}
  refresh();
  return true;
}
const askSame=(same,fn)=>promptAction(t('インポート済みの録音です'),same.name,new Date(same.created*1000).toLocaleString(locale,{dateStyle:'medium',timeStyle:'short'}),t('インポート'),fn,true);
$('cancel').onclick=()=>$('deleteBox').close();
function save(name,data){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(data instanceof Blob?data:new Blob(['\uFEFF',data],{type:'text/plain;charset=utf-8'}));
  link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
}
const spell=minutes=>minutes<60?minutes+t('分'):Math.floor(minutes/60)+(minutes%60?t('時間')+minutes%60+t('分'):t('時間').trimEnd());
function completionParts(j){
  if(j.state==='queued'&&j.expected)return [t('処理の目安 約')+spell(Math.max(1,Math.round(j.expected/60)))];
  if(j.state!=='running')return [];
  if(!j.eta)return j.kind==='speech'||j.percent===0||j.percent==null?[t('終了時刻を計算中')]:[];
  const now=new Date(),remain=j.eta-now.getTime()/1000;
  if(remain<=0)return [t('終了時刻を再計算中')];
  const end=new Date(j.eta*1000),tomorrow=new Date(now);
  tomorrow.setDate(now.getDate()+1);
  const day=end.toDateString()===now.toDateString()?'':end.toDateString()===tomorrow.toDateString()?
    t('明日 '):(end.getMonth()+1)+'/'+end.getDate()+' ';
  const when=clock(j.eta)+(remain<60?':'+String(end.getSeconds()).padStart(2,'0'):'');
  const minutes=Math.round(remain/60);
  const left=remain<60?Math.ceil(remain)+t('秒'):spell(minutes);
  return [t('残り約')+left,day+when+t(' 終了予定')];
}
function completion(j){
  return completionParts(j).join(' ・ ');
}
function removeNote(j){
  // 確認を出したときの中身の印。そのあとで変わっていれば、消さない
  const seen=api('/jobs').then(r=>r.items.find(x=>x.id===j.id)?.mark,()=>j.mark);
  promptAction(t('ノートを削除しますか？'),j.name,t('音声・文字起こし・文書を削除。元のファイルは対象外'),t('削除'),async()=>{
    const mark=await seen;
    await api('/jobs/'+j.id,'DELETE',mark&&JSON.stringify({mark}));
    const xhr=uploads.get(j.id);if(xhr){xhr.canceled=true;xhr.abort()}
    selectedJob=j.id;
  });
}
function render(j,box){
  const path='/jobs/'+j.id,kind=j.kind==='minutes'?(say(j.reportTitle)||t('文書')):j.kind==='voices'?t('話者の分け直し'):j.kind==='redo'?t('再文字起こし'):t('文字起こし');
  const name=bareName(j.name);
  const eta=completion(j);
  const pinned=tracked?.id===j.id&&j.kind==='speech'&&!j.hasText;
  const tag=JSON.stringify([lang,j,pinned,uploads.get(j.id)?.percent,eta]);
  if(box.tag===tag)return;
  box.tag=tag;
  box.className='row '+j.state;
  const left=node('div','left'),buttons=node('div','controls');
  if(j.hasText&&j.state!=='deleting'){
    box.classList.add('openable');
    left.append(button(name,'','name',()=>openNote(j)));
  }else left.append(node('div','name',name));
  let state=labels()[j.state];
  if(j.state==='running')state=(say(j.stage)||t('起動中'))+'　'+(j.percent||0)+'%';
  if(j.videoError)state=t('音声を取り出せませんでした');
  if(j.extracting)state=t('動画から音声を抽出中');
  if(j.state==='queued')state=j.ahead?t('あと ')+j.ahead+t(' 件で開始'):t('まもなく開始');
  if(j.state==='uploading'&&uploads.get(j.id)?.percent) state+=' '+uploads.get(j.id).percent+'%';
  const doneTypes=j.state==='done'?[t('文字起こし'),...Object.values(j.outputs||{}).map(v=>say(v.name)||t('文書'))].join('・'):kind;
  if(j.kind==='speech'&&j.state==='running')state=speechStep(j)+(pinned||j.percent==null?'':'　'+j.percent+'%');
  const status=node('div','status '+j.state,(j.imported?t('インポート済み　'):'')+doneTypes+(j.state==='done'?'':'　'+state));
  if(eta&&!pinned){
    const forecast=node('span','eta');
    forecast.append(eta);status.append(forecast);
  }
  left.append(status);
  if(j.redo)status.append(node('span','uncorrected',t('再文字起こしの確認待ち')));
  if(j.state==='done'&&j.quality&&!j.quality.model)status.append(node('span','uncorrected',t('未校正')));
  if(!pinned&&j.state==='failed'){
    left.append(node('div','rowHelp',j.kind==='speech'?taskHint(j):(say(j.error)||'')+(['voices','redo'].includes(j.kind)?'':t('本文は保存済みです。ノートを開いて文書を作り直せます。'))));
  }
  if(j.state==='running'&&!pinned){
    const p=node('progress','');p.max=100;if(j.percent)p.value=j.percent;p.setAttribute('aria-label',kind);left.append(p);
  }
  const formatDate=s=>{const exp=new Date(s*1000);return (exp.getMonth()+1)+'/'+exp.getDate()+' '+clock(s)};
  const expiry=[j.audioExpires?t('音声 ')+formatDate(j.audioExpires):'',j.hasText&&j.expires?t('ノート ')+formatDate(j.expires):''].filter(Boolean).join(' ／ ');
  const made=new Date(j.created*1000),days=Math.round((new Date().setHours(0,0,0,0)-new Date(made).setHours(0,0,0,0))/864e5);
  const accepted=(days===0?t('今日'):days===1?t('昨日'):made.toLocaleDateString(locale,{year:made.getFullYear()===new Date().getFullYear()?undefined:'numeric',month:'short',day:'numeric'}))+' '+clock(j.created);
  const timing=accepted+(j.from?'　'+j.from:'')+(j.duration&&j.state!=='done'?t('　長さ ')+timestamp(j.duration):'')+(j.parts>1?'　'+j.parts+t('本の録音を結合'):'')+(expiry?t('　削除予定　')+expiry:'');
  left.append(node('div','info',timing));
  async function control(action){await api(path+'/'+action,'POST');refresh()}
  if(!pinned&&['queued','running'].includes(j.state)){
    buttons.append(button(t('停止'),'','trash',()=>control('stop')));
  }
  if(!j.videoError&&!pinned&&['stopped','failed'].includes(j.state)){
    buttons.append(button(t('再試行'),'','',()=>control('restart')));
  }
  if(j.state!=='deleting'){
    const remove=button('','delete','trash icon',()=>removeNote(j));
    if(j.duration&&j.state==='done')buttons.append(node('span','length',timestamp(j.duration)));
    remove.title=t('削除');remove.setAttribute('aria-label',name+' '+t('削除'));
    buttons.append(remove);
  }
  const prior=box.querySelector('.controls');
  if(prior && prior.textContent===buttons.textContent && prior.dataset.state===j.state&&prior.dataset.audio===String(j.hasAudio)&&prior.dataset.mark===j.mark&&prior.dataset.outputs===JSON.stringify(j.outputs||{})){
    box.replaceChild(left,box.firstChild);
  }else{
    buttons.dataset.state=j.state;buttons.dataset.mark=j.mark;buttons.dataset.outputs=JSON.stringify(j.outputs||{});buttons.dataset.audio=String(j.hasAudio);box.replaceChildren(left,buttons);
  }
}
// 保存期間・上限・使えるモデルは、サーバーの設定をそのまま表示する。
const correctorKey='local-transcribe-corrector';
function chooseDefaultCorrector(){
  correctorChosen=false;
  let saved=null;
  try{saved=localStorage.getItem(correctorKey)}catch{}
  // 前に選んだ AI が消えていたら、既定に戻す。
  $('corrector').value=saved===''||settings?.models.includes(saved)?saved:settings?.defaultModel||'';
}
const keepText=days=>days?days+t('日で消す'):t('消さない');
function showSettings(next){
  const tag=JSON.stringify(next);
  if(tag===settingsTag)return;
  settingsTag=tag;
  const prior=$('corrector').value;
  const oldModel=settings?.defaultModel;
  settings=next;
  if(next.dictionary&&next.dictionary!==dictVersion)loadDictionary();
  $('corrector').replaceChildren(new Option(t('使わない（Whisperのみ）'),''),...next.models.map(m=>new Option(m===next.defaultModel?m+t('（標準）'):m,m)),...moreOptions());
  if(correctorChosen&&(!prior||next.models.includes(prior)))$('corrector').value=prior;
  else chooseDefaultCorrector();
  $('correctorHint').hidden=!!next.models.length;
  $('correctorHint').textContent=next.models.length?'':t('Ollamaのモデルがありません。校正なしで文字起こしします。');
  showModels();
  if($('model').value===oldModel&&next.models.includes(next.defaultModel))$('model').value=next.defaultModel;
  renderDictionary();
}
// 消したノートは、行が閉じる動きで知らせる。
function leave(row){
  if(!row.offsetHeight||matchMedia('(prefers-reduced-motion:reduce)').matches)return row.remove();
  row.inert=true;row.removeAttribute('id');row.style.overflow='hidden';
  row.animate([{height:row.offsetHeight+'px',opacity:1},{opacity:0,offset:.5},{height:0,minHeight:0,paddingBlock:0,opacity:0}],{duration:340,easing:'cubic-bezier(.4,0,.2,1)'}).onfinish=()=>row.remove();
}
// ノートがあるときは、録音を入れる所を小さくして、一覧を近づける。開き直したときに動かないよう、覚えておく。
const notesKey='local-transcribe-has-notes';
try{$('drop').classList.toggle('compact',!!localStorage.getItem(notesKey))}catch{}
let latest;
function showUsage(usage){
  showCapacity(usage.availableBytes);
  const {running,waiting}=usage,busy=running||waiting;
  $('availability').textContent=waiting?t('順番待ちあり'):running?t('処理中'):t('すぐに開始できます');
  $('availability').className=busy?'busy':'free';
  $('counts').hidden=!busy;
  $('counts').textContent=t('処理中 ')+running+(waiting?t('件　順番待ち ')+waiting:'')+t('件');
}
// 登録を待っている端末。番号を見せ、相手の画面に入力してもらう。QR コードを読み取ったときは「許可」を押すだけ。
const answered=new Set();
let askingNow='';
function showAsking(rows=[]){
  const box=$('allowBox');
  if(askingNow&&!rows.some(r=>r.id===askingNow)){askingNow='';box.close()}  // ほかの画面で答えたか、期限が切れた
  const read=rows.find(r=>r.id===scanned);
  if(scanned&&!read)message(t('時間切れです。相手の画面でやり直してください。'));
  const next=!askingNow&&(read||rows.find(r=>!answered.has(r.id)));
  scanned='';
  if(!next)return;
  askingNow=next.id;
  $('allowName').textContent=next.name||t('名前のない端末');
  $('allowNumber').textContent=read?'':next.number;  // 読み取ったなら、見比べなくてよい
  $('allowHint').hidden=!!read;$('allowYes').hidden=!read;
  $('allowTitle').textContent=read?t('この端末を許可しますか？'):t('新しい端末の登録');
  $('allowNo').textContent=read?t('許可しない'):t('登録しない');
  box.showModal();
}
// AirDrop で届いた音声と同じ録音のノートがある。手で入れたときと同じ画面で聞く。
function showTwice(next,items){
  if(!next||document.querySelector('dialog[open]'))return;
  const same=items.find(j=>j.id===next.note),answer=on=>api('/auto','POST',JSON.stringify({action:'twice',id:next.id,on}));
  if(!same)return void answer(false).catch(()=>{});
  askSame(same,()=>answer(true)).then(yes=>{if(!yes)answer(false).catch(()=>{})});
}
// カードのいちばん大きな字。空き容量か、つながっていないこと。
function showRoom(box,free,all,none){
  box.classList.toggle('none',!free);
  if(!free)return box.replaceChildren(none);
  box.replaceChildren(node('small','',t('空き ')),free);
  if(all)box.append(node('small','',(lang==='en'?' / ':'／')+all));
}
function recorderStatus(r){
  if(r.problem)return [say(r.problem)];
  if(!r.here)return r.last?[t('最後の接続 ')+new Date(r.last*1000).toLocaleDateString(locale,{month:'numeric',day:'numeric'})]:[];
  if(r.all===null)return [t('録音を確認中')];
  if(r.done<r.all){
    if(r.joining)return [r.joining+t('本の録音を結合中')];
    return [t('インポート中 ')+(r.at||r.done+1)+(lang==='en'?' / ':'／')+r.all+t('件')+(r.percent==null?'':'　'+r.percent+'%')+(r.minutes?'　'+t('残り約')+spell(r.minutes):'')];
  }
  if(!r.total)return [t('録音なし')];
  const labels={done:t('インポート済み'),new:t('登録前の録音'),manual:t('手動インポート'),waiting:t('インポート待ち'),failed:t('読み取り不可'),short:t('3秒未満')};
  return Object.keys(labels).filter(k=>r.counts[k]).map(k=>recorderCount(labels[k],r.counts[k]));
}
// 登録済みのレコーダー。つながっているか、取り込みの進み、空き容量。押すと、中の録音と、取り込んだかどうかを見られる。
let pluggedFor='';
function showPlugged(rows){
  const now=JSON.stringify([lang,rows]),box=$('plugged');
  if(now===pluggedFor)return;
  pluggedFor=now;box.hidden=!rows.length;
  box.replaceChildren(...rows.map(r=>{
    const b=node('button','');
    b.className='device'+(r.here?'':' away');
    b.innerHTML='<span class="deviceName"><svg class="i" aria-hidden="true"><use href="#recorderIcon"/></svg><b></b><svg class="i go" aria-hidden="true"><use href="#chev"/></svg></span><span class="deviceLeft"></span><span class="deviceBar" aria-hidden="true"><i></i></span><span class="deviceNote"></span>';
    b.querySelector('.i').dataset.tip=t('ICレコーダー');b.querySelector('b').textContent=r.name;
    showRoom(b.querySelector('.deviceLeft'),r.here&&r.bytes&&readableSize(r.free),r.bytes&&readableSize(r.bytes),r.here?t('接続中'):t('未接続'));
    b.querySelector('.deviceBar i').style.width=r.here&&r.bytes?(1-r.free/r.bytes)*100+'%':0;
    b.querySelector('.deviceBar').classList.toggle('none',!r.here||!r.bytes);
    const note=b.querySelector('.deviceNote');
    note.replaceChildren(...recorderStatus(r).map(text=>node('small','',text)));
    note.classList.toggle('bad',!!r.problem);
    b.setAttribute('aria-haspopup','dialog');b.onclick=()=>showRecorder(r);
    return b;
  }));
}
// AirDrop で届いた曲。タグで見分け、まとめて 1 回だけ聞く。
function showMusic(songs){
  if(!songs?.length||document.querySelector('dialog[open]'))return;
  const answer=on=>api('/auto','POST',JSON.stringify({action:'music',ids:songs.map(s=>s.id),on}));
  const name=songs[0].name+(songs.length>1?t('　ほか')+(songs.length-1)+t('曲'):'');
  promptAction(t('音楽を文字起こししますか？'),name,t('キャンセルすると、「ダウンロード」にそのまま残る'),t('文字起こしする'),()=>answer(true),true).then(yes=>{if(!yes)answer(false).catch(()=>{})});
}
async function answerAsking(allow){
  const id=askingNow;
  if(!id)return;
  askingNow='';answered.add(id);$('allowBox').close();
  try{await api('/allow','POST',JSON.stringify({id,allow}))}
  catch(e){if(e.code!==404)answered.delete(id);message(e.code===404?t('時間切れです。相手の画面でやり直してください。'):problem(e))}
  refresh();
}
$('allowYes').onclick=()=>answerAsking(true);
$('allowNo').onclick=()=>answerAsking(false);
$('allowBox').addEventListener('cancel',e=>{e.preventDefault();answerAsking(false)});
// まだ登録していない端末。Mac に出た番号を入力してもらう。その間に QR コードで許可されても入れる。
let joining=false,joinTicket='';
function joined(){
  joinTicket='';
  try{sessionStorage.setItem(addedKey,'1');if(wanted)sessionStorage.setItem(wantedKey,wanted)}catch{}
  location.reload();
}
function joinEnds(text){
  joinTicket='';$('joinWays').hidden=true;$('joinAgain').hidden=false;$('joinOver').textContent=text;
}
const joinTexts=()=>({410:t('時間切れか、登録しないが選ばれました。'),423:t('番号を5回間違えました。10分たってからやり直してください。'),429:t('ほかの端末が登録を待っています。')});
async function join(){
  const box=$('joinBox'),field=$('joinNumber'),pause=ms=>new Promise(r=>setTimeout(r,ms));
  joining=true;
  if(!box.open)box.showModal();
  $('joinAgain').hidden=$('joinWays').hidden=true;$('joinState').textContent=$('joinOver').textContent='';field.value='';
  let ticket='';
  for(;;)try{
    const r=await api('/ask','POST',JSON.stringify(ticket?{ticket}:{}));
    if(ticket&&ticket!==joinTicket)return;  // 番号で入れたか、間違えすぎた
    $('joinOver').textContent='';
    if(r.added)return joined();
    if(r.ticket){ticket=joinTicket=r.ticket;$('joinQr').src=r.qr;$('joinWays').hidden=false;field.focus()}
    await pause(1500);
  }catch(e){
    if(ticket&&ticket!==joinTicket)return;
    if(joinTexts()[e.code])return joinEnds(joinTexts()[e.code]);
    $('joinOver').textContent=problem(e);await pause(3000);
  }
}
$('joinNumber').oninput=async e=>{
  const field=e.target,number=field.value=field.value.normalize('NFKC').replace(/\D/g,'').slice(0,4),ticket=joinTicket;
  if(number)$('joinState').textContent='';
  if(number.length<4||!ticket)return;
  field.readOnly=true;
  try{
    const r=await api('/ask','POST',JSON.stringify({ticket,number}));
    if(r.added)return joined();
    field.value='';$('joinState').textContent=t('番号が違います');
  }catch(e){
    if(ticket===joinTicket){if(joinTexts()[e.code])joinEnds(joinTexts()[e.code]);else{field.value='';$('joinState').textContent=problem(e)}}
  }
  field.readOnly=false;field.focus();
};
$('joinAgain').onclick=join;
$('joinBox').addEventListener('cancel',e=>e.preventDefault());
$('joinBox').addEventListener('close',()=>{$('joinBox').showModal();$('joinNumber').focus()});  // 登録するまで、この画面でできることは無い
async function refresh(){
  if(joining||$('endBox').open)return;
  if(loading){again=true;return}
  loading=true;
  try{
    const {items:rows,usage,settings:next,download}=latest=await api('/jobs');
    rows.forEach(hideLeaving);
    $('connection').textContent='';
    showAsking(latest.asking);
    showTwice(latest.twice?.[0],rows);
    showMusic(latest.music);
    showPlugged(latest.recorders||[]);
    longest=usage.longest||Infinity;
    showSettings(next);
    $('version').textContent=latest.version||'';
    showDownload(download);await showUpdate(latest.update);
    showUsage(usage);
    localAudio.prune(new Set(rows.map(j=>j.id)),uploads);
    syncUpload(rows);
    updateStart();
    if(!$('updatingBox').open)await syncNote(rows);
    if(wanted)openWanted(rows).catch(e=>message(problem(e)));
    $('none').hidden=rows.length>0;
    $('drop').classList.toggle('compact',rows.length>0);
    try{localStorage.setItem(notesKey,rows.length?'1':'')}catch{}
    const list=$('list');
    for(const child of [...list.children])if(!child.inert&&!rows.some(j=>j.id===child.id.slice(2)))leave(child);
    let spot=list.firstChild;
    rows.forEach(j=>{
      const el=$('j-'+j.id)||node('div','row');el.id='j-'+j.id;
      render(j,el);
      while(spot?.inert)spot=spot.nextSibling;
      if(el===spot)spot=spot.nextSibling;else list.insertBefore(el,spot);
    });
    filterNotes();
    updateSearch(rows);
    showSpace(rows);
  }catch(e){
    if(away&&e.code===401)return void join();
    $('connection').textContent=problem(e);
    $('availability').textContent=t('状況を確認できません');
    $('availability').className='unavailable';
    $('counts').textContent='';
  }finally{loading=false;if(again){again=false;refresh()}}
}

// ノートと音声が使っている容量。大きさは調べるのに手間がかかるので、一覧が変わったときだけ聞く。
let spaceFor='';
async function showSpace(rows){
  // 一覧が後からずれないよう、場所は一覧と同時に取る。初めての録音の処理中は、終わって画面が戻るまで出さない。
  const box=$('space');
  box.hidden=!rows.length||(box.hidden&&!$('taskPane').hidden);box.disabled=away;
  const now=JSON.stringify([lang,settings?.audioPlace,rows.map(j=>[j.id,j.state,j.hasAudio,j.audioLost,Object.keys(j.outputs||{}).length])]);
  if(now===spaceFor)return;
  spaceFor=now;
  try{
    const r=await api('/keep');
    if(spaceFor!==now)return;
    // ディスクの空きと合わせた全体に対する割合。上限は「自動削除」で見せる。
    const notes=Math.max(0,r.bytes-r.audioBytes),whole=r.bytes+r.free;
    $('spaceIcon').setAttribute('href',r.disk?'#diskIcon':'#pcIcon');
    $('spaceIcon').parentElement.dataset.tip=r.disk?t('外付けディスク'):t('内蔵ディスク');
    $('spaceName').textContent=r.disk||(away?local(lang==='en'?'Your Mac':'Mac'):t('このMac'));
    showRoom($('spaceLeft'),r.free&&readableSize(r.free),'',t('保存先が未接続'));
    [r.audioBytes,notes].forEach((size,k)=>{
      const part=$('spaceBar').children[k];
      part.className=size?'':'none';part.style.width=(whole?size/whole*100:0)+'%';
    });
    $('spaceAudio').textContent=t('音声')+' '+readableSize(r.audioBytes);
    $('spaceNotes').textContent=t('ノート')+' '+readableSize(notes);
    for(const [k,place] of [['spaceAudioPlace',r.audioPlace],['spaceNotesPlace',r.notePlace]])$(k).textContent=$(k).dataset.tip=place||'';
  }catch{spaceFor=''}
}

const dictionaryKey='local-transcribe-dictionary-v1';
// 辞書は Mac に 1 つだけ置く。スマホからの録音も、自動の取り込みも、同じものを使う。
let dictRows=[],dictVersion='',editVersion='';
const savedTerms=()=>dictRows;
function takeDictionary(r){
  dictRows=r.rows||[];dictVersion=r.version||'';paintRedoTerms();
  renderDictionary();
}
async function loadDictionary(){
  try{takeDictionary(await api('/dictionary'))}catch{settingsTag=''/* 次の更新で、もう一度読む。 */}
}
// 前の版では、辞書をブラウザごとに持っていた。残っていれば Mac の辞書に足す。
async function moveDictionary(){
  await loadDictionary();
  let old;
  try{
    old=JSON.parse(localStorage.getItem(dictionaryKey)||'[]').filter(r=>Array.isArray(r)&&r.length===2&&r.every(w=>typeof w==='string'));
  }catch{return}
  if(!old.length||!dictVersion)return;
  const wrongs=new Set(dictRows.map(r=>r[0]).filter(Boolean)),known=new Set(dictRows.map(r=>r.join('\n')));
  const extra=old.filter(r=>!known.has(r.join('\n'))&&!wrongs.has(r[0]));
  try{
    const rows=validateTerms([...dictRows,...extra]);
    if(extra.length)takeDictionary(await api('/dictionary','PUT',JSON.stringify({rows,version:dictVersion})));
    localStorage.removeItem(dictionaryKey);
  }catch(e){if(!e.code)message(t('このブラウザの辞書を、Macの辞書に移せませんでした。')+e.message)}
}
function suggest(text,english=false){
  const src=text.split('\n―――')[0].normalize('NFKC').replace(/^\[\d+:\d+:\d+\]/gm,'');
  const counts=new Map(), known=new Set(savedTerms().flat());
  const skip=/^(?:本日|今回|次回|来月|本年度|昨年度|今年度|皆さん|皆様|私たち|予定|場合|状況|関係|資料|必要|前日|実施|検討|確認|連絡|説明|報告|担当|質問|今後|事務局|お願い|担当者|皆様方|月曜日|火曜日|水曜日|木曜日|金曜日|土曜日|日曜日|午前|午後|一応|以上|以下|大変|非常|自分|基本的|具体的|最終的|何度|大丈夫|最後|時間|先週|今週|来週|一緒|問題|今年|来年|会社|会議|今日|現在|内容|部分|最初|一番|結構|少々|人間)$/;
  const tokens=src.match(/[A-Za-z][A-Za-z0-9_+.-]{1,35}(?:[一-龯々]{1,8})?|[ァ-ヺー]{3,22}(?:[一-龯々]{1,8})?|[一-龯々]{2,16}(?:[ァ-ヺー]{2,12})?/gu)||[];
  for(const raw of tokens){
    const word=raw.replace(/[.\-]+$/,'');
    if(word.length<2||skip.test(word)||known.has(word)||/^[〇一二三四五六七八九十百千万億年月日時分回第]+$/.test(word))continue;
    counts.set(word,1+(counts.get(word)||0));
  }
  const score=([w,n])=>Math.min(n,10)*2+Math.min(w.length,7)+(/[A-Za-zァ-ヺ]/.test(w)?3:0)+(/(?:会社|大学|研究所|委員会|協会|部長|課長|技術|装置|会議)/.test(w)?4:0);
  if(english)return englishTerms(src,known);
  return [...counts].filter(([w,n])=>n>1||w.length>2||/[A-Z]/.test(w)||src.includes(w+'さん')||src.includes(w+'氏'))
    .sort((a,b)=>score(b)-score(a)).slice(0,20);
}
// 英語では、固有名詞らしい語だけを候補にする。文頭だけ大文字の語は、小文字でも出てくれば除く。
function englishTerms(src,known){
  const counts=new Map();
  for(const [word] of src.matchAll(/\b[A-Za-z][A-Za-z0-9+.-]*[A-Za-z0-9]\b/g))counts.set(word,1+(counts.get(word)||0));
  const common=/^(?:I'?[a-z]*|The|This|That|These|Those|There|Then|And|But|So|Yes|No|OK|Okay|We|You|He|She|It|They|If|When|What|Where|Why|How|Who|Let|Please|Thanks|Thank|Well|Now|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|January|February|March|April|May|June|July|August|September|October|November|December)$/;
  return [...counts].filter(([w,n])=>/[A-Z]/.test(w)&&!known.has(w)&&!common.test(w)&&!counts.has(w.toLowerCase())&&(n>1||/[A-Z0-9]/.test(w.slice(1))))
    .sort((a,b)=>b[1]-a[1]).slice(0,20);
}
const speechKey='local-transcribe-speech-language';
function savedLanguage(){
  let saved;
  try{saved=localStorage.getItem(speechKey)}catch{}
  return ['ja','en'].includes(saved)?saved:lang;
}
function updateStart(){
  $('start').disabled=!!(file&&file.size>(availableBytes??Infinity))||!!tracked||submitting||!!(attachment&&!attachment.rows);
  $('language').disabled=$('cap').disabled=$('corrector').disabled=submitting||!!tracked;
  $('nextFile').disabled=submitting;
  meetingFiles.update();
}
function renderDictionary(){
  if(tracked){updateStart();return}
  const n=savedTerms().length;
  $('useSaved').hidden=!!attachment||n===0;
  $('savedCount').textContent=n+t('件');
  $('attachedName').hidden=!attachment;
  $('attachedName').className=attachment?.error?'error':'';
  $('attachedName').textContent=attachment?
    attachment.error||(attachment.rows?attachment.name+'　'+attachment.rows.length+t('件（今回のみ）'):t('辞書を読み込み中…')):'';
  $('editFile').hidden=!attachment?.rows;
  $('detachFile').hidden=!attachment;
  $('dictStatus').hidden=!attachment&&!n;
  $('attachFile').hidden=!!attachment&&!attachment.error;
  $('attachText').textContent=attachment||n?t('選ぶ'):t('なし');
  for(const key of ['attachFile','detachFile','editFile','clear'])$(key).disabled=submitting;
  updateStart();
}
function toTermsText(rows){
  return rows.map(([w,r])=>w?w+' → '+r:r).join('\n');
}
function validateTerms(rows){
  const clean=[],seen=new Set(),wrongSet=new Map();
  for(const [index,pair] of rows.entries()){
    const [wrong,right]=pair.map(v=>v.normalize('NFKC').trim());
    const fail=msg=>{throw new Error(lineNumber(index+1)+msg)};
    if(!right&&!wrong)continue;
    if(!right)fail(t('正しい表記を入力してください。'));
    if(right===wrong)fail(t('正しい表記と誤字が同じです。'));
    if([right,wrong].some(w=>w.length>40||/[#→⇒\p{C}\u2028\u2029]|->|=>/u.test(w)))fail(t('各欄は40文字以内。矢印や # は使えません。'));
    if(wrong&&wrongSet.has(wrong)){
      if(wrongSet.get(wrong)===right)continue;
      fail(t('同じ誤字に複数の表記があります。'));
    }
    if(wrong)wrongSet.set(wrong,right);
    if(!wrong&&seen.has(right))continue;
    seen.add(right);
    clean.push([wrong,right]);
  }
  if(clean.length>150||new TextEncoder().encode(toTermsText(clean)).length>16384)
    throw new Error(t('辞書は150行・16KBまでです。'));
  return clean;
}
function parseTerms(text){
  const rows=text.split(/\r\n?|\n/).map((line,i)=>{
    const s=line.normalize('NFKC').replace(/(^|\s)#.*$/u,'').trim();
    const parts=s.split(/→|->|=>|⇒|\t+/).map(part=>part.trim());
    if(parts.length===1)return ['',s];
    if(parts.length!==2||!parts[0]||!parts[1])throw new Error(lineNumber(i+1)+t('「誤字 → 正しい表記」の形にしてください。'));
    // 左右が同じ行は意味がないので読みとばす（terms.py と同じ扱い）。
    return parts[0]===parts[1]?['','']:parts;
  });
  const valid=validateTerms(rows);
  if(!valid.length)throw new Error(t('辞書に使える用語がありません。'));
  return valid;
}
async function readTerms(f){
  if(!/\.txt$/i.test(f.name))throw new Error(t('辞書は .txt を選んでください。'));
  if(f.size>65536)throw new Error(t('辞書ファイルが大きすぎます。64KB以内で選んでください。'));
  const bytes=await f.arrayBuffer();
  let text;
  try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}
  catch{throw new Error(t('辞書はUTF-8のテキストで保存してください。'))}
  return parseTerms(text);
}
async function attachDictionary(f){
  if(!f||submitting)return;
  const current={name:f.name};
  attachment=current;
  showOptions();
  renderDictionary();
  try{
    current.rows=await readTerms(f);
  }catch(e){
    current.error=e instanceof Error&&e.name==='Error'?e.message:t('辞書を読み込めませんでした。');
  }
  if(attachment===current)renderDictionary();
}
function editedTerms(){
  const rows=Array.from($('entries').children,row=>{
    const [right,wrong]=row.querySelectorAll('input');
    return [wrong.value,right.value];
  });
  $('dictError').textContent='';
  try{return validateTerms(rows)}
  catch(e){$('dictError').textContent=e.message;return null}
}
{
  renderDictionary();
  $('attachFile').onclick=()=>$('dictFile').click();
  $('dictFile').onchange=e=>{attachDictionary(e.target.files[0]);e.target.value=''};
  $('detachFile').onclick=()=>{attachment=null;showOptions();renderDictionary()};
  $('editFile').onclick=()=>openDictionary([],true);
  $('exportDict').onclick=()=>{
    const rows=editedTerms();
    if(!rows)return;
    if(!rows.length){$('dictError').textContent=t('用語を1件以上入力してください。');return}
    save(t('用語.txt'),toTermsText(rows)+'\n');
  };
  $('dictionary').onclick=()=>openDictionary([]);
  $('entries').oninput=()=>{updateTermCount();$('dictError').textContent=''};
  $('addTerm').onclick=()=>{
    const blank=[...$('entries').children].find(row=>![...row.querySelectorAll('input')].some(i=>i.value.trim()));
    if(blank)blank.querySelector('input').focus();
    else entry('','',true);
  };
  $('addAll').onclick=()=>{
    const words=Array.from($('terms').children,b=>b.dataset.word);
    const rows=words.map(word=>entry('',word,false));
    $('entries').prepend(...rows);
    $('entries').scrollTop=0;
    $('terms').replaceChildren();updateTermCount();
    $('candidates').hidden=true;
    $('saveDict').focus({preventScroll:true});
  };
  $('closeDict').onclick=$('cancelDict').onclick=()=>$('glossary').close();
  $('glossary').onclose=()=>{
    if(!$('glossary').open){$('entries').replaceChildren();$('terms').replaceChildren()}
  };
  $('saveDict').onclick=async()=>{
    const rows=editedTerms();
    if(!rows)return;
    if(editingFile){
      if(!rows.length){$('dictError').textContent=t('辞書を使わない場合は「外す」を押してください。');return}
      attachment.rows=rows;
      renderDictionary();
      $('glossary').close();
      return;
    }
    $('saveDict').disabled=true;
    try{takeDictionary(await api('/dictionary','PUT',JSON.stringify({rows,version:editVersion})))}
    catch(e){
      $('dictError').textContent=e.code===409?t('別の画面で辞書が変わりました。「TXTで保存」で控えてから、開き直してください。'):t('辞書を保存できません。「TXTで保存」をお使いください。');
      return;
    }finally{$('saveDict').disabled=false}
    $('glossary').close();
    if($('reader').open&&!$('reader').classList.contains('picking')){
      $('audioNote').textContent=t('辞書を保存しました。次回から使われます。');
    }
  };
}
function updateTermCount(){
  const rows=[...$('entries').children];
  const count=rows.filter(r=>r.querySelector('.correct').value.trim()).length;
  $('dictCount').textContent=count?count+t('件'):'';
  $('replaceHint').hidden=!rows.some(r=>r.querySelector('.misspelling').value.trim());
}
function entry(wrong,right,focus){
  const row=node('div','entry');
  for(const [cls,label,value,example] of [
    ['correct',t('正しい表記'),right,t('例　議事録')],
    ['misspelling',t('誤変換（任意）'),wrong,t('例　議事六')]
  ]){
    const input=node('input',cls);input.value=value;input.maxLength=40;
    input.placeholder=right||wrong?(cls==='correct'?t('用語を入力'):''):example;
    if(cls==='misspelling')row.querySelector('.correct').oninput=e=>{
      input.placeholder=e.target.value.trim()?'':example;
    };
    input.autocomplete='off';input.setAttribute('aria-label',label);
    if(cls==='misspelling'){
      const arrow=node('span','correctArrow');
      arrow.innerHTML='<svg class="i" aria-hidden="true"><use href="#backArrow"/></svg>';
      row.append(arrow);
    }
    row.append(input);
  }
  const trash=button('','delete','trash',()=>{
    const next=row.nextElementSibling||row.previousElementSibling;
    row.remove();updateTermCount();$('dictError').textContent='';
    (next?.querySelector('input')||$('addTerm')).focus();
  });
  trash.setAttribute('aria-label',t('この行を削除'));row.append(trash);
  if(focus){$('entries').prepend(row);row.firstChild.focus();updateTermCount()}
  else $('entries').append(row);
  return row;
}
function openDictionary(candidates,forFile=false){
  editingFile=forFile;editVersion=dictVersion;
  $('dictHeading').textContent=forFile?t('今回の辞書'):t('用語辞書');
  $('dictHint').textContent=forFile?
    t('今回の音声のみ。元のファイルは変更しません。'):
    t('次の文字起こしから、すべての録音に適用');
  $('saveDict').textContent=forFile?t('今回のみ適用'):t('辞書を保存');
  $('dictError').textContent='';
  $('terms').replaceChildren();$('entries').replaceChildren();
  const rows=forFile?attachment.rows:savedTerms();rows.forEach(([w,r])=>entry(w,r,false));
  const known=new Set(rows.flat());
  for(const [word,count] of candidates){
    if(known.has(word))continue;
    const add=button('＋ '+word+(count>1?t('（')+count+t('回）'):''),'','term',()=>{
      entry('',word,true);add.remove();$('candidates').hidden=!$('terms').childElementCount;
    });
    add.dataset.word=word;
    $('terms').append(add);
  }
  $('candidates').hidden=!$('terms').childElementCount;
  if(!rows.length&&$('candidates').hidden)entry('','',false);
  updateTermCount();
  $('glossary').showModal();
  $('entries').scrollTop=$('terms').scrollTop=0;
}

// The preview reads the selected file directly. Keep long recordings streamable.
// スマホで開いたときだけ違う文。
function awayTexts(){
  $('dropTitle').textContent=t('録音・動画を送る');
  $('speechPrivacy').querySelector('b').textContent=t('Macの中だけで処理');
  $('speechPrivacy').querySelector('small').textContent=t('通信は暗号化');
  $('reportRoute').querySelector('b').textContent=t('Macの中だけで処理');
}
let envelope;
function resetPreview(){
  envelope=null;
  $('previewPlayer').hidden=false;
  $('previewError').hidden=true;
  $('previewPlay').disabled=$('seek').disabled=true;
  $('seek').value=0;
  $('elapsed').textContent='0:00';
  $('duration').textContent='–:––';
  $('previewSpeed').value='1';
  $('seek').parentElement.classList.remove('hasWave');
  $('previewPlay').setAttribute('aria-label',t('再生'));
  $('previewPlay').querySelector('use').setAttribute('href','#go');
}
async function analyzePreview(source,duration){
  if(!source||source.size>32*1024*1024||duration>600||!window.OfflineAudioContext)return;
  try{
    const context=new OfflineAudioContext(1,1,12000);
    const bytes=await source.arrayBuffer();
    if(file!==source)return;
    const decoded=await context.decodeAudioData(bytes);
    if(file!==source)return;
    const samples=decoded.getChannelData(0),peaks=new Float32Array(1024);
    for(let i=0;i<samples.length;i++){
      const slot=Math.floor(i*peaks.length/samples.length);
      peaks[slot]=Math.max(peaks[slot],Math.abs(samples[i]));
    }
    const max=Math.max(...peaks)||1;
    envelope=peaks.map(value=>Math.sqrt(value/max));
    $('seek').parentElement.classList.add('hasWave');
    paintWave();
  }catch{/* The normal seek bar still works when Web Audio cannot decode a file. */}
}
function paintWave(){
  const canvas=$('wave');
  if(!envelope||!canvas.clientWidth)return;
  const w=canvas.clientWidth,h=canvas.clientHeight,dpr=window.devicePixelRatio||1;
  const ctx=canvas.getContext('2d');
  canvas.width=w*dpr;canvas.height=h*dpr;ctx.scale(dpr,dpr);
  const count=Math.max(1,Math.floor(w/6)),step=w/count;
  const progress=$('seek').value/$('seek').max,css=getComputedStyle(canvas);
  // 聞いた所まで蛍光ペンを引く。
  ctx.fillStyle=css.getPropertyValue('--pen');ctx.globalAlpha=matchMedia('(prefers-color-scheme:dark)').matches?.35:1;ctx.fillRect(0,0,w*progress,h);
  ctx.globalAlpha=1;ctx.strokeStyle=css.color;
  for(let i=0;i<count;i++){
    const from=Math.floor(i*envelope.length/count),to=Math.floor((i+1)*envelope.length/count);
    let v=0;
    for(let j=from;j<to;j++)v=Math.max(v,envelope[j]);
    const length=2+v*(h-6);
    ctx.lineWidth=3;ctx.lineCap='round';
    ctx.beginPath();ctx.moveTo((i+.5)*step,(h-length)/2);ctx.lineTo((i+.5)*step,(h+length)/2);ctx.stroke();
  }
}
function setupPreview(){
  const audio=$('audio'),play=$('previewPlay'),seek=$('seek'),mute=$('mute');
  function position(){
    seek.value=audio.currentTime;
    $('elapsed').textContent=timestamp(audio.currentTime);
    seek.setAttribute('aria-valuetext',$('elapsed').textContent+' / '+$('duration').textContent);
    paintWave();
  }
  function showPlayback(){
    play.querySelector('use').setAttribute('href',audio.paused?'#go':'#pauseIcon');
    play.setAttribute('aria-label',audio.paused?t('再生'):t('一時停止'));
  }
  audio.onloadedmetadata=()=>{
    if(!file)return;
    play.disabled=false;
    audio.playbackRate=Number($('previewSpeed').value);
    if(Number.isFinite(audio.duration)&&audio.duration>0){
      seek.max=audio.duration;
      seek.disabled=false;
      $('duration').textContent=timestamp(audio.duration);
      position();analyzePreview(file,audio.duration);
    }
  };
  audio.onerror=()=>{
    if(!file||batch.length)return;
    $('previewPlayer').hidden=true;
    $('previewError').hidden=false;
  };
  audio.onplay=audio.onpause=audio.onended=showPlayback;
  audio.ontimeupdate=position;
  play.onclick=async()=>{
    if(!audio.paused)return audio.pause();
    try{await audio.play()}catch(e){if(e.name!=='AbortError')audio.onerror()}
  };
  seek.oninput=()=>{audio.currentTime=Number(seek.value);position()};
  seek.onkeydown=e=>{
    if(!['ArrowRight','ArrowLeft'].includes(e.key))return;
    e.preventDefault();
    audio.currentTime=Math.min(audio.duration,Math.max(0,audio.currentTime+(e.key==='ArrowRight'?5:-5)));
    position();
  };
  mute.onclick=()=>{
    audio.muted=!audio.muted;
    mute.querySelector('use').setAttribute('href',audio.muted?'#speakerOff':'#speakerOn');
    mute.setAttribute('aria-label',audio.muted?t('消音を解除'):t('消音'));
  };
  $('previewSpeed').onchange=e=>{audio.playbackRate=Number(e.target.value)};
  if(window.ResizeObserver)new ResizeObserver(paintWave).observe($('wave'));
}
$('quitGroup').hidden=away;
$('quit').onclick=()=>promptAction(t('HereScribeを終了しますか？'),'',t('スマホ・PCからも使用不可。処理中の録音は、次に開いたときに始めから'),t('終了'),async()=>{
  await api('/quit','POST');
  document.title=t('終了しました');
  $('endBox').showModal();
});
$('endBox').oncancel=e=>e.preventDefault();
if(away){
  $('remoteOpen').hidden=true;
  awayTexts();
}else{
  let timer,devicesNow=0,seen=0,qr=false,adding=false,drawn='';
  const day=t=>new Date(t*1000).toLocaleDateString(locale,{month:'short',day:'numeric'})+' '+clock(t);
  const devices=list=>{
    $('remoteList').hidden=!list.length||qr;
    const rows=list.map(d=>[d.id,d.name||t('名前のない端末'),d.active?t('接続中'):d.seen?t('最後に使用 ')+day(d.seen):t('未使用'),d.active]);
    if(JSON.stringify(rows)===drawn)return;  // 押そうとしているボタンを作り直さない
    drawn=JSON.stringify(rows);
    $('remoteList').replaceChildren(...rows.map(([id,name,note,active])=>{
      const row=document.createElement('li'),text=document.createElement('div'),title=document.createElement('b'),small=document.createElement('small'),button=document.createElement('button');
      title.textContent=name;small.textContent=note;row.classList.toggle('active',active);
      button.className='trash';button.textContent=t('解除');button.setAttribute('aria-label',name+t('を解除'));
      button.onclick=()=>promptAction(t('この端末を解除しますか？'),name,t('この端末からは使用不可。使うには再登録'),t('解除'),async()=>{await act('remove',id);seen=Infinity;show()});
      text.append(title,small);row.append(text,button);
      return row;
    }));
  };
  const box=$('remoteBox');
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/remote');
      if(!box.open)return;
      if(qr)refresh();  // 読み取った端末の番号を、すぐに出す
      const on=r.phase==='on',off=r.phase==='off',missing=r.phase==='missing',page={app:t('Tailscaleを開く'),approve:t('管理画面を開く'),dns:t('管理画面を開く'),enable:t('管理画面を開く')}[r.phase];
      if(qr&&(!on||r.devices>seen)){qr=false;$('remoteQr').removeAttribute('src')}
      if(on&&adding)return addDevice(r);  // つながったので、続けて QR コードを出す
      $('remoteState').textContent=say(r.problem)||(off||on?'':t('準備しています。'));
      $('remoteTitle').textContent=qr?t('端末を追加'):t('スマホ・PC');
      $('remoteAudio').hidden=!on||qr;
      if(on&&!qr)api('/place').then(p=>{$('remoteAudio').textContent=t('送った音声の保存先　')+p.path}).catch(()=>{$('remoteAudio').hidden=true});
      $('remoteOff').hidden=off||missing||qr;
      devicesNow=r.devices;
      $('remoteOff').textContent=devicesNow?t('すべて解除してオフ'):t('オフにする');
      $('remotePage').hidden=!page;
      $('remotePage').textContent=page||'';
      devices(r.list||[]);
      $('remoteKey').hidden=!(on||off)||qr;
      $('remoteQr').hidden=$('remoteHelp').hidden=!qr;
      $('remoteAddress').textContent=r.address||'';$('remoteSpare').textContent=r.spare||'';
    }catch(e){
      // 受け渡しが止まっていれば、読み取っても開けない。
      qr=false;
      for(const id of ['remoteQr','remoteHelp'])$(id).hidden=true;
      $('remoteState').textContent=problem(e);
    }
    if(box.open)timer=setTimeout(show,1500);
  };
  const act=async(action,id)=>{
    try{return await api('/remote','POST',JSON.stringify({action,id}))}
    catch(e){message(problem(e))}
  };
  $('remoteOpen').onclick=async()=>{
    seen=Infinity;box.showModal();await show();
  };
  $('remotePage').onclick=()=>act('page');
  $('remoteOff').onclick=()=>{
    const off=async()=>{await act('off');qr=adding=false;show()};
    if(!devicesNow)return off();
    promptAction(t('すべて解除してオフにしますか？'),'',t('どの端末からも使用不可。使うには再登録'),t('オフにする'),off);
  };
  const addDevice=async now=>{
    adding=false;
    const made=await act('qr');
    if(!box.open)return;
    qr=!!made;seen=now.devices;
    if(made)$('remoteQr').src=made.qr;
    show();
  };
  $('remoteKey').onclick=async()=>{
    const now=await api('/remote').catch(()=>null);
    if(!now)return;
    if(now.phase==='on')return addDevice(now);
    adding=!!await act('on');  // まだつないでいなければ、先につなぐ
    show();
  };
  $('remoteClose').onclick=()=>{if(qr){qr=false;show()}else box.close()};
  box.onclose=()=>{clearTimeout(timer);qr=adding=false;$('remoteQr').removeAttribute('src')};
}
// 場所は、Finder と同じ名前で上から順に並べる。長いときは途中を省く。
// 正確な場所。短い名前だけでは、どこか分からないことがある。
const showPath=(id,path)=>{$(id).textContent=path||'';$(id).hidden=!path};
const placeName=(parts=[])=>(parts.length>3?[parts[0],'…',parts.at(-1)]:parts).map((p,i)=>i?p:t(p)).join(' › ');
// 新しい版の知らせ。入れ替えの間は受付が止まるので、続きの画面は、開き直したものが出す。
const updatePhase=u=>({downloading:t('更新をダウンロード中')+' '+u.percent+'%',preparing:t('更新を準備中'),waiting:t('文字起こしが終わりしだい更新'),switching:t('更新中')})[u.phase]||'';
async function showUpdate(u){
  $('updateLine').hidden=!u;
  if(!u)return;
  const busy=updatePhase(u),bar=$('updateLine').querySelector('progress');
  $('updateLineName').textContent=busy||t('新しい版')+' '+u.here+' → '+u.version;
  $('updateNow').hidden=$('updateSkip').hidden=!!busy;bar.hidden=!busy;
  if(u.phase==='downloading')bar.value=u.percent;else bar.removeAttribute('value');
  $('updateNow').onclick=()=>startUpdate(u.page);
  if(u.phase==='waiting'&&note?.dirty.size)await note.flush();
  if(u.phase==='switching'&&!$('updatingBox').open){
    if(note&&!await closeNote(true))return;
    for(const d of document.querySelectorAll('dialog[open]'))d.close();
    $('updatingBox').showModal();
  }
}
async function startUpdate(page){
  if(page)return window.open(page,'_blank','noreferrer');
  if(note&&(note.reshaping||!await note.flush()))return;
  try{await api('/update','POST',JSON.stringify({action:'install'}))}catch(e){if(e.code!==409)message(problem(e))}
  refresh();
}
function setupUpdate(){
  const box=$('updateBox');
  let timer;
  const show=async r=>{
    clearTimeout(timer);
    try{
      r=r||await api('/update');
      const busy=updatePhase(r),checking=r.phase==='checking',notes=r.new?.notes?.[lang]||[];
      $('updateProblem').textContent=say(r.problem);
      $('updateHere').textContent=r.version;$('updateNewRow').hidden=!r.new;$('updateNew').textContent=r.new?.version||'';
      $('updateAuto').checked=r.auto;
      $('updateNotes').hidden=!notes.length;$('updateNotes').querySelector('ul').replaceChildren(...notes.map(x=>node('li','',x)));
      $('updateDo').disabled=!!busy||checking;
      $('updateDo').textContent=busy||(checking?t('確認中'):r.new?t('更新'):r.looked&&asked&&!r.problem?t('最新です'):t('今すぐ確認'));
      $('updateDo').onclick=()=>{if(r.new){startUpdate(r.page).then(()=>show())}else{asked=true;act({action:'check'})}};
    }catch(e){$('updateProblem').textContent=problem(e)}
    if(box.open)timer=setTimeout(show,1500);
  };
  let asked=false;
  const act=async data=>{try{show(await api('/update','POST',JSON.stringify(data)))}catch(e){message(problem(e))}};
  $('updateOpen').onclick=()=>{asked=false;box.showModal();show()};
  $('updateClose').onclick=()=>box.close();
  box.onclose=()=>clearTimeout(timer);
  $('updateAuto').onchange=e=>act({action:'auto',on:e.target.checked});
  $('updateSkip').onclick=()=>{$('updateLine').hidden=true;act({action:'skip'})};
}
// 音声の保存先。選ぶ画面は Mac に出る。
function setupAudio(){
  const box=$('audioBox');
  let timer;
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/place');
      $('audioProblem').textContent=[say(r.problem),...(r.changed||[])].filter(Boolean).join(' ・ ');
      $('audioOn').checked=!!r.folder;$('audioChoose').hidden=$('audioShow').hidden=!r.folder;
      $('audioFolder').textContent=placeName(r.shown.slice(0,-2));showPath('audioFolderPath',r.path);  // 選んだフォルダ。中に作ったものは下に出る
      [$('audioFirst').textContent='',$('audioThen').textContent='']=r.made||[];
      $('audioRules').hidden=!r.folder;
      $('audioMoving').textContent=r.waiting?t('移動中　残り')+r.waiting+t('件'):'';
    }catch(e){$('audioProblem').textContent=problem(e)}
    if(box.open)timer=setTimeout(show,1500);
  };
  const act=async action=>{
    try{await api('/place','POST',JSON.stringify({action}))}
    catch(e){if(e.code!==409)message(problem(e))}
    show();
  };
  box.addEventListener('close',()=>{spaceFor='';refresh()});  // 置く場所が変われば、空きも変わる
  $('audioOpen').onclick=()=>{box.showModal();show()};
  $('audioClose').onclick=()=>box.close();
  box.onclose=()=>{clearTimeout(timer);spaceFor=''};  // 空きは置き場所で変わる
  $('audioChoose').onclick=()=>act('choose');$('audioShow').onclick=()=>act('open');
  // オンにすると、フォルダを選ぶ画面が Mac に出る。選ばなければ、オフに戻る。
  $('audioOn').onchange=e=>act(e.target.checked?'choose':'clear');
}
// 自動削除。短くして、すぐに消えるものがあるときは、数を見せて確かめる。
function setupKeep(){
  const box=$('keepBox'),audio=$('keepAudio'),result=$('keepResult'),limit=$('keepLimit'),percent=$('keepPercent'),selects=[audio,result,limit,percent];
  const GB=1e9;
  const fill=(select,value,list,text)=>{
    const choices=[...new Set([...list,value])].sort((a,b)=>a-b);
    select.replaceChildren(...choices.map(d=>new Option(text(d),d)));
    select.value=value;
  };
  const show=async()=>{
    try{
      const r=await api('/keep'),days=[0,30,90,180,365];
      fill(audio,r.audio,days,keepText);fill(result,r.result,days,keepText);
      fill(limit,r.limit,[0,10,50,100,200,500,1000],n=>n?readableSize(n*GB):t('なし'));
      fill(percent,r.percent,[50,60,70,80,90,100],n=>n+'%');
      $('keepPercentRow').hidden=!r.limit;
      // 上限があれば上限に対して、なければディスクの空きと合わせた全体に対して、使った割合を出す。
      const whole=r.limit?r.limit*GB:r.audioBytes+r.free,part=whole?r.audioBytes/whole*100:0;
      $('keepAudioUsed').textContent=readableSize(r.audioBytes)+(r.limit?' / '+readableSize(whole):'');
      $('keepPercentUsed').textContent=(part&&part<1?'<1':Math.round(part))+'%';
      $('keepMeter').firstElementChild.style.width=Math.min(100,part)+'%';
      $('keepMeter').lastElementChild.style.left=r.percent+'%';$('keepMeter').lastElementChild.hidden=!r.limit;
      $('keepMeter').setAttribute('aria-label',t('音声の使用量'));
      $('keepFree').textContent=r.free?t('空き ')+readableSize(r.free):t('保存先が未接続');
      $('keepRule').textContent=r.limit?readableSize(whole*r.percent/100)+t('を超えたら、古い順に削除。文字起こし前の音声は対象外'):t('受付日から。動画から取り出した音声も対象');
      $('keepUsed').textContent=t('ノートを含む全体 ')+readableSize(r.bytes);
    }catch(e){$('keepUsed').textContent=problem(e)}
  };
  const change=async()=>{
    const [a,n,l,p]=selects.map(s=>Number(s.value));
    const send=(trial,agreed)=>api('/keep','POST',JSON.stringify({audio:a,result:n,limit:l,percent:p,trial,agreed}));
    try{
      const gone=await send(true);
      if(gone.notes||gone.audio){
        const yes=await confirmAction(t('いま消えるものがあります'),[gone.notes?t('ノート ')+gone.notes+t('件'):'',gone.audio?t('音声 ')+gone.audio+t('件'):''].filter(Boolean).join(' ・ '),
          t('決まりに当てはまるもの。変更と同時に削除、復元は不可'),t('変えて消す'));
        if(!yes)return show();
      }
      await send(false,gone);
    }catch(e){message(problem(e))}
    await show();refresh();
  };
  for(const s of selects)s.onchange=change;
  $('keepOpen').onclick=$('space').onclick=async()=>{
    $('keepPlaceNow').textContent=await api('/place').then(r=>r.path).catch(()=>'');
    await show();box.showModal();
  };
  $('keepClose').onclick=()=>box.close();
  // 容量を見て足りないと思ったら、その場で外付けのディスクなどに移せるように。
  $('keepPlace').onclick=()=>{box.close();$('audioOpen').click()};
}
if(away){
  for(const id of ['flowOpen','audioOpen','folderOpen','llmOpen','keepOpen','backupOpen','wholeOpen'])$(id).hidden=true;
  $('loginRow').hidden=$('loginHint').hidden=$('iconRow').hidden=$('iconGroup').hidden=$('updateGroup').hidden=true;
  for(const title of $('menu').querySelectorAll('h3:not(.last)'))title.hidden=true;  // 残るのは用語辞書だけ
}
else{setupAuto();setupLlm();setupMail();setupAudio();setupKeep();setupBackup();setupSounds();setupWhole();setupUpdate()}
// スマホでは、URL を打たずに開けるよう、ホーム画面にアイコンを置いてもらう。
// iPhone のアイコンは Safari と別の入れ物で開くので、登録を引き継ぐ鍵を、追加する間だけ URL に付ける。
function homeSteps(){
  // 文で説明せず、ブラウザに出る絵と名前をそのまま並べる。最初のボタンの場所は Safari の版で違う。
  // 27 からはアドレス欄の左の「≡」、26 は右の「…」、それより前は下の中央の共有ボタン。
  const agent=navigator.userAgent,android=/Android/.test(agent),safari=android||/CriOS|FxiOS|EdgiOS/.test(agent)?0:Number(agent.match(/Version\/(\d+)/)?.[1]||0);
  const first=android?['menuDots',t('ブラウザのメニュー')]:safari>=27?['pageMenu',t('下のボタンを押す')]:safari>=26?['dots',t('下のボタンを押す')]:['share',t('共有')];
  const steps=[first,...safari>=26?[['share',t('共有')]]:[],['addIcon',t('ホーム画面に追加'),android?'':t('なければ「もっと見る」の中')],['',t('できたアイコンを開く')]];
  $('homeSteps').replaceChildren(...steps.map(([icon,name,more])=>{
    const row=node('li',''),text=node('div','');
    row.innerHTML=icon?'<span class="tile"><svg class="i"><use href="#'+icon+'"/></svg></span>':'<img src="./icon.png" alt="">';
    text.append(node('b','',name));if(more)text.append(node('small','',more));
    row.append(text);return row;
  }));
  $('homePoint').hidden=!safari;$('homePoint').style.left=safari>=27?'29.300%':safari>=26?'87%':'50%';
  $('homeOther').hidden=safari<26;
}
if(away&&matchMedia('(pointer:coarse)').matches&&!navigator.standalone&&!matchMedia('(display-mode:standalone)').matches){
  const box=$('homeBox'),open=async()=>{
    try{
      const {key}=await api('/home','POST');
      history.replaceState(null,'','./#'+key);homeSteps();box.showModal();
    }catch(e){message(problem(e))}
  };
  $('iconGroup').hidden=$('homeOpen').hidden=false;$('homeOpen').onclick=open;
  $('homeClose').onclick=()=>box.close();
  box.addEventListener('close',()=>history.replaceState(null,'','./'));
  try{if(sessionStorage.getItem(addedKey)){sessionStorage.removeItem(addedKey);open()}}catch{}  // 登録した直後
}
// 設定。どの行にも今の値を出し、詳細は同じ場所に重ねて開く。
{
  const menu=$('menu'),details=[...document.querySelectorAll('dialog.panel')].filter(d=>d!==menu);
  const days=n=>n?n+t('日'):t('消さない');
  const put=(id,text)=>{$(id).textContent=text};
  // 今の値。届いたものを控え、表示言語を替えたときは、読み直さずに書き直す。
  const got={},write={
    '/remote':r=>put('nowRemote',!r?'':r.phase==='on'?(r.devices?r.devices+t('台'):t('未登録')):['off','missing'].includes(r.phase)?t('オフ'):r.phase==='starting'?t('準備中'):t('要確認')),
    '/auto':r=>{
      if(!r)return;
      const bad=k=>r.problems?.[k]?t('要確認'):'';
      showFlow(r);
      put('nowFolder',bad('folder')||(r.folder?placeName(r.folderShown):t('オフ')));
    },
    '/place':r=>put('nowAudio',!r?'':(r.problem?t('要確認')+'　':'')+r.path),
    '/update':r=>put('nowUpdate',!r?'':r.new?t('新しい版あり'):r.version),
    '/mail':r=>put('nowMail',!r?'':r.problem?t('要確認'):r.on?r.to:t('オフ')),
    '/keep':r=>{
      if(!r)return put('nowKeep','');
      const sound=[r.audio?days(r.audio):'',r.limit?readableSize(r.limit*1e9):''].filter(Boolean).join(t('か'))||t('消さない');
      put('nowKeep',r.audio===r.result&&!r.limit?days(r.audio):t('音声')+' '+sound+t('、')+t('ノート')+' '+days(r.result));
    },
  };
  // デスクトップのアイコン。Finder などで消されていることがあるので、設定を開くたびに確かめる。
  if(!away){
    const wrong=text=>{$('iconProblem').textContent=text;$('iconProblem').hidden=!text};
    write['/icon']=r=>{if(r)$('iconOn').checked=r.on};
    write['/login']=r=>{if(r)$('loginOn').checked=r.on};
    const bind=(id,path,why)=>{
      $(id).onchange=async e=>{
        e.target.disabled=true;wrong('');
        try{e.target.checked=(await api(path,'POST',JSON.stringify({on:e.target.checked}))).on}
        catch{e.target.checked=!e.target.checked;wrong(t(why))}
        e.target.disabled=false;
      };
    };
    bind('iconOn','/icon','デスクトップに書き込めません');bind('loginOn','/login','自動起動を設定できません');
  }
  const known=()=>{
    put('nowDictionary',dictRows.length?dictRows.length+t('語'):t('なし'));
    if(!away)put('nowLlm',settings?settings.defaultModel?.replace(/-nvfp4$/,'')||t('なし'):'');
  };
  const paint=()=>{
    known();
    if(!away)for(const path in write)api(path).then(r=>{write[path](r);got[path]=r}).catch(()=>{delete got[path];write[path](null)});
  };
  rewriteMenu=()=>{$('iconProblem').hidden=true;known();for(const path in got)write[path](got[path])};
  // マウスを歯車に乗せると現れ、離れると隠れる（peek）。押して開くか、中を押したら、閉じるまで出したまま。
  let timer,wait=0;
  const later=(run,ms)=>{if(!timer)timer=setTimeout(()=>{timer=0;run()},ms)},stay=()=>{clearTimeout(timer);timer=0};
  const open=peek=>{
    stay();
    menu.classList.toggle('peek',peek);
    if(!menu.open){menu.showModal();if(peek)document.activeElement.blur();paint()}
  };
  $('menuOpen').onclick=()=>open(false);
  // 押している間に「乗せただけ」で開くと、押したことにならず、離れたときに閉じてしまう。
  $('menuOpen').addEventListener('pointerdown',stay);
  $('menuClose').onclick=()=>menu.close();
  // 乗せただけで開いた直後に歯車を押しても、閉じずに出したままにする。
  let pinned=false;
  menu.addEventListener('pointerdown',e=>{
    const g=$('menuOpen').getBoundingClientRect();
    pinned=menu.classList.contains('peek')&&e.clientX>=g.left&&e.clientX<=g.right&&e.clientY>=g.top&&e.clientY<=g.bottom;
    menu.classList.remove('peek');
  });
  menu.addEventListener('close',()=>{stay();wait=Date.now()+600});
  if(matchMedia('(hover:hover) and (pointer:fine)').matches)document.addEventListener('pointermove',e=>{
    if(e.pointerType!=='mouse'||e.buttons)return;
    if(menu.open){
      if(menu.classList.contains('peek')&&e.clientX<Math.min(menu.getBoundingClientRect().left,$('menuOpen').getBoundingClientRect().left)-24)later(()=>{if(menu.classList.contains('peek'))menu.close()},250);else stay();
    }else if(!document.querySelector('dialog[open]')&&Date.now()>wait&&$('menuOpen').contains(e.target))later(()=>open(true),180);
    else stay();
  });
  document.documentElement.addEventListener('pointerleave',()=>{if(!menu.open)stay()});
  for(const d of details)d.addEventListener('close',()=>{if(menu.open)paint()});
  // 外側を押すと、まとめて閉じる。辞書とテンプレートは書きかけが消えるので除く。
  for(const d of [menu,...details])if(!['glossary','formatEdit'].includes(d.id))d.addEventListener('click',e=>{
    const r=d.getBoundingClientRect();
    if(d===menu&&pinned){pinned=false;return}
    if(e.target===d&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))for(const x of [...details].reverse().concat(menu))if(x.open)x.close();
  });
}
const dictionaryReady=moveDictionary();
moveFormats();
// 表示言語。ページは読み直さず、出ている文だけをその場で書き直す。選んだ録音、送信、再生は続く。
function relabel(){
  paintMode();paintModels();
  if(away)awayTexts();
  for(const o of [...$('cap').options].slice(1))o.text=o.value+t('人');
  if(!file&&!tracked)$('language').value=savedLanguage();
  if(settings){settingsTag='';showSettings(settings)}
  if(batch.length)$('filename').textContent=file.name=batch.length+t('件の録音');
  $('previewPlay').setAttribute('aria-label',$('audio').paused?t('再生'):t('一時停止'));
  $('mute').setAttribute('aria-label',$('audio').muted?t('消音を解除'):t('消音'));
  if(latest){
    showUsage(latest.usage);showDownload(latest.download);showUpdate(latest.update);
    for(const j of latest.items){const row=$('j-'+j.id);if(row&&!row.inert)render(j,row)}
  }
  if(tracked)paintUpload(latest?.items.find(j=>j.id===tracked.id)||tracked);
  meetingFiles.draw();renderDictionary();rewriteMenu();
}
const markLanguage=()=>{for(const b of $('languages').children)b.setAttribute('aria-pressed',String(b.lang===lang))};
// 音声のフォルダも、この言語の名前で作る。音声が入ったあとは変わらない。
const tellLanguage=()=>{if(!away)api('/place','POST',JSON.stringify({action:'language',language:lang})).catch(()=>{})};
for(const button of $('languages').children)button.onclick=()=>{
  if(button.lang===lang)return;
  try{localStorage.setItem(languageKey,button.lang)}catch{}
  useLanguage(button.lang);markLanguage();relabel();refresh();tellLanguage();
};
markLanguage();
Promise.resolve(refresh()).then(()=>{try{if(localStorage.getItem(languageKey))tellLanguage()}catch{}});
setInterval(refresh,away?4000:1500);
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();else refresh()});
