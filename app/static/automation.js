'use strict';
// 何をすると、どうなるか。仕組みではなく、使う人がすることの順に見せる。
function showInbox(r){
  const kind=r.airdrop?'airdrop':r.inbox?'inbox':'clearInbox',folder=kind==='inbox';
  const mac=r.airdrop!=null;$('byAirdrop').hidden=!mac;  // AirDrop は Mac だけ
  $('inboxName').textContent=mac?t('AirDrop・フォルダの音声'):t('フォルダの音声');$('inboxTitle').textContent=mac?t('AirDrop・フォルダの文字起こし'):t('フォルダの文字起こし');
  document.querySelector('[name=inboxFrom][value='+kind+']').checked=true;
  $('inboxFolder').hidden=!folder;$('autoInbox').textContent=placeName(r.inboxShown);showPath('autoInboxPath',folder?r.inbox:'');
  const name=(r.inboxShown||[]).at(-1)||'',end=r.audioShown?.at(-1);
  const steps=kind==='airdrop'?[t('iPhoneからAirDropでこのMacに送る'),t('自動で文字起こし'),end?t('音声は「')+end+t('」に保存'):t('音声は「')+r.audioPath+t('」に保存')]:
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
function recorderCount(label,count){
  return label+(lang==='en'?': ':' ')+count+t('件');
}
let showRecorder;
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
  let shown='',documents='',recorded='',whole=false,only=null;  // only は、1 台だけの録音を見ているとき
  // レコーダーの録音と、取り込んだかどうか。初めは新しいものだけを出す。
  const FEW=8,recordedAt=s=>new Date(s*1000).toLocaleString(locale,{hourCycle:'h23',year:new Date(s*1000).getFullYear()===new Date().getFullYear()?undefined:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
  const detail=d=>d.state==='new'?t('登録前の録音'):d.state==='manual'?t('手動インポート'):d.state==='failed'?t('読み取り不可'):d.state==='short'?t('3秒未満'):d.deleted?t('ノートは削除済み'):'';
  const recordingText=(d,names,tag)=>{
    const text=node(tag,''),when=recordedAt(d.made);
    text.append(node('b','',d.name||when),node('small','',[names.get(d.recorder),d.name?when:'',detail(d)].filter(Boolean).join(' ・ ')));
    return text;
  };
  const showRecorded=async r=>{
    const list=r.recorders.length?await api('/recorded'+($('recordedBox').open?'/'+(only?only.id:'-')+(whole?'/whole':''):'')):{rows:[],total:0,new:0};
    const tag=JSON.stringify([list,whole]);
    if(tag===recorded)return;
    recorded=tag;
    const names=r.recorders.length>1&&!only?new Map(r.recorders.map(x=>[x.id,x.name])):new Map();
    $('recordedTitle').textContent=only?r.recorders.find(x=>x.id===only.id)?.name||only.name:t('レコーダーの録音');
    $('recordedOpen').hidden=!list.total;$('nowRecorded').textContent=list.new?recorderCount(t('登録前の録音'),list.new):list.total+t('件');
    $('historyOpen').hidden=!list.history;
    $('historyOpen').onclick=()=>openHistory(new Map(r.recorders.map(x=>[x.id,x.name])));
    if(!list.total)$('recordedList').replaceChildren(node('li','',t('録音なし')));
    else $('recordedList').replaceChildren(...list.rows.slice(0,whole?undefined:FEW).map(d=>{
      const li=node('li','');
      li.append(recordingText(d,names,'div'));
      if(d.here&&(d.deleted||['new','manual','failed','short'].includes(d.state))){
        const b=button(t('インポート'),'','',()=>act({action:'fetch',id:d.id,recorder:d.recorder}));
        b.setAttribute('aria-label',(d.name||recordedAt(d.made))+' '+b.textContent);li.append(b);
      }else if(!['failed','short'].includes(d.state))li.append(node('span','state',d.state==='waiting'?t('インポート待ち'):t('インポート済み')));
      return li;
    }));
    $('recordedAll').hidden=list.new<2;$('recordedAll').textContent=t('登録前の録音をすべてインポート')+' '+list.new+t('件');
    $('recordedAll').onclick=()=>promptAction(t('すべてインポートしますか？'),list.new+t('件'),t('順番に文字起こし。件数が多いと時間がかかる'),t('インポート'),()=>act({action:'fetch',recorder:only?.id}),true);
    $('recordedMore').hidden=whole||list.rows.length<=FEW;$('recordedMore').textContent=t('すべて表示')+' '+list.total+t('件');
  };
  $('recordedMore').onclick=()=>{whole=true;show()};
  // 選択中に増えた履歴を巻き込まないよう、開いた時点の全件を使う。
  const history=$('historyBox'),all=$('historyAll'),clear=$('historyClear'),list=$('historyList');
  const selected=()=>Array.from(list.querySelectorAll('input:checked'),c=>c.value);
  const countHistory=()=>{
    const n=selected().length;
    all.checked=n>0&&n===list.childElementCount;
    all.indeterminate=n>0&&!all.checked;
    clear.disabled=!n;
    clear.textContent=n?recorderCount(t('履歴をクリア'),n):t('クリアする履歴を選択');
  };
  list.onchange=countHistory;
  all.onchange=()=>{
    for(const c of list.querySelectorAll('input'))c.checked=all.checked;
    countHistory();
  };
  let historyRequest=0;
  const openHistory=async names=>{
    const request=++historyRequest;
    $('historyPick').hidden=true;
    $('historyState').textContent=t('録音を確認中');
    history.showModal();
    try{
      const data=await api('/recorded/'+(only?.id||'-')+'/whole');
      if(request!==historyRequest||!history.open)return;
      const rows=data.rows.filter(d=>d.history);
      $('historyState').textContent=rows.length?t('音声とノートは残る'):t('履歴なし');
      $('historyTotal').textContent=rows.length+t('件');
      list.replaceChildren(...rows.map(d=>{
        const line=node('label','choice'),check=node('input','');
        check.type='checkbox';check.value=d.history;
        line.append(recordingText(d,names,'span'),check);
        return line;
      }));
      countHistory();
      $('historyPick').hidden=!rows.length;
    }catch(e){if(request===historyRequest)$('historyState').textContent=problem(e)}
  };
  $('historyClose').onclick=()=>history.close();
  history.addEventListener('close',()=>list.replaceChildren());
  clear.onclick=async()=>{
    const ids=selected();
    if(!ids.length)return;
    const details=t('音声とノートは残ります。次につないでも自動では取り込みません。消した履歴は元に戻せません。');
    if(!await confirmAction(t('インポート履歴をクリアしますか？'),recorderCount(t('インポート履歴'),ids.length),details,t('履歴をクリア')))return;
    clear.disabled=true;
    try{
      await api('/auto','POST',JSON.stringify({action:'clearHistory',ids}));
      history.close();show();refresh();
    }catch(e){
      if(e.code===409){history.close();show()}
      message(problem(e));
    }finally{countHistory()}
  };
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
      edit.title=t('テンプレートを編集');edit.onclick=()=>editFormat(f.kind,documentLanguage(),edited);
      box.type='checkbox';box.setAttribute('role','switch');box.value=f.kind;box.checked=chosen.includes(f.kind);
      box.setAttribute('aria-label',formatLabel(f));
      box.onchange=()=>setDocuments(box.checked?[...chosen,f.kind]:chosen.filter(k=>k!==f.kind));
      row.append(edit,box);return row;
    };
    $('ownDocuments').replaceChildren(...formatList.filter(f=>f.own).map(line),$('addFormat'));
    $('autoDocuments').replaceChildren(...formatList.filter(f=>!f.own).map(line));
    $('autoSplit').hidden=!formatList.some(f=>f.sorts&&chosen.includes(f.kind));
  };
  // ここで作ったテンプレートは、そのまま自動作成に使う。
  const edited=(kind,fresh)=>fresh?setDocuments([...chosen,kind]):show();
  // 呼び名を押すと、その場で変えられる。
  const nameable=(li,d)=>{
    const b=li.querySelector('b'),edit=node('button','rename',d.name),field=node('input','');
    edit.insertAdjacentHTML('beforeend','<svg class="i" aria-hidden="true"><use href="#pencil"/></svg>');
    edit.title=t('名前を変更');field.maxLength=40;field.setAttribute('aria-label',t('レコーダーの名前'));
    b.replaceChildren(edit);
    const end=keep=>{
      if(!field.isConnected)return;
      const name=field.value.trim();
      b.replaceChildren(edit);
      if(keep&&name&&name!==d.name)act({action:'rename',id:d.id,name});
    };
    edit.onclick=()=>{field.value=d.name;b.replaceChildren(field);field.focus();field.select()};
    field.onblur=()=>end(true);
    field.onkeydown=e=>{
      if(e.isComposing||e.keyCode===229)return;
      if(e.key==='Enter')end(true);
      if(e.key==='Escape'){e.preventDefault();end(false)}
    };
    return li;
  };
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
          ...r.recorders.map(d=>nameable(row(d.name,d.connected?t('接続中'):t('未接続'),t('解除'),()=>act({action:'remove',id:d.id}),true),d)),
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
      shown=documents='';if(name==='flow'||name==='recorded'){recorded='';only=null}
      whole=false;box.showModal();
      if(name==='documents')await loadFormats().catch(e=>message(problem(e)));
      show();
    };
    $(name+'Close').onclick=()=>box.close();
  }
  // 最初の画面から、1 台の録音だけを開く。
  showRecorder=r=>{$('recordedOpen').onclick();only=r;show()};
  const choose=action=>()=>{if(!busy)act({action})};
  $('autoChoose').onclick=choose('choose');$('autoInboxChoose').onclick=choose('inbox');
  // 「フォルダに入れた音声」を選ぶと、フォルダを選ぶ画面が出る。選ばなければ、前の選択に戻る。
  for(const x of document.querySelectorAll('[name=inboxFrom]'))x.onchange=()=>act({action:x.value,on:true});
  $('folderOn').onchange=e=>act({action:e.target.checked?'choose':'clear'});
  // 元に戻せないので、オンにするときだけ確かめる。
  $('autoErase').onchange=e=>{
    if(!e.target.checked)return act({action:'erase',on:false});
    e.target.checked=false;
    promptAction(t('レコーダーから録音を削除しますか？'),t('これからインポートする録音が対象'),t('文字起こしと音声の保存を確かめてから削除'),t('オンにする'),()=>act({action:'erase',on:true}));
  };
  $('autoClock').onchange=e=>act({action:'clock',on:e.target.checked});
  $('autoTitles').onchange=e=>act({action:'titles',on:e.target.checked});
  for(const x of languages)x.onchange=()=>{const v=x.value;x.blur();act({action:'language',language:v})};
}
