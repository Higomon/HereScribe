'use strict';
// 設定全体の保存、別のパソコンからの引き継ぎ、初期化。
function setupWhole(){
  const box=$('wholeBox'),buttons=['wholeSave','wholePick','wholeReset'].map($);
  // 残りの操作。押すと、その設定が開く。空のものは、設定の一覧で直す。
  const names={
    ai:['llmOpen',()=>t('校正・文書のAI：選び直す')],
    dictionary:['dictionary',()=>t('用語辞書：入れ直す')],
    formats:['flowOpen',()=>t('文書のテンプレート：作り直す')],
    flow:['flowOpen',()=>t('録音の文字起こし：設定を確かめる')],
    documents:['flowOpen',()=>t('自動で作る文書：選び直す')],
    folder:['folderOpen',()=>t('文字起こしの保存先：フォルダを選び直す')],
    inbox:['flowOpen',()=>t('録音をインポートするフォルダ：選び直す')],
    audio:['audioOpen',()=>t('音声の保存先：フォルダを選び直す')],
    keep:['keepOpen',()=>t('音声・ノートの自動削除：日数を選び直す')],
    mail:['flowOpen',()=>t('メール通知：Gmailのアプリ パスワードを入力')],
    recorder:['flowOpen',()=>t('ボイスレコーダー：つないで登録')],
    erase:['flowOpen',()=>t('レコーダーの録音の自動削除：使うならオンにする')],
    devices:['remoteOpen',()=>t('スマホ・PC：端末を追加')],
    update:['updateOpen',()=>t('アップデートの自動確認：設定を確かめる')],
    login:['',()=>t('ログイン時に起動：設定を確かめる')],
    icon:['',()=>t('デスクトップのアイコン：設定を確かめる')],
  };
  const clear=()=>{$('wholeProblem').textContent='';$('wholeResult').hidden=true};
  const run=async(fn,wrong)=>{
    clear();for(const b of buttons)b.disabled=true;
    try{await fn()}catch(e){$('wholeProblem').textContent=e.code===400||e instanceof SyntaxError?wrong:problem(e)}
    for(const b of buttons)b.disabled=false;
  };
  const send=data=>api('/settings','POST',JSON.stringify(data));
  const done=async(title,todo)=>{
    $('wholeDone').textContent=todo.length?title+t('。残りの操作'):title;
    $('wholeTodo').hidden=!todo.length;
    $('wholeTodo').replaceChildren(...todo.filter(k=>names[k]).map(k=>{
      const [place,text]=names[k],row=node('button','');
      row.innerHTML='<b class="withPath"></b><svg class="i go"><use href="#chev"/></svg>';row.firstElementChild.textContent=text();
      row.onclick=()=>{if(place)$(place).click();else box.close()};
      return row;
    }));
    $('wholeResult').hidden=false;box.scrollTop=0;
    await loadDictionary();await loadFormats().catch(()=>{});refresh();
  };
  $('wholeSave').onclick=()=>run(async()=>{
    const now=new Date(),two=n=>String(n).padStart(2,'0');
    const data=JSON.stringify(await api('/settings'),null,1);
    save(t('HereScribeの設定')+'_'+[now.getFullYear(),two(now.getMonth()+1),two(now.getDate())].join('-')+'.json',new Blob([data],{type:'application/json'}));
  });
  $('wholePick').onclick=()=>$('wholeFile').click();
  $('wholeFile').onchange=()=>{
    const chosen=$('wholeFile').files[0];$('wholeFile').value='';
    if(chosen)run(async()=>{
      const file=JSON.parse(await chosen.text()),gone=await send({action:'look',file});
      if(!await confirmAction(t('この設定に置き換えますか？'),chosen.name,[t('今の設定・用語辞書・テンプレートは消える。ノートと録音はそのまま'),gone.mail.on&&t('完了メールをオンにする'),(gone.mail.to||gone.mail.on)&&t('完了メールの宛先：')+(gone.mail.to||file.mail.to),gone.mail.names&&t('完了メールに題名・ファイル名・文書名'),gone.shared&&t('保存先は、ほかの機械と共有するフォルダ'),gone.mail.password&&t('今のGmailのアプリ パスワードは消える')].filter(Boolean).join(' ・ '),t('置き換える'),true))return;
      // 古いノートがある所に自動削除の日数を移すと、すぐに消えるものがある。
      const trim=!(gone.notes||gone.audio)||await confirmAction(t('自動削除の設定も移しますか？'),
        [gone.notes?t('ノート ')+gone.notes+t('件'):'',gone.audio?t('音声 ')+gone.audio+t('件'):''].filter(Boolean).join(' ・ '),
        t('移すと、すぐに削除。復元は不可'),t('移して消す'));
      await done(t('設定を置き換え済み'),(await send({action:'restore',file,trim,agreed:gone})).todo);
    },t('HereScribeで保存した設定のファイルを選んでください。'));
  };
  $('wholeReset').onclick=()=>run(async()=>{
    const {seen}=await send({action:'look'});
    if(await confirmAction(t('設定を初期化しますか？'),t('元に戻せない。残したい設定は先に保存'),
      t('残るもの：ノート、録音、用語辞書、テンプレート、登録した端末、Gmailのアカウント。録音は初めの保存先に移る'),t('初期化')))await done(t('初期化済み'),(await send({action:'reset',seen})).todo);
  });
  $('wholeOpen').onclick=()=>{clear();box.showModal()};
  $('wholeClose').onclick=()=>box.close();
}
