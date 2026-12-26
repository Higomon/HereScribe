'use strict';
// 文書の書式。Mac に 1 か所だけ置き、「文書を作る」と「自動化」の「作る文書」の両方で同じものを使う。
let formatList=[];
const formatLabel=f=>f.own?f.name:say(f.name);
const formatOf=kind=>formatList.find(f=>f.kind===kind);
async function loadFormats(){formatList=(await api('/formats')).formats||[]}
const changeFormats=data=>api('/formats','POST',JSON.stringify(data));

// 書式を 1 つだけ書く画面。kind がなければ新しく作る。
function editFormat(kind,language,done,middle){
  const box=$('formatEdit'),now=formatOf(kind),own=!now||now.own,name=$('customName'),text=$('instruction'),base=$('formatBase');
  const fail=(words,field)=>{$('formatProblem').textContent=words;field?.focus()};
  const paint=()=>{$('restore').hidden=own||text.value.trim()===now.standard[language]};
  box.classList.toggle('middle',!!middle);
  $('formatEditTitle').textContent=now?own?t('書式を編集'):formatLabel(now):t('書式を追加');
  name.hidden=!own;name.value=now&&own?now.name:'';
  text.value=now?now.templates[language]:'';
  $('formatFrom').hidden=!!now;
  base.replaceChildren(new Option(t('なし'),''),...formatList.filter(f=>!['split','workday','homeday'].includes(f.kind)).map(f=>new Option(formatLabel(f),f.kind)));
  base.disabled=false;
  // 自分で書き始めたら、上書きしないよう選べなくする。
  base.onchange=()=>{text.value=formatOf(base.value)?.templates[language]||''};
  text.oninput=()=>{base.disabled=!!text.value.trim()&&text.value!==formatOf(base.value)?.templates[language];paint()};
  $('deleteFormat').hidden=!now||!own;
  $('formatNote').textContent=!own&&language==='en'?t('英語の録音に使用'):'';
  fail('');paint();
  $('restore').onclick=()=>{text.value=now.standard[language];paint()};
  $('formatSave').onclick=async()=>{
    const title=name.value.trim(),template=text.value.trim();
    if(own){
      if(!title||/[\x00-\x1f/\\:*?"<>|]/.test(title))return fail(t('ファイル名に使える名前を入力してください。'),name);
      if(formatList.some(f=>f.kind!==kind&&formatLabel(f)===title))return fail(t('別の名前を付けてください。'),name);
    }
    if(!template)return fail(t('文書に含めたい内容を入力してください。'),text);
    const id=kind||'custom-'+Array.from(crypto.getRandomValues(new Uint8Array(8)),b=>b.toString(16).padStart(2,'0')).join('');
    $('formatSave').disabled=true;
    try{
      await changeFormats({action:'save',kind:id,template,language,...own&&{name:title}});
      await loadFormats();box.close();await done(id,!now);
    }catch(e){if(e.code===409)fail(t('別の名前を付けてください。'),name);else fail(problem(e))}
    finally{$('formatSave').disabled=false}
  };
  $('deleteFormat').onclick=()=>promptAction(t('この書式を削除しますか？'),now.name,t('作成済みの文書は残る'),t('削除'),async()=>{
    await changeFormats({action:'delete',kind});
    await loadFormats();box.close();await done(null);
  });
  $('formatEditClose').onclick=()=>box.close();
  box.showModal();box.scrollTop=0;
  if(!now)name.focus();
}

// 前の版では、書式をブラウザごとに持っていた。残っていれば Mac に移す。
async function moveFormats(){
  const head='local-transcribe-template-',edits={ja:{},en:{}},old=[];
  let custom={};
  try{
    for(let i=0;i<localStorage.length;i++)if(localStorage.key(i).startsWith(head))old.push(localStorage.key(i));
    for(const key of old){
      const k=key.slice(head.length),value=localStorage.getItem(key);
      if(k==='user-v1'){try{custom=JSON.parse(value)||{}}catch{}}
      else if(k.startsWith('en-'))edits.en[k.slice(3)]=value;
      else edits.ja[k]=value;
    }
    if(!old.length)return;
    await changeFormats({action:'adopt',custom,edits});
    for(const key of old)localStorage.removeItem(key);
  }catch{}  // 移せなければ残し、次に開いたときにもう一度試す
}
