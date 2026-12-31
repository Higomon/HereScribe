'use strict';
// 会議資料の読み取りと校正の結果。名前と本文は必ずそのままテキストで表示する。
function materialState(item){
  const pages=item.blankPages||[];
  const reason={
    broken:t('壊れている'),encrypted:t('パスワード付き'),mismatch:t('拡張子と中身が不一致'),
    large:t('大きすぎる'),timeout:t('読み取り時間の上限超過'),
    empty:/\.pdf$/i.test(item.name)?t('文字のない PDF（画像だけ）'):t('文字なし'),
    noModel:t('校正用のAIなし'),noTerms:t('用語なし'),extract:t('用語の抽出に失敗'),
    correction:t('校正に失敗'),partial:t('一部だけ読めた'),blankPages:t('一部だけ読めた'),
    textOmitted:t('容量のため文字を省略')
  }[item.reason];
  const state=reason||(item.state==='used'?t('使用済み'):item.state==='pending'?t('未使用'):t('読み取りに失敗'));
  if(!pages.length||item.reason==='empty')return state;
  return state+t('（画像のみのページ ')+pages.join(lang==='en'?', ':'・')+t('）');
}
function materialFailure(file,result){
  if(result.reason)return materialState({...result,name:file.name});
  if(!file.size)return t('空のファイル');
  return ({400:t('形式か名前が不正'),413:t('大きすぎる'),422:t('読み取りに失敗'),507:t('空き容量不足')})[result.code]||t('送信に失敗');
}
// 形式・大きさ・読み取りの不備だけを外す。通信や空き容量の問題なら同じ資料で再試行する。
const unusableMaterial=error=>[400,413,422].includes(error?.code);
// 登録直後は録音と同じ中止ボタンを使う。ノートへの追加では録音を削除しない。
async function postMaterial(id,file,before){
  const xhr=new XMLHttpRequest();
  xhr.open('POST','./jobs/'+id+'/materials');
  xhr.setRequestHeader('X-Voice','1');
  xhr.setRequestHeader('X-Material-Name',encodeURIComponent(file.name));
  xhr.responseType='json';
  if(before){
    uploads.set(id,xhr);
    paintUpload({id,state:'uploading'});
    xhr.upload.onprogress=e=>{
      if(e.lengthComputable&&tracked?.id===id){
        xhr.percent=Math.floor(100*e.loaded/e.total);
        paintUpload({id,state:'uploading'});
      }
    };
  }
  return new Promise(resolve=>{
    xhr.onloadend=()=>resolve({...xhr.response,code:xhr.status,canceled:xhr.canceled});
    xhr.send(file);
  }).finally(()=>{if(before)uploads.delete(id)});
}
class MeetingFiles{
  constructor(){this.items=[]}
  clear(){this.items=[];this.draw()}
  drop(files){
    if(!file||batch.length||submitting||tracked||!files.length||
       !Array.from(files).every(f=>/\.(pdf|docx|pptx|xlsx)$/i.test(f.name)))return false;
    this.add(files);
    return true;
  }
  add(files){
    if(!file||batch.length||submitting||tracked)return;
    for(const f of files)this.items.push({file:f});
    this.draw();
  }
  update(){
    $('materialOption').hidden=!file||!!batch.length;
    $('materialOption').inert=submitting||!!tracked;
    $('materialWarning').hidden=!this.items.length||!!$('corrector').value&&!!settings?.models.length;
  }
  get hasUnusable(){return this.items.some(item=>unusableMaterial(item.error))}
  prepare(){
    if(!this.items.some(item=>item.error))return;
    this.items=this.items.filter(item=>!unusableMaterial(item.error));
    for(const item of this.items)item.error=null;
    this.draw();
  }
  draw(){
    $('start').textContent=this.hasUnusable?t('使えない資料を外して開始'):t('文字起こしを開始');
    $('materialFiles').replaceChildren(...this.items.map(item=>{
      const row=node('div','materialRow'),name=node('div','materialName',item.file.name);
      row.append(name);
      const remove=()=>{
        this.items.splice(this.items.indexOf(item),1);
        this.draw();
      };
      row.append(button(t('外す'),'','',remove));
      if(item.error){
        if(unusableMaterial(item.error))name.classList.add('materialError');
        name.append(node('small','materialError',materialFailure(item.file,item.error)));
      }
      return row;
    }));
    this.update();
  }
  async send(id){
    const failures=[];
    for(const item of this.items){
      const result=await postMaterial(id,item.file,true).catch(()=>({code:0}));
      if(result.canceled||tracked?.id!==id)return false;
      if(result.code===201)continue;
      failures.push([item,result]);
      if(!unusableMaterial(result))break;
    }
    if(!failures.length)return true;
    for(const [item,result] of failures)item.error=result;
    trackUpload(null);
    this.draw();
    $('materialFiles').querySelector('.materialError')?.scrollIntoView({block:'nearest'});
    await discardUpload(id);
    return false;
  }
}
const meetingFiles=new MeetingFiles();

