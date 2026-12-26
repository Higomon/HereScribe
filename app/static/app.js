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
let file,blob,loading=false,again=false,selectedJob,pending,noticeTimer;
const uploads=new Map(), originals=new Map();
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
  await opened;
  const res=await fetch('.'+path,{method,headers,body,cache:'no-store',signal:AbortSignal.timeout(path.endsWith('/audio')?600000:away?40000:12000)});
  if(!res.ok){
    const err=new Error();
    err.code=res.status;
    throw err;
  }
  if(version!==null||path.endsWith('/audio'))return res.blob();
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
  file=blob=attachment=null;batch=[];showOptions();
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
  if(files.length===1&&/\.voicenote$/i.test(files[0].name))return chooseNote(files[0]);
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
  if(stage==='再生用MP3を作成中'||stage==='タイトルを作成中')return say(stage);
  return stage?t('文字起こし中'):t('処理を開始中');
}
function taskHint(job){
  if(job.videoError)return t('音声が入っているかと、長すぎないかを確認して選び直してください。');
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
  if(skipped)message(t('取り込み済みの録音を除外　')+skipped+t('件'));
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
      if(xhr.status!==200)originals.delete(id);
      if(xhr.status!==200&&!xhr.canceled){
        if(tracked?.id===id)trackUpload(null);
        message((batch.length||tracked?.id!==id?f.name+t('：'):'')+(xhr.status===422?t('音声を読み取れません。再生できるか、長すぎないかを確認してください。'):
          xhr.status===413?problem({code:413}):t('ファイルを送信できませんでした。接続を確認し、もう一度開始してください。')));
      }
      refresh();
      resolve(xhr.status===200);
    };
    originals.set(id,f);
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
    const same=!batch.length&&!again&&await sameNote(f);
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
    trackUpload({id:null,state:'ready'});
    const {id}=await api('/jobs','POST',JSON.stringify({name:f.name,size:f.size,...options}));
    tracked.id=id;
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
  window.ondrop=e=>{e.preventDefault();$('drop').classList.remove('active');if(!document.querySelector('dialog[open]'))choose(e.dataTransfer.files)};
  for(let i=1;i<8;i++)$('cap').add(new Option(i+t('人'),i));
  setupNotes();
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
function promptAction(title,subject,details,label,fn,add=false){
  $('yes').className=add?'primary':'danger';
  $('confirmTitle').textContent=title;
  $('target').textContent=subject;
  $('explain').textContent=details;
  $('yes').textContent=label;
  pending=fn;
  $('deleteBox').showModal();
  $('cancel').focus();
}
const askSame=(same,fn)=>promptAction(t('取り込み済みの録音です'),same.name,new Date(same.created*1000).toLocaleString(locale,{dateStyle:'medium',timeStyle:'short'}),t('取り込む'),fn,true);
$('cancel').onclick=()=>$('deleteBox').close();
$('yes').onclick=async()=>{
  $('deleteBox').close();
  try{await pending()}catch(e){message(problem(e))}
  refresh();
};
function save(name,data){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(data instanceof Blob?data:new Blob(['\uFEFF',data],{type:'text/plain;charset=utf-8'}));
  link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
}
function completionParts(j){
  if(j.state!=='running')return [];
  if(!j.eta)return j.percent===0||j.percent==null?[t('終了時刻を計算中')]:[];
  const now=new Date(),remain=j.eta-now.getTime()/1000;
  if(remain<=0)return [t('終了時刻を再計算中')];
  const end=new Date(j.eta*1000),tomorrow=new Date(now);
  tomorrow.setDate(now.getDate()+1);
  const day=end.toDateString()===now.toDateString()?'':end.toDateString()===tomorrow.toDateString()?
    t('明日 '):(end.getMonth()+1)+'/'+end.getDate()+' ';
  const when=clock(j.eta)+(remain<60?':'+String(end.getSeconds()).padStart(2,'0'):'');
  const minutes=Math.round(remain/60);
  const left=remain<60?Math.ceil(remain)+t('秒'):minutes<60?minutes+t('分'):
    Math.floor(minutes/60)+t('時間')+(minutes%60?minutes%60+t('分'):'');
  return [t('残り約')+left,day+when+t(' 終了予定')];
}
function completion(j){
  return completionParts(j).join(' ・ ');
}
function removeNote(j){
  promptAction(t('ノートを削除しますか？'),j.name,t('音声・文字起こし・文書を削除。元のファイルは対象外'),t('削除'),async()=>{
    await api('/jobs/'+j.id,'DELETE');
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
  const status=node('div','status '+j.state,(j.imported?t('取込済み　'):'')+doneTypes+(j.state==='done'?'':'　'+state));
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
  const timing=accepted+(expiry?t('　削除予定　')+expiry:'');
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
  if(prior && prior.textContent===buttons.textContent && prior.dataset.state===j.state&&prior.dataset.audio===String(j.hasAudio)&&prior.dataset.outputs===JSON.stringify(j.outputs||{})){
    box.replaceChild(left,box.firstChild);
  }else{
    buttons.dataset.state=j.state;buttons.dataset.outputs=JSON.stringify(j.outputs||{});buttons.dataset.audio=String(j.hasAudio);box.replaceChildren(left,buttons);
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
  let on=false;
  askSame(same,()=>{on=true;return answer(true)});
  $('deleteBox').addEventListener('close',()=>setTimeout(()=>{if(!on)answer(false).catch(()=>{})}),{once:true});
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
    $('connection').textContent='';
    showAsking(latest.asking);
    showTwice(latest.twice?.[0],rows);
    longest=usage.longest||Infinity;
    showSettings(next);
    $('version').textContent=latest.version||'';
    showDownload(download);showUpdate(latest.update);
    showUsage(usage);
    for(const id of extractedAudio.keys())if(!rows.some(j=>j.id===id))extractedAudio.delete(id);
    for(const id of originals.keys())if(!uploads.has(id)&&!rows.some(j=>j.id===id))originals.delete(id);
    syncUpload(rows);
    updateStart();
    syncNote(rows);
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
  }catch(e){
    if(away&&e.code===401)return void join();
    $('connection').textContent=problem(e);
    $('availability').textContent=t('状況を確認できません');
    $('availability').className='unavailable';
    $('counts').textContent='';
  }finally{loading=false;if(again){again=false;refresh()}}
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
      if(on&&!qr)api('/place').then(p=>{$('remoteAudio').textContent=t('送った音声の保存先　')+(p.folder?placeName(p.shown):t('HereScribeの中'))}).catch(()=>{$('remoteAudio').hidden=true});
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
// 何をすると、どうなるか。仕組みではなく、使う人がすることの順に見せる。
function showInbox(r){
  const kind=r.airdrop?'airdrop':r.inbox?'inbox':'clearInbox',folder=kind==='inbox';
  $('byAirdrop').hidden=r.airdrop==null;
  document.querySelector('[name=inboxFrom][value='+kind+']').checked=true;
  $('inboxFolder').hidden=!folder;$('autoInbox').textContent=placeName(r.inboxShown);showPath('autoInboxPath',folder?r.inbox:'');
  const name=(r.inboxShown||[]).at(-1)||'',end=r.audioShown?.at(-1);
  const steps=kind==='airdrop'?[t('iPhoneからAirDropでこのMacに送る'),t('自動で文字起こし'),end?t('音声は「')+end+t('」に保存'):t('音声はHereScribeの中に保存')]:
    folder?[t('音声を入れる　')+t(name),t('自動で文字起こし'),t('元の音声はそのまま')]:[];
  $('inboxSteps').replaceChildren(...steps.map(x=>node('li','',x)));$('inboxSteps').hidden=!steps.length;
}
// 自動化の流れ。取り込み元が 1 つもない間は、その先を選べないようにする。
function showFlow(r){
  const bad=k=>r.problems?.[k]?t('要確認'):'',ready=!!(r.recorders.length||r.inbox);
  $('nowInbox').textContent=bad('inbox')||(r.airdrop?'AirDrop':r.inbox?placeName(r.inboxShown):t('オフ'));
  $('nowDocuments').textContent=r.documents.length?r.documents.length+t('件'):t('なし');
  $('nowFlow').textContent=bad('recorder')||bad('inbox')||[r.recorders.length?t('レコーダー'):'',r.airdrop?'AirDrop':r.inbox?t('フォルダ'):''].filter(Boolean).join(' ・ ')||t('未設定');
  $('flowNext').classList.toggle('off',!ready);
  for(const x of $('flowNext').querySelectorAll('button,select,input'))x.disabled=!ready;
}
// 場所は、Finder と同じ名前で上から順に並べる。長いときは途中を省く。
// 正確な場所。短い名前だけでは、どこか分からないことがある。
const showPath=(id,path)=>{$(id).textContent=path||'';$(id).hidden=!path};
const placeName=(parts=[])=>(parts.length>3?[parts[0],'…',parts.at(-1)]:parts).map((p,i)=>i?p:t(p)).join(' › ');
function setupAuto(){
  const boxes=['flow','recorded','inbox','documents','folder'].map(k=>$(k+'Box')),languages=[...document.querySelectorAll('.autoLanguage')];
  let timer,busy=false;
  const act=async data=>{
    busy=true;
    try{await api('/auto','POST',JSON.stringify(data))}
    catch(e){if(e.status!==409)message(problem(e))}
    busy=false;show();
  };
  const row=(title,note,label,run,trash)=>{
    const li=document.createElement('li'),text=document.createElement('div'),b=document.createElement('b'),small=document.createElement('small'),button=document.createElement('button');
    b.textContent=title;small.textContent=note;button.textContent=label;button.className=trash?'trash':'';
    button.setAttribute('aria-label',title+' '+label);button.onclick=run;
    text.append(b,small);li.append(text,button);return li;
  };
  let shown='',documents='',recorded='',whole=false;
  // レコーダーの録音と、取り込んだかどうか。初めは新しいものだけを出す。
  const FEW=8,recordedAt=s=>new Date(s*1000).toLocaleString(locale,{hourCycle:'h23',year:new Date(s*1000).getFullYear()===new Date().getFullYear()?undefined:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
  const showRecorded=async r=>{
    const list=r.recorders.length?await api('/recorded'):{rows:[],total:0,new:0};
    const tag=JSON.stringify([list,whole]);
    if(tag===recorded)return;
    recorded=tag;
    $('recordedOpen').hidden=!list.total;$('nowRecorded').textContent=list.new?t('未取り込み ')+list.new+t('件'):list.total+t('件');
    $('recordedList').replaceChildren(...list.rows.slice(0,whole?undefined:FEW).map(d=>{
      const li=node('li',''),text=node('div',''),when=recordedAt(d.made);
      text.append(node('b','',d.name||when),node('small','',[d.name?when:'',d.state==='failed'?t('読み取り不可'):d.state==='short'?t('3秒未満'):d.deleted?t('ノートは削除済み'):''].filter(Boolean).join(' ・ ')));
      li.append(text);
      if(d.here&&['new','failed','short'].includes(d.state)){
        const b=button(t('取り込む'),'','',()=>act({action:'fetch',id:d.id}));
        b.setAttribute('aria-label',(d.name||when)+' '+b.textContent);li.append(b);
      }else if(!['failed','short'].includes(d.state))li.append(node('span','state',d.state==='waiting'?t('取り込み待ち'):t('取り込み済み')));
      return li;
    }));
    $('recordedAll').hidden=list.new<2;$('recordedAll').textContent=t('未取り込みをすべて取り込む')+' '+list.new+t('件');
    $('recordedAll').onclick=()=>promptAction(t('すべて取り込みますか？'),list.new+t('件'),t('順番に文字起こし。件数が多いと時間がかかる'),t('取り込む'),()=>act({action:'fetch'}),true);
    $('recordedMore').hidden=whole||list.rows.length<=FEW;$('recordedMore').textContent=t('すべて表示')+' '+list.total+t('件');
  };
  $('recordedMore').onclick=()=>{whole=true;show()};
  // 名前を押すと中身を直し、右のスイッチで自動作成を切り替える。
  let chosen=[];
  const setDocuments=kinds=>act({action:'documents',documents:kinds.map(kind=>({kind}))});
  const documentLanguage=()=>languages[0].value||'ja';
  const showDocuments=r=>{
    chosen=r.documents;
    const tag=JSON.stringify([r.documents,formatList]);
    if(tag===documents)return;
    documents=tag;
    const line=f=>{
      const row=node('div','formatRow'),edit=node('button','',formatLabel(f)),box=node('input','');
      edit.insertAdjacentHTML('beforeend','<svg class="i" aria-hidden="true"><use href="#pencil"/></svg>');
      edit.title=t('書式を編集');edit.onclick=()=>editFormat(f.kind,documentLanguage(),edited);
      box.type='checkbox';box.setAttribute('role','switch');box.value=f.kind;box.checked=chosen.includes(f.kind);
      box.setAttribute('aria-label',formatLabel(f));
      box.onchange=()=>setDocuments(box.checked?[...chosen,f.kind]:chosen.filter(k=>k!==f.kind));
      row.append(edit,box);return row;
    };
    $('ownDocuments').replaceChildren(...formatList.filter(f=>f.own).map(line),$('addFormat'));
    $('autoDocuments').replaceChildren(...formatList.filter(f=>!f.own).map(line));
    $('autoSplit').hidden=!r.documents.includes('split');
  };
  // ここで作った書式は、そのまま自動作成に使う。
  const edited=(kind,fresh)=>fresh?setDocuments([...chosen,kind]):show();
  $('addFormat').onclick=()=>editFormat(null,documentLanguage(),edited);
  // 同じ名前の機器が並んでも見分けられるように、大きさと最新の録音を添える。
  const aboutRecorder=d=>[
    d.bytes>=1e9?(d.bytes/1e9).toFixed(0)+' GB':(d.bytes/1e6).toFixed(0)+' MB',
    t('録音')+' '+d.count+t('件'),
    t('最新')+' '+new Date(d.latest*1000).toLocaleDateString(locale,{month:'numeric',day:'numeric'})+' '+clock(d.latest)
  ].join(' ・ ');
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/auto');
      if(busy||!boxes.some(b=>b.open))return;
      for(const p of document.querySelectorAll('.autoProblem')){p.textContent=say(r.problems?.[p.dataset.of]);p.hidden=!p.textContent}
      const tag=JSON.stringify([r.recorders,r.found]);
      if(tag!==shown){
        shown=tag;
        $('autoRecorders').replaceChildren(
          ...r.recorders.map(d=>row(d.name,d.connected?t('接続中'):t('登録済み'),t('解除'),()=>act({action:'remove',id:d.id}),true)),
          ...r.found.map(d=>row(d.name,aboutRecorder(d),t('登録'),()=>promptAction(t('このレコーダーを登録しますか？'),d.name+'　'+aboutRecorder(d),t('次の録音から自動で文字起こし。いま入っている録音は、登録後に選択'),t('登録'),()=>act({action:'add',id:d.id}),true))));
        if(!r.recorders.length&&!r.found.length){
          const li=node('li',''),text=node('div','');
          text.append(node('b','',t('ボイスレコーダー')),node('small','',t('USBで接続すると、登録ボタンを表示')));
          li.append(text);$('autoRecorders').append(li);
        }
      }
      showDocuments(r);
      showFlow(r);
      if($('flowBox').open||$('recordedBox').open)await showRecorded(r);
      $('autoTitles').checked=r.titles;$('autoClock').checked=r.clock;$('autoErase').checked=!!r.erase;$('eraseRow').hidden=!r.recorders.length;$('clockRow').hidden=!r.clockable;
      for(const x of languages)if(document.activeElement!==x)x.value=r.language;
      $('folderOn').checked=!!r.folder;$('autoChoose').hidden=!r.folder;$('autoFolder').textContent=placeName(r.folderShown);showPath('autoFolderPath',r.folder);
      showInbox(r);
      $('folderHint').hidden=!r.folder;$('autoSynced').hidden=!r.synced;
    }catch(e){message(problem(e))}
    if(boxes.some(b=>b.open))timer=setTimeout(show,2000);
  };
  for(const box of boxes){
    const name=box.id.slice(0,-3);
    $(name+'Open').onclick=async()=>{
      shown=documents='';if(name==='flow'||name==='recorded')recorded='';
      whole=false;box.showModal();
      if(name==='documents')await loadFormats().catch(e=>message(problem(e)));
      show();
    };
    $(name+'Close').onclick=()=>box.close();
  }
  const choose=action=>()=>{if(!busy)act({action})};
  $('autoChoose').onclick=choose('choose');$('autoInboxChoose').onclick=choose('inbox');
  // 「フォルダに入れた音声」を選ぶと、フォルダを選ぶ画面が出る。選ばなければ、前の選択に戻る。
  for(const x of document.querySelectorAll('[name=inboxFrom]'))x.onchange=()=>act({action:x.value,on:true});
  $('folderOn').onchange=e=>act({action:e.target.checked?'choose':'clear'});
  // 元に戻せないので、オンにするときだけ確かめる。
  $('autoErase').onchange=e=>{
    if(!e.target.checked)return act({action:'erase',on:false});
    e.target.checked=false;
    promptAction(t('レコーダーから録音を削除しますか？'),t('これから取り込む録音が対象'),t('文字起こしと音声の保存を確かめてから削除'),t('オンにする'),()=>act({action:'erase',on:true}));
  };
  $('autoClock').onchange=e=>act({action:'clock',on:e.target.checked});
  $('autoTitles').onchange=e=>act({action:'titles',on:e.target.checked});
  for(const x of languages)x.onchange=()=>{const v=x.value;x.blur();act({action:'language',language:v})};
}
// 一覧にあって、まだこの Mac に入っていない AI。選ぶとダウンロードする。
function moreOptions(){return (settings?.more||[]).map(m=>new Option(m+t('（ダウンロードして使う）'),m))}
function fetchChosen(select){
  const name=select.value;
  if(!settings?.more?.includes(name))return false;
  if(select.id==='corrector')chooseDefaultCorrector();else select.value=settings.defaultModel||'';
  openLlm(name);
  return true;
}
const phases=()=>({ollama:t('Ollamaを準備中'),start:t('ダウンロードを開始中'),download:t('ダウンロード中'),finish:t('仕上げ中')});
function downloadLeft(d){
  if(d.phase!=='download')return d.phase==='finish'?t('まもなく終わります'):t('時間を計算中');
  const size=(d.done/1e9).toFixed(1)+' / '+(d.total/1e9).toFixed(1)+' GB';
  return size+' ・ '+(d.eta?completion({state:'running',eta:d.eta}):t('残り時間を計算中'));
}
function showDownload(d){
  $('llmLine').hidden=!d;
  if(!d)return;
  $('llmLineName').textContent=d.name+' '+phases()[d.phase]+(d.percent==null?'':' '+d.percent+'%');
  $('llmLineLeft').textContent=downloadLeft(d);
  const bar=$('llmLine').querySelector('progress');
  if(d.percent==null)bar.removeAttribute('value');else bar.value=d.percent;
}
// 新しい版の知らせ。入れ替えの間は受付が止まるので、続きの画面は、開き直したものが出す。
const updatePhase=u=>({downloading:t('更新をダウンロード中')+' '+u.percent+'%',preparing:t('更新を準備中'),waiting:t('文字起こしが終わりしだい更新'),switching:t('更新中')})[u.phase]||'';
function showUpdate(u){
  $('updateLine').hidden=!u;
  if(!u)return;
  const busy=updatePhase(u),bar=$('updateLine').querySelector('progress');
  $('updateLineName').textContent=busy||t('新しい版')+' '+u.here+' → '+u.version;
  $('updateNow').hidden=$('updateSkip').hidden=!!busy;bar.hidden=!busy;
  if(u.phase==='downloading')bar.value=u.percent;else bar.removeAttribute('value');
  $('updateNow').onclick=()=>startUpdate(u.page);
  if(u.phase==='switching'&&!$('updatingBox').open){for(const d of document.querySelectorAll('dialog[open]'))d.close();$('updatingBox').showModal()}
}
async function startUpdate(page){
  if(page)return window.open(page,'_blank','noreferrer');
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
let openLlm=()=>{},rewriteMenu;
function setupLlm(){
  const box=$('llmBox');
  let timer,shown='',note='';
  const act=async data=>{
    note='';
    try{await api('/llm','POST',JSON.stringify(data));return true}
    catch(e){
      if(e.code!==409)note=e.code===400?t('この名前は使えません。モデルの名前を確かめてください。'):problem(e);
      return false;
    }finally{await show();refresh()}
  };
  const use=name=>{
    // 選んだものを、録音ごとの「まとめるAI」と文書にも使う。
    try{localStorage.removeItem(correctorKey)}catch{}
    correctorChosen=false;settingsTag='';
    return act({action:'use',name});
  };
  const row=(m,r)=>{
    const li=node('li',''),text=node('div','');
    const size=m.installed&&!m.note?(m.size/1e9).toFixed(0)+' GB':'',state=m.big?t('このMacのメモリには大きすぎます'):'';
    text.append(node('b','',m.name),node('small','',[say(m.note),state,size].filter(Boolean).join(' ・ ')));
    li.append(text);
    if(m.name===r.current){const on=node('span','using');on.innerHTML='<svg class="i" aria-hidden="true"><use href="#checkIcon"/></svg>';on.setAttribute('role','img');on.setAttribute('aria-label',t('使用中'));li.append(on)}
    else if(r.download?.name!==m.name){
      const b=button(m.installed?t('使う'):t('入手'),'','',()=>use(m.name));
      b.disabled=!m.installed&&(m.big||!!r.download);b.setAttribute('aria-label',m.name+' '+b.textContent);li.append(b);
    }
    return li;
  };
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/llm');
      if(!box.open)return;
      const d=r.download;
      const mac=r.machine;
      $('llmMachine').textContent=mac?t('このMac：')+[mac.chip,(onWindows?t('GPUメモリ '):t('メモリ '))+Math.round(mac.memory/2**30)+' GB',t('空き ')+readableSize(mac.free)].filter(Boolean).join(' ・ '):'';
      $('llmProblem').textContent=note||say(r.problem);$('llmProblem').hidden=!(note||r.problem);
      $('llmAddError').textContent=note;$('llmAddError').hidden=!note;
      $('llmProgress').hidden=!d;
      if(d){
        $('llmState').textContent=d.name+' '+phases()[d.phase];
        $('llmPercent').textContent=d.percent==null?'':d.percent+'%';
        $('llmLeft').textContent=downloadLeft(d);
        if(d.percent==null)$('llmBar').removeAttribute('value');else $('llmBar').value=d.percent;
      }
      const tag=JSON.stringify([r.models,r.current,d?.name]);
      if(tag!==shown){shown=tag;$('llmList').replaceChildren(...r.models.map(m=>row(m,r)));
        $('llmCandidates').replaceChildren(...r.models.filter(m=>m.listed&&!m.installed&&m.name!==d?.name).map(m=>{
          const li=node('li',''),text=node('div','');text.append(node('b','',m.name));
          const b=button(t('外す'),'','trash',()=>act({action:'remove',name:m.name}));
          b.setAttribute('aria-label',m.name+' '+t('候補から外す'));li.append(text,b);return li;
        }))}
      $('llmRestore').hidden=!r.edited;
    }catch(e){$('llmProblem').hidden=false;$('llmProblem').textContent=problem(e)}
    if(box.open)timer=setTimeout(show,1000);
  };
  openLlm=name=>{
    shown=note='';if(!box.open)box.showModal();
    if(name)use(name);else show();
  };
  $('model').onchange=()=>fetchChosen($('model'));
  $('llmOpen').onclick=$('llmLineOpen').onclick=()=>openLlm();
  $('llmClose').onclick=()=>box.close();
  $('llmEditOpen').onclick=()=>{note='';$('llmAddError').hidden=true;$('llmEditBox').showModal()};
  $('llmEditClose').onclick=()=>$('llmEditBox').close();
  box.onclose=()=>clearTimeout(timer);
  $('llmCancel').onclick=()=>act({action:'cancel'});
  $('llmEdit').onclick=()=>act({action:'edit'});
  $('llmRestore').onclick=()=>act({action:'restore'});
  const add=async()=>{const name=$('llmName').value.trim();if(name&&await act({action:'add',name}))$('llmName').value=''};
  $('llmAdd').onclick=add;
  $('llmName').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)add()};
}
// 完了のメール通知。入力はその場で保存し、届く文面の例を同じ画面に出す。
function setupMail(){
  const box=$('mailBox'),texts=[$('mailSubject'),$('mailText')],inputs={account:$('mailAccount'),to:$('mailTo'),subject:texts[0],body:texts[1]};
  let now=null,target=texts[1],timer,queue=Promise.resolve();
  const lang=()=>document.documentElement.lang==='en'?'en':'ja';
  const wrong=text=>{$('mailProblem').textContent=text};
  // 足りない欄と、形の違う欄は、その欄を赤くする。理由は欄のすぐ下に出す。
  const asked={account:$('mailAccount'),to:$('mailTo'),password:$('mailPassword')};
  const mark=(x,bad,why='')=>{
    const label=x.closest('label');
    label.classList.toggle('bad',!!(bad||why));x.setAttribute('aria-invalid',!!(bad||why));
    let note=label.querySelector('small');
    if(!note){note=node('small','');note.setAttribute('role','alert');label.append(note)}
    note.textContent=why;
  };
  const address=x=>!x.value.trim()||/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(x.value.trim());
  const secret=()=>$('mailPassword').value.replace(/\s/g,'');
  const paint=r=>{
    now=r;
    wrong(say(r.problem));
    for(const [key,x] of Object.entries(inputs))if(document.activeElement!==x||!x.value)x.value=r[key];
    $('mailSteps').hidden=r.password&&!r.refused;
    for(const [key,x] of Object.entries(asked)){
      if(x.value&&x.value!==r[key])continue;  // 入力の途中か、受け付けられなかった文字が残っている
      const none=x.dataset.none||(x.dataset.none=x.placeholder||' ');
      x.placeholder=r[key]?key==='password'?t('保存済み'):none:t('未入力');
      mark(x,!r[key],r.refused&&key==='password'?t('Googleが拒否。作り直して貼り付け'):'');
    }
    $('mailOn').checked=r.on;$('mailOn').disabled=$('mailTest').disabled=!(r.password&&r.account&&r.to);
    const names={account:t('アドレス'),to:t('宛先'),password:t('アプリ パスワード')},needs=Object.keys(names).filter(k=>!r[k]);
    $('mailNeeds').hidden=!needs.length;$('mailNeeds').textContent=t('未入力　')+needs.map(k=>names[k]).join(t('、'));
    $('mailNeeds').onclick=()=>{asked[needs[0]].scrollIntoView({block:'center'});asked[needs[0]].focus()};
    $('mailForget').hidden=!r.account;
    $('mailPreview').firstElementChild.textContent=r.preview.subject;$('mailPreview').lastElementChild.textContent=r.preview.body;
    const list=r.templates[lang()],same=list.findIndex(x=>x.subject===r.subject&&x.body===r.body);
    $('mailTemplate').replaceChildren(...(same<0?[new Option(t('自分の文面'),'')]:[]),...list.map((x,i)=>new Option(x.name,i)));
    $('mailTemplate').value=same<0?'':same;
    $('mailUnlinked').hidden=r.reachable||!/\{(リンク|題名とリンク|アドレス|links|titled links|address)\}/.test(r.body);
    $('mailNames').hidden=!/\{(ファイル名|文書名|題名とリンク|files|documents|titled links)\}/.test(r.subject+r.body);
    $('mailFields').replaceChildren(...r.fields[lang()].map(name=>{
      const b=button(name,'','',()=>{target.setRangeText('{'+name+'}',target.selectionStart,target.selectionEnd,'end');target.focus();edited()});
      b.setAttribute('aria-label',t('差し込む：')+name);b.onpointerdown=e=>e.preventDefault();return b;
    }));
  };
  // 送る順番と届く順番が入れ替わらないよう、1 つずつ送る。
  const post=data=>queue=queue.then(async()=>{
    try{paint(await api('/mail','POST',JSON.stringify(data)));return true}
    catch(e){wrong(e.code===400?t('入力の形が違います'):problem(e));return false}
  });
  const texted=()=>{clearTimeout(timer);timer=0;return texts.every(x=>x.value.trim())?post({action:'save',subject:texts[0].value,body:texts[1].value}):queue};
  const edited=()=>{clearTimeout(timer);timer=setTimeout(texted,400)};
  for(const x of texts){x.oninput=edited;x.onfocus=()=>{target=x}}
  $('mailTemplate').onchange=e=>{
    const x=now.templates[lang()][e.target.value];
    if(x){texts[0].value=x.subject;texts[1].value=x.body;texted()}
  };
  for(const key of ['account','to'])asked[key].onchange=()=>address(asked[key])?post({action:'save',[key]:asked[key].value.trim()}):mark(asked[key],true,t('メールアドレスの形ではありません'));
  // 16 文字そろったら、欄の外を押さなくても保存する。
  const keepSecret=async()=>{
    const x=asked.password,password=secret();
    if(!password)return;
    if(!/^[A-Za-z0-9]{16}$/.test(password))return mark(x,true,/^[A-Za-z0-9]*$/.test(password)?t('16文字ではありません。いま ')+password.length+t('文字'):t('英字だけの16文字です。いつものパスワードとは別'));
    if(!address(asked.account)||!asked.account.value.trim())return mark(asked.account,true,t('先にアドレスを入力'));
    x.value='';
    if(!await post({action:'save',account:asked.account.value.trim(),password}))mark(x,true,t('保存できません。もう一度貼り付け'));
  };
  asked.password.onchange=keepSecret;
  asked.password.oninput=()=>{if(secret().length===16)keepSecret();else mark(asked.password,false)};
  $('mailOn').onchange=e=>post({action:'save',on:e.target.checked});
  $('mailTest').onclick=async()=>{
    if(timer)await texted();
    const b=$('mailTest');b.disabled=true;b.textContent=t('送信中');
    const sent=await post({action:'test'})&&!now.problem;
    b.disabled=false;b.textContent=sent?t('送信済み。受信箱を確認'):t('テスト送信');
  };
  $('mailForget').onclick=()=>promptAction(t('アカウントを削除しますか？'),now.account,t('アドレスとパスワードを削除。文面は残る'),t('削除'),()=>post({action:'forget'}));
  $('mailOpen').onclick=async()=>{
    $('mailTest').textContent=t('テスト送信');$('mailPassword').value='';
    try{paint(await api('/mail'))}catch(e){return message(problem(e))}
    box.showModal();
  };
  $('mailClose').onclick=()=>box.close();
  box.addEventListener('close',()=>{if(timer)texted()});
}
// 音声の保存先。選ぶ画面は Mac に出る。
function setupAudio(){
  const box=$('audioBox');
  let timer;
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/place');
      $('audioProblem').textContent=say(r.problem);
      $('audioOn').checked=!!r.folder;$('audioChoose').hidden=$('audioShow').hidden=!r.folder;
      $('audioFolder').textContent=placeName(r.shown);showPath('audioFolderPath',r.folder);
      $('audioHint').hidden=!!r.folder;$('audioRules').hidden=!r.folder;
      $('audioMoving').textContent=r.waiting?t('移動中　残り')+r.waiting+t('件'):'';
    }catch(e){$('audioProblem').textContent=problem(e)}
    if(box.open)timer=setTimeout(show,1500);
  };
  const act=async action=>{
    try{await api('/place','POST',JSON.stringify({action}))}
    catch(e){if(e.code!==409)message(problem(e))}
    show();
  };
  $('audioOpen').onclick=()=>{box.showModal();show()};
  $('audioClose').onclick=()=>box.close();
  box.onclose=()=>clearTimeout(timer);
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
    const send=trial=>api('/keep','POST',JSON.stringify({audio:a,result:n,limit:l,percent:p,trial}));
    try{
      const gone=await send(true);
      if(gone.notes||gone.audio){
        promptAction(t('いま消えるものがあります'),[gone.notes?t('ノート ')+gone.notes+t('件'):'',gone.audio?t('音声 ')+gone.audio+t('件'):''].filter(Boolean).join(' ・ '),
          t('決まりに当てはまるもの。変更と同時に削除、復元は不可'),t('変えて消す'),async()=>{await send(false);show()});
        $('deleteBox').addEventListener('close',show,{once:true});
        return;
      }
      await send(false);
    }catch(e){message(problem(e))}
    await show();refresh();
  };
  for(const s of selects)s.onchange=change;
  $('keepOpen').onclick=async()=>{await show();box.showModal()};
  $('keepClose').onclick=()=>box.close();
}
if(away){
  for(const id of ['flowOpen','audioOpen','folderOpen','llmOpen','keepOpen'])$(id).hidden=true;
  $('iconRow').hidden=$('iconGroup').hidden=$('updateGroup').hidden=true;
  for(const title of $('menu').querySelectorAll('h3:not(.last)'))title.hidden=true;  // 残るのは用語辞書だけ
}
else{setupAuto();setupLlm();setupMail();setupAudio();setupKeep();setupUpdate()}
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
    '/place':r=>put('nowAudio',!r?'':r.problem?t('要確認'):r.folder?placeName(r.shown.slice(0,-1)):t('HereScribeの中')),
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
    write['/icon']=r=>{if(r)$('iconOn').checked=r.on};
    $('iconOn').onchange=async e=>{
      e.target.disabled=true;$('iconProblem').hidden=true;
      try{e.target.checked=(await api('/icon','POST',JSON.stringify({on:e.target.checked}))).on}
      catch{e.target.checked=!e.target.checked;$('iconProblem').hidden=false}
      e.target.disabled=false;
    };
  }
  const known=()=>{
    put('nowDictionary',dictRows.length?dictRows.length+t('語'):t('なし'));
    if(!away)put('nowLlm',settings?settings.defaultModel?.replace(/-nvfp4$/,'')||t('なし'):'');
  };
  const paint=()=>{
    known();
    if(!away)for(const path in write)api(path).then(r=>{write[path](r);got[path]=r}).catch(()=>{delete got[path];write[path](null)});
  };
  rewriteMenu=()=>{known();for(const path in got)write[path](got[path])};
  // マウスを歯車に乗せると現れ、離れると隠れる（peek）。押して開くか、中を押したら、閉じるまで出したまま。
  let timer,wait=0;
  const later=(run,ms)=>{if(!timer)timer=setTimeout(()=>{timer=0;run()},ms)},stay=()=>{clearTimeout(timer);timer=0};
  const open=peek=>{
    stay();
    menu.classList.toggle('peek',peek);
    if(!menu.open){menu.showModal();if(peek)document.activeElement.blur();paint()}
  };
  $('menuOpen').onclick=()=>open(false);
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
      if(menu.classList.contains('peek')&&e.clientX<Math.min(menu.getBoundingClientRect().left,$('menuOpen').getBoundingClientRect().left)-24)later(()=>menu.close(),250);else stay();
    }else if(!document.querySelector('dialog[open]')&&Date.now()>wait&&$('menuOpen').contains(e.target))later(()=>open(true),180);
    else stay();
  });
  document.documentElement.addEventListener('pointerleave',()=>{if(!menu.open)stay()});
  for(const d of details)d.addEventListener('close',()=>{if(menu.open)paint()});
  // 外側を押すと、まとめて閉じる。辞書と書式は書きかけが消えるので除く。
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
  renderDictionary();rewriteMenu();
}
const markLanguage=()=>{for(const b of $('languages').children)b.setAttribute('aria-pressed',String(b.lang===lang))};
for(const button of $('languages').children)button.onclick=()=>{
  if(button.lang===lang)return;
  try{localStorage.setItem(languageKey,button.lang)}catch{}
  useLanguage(button.lang);markLanguage();relabel();refresh();
};
markLanguage();
refresh();
setInterval(refresh,away?4000:1500);
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();else refresh()});
