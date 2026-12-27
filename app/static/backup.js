'use strict';
// バックアップ。フォルダと zip を選ぶ画面は Mac に出るので、選び終わるのをここで待つ。
function setupBackup(){
  const box=$('backupBox');
  let timer,cloud='';
  const act=async data=>{
    try{await api('/backup','POST',JSON.stringify(data))}
    catch(e){if(e.code!==409)message(problem(e))}
    await show();
  };
  const show=async()=>{
    clearTimeout(timer);
    try{
      const r=await api('/backup'),busy=r.phase==='export'||r.phase==='import',done=r.last;
      $('backupProblem').textContent=say(r.problem);
      $('backupProgress').hidden=!busy;$('backupActions').hidden=busy;
      $('backupState').textContent=r.phase==='export'?t('バックアップを作成中'):t('ノートを戻しています');
      $('backupPercent').textContent=r.percent+'%';$('backupBar').value=r.percent;
      $('backupAudioSize').textContent=r.audioBytes?readableSize(r.audioBytes):t('音声なし');
      $('backupExport').disabled=!!r.phase||!r.notes;$('backupImport').disabled=!!r.phase;
      $('backupResult').hidden=busy||!done;
      if(done){
        const status=done.status==='failed'?t('失敗'):done.status==='stopped'?t('中止済み'):'';
        $('backupDone').textContent=[status,done.name?(done.kind==='export'?t('作ったバックアップ'):t('戻したバックアップ')):''].filter(Boolean).join(' ・ ');
        $('backupShow').hidden=done.kind!=='export'||!done.name;
        $('backupCount').textContent=[done.name,t('ノート ')+done.notes+t('件'),done.known?t('すでにある ')+done.known+t('件'):'',
          !status||done.remaining===0?'':done.remaining==null?t('未処理件数は不明'):t('未処理 ')+done.remaining+t('件'),
          done.pending?t('確認待ちの再文字起こしを除外 ')+done.pending+t('件'):'',
          done.silent?t('音声なし ')+done.silent+t('件'):'',done.left?(done.kind==='export'?t('処理中などで対象外 '):t('戻せない '))+done.left+t('件'):''].filter(Boolean).join(' ・ ');
      }
      const place=r.cloud?placeName(r.cloud):'';
      if(place&&cloud!==r.token&&box.open&&!$('deleteBox').open){
        const token=cloud=r.token;
        confirmAction(t('クラウドに保存しますか？'),place,t('録音と文字起こしを外部に送信'),t('保存'),true).then(async yes=>{
          await act({action:yes?'confirm':'dismiss',token});
          if(yes)refresh();
        });
      }
      if(!place)cloud='';
    }catch(e){$('backupProblem').textContent=problem(e)}
    if(box.open)timer=setTimeout(show,1000);
  };
  $('backupOpen').onclick=()=>{box.showModal();show()};
  $('backupClose').onclick=()=>box.close();
  box.addEventListener('close',()=>{clearTimeout(timer);refresh()});
  $('backupExport').onclick=()=>act({action:'export',audio:$('backupAudio').checked});
  $('backupImport').onclick=()=>act({action:'import'});
  $('backupCancel').onclick=()=>act({action:'cancel'});
  $('backupShow').onclick=()=>act({action:'open'});
}