function openNoteMaterials(n){
  $('materialCount').textContent='';
  $('materialChanges').open=false;
  $('materialList').replaceChildren();
  $('materialStatus').textContent='';
  loadMaterials(n);
}
async function loadMaterials(n){
  const request=n.materialRequest={};
  try{
    const data=await api(noteUrl(n)+'/materials');
    if(!n.open||n.materialRequest!==request||!data.items)return;
    n.materials=data;
    $('materialCount').textContent=String(data.items.length);
    drawMaterials(n);
    if($('reader').classList.contains('picking'))setupRedoMaterials(n,true);
  }catch(e){
    if(n.open&&n.materialRequest===request){
      $('materialStatus').className='materialError';
      $('materialStatus').textContent=problem(e);
    }
  }
}
function syncMaterialActions(n){
  const data=n.materials,can=$('reader').classList.contains('canRedo');
  $('noteMaterialAdd').disabled=!data?.editable||!!n.sendingMaterials;
  $('materialList').inert=!!n.sendingMaterials;
  $('materialRedo').hidden=!can||!data?.editable||!data.items.some(i=>i.state!=='failed'||['noModel','extract','correction'].includes(i.reason));
  $('materialRedo').disabled=!!n.sendingMaterials;
  $('noteMaterialWarning').hidden=!can||!data?.items.length||data.corrector&&!!settings?.models.length;
}
function drawMaterials(n){
  const data=n.materials;
  $('materialList').replaceChildren(...data.items.map(item=>{
    const path=noteUrl(n)+'/materials/'+item.id;
    const row=node('div','materialRow'),name=node('div','materialName',item.name);
    const state=node('small',item.reason?'materialError':'',materialState(item));
    name.append(state);
    row.append(name);
    if(item.original){
      row.append(button(t('開く'),'','',async()=>{
        const blob=await api(path+'/original');
        if(n.open)save(item.name,blob);
      }));
    }else{
      const hasText=!['broken','encrypted','mismatch','large','empty','timeout','textOmitted'].includes(item.reason);
      if(n.job.imported||hasText||item.count)name.append(node('small','',t('元ファイルなし')));
      if(hasText||item.count){
        const detail=node('details','materialText');
        detail.append(node('summary','',t('文字と用語')));
        detail.ontoggle=async()=>{
          if(!detail.open||detail.childElementCount>1)return;
          try{
            const r=await api(path);
            detail.append(node('div','',r.terms.map(w=>w.text).join(', ')),node('div','',r.sections.map(s=>s.text).join('\n\n')));
          }catch(e){message(problem(e))}
        };
        row.append(detail);
      }
    }
    if(data.editable)row.append(button(t('外す'),'','trash',async()=>{
      if(!await confirmAction(t('会議資料を外しますか？'),item.name,t('ノート内の写し・文字・用語を削除'),t('外す'))||!n.open)return;
      await api(path,'DELETE');
      await loadMaterials(n);
    }));
    return row;
  }));
  syncMaterialActions(n);
}
async function addNoteMaterials(n,files){
  if(!n?.materials?.editable||n.sendingMaterials||!files.length)return;
  n.sendingMaterials=true;
  syncRedo();syncMaterialActions(n);
  const status=$('materialStatus'),errors=[];
  status.className='';
  try{
    for(const f of files){
      status.textContent=t('送信中')+' '+f.name;
      const result=await postMaterial(n.job.id,f,false).catch(()=>({code:0}));
      if(!n.open)return;
      // 422 も理由つきで保存される。保存されなかったものだけを別に表示。
      if(![201,422].includes(result.code))errors.push(f.name+'　'+materialFailure(f,result));
    }
    status.className='materialError';
    status.textContent=errors.join('\n');
    await loadMaterials(n);
  }finally{
    n.sendingMaterials=false;
    if(n.open){syncRedo();syncMaterialActions(n)}
  }
}
// 初回に校正を使わなかったときだけ、今回の AI を選べる。勝手にオンにはしない。
function setupRedoMaterials(n,on){
  const box=$('redoMaterials'),select=$('redoModel');
  box.hidden=!on||!n.materials?.items.length||n.materials.corrector&&!!settings?.models.length;
  if(box.hidden){select.replaceChildren();return}
  const prior=select.value;
  select.replaceChildren(new Option(t('使わない（Whisperのみ）'),''),...(settings?.models||[]).map(m=>new Option(m,m)));
  if(prior&&settings?.models.includes(prior))select.value=prior;
  select.parentElement.hidden=select.options.length===1;
  select.onchange=()=>{box.querySelector('small').hidden=!!select.value};
  select.onchange();
}
function redoMaterialModel(){
  return !$('redoMaterials').hidden&&$('redoModel').value?{corrector:$('redoModel').value}:{};
}
function setupMaterials(){
  // 本文からのフォーカス移動で保存が先に走り、押しかけた行が消えるのを防ぐ。
  $('materialRows').onmousedown=e=>{if(e.target.closest('button'))e.preventDefault()};
  $('materialAdd').onclick=()=>$('materialPick').click();
  $('materialPick').onchange=e=>{meetingFiles.add(e.target.files);e.target.value=''};
  $('materialsOpen').onclick=()=>{
    if(!note.sendingMaterials)$('materialStatus').textContent='';
    $('materialsBox').showModal();
    loadMaterials(note);
  };
  $('materialsClose').onclick=()=>$('materialsBox').close();
  $('noteMaterialAdd').onclick=()=>{
    const n=note,pick=$('noteMaterialPick');
    pick.onchange=()=>{
      const files=Array.from(pick.files);
      pick.value='';
      if(n.open)addNoteMaterials(n,files);
    };
    pick.click();
  };
  $('materialRedo').onclick=()=>{$('materialsBox').close();pickSections(true)};
}

