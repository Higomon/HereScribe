'use strict';
// 音声だけを選んで消す画面。文字起こしと文書は残す。
function setupSounds(){
  const box=$('soundsBox'),all=$('soundsAll'),chosen=new Set();
  let rows=[];
  const total=list=>list.length+t('件')+' ・ '+readableSize(list.reduce((sum,r)=>sum+r.bytes,0));
  const count=()=>{
    const list=rows.filter(r=>chosen.has(r.id));
    all.checked=!!list.length&&list.length===rows.length;
    all.indeterminate=!!list.length&&!all.checked;
    $('soundsDelete').disabled=!list.length;
    $('soundsDelete').textContent=list.length?t('音声を削除')+'　'+total(list):t('消す音声を選択');
    return list;
  };
  const show=async()=>{
    try{rows=(await api('/sounds')).rows;$('soundsState').textContent=rows.length?'':t('消せる音声なし')}
    catch(e){rows=[];$('soundsState').textContent=problem(e)}
    chosen.clear();
    $('soundsPick').hidden=!rows.length;
    $('soundsTotal').textContent=total(rows);
    $('soundsList').replaceChildren(...rows.map(r=>{
      const line=node('label','choice'),text=node('span','',r.name),check=node('input','');
      text.append(node('small','',new Date(r.created*1000).toLocaleString(locale,{dateStyle:'medium',timeStyle:'short'})+' ・ '+readableSize(r.bytes)));
      check.type='checkbox';check.value=r.id;
      check.onchange=()=>{if(check.checked)chosen.add(r.id);else chosen.delete(r.id);count()};
      line.append(text,check);return line;
    }));
    count();
  };
  all.onchange=()=>{
    for(const c of $('soundsList').querySelectorAll('input')){c.checked=all.checked;if(c.checked)chosen.add(c.value);else chosen.delete(c.value)}
    count();
  };
  $('soundsDelete').onclick=()=>{
    const list=count();
    promptAction(t('音声を削除しますか？'),total(list),t('文字起こしと文書は残る。再生・再文字起こし・話者分けは不可になる。復元は不可'),t('削除'),async()=>{
      try{
        const {deleted}=await api('/sounds','POST',JSON.stringify({ids:list.map(r=>r.id)}));
        for(const id of deleted)localAudio.forget(id);
        if(deleted.length<list.length)message(t('消せなかった音声 ')+(list.length-deleted.length)+t('件'));
      }finally{await show()}
    });
  };
  // 容量の画面から開き、戻ると、減った容量が見える。
  $('soundsOpen').onclick=async()=>{await show();$('keepBox').close();box.showModal()};
  $('soundsClose').onclick=()=>{box.close();$('keepOpen').click()};
}
