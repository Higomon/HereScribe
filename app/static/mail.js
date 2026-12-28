'use strict';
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
  const address=x=>!x.value.trim()||/^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(x.value.trim());
  // 複数の Google アカウントでログインしていても、上に入力した Gmail のページを開く。
  for(const link of box.querySelectorAll('a.google')){
    const page=link.href;
    const aim=()=>{
      const who=encodeURIComponent(inputs.account.value.trim());
      link.href=who&&address(inputs.account)?'https://accounts.google.com/AccountChooser?Email='+who+'&continue='+encodeURIComponent(page+'?authuser='+who):page;
    };
    link.addEventListener('pointerdown',aim);link.addEventListener('focus',aim);link.addEventListener('click',aim);
  }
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
    try{paint(await api('/mail','POST',JSON.stringify({...data,seen:now.seen})));return true}
    catch(e){if(e.code===409)try{paint(await api('/mail'))}catch{}
      wrong(e.code===400?t('入力の形が違います'):problem(e));return false}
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
  // 欄の宛先と、保存してある宛先が違ううちは、送らない。前の宛先に届くため。
  const settled=()=>{
    const left=['account','to'].filter(k=>asked[k].value.trim()!==now[k]);
    for(const k of left)mark(asked[k],true,t('保存できていません。入力し直す'));
    if(left.length)asked[left[0]].focus();
    return !left.length;
  };
  $('mailOn').onchange=async e=>{
    const on=e.target.checked;
    await queue;
    if(on&&!settled()){e.target.checked=false;return}
    return post({action:'save',on});
  };
  $('mailTest').onclick=async()=>{
    if(timer)await texted();
    await queue;
    if(!settled())return;
    const b=$('mailTest');b.disabled=true;b.textContent=t('送信中');
    const sent=await post({action:'test'})&&now.sent;
    b.disabled=false;b.textContent=sent?t('送信済み。受信箱を確認'):t('テスト送信');
  };
  $('mailForget').onclick=()=>{const seen=now.turn;return promptAction(t('アカウントを削除しますか？'),now.account,t('アドレスとパスワードを削除。文面は残る'),t('削除'),()=>api('/mail','POST',JSON.stringify({action:'forget',turn:seen})).then(paint))};
  $('mailOpen').onclick=async()=>{
    $('mailTest').textContent=t('テスト送信');$('mailPassword').value='';
    try{paint(await api('/mail'))}catch(e){return message(problem(e))}
    box.showModal();
  };
  $('mailClose').onclick=()=>box.close();
  box.addEventListener('close',()=>{if(timer)texted()});
}