// 印は保存した本文に対する文字位置。手直しが残っていたら、保存後の位置を使う。
// 同じ語を何度も直した区間では順番で対応させる。数も変わったら選び直してもらう。
async function visitMaterialChange(n,mark,undo){
  const matches=m=>m.index===mark.index&&m.before===mark.before&&m.term===mark.term;
  const prior=n.material_changes.filter(matches);
  if(n.reshaping||!await n.flush()||!n.open||n.reshaping||n.dirty.size)return;
  const current=n.material_changes.filter(matches);
  if(prior.length!==current.length)return;
  const m=current[prior.indexOf(mark)],row=n.rows[mark.index];
  if(!m||!row||row.field.readOnly)return;
  const field=row.field,chars=Array.from(field.value);
  if(m.at<0||m.at>=m.end||m.end>chars.length)return;
  const left=chars.slice(0,m.at).join(''),word=chars.slice(m.at,m.end).join('');
  if(undo){
    field.setRangeText(m.before,left.length,left.length+word.length);
    field.oninput();
    await n.flush();
    return;
  }
  field.focus({preventScroll:true});
  field.setSelectionRange(left.length,left.length+word.length);
  // 長い区間でも選択した行を画面の中央に。再生位置と同じ折り返しで測る。
  const mirror=node('div','followText'),place=node('span','',word);
  mirror.setAttribute('aria-hidden','true');
  mirror.append(left,place,chars.slice(m.end).join(''));
  field.before(mirror);
  place.scrollIntoView({block:'center'});
  mirror.remove();
}
function updateMaterialChanges(n,result){
  if(!n.open||!result.material_changes)return;
  n.material_changes=result.material_changes;
  drawMaterialChanges(n);
}
function drawMaterialChanges(n){
  const marks=n.material_changes||[],ranges=new Map();
  $('materialChanges').hidden=!marks.length;
  $('materialTitle').textContent=t('資料の表記に直した語　')+marks.length+t('か所');
  $('materialRows').replaceChildren(...marks.map(m=>{
    const row=n.rows[m.index],part=row.part;
    if(!ranges.has(row))ranges.set(row,playbackRanges(part,part.text,row.end).ranges);
    const words=ranges.get(row).filter(r=>r.to>m.at&&r.from<m.end);
    const time=words[0]?.start??part.start,clip={time,end:words.at(-1)?.stop??row.end};
    const line=node('div',''),hear=button(timestamp(time),'go','hear',()=>playClip(clip));
    hear.disabled=!n.job.hasAudio&&!n.file;
    hear.setAttribute('aria-label',timestamp(time)+t(' から再生'));
    line.append(hear,button(m.before+' → '+m.term,'','materialWord',()=>visitMaterialChange(n,m,false)),
      button(t('元に戻す'),'','',()=>visitMaterialChange(n,m,true)));
    return line;
  }));
}
