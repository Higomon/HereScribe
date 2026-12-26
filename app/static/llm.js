'use strict';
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
